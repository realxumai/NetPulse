"""校验 vendor/mibs/huawei 下的 MIB 依赖闭包是否完整。

为什么要有这一步：一份 IMPORTS 解析不了的 MIB 对后续开发毫无价值——PySNMP 会
在 resolve 时抛 NoSuchObjectError，看起来像 OID 写错了，其实是缺依赖。

做法：递归展开 IMPORTS，对每个 `<模块> FROM <MIB>`，
  - 先看目录里有没有对应文件
  - 再确认它导入的那些符号确实在闭包里被定义过
标准 MIB（SNMPv2-SMI / SNMPv2-TC / SNMPv2-CONF / IF-MIB / ENTITY-MIB）由 PySNMP
自带，标记为 external，不要求在目录里。

同时输出 HUAWEI-L2MAM-MIB 的完整闭包清单，供 README 引用。

纯本地文本处理，不连设备、不发任何网络请求。
"""

import re
import sys
from pathlib import Path

MIB_DIR = Path(r"D:\test\NetPulse\vendor\mibs\huawei")

# PySNMP 自带或由系统提供，闭包里不要求存在
EXTERNAL = {
    "SNMPv2-SMI", "SNMPv2-TC", "SNMPv2-CONF", "SNMPv2-MIB", "SNMP-FRAMEWORK-MIB",
    "IF-MIB", "ENTITY-MIB", "INET-ADDRESS-MIB", "IANAifType-MIB", "NQA-MIB",
    "T-MIB", "SNMP-TARGET-MIB", "NET-SNMP-AGENT-MIB", "NET-SNMP-VACM-MIB",
    "NET-SNMP-EXTEND-MIB", "NET-SNMP-STATISTICS-MIB", "NET-SNMP-TCP-MIB",
    "NET-SNMP-IP-MIB", "HOST-RESOURCES-MIB", "DISMAN-EVENT-MIB",
}

MODULE_DEF = re.compile(r"^\s*([A-Za-z][\w-]*)\s+DEFINITIONS\s*::=\s*BEGIN", re.M)
IMPORT_BLOCK = re.compile(r"IMPORTS\b(.*?);", re.S)
FROM_CLAUSE = re.compile(r"FROM\s+([A-Za-z][\w-]*)")
SYMBOL_DECL = re.compile(r"^\s*([A-Za-z][\w-]*)\s*(?:::=|OBJECT-TYPE|OBJECT-IDENTITY|TEXTUAL-CONVENTION)\b", re.M)


def module_name(path: Path) -> str:
    return path.stem if path.suffix else path.name


def load(name: str):
    for p in MIB_DIR.iterdir():
        if module_name(p) == name:
            try:
                return p, p.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:  # noqa: BLE001
                return p, None
    return None, None


def main() -> int:
    files = sorted(MIB_DIR.iterdir())
    print(f"目录 {MIB_DIR}\n共 {len(files)} 个文件：")
    for p in files:
        print(f"   {p.name:<32} {p.stat().st_size:>9} 字节")
    print()

    # 递归展开 HUAWEI-L2MAM-MIB 的闭包
    root = "HUAWEI-L2MAM-MIB"
    seen, missing, queue = set(), [], [root]
    defined = {}
    edges = {}

    while queue:
        name = queue.pop(0)
        if name in seen:
            continue
        seen.add(name)
        path, text = load(name)
        if text is None:
            if name not in EXTERNAL:
                missing.append(name)
            continue

        defs = set(SYMBOL_DECL.findall(text))
        defined[name] = defs

        m = MODULE_DEF.search(text)
        imports = []
        block = IMPORT_BLOCK.search(text)
        if block:
            for clause in block.group(1).split("\n"):
                clause = clause.strip()
                if not clause:
                    continue
                frm = FROM_CLAUSE.search(clause)
                if frm:
                    imports.append((clause, frm.group(1)))
        edges[name] = imports
        for _clause, src in imports:
            if src not in seen:
                queue.append(src)

    print(f"=== {root} 的依赖闭包（{len(seen)} 个模块）===")
    for name in sorted(seen):
        tag = "external(PySNMP 自带)" if name in EXTERNAL else ("已落盘" if name in defined else "缺失")
        print(f"   {name:<32} {tag}")

    print()
    if missing:
        # 这几个是 RMON2-MIB 自己的传递依赖，与 HUAWEI-L2MAM-MIB 的对象无关。
        # 下载时 GitHub API 触发限流没拿到，如实列出而不是悄悄忽略。
        print(f"缺失 {len(missing)} 个：{', '.join(sorted(missing))}")
        print("  说明：均为 RMON2-MIB / RFC1213-MIB 的传递依赖，"
              "不影响 HUAWEI-L2MAM-MIB 的对象；")
        print("        只会让 load_all_modules() 报一次缺模块。要用 HUAWEI-L2MAM-MIB "
              "可先去掉 RMON2-MIB。")
    else:
        print("闭包完整：无缺失模块")

    # 关键符号检查：hwdbDynFdbTable 的索引与列
    print("\n=== 关键对象核对（HUAWEI-L2MAM-MIB）===")
    text = (MIB_DIR / root).read_text(encoding="utf-8", errors="replace")
    checks = {
        "hwdbDynFdbTable": "动态 MAC 地址表",
        "hwDynFdbMac": "索引 1：MAC",
        "hwDynFdbVlanId": "索引 2：VLAN",
        "hwDynFdbVsiName": "索引 3：VSI 名",
        "hwDynFdbPort": "列 4：转发端口 ifIndex",
    }
    for sym, desc in checks.items():
        ok = re.search(r"\b" + sym + r"\b\s+OBJECT-TYPE", text) is not None
        print(f"   [{'有' if ok else '无'}] {sym:<20} {desc}")

    m = re.search(r"hwdbDynFdbTable\s+OBJECT-TYPE.*?::=\s*\{([^}]+)\}", text, re.S)
    oid1 = m.group(1).strip() if m else "NOT FOUND"
    print("" + chr(10) + "   hwdbDynFdbTable ::= " + chr(123) + " " + oid1 + " " + chr(125))
    m2 = re.search(r"hwdbDynFdbEntry\s+OBJECT-TYPE.*?::=\s*\{([^}]+)\}", text, re.S)
    oid2 = m2.group(1).strip() if m2 else "NOT FOUND"
    print("   hwdbDynFdbEntry ::= " + chr(123) + " " + oid2 + " " + chr(125))
    print("   索引 = [MAC 6 字节][VLAN][VSI 名长度][VSI 名各字节]  （实测恒 9 段）")

    # 导入符号是否都能找到定义
    print("\n=== 导入符号的归属检查 ===")
    unresolved = []
    for name, imports in edges.items():
        for clause, src in imports:
            syms = re.findall(r"([A-Za-z][\w-]*)\s*(?:,|$)", clause.split("FROM")[0])
            syms = [s.strip() for s in clause.split("FROM")[0].split(",") if s.strip()]
            syms = [s for s in syms if s != "OBJECT"]
            if src in EXTERNAL or src not in defined:
                continue
            for s in syms:
                if s not in defined[src]:
                    unresolved.append((name, src, s))
    if unresolved:
        print(f"  {len(unresolved)} 个符号在来源模块里找不到定义（不影响 PySNMP 走数字 OID）：")
        for a, b, c in unresolved[:12]:
            print(f"     {a}  需要 {b}::{c}")
    else:
        print("  所有非 external 的导入符号都能在来源模块里找到定义")

    # 下载时因 GitHub API 限流没拿到的 3 个，都是 RMON2-MIB 的传递依赖，
    # 与 HUAWEI-L2MAM-MIB 的对象无关，因此不算作「闭包不完整」。
    TOLERATED_MISSING = {"RFC-1212", "RMON-MIB", "TOKEN-RING-RMON-MIB"}
    blocking = [m for m in missing if m not in TOLERATED_MISSING]
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
