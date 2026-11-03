"""达梦会话。不建表，也不在日志里输出连接串。"""

from datetime import datetime, timezone
from urllib.parse import quote_plus

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def make_engine(password: str, host: str = "127.0.0.1", port: int = 5236, user: str = "NETPULSE"):
    url = f"dm+dmPython://{quote_plus(user)}:{quote_plus(password)}@{host}:{port}"
    # 逐设备轮询（2026-11-03）：collect worker 是 `--pool=threads --concurrency=19`，
    # 每个任务开一个 Session，同时也存在 status/enforce 的短会话。SQLAlchemy 缺省
    # 5+10 会在 19 台并发时排队等连接（现象是"轮询卡住"而不是报错）。
    from netpulse.stores import configured_workers

    size = max(4, int(configured_workers()))
    return create_engine(
        url, pool_size=size + 4, max_overflow=4,
        pool_pre_ping=True, pool_recycle=1800, pool_timeout=30)


def reload(session: Session, model, **unique):
    """IDENTITY 不从驱动读回。插入后按唯一键再查一次。"""
    session.flush()
    stmt = select(model)
    for key, value in unique.items():
        stmt = stmt.where(getattr(model, key) == value)
    found = session.scalars(stmt).one()
    return found
