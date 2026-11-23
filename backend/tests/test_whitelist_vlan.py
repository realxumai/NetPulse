"""P1 授权 VLAN：纯判定与契约测试（不连达梦、不连设备）。"""

import unittest
from datetime import datetime, timedelta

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


if __name__ == "__main__":
    unittest.main()
