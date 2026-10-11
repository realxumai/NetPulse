"""达梦会话。不建表，也不在日志里输出连接串。"""

from datetime import datetime, timezone
from urllib.parse import quote_plus

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def make_engine(password: str, host: str = "127.0.0.1", port: int = 5236, user: str = "NETPULSE"):
    url = f"dm+dmPython://{quote_plus(user)}:{quote_plus(password)}@{host}:{port}"
    return create_engine(url)


def reload(session: Session, model, **unique):
    """IDENTITY 不从驱动读回。插入后按唯一键再查一次。"""
    session.flush()
    stmt = select(model)
    for key, value in unique.items():
        stmt = stmt.where(getattr(model, key) == value)
    found = session.scalars(stmt).one()
    return found
