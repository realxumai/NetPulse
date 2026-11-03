#!/usr/bin/env python3
"""第二步：照 §5.6.2 给的**草稿**下发 `undo shutdown`，并做写前后校验。

为什么要点第二次才算解除（AGENTS 硬约束）：`run_release` 不发任何配置命令，
它只读设备现状比对快照。所以现在库里 `released` 仍是 false——
本脚本做的事就是把草稿里那两条命令照发一遍，然后再跑一次 step1 让它确认一致。

四条安全阀（缺一条都不许跑）：
1. **按 `switches.id` 精确定位**，不用 `ssh_profile_id`（档案是共享的，151 绑 76 台）；
2. 连上**先比 sysname**，不符立即断开、一条命令都不发；
3. **只发草稿里的命令**，`sendable=false` 就拒绝执行；
4. **全程不下发 `save`**——设备重启后必须自动回到启动配置，这是最后一道兜底。

用法：
    cd backend && ENFORCE_MODE=apply .venv/bin/python ../test/.../release_step2_send_draft.py
"""

import hashlib
import json
import os
import sys
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.enforce_service import connect  # noqa: E402
from netpulse.release_service import run_release  # noqa: E402

RECORD_ID = int(os.environ.get("RECORD_ID", "476"))
EXPECT_SYSNAME = "test"          # §15.9 记的写入实验机 sysname

engine = db.make_engine(main.load_password())
keys = load_keys(main.load_master().decode("ascii"))
with Session(engine) as session:
    record = session.get(models.BlockRecord, RECORD_ID)
    if record is None:
        print(f"没有阻断记录 {RECORD_ID}")
        raise SystemExit(1)
    switch = session.get(models.Switch, record.switch_id)
    print(f"目标：id={switch.id} ip={switch.ip_address} 固件={switch.firmware_version}")
    print(f"记录：port={record.port_name} action={record.action_taken} released={record.released}")

    # 先拿草稿（这一步只读设备），**照草稿发**而不是自己拼命令
    draft = run_release(session, RECORD_ID, operator="admin",
                        now=datetime.now(timezone.utc), keys=keys)
    print("\n=== 草稿 ===")
    print(json.dumps(draft, ensure_ascii=False, indent=2, default=str)[:1600])
    if draft.get("released"):
        print("已经一致，无需下发。")
        raise SystemExit(0)
    sendable = draft.get("sendable")
    steps = draft.get("steps") or []
    if sendable is not True:
        print(f"sendable={sendable} —— **草稿不可照抄下发**，停。")
        raise SystemExit(2)

    channel = connect(switch, keys)
    try:
        sysname = channel.conn.find_prompt()
        print(f"\n提示符：{sysname!r}")
        if EXPECT_SYSNAME not in sysname.lower():
            print(f"sysname 对不上（期望含 {EXPECT_SYSNAME}）——**立即断开，一条命令都不发**")
            raise SystemExit(3)

        before_all = channel.conn.send_command("display current-configuration")
        h_before = hashlib.sha256(before_all.encode("utf-8", "replace")).hexdigest()[:16]
        print(f"下发前整份配置哈希：{h_before}")

        for step in steps:
            for line in step["commands"]:
                if line.lower().startswith("save") or line.lower().startswith("write"):
                    print(f"草稿里出现保存命令 {line!r} —— 拒绝执行")
                    raise SystemExit(4)
            port = step["commands"][0].split(None, 1)[1]
            for cmd in step["commands"][1:]:
                fb = channel.send_config(port, cmd)
                print(f"下发 {cmd!r} 回显：{fb.strip()[:200]!r}")
            back = channel.read_port_config(port)
            print(f"读回 {port}：\n{back.strip()[:400]}")

        after_all = channel.conn.send_command("display current-configuration")
        h_after = hashlib.sha256(after_all.encode("utf-8", "replace")).hexdigest()[:16]
        print(f"\n下发后整份配置哈希：{h_after}（与之前{'不同=确实改了' if h_after != h_before else '相同=没改动'}）")
        print("未下发 save：端口改动不落启动配置，设备重启会自动回到原样。")
    finally:
        # `NetmikoChannel` 没有 close()，通道内部是 netmiko 连接——只能这样收。
        # （`enforce_service.ChannelPool.close()` 才是在池子上层做的封装。）
        channel.conn.disconnect()

    # 再判一次：现在应当「配置与快照一致」→ released=true
    again = run_release(session, RECORD_ID, operator="admin",
                        now=datetime.now(timezone.utc), keys=keys)
    session.commit()
    print("\n=== 第二次解除判定 ===")
    print(json.dumps(again, ensure_ascii=False, indent=2, default=str)[:900])
engine.dispose()
