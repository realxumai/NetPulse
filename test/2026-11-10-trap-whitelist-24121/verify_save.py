"""在 241.21 上验证 `save` 的判定修复（只读 + 一次幂等 save）。

用法：cd backend && .venv/bin/python ../test/2026-11-10-trap-whitelist-24121/verify_save.py

背景：2026-11-10 页面上点「保存启动配置」，设备问了 `[Y/N]`，我们答了 `Y`，
但票判 `ok=false`，界面把那半句 `Are you sure to continue?[Y/N]` 当失败原因。
取证发现两件事：① 成功字样在答 `Y` 之后的**下一段**输出里；
② 这代固件（`V100R006C05`）保存成功**只说** `Now saving the current
configuration to the slot 0 .`，一个 `successfully` 都没有。
"""
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

from sqlalchemy import select                      # noqa: E402
from sqlalchemy.orm import Session                 # noqa: E402

from netpulse.config_push import DeviceSession     # noqa: E402
from netpulse.crypto import load_keys              # noqa: E402
from netpulse.db import make_engine                # noqa: E402
from netpulse.main import load_master, load_password  # noqa: E402
from netpulse.models import Switch                 # noqa: E402


def main() -> int:
    switch_id = int(sys.argv[1]) if len(sys.argv) > 1 else 319
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        switch = session.scalars(select(Switch).where(Switch.id == switch_id)).one()
        name, firmware = switch.name, switch.firmware_version

    dev = DeviceSession(switch, keys, conn_timeout=30)
    try:
        out = dev.save_startup()
    finally:
        dev.close()

    print(f"switch {switch_id} {name} / {firmware}")
    print("ok     =", out.get("ok"))
    print("basis  =", out.get("basis"))
    print("reason =", out.get("reason"))
    print("detail =", json.dumps(out.get("detail"), ensure_ascii=False))
    print("==== output ====")
    print(out.get("output"))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
