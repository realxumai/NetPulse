"""P1 授权 VLAN：纯判定与契约测试（不连达梦、不连设备）。"""

import unittest
from datetime import datetime, timedelta
from unittest import mock

from netpulse import whitelist_vlan
from netpulse.errors import ApiError
from netpulse.fingerprint import request_fingerprint
from netpulse.models import Whitelist
from netpulse.services import _authorized_vlan, _current_vlan_view, _whitelist_payload
from netpulse.whitelist_vlan import (
    ALREADY_SET,
    FILL_ONLINE,
    FILL_STALE,
    MANUAL_SKIPPED,
    NO_EVIDENCE,
    NO_LOCATION,
    NON_TERMINAL,
    VLAN_UNKNOWN,
    Busy,
    apply_position,
    classify,
)

NOW = datetime(2026, 11, 19, 12, 0, 0)
FRESH = NOW - timedelta(days=1)
STALE = NOW - timedelta(days=8)


def base(**overrides):
    values = dict(
        whitelist_id=1,
        mac="aa:bb:cc:dd:ee:ff",
        before=None,
        vlan_source=None,
        ledger_status="online",
        current_switch_id=1,
        current_port_ifindex=13,
        port_id=99,
        port_role="user",
        port_name="GigabitEthernet0/0/9",
        link_type="access",
        allowed_vlans=None,
        access_vlan=321,
        last_backup_time=FRESH,
        now=NOW,
        refresh_observed=False,
    )
    values.update(overrides)
    return classify(**values)


class WhitelistVlanClassifyTests(unittest.TestCase):
    def test_online_fresh_is_observed(self):
        item = base()
        self.assertEqual(item.category, FILL_ONLINE)
        self.assertTrue(item.write)
        self.assertEqual(item.vlan, 321)
        self.assertEqual(item.source, "observed")
        self.assertEqual(item.observed_at, FRESH)

    def test_offline_or_stale_is_observed_stale(self):
        self.assertEqual(base(ledger_status="offline").category, FILL_STALE)
        self.assertEqual(base(last_backup_time=STALE).category, FILL_STALE)
        self.assertEqual(base(last_backup_time=STALE).source, "observed_stale")

    def test_manual_is_never_overwritten(self):
        item = base(before=321, vlan_source="manual", access_vlan=3500)
        self.assertEqual(item.category, MANUAL_SKIPPED)
        self.assertFalse(item.write)

    def test_existing_observed_needs_refresh_flag(self):
        item = base(before=321, vlan_source="observed")
        self.assertEqual(item.category, ALREADY_SET)
        self.assertFalse(item.write)
        refreshed = base(before=321, vlan_source="observed", refresh_observed=True)
        self.assertEqual(refreshed.category, FILL_ONLINE)
        self.assertTrue(refreshed.write)

    def test_non_terminal_roles_and_trunk_features(self):
        for role in ("uplink", "downlink", "management", "trusted", "phone", "ap"):
            self.assertEqual(base(port_role=role).category, NON_TERMINAL, role)
        self.assertEqual(base(port_name="Eth-Trunk1").category, NON_TERMINAL)
        self.assertEqual(base(link_type="trunk").category, NON_TERMINAL)
        self.assertEqual(base(link_type="hybrid").category, NON_TERMINAL)
        self.assertEqual(base(allowed_vlans="10 20 30").category, NON_TERMINAL)

    def test_default_access_without_link_type_is_allowed(self):
        item = base(link_type=None)
        self.assertEqual(item.category, FILL_ONLINE)

    def test_vlan_null_is_not_guessed(self):
        item = base(access_vlan=None)
        self.assertEqual(item.category, VLAN_UNKNOWN)
        self.assertFalse(item.write)

    def test_no_backup_is_no_evidence(self):
        item = base(last_backup_time=None)
        self.assertEqual(item.category, NO_EVIDENCE)
        self.assertFalse(item.write)

    def test_no_ledger_or_port(self):
        self.assertEqual(base(current_switch_id=None).category, NO_LOCATION)
        self.assertEqual(base(current_port_ifindex=None).category, NO_LOCATION)
        self.assertEqual(base(port_id=None).category, NO_LOCATION)


class WhitelistVlanContractTests(unittest.TestCase):
    def test_authorized_vlan_integer_validation(self):
        self.assertIsNone(_authorized_vlan(None))
        self.assertEqual(_authorized_vlan(1), 1)
        self.assertEqual(_authorized_vlan(4094), 4094)
        for value in (0, 4095, -1, "321", "", True, 321.0):
            with self.assertRaises(ApiError, msg=repr(value)):
                _authorized_vlan(value)

    def test_payload_carries_vlan_metadata(self):
        row = Whitelist(
            id=7,
            mac_address="aa:bb:cc:dd:ee:ff",
            authorized_vlan=321,
            vlan_source="manual",
            vlan_initialized_at=NOW,
            vlan_observed_at=None,
            status="active",
            created_at=NOW,
        )
        data = _whitelist_payload(row)["data"]
        self.assertEqual(data["authorized_vlan"], 321)
        self.assertEqual(data["vlan_source"], "manual")
        self.assertEqual(data["vlan_initialized_at"], "2026-11-19T12:00:00Z")
        self.assertIsNone(data["vlan_observed_at"])

    def test_current_vlan_known_and_stale(self):
        vlan, observed, known, stale = _current_vlan_view(
            has_port=True, access_vlan=321, last_backup_time=FRESH, now=NOW)
        self.assertEqual(vlan, 321)
        self.assertEqual(observed, FRESH)
        self.assertTrue(known)
        self.assertFalse(stale)
        _, _, known, stale = _current_vlan_view(
            has_port=True, access_vlan=321, last_backup_time=STALE, now=NOW)
        self.assertTrue(known)
        self.assertTrue(stale)
        for kwargs in (
            dict(has_port=False, access_vlan=321, last_backup_time=FRESH),
            dict(has_port=True, access_vlan=None, last_backup_time=FRESH),
            dict(has_port=True, access_vlan=321, last_backup_time=None),
        ):
            _, _, known, stale = _current_vlan_view(now=NOW, **kwargs)
            self.assertFalse(known)
            self.assertFalse(stale)

    def test_external_fingerprint_includes_vlan(self):
        plain = request_fingerprint("POST", "/api/v1/external/whitelists", "aa:bb:cc:dd:ee:ff")
        v321 = request_fingerprint("POST", "/api/v1/external/whitelists", "aa:bb:cc:dd:ee:ff",
                                   extra="authorized_vlan=321")
        v322 = request_fingerprint("POST", "/api/v1/external/whitelists", "aa:bb:cc:dd:ee:ff",
                                   extra="authorized_vlan=322")
        self.assertNotEqual(plain, v321)
        self.assertNotEqual(v321, v322)


class WhitelistVlanApplyTests(unittest.TestCase):
    """页面落库入口（2026-12-02）。**不连库**：plan / apply_plan 都换成桩。

    这里钉三件事，都是「单测全绿也看不出来」的接线：
      1. `refresh_observed` 必须**同一份**传给 plan 与 apply_plan——只传给一边，
         预览显示 3 条、落库写 12 条；
      2. 锁被占用时抛 `Busy`（端点据此换 409），不能悄悄排队再来一次；
      3. 锁在异常后必须释放，否则一次失败会把后面所有落库永久挡住。
    """

    def setUp(self):
        self.session = object()
        self.result = whitelist_vlan.Plan()

    def test_passes_same_refresh_flag_to_plan_and_apply(self):
        with mock.patch.object(whitelist_vlan, "plan", return_value=self.result) as fake_plan, \
                mock.patch.object(whitelist_vlan, "apply_plan", return_value=7) as fake_apply:
            result, written = apply_position(
                self.session, operator="alice",
                now=NOW, refresh_observed=True, ip_source="10.0.0.9")
        self.assertIs(result, self.result)
        self.assertEqual(written, 7)
        self.assertEqual(fake_plan.call_args.kwargs, {"now": NOW, "refresh_observed": True})
        self.assertEqual(fake_apply.call_args.kwargs, {
            "operator": "alice", "now": NOW,
            "refresh_observed": True, "ip_source": "10.0.0.9"})

    def test_defaults_do_not_refresh_existing_observed(self):
        with mock.patch.object(whitelist_vlan, "plan", return_value=self.result) as fake_plan, \
                mock.patch.object(whitelist_vlan, "apply_plan", return_value=0):
            apply_position(self.session, operator="alice", now=NOW)
        self.assertFalse(fake_plan.call_args.kwargs["refresh_observed"])

    def test_busy_when_another_apply_holds_the_lock(self):
        with mock.patch.object(whitelist_vlan, "plan") as fake_plan:
            self.assertTrue(whitelist_vlan._APPLY_LOCK.acquire(blocking=False))
            try:
                with self.assertRaises(Busy):
                    apply_position(self.session, operator="alice", now=NOW)
            finally:
                whitelist_vlan._APPLY_LOCK.release()
        fake_plan.assert_not_called()
        # 释放后必须立刻能再用：锁只能挡住「同时」，不能挡住「下一次」。
        with mock.patch.object(whitelist_vlan, "plan", return_value=self.result), \
                mock.patch.object(whitelist_vlan, "apply_plan", return_value=0):
            apply_position(self.session, operator="alice", now=NOW)

    def test_lock_released_after_failure(self):
        with mock.patch.object(whitelist_vlan, "plan", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                apply_position(self.session, operator="alice", now=NOW)
        self.assertTrue(whitelist_vlan._APPLY_LOCK.acquire(blocking=False),
                        "落库抛异常后锁没有释放，后续请求会永远 409")
        whitelist_vlan._APPLY_LOCK.release()


if __name__ == "__main__":
    unittest.main()
