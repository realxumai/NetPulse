"""创建第一个界面用户（2026-11-05 B0-2：建表脚本不再内置 admin/admin）。

口令优先从 `NETPULSE_ADMIN_PASSWORD` 读；没给就用 `secrets` 现生成一个，
**只在终端打印一次、不落盘、不写 /etc/netpulse.env**。已存在同名用户时不覆盖。
"""

import os
import secrets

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
    username = os.environ.get("NETPULSE_ADMIN_USER") or "admin"
    password = os.environ.get("NETPULSE_ADMIN_PASSWORD") or ""
    generated = not password
    if generated:
        password = secrets.token_urlsafe(18)
    state = ensure(username, password)
    print(state)
    if generated and state == "created":
        print(f"首次管理员口令（只显示这一次，请立即保存）：{password}")
    elif generated:
        print("用户已存在，未生成新口令（如需重置请走 PUT /api/v1/session/password）。")


if __name__ == "__main__":
    main()
