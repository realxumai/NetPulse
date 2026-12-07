"""§六 C 受控 trap 验证：.27（id=3172）单口 shutdown → undo shutdown。

只读预检（默认）：
    python trap_bounce_probe.py
写动作（必须显式确认，且先过预检）：
    python trap_bounce_probe.py --apply --yes --port GigabitEthernet0/0/1

纪律（AGENTS.md）：
- 按 switches.id 精确定位；连上先比 sysname，不符立即断开、一条命令都不跑。
- 全程不 save / 不 write memory。
- 写前读整份 running config 的 sha256，写后必须回到基线。
- 端口必须 role='user' 且 mac_count=0；唯一例外是 .27 测试机授权
  （2026-11-20 先例，口上测试终端可断网），本次据此显式引用例外。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch, SwitchPort  # noqa: E402

SWITCH_ID = 3172


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def load_switch(session: Session) -> Switch:
    sw = session.get(Switch, SWITCH_ID)
    if sw is None:
        raise SystemExit(f"switches.id={SWITCH_ID} 不存在")
    return sw


def port_row(session: Session, name: str) -> SwitchPort | None:
    return session.scalars(
        select(SwitchPort).where(
            SwitchPort.switch_id == SWITCH_ID, SwitchPort.port_name == name
        )
    ).first()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="GigabitEthernet0/0/1")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--gap", type=float, default=12.0, help="shutdown 到 undo 的间隔秒数")
    ap.add_argument("--up-timeout", type=float, default=90.0)
    args = ap.parse_args()

    if args.apply and not args.yes:
        raise SystemExit("--apply 必须同时给 --yes（本脚本会改动设备端口）")

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        sw = load_switch(session)
        port = port_row(session, args.port)

        print(f"[{now_utc()}] target: id={sw.id} name={sw.name!r} ip={sw.ip_address}")
        print(f"  firmware={sw.firmware_version} ssh_profile_id={sw.ssh_profile_id}")
        if port is None:
            raise SystemExit(f"switch_ports 里找不到 {args.port}")
        print(f"  port {port.port_name} if={port.port_ifindex} role={port.role} "
              f"link={port.link_type} vlan={port.access_vlan} mac={port.mac_count} "
              f"allowed={port.allowed_vlans!r} voice={port.voice_vlan} "
              f"isolate={port.isolate_vlan_id} admin={port.admin_status} "
              f"oper={port.oper_status} polled={port.last_poll_time}")
        eligible_locked = (port.role or "") == "user" and (port.mac_count or 0) == 0
        eligible_exception = (port.role or "") == "user" and PORT_EXCEPTION
        if args.apply and not (eligible_locked or eligible_exception):
            raise SystemExit("端口不满足 role=user + mac_count=0，也没有显式例外授权")

    ch = connect(sw, keys)
    try:
        prompt = str(getattr(ch.conn, "base_prompt", "") or "")
        print(f"[{now_utc()}] base_prompt={prompt!r}")
        if prompt.strip() != sw.name:
            raise SystemExit(f"sysname 不符（期望 {sw.name!r}），立即断开，未执行任何命令")

        # —— 只读：trap 目标 / 视图 / 缓冲 / 整份配置哈希 ——
        target = ch._timing("display snmp-agent target-host", read_timeout=20)
        print("---- display snmp-agent target-host ----")
        print(target.strip())

        notify = ch._timing(
            "display current-configuration | include notify-view", read_timeout=20)
        print("---- notify-view 行 ----")
        print(notify.strip() or "(无)")

        trap_line = ch._timing("display snmp-agent sys-info version", read_timeout=20)
        print("---- snmp-agent sys-info version ----")
        print(trap_line.strip())

        full = str(ch.conn.send_command("display current-configuration"))
        baseline = sha(full)
        print(f"[{now_utc()}] baseline running-config sha256={baseline} len={len(full)}")

        line = ch.read_port_oper_line(args.port)
        print(f"interface brief: {line.strip() or '(无该口)'}")

        cfg = ch.read_port_config(args.port)
        print("---- display current-configuration interface ----")
        print(cfg.strip())

        tb = ch._timing("display trapbuffer", read_timeout=20)
        tail = [ln for ln in tb.splitlines() if ln.strip()][-8:]
        print("---- trapbuffer 末尾 ----")
        print("\n".join(tail))

        if not args.apply:
            print("\n只读预检完成；未改动设备。加 --apply --yes 才会执行 shutdown/undo。")
            return 0

        print(f"\n[{now_utc()}] ==== 写阶段开始（不 save）====")
        t_shut = time.time()
        out1 = ch.send_config(args.port, "shutdown")
        print(f"[{now_utc()}] shutdown 回显: {out1.strip()!r}")
        readback1 = ch.read_port_config(args.port)
        if "shutdown" not in readback1:
            print("读回未出现 shutdown —— 判定失败，立即撤销并退出")
            ch.send_config(args.port, "undo shutdown")
            return 2
        print(f"[{now_utc()}] 读回含 shutdown：{readback1.strip()!r}")
        line = ch.read_port_oper_line(args.port)
        print(f"[{now_utc()}] 关机后 brief: {line.strip()}")

        wait = max(0.0, args.gap - (time.time() - t_shut))
        print(f"[{now_utc()}] 等待 {wait:.1f}s（DEBOUNCE_SEC=10）")
        time.sleep(wait)

        out2 = ch.send_config(args.port, "undo shutdown")
        print(f"[{now_utc()}] undo shutdown 回显: {out2.strip()!r}")
        readback2 = ch.read_port_config(args.port)
        print(f"[{now_utc()}] 读回配置: {readback2.strip()!r}")

        deadline = time.time() + args.up_timeout
        up = False
        while time.time() < deadline:
            line = ch.read_port_oper_line(args.port)
            cols = line.split()
            if cols and len(cols) > 2 and cols[2] == "up":
                up = True
                break
            time.sleep(3)
        print(f"[{now_utc()}] 链路恢复={'up' if up else '未在超时内恢复'} brief={line.strip()}")

        full2 = str(ch.conn.send_command("display current-configuration"))
        after = sha(full2)
        print(f"[{now_utc()}] after running-config sha256={after} len={len(full2)} "
              f"same_as_baseline={after == baseline}")
        if after != baseline:
            print("配置哈希未回到基线，请人工核对！")
        print(f"[{now_utc()}] ==== 写阶段结束（未执行 save）====")
        return 0 if (up and after == baseline) else 3
    finally:
        close_channel(ch)


PORT_EXCEPTION = True  # .27 是用户指定的纯测试机，口上测试终端可断网（AGENTS 例外）

if __name__ == "__main__":
    raise SystemExit(main())
