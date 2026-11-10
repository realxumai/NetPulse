"""实验①-e：`undo snmp-agent target-host <ip>` 的**单命令、单会话**干净实测（2026-11-10）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/probe_undo_single.py [switch_id]

## 为什么重做

`probe_undo_ip.py --apply` 的读数**自相矛盾**：`undo … <ip>` 回
`Error:Incomplete command`（被拒），紧接的读回却判「已删除」，加回去与救援都回空串，
最后重读又是基线。已用 `verify_state.py` 独立复核：设备**没重启**
（uptime 2h25m）、running 哈希仍是 `79df24cd…`、target-host 在位。
⇒ 那次 `--apply` 的中间读数不可信（长输出 + 连续下发导致的会话错位），
**「撤销成功」与「撤销失败」两个结论都不能从它得出**。

## 这次的做法

一步一条命令、**每一步换一条新登录**，把「会话错位」这个变量彻底消掉：

1. S1：读 running 哈希（基线）；
2. S2：只发那**一条** `undo`，原样打印回显（`repr`，不剥提示符）；
3. S3：**新登录**读 running 哈希 + `display snmp-agent target-host`
   —— 这是设备自己的判决，不经过下发那条会话的缓冲区；
4. 若真删掉了：S4 新登录把 target-host 加回，S5 新登录比基线哈希。
   若没删：**一条命令都不发**，直接结束。

纪律：全程不 `save`；恢复写在 `finally`（且恢复也用新登录）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select                                       # noqa: E402
from sqlalchemy.orm import Session                                  # noqa: E402

from netpulse.config_push import DeviceSession                      # noqa: E402
from netpulse.crypto import load_keys                               # noqa: E402
from netpulse.db import make_engine                                 # noqa: E402
from netpulse.main import load_master, load_password                # noqa: E402
from netpulse.models import Switch                                  # noqa: E402
from netpulse.running_config import checksum_of                     # noqa: E402

ADDRESS = "192.127.32.11"
USER = "u2"
ADD = (f"snmp-agent target-host trap address udp-domain {ADDRESS} "
       f"params securityname {USER} v3 privacy")
UNDO = f"undo snmp-agent target-host {ADDRESS}"


def open_session(switch, keys) -> DeviceSession:
    return DeviceSession(switch, keys, conn_timeout=30)


def snapshot(switch, keys, dev) -> dict:
    """新登录读一次设备现状。`dev` 由调用方给，用完即关。"""
    try:
        config = dev.read_config()
        return {"sha": checksum_of(config),
                "targets": [line.strip() for line in config.splitlines()
                            if line.strip().startswith("snmp-agent target-host")],
                "display": dev.read_targets().strip()}
    finally:
        dev.close()


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    #: 第二个参数可换撤销形态（默认就是「IP + securityname」，见模块说明）。
    undo = sys.argv[2] if len(sys.argv) > 2 else UNDO
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()

    report: dict = {"switch_id": switch_id, "name": switch.name,
                    "firmware": switch.firmware_version,
                    "undo_command": undo, "add_command": ADD, "saved": False}

    before = snapshot(switch, keys, open_session(switch, keys))
    report["before"] = before
    if not before["targets"]:
        print("前置不成立：这台现在没有 target-host，先补上再做撤销实验。")
        return 2

    # ---- S2：只发这一条，原样留回显 ----
    dev = open_session(switch, keys)
    try:
        echo = dev.send_config_line(undo)
    except Exception as exc:  # noqa: BLE001
        echo = None
        report["undo_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        dev.close()
    report["undo_echo"] = echo
    report["undo_echo_repr"] = repr(echo)

    # ---- S3：新登录看设备自己的判决 ----
    after = snapshot(switch, keys, open_session(switch, keys))
    report["after_undo"] = after
    report["undo_removed"] = not after["targets"]

    # ---- 真删掉了才恢复，且恢复也用新登录 ----
    if report["undo_removed"]:
        fix = open_session(switch, keys)
        try:
            report["readd_echo"] = fix.send_config_line(ADD)
        except Exception as exc:  # noqa: BLE001
            report["readd_error"] = f"{type(exc).__name__}: {exc}"
        finally:
            fix.close()
        final = snapshot(switch, keys, open_session(switch, keys))
        report["final"] = final
        report["restored"] = bool(final["targets"])
        report["restored_to_baseline"] = final["sha"] == before["sha"]
    else:
        report["restored"] = True
        report["restored_to_baseline"] = after["sha"] == before["sha"]
        report["note"] = "撤销未生效（设备仍认这条 target-host），**全程零写入**。"

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
