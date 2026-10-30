"""停摆演练的只读核对脚本（2026-10-30，V7 §二十七）。

只读，不写库。打印三样东西，用来判「停摆真的发生了 / 摘要真的发出去了 / 恢复了一轮内回在线」：

1. `task_runs` 最近若干条（`collect_huawei` 与 `status_maintenance` 各自的状态与 message）；
2. `switch_status` 按 `state` 计数 + 最新 `observed_at`；
3. `alert_channels` 的启用通道（**不打印配置**，列表接口也不回显）。

跑法：
    backend/.venv/bin/python test/2026-10-30-soak/drill_check.py [条数]
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.alert_channels import decode_config  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: E402,F401  # 注册 dm+dmPython 方言
from netpulse.models import AlertChannel, SwitchStatusModel, TaskRun  # noqa: E402


def main() -> None:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        password = env.strip()
    else:
        password = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    master = (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    keys = load_keys(master)

    engine = make_engine(password)
    with Session(engine) as session:
        print("== task_runs ==")
        rows = session.scalars(
            select(TaskRun).order_by(TaskRun.id.desc()).limit(limit)
        ).all()
        for row in rows:
            message = (row.message or "")[:220]
            print(f"{row.id:>6} {row.task_name:<20} {row.status:<10} "
                  f"{row.started_at} -> {row.finished_at} | {message}")

        print("== switch_status ==")
        latest = session.scalar(select(func.max(SwitchStatusModel.observed_at)))
        print("latest observed_at:", latest)
        for state, count in session.execute(
            select(SwitchStatusModel.state, func.count())
            .group_by(SwitchStatusModel.state)
        ).all():
            print(f"  {state:<14} {count}")

        print("== alert_channels ==")
        for row in session.scalars(select(AlertChannel).order_by(AlertChannel.id)).all():
            try:
                config = decode_config(row.config_json, keys)
                host = config["url"].split("/")[2]
            except Exception as exc:  # 解不开也要能列出来，不因一条坏行中断
                host = f"<config_error: {type(exc).__name__}>"
            print(f"  #{row.id} {row.name!r} enabled={row.enabled} host={host}")


if __name__ == "__main__":
    main()
