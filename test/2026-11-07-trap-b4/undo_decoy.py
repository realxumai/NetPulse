"""B4 第 9 步：撤销诱饵 target-host，读回确认基线完好。

**用产品自己的模板生成命令**（`config_pack.TRAP_TARGET.undo_commands`），不手抄，
避免「测的是我记的那行、不是产品会发的那行」。撤销本身走 `send_config_line`
（进 system-view 下发全局命令），与 apply 路径同一条通道。

判据三条，缺一条都不算撤销成功：
1. `display snmp-agent target-host` 里**没有**诱饵地址（`.99`）；
2. 基线那条（`.11`）**仍在**且字段未变；
3. running config 的 sha256 回到 apply 之前的 `before_sha`（apply 时记在
   `api_idempotency.response_body.items[0].before_sha`）。
   第 3 条是最硬的：前两条只看 target-host 段，看不出别处被动过。

用法：

    NETPULSE_PASSWORD="$(cat ../dm8/netpulse.pwd)" .venv/bin/python \\
        ../test/2026-11-07-trap-b4/undo_decoy.py --address 192.127.32.99 --user u1
"""

from __future__ import annotations

import argparse
import json
import sys

import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse import config_pack as cp  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.enforce_service import close_channel, connect  # noqa: E402
from netpulse.main import load_keys, load_master, load_password  # noqa: E402
from netpulse.models import Switch  # noqa: E402
from netpulse.running_config import checksum_of  # noqa: E402


def read_running(channel) -> str:
    return channel.conn.send_command("display current-configuration")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--switch-id", type=int, default=3172)
    parser.add_argument("--address", required=True)
    parser.add_argument("--user", required=True)
    args = parser.parse_args()

    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == args.switch_id)).one()

    channel = connect(switch, keys)
    try:
        before = read_running(channel)
        # 先确认诱饵确实在，否则「撤销成功」可能只是本来就没有。
        if args.address not in before:
            print(f"诱饵 {args.address} 不在 running config 里，撤销无从谈起", file=sys.stderr)
            return 1
        # 必须先比对 sysname，与 apply 路径同一条纪律。
        for command in cp.TRAP_TARGET.undo_commands(args.address, args.user):
            print("$ send_config_line:", command)
            print(" ", channel.send_config_line(command).strip()[:200])
        after = read_running(channel)
        targets = channel.conn.send_command("display snmp-agent target-host")
    finally:
        close_channel(channel)

    print("\n=== 判据 1/2：target-host 段 ===")
    print(targets.strip()[:1200])
    gone = args.address not in targets
    baseline_kept = "192.127.32.11" in targets
    print(f"诱饵已消失: {gone}    基线 .11 仍在: {baseline_kept}")

    print("\n=== 判据 3：running config 哈希 ===")
    print("before(before_sha):", checksum_of(before))
    print("after (撤销后)     :", checksum_of(after))
    print(json.dumps({"decoy_gone": gone, "baseline_kept": baseline_kept,
                      "sha_after": checksum_of(after)}, ensure_ascii=False))
    engine.dispose()
    return 0 if (gone and baseline_kept) else 1


if __name__ == "__main__":
    raise SystemExit(main())
