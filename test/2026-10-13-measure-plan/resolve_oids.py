"""从 `vendor/mibs/huawei` 的原文里解析 OID，不靠记忆、不靠网上的编号。

为什么需要：上一轮逐表实测用的 OID 基线层级不一致——有的用列、有的用 entry，
甚至 `hwL2IfPortIfIndex` 用的是 `…41.1.1.1.1`，那一列是 `hwL2IfPortNum`，
`MAX-ACCESS not-accessible`。`T_snmp` 的口径必须对着「产品实际会走的那一列」，
所以先把每一列的编号从原文核实出来。

MIB 的排版是 `name OBJECT-TYPE ... DESCRIPTION "..." ::= { parent n }`，
`::=` 通常单独占一行，名字在它上面几行——所以按行扫，不按正则整块匹配。

只读 vendor/mibs 下的文件，不连设备。
"""

import pathlib
import re
import sys

# 仓库根从脚本自身位置反推（test/2026-10-13-measure-plan/ 往上两级），
# 不写死盘符——2026-10-28 仓库迁到 Linux，Windows 绝对路径会直接 FileNotFoundError。
ROOT = pathlib.Path(__file__).resolve().parents[2]
D = ROOT / "vendor" / "mibs" / "huawei"

# 官方根。HUAWEI-MIB 里 hwDatacomm ::= { huaweiMgmt 25 }，huaweiMgmt 是 2011.5。
# 这几项在 vendor/mibs/README.md 里已对着原文核过。
#
# ★ 2026-10-15 删掉一条**错的**常量，并记下成因：
#   原先这里有 `"ifMIB": "1.3.6.1.2.1.2"`，**和 `interfaces` 是同一个值**。
#   IF-MIB 原文（RFC 2863，第 51 行）写的是 `ifMIB … ::= { mib-2 31 }`
#   —— 也就是 **1.3.6.1.2.1.31**，而 1.3.6.1.2.1.2 是 `interfaces` 的值。
#   错的后果不是「某条 OID 查不到」，而是**整棵 ifX 子树被挪到 ifTable 底下**：
#   ifName 被解成 `1.3.6.1.2.1.2.1.1.1.1`（ifTable 的第 12 列），
#   而产品真正用的是 `1.3.6.1.2.1.31.1.1.1.1`（ifXTable 的第 1 列）。
#   **两者都不是「读不到」，而是读得出一个错的**——比查不到更坏，
#   因为「查不到」会进例外表被人看见。
#   之所以一直没被发现：**IF-MIB 当时根本没落盘**，
#   没有任何对象要从 `ifMIB` 这条链上解析，那个错值就永远没被走到。
#   上面那句注释「已对着原文核过」当时是**假的**——没有原文可核。
#   现在 `IF-MIB` 落盘了，直接删掉这条常量，让它从原文解析出来。
#   `backend/tests/test_oid_sources.py::test_the_roots_constants_agree_with_the_bundled_originals`
#   现在会逐条比「常量 vs 原文」，**再有错值会当场红**。
ROOTS = {
    "iso": "1.3.6.1",
    "internet": "1.3.6.1.3.1",
    "mgmt": "1.3.6.1.2",
    "mib-2": "1.3.6.1.2.1",
    "interfaces": "1.3.6.1.2.1.2",
    "ipMIB": "1.3.6.1.2.1.4",
    "bridgeMIB": "1.3.6.1.2.1.17",
    "qBridgeMIB": "1.3.6.1.2.1.17.7",
    "snmpV2": "1.3.6.1.2.1.11",
    "experimental": "1.3.6.1.3",
    "private": "1.3.6.1.4",
    "enterprises": "1.3.6.1.4.1",
    "huawei": "1.3.6.1.4.1.2011",
    "hwDatacomm": "1.3.6.1.4.1.2011.5.25",
    "hwL2Mgmt": "1.3.6.1.4.1.2011.5.25.42",
    "lldpMIB": "1.0.8802.1.1.2",
}

# 只有这些关键字出现在名字后面，才算「一条新语句的开头」。
# **不要把 SYNTAX / SEQUENCE 放进来**：MIB 排版里 `SYNTAX SEQUENCE OF XxxEntry`
# 紧跟在 `XxxTable OBJECT-TYPE` 下面，回溯时会被它抢先匹配，于是表名被当成
# SYNTAX——上一版就是这么把 hwL2IfTable 漏掉的。
DEF_KEYWORDS = (
    "OBJECT-TYPE", "MODULE-IDENTITY", "OBJECT-IDENTITY", "OBJECT",
    "NOTIFICATION-TYPE", "OBJECT-GROUP", "NOTIFICATION-GROUP",
    "MODULE-COMPLIANCE", "AGENT-CAPABILITIES", "TEXTUAL-CONVENTION",
)
# 这些是子句名，绝不可能是被定义的对象名
CLAUSES = {
    "SYNTAX", "MAX-ACCESS", "STATUS", "DESCRIPTION", "INDEX", "DEFVAL",
    "UNITS", "REFERENCE", "SEQUENCE", "CHOICE", "PRODUCT-RELEASE",
    "SUPPORTS", "VARIABLES", "OBJECTS", "NOTIFICATIONS",
}
ASSIGN = re.compile(r"::=\s*\{([^{}]*)\}\s*$")
DEF_LINE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_-]*)\s*::=\s*\{([^{}]*)\}\s*$")
STMT_START = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_-]*)\s+(" + "|".join(DEF_KEYWORDS) + r")\b")
NAME_ONLY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
# 已知缺口（2026-10-15 记，LLDP-MIB 落盘时暴露）：`名字(数字)` 这种写法认不出来，
# 例如 LLDP-MIB 的
#     lldpMIB ... ::= { iso std(0) iso8802(8802) ieee802dot1(1) ieee802dot1mibs(1) 2 }
# 整条赋值跨行且含 `(数字)`，`DEF_LINE` / `STMT_START` 都不匹配，
# 于是 `lldpMIB` 只在 `defs` 里留下一段**原文文本**（未展开），
# `resolve("lldpMIB")` 走的是上面 `ROOTS` 常量的短路分支——
# **根节点 `1.0.8802.1.1.2` 并不来自原文**。叶子列（`lldpRemPortId` 等）是来自原文的。
# 两边由 `backend/tests/test_lldp_columns.py::test_the_root_anchor_is_pinned_…` 钉在一起。
# 补齐方式：给 `NAME_ONLY` 旁边加一条接受 `名字(数字)` 的正则，并在 `resolve` 里
# 把 `名字(数字)` 折成「上一层名字 + 数字」。**改之前先跑全量单测**——
# 解析器一改，全部 MIB 的解析结果都可能动。


HEADER_ON_SAME_LINE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_-]*)\s+(" + "|".join(DEF_KEYWORDS) + r")\b")

# 回溯上限（行）。原先是 400，2026-10-29 补 `HUAWEI-ENTITY-EXTENT-MIB` 时撞上了：
# 它的 `hwEntityExtentMIB MODULE-IDENTITY` 在第 35 行，而 `::= { hwDatacomm 31 }`
# 在第 522 行——中间 487 行全是 REVISION/DESCRIPTION，**语句本身没断**，
# 只是两个端点隔得远。400 行的窗口让整棵 `hwEntity*` 子树解析成 None。
# 实测把窗口放到 4000 只多解出 2 个定义（本 MIB 的模块根与一个 `cx6601`），
# `WANT` 里既有的解析结果**一条都没变**——所以放大窗口不会挪动旧结论。
# 仍保留上限而不做无界回溯：最近的语句头没被 `STMT_START` 认出来时，
# 退回 None 比认错一个更远的头安全（AGENTS.md：查不到会被人看见，认错不会）。
LOOKBACK_LINES = 4000


def load():
    """扫出 (名字 -> (父级引用, 文件名, 行号))。

    这批 MIB 的排版有三种，都要认：
      ① `hwFoo OBJECT IDENTIFIER ::= { parent 3 }`  —— 语句头与 ::= 同行
      ② `hwFoo OBJECT-TYPE` …… 换行 …… `   ::= { parent 3 }` —— 语句头在上几行
      ③ 上面还夹着别的 `::= { … }` 行，回溯时不能被它抢走名字

    规则：**先看本行的语句头；本行没有就回溯，遇到的第一条语句头就是它。**
    上一版回溯时跳过所有赋值行，把 ① 也一起跳掉了，于是 hwL2IfTable / hwL2Interface
    这些全丢；改成不跳又会被 ③ 抢走。两头都要顾，就得分清「本行有没有语句头」。
    """
    defs = {}
    for f in sorted(D.iterdir()):
        if not f.is_file():
            continue
        raw = f.read_text(encoding="utf-8", errors="replace")
        raw = re.sub(r"/\*.*?\*/", " ", raw, flags=re.S)
        raw = re.sub(r"--[^\n]*", " ", raw)
        lines = raw.split("\n")
        for i, line in enumerate(lines):
            m = DEF_LINE.match(line)
            if m:
                defs.setdefault(m.group(1), (m.group(2).strip(), f.name, i + 1))
                continue
            m = ASSIGN.search(line)
            if not m:
                continue

            # 规则一：本行自带语句头
            h = HEADER_ON_SAME_LINE.match(line)
            name = h.group(1) if h and h.group(1) not in CLAUSES else None
            # 规则二：回溯到最近的一条语句头
            if name is None:
                for j in range(i - 1, max(-1, i - LOOKBACK_LINES), -1):
                    s = STMT_START.match(lines[j])
                    if s and s.group(1) not in CLAUSES:
                        name = s.group(1)
                        break
            if name:
                defs.setdefault(name, (m.group(1).strip(), f.name, i + 1))
    return defs


def resolve_with(defs, name):
    """解析；同名定义出现在多个文件时，优先用与本 MIB 一起落盘的那份。

    `qBridgeMIBObjects` 在 P-BRIDGE-MIB 与 Q-BRIDGE-MIB 里各有一个，
    取错一份整条链就断了。
    """
    return resolve(name, defs)


def resolve(name, defs, depth=0, seen=None, why=None):
    if name in ROOTS:
        return ROOTS[name]
    if seen is None:
        seen = set()
    if name in seen or depth > 24 or name not in defs:
        if why is not None and why[0] is None:
            why[0] = (name, "本文件集里没有这个定义" if name not in defs else "父级成环")
        return None
    seen.add(name)
    parent, _src, _ln = defs[name]
    out = []
    for tok in parent.split():
        if tok.isdigit():
            out.append(tok)
        elif NAME_ONLY.match(tok):
            r = resolve(tok, defs, depth + 1, seen, why)
            if r is None:
                return None
            out.append(r)
        else:
            if why is not None and why[0] is None:
                why[0] = (name, f"父级引用里有看不懂的记号 {tok!r}，原文可能用了别名")
            return None
    return ".".join(out) if out else None


WANT = [
    ("hwL2IfMib", "HUAWEI-L2IF-MIB 根"),
    ("hwL2IfTable", "二层接口表"),
    ("hwL2IfEntry", "条目"),
    ("hwL2IfPortNum", "列 1 = 索引，not-accessible"),
    ("hwL2IfPortIfIndex", "列 2  <- 端口映射要的是这列"),
    ("hwL2IfPVID", "列 4"),
    ("hwL2IfPortName", "列 19"),
    ("hwL2IfActivePortType", "列 32（access/trunk 判据）"),
    ("hwL2MAM", "私有 MAC 管理根"),
    ("hwL2MAMObjects", "对象组"),
    ("hwdbDynFdbTable", "动态 FDB 表"),
    ("hwdbDynFdbEntry", "条目"),
    ("hwDynFdbMac", "列 1 = 索引，not-accessible"),
    ("hwDynFdbVlanId", "列 2"),
    ("hwDynFdbVsiName", "列 3"),
    ("hwDynFdbPort", "列 4  <- MAC 表要的是这列"),
    ("dot1qTpFdbTable", "Q-BRIDGE 的 MAC 表"),
    ("dot1qTpFdbPort", "Q-BRIDGE 的 MAC 端口列"),
    ("dot1qPortVlanTable", "Q-BRIDGE 的端口 VLAN 表"),
    ("dot1qPvid", "Q-BRIDGE 的 PVID"),
    ("ipNetToMediaPhysAddressList", "ARP 表条目"),
    ("ipNetToMediaPhysAddress", "ARP 的 MAC 列"),
    ("dot1dBase", "BRIDGE-MIB 根"),
    ("dot1dBasePortTable", "上一轮以为有 52 行的那张"),
    ("dot1dBasePortEntry", "条目"),
    ("dot1dBasePortIfIndex", "V7 写的兜底"),
    ("dot1dTpTable", "生成树端口表"),
    ("dot1dTpPortEntry", "条目"),
    ("dot1dTpPort", "上一轮误认成 dot1dBasePortTable 的那张表"),
    ("dot1dTpFdbTable", "上一轮实测整棵子树被跳过的表"),
    ("ifName", "IF-MIB 接口名（vendor/mibs 里没有 IF-MIB）"),
    ("lldpRemPortId", "LLDP（vendor/mibs 里没有 LLDP-MIB）"),
]


def main() -> int:
    defs = load()
    print(f"从 vendor/mibs/huawei 解析出 {len(defs)} 个带 OID 的定义\n")
    bad = []
    for name, why in WANT:
        trace = [None]
        oid = resolve(name, defs, why=trace)
        src = defs.get(name, (None, "—", 0))[1]
        ln = defs.get(name, (None, "—", 0))[2]
        if oid is None:
            bad.append(name)
            blocker, reason = trace[0] or (name, "父级链断了")
            print(f"  {name:<28} {'—':<40} {src:<24}:{ln:<5} 卡在 {blocker}：{reason}")
        else:
            print(f"  {name:<28} {str(oid):<40} {src:<24}:{ln:<5} {why}")

    if bad:
        print(f"\n{len(bad)} 项解析不出来：{', '.join(bad)}")
        print("**不要按记忆补**，回去看原文行号——或者确认它属于 IMPORTS 的外部 MIB，")
        print("那种情况按 RFC 的根 + 原文的链手工拼，并在下面写出推导。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
