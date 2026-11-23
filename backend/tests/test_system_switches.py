"""系统能力开关清单（2026-11-23，V7 §8.9）。**离线**：不连设备、不碰达梦。

钉住三件事：① 清单结构完整、键唯一；② 「未配置 ≠ 关」的跟随语义
（`TRAP_TRIGGERED_PROBE` 跟随 `ENFORCE_MODE`）；③ 清单里不出现凭证类环境变量。
"""

import json
import os
import unittest
from unittest import mock

from netpulse.system_switches import overview

REQUIRED = {"group", "key", "label", "kind", "raw", "raw_text", "effective",
            "effective_text", "default_text", "description", "restart",
            "coupling", "doc", "risk"}


class _Store:
    def __init__(self, value=None, period=None):
        self.value = value
        self.period = period

    def get(self):
        return self.value

    def get_period(self):
        return self.period


def _by_key(data, key):
    return next(item for item in data["items"] if item["key"] == key)


class InventoryShapeTests(unittest.TestCase):
    def test_items_have_a_stable_shape_and_unique_keys(self):
        data = overview(_Store(19, 150))
        keys = [item["key"] for item in data["items"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertGreaterEqual(len(keys), 15)
        for item in data["items"]:
            self.assertEqual(set(item), REQUIRED, item["key"])
            self.assertTrue(item["group"] and item["description"])
            self.assertIsInstance(item["coupling"], list)
            for couple in item["coupling"]:
                self.assertEqual(set(couple), {"key", "text"})
                self.assertTrue(couple["text"])
        self.assertEqual(data["groups"],
                         list(dict.fromkeys(item["group"] for item in data["items"])))

    def test_credentials_never_enter_the_inventory(self):
        env = {"APP_MASTER_KEY": "master-key-SENTINEL",
               "NETPULSE_PASSWORD": "db-password-SENTINEL",
               "NETPULSE_ADMIN_PASSWORD": "admin-SENTINEL"}
        with mock.patch.dict(os.environ, env, clear=True):
            text = json.dumps(overview(_Store(19, 150)), ensure_ascii=False)
        for secret in env.values():
            self.assertNotIn(secret, text)


class FollowCouplingTests(unittest.TestCase):
    def _probe(self, env):
        with mock.patch.dict(os.environ, env, clear=True):
            return _by_key(overview(_Store(19, 150)), "TRAP_TRIGGERED_PROBE")

    def test_unset_follows_enforce_mode(self):
        off = self._probe({"ENFORCE_MODE": "off"})
        self.assertIsNone(off["raw"])
        self.assertFalse(off["effective"])
        self.assertIn("跟随 ENFORCE_MODE=off", off["effective_text"])

        applied = self._probe({"ENFORCE_MODE": "apply"})
        self.assertIsNone(applied["raw"])
        self.assertTrue(applied["effective"])
        self.assertIn("跟随 ENFORCE_MODE=apply", applied["effective_text"])
        # 「未配置」与「生效=开」必须同时可见，否则会被读成「没开」
        self.assertEqual(applied["raw_text"], "未配置")

    def test_explicit_value_wins(self):
        self.assertFalse(self._probe({"ENFORCE_MODE": "apply",
                                      "TRAP_TRIGGERED_PROBE": "0"})["effective"])
        self.assertTrue(self._probe({"ENFORCE_MODE": "off",
                                     "TRAP_TRIGGERED_PROBE": "1"})["effective"])


class RuntimeParamTests(unittest.TestCase):
    def test_p_and_w_show_stored_vs_fallback(self):
        stored = overview(_Store(19, 150))
        self.assertEqual(_by_key(stored, "COLLECT_REPLICAS")["raw"], 19)
        self.assertEqual(_by_key(stored, "COLLECT_PERIOD_SEC")["raw"], 150)

        fallback = overview(_Store(None, None))
        w = _by_key(fallback, "COLLECT_REPLICAS")
        p = _by_key(fallback, "COLLECT_PERIOD_SEC")
        # 回落值不当成「配置原文」——否则「没人确认过」会被读成「确认过这个数」
        self.assertIsNone(w["raw"])
        self.assertIsNone(p["raw"])
        self.assertIn("默认回落", w["effective_text"])
        self.assertIn("默认回落", p["effective_text"])

    def test_enforce_mode_unknown_value_falls_back_to_off(self):
        with mock.patch.dict(os.environ, {"ENFORCE_MODE": "banana"}, clear=True):
            mode = _by_key(overview(_Store(19, 150)), "ENFORCE_MODE")
        self.assertEqual(mode["effective"], "off")


if __name__ == "__main__":
    unittest.main()