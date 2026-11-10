"""`port_name` 补名的真机端到端验收（2026-11-10）。

## 要验什么

`trap_listener` 已重启（加载了 `Snapshot.name_by_port`）。本脚本对 319
（`V100R006C05` / S2700）的 `Ethernet0/0/1`（ifIndex=5）做一次
`shutdown → undo shutdown`，中断窗口约 15 秒，然后只看**新产生的** trap 行：

- `port_name` 是否被台账补上（`V100R006C05` 不发 `ifDescr`，历史 #59/#60 全是 null）；
- `port_ifindex` 是否仍为 5（补名不参与判定，判定仍靠 ifIndex）。

## 纪律

1. **一步一条命令、每步换一条新登录读回**——同一条会话里连发多条 + 长输出会让
   缓冲区错位（§30.21 被证伪过的那条教训）；
2. **全程不 `save`**：shutdown/undo 只改 running，且 undo 已把它改回来，
   结束时哈希应逐字节回基线；
3. **无条件恢复**：`finally` 里不看中间结论、直接新登录确认口是 up——
   中途异常/超时也不会把口留在 down（这才是「恢复写在 finally」的正确形态，
   只 `close_channel` 不算恢复）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-port-name/trig_link_event.py [switch_id]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select, text                              # noqa: E402
from sqlalchemy.orm import Session                               # noqa: E402

from netpulse.crypto import load_keys                            # noqa: E402
from netpulse.db import make_engine                              # noqa: E402
from netpulse.enforce_service import close_channel, connect      # noqa: E402
from netpulse.main import load_master, load_password             # noqa: E402
from netpulse.models import Switch                               # noqa: E402
from netpulse.running_config import checksum_of                  # noqa: E402

PORT = "Ethernet0/0/1"
WAIT_DOWN_SEC = 12
WAIT_UP_SEC = 15
WAIT_FLUSH_SEC = 12


def log(*parts) -> None:
    print(*parts, flush=True)


def probe(switch, keys, label: str) -> dict:
    """**新开一条登录**读现状，读完立即关。这是唯一可信的读法。"""
    channel = connect(switch, keys, conn_timeout=30)
    try:
        oper = str(channel.read_port_oper_line(PORT) or "").strip()
        config = channel.conn.send_command("display current-configuration",
                                           read_timeout=90)
        return {"label": label, "oper_line": oper[:160],
                "running_sha": checksum_of(config)[:16]}
    finally:
        close_channel(channel)


def port_is_up(line: str) -> bool:
    """`display interface brief` 里该口那段是 `up  up` 才算 up。"""
    return "up" in line.lower() and "down" not in line.lower()


def ensure_up(switch, keys) -> str:
    """**无条件**把口恢复到 up：新登录读一次，真 down 才发 `undo shutdown`。

    不看中间结论、不依赖上一段代码有没有跑完——异常路径也必须走到这里。
    """
    channel = connect(switch, keys, conn_timeout=30)
    try:
        line = str(channel.read_port_oper_line(PORT) or "").strip()
        if port_is_up(line):
            return f"已 up，无需恢复：{line[:80]}"
        out = str(channel.send_config(PORT, "undo shutdown") or "")
        time.sleep(8)
        line2 = str(channel.read_port_oper_line(PORT) or "").strip()
        return f"已补发 undo shutdown（回显 {out.strip()[:60]!r}）→ {line2[:80]}"
    finally:
        close_channel(channel)


def new_events(engine, base_id: int) -> list[dict]:
    with engine.connect() as c:
        rows = c.execute(text(
            "SELECT ID, EVENT_TYPE, PORT_IFINDEX, PORT_NAME, OUTCOME, SOURCE_IP, "
            "SECURITY_NAME FROM trap_events WHERE ID > :base ORDER BY ID"),
            {"base": base_id}).mappings().all()
    return [dict(r) for r in rows]


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()

    with engine.connect() as c:
        base_id = c.execute(text("SELECT MAX(ID) FROM trap_events")).scalar() or 0

    report: dict = {"switch_id": switch_id, "port": PORT, "base_event_id": base_id,
                    "saved": False, "writes": 0, "steps": []}
    log(f"基线：trap_events 最大 id = {base_id}")

    before = probe(switch, keys, "before")
    report["steps"].append(before)
    log("基线读数:", before)
    if not port_is_up(before["oper_line"]):
        report["error"] = "口本来就不是 up，空口 shutdown 不产生 trap ⇒ 不做实验"
        log(report["error"])
        return 3

    try:
        channel = connect(switch, keys, conn_timeout=30)
        try:
            out = str(channel.send_config(PORT, "shutdown") or "")
            report["shutdown_echo"] = out.strip()[:200]
            report["writes"] += 1
            bad = [m for m in ("Error", "Unrecognized", "Wrong parameter") if m in out]
            if bad:
                report["error"] = f"shutdown 被拒：{out.strip()[:200]}"
                log(report["error"])
                return 2
            log("shutdown 已发，等待", WAIT_DOWN_SEC, "秒（等 link_down）……")
            time.sleep(WAIT_DOWN_SEC)
        finally:
            close_channel(channel)

        after_down = probe(switch, keys, "after_down")
        report["steps"].append(after_down)
        log("shutdown 后（新登录）:", after_down)

        channel = connect(switch, keys, conn_timeout=30)
        try:
            out = str(channel.send_config(PORT, "undo shutdown") or "")
            report["undo_echo"] = out.strip()[:200]
            report["writes"] += 1
            log("undo shutdown 已发，等待", WAIT_UP_SEC, "秒（等 link_up）……")
            time.sleep(WAIT_UP_SEC)
        finally:
            close_channel(channel)

        after_up = probe(switch, keys, "after_up")
        report["steps"].append(after_up)
        log("undo 后（新登录）:", after_up)
    finally:
        # **无条件**兜底：不看中间结论，异常路径也必须把口恢复到 up
        report["rescue"] = ensure_up(switch, keys)
        log("兜底确认：", report["rescue"])

    log("再等", WAIT_FLUSH_SEC, "秒让事件落库……")
    time.sleep(WAIT_FLUSH_SEC)

    events = new_events(engine, base_id)
    report["new_events"] = events
    report["back_to_baseline"] = (after_up["running_sha"] == before["running_sha"])
    report["port_up_again"] = port_is_up(after_up["oper_line"])
    report["names_filled"] = sum(1 for e in events if e.get("PORT_NAME"))
    report["port_names"] = sorted({e["PORT_NAME"] for e in events if e.get("PORT_NAME")})

    log("\n新事件：")
    for e in events:
        log(f"  #{e['ID']} {e['EVENT_TYPE']:<10} ifindex={e['PORT_IFINDEX']} "
            f"port_name={e['PORT_NAME']!r} {e['OUTCOME']} {e['SOURCE_IP']}")
    log("\n补名条数 =", report["names_filled"], "| 端口名 =", report["port_names"])
    log("回基线:", report["back_to_baseline"], "| 口已 up:", report["port_up_again"])

    out_path = Path(__file__).resolve().parent / "trig_link_event.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                   default=str), encoding="utf-8")
    log("留档:", out_path)
    engine.dispose()

    ok = (report["names_filled"] >= 1 and report["back_to_baseline"]
          and report["port_up_again"])
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
