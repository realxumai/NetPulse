"""从设备侧取「被忽略的那几条 trap 到底叫什么」——**纯只读**（2026-11-10）。

为什么要这一步：`ignored_type` 的 OID 明细已经能告诉我们「哪个 OID 被挡了」，
但 `1.3.6.1.4.1.2011.5.25.191.*` 这一支在仓库自带的华为 MIB 里**没有**，
按项目纪律**不许猜名字**。设备自己的 trap 缓冲（`display trapbuffer`）会按
时间顺序记下它发出的每一条通知，用时间戳与序号就能把「我们记到的那 2 条」
对上「设备认为那是谁」。

只发白名单 `display` 命令，不进 `system-view`，不 `save`，不改任何状态。
读前后各比一次 running config 哈希，证明零写入。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-ignored-oid/read_trapbuffer.py [switch_id] [行数]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                    # noqa: E402
from sqlalchemy.orm import Session                               # noqa: E402

from netpulse.crypto import load_keys                            # noqa: E402
from netpulse.db import make_engine                              # noqa: E402
from netpulse.enforce_service import close_channel, connect      # noqa: E402
from netpulse.main import load_master, load_password             # noqa: E402
from netpulse.models import Switch                               # noqa: E402
from netpulse.running_config import checksum_of                  # noqa: E402

OUT = Path(__file__).with_name("trapbuffer.json")

#: **只匹配完整的 IPv4**，前后不许再有点或数字。
#:
#: 不加这两个边界会把 OID 一起打码——`1.3.6.1.4.1.2011.5.25.129.2.1.9` 里
#: 到处都是「四段点分数字」，第一次就是这么把留档里最有价值的部分（OID）毁掉的。
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])")


def mask_ips(text: str) -> str:
    """现场管理 IP 按纪律脱敏：留网段，末段保留，中间两段打码。"""
    def repl(m):
        if m.group(1) == "192":
            return f"{m.group(1)}.{m.group(2)}.***.{m.group(4)}"
        return f"***.***.***.{m.group(4)}"
    return _IPV4.sub(repl, text)


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 40

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, mgmt, fw = switch.name, switch.ip_address, switch.firmware_version

    # **管理 IP 不落留档**（现场纪律）：只留 switch_id 与设备名，按台账查地址。
    report: dict = {"switch_id": switch_id, "name": name,
                    "mgmt_ip_masked": "按 switch_id 查台账",
                    "firmware": fw, "commands": [], "confirmed": False}
    channel = None
    try:
        channel = connect(switch, keys, conn_timeout=30)
        before = checksum_of(channel.conn.send_command(
            "display current-configuration", read_timeout=90))[:16]
        report["before_sha"] = before

        raw = str(channel.conn.send_command("display trapbuffer", read_timeout=60) or "")
        report["commands"].append("display trapbuffer")
        lines = raw.splitlines()
        report["trapbuffer_tail"] = [mask_ips(ln.rstrip()) for ln in lines[-limit:]]
        report["sanitized"] = True
        report["trapbuffer_total_lines"] = len(lines)

        after = checksum_of(channel.conn.send_command(
            "display current-configuration", read_timeout=90))[:16]
        report["after_sha"] = after
        report["unchanged"] = before == after
    finally:
        if channel is not None:
            close_channel(channel)

    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
