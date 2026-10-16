"""P0-5 设备侧：在 `.27` 上**配 target-host → 触发 trap → 撤销**，全程可撤销。

## 纪律（这次每一步都对应一条踩过的坑）

| 纪律 | 依据 |
|---|---|
| **先比 sysname，不符立即断开、一条命令都不跑** | AGENTS.md：按 `ssh_profile_id` 定位会撞上别的**生产**设备（`151` 绑着 76 台）。这里按 `switches.id = 3172` 精确定位 |
| **前后各比一次 running config 的 sha256** | 10-14 抓到 `?` 静默执行导致配置变化，**只表现为哈希变了**，没这道比对就发现不了 |
| **撤销用 10-14 实测过的截断形态** | 正向完整形态 `… params securityname u1 v3 privacy` 撤销会报 `Too many parameters`；**截断到 `… params securityname u1` 才成功** |
| **触发用「本来就在 shutdown 的端口」** | `GigabitEthernet0/0/7` 的 `admin=2 / oper=2 / 0 MAC`，`undo shutdown` → `shutdown` 可完全复原，不碰任何有 MAC 的口 |
| **不做 `snmp-agent trap enable`** | 10-14 那次 `?` 静默执行 `trap enable` 留下了**不可再撤的 `undo …` 残留行**，`.27` 已经背了一条，不要再添 |

## 命令形态（全部来自 10-14 实测，不靠记忆）

```
snmp-agent target-host inform address udp-domain <IP> params securityname u1 v3 privacy
undo snmp-agent target-host inform address udp-domain <IP> params securityname u1
```

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 arm_and_fire.py
```
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import netpulse.dm_dialect  # noqa: F401,E402  先导入，否则 dm 方言不注册
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

TARGET_SWITCH_ID = 3172
EXPECT_SYSNAME = "test"
FIRE_PORT = "GigabitEthernet0/0/7"      # admin=2 / oper=2 / 0 MAC（见 NOTES §六）

PROMPT = r"[\[<].+[>\]]"
BANNER_MARKS = ("Info: The max number of VTY", "of current VTY users on line",
                "The current login time is")


def _clean(raw) -> str:
    keep = [ln.rstrip() for ln in str(raw).splitlines()
            if not any(m in ln for m in BANNER_MARKS)]
    while keep and not keep[0].strip():
        keep.pop(0)
    while keep and not keep[-1].strip():
        keep.pop()
    return "\n".join(keep)


def _send(conn, cmd, tmo=25) -> str:
    return _clean(conn.send_command_timing(cmd, read_timeout=tmo))


def _apply(conn, commands: list[str], tmo=40) -> str:
    """下发一串配置命令。

    **为什么用 `send_config_set` 而不是 `send_command_timing`**：

    - `snmp-agent target-host …` **只在 system-view 下被识别**。
      10-14 的 `step3_inform_write_probe.py:148` 有一句 `_send(conn, "system-view")`
      才发那条命令；我第一版在 user view 里发，整条报
      `Error: Unrecognized command found at '^' position.`（**且 `Error:` 后没有冒号**，
      与缺参数时的 `Error:Incomplete…` 形态不同——据形态就能分辨是哪一类错）。
    - `shutdown` / `undo shutdown` **在接口视图下**才被识别，
      正确写法是 `interface <port>` 之后单独一条，不能写成
      `shutdown <port>`（那样同样 Unrecognized）。
    - `send_config_set` 自带进/出视图处理，10-14 的写入类实验用的就是它
      （AGENTS.md 记：Netmiko 会自动 `system-view`，结束时自发 `return`）。
    """
    return _clean(conn.send_config_set(commands, read_timeout=tmo))


def _hash(conn) -> str:
    return hashlib.sha256(
        _send(conn, "display current-configuration", 90).encode("utf-8", "replace")
    ).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--listen-ip", required=True, help="本机在设备网段可达的地址")
    ap.add_argument("--user", default="u1")
    ap.add_argument("--fire-port", default=FIRE_PORT,
                    help="触发口。**空口（物理本就 down）不会产生链路事件**——"
                         "2026-10-16 实测：GE0/0/7 上 shutdown/undo shutdown 一包没发")
    ap.add_argument("--settle", type=float, default=6.0,
                    help="两个动作之间的等待秒数")
    args = ap.parse_args()

    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pwd)
    with Session(engine) as s:
        sw = s.scalars(select(Switch).where(Switch.id == TARGET_SWITCH_ID)).one()
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        meta = {"id": sw.id, "ip": sw.ip_address, "model": sw.model,
                "firmware": sw.firmware_version, "name": sw.name}

    from netmiko import ConnectHandler
    conn = ConnectHandler(device_type="huawei_vrp", host=meta["ip"],
                          port=int(creds.get("ssh_port") or 22),
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=15, timeout=30, fast_cli=False)
    log: list[dict] = []

    def step(name, text):
        log.append({"name": name, "output": text})
        print(f"\n--- {name} ---")
        print(text if text else "（空）")

    try:
        got = (conn.find_prompt() or "").split("|")[0].strip().strip("<>").strip()
        if got != EXPECT_SYSNAME:
            raise SystemExit(f"sysname={got!r} != {EXPECT_SYSNAME!r}，断开，一条命令都不跑")
        print(f"目标 id={meta['id']} {meta['model']} {meta['ip']} sysname={got!r}")

        baseline = _hash(conn)
        step("基线 sha256", baseline)
        step("基线 sys-info version", _send(conn, "display snmp-agent sys-info version"))
        step("基线 target-host", _send(conn, "display snmp-agent target-host"))
        before_port = _send(conn, f"display interface {args.fire_port} | include current state")
        step(f"触发口 {args.fire_port} 基线", before_port)

        arm = (f"snmp-agent target-host inform address udp-domain {args.listen_ip} "
               f"params securityname {args.user} v3 privacy")
        step("① 下发 target-host（正向，system-view 下）", _apply(conn, [arm]))
        step("① 读回 target-host", _send(conn, "display snmp-agent target-host"))
        # 10-14 实测：Trap 行会随 target-host 联动，从 disable 变 enable
        step("① sys-info version（Trap 行应联动）",
             _send(conn, "display snmp-agent sys-info version"))

        # **接口视图下才认 shutdown / undo shutdown**（写成 `shutdown <port>` 是 Unrecognized）
        port = args.fire_port
        step(f"② 触发 shutdown {port}（真实链路 down）",
             _apply(conn, [f"interface {port}", "shutdown"]))
        time.sleep(args.settle)
        step(f"② 触发 undo shutdown {port}（真实链路 up）",
             _apply(conn, [f"interface {port}", "undo shutdown"]))
        time.sleep(args.settle)
        step(f"② 触发口恢复后状态（应回到基线）",
             _send(conn, f"display interface {port} | include current state"))

        undo = (f"undo snmp-agent target-host inform address udp-domain {args.listen_ip} "
                f"params securityname {args.user}")
        step("③ 撤销 target-host（10-14 实测的截断形态）", _apply(conn, [undo]))
        step("③ 读回 target-host", _send(conn, "display snmp-agent target-host"))
        step("③ sys-info version（Trap 行应回到 disable）",
             _send(conn, "display snmp-agent sys-info version"))
        final = _hash(conn)
        step("收尾 sha256", final)
        step("哈希与基线一致？", "一致" if final == baseline else "**不一致**")
    finally:
        conn.disconnect()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = HERE / f"arm-and-fire-{stamp}.json"
    payload = {"meta": meta, "listen_ip": args.listen_ip, "fire_port": args.fire_port,
               "at": datetime.now().isoformat(timespec="seconds"), "steps": log}
    (out).write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                     encoding="utf-8", newline="\n")
    print(f"\n留档：{out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())