"""解除阻断（计划 3-3）的离线判据。**不连设备、不碰数据库。**

两件事必须分开验：

1. **原文只能来自设备。** 调用方塞进来的字符串已经在 HTTP 层被拒（`400 current_config`），
   这里验服务层：`channel_factory` 是唯一的读取入口，没开通道就不会有「已恢复」的结论。
2. **模式决定能不能改库。** `dry_run` 读完只回判定，`applied=False`；
   `apply` 才写 `released=true`；`off` 连读都不读。

设备侧的假通道与 `test_enforce_service` 同一手法。
"""

import unittest
from datetime import datetime

from netpulse.errors import ApiError
from netpulse.models import AuditLog, BlockRecord, PortConfigSnapshot, Switch
from netpulse.release_service import run_release

NOW = datetime(2026, 10, 20, 15, 0, 0)
PORT = "GigabitEthernet0/0/9"
MAC = "aa:bb:cc:dd:ee:01"

CFG_BEFORE = f"""#
interface {PORT}
 port link-type access
 port default vlan 321
#
return"""

CFG_BLOCKED = f"""#
interface {PORT}
 shutdown
 port link-type access
 port default vlan 321
#
return"""


class FakeChannel:
    def __init__(self, text=None, error=None):
        self.text = text
        self.error = error
        self.reads = []

    def read_port_config(self, port_name):
        self.reads.append(port_name)
        if self.error is not None:
            raise self.error
        return self.text


class FakeSession:
    """只实现 `run_release` 用到的 `get` / `add`。"""

    def __init__(self, record, snapshot, switch, watch=None):
        self.record = record
        self.snapshot = snapshot
        self.switch = switch
        self.watch = watch
        self.added = []

    def get(self, model, key):
        if model is BlockRecord:
            return self.record
        if model is PortConfigSnapshot:
            return self.snapshot
        if model is Switch:
            return self.switch
        return None

    def scalar(self, _stmt):
        # 2026-11-19 P3：解除草稿要读白名单授权 VLAN。测试夹具默认没有授权值。
        return None

    def scalars(self, _stmt):
        # P5：人工解除要清 `isolate_watch`。夹具默认没有看护行。
        watch = self.watch

        class _Result:
            def first(self):
                return watch

        return _Result()

    def add(self, row):
        self.added.append(row)


def build(*, blocked=True, released=False, vendor="huawei", active=True,
          port_name=PORT):
    record = BlockRecord(
        id=7, switch_id=3172, port_ifindex=13, port_name=port_name,
        result="success", released=released, snapshot_id=9,
        action_taken="shutdown", cmd_sent="shutdown", mac_address=MAC,
    )
    snapshot = PortConfigSnapshot(
        id=9, switch_id=3172, port_ifindex=13, port_name=PORT,
        link_type="access", access_vlan=321, admin_status="up",
        port_role="user", created_at=NOW,
    )
    switch = Switch(id=3172, name="sw-test", vendor=vendor, is_active=active)
    session = FakeSession(record, snapshot, switch)
    channel = FakeChannel(CFG_BLOCKED if blocked else CFG_BEFORE)
    return session, channel


def release(session, channel, *, mode="apply", **kw):
    return run_release(
        session, 7, operator="alice", now=NOW, mode_value=mode,
        channel_factory=lambda _switch: channel, **kw,
    )


class ReleaseModeTests(unittest.TestCase):
    def test_off_does_not_open_a_channel(self):
        """`off` 的语义是「一条 SSH 都不开」，解除阻断不是例外。"""
        session, channel = build()
        with self.assertRaises(ApiError) as caught:
            release(session, channel, mode="off")
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.message, "enforce_off")
        self.assertEqual(channel.reads, [])
        self.assertEqual(session.added, [])
        self.assertFalse(session.record.released)

    def test_unknown_mode_falls_back_to_off(self):
        session, channel = build()
        with self.assertRaises(ApiError) as caught:
            release(session, channel, mode="APPLY-ALL")
        self.assertEqual(caught.exception.message, "enforce_off")
        self.assertEqual(channel.reads, [])

    def test_dry_run_reads_the_device_but_does_not_write(self):
        session, channel = build(blocked=False)
        view = release(session, channel, mode="dry_run")
        self.assertEqual(channel.reads, [PORT])
        self.assertTrue(view["mark_released"])
        self.assertFalse(view["released"])
        self.assertEqual(view["reason"], "config_match_dry_run")
        self.assertFalse(session.record.released)
        # 只写了审计，没有改记录
        self.assertEqual([type(row) for row in session.added], [AuditLog])

    def test_apply_releases_only_on_a_match(self):
        session, channel = build(blocked=False)
        view = release(session, channel)
        self.assertTrue(view["released"])
        self.assertTrue(session.record.released)
        self.assertEqual(session.record.released_by, "alice")
        self.assertEqual(session.record.released_at, NOW)
        audit = session.added[-1]
        self.assertEqual(audit.action, "block.release")
        self.assertIn('"applied": true', audit.detail)

    def test_apply_clears_manual_wait_even_after_escalation(self):
        """升级 shutdown 后记录 `action_taken` 已不是 isolate——看护仍要清，
        否则列表会出现「已释放 + 人工处理中」。"""
        from types import SimpleNamespace

        session, channel = build(blocked=False)
        watch = SimpleNamespace(state="manual_wait", hold_enforce=True,
                                updated_at=None)
        session.watch = watch
        view = release(session, channel)
        self.assertTrue(view["released"])
        self.assertEqual(watch.state, "restored")
        self.assertFalse(watch.hold_enforce)
        self.assertEqual(watch.updated_at, NOW)


class ReleaseDecisionTests(unittest.TestCase):
    def test_still_blocked_returns_a_draft_and_keeps_the_record(self):
        """不一致就**不释放**，只给补偿草稿（计划 3-3 的验收口径）。"""
        session, channel = build(blocked=True)
        view = release(session, channel)
        self.assertFalse(view["released"])
        self.assertFalse(view["mark_released"])
        self.assertFalse(session.record.released)
        self.assertEqual(view["steps"][0]["commands"], [f"interface {PORT}", "undo shutdown"])
        self.assertFalse(view["sends"])
        self.assertFalse(view["saves"])
        self.assertEqual(view["source"], "device")

    def test_equal_pvid_does_not_block_the_release(self):
        session, channel = build(blocked=False)
        session.snapshot.link_type = "trunk"
        session.snapshot.access_vlan = None
        session.snapshot.native_vlan = 5
        session.snapshot.allowed_vlans = "177 241"
        channel.text = (f"interface {PORT}\n port link-type trunk\n"
                        " port trunk pvid vlan 5\n port trunk allow-pass vlan 177 241\n")
        view = release(session, channel)
        self.assertTrue(view["released"])


class ReleaseFailureTests(unittest.TestCase):
    """设备读不到时**不抛 5xx**：`released=false` + 带原因的审计行。"""

    def test_unreachable_device_keeps_the_record_and_is_audited(self):
        session, channel = build()
        channel.error = OSError("timeout")
        view = release(session, channel)
        self.assertFalse(view["released"])
        self.assertEqual(view["reason"], "device_unreachable")
        self.assertIn("OSError", view["detail"])
        self.assertFalse(session.record.released)
        audit = session.added[-1]
        self.assertEqual(audit.action, "block.release")
        self.assertIn("device_unreachable", audit.detail)
        # **错误文本里不能有凭证**——这里只带异常类型与消息。
        self.assertNotIn("password", audit.detail.lower())

    def test_empty_read_is_not_treated_as_a_clean_port(self):
        """空原文不等于「配置全是默认值」。读回空串必须按读失败处理。"""
        session, channel = build()
        channel.text = "  \n"
        view = release(session, channel)
        self.assertFalse(view["released"])
        self.assertEqual(view["reason"], "device_read_empty")
        self.assertFalse(session.record.released)

    def test_non_huawei_switch_is_refused_before_connecting(self):
        session, channel = build(vendor="cisco")
        with self.assertRaises(ApiError) as caught:
            release(session, channel)
        self.assertEqual(caught.exception.message, "switch_not_writable")
        self.assertEqual(channel.reads, [])

    def test_inactive_switch_is_refused(self):
        session, channel = build(active=False)
        with self.assertRaises(ApiError) as caught:
            release(session, channel)
        self.assertEqual(caught.exception.message, "switch_not_writable")


class ReleasePreconditionTests(unittest.TestCase):
    def test_already_released_is_a_conflict(self):
        session, channel = build(released=True)
        with self.assertRaises(ApiError) as caught:
            release(session, channel)
        self.assertEqual(caught.exception.message, "block_released")
        self.assertEqual(channel.reads, [])

    def test_failed_record_is_not_releasable(self):
        """失败记录是 `released=true` 的审计行，不该出现在「待解除」里。"""
        session, channel = build()
        session.record.result = "failed"
        with self.assertRaises(ApiError) as caught:
            release(session, channel)
        self.assertEqual(caught.exception.message, "block_record_result")

    def test_missing_snapshot_is_a_conflict(self):
        session, channel = build()
        session.snapshot = None
        with self.assertRaises(ApiError) as caught:
            release(session, channel)
        self.assertEqual(caught.exception.message, "snapshot")

    def test_missing_port_name_is_a_conflict(self):
        session, channel = build(port_name=None)
        session.snapshot.port_name = None
        with self.assertRaises(ApiError) as caught:
            release(session, channel)
        self.assertEqual(caught.exception.message, "port_name")
        self.assertEqual(channel.reads, [])


if __name__ == "__main__":
    unittest.main()
