import unittest

from netpulse.barrier import CollectRound, RoundBusy, RoundGate
from netpulse.capacity import schedule_gap, within_period
from netpulse.circuit import backoff_seconds, circuit_open, next_fail_count
from netpulse.fingerprint import request_fingerprint
from netpulse.guard import chosen_action, may_block, phase1_enforce_jobs
from netpulse.mac import normalize_mac
from netpulse.settlement import LedgerRow, PortState, Sighting, offline_miss_rounds, settle, touch_last_collect
from netpulse.sign import sign
from netpulse.snmp_source import CollectionNotReady, MacSource, cli_fallback
from netpulse.wizard import w_init


class MacTests(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(normalize_mac("AA-BB-CC-DD-EE-FF"), "aa:bb:cc:dd:ee:ff")
        self.assertEqual(normalize_mac("aabb.ccdd.eeff"), "aa:bb:cc:dd:ee:ff")
        self.assertEqual(normalize_mac("aa:bb:cc:dd:ee:ff"), "aa:bb:cc:dd:ee:ff")

    def test_reject(self):
        with self.assertRaises(ValueError):
            normalize_mac("zz:bb:cc:dd:ee:ff")


class FingerprintTests(unittest.TestCase):
    def test_put_status_changes_hash(self):
        mac = "AA-BB-CC-DD-EE-FF"
        path = "/api/v1/external/whitelists/aa:bb:cc:dd:ee:ff/status"
        opened = request_fingerprint("put", path, mac, "ACTIVE")
        stopped = request_fingerprint("PUT", path, mac, "disabled")
        self.assertEqual(len(opened), 64)
        self.assertNotEqual(opened, stopped)
        self.assertEqual(opened, request_fingerprint("PUT", path, "aa:bb:cc:dd:ee:ff", "active"))

    def test_signature_covers_body(self):
        one = sign(b"k", "POST", "/api/v1/external/whitelists", "1789045945", "n", b"{}")
        two = sign(b"k", "POST", "/api/v1/external/whitelists", "1789045945", "n", b'{"a":1}')
        self.assertNotEqual(one, two)


class GuardTests(unittest.TestCase):
    def test_only_user_can_block(self):
        self.assertTrue(may_block("user"))
        for role in ("unknown", "uplink", "trusted", "phone", "ap"):
            self.assertFalse(may_block(role))
            self.assertEqual(chosen_action(role, "shutdown", suspect_cascade=False, mac_flap=False, suppressed=False), "alert")

    def test_default_and_phase1(self):
        self.assertEqual(chosen_action("user", None, suspect_cascade=False, mac_flap=False, suppressed=False), "alert")
        self.assertEqual(chosen_action("user", "shutdown", suspect_cascade=True, mac_flap=False, suppressed=False), "alert")
        self.assertEqual(phase1_enforce_jobs(), [])


class CircuitTests(unittest.TestCase):
    def test_drop_does_not_move_the_count(self):
        self.assertEqual(next_fail_count(2, "drop"), 2)
        self.assertEqual(next_fail_count(4, "failure"), 5)
        self.assertTrue(circuit_open(5))
        self.assertFalse(circuit_open(4))
        self.assertEqual(next_fail_count(5, "success"), 0)

    def test_backoff(self):
        self.assertEqual(backoff_seconds(60, 0), 60)
        self.assertEqual(backoff_seconds(60, 1), 120)
        self.assertEqual(backoff_seconds(60, 10), 15 * 60)


class WizardTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(w_init(20, 60), 8)
        self.assertEqual(w_init(50, 60), 18)
        self.assertEqual(w_init(200, 90), 48)

    def test_gap_uses_given_times(self):
        self.assertEqual(schedule_gap([10, 20], 2), 15)
        self.assertTrue(within_period([10, 20], 60, 2))
        self.assertFalse(within_period([10, 20], 10, 2))
        with self.assertRaises(ValueError):
            schedule_gap([], 1)


class SettlementTests(unittest.TestCase):
    def test_thresholds(self):
        self.assertEqual(offline_miss_rounds(60), 6)
        self.assertEqual(offline_miss_rounds(90), 5)
        self.assertEqual(offline_miss_rounds(120), 4)

    def test_absent_on_success_increments_once(self):
        row = LedgerRow(mac="aa:bb:cc:dd:ee:01", current_switch_id=1, miss_rounds=5, status="online")
        out = settle([row], [], {1}, period_sec=60)
        self.assertEqual(out.rows[row.mac].miss_rounds, 6)
        self.assertEqual(out.rows[row.mac].status, "offline")
        self.assertEqual(out.history[0]["change_type"], "disappear")

    def test_failed_switch_does_not_age_or_refresh(self):
        row = LedgerRow(mac="aa:bb:cc:dd:ee:01", current_switch_id=1, miss_rounds=2)
        out = settle([row], [], set(), period_sec=60)
        self.assertEqual(out.rows[row.mac].miss_rounds, 2)
        self.assertEqual(touch_last_collect({1: "failure", 2: "drop", 3: "timeout", 4: "circuit", 5: "success"}), {5})

    def test_flap_does_not_move_or_enforce(self):
        row = LedgerRow(mac="aa:bb:cc:dd:ee:02", current_switch_id=1, current_port_ifindex=5, current_port_name="GE0/0/5")
        seen = [
            Sighting(1, 5, "GE0/0/5", "user", row.mac),
            Sighting(2, 6, "GE0/0/6", "user", row.mac),
        ]
        out = settle([row], seen, {1, 2}, period_sec=60)
        got = out.rows[row.mac]
        self.assertEqual(got.miss_rounds, 0)
        self.assertEqual(got.current_port_ifindex, 5)
        self.assertEqual(out.events[0]["event_type"], "mac_flap")
        self.assertFalse(any(event["enqueue_enforce"] for event in out.events))

    def test_whitelist_skips_unauthorized(self):
        mac = "aa:bb:cc:dd:ee:03"
        seen = [Sighting(1, 5, "GE0/0/5", "user", mac)]
        out = settle([], seen, {1}, period_sec=60, whitelisted={mac})
        self.assertEqual(out.history[0]["change_type"], "appear")
        self.assertEqual(out.events, [])

    def test_cascade_clears_at_threshold(self):
        macs = [f"aa:bb:cc:dd:ee:{i:02x}" for i in range(5)]
        seen = [Sighting(1, 5, "GE0/0/5", "user", mac) for mac in macs]
        ports = [PortState(1, 5, "user", mac_count_threshold=5, suspect_cascade=True)]
        out = settle([], seen, {1}, period_sec=60, whitelisted=set(macs), ports=ports)
        self.assertFalse(out.cascade[(1, 5)])
        seen.append(Sighting(1, 5, "GE0/0/5", "user", "aa:bb:cc:dd:ee:10"))
        out = settle([], seen, {1}, period_sec=60, whitelisted=set(macs), ports=ports)
        self.assertTrue(out.cascade[(1, 5)])


class BarrierTests(unittest.TestCase):
    def test_gate_waits_and_circuit_is_terminal(self):
        gate = RoundGate()
        first = gate.start("r1", {1, 2, 3}, already_open={3})
        self.assertEqual(first.outcomes[3], "circuit")
        first.mark(1, "success")
        with self.assertRaises(RoundBusy):
            gate.start("r2", {1})
        self.assertFalse(first.ready())
        first.mark(2, "drop")
        self.assertTrue(first.ready())
        self.assertEqual(first.success_ids(), {1})
        gate.start("r2", {1})

    def test_running_is_not_a_terminal(self):
        rnd = CollectRound("r", {1}, set())
        with self.assertRaises(ValueError):
            rnd.mark(1, "running")


class SourceTests(unittest.TestCase):
    def test_closed_until_samples(self):
        with self.assertRaises(CollectionNotReady):
            MacSource().walk(1)
        with self.assertRaises(CollectionNotReady):
            cli_fallback("display mac-address")


if __name__ == "__main__":
    unittest.main()
