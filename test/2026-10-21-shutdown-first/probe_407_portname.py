r"""一次性只读探针：407 上「接口视图认哪个名字」。

**只发 `display` 命令**（AGENTS.md：`display` 是唯一可以放心打的命令族，无配置副作用），
不进 `system-view`，不发任何配置命令，不 `save`。

要回答的三个问题：
1. `display current-configuration interface GE1/0/1`（短名）认不认？
   —— 这正是 `NetmikoChannel.read_port_config()` 发的那条命令。
2. `display current-configuration interface GigabitEthernet1/0/1`（全名）认不认？
3. `display interface brief` 列出来的名字是短名还是全名？
   —— 那才是「设备接口视图里那个名字」的真相来源。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch, SwitchPort  # noqa: E402

SWITCH_ID = 407
SHORT = "GE1/0/1"
FULL = "GigabitEthernet1/0/1"
SHORT2 = "GE1/0/10"

DIR = Path(__file__).resolve().parent
result: dict = {"switch_id": SWITCH_ID, "short": SHORT, "full": FULL, "steps": []}


def log(step: str, ok: bool, detail: str) -> None:
    result["steps"].append({"step": step, "ok": ok, "detail": detail})
    print(f"[{'OK  ' if ok else 'FAIL'}] {step}: {detail}", flush=True)


def main() -> int:
    keys = load_keys(load_master().decode("ascii"))
    engine = make_engine(load_password())
    with Session(engine) as s:
        switch = s.get(Switch, SWITCH_ID)
        ports = {p.port_ifindex: p for p in s.scalars(
            select(SwitchPort).where(SwitchPort.switch_id == SWITCH_ID)).all()}
    result["firmware"] = switch.firmware_version

    channel = connect(switch, keys)
    try:
        # ---- 1/2：产品真正发的那条命令，两个名字各发一次
        for label, name in (("short", SHORT), ("full", FULL),
                            ("short2", SHORT2)):
            out = channel.read_port_config(name)
            text = str(out)
            bad = ("Error:" in text) or ("Wrong parameter" in text)
            body = [ln for ln in text.splitlines()
                    if ln.strip() and not ln.strip().startswith("<")
                    and not ln.strip().startswith("[")]
            log(f"display current-configuration interface {name}",
                not bad and bool(body),
                f"bad={bad} 行数={len(body)} 首行={body[0][:70] if body else '(空)'}")
            result[f"cfg_{label}"] = text[:2000]

        # ---- 3：`display interface brief` 里这个 ifIndex 的名字长什么样
        brief = str(channel._timing("display interface brief", read_timeout=25))
        result["brief_len"] = len(brief)
        rows = [ln.rstrip() for ln in brief.splitlines()
                if ln.strip() and (SHORT.split("/")[0] in ln or "Eth" in ln
                                   or "GE" in ln)]
        head = [ln for ln in brief.splitlines() if ln.strip()][:6]
        print("--- brief 表头 ---")
        for h in head:
            print("   ", h[:160])
        print("--- brief 里含 GE1/0/1 的行 ---")
        hits = [ln for ln in brief.splitlines() if "GE1/0/1" in ln]
        for h in hits[:6]:
            print("   ", h[:160])
        result["brief_head"] = head
        result["brief_hits"] = hits[:8]

        # ---- 4：库里记的名字 vs 设备上的名字
        p1 = ports.get(1)
        log("库里 ifIndex=1 的 port_name", p1 is not None,
            f"{p1.port_name!r}（设备 brief 里 ifIndex 1 的行见上）")

    finally:
        close_channel(channel)

    with (DIR / "probe_407_names.json").open("w", encoding="utf-8",
                                             newline="\n") as fh:
        fh.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    print("\n落档:", DIR / "probe_407_names.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
