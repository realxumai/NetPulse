"""日志时间统一 UTC（T6，2026-11-05）：改回去就红。

三条要同时成立，缺一条运维就会看到「行首 11:58 / 正文 03:58Z」这类错位：

1. **时间口径**：celery 与 uvicorn 的 formatter 都走 `logging.Formatter` 的
   `formatTime`，改 3 个类属性即可全覆盖（不是换 formatter——那会丢
   `%(levelprefix)s` / `%(request_line)s` 与上色）；
2. **uvicorn 的 fmt 必须带 `%(asctime)s`**：0.54 的默认 fmt 里根本没有时间字段，
   只覆盖 `formatTime` 是空转；
3. **root 要有 handler**：uvicorn 的 `dictConfig` 不碰 root，不显式加，
   `netpulse.*` 的 INFO 一条都不会出现（原来就是）。

**写测试的坑**：`LogRecord.msecs` 在**构造时**由 `created` 派生，构造后再改
`record.created` 不会同步它——所以时间戳要在构造时给，否则毫秒断言拿错值。
"""

import logging
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

sys.path.insert(0, str(BACKEND))

from netpulse.logsetup import configure_root, install_utc_time, uvicorn_log_config  # noqa: E402


def _build(created: float, message: str = "hello") -> logging.LogRecord:
    """时间戳**在构造时**给进去（`created` 与 `msecs` 才会一致）。"""
    record = logging.LogRecord("netpulse.demo", logging.INFO, __file__, 1, message, None, None)
    record.created = created
    record.msecs = (created - int(created)) * 1000
    record.relativeCreated = 0
    return record


_record = _build



class UtcTimeFormatTests(unittest.TestCase):
    #: 2026-11-05T01:58:01.123Z
    CREATED = 1762307881.123456

    def setUp(self):
        self._saved = (logging.Formatter.converter,
                       logging.Formatter.default_time_format,
                       logging.Formatter.default_msec_format)
        install_utc_time()
        self.addCleanup(self._restore)

    def _restore(self):
        (logging.Formatter.converter,
         logging.Formatter.default_time_format,
         logging.Formatter.default_msec_format) = self._saved

    def test_celery_formatter_prints_utc_iso(self):
        """celery 的 `ColorFormatter` 不覆盖 `formatTime`，类属性直接生效。"""
        from celery.utils.log import ColorFormatter

        fmt = "[%(asctime)s: %(levelname)s/%(processName)s] %(message)s"
        text = ColorFormatter(fmt).format(_record(self.CREATED))
        self.assertRegex(text, r"^\[\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z: ")
        expected = datetime.fromtimestamp(self.CREATED, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        self.assertIn(expected + ".123Z", text)

    def test_uvicorn_formatter_prints_utc_iso(self):
        import uvicorn.logging

        text = uvicorn.logging.DefaultFormatter(
            fmt="%(asctime)s %(levelprefix)s %(message)s", use_colors=False,
        ).format(_record(self.CREATED))
        self.assertRegex(text, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z ")


class UvicornConfigTests(unittest.TestCase):
    def setUp(self):
        self.config = uvicorn_log_config()

    def test_default_and_access_formats_carry_time(self):
        for name in ("default", "access"):
            formatter = self.config["formatters"][name]
            self.assertIn("%(asctime)s", formatter["fmt"], f"{name} 缺时间字段")
            self.assertFalse(formatter["use_colors"], "journald 不是 tty，别写 ANSI")

    def test_keeps_uvicorn_own_formatter_classes(self):
        """`%(levelprefix)s` / `%(request_line)s` 只有 uvicorn 自己的类会填。"""
        self.assertEqual(self.config["formatters"]["default"]["()"],
                         "uvicorn.logging.DefaultFormatter")
        self.assertEqual(self.config["formatters"]["access"]["()"],
                         "uvicorn.logging.AccessFormatter")
        self.assertIn("%(levelprefix)s", self.config["formatters"]["default"]["fmt"])
        self.assertIn("%(request_line)s", self.config["formatters"]["access"]["fmt"])

    def test_does_not_disable_existing_loggers(self):
        self.assertFalse(self.config["disable_existing_loggers"],
                         "置 True 会把 netpulse.* 的 logger 一起禁用（它们是 import 期建的）")


class RootHandlerTests(unittest.TestCase):
    def setUp(self):
        self.root = logging.getLogger()
        self._saved = (self.root.handlers[:], self.root.level)
        self.root.handlers = []
        self.root.setLevel(logging.WARNING)
        self.addCleanup(self._restore)

    def _restore(self):
        self.root.handlers, level = self._saved
        self.root.setLevel(level)

    def test_configure_root_is_idempotent(self):
        configure_root()
        configure_root()
        self.assertEqual(len(self.root.handlers), 1, "重复调用不许叠加 handler")
        self.assertLessEqual(self.root.level, logging.INFO, "业务 INFO 必须能出来")

    def test_configure_root_keeps_explicit_debug_level(self):
        self.root.setLevel(logging.DEBUG)
        configure_root()
        self.assertEqual(self.root.level, logging.DEBUG, "不许把 DEBUG 抬回 INFO")


class WiringTests(unittest.TestCase):
    """接线钉住：三处任意一处被改回去，这里就红。"""

    def test_main_wires_log_config(self):
        source = (BACKEND / "netpulse" / "main.py").read_text()
        self.assertIn("install_utc_time()", source)
        self.assertIn("configure_root()", source)
        self.assertIn("log_config=uvicorn_log_config()", source)

    def test_celery_app_installs_utc_time(self):
        source = (BACKEND / "netpulse" / "celery_app.py").read_text()
        self.assertIn("install_utc_time()", source)
        self.assertNotIn("setup_logging.connect",
                         source, "连 setup_logging 会让 celery 跳过整套日志配置")

    def test_shell_logs_use_utc(self):
        source = (REPO / "scripts" / "netpulse.sh").read_text()
        # 只钉 `show_logs()` 那一条：脚本里还有别的 `journalctl`（状态自检用 200 行）。
        line = next(l for l in source.splitlines() if 'journalctl -u "$s"' in l)
        self.assertIn("--utc", line, "行首是 journald 的本地时间，不加 --utc 会一行两个时区")
        self.assertIn("short-iso-precise", line)


if __name__ == "__main__":
    unittest.main()
