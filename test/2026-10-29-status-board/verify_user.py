"""一次性验收账号的开关（浏览器点测用）。

`python verify_user.py on` / `off`。口令是公开写在脚本里的弱口令，
**验收结束必须 off**，不能长期处于可登录状态（同 2026-10-12 的做法）。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.ensure_user import ensure  # noqa: E402
from netpulse.models import User  # noqa: E402

USER = "status-verify"
PWD = "status-verify-pw-2026"


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "on"
    if action == "on":
        print("ensure ->", ensure(USER, PWD))
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(engine) as session:
        user = session.query(User).filter_by(username=USER).one_or_none()
        if user is None:
            print("用户不存在")
            return 1
        user.is_active = action == "on"
        session.commit()
        print(f"{USER} is_active={user.is_active}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
