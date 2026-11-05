"""日志配置：**时间一律 UTC，业务日志不许被丢掉**（T6，2026-11-05）。

三个进程的日志各有各的主人，所以这里不去"接管"，只动**时间**这一个维度：

| 进程 | formatter 从哪来 | 我们做什么 |
|---|---|---|
| api | uvicorn 的 `LOGGING_CONFIG` | 覆盖 `formatTime` 的 3 个类属性 + 改 fmt 加时间前缀 + 给 root 装 handler |
| worker / beat / maintenance / enforce | celery 的 `Logging.setup()` | 只覆盖那 3 个类属性，fmt 原样不动 |

**为什么不换 formatter**（复核推翻的第一版设计）：celery 的 `ColorFormatter` 覆盖了
`format()` / `formatException()` 做上色与异常拼接，uvicorn 的 `DefaultFormatter` /
`AccessFormatter` 覆盖了 `formatMessage()` 填 `%(levelprefix)s` / `%(request_line)s`
——换掉它们就丢字段。而这三个类都**不覆盖 `formatTime`**（实测），所以改基类的
扩展点即可全覆盖。

**为什么不连 `setup_logging` 信号**：celery 见到**任何**接收者就跳过自己整套配置
（`celery/app/log.py`：`if not receivers:`），我们会失去它的 handler 与多进程 logger。
类属性方案在 formatter 创建之前就生效，比信号更早也更稳。
"""

from __future__ import annotations

import copy
import logging
import time


def install_utc_time() -> None:
    """把所有 `logging.Formatter` 的时间改成 UTC + ISO8601 + `Z`。**幂等**。

    三个属性都是 `logging.Formatter` 的文档化扩展点，不是 monkey-patch：

    - `converter`：`time.localtime` → `time.gmtime`；
    - `default_time_format` / `default_msec_format`：只在 formatter 没有显式
      `datefmt` 时生效。实测本仓三个进程的 `datefmt` 都是 `None`（celery 的
      `ColorFormatter` 与 uvicorn 的两个 formatter 都没有设），所以这里能兜住。

    显式设过 `datefmt` 的 formatter 会绕过这两个常量——以后若有人加，
    时间就不会是 UTC，`test_logging_utc.py` 的第 3 条会红。
    """
    logging.Formatter.converter = time.gmtime
    logging.Formatter.default_time_format = "%Y-%m-%dT%H:%M:%S"
    logging.Formatter.default_msec_format = "%s.%03dZ"


def configure_root(level: int = logging.INFO) -> None:
    """给 root 装一个 handler，**幂等**。修的是「业务日志一条都不出」。

    原来全仓没有任何 logging 配置：`root.handlers = []`、`root.level = 30`，于是
    api 进程里 `netpulse.*` 的 `_LOG.info(...)` 落在 `logging.lastResort` ——
    **INFO 直接丢弃**，WARNING / ERROR 打出去也没有时间和级别。uvicorn 的
    `dictConfig` 只配 `uvicorn` / `uvicorn.error` / `uvicorn.access`，**不碰 root**。

    `uvicorn` / `uvicorn.access` 的 `propagate` 都是 `false`（实测），所以加了
    root handler **不会**把 uvicorn 的行打两遍。
    """
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    # 已经是更细的级别就别抬高（比如调试时设了 DEBUG）。
    if root.level > level:
        root.setLevel(level)


def uvicorn_log_config() -> dict:
    """uvicorn 的日志配置：保留它自己的 formatter 类，只补时间前缀。

    0.54 的 `LOGGING_CONFIG` 里两个 formatter 的 fmt **都不含 `%(asctime)s`**，
    所以只覆盖 `formatTime` 是空转——想让正文带时间，必须改 fmt。这里的 `"()"` 
    仍指向 `uvicorn.logging.DefaultFormatter` / `AccessFormatter`：`%(levelprefix)s`
    与 `%(request_line)s` 只有它们的 `formatMessage()` 会填。

    `use_colors=False`：journald 不是 tty，别把 ANSI 转义写进日志文件。
    `disable_existing_loggers` 保持 False：否则 `netpulse.*` 的 logger 会被禁用
    （它们是 import 期就建好的）。
    """
    from uvicorn.config import LOGGING_CONFIG

    config = copy.deepcopy(LOGGING_CONFIG)
    formatters = config.get("formatters", {})
    for name in ("default", "access"):
        formatter = formatters.get(name)
        if formatter is None:                 # uvicorn 改版后的兜底：不猜测结构
            continue
        fmt = formatter.get("fmt", "")
        if not fmt.startswith("%(asctime)s "):
            formatter["fmt"] = "%(asctime)s " + fmt
        formatter["use_colors"] = False
    config["disable_existing_loggers"] = False
    return config
