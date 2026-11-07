"""核对产品用到的每个 OID：**能不能对着 `vendor/mibs` 的原文核**。

**为什么要有这一步**：§1.6 给 MIB 的用途只有一条——**解索引布局**。
查不到的 OID 就只能靠记忆或实测反推，而这个仓库已经因此栽过五次：
`hwL2IfPortIfIndex` 曾被记成 `…41.1.1.1.1`（真身 `…42.1.1.1.3.1.2`）、
`dot1dTpPort` 曾被记成 `…17.1.4.1.1.1`、`dot1dBasePortTable` 曾被记成 `…17.1.1.1`
（真身 `…17.1.4`）……每一次都是「拿没核过的标识符去测/去写」。

**特别要注意 LLDP**：§十二 的列号原先全是实测反推的，A6 就因此把 `lldpRemPortId`
认成列 4（真身列 7），**按错口径读会拿到枚举值且不报错**。
**2026-10-15 已把 IEEE 802.1AB-2005 的 LLDP-MIB 原文落盘**（见 `vendor/mibs/huawei/LLDP-MIB`
与 `vendor/mibs/README.md` 的来源表），九列编号**逐条对着原文核过**，
由 `backend/tests/test_lldp_columns.py` 钉住 —— 那三条 LLDP 已在 2026-10-15 从例外表移除。

用法（纯本地文本处理，不连设备、不发网络请求）：

    backend\\.venv\\Scripts\\python.exe test\\2026-10-15-oid-closure\\check_oid_sources.py

退出码 0 = 全部「可核或已登记例外」；1 = 有一个既查不到原文、也没登记的 OID。
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIB_DIR = ROOT / "vendor" / "mibs" / "huawei"
RESOLVER = ROOT / "test" / "2026-10-13-measure-plan" / "resolve_oids.py"

# ---------------------------------------------------------------------------
# 例外表：**查不到原文的，逐条写清为什么查不到**。
# 新加 OID 时必须在这里登记理由，否则下面退出码 1。
# 注意登记的是「为什么没有原文」，不是「暂时没查」——后者是本仓库反复犯的错。
# ---------------------------------------------------------------------------
KNOWN_UNDOCUMENTED = {
    # LLDP 三条已于 2026-10-15 移出本表：`vendor/mibs/huawei/LLDP-MIB` 落盘后原文可核。
    # ifXTable 的 ifName 也已移出：`IF-MIB`（RFC 2863）落盘后可核。**注意这条不是
    # 「补一个 IF-MIB 就够了」那么简单**——IF-MIB 落盘后 ifName 仍解析不出来，
    # 因为本工具的 ROOTS 里有一条**错的** `ifMIB` 常量把整棵 ifX 子树挪了位置；
    # 详见 `resolve_oids.py` 里那条注释。**「补什么就能关」必须实测，不能推断。**
    "1.3.6.1.4.1.56813": "FutureMatrix（华为智选）自有企业号根。**没有公开 MIB。**",
    "1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4": "56813 子树的 FDB 端口列。**没有公开 MIB**——"
                                          "它照抄了 2011 的布局，实测 5 条样本逐段同构，"
                                          "但那是**推断，不是原文**。全网 50/76 台走这棵。",
    "1.3.6.1.4.1.56813.5.25.42.1.1.1.3.1.2": "同上：56813 子树的端口映射列，**没有公开 MIB**。"
                                               "**第③级兜底与端口映射两条链都压在这个推断上**"
                                               "（依据是 `.27` 上 5 条真机样本与 2011 逐段同构）。",
    # 2026-10-29 新增（V7 §15.11.1）。**同样没有公开 MIB**，依据是实测：
    # 全网 77 台逐台探过——23 台在 2011 树、54 台在 56813 树、0 台两棵都没有；
    # 56813 的表与 2011 逐段同构（同 83 行、同 entPhysicalIndex 值域、负载同样
    # 落在 entPhysicalClass=9 的行）；三台真机与 `display cpu-usage` /
    # `display memory-usage` 对拍：3172 7/13 对 7%/13%、2612 6/49 对 6%/50%、
    # 111（2011 树）14/21 对 14%/21%。
    "1.3.6.1.4.1.56813.5.25.31.1.1.1.1.5": "56813 子树的实体 CPU 使用率列。**没有公开 MIB**；"
                                            "布局与 HUAWEI-ENTITY-EXTENT-MIB 的 `hwEntityCpuUsage` 同构，"
                                            "三台真机读数与 `display cpu-usage` 一致（见 V7 §15.11.1）。",
    "1.3.6.1.4.1.56813.5.25.31.1.1.1.1.7": "56813 子树的实体内存使用率列。**没有公开 MIB**；"
                                            "同上，与 `hwEntityMemUsage` 同构。",
    # 2026-11-06 新增（trap 接收，V7 §3.3）。三条**都是标准通知 OID**，
    # 而本工具的反查索引只索引 OBJECT-TYPE / OBJECT-IDENTITY，不索引
    # NOTIFICATION-TYPE 那种 `::= { snmpTraps N }` 的相对定义，所以查不到——
    # 这是**工具的口径**，不是「没有原文」。
    # **不许把它们归到「厂商私有」**：按标准/私有二分去判白名单会切错。
    "1.3.6.1.6.3.1.1.5.3": "IF-MIB 的 linkDown（`::= { snmpTraps 3 }`）。原文在 "
                           "vendor/mibs/huawei/IF-MIB:1272（`linkDown NOTIFICATION-TYPE`），"
                           "但本工具的索引**没有**收录 NOTIFICATION-TYPE 这种相对定义，"
                           "所以绝对号 1.3.6.1.6.3.1.1.5.3 只能由 snmpTraps 子树推出来。",
    "1.3.6.1.6.3.1.1.5.4": "IF-MIB 的 linkUp（`::= { snmpTraps 4 }`），与 linkDown 同一处定义块。"
                           "本工具的索引**没有**收录这类相对定义，绝对号由 snmpTraps 子树推出。",
    "1.3.6.1.6.3.1.1.4.1.0": "SNMPv2-MIB（RFC 3418）的 snmpTrapOID.0。**该 MIB 没有落盘**，"
                             "编号取自标准定义；产品里只用它取「这条通知是什么」，不参与判定。",
    # 2026-11-07 补两条**子树前缀**（`config_pack._VIEW_ALIASES` 的 snmpmodules /
    # snmptrap）。它们不是叶子 OID，是判「mib-view 覆不覆盖 linkUp/linkDown」时
    # 比前缀用的树根：视图写 `internet` / `iso` 就得靠这些根做包含判定。
    # 仓库只落盘了 huawei/ 下的 IF-MIB（它 FROM SNMPv2-MIB 引了 snmpTraps 但
    # 没有该符号的绝对号定义），SNMPv2-SMI / SNMPv2-MIB 本身没落盘；
    # 且工具索引只收 OBJECT-TYPE / OBJECT-IDENTITY，OBJECT IDENTIFIER 赋值也不收。
    # **不许因此把前缀当成「厂商私有」**：白名单按标准/私有二分会切错。
    "1.3.6.1.6.3": "SNMPv2-SMI 的 snmpModules 子树根（标准 MIB）。产品里只作为 "
                   "mib-view 覆盖判定的前缀比较基准，不是要读的叶子；该 MIB 未落盘。",
    "1.3.6.1.6.3.1.1.5": "SNMPv2-MIB 的 snmpTraps 子树根（标准 MIB），"
                         "linkDown/linkUp 都挂在它下面（IF-MIB `::= { snmpTraps 3|4 }`）。"
                         "同上：只作前缀比较基准，该 MIB 未落盘、相对定义不被索引。",
}

# 「可核」的含义要限死：**能在目录里的某份 MIB 原文里逐字找到定义**。
# 这不等于「设备一定这么实现」——设备实现以厂商 MIB + 实测为准，
# 而 RFC1213-MIB 是 1990 年代的老 MIB，它对 ifOperStatus / ipNetToMedia /
# sysName 的定义与今天的设备实现是否逐字一致，**没有验过**。
# 下面 `SOURCE_CAVEATS` 就是把这层意思写进输出，避免把「可核」读成「已验证」。
SOURCE_CAVEATS = {
    "RFC1213-MIB": "老 MIB（RFC 1213）。它给出的是 1990 年代的定义，"
                  "**不等于设备现在的实现**——接口表与 ARP 这两块尤其要靠实测。",
}

# 产品代码里以字面量或拼接方式用到的 OID（自动收集，防漏）。
USED_BY_CODE = [
    ("1.3.6.1.2.1.17.7.1.2.2.1.2", "取数阶梯第①级 Q-BRIDGE 的 MAC 端口列"),
    ("1.3.6.1.2.1.17.4.3.1.2", "取数阶梯第③级 BRIDGE 兜底"),
    ("1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4", "取数阶梯第②级 2011 子树的 FDB 端口列"),
    ("1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2",
     # **别写「桥端口号 → ifIndex」**（2026-10-15 对着原文订正）：这张表是 `hwL2IfTable`，
     # `INDEX { hwL2IfPortNum }`，而 `hwL2IfPortNum` 的 DESCRIPTION 写的是
     # "Number of layer2 interface port"（**二层接口号**），
     # 所以语义是 **二层接口号 → ifIndex**，与 `dot1dBasePortIfIndex`
     # （桥端口号 → ifIndex）**不是一回事，不能当同一个东西比对**。
     "私有映射列 hwL2IfPortIfIndex（二层接口号 → ifIndex；索引列 not-accessible）"),
    ("1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.4", "私有 PVID 列"),
    ("1.3.6.1.2.1.17.7.1.4.5.1.1", "Q-BRIDGE 的端口 PVID（VLAN 预检要用）"),
    ("1.3.6.1.2.1.17.4.4.1.1",
     # 真身是 `dot1dTpPort`（transparent port 的 ifIndex），**不是** `dot1dBasePortIfIndex`。
     # 我曾把它当成映射表用，得出「恒等映射」并据此写下「第③级不可用」的错结论（2026-10-15 撤销）。
     "dot1dTpPort（**不是** dot1dBasePortIfIndex——后者在 .17.1.4 子树下）"),
    ("1.3.6.1.2.1.17.1.4.1.2",
     # **真正做「桥端口号 → ifIndex」换算的那张表**（2026-10-15 采样时实测用到，
     # 两棵私有子树 72 台逐行对拍全靠它对齐）。原文核过：它在 `dot1Base` 子树下，不在 `.17.4`。
     "dot1dBasePortIfIndex（③ 级换算用的就是这张，取数阶梯第③级）"),
    ("1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4", "第②级 56813 子树的 FDB 端口列"),
    ("1.3.6.1.4.1.56813.5.25.42.1.1.1.3.1.2", "56813 子树的端口映射列"),
    # C2 要写、现在只在 V7 与测试脚本里出现的
    ("1.3.6.1.2.1.31.1.1.1.1", "采集：ifName"),
    ("1.3.6.1.2.1.2.2.1.8", "采集：ifOperStatus"),
    ("1.3.6.1.2.1.4.22.1.2", "采集：ARP 的 MAC 列"),
    ("1.0.8802.1.1.2.1.4.1.1.7", "采集：lldpRemPortId"),
    ("1.0.8802.1.1.2.1.4.1.1.9", "采集：lldpRemSysName"),
    ("1.0.8802.1.1.2.1.4.1.1.5", "采集：lldpRemChassisIdSubtype（列号订正的证据）"),
    ("1.3.6.1.2.1.1.5.0", "采集：sysName（拓扑与身份）"),
    # 设备状态看板的负载列（V7 §15.11.1，2026-10-29）
    ("1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5", "看板：hwEntityCpuUsage（2011 树）"),
    ("1.3.6.1.4.1.2011.5.25.31.1.1.1.1.7", "看板：hwEntityMemUsage（2011 树）"),
    ("1.3.6.1.4.1.56813.5.25.31.1.1.1.1.5",
     "看板：56813 树的 CPU 列（FutureMatrix，无公开 MIB，已登记例外）"),
    ("1.3.6.1.4.1.56813.5.25.31.1.1.1.1.7",
     "看板：56813 树的内存列（同上）"),
]

LITERAL_OID = re.compile(r'"(\d+\.\d+(?:\.\d+)+)"')

# 什么样的串才算 OID：根是 `1.3.6.1.*` 或 `1.0.8802.*`，且段数够多。
# **不这么收会把别的东西混进来**——第一版把 `127.0.0.1`（IP）和
# `5.25.42.2.1.3.1.4`（拼接用的后缀常量）也当成 OID，于是凭空多出 6 条「未登记」。
# 那是收集规则的问题，不是产品的问题。
OID_ROOTS = ("1.3.6.1", "1.0.8802")


def looks_like_oid(text: str) -> bool:
    parts = text.split(".")
    return text.startswith(OID_ROOTS) and len(parts) >= 5


def load_resolver():
    """复用 `test/2026-10-13-measure-plan/resolve_oids.py` 的解析器。

    **不复写一遍**：那套排版适配（三种 `::=` 写法、回溯语句头、CLAUSES 排除）
    是踩着坑调出来的，抄第二份迟早与第一份走散。
    """
    spec = importlib.util.spec_from_file_location("resolve_oids", RESOLVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reverse_index(defs) -> dict[str, list[tuple[str, str, int]]]:
    """{OID: [(名字, 依据, 行号)]}。

    依据分两类，**不能混**：
      - 原文条目：defs 里能查到定义，逐字来自某份 MIB；
      - `ROOTS 常量`：`resolve_oids.py` 里写死的根（如 `huawei = 1.3.6.1.4.1.2011`），
        **原文里没有这个条目**。AGENTS.md 要求「OID 必须对着原文核」，
        所以 ROOTS 只能算「依据是常量表」，不能算「原文可核」——
        输出里分开标，别让读的人以为每个数字都能翻到 MIB 那一行。
    """
    resolver = load_resolver()
    out: dict[str, list[tuple[str, str, int]]] = {}
    cache: dict[str, str | None] = {}

    for name in defs:
        if name not in cache:
            cache[name] = resolver.resolve(name, defs)
        oid = cache[name]
        if not oid:
            continue
        src, line = defs[name][1], defs[name][2]
        out.setdefault(oid, []).append((name, src, line))

    for name, oid in resolver.ROOTS.items():
        if oid not in out:
            out.setdefault(oid, []).append((name, "ROOTS 常量（resolve_oids.py）", 0))
    return out


def strip_instance(oid: str) -> str | None:
    """标量实例的 OID 去掉末尾的 `.0` 再查：`sysName.0` 的定义是 `sysName`。

    **只剥 `.0`**。第一版剥「末尾任意数字段」，结果把企业号
    `1.3.6.1.4.1.56813` 剥成 `enterprises` 而误判成「原文可核」——
    **企业号是注册编号，不是实例下标**，把它剥掉等于凭空给一个没有 MIB 的企业号发通行证。
    非零下标（`…1.5.1` 那种）宁可报「未登记」也不猜，那才是安全的方向。
    """
    head, _, tail = oid.rpartition(".")
    if head and tail == "0":
        return head
    return None


def longest_prefix(oid: str, index: dict[str, list]) -> tuple[str, list] | None:
    """找 OID 最长的可核祖先——用它说明「缺的是这一段之上的哪个 MIB」。"""
    parts = oid.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:cut])
        if prefix in index:
            return prefix, index[prefix]
    return None


def collect_from_code() -> list[tuple[str, str]]:
    """扫 backend/netpulse/*.py 里的数字 OID 字面量，防止清单漏登。"""
    found = []
    for path in sorted((ROOT / "backend" / "netpulse").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for oid in LITERAL_OID.findall(text):
            if not looks_like_oid(oid):
                continue
            if oid not in [o for o, _ in found]:
                found.append((oid, f"{path.name} 里的字面量"))
    return found


def main() -> int:
    if not RESOLVER.exists():
        raise SystemExit(f"找不到解析器 {RESOLVER}")
    resolver = load_resolver()
    defs = resolver.load()
    index = reverse_index(defs)
    print(f"从 {MIB_DIR} 解析出 {len(defs)} 个定义、{len(index)} 个 OID\n")

    scope = list(USED_BY_CODE)
    for oid, where in collect_from_code():
        if oid not in [o for o, _ in scope]:
            scope.append((oid, where))

    ok, excepted, unknown = [], [], []
    print(f"{'OID':<40} {'状态':<12} 名称 / 依据")
    print("-" * 110)
    for oid, why in scope:
        hit = index.get(oid)
        note = ""
        if hit is None:
            # 标量实例：sysName.0 的定义是 sysName
            bare = strip_instance(oid)
            if bare and index.get(bare):
                hit = index[bare]
                note = f"（实例 OID，定义在 {bare}）"
        if hit:
            name, src, line = hit[0]
            ok.append(oid)
            if src == "ROOTS 常量（resolve_oids.py）":
                status = "常量依据"
                note += "  ⚠ **原文里没有这个条目**，依据是脚本里的 ROOTS 常量"
            else:
                status = "原文可核"
                if src in SOURCE_CAVEATS:
                    note += f"  ⚠ {SOURCE_CAVEATS[src]}"
            print(f"{oid:<40} {status:<12} {name}  ({src}:{line}){note}")
            continue
        if oid in KNOWN_UNDOCUMENTED:
            excepted.append(oid)
            print(f"{oid:<40} {'无原文':<12} 已登记：{KNOWN_UNDOCUMENTED[oid][:64]}…")
            continue
        prefix = longest_prefix(oid, index)
        near = f"最近可核祖先 {prefix[0]} = {prefix[1][0][0]}" if prefix else "连根都对不上"
        unknown.append(oid)
        print(f"{oid:<40} {'★无登记':<12} {near}｜用途：{why}")

    print()
    print(f"可核 {len(ok)}｜无原文但已登记 {len(excepted)}｜无原文且未登记 {len(unknown)}")

    if excepted:
        print("\n=== 无原文的 OID 按「缺哪个 MIB」归类 ===")
        groups: dict[str, list[str]] = {}
        for oid in excepted:
            # 按 OID 前缀归类，不按说明文字——说明文字是给人看的，
            # 拿它做分组键就等于让措辞决定分类（第一版就踩过：
            # 56813 的企业号根那条说明里没写「56813」，被归成「其他」）。
            if oid.startswith("1.3.6.1.4.1.56813"):
                key = "企业号 56813（无公开 MIB）"
            else:
                key = "其他"
            groups.setdefault(key, []).append(oid)
        for key, oids in sorted(groups.items()):
            print(f"  {key:<28} {len(oids)} 条")
        print(f"  **56813 那几条是剩下最要紧的**：全网 50/76 台走那棵私有子树，"
              f"而它的布局**没有公开 MIB 可核**，只有 5 条真机样本推出的「与 2011 逐段同构」——"
              f"**没有补齐办法，只能靠更多真机样本提高可信度**。")

    if unknown:
        print("\n新增未登记的 OID：请在 KNOWN_UNDOCUMENTED 里写清「为什么没有原文」，")
        print("或者去 vendor/mibs 补上对应 MIB 原文。")
        return 1
    print("\n全部 OID：可核或已登记例外。")
    print("  顺带一句常被搞混的事：**PySNMP 加载不了本目录的这些 MIB**"
          "（`SOURCE_SUFFIXES` 只有 `.py`/`.pyw`，本目录是无后缀的纯文本原文），")
    print("  实际解析由 `resolve_oids.py` 做，采集代码走数字 OID、从不加载 MIB——"
          "见 `vendor/mibs/README.md`。")
    return 0


if __name__ == "__main__":
    sys.exit(main())