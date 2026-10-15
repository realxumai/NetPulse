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
def build_perf() -> dict:
    """真机派生。把 272 KB 的原始探针输出压成仿真真正要用的字段。

    A3（§15.2 第 2/3 项）要拿每台 `T_round` 的分布去算 `Load = ΣT_p95 / P`，
    直接读原始 JSON 有两个坏处：它带坏列名（已由 `repair_a4_labels.py` 修掉），
    而且字段里混着探针内部状态。这里只留仿真要用的，并**把两条向下偏差写进正文**：

      ① PySNMP 超时硬编码 4 秒/1 重试，撞超时的是**慢轮** → `T_p95` 系统性偏低；
      ② 「满 20 个有效样本」是**选择偏差**，慢台更难凑满 → 满轮样本里只有快设备。
         53 台满轮口径 `ΣT_p95` 只有全量 76 台的 23.7%。

    所以 `Load` 是**下界**，仿真可以拿它当下界，但**不得**把它当成可承诺的容量值。
    """
    a4 = read_json(ROOT / "test" / "2026-10-14-a-class-test-plan" / "a4_fleet_p95.json")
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
    with_samples = [d for d in devices if d["valid_samples"] > 0]
    full = [d for d in devices if d["valid_samples"] == a4["repeats"]]
    return envelope(
        "device_observed",
        "A4 全网 77 台 × 20 轮的逐台耗时分布，供 §15.2 第 2/3 项的负载仿真取用",
        ["test/2026-10-14-a-class-test-plan/a4_fleet_p95.json",
         "test/2026-10-14-a-class-test-plan/NOTES.md"],
        method=a4["method"],
        oid_base=None,
        bias_warning=(
            "Load 是下界，不是可承诺值。两条向下偏差叠加：① 硬编码 4 秒超时作废的是慢轮；"
            "② 「满 20 个有效样本」是选择偏差，慢台更难凑满。"
            f"本文件里 {len(full)} 台满 20 轮、{len(with_samples)} 台有样本，"
            "两者的 ΣT_p95 差约 4.2 倍。"),
        collect={"repeats": a4["repeats"], "concurrency": a4["concurrency"],
                 "wall_seconds": a4["wall_seconds"],
                 "tier_columns": a4["tier_columns"]},
        summary={
            "devices_total": len(devices),
            "devices_with_samples": len(with_samples),
            "devices_full_20": len(full),
            "devices_abandoned": [d["id"] for d in devices if d["abandoned"]],
            "devices_without_samples": [d["id"] for d in devices if d["valid_samples"] == 0],
            "sum_p95_all_with_samples": round(sum(d["p95"] for d in with_samples), 3),
            "sum_p95_full_20_only": round(sum(d["p95"] for d in full), 3),
            "load_p60_lower_bound": round(
                sum(d["p95"] for d in with_samples) / 60.0, 3),
        },
        devices=devices,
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
    return problems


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