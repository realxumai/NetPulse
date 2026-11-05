"""达梦会话。不建表，也不在日志里输出连接串。"""

from datetime import datetime, timezone
from urllib.parse import quote_plus

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(value: datetime | None) -> str | None:
    """跨线时间串的唯一出口（V7 §3240）。

    **这个函数存在的唯一理由**：前端 `fmtTime` / `durationText` 走 `new Date()` /
    `Date.parse()`，而**不带 `Z` 的 ISO 串会被按浏览器本地时区解析**。值本来是 UTC、
    串里没写 Z，界面就早 8 小时。所以出口只有一个，且必须带 Z。

    归一化是故意的：aware 输入先转 UTC 再丢 tzinfo，否则 `+08:00` 的墙上钟会被直接
    加个 `Z`（同样错 8 小时）。V7 §647 的 `duration_sec` 事故就是 naive/aware 混用
    的产物——这里不允许出现第二种解释。

    精度到秒：与历史实现一致，`fmtTime` 也只显示到秒。
    """
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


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
