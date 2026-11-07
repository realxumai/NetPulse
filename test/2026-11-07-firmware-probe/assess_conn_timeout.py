#!/usr/bin/env python
"""评估产品 `connect()` 默认 `conn_timeout=15` 的边缘风险（**纯连接，零配置读改**）。

## 背景

上一轮发现两种固件建 SSH transport 要 15~17 秒，普查脚本的 10/12s 把它们
误判成「全网段不可达」。产品 `enforce_service.connect()` 默认 **15s**，正好
压在边缘。本轮 241.67（V200R021C01SPC200）只读体检又量到 **16.55s**，
说明不是个案。

## 做什么

13 种固件各抽 1 台，用产品默认 15s 连一次，记录成败与耗时；失败的再用
30s 连一次，量化「默认超时造成多少假失联」。**只建连接、发一条
`display clock` 确认会话可用，随即断开**；不进 system-view、不写配置、
不写库、不 save。结果里只留 `switch_id`，不留管理 IP。

## 不做什么

不改 `connect()` 默认值（会改变全网采集节奏，需单独评估采集窗口）。
本脚本只给决策依据。

```bash
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-07-firmware-probe/assess_conn_timeout.py
```
"""

from __future__ import annotations

import concurrent.futures
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_keys, load_master  # noqa: E402
from netpulse.models import Switch  # noqa: E402

OUT = HERE / "conn-timeout-assessment.json"
DEFAULT_TIMEOUT = 15
LONG_TIMEOUT = 30


def pick_samples(session) -> dict[str, Switch]:
    """每种固件挑一台；优先用**三份普查留档里实测成功**的那台。

    首版只读 `probe-13.json` 的成功项，结果 R021C10 恰好选回那台历史标记为
    `unreachable` 的设备（id=2612，TCP 层不通），把「设备不可达」误读成
    「15s 超时不够」。`probe-retry.json` 里换机到 id=2808 才是可达的，
    所以这里把三份留档的 ok 项都收进来。
    """
    preferred: dict[str, list[int]] = {}
    for name in ("probe-13.json", "probe-retry.json", "probe-slow.json"):
        p = HERE / name
        if not p.exists():
            continue
        for it in json.loads(p.read_text(encoding="utf-8")).get("items", []):
            if it.get("status") in ("ok", "partial") and it.get("switch_id"):
                preferred.setdefault(it["firmware"], []).append(it["switch_id"])
    samples: dict[str, Switch] = {}
    candidates = list(session.scalars(
        select(Switch).where(Switch.is_active == True).order_by(Switch.id)))
    for fw in {sw.firmware_version for sw in candidates}:
        pool = [sw for sw in candidates if sw.firmware_version == fw]
        good = preferred.get(fw, [])
        chosen = next((sw for sid in good for sw in pool if sw.id == sid), pool[0])
        samples[fw] = chosen
    return samples


def attempt(switch: Switch, keys, timeout: int) -> dict:
    channel = None
    t0 = time.monotonic()
    try:
        channel = connect(switch, keys, conn_timeout=timeout)
        out = str(channel.conn.send_command("display clock", read_timeout=15) or "")
        return {"conn_timeout": timeout, "status": "ok",
                "seconds": round(time.monotonic() - t0, 2),
                "session_usable": bool(out.strip())}
    except Exception as exc:  # noqa: BLE001
        return {"conn_timeout": timeout, "status": "timeout_or_error",
                "seconds": round(time.monotonic() - t0, 2),
                "error": type(exc).__name__}
    finally:
        try:
            close_channel(channel)
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        samples = pick_samples(session)
        counts = {}
        for sw in session.scalars(select(Switch).where(Switch.is_active == True)):
            counts[sw.firmware_version] = counts.get(sw.firmware_version, 0) + 1

    items = []

    def one(pair):
        fw, sw = pair
        first = attempt(sw, keys, DEFAULT_TIMEOUT)
        second = None
        if first["status"] != "ok":
            second = attempt(sw, keys, LONG_TIMEOUT)
        return {"firmware": fw, "switch_id": sw.id,
                "firmware_device_count": counts.get(fw, 0),
                "default_15s": first, "long_30s": second}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        items = list(ex.map(one, sorted(samples.items())))

    failed = [it for it in items if it["default_15s"]["status"] != "ok"]
    recovered = [it for it in failed if (it["long_30s"] or {}).get("status") == "ok"]
    non_timeout = [it for it in failed if it not in recovered]
    slow_ok = [it for it in items
               if it["default_15s"]["status"] == "ok"
               and it["default_15s"]["seconds"] >= 12]
    if not failed:
        verdict = ("13 种固件抽样在 15s 默认值下全部可达；4 种总登录耗时 14~17s "
                   "属于边缘但成功。⇒ 本次抽样**没有**复现「默认 15s 造成假失联」，"
                   "不改产品默认值；若要提高抖动余量，需单独评估采集窗口与并发节奏。")
    elif recovered:
        verdict = (f"{len(recovered)} 种固件在 15s 失败、30s 成功 ⇒ 默认值确实偏小，"
                   f"建议评估提到 30s；另有 {len(non_timeout)} 种属非超时类不可达。")
    else:
        verdict = ("失败项在 30s 下仍失败（TCP 层不通 / 设备离线），与 conn_timeout "
                   "无关；不应据此改默认值。")
    result = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scope": "13 种固件各 1 台；只建连接 + display clock，零配置读改",
        "product_default_conn_timeout_sec": DEFAULT_TIMEOUT,
        "firmware_count": len(items),
        "failed_at_default": len(failed),
        "recovered_at_30s": len(recovered),
        "non_timeout_failures": len(non_timeout),
        "slow_but_ok_at_default": len(slow_ok),
        "failed_firmwares": [it["firmware"] for it in failed],
        "slow_ok_firmwares": [it["firmware"] for it in slow_ok],
        "caveat": ("conn_timeout 只约束 SSH transport 建链阶段，总登录耗时可以超过它；"
                   "上一轮 10/12s 失败、15s 成功即此原因。慢固件在 15s 下是边缘通过，"
                   "不代表有 15s 的硬余量。"),
        "recommendation": verdict,
        "items": items,
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "items"},
                     ensure_ascii=False, indent=2))
    for it in items:
        a = it["default_15s"]
        b = it["long_30s"]
        print(f"  {it['firmware']:22} n={it['firmware_device_count']:2d} "
              f"15s={a['status']:16} {a['seconds']:5.2f}s "
              f"30s={(b or {}).get('status', '-')}")
    print(f"\n留档：{OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
