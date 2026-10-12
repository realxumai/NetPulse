"""停掉一次性验证用户。

口令 `l2mam-verify-pw` 是公开写在 make_verify_user.py 里的弱口令，
验证完必须停用，不能长期可登录。需要再跑验证时先执行 make_verify_user.py。
"""

import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import User  # noqa: E402

USER = "l2mam-verify"


def main() -> int:
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        u = s.query(User).filter_by(username=USER).one_or_none()
        if u is None:
            print("该用户不存在，无需停用")
            return 0
        if not u.is_active:
            print("该用户已是停用状态")
            return 0
        u.is_active = False
        s.commit()
        print(f"已停用 {USER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
