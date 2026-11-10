"""只读：确认告警源还在不在——241.21 的 GigabitEthernet0/0/2 光功率（2026-11-10）。

## 为什么需要它

`entity_fault` 落库要靠设备**自己**继续发 `129.2.1.9`（每 10 分钟一条）。
如果光功率已经回到阈值以上，设备就不再发了，此时「事件表里没有新行」是
**正常**的，不是功能没生效。所以验收前先确认告警源还在，否则会白等，
还容易把「设备正常了」误判成「代码没生效」。

## 一句 `display`，别无其他

业务命令只有一条白名单 `display transceiver interface … verbose`（只读，
不进 `system-view`）；前后各夹一次 `display current-configuration` 只为算哈希、
证明零写入（与 `read_trapbuffer.py` 同一套已验证的指纹法）。

**不再往这个会话里加任何命令**：同一会话连发多条再夹长输出会让缓冲区错位，
本项目为此误判过一次（V7 §30.21 的教训）。

## 用法

    cd backend
    .venv/bin/python ../test/2026-11-10-trap-entity-fault/check_rx.py [switch_id] [端口名]

默认 `319 GigabitEthernet0/0/2`。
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

#: 管理 IP 脱敏：**必须带边界**，否则 OID 里的点分数字也被打码（本项目踩过）。
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])")

_RX = re.compile(r"RX Power\s*\(dBM\)\s*:\s*(-?[\d.]+)", re.I)
_TX = re.compile(r"TX Power\s*\(dBM\)\s*:\s*(-?[\d.]+)", re.I)
#: 设备原文是 `RX Power Low  Warning Threshold(dBM)`——中间夹着 `Warning`
#: （另有 `Low Alarm Threshold`）。漏掉这个词会让阈值读成 None，
#: 于是「是否还会再报」这一栏就成了 null，等于白问。
_LOW = re.compile(r"RX Power Low\s+Warning\s+Threshold\s*\(dBM\)\s*:\s*(-?[\d.]+)", re.I)


def mask_ips(text: str) -> str:
    def repl(m):
        if m.group(1) == "192":
            return f"{m.group(1)}.{m.group(2)}.***.{m.group(4)}"
        return f"***.***.***.{m.group(4)}"
    return _IPV4.sub(repl, text)


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    port = sys.argv[2] if len(sys.argv) > 2 else "GigabitEthernet0/0/2"

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, fw = switch.name, switch.firmware_version

    report: dict = {
        "switch_id": switch_id,
        "name": name,
        "firmware": fw,
        "mgmt_ip_masked": "按 switch_id 查台账",
        "commands": [f"display transceiver interface {port} verbose"],
        "confirmed": False,
    }

    channel = None
    try:
        channel = connect(switch, keys, conn_timeout=30)
        before = checksum_of(channel.conn.send_command(
            "display current-configuration", read_timeout=90))[:16]
        report["before_sha"] = before

        raw = str(channel.conn.send_command(
            f"display transceiver interface {port} verbose", read_timeout=60) or "")
        report["output"] = [mask_ips(ln.rstrip()) for ln in raw.splitlines() if ln.strip()]

        m_rx, m_tx, m_low = _RX.search(raw), _TX.search(raw), _LOW.search(raw)
        report["rx_dbm"] = float(m_rx.group(1)) if m_rx else None
        report["tx_dbm"] = float(m_tx.group(1)) if m_tx else None
        report["rx_low_threshold_dbm"] = float(m_low.group(1)) if m_low else None
        if report["rx_dbm"] is not None and report["rx_low_threshold_dbm"] is not None:
            report["below_threshold"] = report["rx_dbm"] < report["rx_low_threshold_dbm"]
            report["expect_more_traps"] = bool(report["below_threshold"])
        else:
            report["below_threshold"] = None
            report["expect_more_traps"] = None

        after = checksum_of(channel.conn.send_command(
            "display current-configuration", read_timeout=90))[:16]
        report["after_sha"] = after
        report["unchanged"] = before == after
        report["confirmed"] = True
    finally:
        if channel is not None:
            close_channel(channel)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if "--save" in sys.argv:
        # 留档用：纯 JSON 落盘，别把下面那句中文提示混进去（否则文件不再是合法 JSON）。
        out = Path(__file__).with_name("rx.json")
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        print("\n[已留档] %s" % out.name)
    if not report["confirmed"]:
        return 1
    if report["expect_more_traps"] is False:
        print("\n⚠ 收光已回到阈值以上 ⇒ 设备不会继续发这条告警，"
              "验收要等它再次劣化，不能按「没有新行」判定功能失效。")
    elif report["expect_more_traps"]:
        print("\n✓ 收光仍低于阈值 ⇒ 设备应该还会每 10 分钟报一次，事件表出现新行即可验收。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
