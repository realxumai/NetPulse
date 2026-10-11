"""创建第一个界面用户。口令只从环境变量读，不打印。"""

import os

from sqlalchemy.orm import Session

from sqlalchemy import select

from netpulse.auth import hash_password
from netpulse.checks import require_chars
from netpulse.db import make_engine, utcnow
from netpulse.main import load_password
from netpulse.models import User


def ensure(username: str, password: str) -> str:
    require_chars("username", username)
    if not username or not password:
        raise SystemExit("需要 NETPULSE_ADMIN_USER 和 NETPULSE_ADMIN_PASSWORD")
    engine = make_engine(load_password())
    with Session(engine) as session:
        found = session.scalars(select(User).where(User.username == username)).one_or_none()
        if found is not None:
            return "exists"
        session.add(
            User(
                username=username,
                password_hash=hash_password(password),
                is_active=True,
                created_at=utcnow(),
            )
        )
        session.commit()
    return "created"


def main():
    state = ensure(os.environ.get("NETPULSE_ADMIN_USER") or "", os.environ.get("NETPULSE_ADMIN_PASSWORD") or "")
    print(state)


if __name__ == "__main__":
    main()
