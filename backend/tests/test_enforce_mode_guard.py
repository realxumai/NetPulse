"""B2-4：enforce worker 侧的模式复核（2026-11-05，S-05b 纵深防御）。

调用方 `collect_worker._dispatch_enforce` 已保证只有 `mode == "apply"` 且
`ENFORCE_DISPATCH=celery` 才投递；伪造的队列消息**根本不经过那道判据**，
所以 worker 自己必须再看一次模式。这是补齐信任边界，不是修「绕过 off」。
"""

import unittest
from unittest import mock

from netpulse.celery_app import enforce_round_task


class EnforceModeGuardTests(unittest.TestCase):
    def test_off_mode_never_opens_a_db_connection(self):
        payloads = [{"a": 1}, {"b": 2}]
        with mock.patch("netpulse.enforce_service.mode", return_value="off"), \
             mock.patch("netpulse.db.make_engine",
                        side_effect=AssertionError("off 模式不该连库/连设备")):
            result = enforce_round_task(payloads)
        self.assertEqual(result["reason"], "enforce_mode_not_apply")
        self.assertEqual(result["skipped"], 2)
        self.assertEqual(result["sent"], 0)

    def test_dry_run_is_also_held(self):
        with mock.patch("netpulse.enforce_service.mode", return_value="dry_run"):
            result = enforce_round_task([])
        self.assertEqual(result["reason"], "enforce_mode_not_apply")


if __name__ == "__main__":
    unittest.main()
