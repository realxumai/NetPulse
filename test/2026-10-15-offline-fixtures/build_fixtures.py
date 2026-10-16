"""从真机落盘证据生成 `backend/tests/fixtures/` 下的离线夹具。

**为什么要有这个脚本**：仓库里的真机数据都是各探针脚本自带的 JSON，形态不统一
（完整 `data` / 只有 `head`+`tail` / 只有 `rows`），字段也不齐，测试没法直接引用。
本脚本把它们整理成**同一套 schema**，并且每份都带上四个判据字段：

    completed / stop_reason / method / oid_base

**这四个字段不能省**。省了就等于把「残表」和「整表」重新放回同一个形状——
`walk_column` 返回 `completed=True, rows=0` 时区分不了「表存在但空」与「表不存在」，
这个坑本仓库已经踩过两次（见 V7 §4.3.1、§4.3.3）。

**真机数据与合成数据必须分得开**：每份夹具都带 `source.kind`，
`device_observed`（真机原文或真机派生）与 `synthetic`（按已实测布局反推）。
两者混在一起不说清来源，后人分不清哪条能用来推翻结论、哪条只是自造的。

生成物一律 LF 行尾（Windows 上 `.NET` 的写文本方法默认 CRLF，会污染仓库）。

用法（在仓库根目录执行）：

    backend\\.venv\\Scripts\\python.exe test\\2026-10-15-offline-fixtures\\build_fixtures.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.checks import (  # noqa: E402
    BRIDGE_FDB_PORT,
    L2MAM_FDB_PORT_SUFFIX,
    QBRIDGE_FDB_PORT,
)
from netpulse.mac_probe import _decode_l2mam_index  # noqa: E402

OUT = ROOT / "backend" / "tests" / "fixtures"
TRUTH = ROOT / "test" / "2026-10-12-device-verify"
V600 = ROOT / "test" / "2026-10-13-measure-plan"
DOT27 = ROOT / "test" / "2026-10-14-dot27-collection"

BASE_2011 = f"1.3.6.1.4.1.2011.{L2MAM_FDB_PORT_SUFFIX}"
BASE_56813 = f"1.3.6.1.4.1.56813.{L2MAM_FDB_PORT_SUFFIX}"

# 与 a4_fleet_p95.py / probe_fdb_final.py 同款口径：GETNEXT。
# 取数阶梯里这一列是「探测有没有行」的探针列，不是一次采集要读的全部列。
METHOD = "next"


def read_json(path: Path):
    return json.loads(io.open(path, encoding="utf-8").read())


def write_json(name: str, payload: dict) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / name
    text = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
    with io.open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return len(text)


def envelope(kind: str, what: str, sources: list[str], **extra) -> dict:
    """所有夹具共用的外壳。四个判据字段在这里给出默认值，具体夹具可覆盖。"""
    head = {
        "schema": "netpulse.fixture/1",
        "what": what,
        "source": {"kind": kind, "files": sources, "built": "2026-10-15"},
    }
    head.update(extra)
    head.setdefault("method", METHOD)
    head.setdefault("completed", True)
    head.setdefault("stop_reason", "end_of_column")
    return head


# --------------------------------------------------------------------------
# 1. 2011 子树：真机的完整一表（416 行）
# --------------------------------------------------------------------------
def build_l2mam_2011() -> dict:
    """真机派生。index 字符串与端口值都是设备原样上报的，不是反推的。

    来源 `probe_fdb_final.py` 的 `snmp_side()`：GETNEXT 走 `…2.1.3.1.4`，
    **值就是 ifIndex**（产品口径见 `checks.py:48`——L2MAM 路径不做
    `dot1dBasePortIfIndex` 映射，返回的直接是 ifIndex；①③ 那两级才需要映射）。

    ⚠ 采集脚本当时写死了 `if len(idx) == 9`，**9 段以外的行被静默丢掉**。
    所以这份夹具只代表「9 段 + VSI 名为单字符 '0'」这一形态，
    8 段形态另见 `l2mam_v600_8seg.json`。
    """
    truth = read_json(TRUTH / "fdb_snmp_now.json")
    rows = []
    for mac, item in sorted(truth.items()):
        index = item["index"]
        rows.append({
            "oid": f"{BASE_2011}.{index}",
            "index": index,
            "value": item["port"],
            "mac": mac,
            "vlan": item["vlan"],
        })
    return envelope(
        "device_observed",
        "华为私有 hwdbDynFdbTable（2011 子树）的端口列，V200R010 单台全表",
        ["test/2026-10-12-device-verify/fdb_snmp_now.json",
         "test/2026-10-12-device-verify/probe_fdb_final.py"],
        device={"model": "S5720-52P-LI-AC", "firmware": "V200R010C00SPC600",
                "switch_id": 111},
        oid_base=BASE_2011,
        value_semantics="hwdbDynFdbPort 的值即 ifIndex，不经 dot1dBasePortIfIndex 映射",
        caveat="采集脚本写死 9 段，9 段以外的行当时被静默丢弃；本夹具不含那些行",
        shape={"rows": len(rows),
               "index_segments": sorted({len(r["index"].split(".")) for r in rows}),
               "vsi_names": sorted({_decode_l2mam_index(r["index"])[2] for r in rows}),
               "vlan_max": max(r["vlan"] for r in rows),
               "vlan_gt_255": sum(1 for r in rows if r["vlan"] > 255),
               "distinct_ports": len({r["value"] for r in rows})},
        rows=rows,
    )


# --------------------------------------------------------------------------
# 2. 56813 子树：布局已验样本 + 重编码的全表（合成）
# --------------------------------------------------------------------------
def build_l2mam_56813(sample_fixture: dict) -> dict:
    """合成。**索引字符串是重编码的，不是真机原文**——但布局不是猜的。

    依据：`.27`（V200R022C00SPC500，`sysObjectID=1.3.6.1.4.1.56813.2.23.796`）
    在 `private_trees.json` 里有 5 条该列的真实 index，**全部 9 段、VSI 名都是 '0'**，
    与 2011 那棵逐段同构；`b1_b4_retry.py` 的 label 也标 `private_trees` 的 8 行。
    所以「把 2011 的 416 条按同一布局搬到 56813 前缀下」是与真机样本一致的，
    但**它证明不了 56813 在全网 50 台上的取值分布**——那份数据没有落盘。

    ⚠ `private_trees.json` 把这一列的段名写成 `mac`，`b1_b4_retry.py` 的注释也写
    「私有 FDB MAC」。**那是标签错**：`checks.py:79` 定义 `5.25.42.2.1.3.1.4`
    是 `hwdbDynFdbPort`（端口列）。这是本仓库第二次同款标签错
    （第一次见 a-class-test-plan §十.4，同样是标签写错后靠读代码常量才发现）。
    """
    src = read_json(DOT27 / "private_trees.json")
    observed = []
    for tree in ("2011", "56813"):
        node = src["mac"][tree]
        observed.append({"enterprise": tree, "base": node["base"],
                         "rows": node["rows"], "completed": node["completed"]})

    # 真机的 5 条 index 样本在 `mac_pairs_sample.56813`，每条是 [oid, 值]。
    # **值是 7 / 54 这类端口号**——这就是「这一列是端口列、不是 MAC 列」的直接证据，
    # 也说明 `private_trees.json` 把段名写成 `mac`、`b1_b4_retry.py` 的注释写成
    # 「私有 FDB MAC」都是标签错（checks.py:79 定义它是 hwdbDynFdbPort）。
    sample_indexes = []
    for oid, value in src.get("mac_pairs_sample", {}).get("56813", []):
        marker = f"1.3.6.1.4.1.56813.{L2MAM_FDB_PORT_SUFFIX}."
        if not oid.startswith(marker):
            continue
        sample_indexes.append({"enterprise": "56813",
                               "index": oid[len(marker):],
                               "value": int(value)})

    rows = []
    for row in sample_fixture["rows"]:
        rows.append({
            "oid": f"{BASE_56813}.{row['index']}",
            "index": row["index"],
            "value": row["value"],
            "mac": row["mac"],
            "vlan": row["vlan"],
        })
    return envelope(
        "synthetic",
        "华为智选 FutureMatrix 私有子树（56813）的端口列，全表为重编码",
        ["test/2026-10-14-dot27-collection/private_trees.json",
         "test/2026-10-14-dot27-collection/b1_b4_retry.json",
         "test/2026-10-12-device-verify/fdb_snmp_now.json"],
        device={"model": "S5735S-S48T4X-A", "firmware": "V200R022C00SPC500",
                "switch_id": 3172},
        oid_base=BASE_56813,
        value_semantics="hwdbDynFdbPort 的值即 ifIndex，不经 dot1dBasePortIfIndex 映射",
        caveat="index 字符串是重编码的；真机只有 real_samples 里那 5 条。"
               "样本之外的全网分布没有落盘",
        real_samples={"per_tree_counts": observed, "indexes": sample_indexes,
                      "value_is_port_number": "样本值是 7 / 54 这类端口号，"
                                              "证明该列是端口列而非 MAC 列"},
        shape={"rows": len(rows),
               "index_segments": sorted({len(r["index"].split(".")) for r in rows})},
        rows=rows,
    )


# --------------------------------------------------------------------------
# 3. V600 的 8 段形态（合成索引 + 真机 MAC/VLAN）
# --------------------------------------------------------------------------
def build_v600_8seg() -> dict:
    """合成索引，真值来自 V600 的 CLI 原文。

    真机证据：8 段 = MAC6 + VLAN + VSI 名长度 0（`display mac-address` 原文
    `fdb_raw_display_v600_407.txt`，215 行 / 209 条）。当时观察到的 8 段 index
    **没有整表落盘**，所以这里的 index 字符串按 §4.3.2 的布局反推——
    布局本身有真机样本支撑（`checks.py` 的解码器就是按 `8 + VSI 名长度` 写的，
    且 `test_l2mam_index_accepts_both_vsi_arities` 已锁），但字符串不是原文。
    """
    raw = io.open(V600 / "fdb_raw_display_v600_407.txt", encoding="utf-8",
                  errors="replace").read().splitlines()
    # V600 的列序是 `MAC  VLAN/VSI/BD  Learned-From  Type  Age`——
    # **MAC 在第一列**，且 VLAN 那一列是三段式 `179/-/-`（VLAN/VSI/BD）。
    # 当成 `VLAN MAC ...` 去切会 int() 直接抛，整份夹具会解析出 0 行而不报错。
    rows, seen = [], set()
    for line in raw:
        parts = line.split()
        if len(parts) < 5:
            continue
        mac = parts[0].replace("-", "").lower()
        if len(mac) != 12 or not all(c in "0123456789abcdef" for c in mac):
            continue
        vlan_field = parts[1].split("/")
        if len(vlan_field) != 3 or not vlan_field[0].isdigit():
            continue
        # 三段式里的 `-` 表示「无」，不是空串。当成非空会把每一行都过滤掉，
        # 而结果是「0 行、不报错」——正是本仓库反复吃亏的那个形状。
        vlan = int(vlan_field[0])
        vsi = "" if vlan_field[1] in ("-", "") else vlan_field[1]
        bd = "" if vlan_field[2] in ("-", "") else vlan_field[2]
        port = parts[2]
        if vsi or bd:
            # 索引布局里 VSI 名长度不为 0 时会多出字节，这批实测行都是 `/-/-`。
            # 真出现这种行就不能按 8 段反推，宁可漏掉也不要造一条错的索引。
            continue
        key = (mac, vlan, port)
        if key in seen:
            continue
        seen.add(key)
        mac_octets = ".".join(str(int(mac[i:i + 2], 16)) for i in range(0, 12, 2))
        index = f"{mac_octets}.{vlan}.0"          # 8 段：VSI 名长度为 0
        rows.append({
            "oid": f"{BASE_2011}.{index}",
            "index": index,
            "value": None,                          # 端口列的值没落盘，见 caveat
            "mac": ":".join(mac[i:i + 2] for i in range(0, 12, 2)),
            "vlan": vlan,
            "cli_port": port,
            "cli_vlan_vsi_bd": parts[1],
        })
    return envelope(
        "synthetic_index",
        "V600（YunShan）的 8 段索引形态：MAC/VLAN 取自真机 CLI 原文，索引字符串反推",
        ["test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt",
         "test/2026-10-13-measure-plan/NOTES.md"],
        device={"model": "Huawei YunShan OS (S6730-H48X6C)", "firmware": "V600",
                "switch_id": 407},
        oid_base=BASE_2011,
        caveat="索引字符串是按布局反推的，不是设备原文；端口列的值当时没落盘。"
               "另：measure-plan NOTES §1.6.6 记的是「209 条」，而这份原文里可解析的"
               "数据行是 206 行、设备自报 `Total items: 206`——**两边一致，209 那个数字"
               "该订正**（不是设备少报，是当初数错了）",
        shape={"rows": len(rows),
               "index_segments": sorted({len(r["index"].split(".")) for r in rows}),
               "device_reported_total": 206},
        rows=rows,
    )


# --------------------------------------------------------------------------
# 4. 多轮序列（合成，真值取自 2011 全表）
# --------------------------------------------------------------------------
def build_rounds(source: dict) -> dict:
    """合成。结算层（miss_rounds / flap / cascade / block_drift）的判据全是
    「某个 MAC 在第几轮出现或消失」，而 A4 的 `column_rows` **只存行数**，
    看得到行数从 397 变 398，却看不到是哪些 MAC 变了。

    现成的真实时序只有两组两点快照（416/418 相隔 8.9 秒、192/209 相隔 2.4 秒），
    构不成老化序列。所以这里造 8 轮，覆盖五种情形：

      round 1-4  稳定在场
      round 5-6  一个 MAC 消失（离线候选，miss_rounds 应逐轮 +1）
      round 7    同一个 MAC 又出现（flap，不应推进）
      round 8    **本轮采集失败**（不增不减、不刷新 last_collect_time）

    `rows: null` 表示本轮没有可用数据——**不是空表**。这两个在返回值上长得一样，
    正是 §4.3 那个陷阱的又一处。
    """
    by_port: dict[int, list[dict]] = {}
    for row in source["rows"]:
        by_port.setdefault(row["value"], []).append(row)

    # 取一个有代表性的端口当「级联」样本：MAC 数最多的那个（现场是 56 端口，409 条）
    cascade_port = max(by_port, key=lambda p: len(by_port[p]))
    cascade = by_port[cascade_port][:12]
    stable = [r for r in source["rows"] if r["value"] != cascade_port][:8]
    # 进出场的 MAC 必须**从这一轮真的带在里面的行里选**。
    # 从全表里随便取一条会得到「移除了一个本来就不在集合里的 MAC」的空改动，
    # 夹具看起来有 8 轮，实际第 5/6 轮与第 4 轮一模一样。
    leaver = cascade[3]
    returner = cascade[7]

    def pack(rows):
        return [{"mac": r["mac"], "vlan": r["vlan"], "port": r["value"]} for r in rows]

    base_round = pack(stable) + pack(cascade)
    without_leaver = [r for r in base_round if r["mac"] != leaver["mac"]]
    without_returner = [r for r in base_round if r["mac"] != returner["mac"]]

    rounds = [
        {"round": 1, "scenario": "稳定", "completed": True,
         "stop_reason": "end_of_column", "seconds": 6.98, "rows": base_round},
        {"round": 2, "scenario": "稳定", "completed": True,
         "stop_reason": "end_of_column", "seconds": 7.08, "rows": base_round},
        {"round": 3, "scenario": "稳定", "completed": True,
         "stop_reason": "end_of_column", "seconds": 6.73, "rows": base_round},
        {"round": 4, "scenario": "稳定", "completed": True,
         "stop_reason": "end_of_column", "seconds": 7.05, "rows": base_round},
        {"round": 5, "scenario": "一个 MAC 消失（离线条 1）", "completed": True,
         "stop_reason": "end_of_column", "seconds": 6.74, "rows": without_leaver},
        {"round": 6, "scenario": "同一 MAC 仍缺席（离线条 2）", "completed": True,
         "stop_reason": "end_of_column", "seconds": 6.98, "rows": without_leaver},
        {"round": 7, "scenario": "同一 MAC 又回来（flap）", "completed": True,
         "stop_reason": "end_of_column", "seconds": 7.00,
         "rows": without_returner + pack([returner])},
        {"round": 8, "scenario": "本轮采集失败：不增不减、不刷新 last_collect_time",
         "completed": False, "stop_reason": "error",
         "error": "No SNMP response received before timeout",
         "seconds": 8.00, "rows": None},
    ]

    return envelope(
        "synthetic",
        "同一台设备连续 8 轮的 MAC 集合，用于结算层判据（真值取自 2011 全表）",
        ["test/2026-10-12-device-verify/fdb_snmp_now.json",
         "test/2026-10-14-a-class-test-plan/a4_fleet_p95.json"],
        oid_base=BASE_2011,
        caveat="MAC/VLAN/端口取自真机；**轮的进出是造出来的**，真机没有落盘时序",
        threshold_hint={"mac_aging_sec": 300, "period_sec": 60,
                        "offline_rounds": "ceil(300/60)+1 = 6"},
        cascade_port=cascade_port,
        leaver=leaver["mac"],
        returner=returner["mac"],
        rounds=rounds,
    )


# --------------------------------------------------------------------------
# 5. 残表样本（合成）
# --------------------------------------------------------------------------
def build_partial(source: dict) -> dict:
    """合成。`completed=False` 有三种成因，表现不同但**返回形状一样**。

    全网现网记录里只有 `completed=True` 的，所以残表一个都没有。
    而「残表当整表」等于凭空造出一次「设备少报了 N 条 MAC」——
    这个错已经犯过一次（2026-10-13，17 条），代价是重写一版结论。
    """
    rows = source["rows"]
    cases = []
    for stop, error, keep, note in (
        ("error", "No SNMP response received before timeout", 190,
         "PySNMP 硬超时 4 秒/1 重试。真超时记成 error 而不是 timeout——"
         "walk_column 的 timeout 参数当时从未生效"),
        ("error", "authorizationError", 41,
         "设备侧拒读（VACM）。与「设备慢」在返回值上无法区分，只能靠 error 原文"),
        ("row_cap", None, 200,
         "触到行数上限。真机上这一列最多 434 行，所以这条只是守住上限逻辑本身"),
    ):
        cases.append({
            "stop_reason": stop,
            "error": error,
            "completed": False,
            "rows_kept": keep,
            "note": note,
            "rows": [{"oid": r["oid"], "value": r["value"], "mac": r["mac"],
                      "vlan": r["vlan"]} for r in rows[:keep]],
        })
    return envelope(
        "synthetic",
        "walk 中途失败的残表样本：截自真机 2011 全表，但 completed=False",
        ["test/2026-10-12-device-verify/fdb_snmp_now.json",
         "test/2026-10-14-a-class-test-plan/a4b_error_probe.json"],
        oid_base=BASE_2011,
        completed=False,
        stop_reason="error",
        caveat="三段 rows 都是同一张真机表的前缀。判据：completed=False 时本轮按采集失败记，"
               "不更新 last_collect_time，不拿残表推进 miss_rounds",
        cases=cases,
    )


# --------------------------------------------------------------------------
# 6. 非法 MAC 条目（合成）
# --------------------------------------------------------------------------
def build_illegal() -> dict:
    """合成。真机上没有非法 MAC 条目，所以 §15.1 那条「非法 MAC 跳过」从未被真机验证。

    形态按已知的坑造，而不是随手编：
      - `m?<ç\\x86ª…` 是 `token()` 兜底分支的产物，**它返回的是原文前 8 个字符、
        不是哈希**（AGENTS.md §17 已记，`collect_snmp.py:311` 的 ARP 分支也调了 `token()`）。
      - 段数不足 8 段是索引被截断的形态；
      - VLAN 超过 4094 与前 6 段超过 255 都应当被拒。
    """
    entries = [
        {"index": "0.1.2.3", "why": "段数不足 8 段：索引被截断"},
        {"index": "0.1.2.3.4.5", "why": "段数不足 8 段"},
        {"index": "0.1.2.3.4.5.6", "why": "缺 VLAN 与 VSI 长度两段"},
        {"index": "256.1.2.3.4.5.13.0", "why": "MAC 首字节 > 255"},
        {"index": "0.1.2.3.4.5.4095.0", "why": "VLAN 4095 越界（合法上限 4094）"},
        {"index": "0.1.2.3.4.5.13.2.65", "why": "VSI 名长度 2 但只跟了 1 个字节"},
        {"index": "", "why": "空索引"},
        {"index": "abc.def.1.2.3.4.5.13.0", "why": "非数字段"},
    ]
    return envelope(
        "synthetic",
        "非法 / 不可解码的索引样本，全部应被跳过（不报错、不计数、不影响其余行）",
        ["AGENTS.md §17", "backend/netpulse/checks.py::L2MAM_INDEX_MIN_SEGMENTS"],
        oid_base=BASE_2011,
        caveat="真机上没有这类样本，所以这是「按已实测的坑造的」，不是抓来的",
        token_fallback={
            "note": "token() 的兜底分支返回 \"m?\" + clean[:8]，是**原文前 8 个字符**。"
                    "解析侧见到这个形态要知道它是兜底产物，不能当哈希或 MAC 处理",
            "examples": ["m?<ç\x86ª\x86\x80", "m?127.0.0.1", "m?00:04:5f:a"],
        },
        entries=entries,
    )


# --------------------------------------------------------------------------
# 7. CLI 回退负例
# --------------------------------------------------------------------------
def build_cli_negative() -> dict:
    """真机片段 + 合成片段。V600 那份是**真机原文**（证明模板为什么吃不下），
    缺端口那份是合成的——现场没抓到过缺端口的输出。"""
    v600_lines = io.open(V600 / "fdb_raw_display_v600_407.txt", encoding="utf-8",
                         errors="replace").read().splitlines()
    missing_port = """\
-------------------------------------------------------------------------------
VLAN    MAC Address       Type     Learned-From        Type        Age
-------------------------------------------------------------------------------
 179    2432-aee4-6a78    D-0       10GE1/0/1                      120
 179    000d-810d-19b4    D-0
 179    000d-810d-57e7    D-0       GE1/0/1                         35
-------------------------------------------------------------------------------
Total items: 3
"""
    return envelope(
        "mixed",
        "CLI 回退的负例：真机 V600 片段（模板吃不下）+ 合成缺端口片段",
        ["test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt"],
        caveat="V600 那段是真机原文；缺端口那段是合成的，现场没抓到过",
        cases=[
            {
                "name": "v600_real",
                "kind": "device_observed",
                "why": "锁定版 huawei_vrp_display_mac-address 吃不下：表头多 4 行、"
                       "列名与数据行多 Age、结尾是 Total items: 206 而模板只认 "
                       "Total items displayed = 416。按 §4.3，该型号现阶段不得走 CLI 回退",
                "head": v600_lines[:14],
                "tail": v600_lines[-4:],
            },
            {
                "name": "missing_port",
                "kind": "synthetic",
                "why": "第二条没有端口列。按 §4.3，条目缺端口时本轮记失败，不用残表结算",
                "text": missing_port,
            },
        ],
    )


# --------------------------------------------------------------------------
# 8. 逐台性能分布（A3 负载仿真的输入）
# --------------------------------------------------------------------------
def _perf_devices(a4: dict) -> list:
    devices = []
    for entry in a4["switches"]:
        devices.append({
            "id": entry["id"],
            "model": entry["model"],
            "tier": entry.get("tier"),
            "mac_source_measured": entry.get("mac_source_measured"),
            "valid_samples": entry["valid"],
            "samples_seconds": entry["samples"],
            # 零有效轮的那台（2797，mac_source=unknown）没有这些统计量。
            # **用 .get 而不是让整个生成器崩在这里**：那台设备「没有样本」本身就是结论，
            # 按 §2.5 既有规定不产出样本、不进 Load。崩掉等于把这条事实抹掉。
            "median": entry.get("median"),
            "p95": entry.get("p95"),
            "max": entry.get("max"),
            "stdev": entry.get("stdev"),
            "rows_per_column": entry["column_rows"],
            "rows_variation": entry["rows_variation"],
            "abandoned": entry["abandoned"],
            "consecutive_timeouts": entry["consecutive_timeouts"],
            "mac_source_mismatch": entry["mac_source_mismatch"],
        })
    return devices


def _perf_summary(devices: list, repeats: int) -> dict:
    with_samples = [d for d in devices if d["valid_samples"] > 0]
    full = [d for d in devices if d["valid_samples"] == repeats]
    return {
        "devices_total": len(devices),
        "devices_with_samples": len(with_samples),
        "devices_full_20": len(full),
        "devices_abandoned": [d["id"] for d in devices if d["abandoned"]],
        "devices_without_samples": [d["id"] for d in devices if d["valid_samples"] == 0],
        "rejected_rounds_total": sum(repeats - d["valid_samples"] for d in devices),
        "sum_p95_all_with_samples": round(sum(d["p95"] for d in with_samples), 3),
        "sum_p95_full_20_only": round(sum(d["p95"] for d in full), 3),
        "load_p60": round(sum(d["p95"] for d in with_samples) / 60.0, 3),
    }


def build_perf() -> dict:
    """真机派生。**两套口径并列**：A4′（定案）与 A4（原始，含已被修正的两条偏差）。

    A3（§15.2 第 2/3 项）要拿每台 `T_round` 的分布去算 `Load = ΣT_p95 / P`。

    ## 为什么必须两套都在（2026-10-16 改）

    上一版只收 A4（`snmp_timeout=4` / `retries=1`），并把它标成「下界」。
    但 2026-10-16 已拍板：`walk_column` 默认改 **`8/1`**，
    **定案依据是 A4′（`a4_fleet_p95_t8r1.json`）的 `Load(P=60)=19.020` / `W_rec=28`**。
    只留 A4 会让 A3 读到一份**已被自己标注为「有选择偏差的下界」的过期数据**——
    夹具在、内容过期，是比「没有夹具」更难发现的坑。

    A4 仍然保留，理由不是怀旧：**那两条偏差本身就是证据**，
    放在一起才能看出「放宽超时后偏差被消除到什么程度」：

    | | A4（4/1） | A4′（8/1） |
    |---|---|---|
    | 有样本台数 | 76（零有效 1 台） | **77（零有效 0 台）** |
    | 满 20 轮台数 | 53 | **64** |
    | 作废轮次 | 108 | **25** |
    | ΣT_p95 | 1077.739 | **1141.2**（+5.9%） |
    | `Load(P=60)` | 17.962 | **19.020** |

    **A4′ 的 `Load` 仍不是可承诺值**，理由换了：作废率从 7.0% 降到 1.6%、
    残差全在慢台（成因是丢包，每跳约 9 秒），且 20 台 P95 > 30 秒、全局最大 55.67 秒。
    """
    a4 = read_json(ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95.json")
    a4p = read_json(ROOT / "test" / "2026-10-14-a-class-test-plan" /
                    "a4_fleet_p95_t8r1.json")
    dev_a4 = _perf_devices(a4)
    dev_a4p = _perf_devices(a4p)
    return envelope(
        "device_observed",
        "全网 77 台 × 20 轮的逐台耗时分布（A4′ 定案口径 + A4 原始口径并列），"
        "供 §15.2 第 2/3 项的负载仿真取用",
        ["test/2026-10-14-a-class-test-plan/a4_fleet_p95_t8r1.json",
         "test/2026-10-14-a-class-test-plan/a4_fleet_p95.json",
         "test/2026-10-14-a-class-test-plan/NOTES.md"],
        method=a4p["method"],
        oid_base=None,
        bias_warning=(
            "**默认口径是 A4′（snmp_timeout=8 / retries=1，2026-10-16 拍板），"
            "不是文件里排在前面的 A4。** A4 是 4/1 口径，作废 108 轮且有一台零有效，"
            "其 Load=17.962 是下界；A4′ 作废降到 25 轮、Load=19.020 才是 §2.5 的依据。"
            "两者都在，是因为那两条向下偏差本身是证据。A4′ 的 Load 也不是可承诺值："
            "残差作废全在慢台（成因是丢包，每跳约 9 秒），"
            "20 台 P95 > 30 秒、全局最大 55.67 秒（COLLECT_TIMEOUT_SEC 定 60 的由来）。"),
        collect={"repeats": a4p["repeats"], "concurrency": a4p["concurrency"],
                 "wall_seconds": a4p["wall_seconds"],
                 "tier_columns": a4p["tier_columns"],
                 "primary": "A4_prime"},
        a4_prime={
            "label": "A4′（定案口径，snmp_timeout=8.0 / snmp_retries=1）",
            "snmp_timeout": a4p.get("snmp_timeout"),
            "snmp_retries": a4p.get("snmp_retries"),
            "wall_seconds": a4p["wall_seconds"],
            "summary": _perf_summary(dev_a4p, a4p["repeats"]),
            "devices": dev_a4p,
        },
        a4_original={
            "label": "A4（原始口径，snmp_timeout=4.0 / snmp_retries=1；已被取代，"
                     "保留作偏差对照）",
            "wall_seconds": a4["wall_seconds"],
            "summary": _perf_summary(dev_a4, a4["repeats"]),
            "summary_note": "`load_p60` 在这里是下界 17.962，**不要拿它当容量值**",
            "devices": dev_a4,
        },
    )


# --------------------------------------------------------------------------
# 9. Trap 接收侧的负例（把回环实测的用例与结论固化成可复用的数据）
# --------------------------------------------------------------------------
def build_trap_negative() -> dict:
    """`device_observed`（本地回环，不碰真机）。

    回环脚本已经把这三件事验过，但结论只留在 `test/2026-10-14-trap-*/NOTES.md`
    与 CHANGELOG 里，**没有可复用的输入**。这里把用例、参数、预期结果记下来，
    接收端写出来之后可以直接照着跑一遍。

    三条负例各自钉住一个「静默失败」：
      - 不装载 MIB → `snmpTrapOID.0` 是数字 OID，**分不出 linkUp 与 linkDown**；
      - engineID 传错 → 口令全对也验签失败（USM 密钥本地化依赖引擎 ID），**静默收不到**；
      - INFORM 传错 engineID → 同样收不到。**「不需要 engineID」是错的说法**，
        正确表述是「只需要配接收端自己那一个」。
    """
    return envelope(
        "device_observed",
        "Trap / INFORM 接收端的三条负例用例与结论（本地回环实测，不碰真机）",
        ["test/2026-10-14-trap-v3-loopback/", "test/2026-10-14-trap-inform/",
         "AGENTS.md"],
        # Trap 接收不涉及 walk_column，`method` 不是 bulk/next。
        # 写成 `walk_not_applicable` 而不是复用某个值，是为了让下游脚本
        # 不会把它当成「这份数据是 GETBULK 采的」。
        method="walk_not_applicable",
        oid_base=None,
        evidence_method="loopback",
        completed=True,
        stop_reason="end_of_column",
        caveat="**这些是回环结论，不是真机 trap。** 真机华为交换机发来的 trap "
               "能否被收下仍未测（阻塞 §21.6 apply 的 1~5 条）",
        cases=[
            {"name": "engine_id_correct", "kind": "trap_v3", "expected": "收到 3 个 varbind",
             "engine_id": "0x80007db034c0ffee0001",
             "asserts": "收到的 snmpTrapOID.0 = 1.3.6.1.6.3.1.1.5.3（linkDown）、"
                        "ifIndex.1 = 7"},
            {"name": "engine_id_absent", "kind": "trap_v3", "expected": "收不到",
             "engine_id": None,
             "asserts": "TRAP 路线的权威引擎是**发送方**，不传就无从本地化"},
            {"name": "engine_id_wrong", "kind": "trap_v3", "expected": "收不到（静默）",
             "engine_id": "0xdeadbeefdeadbeef0002",
             "asserts": "口令全对也验签失败：add_v3_user 里当场 localize_key(masterKey, "
                        "securityEngineId)，RFC 3414 A.2"},
            {"name": "inform_engine_id_absent", "kind": "inform", "expected": "收得到",
             "engine_id": None,
             "asserts": "INFORM 的权威引擎在接收方，默认就是它自己那一个"},
            {"name": "inform_engine_id_wrong", "kind": "inform", "expected": "收不到（静默）",
             "engine_id": "0xdeadbeefdeadbeef0002",
             "asserts": "**照「不需要 engineID」实现成每台填一个，会全网静默失败**"},
            {"name": "no_mib_loaded", "kind": "trap_v3", "expected": "收到，但 OID 是数字",
             "engine_id": "0x80007db034c0ffee0001",
             "asserts": "snmpTrapOID.0 打印成 1.3.6.1.6.3.1.1.4.1.0 → 分不出 linkUp/linkDown。"
                        "**收到未翻译的原始 TrapOID 是接收端的锅，报错放弃处理，别去查设备**"},
        ],
        pysnmp_pitfalls=[
            "OctetString(hexValue=...) 不带 0x 前缀，带了 pyasn1 ValueError",
            "engineID 必须传 OctetString，传裸十六进制字符串会静默本地化算错",
            "varbind 值必须是 pysnmp.proto.rfc1902.Integer，不是 Python int",
            "PySNMP 7 没有 VbString 这个名字",
            "参数名是 securityEngineId，不是 securityName（后者是用户名）",
        ],
    )


# --------------------------------------------------------------------------
# 自检
# --------------------------------------------------------------------------
def selfcheck(fixtures: dict) -> list[str]:
    problems = []
    for name, fx in fixtures.items():
        # **「0 行」必须当场失败，不能靠人眼**。解析器写错一个条件就会静默产出
        # 空表，而空表与「设备没有这张表」在返回值上完全一样——本次就踩了一次
        # （把 V600 的 `179/-/-` 当成 VSI 非空，整份夹具 0 行而自检照样通过）。
        if "rows" in fx and not fx["rows"] and fx["source"]["kind"] != "mixed":
            problems.append(f"{name}: 解析出 0 行，先查解析器再落盘")
        if "cases" in fx and any(
                "rows" in case and not case["rows"] for case in fx["cases"]):
            problems.append(f"{name}: 有 case 解析出 0 行，先查解析器再落盘")
        for row in fx.get("rows", []):
            decoded = _decode_l2mam_index(row["index"])
            if decoded is None:
                problems.append(f"{name}: 解不出来 {row['index']}")
            elif decoded[0] != row["mac"] or decoded[1] != row["vlan"]:
                problems.append(
                    f"{name}: 解出来与行内真值不符 {row['index']} -> {decoded}")
    illegal = fixtures["illegal_mac.json"]
    for entry in illegal["entries"]:
        if _decode_l2mam_index(entry["index"]) is not None:
            problems.append(f"illegal_mac.json: 本该被拒却解出来了 {entry['index']}")

    # getbulk 包边界：**expect_rows 与 expect_crossed_mid 都必须与 packets 自洽**。
    # 手写的期望值会与构造脱节（第一版把下一包的行重复塞进同一包，期望值按
    # 「不重复」写；又按「一次跨列记一次」写 crossed，实际是 5），所以这里从
    # packets 现算一遍。**这复制的是 walk 的计数逻辑，不是产品代码**——
    # 目的是「夹具自洽」，不是「用夹具证明产品代码对」。
    gb = fixtures["getbulk_boundary_synthetic.json"]
    prefix = gb["oid_base"] + "."
    for case in gb["cases"]:
        n_target = sum(1 for packet in case["packets"] for vb in packet
                       if vb["oid"].startswith(prefix))
        if n_target != case["expect_rows"]:
            problems.append(
                f"getbulk_boundary_synthetic.json/{case['name']}: packets 里目标列 "
                f"{n_target} 条，expect_rows 却写 {case['expect_rows']}")
        pending = crossed = 0
        for packet in case["packets"]:
            inside = [vb for vb in packet if vb["oid"].startswith(prefix)]
            if not inside:
                break                      # 整包无目标列 -> 到头
            if len(inside) < len(packet):
                pending = True              # **不复位**，与 walk_column 同
            elif pending:
                crossed += 1
        if crossed != case["expect_crossed_mid"]:
            problems.append(
                f"getbulk_boundary_synthetic.json/{case['name']}: 按 packets 推算 "
                f"crossed_mid_walk={crossed}，却写 {case['expect_crossed_mid']}")
        if not case["packets"]:
            problems.append(f"getbulk_boundary_synthetic.json/{case['name']}: 没有包")
    # 「整包无目标列」那一格是这份夹具存在的理由，必须真的有那种包
    if not any(not any(vb["oid"].startswith(prefix) for vb in packet)
               for case in gb["cases"] for packet in case["packets"]):
        problems.append("getbulk_boundary_synthetic.json: 没有任何「整包无目标列」的包")

    # 真机多轮：至少要有一台出现进出，否则这份夹具等于没采到东西
    obs = fixtures["rounds_sequence_observed.json"]
    changed = [d["switch_id"] for d in obs["devices"]
               if any(df["added"] or df["removed"] for df in d["diffs"])]
    if not changed:
        problems.append("rounds_sequence_observed.json: 没有一台出现 added/removed")
    for device in obs["devices"]:
        for snap in device["snaps"]:
            if not snap["entries"]:
                problems.append(
                    f"rounds_sequence_observed.json/{device['switch_id']}: 有空的快照")
                break

    # 端口映射：必须同时含两棵私有映射列与 BRIDGE 兜底两列
    pm = fixtures["port_map_columns.json"]
    bases = {s["oid_base"] for s in pm["samples"]}
    for needed, why in (
            ("1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2", "2011 私有映射列"),
            ("1.3.6.1.4.1.56813.5.25.42.1.1.1.3.1.2", "56813 私有映射列"),
            ("1.3.6.1.2.1.17.1.4.1.2", "dot1dBasePortIfIndex（真正做换算的那一列）"),
            (MISLABELED_DOT1D_TPPORT, "错标样本 dot1dTpPort")):
        if needed not in bases:
            problems.append(f"port_map_columns.json: 缺 {why}（{needed}）")
    return problems


# --------------------------------------------------------------------------
# 10. 真机派生的多轮 MAC 序列（2026-10-16 新增）
# --------------------------------------------------------------------------
def build_rounds_observed() -> dict:
    """**真机派生**。与 `rounds_sequence.json`（synthetic）并列，不替代它。

    `rounds_sequence.json` 的 MAC 值是真的，**轮的进出是造的**。
    这份把进出也换成真的：10-15 上午那轮 72 台采样里，**5 台在两个以上时间点
    各留了一份完整 FDB 快照**（`test/2026-10-15-56813-sampling/raw/`），
    相邻快照的 added / removed 是**设备真的变了**，不是构造的。

    ## 这份证明不了什么（caveat 写进数据，不靠嘴说）

    - 快照间隔 **3.5–9.5 分钟**，不是周期采集的轮次（60 秒）。
      所以 diff 里**老化与真实变动混在一起**，**不能用来标定 `MAC_AGING_SEC`**。
    - 快照之间隔着 6 分钟量级的其他采集，**不代表产品路径下的连续轮**。
    - 它能证明的是那条更基础的事实：**「上一次还在的 MAC，下一次可能已经不在」**
      在真网上确实发生，且规模不小（见各台 added/removed 计数）。
    """
    raw_dir = ROOT / "test" / "2026-10-15-56813-sampling" / "raw"
    # **只认两棵私有子树的 FDB 端口列，按 `oid_base` 认，不按列名认。**
    # 这不是洁癖：111 的 `fdb_port_private` 这个键名下装的其实是 BRIDGE 兜底列
    # （`…17.4.3.1.2`），索引是 **7 段**（MAC6 + 桥端口），
    # `_decode_l2mam_index` 解不了；按键名取会静默解出 0 行。
    # 私有列的索引才是 9 段（2011）/ 8 段（56813）那种带 VLAN 的形态。
    private_fdb_bases = {
        "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4",
        "1.3.6.1.4.1.56813.5.25.42.2.1.3.1.4",
    }
    by_device: dict[int, list] = {}
    for path in sorted(raw_dir.glob("*.json")):
        sample = read_json(path)
        for key, column in sample.get("columns", {}).items():
            if column.get("oid_base") not in private_fdb_bases or not column.get("rows"):
                continue
            rows = []
            for entry in column.get("values") or []:
                # 元素是 **`[oid, value]` 的列表**，不是字符串。第一版按字符串切，
                # 于是把 `"'…48',"` 当 OID、`'29']` 当值，解出 0 行还不报错。
                oid, value = (entry[0], entry[1]) if isinstance(entry, (list, tuple)) \
                    else (str(entry).split()[0], str(entry).split()[1])
                oid = str(oid)
                if not oid.startswith(column["oid_base"] + "."):
                    continue
                decoded = _decode_l2mam_index(oid[len(column["oid_base"]) + 1:])
                if decoded is None:
                    continue
                mac, vlan, vsi = decoded
                rows.append({"index": oid[len(column["oid_base"]) + 1:],
                             "mac": mac, "vlan": vlan, "vsi": vsi,
                             "ifindex": str(value)})
            if not rows:
                # **0 行必须在这里就炸**：这一列明明 `rows>0`（设备报了几百条），
                # 解出来 0 行只可能是**解析器自己的错**（我第一版就踩了）。
                # 静默落一份 0 行的夹具，比不落更坏——它会让下游以为「这台没有 MAC」。
                raise SystemExit(
                    f"rounds_sequence_observed: {path.name} 的 {key} 报 "
                    f"{column['rows']} 行却解出 0 行 —— 先查解码，"
                    f"**别当成设备没有 MAC**")
            by_device.setdefault(sample["switch_id"], []).append({
                "at": sample["source"]["collected_at"],
                "file": f"test/2026-10-15-56813-sampling/raw/{path.name}",
                "column_key": key,
                "oid_base": column["oid_base"], "method": column["method"],
                "completed": column["completed"], "stop_reason": column["stop_reason"],
                "rows": len(rows), "entries": rows,
            })
            break

    devices = []
    for switch_id, snaps in sorted(by_device.items()):
        snaps.sort(key=lambda s: s["at"])
        if len(snaps) < 2:
            continue
        seen_sets = [{e["mac"] for e in s["entries"]} for s in snaps]
        diffs = []
        for i in range(1, len(snaps)):
            diffs.append({
                "between": [snaps[i - 1]["at"], snaps[i]["at"]],
                "added": sorted(seen_sets[i] - seen_sets[i - 1]),
                "removed": sorted(seen_sets[i - 1] - seen_sets[i]),
                # 「离开后又回来」＝flap 的真机样本。真机上跨 6 分钟还能回来，
                # 说明 **flap 的时间尺度比老化阈值短得多**，阈值判据必须容忍它。
                "returned": sorted(seen_sets[i - 1] & seen_sets[i]) if i >= 2 else [],
            })
        devices.append({
            "switch_id": switch_id,
            "snaps": snaps,
            "diffs": diffs,
            "mac_union": len(set().union(*seen_sets)),
        })

    if not devices:
        raise SystemExit("rounds_sequence_observed: 一台都没有 >=2 个时间点，"
                         "先查 raw/ 目录，别当成设备不变")

    return envelope(
        "device_observed",
        "真机派生的相邻抓取 MAC 集合演进（进出不是造的），5 台 × 2–3 个时间点",
        [f"test/2026-10-15-56813-sampling/raw/"],
        oid_base=None,
        method="bulk",
        caveat=(
            "**轮次不是周期采集的轮次**：快照间隔 3.5–9.5 分钟，"
            "diff 里的老化与真实变动混在一起，**不能用来标定 MAC_AGING_SEC**。"
            "它证明的是「上一次还在的 MAC 下一次可能已经不在」在真网上确实发生。"
            "`rounds_sequence.json`（synthetic）那份 8 轮才是用来跑结算判据的——"
            "两份互补，不要用这份去验 `miss_rounds` 的阈值公式。"),
        devices=devices,
    )


# --------------------------------------------------------------------------
# 11. 端口映射列（真机，2026-10-16 新增）
# --------------------------------------------------------------------------
MAP_COLUMNS = {
    "map_ifindex_private": "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.2",   # hwL2IfPortIfIndex
    "map_ifindex_56813":   "1.3.6.1.4.1.56813.5.25.42.1.1.1.3.1.2",   # 同后缀，另一棵子树
    "bridge_port_std":     "1.3.6.1.2.1.17.1.4.1.1",                  # dot1dBasePort
    "bridge_ifindex_std":  "1.3.6.1.2.1.17.1.4.1.2",                  # dot1dBasePortIfIndex
}
# **这一列在 10-15 上午那批文件里被标成了 `base_port_ifindex_std`，
# 而它的 OID 是 `…17.4.4.1.1` = `dot1dTpPort`（值本来就是 ifIndex，恒等是正常的），
# 真正的 `dot1dBasePortIfIndex` 是 `…17.1.4.1.2`。**
# **同名不同 OID 是本仓库第 5 次同款 OID 错误的温床**，所以这里按 oid_base 取、不按名字取，
# 并且把两个名字与真身都写进数据。
MISLABELED_DOT1D_TPPORT = "1.3.6.1.2.1.17.4.4.1.1"


def build_port_map() -> dict:
    """**真机**。两棵私有映射列与 BRIDGE 兜底两列的逐条 varbind。

    为什么需要它：B2/N1 已经证明全网 76 台、2,423 个公共索引**逐值 0 不符**，
    但那是**结论**，离线要写 `桥端口号 → ifIndex` 与 `二层接口号 → ifIndex`
    两个换算函数的测试，需要的是**原始索引与值本身**。

    **顺带留一个「错标的列」样本**：见 `MISLABELED_DOT1D_TPPORT`。
    """
    picks = {}
    for sub in ("raw", "raw_n1"):
        for path in sorted((ROOT / "test" / "2026-10-15-56813-sampling" / sub)
                           .glob("*.json")):
            sample = read_json(path)
            group = sample.get("group")
            for key, column in sample.get("columns", {}).items():
                if key in MAP_COLUMNS and column.get("rows"):
                    picks.setdefault(f"{group}:{key}", {
                        "switch_id": sample["switch_id"], "group": group,
                        "db_firmware": sample["db_firmware"],
                        "file": f"test/2026-10-15-56813-sampling/{sub}/{path.name}",
                        "oid_base": column["oid_base"], "method": column["method"],
                        "completed": column["completed"],
                        "stop_reason": column["stop_reason"],
                        "rows": column["rows"], "values": column["values"],
                    })
                elif (column.get("oid_base") == MISLABELED_DOT1D_TPPORT
                        and column.get("rows")):
                    picks.setdefault("mislabelled:dot1dTpPort", {
                        "switch_id": sample["switch_id"], "group": group,
                        "db_firmware": sample["db_firmware"],
                        "file": f"test/2026-10-15-56813-sampling/{sub}/{path.name}",
                        "oid_base": column["oid_base"], "method": column["method"],
                        "rows": column["rows"], "values": column["values"],
                        "why": ("**这个名字是错的**：它是 dot1dTpPort（值本来就是 ifIndex，"
                                "与索引恒等），不是 dot1dBasePortIfIndex。"
                                "同批文件里的 `bridge_ifindex_std` 才是后者。"),
                    })
    samples = []
    for name, entry in sorted(picks.items()):
        entry = dict(entry)
        entry["column"] = name.split(":")[-1]
        entry["tree"] = name.split(":")[0]
        entry["truth"] = {
            "map_ifindex_private": "hwL2IfPortIfIndex（2011 子树，二层接口号 → ifIndex）",
            "map_ifindex_56813": "hwL2IfPortIfIndex（56813 子树，**没有公开 MIB**，"
                                 "按 2011 同构推断——这份真机值是该推断的首个成规模证据）",
            "bridge_port_std": "dot1dBasePort（索引 = 桥端口，值 = 桥端口号）",
            "bridge_ifindex_std": "dot1dBasePortIfIndex（**桥端口号 → ifIndex 真正换算的那一列**）",
            "dot1dTpPort": "dot1dTpPort（**名字被标错的那一列**，见 why）",
        }.get(entry["column"], "")
        samples.append(entry)
    if not samples:
        raise SystemExit("port_map_columns: 一列都没取到，先查 sampling 目录结构")

    return envelope(
        "device_observed",
        "端口映射四列的逐条 varbind（两棵私有映射列 + BRIDGE 兜底两列 + 一份错标样本）",
        ["test/2026-10-15-56813-sampling/raw/", "test/2026-10-15-56813-sampling/raw_n1/",
         "test/2026-10-14-gap-list/NOTES.md"],
        oid_base=None, method="bulk",
        caveat=("**按 `oid_base` 认列，不要按 `column` 名字认。** "
                "`mislabelled:dot1dTpPort` 那份的值与索引恒等，"
                "拿它当 dot1dBasePortIfIndex 会让换算函数「看起来通过」——"
                "恒等映射对任何换算都是恒真的。"),
        samples=samples,
    )


# --------------------------------------------------------------------------
# 12. GETBULK 包边界（**合成**，2026-10-16 新增）
# --------------------------------------------------------------------------
def build_getbulk_boundary(source: dict) -> dict:
    """**合成**，但形状照真机：GETBULK 一个包会把下一列的 varbind 混进来。

    ## 为什么必须是合成

    盘上**没有任何包级原始响应**——10-15 的 raw 存的是 walk 之后的聚合结果
    （`values` 是已按列挑过的 `(oid, value)` 列表），**包边界信息已经丢了**。
    AGENTS.md 把「205 行读成 192 行」列为本仓库最高频的坑，
    它的根因就是「一个包内混列」这件事，**而离线没有任何东西能验它**。

    所以这份是按实测过的形状造的：**目标列 + 同表下一列**（`hwdbDynFdbEntry`
    里 FDB 端口列的相邻列就是 entry 的其他列）。**它验的是代码走没走对分支，
    不证明设备真会那样回包。**

    ## 四个判据各自对应一种实现错误

    | case | 形状 | 天真的写法会怎样 |
    |---|---|---|
    | `clean` | 每包都在目标列内 | 无（全绿） |
    | `cross_at_tail` | 最后一包越到表尾之后 | **拿整包最后一个当游标** → 下一轮从错的地方起步 |
    | `cross_mid_then_back` | 中途一包混列，下一包又回到本列 | `crossed_mid_walk` 永远算成 0，**指标失去信息** |
    | `target_absent_in_packet` | 一个包里一个目标列的 varbind 都没有 | **误判到头** → 残表当整表 |
    """
    rows = source["rows"]
    base = BASE_2011
    # 与 FDB 端口列**同 entry** 且 OID **更大**的相邻列。
    # `HwdbDynFdbEntry` 的九个子列（对着 `vendor/mibs/huawei/HUAWEI-L2MAM-MIB` 核）：
    #   1 hwDynFdbMac / 2 hwDynFdbVlanId / 3 hwDynFdbVsiName / **4 hwDynFdbPort（目标列）**
    #   5 hwDynFdbAtmPort / 6 hwDynFdbVpi / 7 hwDynFdbVci / 8 hwDynFdbRowstatus / 9 …
    # **必须取比目标列大的那个**：GETBULK 按 OID 序返回，混进来的东西因此排在其后，
    # 这才是真机上「包尾越列」的形状。我第一版取了 `.1.3`（VsiName，比目标列**小**），
    # 被 `test_sibling_column_is_a_different_larger_column` 当场判出——写完就该跑断言。
    sibling_base = "1.3.6.1.4.1.2011.5.25.42.2.1.3.1.5"      # hwDynFdbAtmPort
    repetitions = 64
    indices = [r["index"] for r in rows]

    def packets(cross_at: int | None) -> list:
        """把整列切成 repetitions 个一包，并按需掺入相邻列的 varbind。

        混列 varbind 排在目标列那些**之后**（GETBULK 按 OID 序返回，下一列的 OID 更大）。
        **不额外追加下一包的行**——那会造成同一 OID 出现两次，
        `expect_rows` 就与 `packets` 对不上（我第一版正是这么写的）。
        """
        out, per = [], repetitions
        for start in range(0, len(indices), per):
            chunk = indices[start:start + per]
            packet = [{"oid": f"{base}.{i}", "value": "12"} for i in chunk]
            is_last = start + per >= len(indices)
            if cross_at is not None and ((is_last and cross_at == "tail")
                                          or (not is_last and start // per == cross_at)):
                packet += [{"oid": f"{sibling_base}.{i}", "value": "mac-bytes"}
                           for i in chunk[:3]]
            out.append(packet)
        return out

    cases = [
        {"name": "clean", "kind": "no_cross",
         "why": "每包都在目标列内；walk 应一次走到底、crossed_mid_walk = 0",
         "packets": packets(None), "expect_rows": len(indices),
         "expect_completed": True, "expect_crossed_mid": 0},
        {"name": "cross_at_tail", "kind": "cross_at_tail",
         "why": "最后一包越过表尾（**RFC 3416 §4.2.3 的正常行为**）；"
                "游标必须取包内**最后一个目标列 varbind**，不能取整包最后一个",
         "packets": packets("tail"), "expect_rows": len(indices),
         "expect_completed": True, "expect_crossed_mid": 0},
        {"name": "cross_mid_then_back", "kind": "cross_mid_then_back",
         "why": "中途一包越列、之后又回到本列。**期望值是 5 而不是 1**，"
                "因为 `crossed_mid_walk` 的 `pending_cross` 一旦置位**不复位**——"
                "一次跨列之后，后面每个「全在本列」的包各记一次。"
                "这不是 bug，是该指标语义的直接后果（AGENTS.md 的定义就是"
                "「某包越了列、而后面的包里又出现本列的行」）；"
                "但它意味着**这个数字不能当事件数用**。"
                "表尾那次不算在内：每次成功 walk 都必然有一次，"
                "算进去它就恒 ≥1、携带不了任何信息。",
         "packets": packets(1), "expect_rows": len(indices),
         "expect_completed": True, "expect_crossed_mid": 5},
        {"name": "target_absent_in_packet", "kind": "target_absent_in_packet",
         "why": "整包都没有目标列 —— 判「到头」；**这里 rows 必然小于整表**，"
                "completed=True 但内容是残表，正是最容易出事的一格",
         # **丢的不是 5 行，是整个最后一包**（`len(indices) % repetitions` 行）。
         # 我第一版按「换掉最后 5 个」写 expect=411，被自检当场判不一致——
         # 手写期望值就是这样，会和构造悄悄脱节。
         "packets": packets(None)[:-1] + [[
             {"oid": f"{sibling_base}.{i}", "value": "mac-bytes"}
             for i in indices[len(indices) - len(indices) % repetitions:]]],
         "expect_rows": len(indices) - len(indices) % repetitions,
         "expect_completed": True, "expect_crossed_mid": 0},
    ]
    return envelope(
        "synthetic",
        "GETBULK 包边界四种形态（混列 / 表尾越界 / 中途跨列 / 整包无目标列）",
        ["test/2026-10-12-device-verify/fdb_snmp_now.json", "AGENTS.md"],
        oid_base=base, method="bulk",
        repetitions=repetitions,
        sibling_base=sibling_base,
        caveat=("**合成**。盘上没有任何包级原始响应（raw 存的是 walk 之后的聚合结果，"
                "包边界已丢），所以这四个包序列是按实测过的形状造的。"
                "它验代码走没走对分支，**不证明设备真会那样回包**。"
                "`target_absent_in_packet` 那个 case 的 `completed` 仍是 True —— "
                "**这正是要点：返回值上区分不了「表就这么小」与「这包没读到」**。"),
        cases=cases,
    )


def main() -> int:
    fixtures = {}
    f2011 = build_l2mam_2011()
    fixtures["l2mam_2011_full.json"] = f2011
    fixtures["l2mam_56813_full.json"] = build_l2mam_56813(f2011)
    fixtures["l2mam_v600_8seg.json"] = build_v600_8seg()
    fixtures["rounds_sequence.json"] = build_rounds(f2011)
    fixtures["partial_walk.json"] = build_partial(f2011)
    fixtures["illegal_mac.json"] = build_illegal()
    fixtures["cli_negative.json"] = build_cli_negative()
    fixtures["perf_per_device.json"] = build_perf()
    fixtures["trap_negative.json"] = build_trap_negative()
    fixtures["rounds_sequence_observed.json"] = build_rounds_observed()
    fixtures["port_map_columns.json"] = build_port_map()
    fixtures["getbulk_boundary_synthetic.json"] = build_getbulk_boundary(f2011)

    problems = selfcheck(fixtures)
    for name, fx in fixtures.items():
        size = write_json(name, fx)
        print(f"  {name:28s} {size/1024:7.1f} KB  kind={fx['source']['kind']}")

    if problems:
        print("\n自检失败：")
        for line in problems[:20]:
            print("  " + line)
        return 1
    total = sum(len(fx.get("rows", [])) for fx in fixtures.values())
    print(f"\n自检通过：{total} 行索引全部能被 _decode_l2mam_index 解回原值；"
          f"非法样本 {len(fixtures['illegal_mac.json']['entries'])} 条全部被拒。")
    print(f"落盘目录：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())