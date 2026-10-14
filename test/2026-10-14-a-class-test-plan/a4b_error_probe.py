"""A4-B：把 `stop_reason='error'` 的**原文**抓出来，并核对 A4 用的两个可疑 OID。2026-10-14。

## 一、A4 最大的信息缺口：探针把 error 原文丢了

A4 全网 77 台 x 20 轮跑完，有 **108 / 1540 轮（7.0%）被作废**，原因分布：

    ARP:error             52 次 / 19 台
    端口 PVID:error        31 次 / 14 台
    接口名 ifName:error    21 次 / 14 台
    接口状态 ifOperStatus:error  4 次 /  4 台
    端口状态:timeout       0 次          <- **一条超时都没有**

**先纠正我自己的一个推断**：跑的过程中我看着「作废轮次耗时更长」以为是被
90 秒单轮预算掐掉的，**实测推翻了它——零条 timeout，全是 error**。
所以「加大预算重跑」这个方案对 108 次作废**一条都治不了**。

**而探针把最关键的信息丢了**：`one_round` 里
`"reason": f"{label}:{r['stop_reason']}"` **只记了列名和 stop_reason，
没记 `r['error']` 的原文**。于是现在只能知道「失败了」，不知道「为什么失败」。

**error 原文决定处置，六种可能对应六种做法**：

| error 原文 | 含义 | 处置 |
|---|---|---|
| `RequestTimedOut` / `No SNMP response` | 响应慢或丢包 | 调 retries 或 GETNEXT 兜底，**不是设备缺陷** |
| `authorizationError` | 视图/权限 | **现场配置问题**，产品不该重试到死 |
| `noSuchName` / `noSuchObject` | 该列这台没有 | **口径错了**，这台不该读这一列 |
| `Response too big` | GETBULK repetitions 太大 | 调参数即可，与设备无关 |
| `GenErr` / `parseError` | 设备返回乱码 | **设备固件问题**，要进固件白名单 |
| 空 / 其它 | 未归类 | **如实记下，不要替它编一个解释** |

**不能拿「失败率 7%」这个数字直接当设备缺陷，也不能当探针问题，两者都还没排除。**

## 二、核对 OID：A4 的四个 OID 全部正确（这里差点自己造出一个假缺陷）

写这个脚本时按 AGENTS.md「OID 必须对着 `vendor/mibs` 原文核」去核 A4 用的 OID。
**但核之前我先在心里填了「A4 用的是 `1.3.6.1.2.1.4.20.1.1`」**，
于是「核对」实际变成了确认自己的印象——用 MIB 原文去校验一个记忆，
而那个记忆本来就是猜的。结果差点把 A4 与 `walk_column` 判成有缺陷，
并据此写下「第 6、7 次 OID 错误」。

**实际去读 `a4_fleet_p95.py` 的常量定义（L80-84）才发现 A4 写的是**：

    ARP  = "1.3.6.1.2.1.4.22.1.2"        -> ipNetToMediaPhysAddress  对
    PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"  -> dot1qPvid                对
    IF_NAME / IF_OPER                    -> 与原文一致

**四个全对。** 本脚本里的 `ARP(原文MAC列)` 恰好就是 A4 真正在用的那一列，
它实测 20–22 行、值是 6 字节 MAC，与 A4 记录的 20/22 行**完全吻合**——
**这个吻合本身就是「A4 的 ARP OID 没错」的反证，当时没被利用**；
反过来，本脚本那个 `ARP(A4用的)=1.3.6.1.2.1.4.20.1.1` 是我编出来的标签，
它实测只有 2 行、值是 `127.0.0.1`，与 A4 毫无关系。

**教训两条**：
① **核对代码时，「我以为它是这样」不能当输入。** 先读代码、再比 MIB，
   顺序反了就是在给自己的记忆做校验和——而记忆正是最容易错的那一项。
② **行数吻合是最快的反证。** 两个来源给出同一个数（20/22 行），
   本该立刻否掉「A4 读错列」这个假设，我却先下结论再去核代码。

这次没造成污染，**只因为在写进 V7 之前去读了 A4 的常量**——
写规格前的那一次核实，比写完之后再核实便宜得多。
（第一次报告里我把这条说成「A4 用了错 OID」，是错的，已撤回。）

### 仍然成立的两条独立结论

1. **`1.3.6.1.2.1.4.20.1.1` 不是 ARP 的 MAC 列**：实测只返回 2 行、
   值 `127.0.0.1`（IpAddress 形态），而 `…4.22.1.2` 返回 20–22 行 6 字节 MAC。
   将来谁要用 ARP 表，取 `…4.22.1.2`。
2. **`error` 的原文是 `No SNMP response received before timeout`**（见下 §三）。

## 三、口径：为什么挑这三台

- **2882**：`PVID:error` 5 次（全网最多）、`valid=9/20`（全网最差），
  且它正是走 **③ BRIDGE 兜底**的 4 台之一——两个异常叠在一台上，最容易复现。
- **2881**：`ARP:error` 3 次 + `ifName:error` 3 次 + `ifOperStatus:error` 1 次，
  单台作废 7 次，列覆盖最广。
- **2877**：每列各 1–2 次、`valid=18/20`（几乎全好）作**对照**——
  如果同一列在它上面也偶发，说明是普遍现象而不是这两台的个别状态。

**只读**。并发 3（教训 7：并发 4 曾挤掉一台）。全程不 save、不发任何 SET。
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import time
import collections

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-14-a-class-test-plan"
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402
from netpulse.mac_probe import _userdata  # noqa: E402
from netpulse.snmp_walk import walk_column  # noqa: E402

# 每个测两个 OID。**标签已于 2026-10-14 更正**：第一版的标签是错的——
# 它把 `1.3.6.1.2.1.4.20.1.1` 标成「A4 用的」，而那个 OID 其实是当时凭印象编进去的，
# 与 A4 无关（A4 用的是 `1.3.6.1.2.1.4.22.1.2`）。现在按「实际是什么」标。
COLUMNS = [
    ("ARP(4.20.1.1 非MAC列)", "1.3.6.1.2.1.4.20.1.1"),
    ("ARP(A4真正用的)",        "1.3.6.1.2.1.4.22.1.2"),
    ("PVID(华为私有表)",        "1.3.6.1.4.1.2011.5.25.42.1.1.1.3.1.4"),
    ("PVID(A4真正用的)",       "1.3.6.1.2.1.17.7.1.4.5.1.1"),
    ("ifName",                 "1.3.6.1.2.1.31.1.1.1.1"),
    ("ifOperStatus",           "1.3.6.1.2.1.2.2.1.8"),
]

TARGETS = [2882, 2881, 2877]
ROUNDS = 20

LOG = HERE / "a4b_progress.log"


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def load_targets():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd")
                      .read_text(encoding="utf-8").strip())
    out = {}
    with Session(eng) as s:
        for sw in s.scalars(select(Switch).order_by(Switch.id)).all():
            if sw.id in TARGETS and sw.is_active:
                out[sw.id] = (
                    _probe_credentials(keys, sw),
                    {"ip": str(sw.ip_address), "model": sw.model,
                     "name": sw.name,
                     "last": sw.ip_address.rsplit(".", 1)[-1]},
                )
    return out


async def one_walk(creds, base):
    """**完整**返回 walk_column 的 report——error 原文是这次的全部目的。"""
    t0 = time.perf_counter()
    try:
        rows, rep = await walk_column(creds, _userdata(creds), base,
                                      method="bulk", timeout=30.0)
    except Exception as exc:  # noqa: BLE001
        return {"completed": False, "stop_reason": "exception",
                "error": f"{type(exc).__name__}: {exc}", "rows": 0,
                "requests": 0, "crossed_mid_walk": 0, "sample": [],
                "seconds": round(time.perf_counter() - t0, 3)}
    return {"completed": bool(rep["completed"]),
            "stop_reason": rep["stop_reason"],
            "error": rep["error"],
            "rows": len(rows),
            "requests": rep["requests"],
            "crossed_mid_walk": rep["crossed_mid_walk"],
            # 值样例：判定「读的到底是 MAC 还是 ifIndex」的唯一硬证据
            "sample": [(str(o), str(v)) for o, v in rows[:3]],
            "seconds": round(time.perf_counter() - t0, 3)}


async def probe(sid: int, creds: dict, meta: dict, sem) -> dict:
    async with sem:
        log(f"START [{sid}] {meta['ip']} {meta['model']}  "
            f"{ROUNDS} 轮 x {len(COLUMNS)} 列")
        runs = []
        for i in range(ROUNDS):
            row = {"round": i + 1}
            for label, base in COLUMNS:
                r = await one_walk(creds, base)
                r["label"] = label
                runs.append(r)
                row[label] = {"completed": r["completed"],
                              "stop_reason": r["stop_reason"],
                              "error": r["error"], "rows": r["rows"],
                              "seconds": r["seconds"]}
            bad = [l for l, _ in COLUMNS if not row[l]["completed"]]
            if bad or (i + 1) % 5 == 0:
                log(f"  [{sid}] 轮 {i + 1}/{ROUNDS} "
                    f"{'失败: ' + ', '.join(bad) if bad else '全部 completed'}")
        log(f"DONE  [{sid}] 共 {len(runs)} 次 walk")
        return {"id": sid, **meta, "runs": runs}


async def main() -> int:
    tg = load_targets()
    sem = asyncio.Semaphore(3)
    t0 = time.perf_counter()
    results = await asyncio.gather(*[probe(i, *tg[i], sem) for i in sorted(tg)])
    secs = time.perf_counter() - t0

    out: dict = {"rounds": ROUNDS, "columns": COLUMNS, "targets": TARGETS,
                 "seconds": round(secs, 1), "per_switch": {}}
    grand = collections.Counter()
    col_grand = collections.defaultdict(lambda: {"walks": 0, "failed": 0,
                                                  "rows": collections.Counter()})
    for res in results:
        runs = res["runs"]
        fails = [r for r in runs if not r["completed"]]
        by_col = collections.Counter(r["label"] for r in fails)
        errs = collections.Counter(str(r["error"]) for r in fails)
        out["per_switch"][str(res["id"])] = {
            "meta": {k: v for k, v in res.items() if k != "runs"},
            "walks": len(runs), "failed": len(fails),
            "failed_by_column": dict(by_col),
            "error_texts": dict(errs),
            "runs": runs,
        }
        grand.update(errs)
        for r in runs:
            g = col_grand[r["label"]]
            g["walks"] += 1
            if not r["completed"]:
                g["failed"] += 1
            g["rows"][r["rows"]] += 1

        print("\n" + "=" * 90)
        print(f"[{res['id']}] {res['ip']}  {res['model']}")
        print(f"  walk {len(runs)} 次，失败 {len(fails)}"
              f"（{len(fails) / len(runs) * 100:.1f}%）")
        if fails:
            print(f"  按列失败次数: {dict(by_col)}")
            print("  **error 原文**（A4 丢掉的就是这个）:")
            for e, n in errs.most_common():
                print(f"     {n:>3} x {e}")

    print("\n" + "=" * 90)
    print("三台合计：每列的完成率 / 行数分布 / 值样例")
    print("=" * 90)
    for label, _ in COLUMNS:
        g = col_grand[label]
        rate = (g["walks"] - g["failed"]) / g["walks"] * 100 if g["walks"] else 0
        rows_desc = ", ".join(f"{r}行x{c}" for r, c in
                              g["rows"].most_common(4))
        print(f"  {label:<16} 完成率 {rate:5.1f}%  行数分布: {rows_desc}")
        # 值样例：判定读到的是 MAC 还是 ifIndex
        for res in results:
            for r in res["runs"]:
                if r["label"] == label and r["sample"]:
                    print(f"      样例[{res['id']}] {r['sample'][0]}")
                    break
            else:
                continue
            break

    print("\n" + "=" * 90)
    print("全网（三台）error 原文汇总")
    print("=" * 90)
    if not grand:
        print("  **三台都没能复现 error** -> 说明 A4 的 error 不是稳定可复现的，")
        print("     不能用本脚本定性，要换成延长轮次或换并发条件再测")
    for e, n in grand.most_common():
        print(f"  {n:>3} x {e}")

    (HERE / "a4b_error_probe.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"已落 {HERE.name}/a4b_error_probe.json（耗时 {secs:.0f}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))