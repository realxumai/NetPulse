"""建一个一次性的验证用户，用产品自己的 ensure_user，跑完即可停用。

为什么不用 admin：admin 的口令只存在于启动进程的环境里，脚本拿不到。
ensure() 遇到同名用户直接返回 exists，**不会重置已有用户的口令**，
所以重复跑是安全的。
"""

import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy.orm import Session  # noqa: E402

from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.ensure_user import ensure  # noqa: E402
from netpulse.models import User  # noqa: E402

USER = "l2mam-verify"
PWD = "l2mam-verify-pw"


def main() -> int:
    # load_password() 读的是 dm8/netpulse.pwd，与服务进程同一份
    state = ensure(USER, PWD)
    print(f"ensure({USER}) -> {state}")

    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        u = s.query(User).filter_by(username=USER).one()
        # ensure() 遇到已存在的用户会直接返回、**不改口令也不看 is_active**。
        # 这里显式置为启用：验证完把账号停掉，下次跑本脚本再打开。
        # 口令是公开写在脚本里的弱口令，不该长期处于可登录状态。
        if not u.is_active:
            u.is_active = True
            s.commit()
            print("已重新启用该验证用户")
        print(f"该用户 role={u.role} is_active={u.is_active}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
