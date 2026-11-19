"""下发之后的两件事（§30.16，2026-11-09）：二次核对、保存启动配置。

用户的现场问题（`241.22`）：

1. 表单里 securityname 默认 `u1`，而这台设备上的 usm-user 是 `u2` —— 为什么
   不按交换机台账带出来？
2. 只读预演通过、勾了确认，「确认下发」还是灰的 —— 前端把「只读」当成了
   后端的闸门，结果谁也说不出为什么点不动。
3. 下发完能不能当场再核一遍，并且给一个按钮直接保存到启动配置？

本模块钉住三件事的实现契约，全部是**会静默失效**的那种：

- 安全名预填的**来源**（台账 / 备份候选），以及它**不是判据**（真值仍由 dry-run 核对）；
- `save` 的三条纪律：先回用户视图、`[Y/N]` 只在回显里真出现时才答、成功只认回显；
- 保存成功要回写票据的 `startup_saved`（界面上的「重启后会丢」读的就是它），
  而审计无论成败都要落一条。

不连设备、不写生产库：设备侧全部用假通道，库用 sqlite 内存库。
"""

import json
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.pool import StaticPool

from netpulse import config_pack as cp
from netpulse import config_push
from netpulse.models import (ApiClient, ApiIdempotency, AuditLog, Base, Switch)

sys.path.insert(0, os.path.dirname(__file__))


def _sqlite():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


class _FakeLock:
    """§30.28 B3：save 接 per-host 写锁后的假锁（默认能拿到）。"""

    def __init__(self, *, acquired=True):
        self._acquired = acquired
        self.acquire_calls = []
        self.release_calls = []
        self.renew_failed_set = set()

    def try_acquire(self, switch_id):
        self.acquire_calls.append(switch_id)
        return self._acquired

    def release(self, switch_id):
        self.release_calls.append(switch_id)

    def renew_failed(self, switch_id):
        return switch_id in self.renew_failed_set


class _FakeRenewer:
    def __init__(self):
        self.tracked = []
        self.untracked = []
        self.started = False
        self.stopped = False

    def track(self, switch_id):
        self.tracked.append(switch_id)

    def untrack(self, switch_id):
        self.untracked.append(switch_id)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def _config(*, address="192.127.32.11", user="u2", notify_view=True, with_target=True):
    lines = [
        "sysname SW-1",
        "snmp-agent sys-info version v3",
        f"snmp-agent usm-user v3 {user} group nms01 "
        "authentication-mode sha2a-256 xxx privacy-mode aes256 xxx",
    ]
    lines.append("snmp-agent group v3 nms01 privacy read-view HWview"
                 + (" notify-view HWview" if notify_view else ""))
    lines.append("snmp-agent trap enable")
    if with_target:
        lines.append(f"snmp-agent target-host trap address udp-domain {address} "
                     f"params securityname {user} v3 privacy")
    lines.append("snmp-agent mib-view included HWview 1.3.6.1")
    return "\n".join(lines)


def _facts(config_text, *, firmware="V200R024C00SPC500", trap_all=""):
    return cp.DeviceFacts(
        switch_id=1, name="SW-1", ip_address="192.127.241.22", vendor="huawei",
        firmware=firmware, engine_id_db=None, config_text=config_text,
        trap_all_text=trap_all, live_engine_id="")


class UsmUsersParsingTests(unittest.TestCase):
    """安全名候选只来自配置原文，一条行一个用户，去重保序。"""

    def test_reads_users_in_order_and_dedupes(self):
        text = "\n".join([
            "snmp-agent usm-user v3 u2 group nms01 authentication-mode sha2a-256 x",
            "snmp-agent usm-user v3 u1 group nms01 authentication-mode sha2a-256 x",
            # 老 VRP 省略 group 的写法（V100R006）也要认出来
            "snmp-agent usm-user v3 admin nms01 authentication-mode sha x",
            "snmp-agent usm-user v3 u2 privacy-mode aes256 x",
        ])
        self.assertEqual(cp.usm_users(text), ["u2", "u1", "admin"])

    def test_ignores_v2c_and_non_usm_lines(self):
        text = "\n".join([
            "snmp-agent sys-info version v2c",
            "snmp-agent community read cipher %^%#x%^%#",
            "snmp-agent usm-user v3",
        ])
        self.assertEqual(cp.usm_users(text), [])

    def test_limit_caps_the_candidate_list(self):
        text = "\n".join(f"snmp-agent usm-user v3 u{i} group g" for i in range(20))
        self.assertEqual(len(cp.usm_users(text, limit=3)), 3)


class DeviceSaveCommandTests(unittest.TestCase):
    """`save` 的通道行为：视图、交互确认、成功判定。三条都只认回显。

    2026-11-10 现场（241.21 / `V100R006C05`）补了两条夹具能力：
    `read_channel()`（成功字样在答 `Y` 之后**下一段**输出里）与
    `send_command()`（回显不明时读启动配置复核）。
    """

    class _Conn:
        def __init__(self, outputs, chunks=None, replies=None):
            self.outputs = list(outputs)
            self.chunks = list(chunks or [])
            self.replies = dict(replies or {})
            self.sent = []

        def send_command_timing(self, command, read_timeout=0, **_kwargs):
            self.sent.append(command)
            return self.outputs.pop(0) if self.outputs else ""

        def read_channel(self):
            return self.chunks.pop(0) if self.chunks else ""

        def send_command(self, command, read_timeout=0, **_kwargs):
            self.sent.append(command)
            return self.replies.get(command, "")

    class _Channel:
        def __init__(self, conn):
            self.conn = conn

    def _dev(self, outputs, chunks=None, replies=None):
        dev = object.__new__(config_push.DeviceSession)
        # `mock.Mock(name="SW-1")` 里的 `name` 是 Mock 自己的名字，**不是**属性；
        # `read_config()` 要拿 `switch.name` 比 sysname，必须显式赋值。
        dev.switch = mock.Mock(id=1)
        dev.switch.name = "SW-1"
        dev.channel = self._Channel(self._Conn(outputs, chunks, replies))
        return dev

    #: `read_config()` 的底线：sysname、`return`、至少一个 interface。
    _CONFIG = (
        "#\n"
        " sysname SW-1\n"
        "#\n"
        "interface GigabitEthernet0/0/1\n"
        "#\n"
        " snmp-agent sys-info version v3\n"
        " snmp-agent target-host trap address udp-domain 192.127.32.11"
        " params securityname u2 v3 privacy\n"
        "#\n"
        "return\n"
    )

    def test_answers_yes_only_when_prompt_really_appears(self):
        dev = self._dev([
            "<SW-1>",
            "The current configuration will be written to the device.\n"
            "Are you sure to continue?[Y/N]",
            "Info: Save the configuration successfully.",
        ])
        out = dev.save_startup()
        self.assertTrue(out["ok"])
        self.assertEqual(out["basis"], "echo")
        self.assertEqual(dev.channel.conn.sent, ["return", "save", "Y"])

    def test_no_prompt_means_no_extra_answer(self):
        dev = self._dev([
            "<SW-1>",
            "Save the configuration successfully.",
        ])
        out = dev.save_startup()
        self.assertTrue(out["ok"])
        self.assertEqual(dev.channel.conn.sent, ["return", "save"])

    def test_leaves_system_view_before_save(self):
        """刚下发完还在 `[SW-1]`：不先 `return` 就会 `Unrecognized command`。"""
        dev = self._dev([
            "[SW-1]",
            "[SW-1]",
            "Save the configuration successfully.",
        ])
        out = dev.save_startup()
        self.assertTrue(out["ok"])
        self.assertEqual(dev.channel.conn.sent[:2], ["return", "return"])

    def test_device_error_is_not_reported_as_saved(self):
        dev = self._dev([
            "<SW-1>",
            "Error: Failed to save the configuration.",
        ])
        out = dev.save_startup()
        self.assertFalse(out["ok"])
        # 明确失败不许多绕一圈去复核配置来「翻案」
        self.assertEqual(out["reason"], "cli_error")
        self.assertNotIn("display saved-configuration", dev.channel.conn.sent)

    def test_success_without_the_word_successfully(self):
        """`V100R006C05` 的真实回显：**一个 `successfully` 都没有**。

        实测原文（241.21，2026-11-10 09:4x）：

            save
            The current configuration will be written to the device.
            Are you sure to continue?[Y/N]
            Y
            Now saving the current configuration to the slot 0 .

        成功字样在**答 `Y` 之后的下一段**输出里（`read_channel()` 才拿得到），
        而且只说 `Now saving the current configuration to the slot 0 .`
        （`0` 与 `.` 之间有一个空格）。只认 `successfully` + 只调一次
        `send_command_timing` ⇒ 真保存被判失败，界面把 `[Y/N]` 那半句当原因。
        """
        dev = self._dev(
            ["<SW-1>",
             "save\nThe current configuration will be written to the device.\n"
             "Are you sure to continue?[Y/N]",
             "Y"],
            chunks=["", "\nNow saving the current configuration to the slot 0 ."],
        )
        out = dev.save_startup()
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["basis"], "echo")
        self.assertIn("Now saving the current configuration", out["output"])
        self.assertEqual(dev.channel.conn.sent, ["return", "save", "Y"])

    def test_silent_echo_falls_back_to_saved_config_recheck(self):
        """回显既无成功也无失败字样：用**启动配置与运行配置是否一致**兜底。"""
        dev = self._dev(
            ["<SW-1>", "Are you sure to continue?[Y/N]", "Y"],
            chunks=[""],
            replies={
                "display current-configuration": self._CONFIG,
                "display saved-configuration | include snmp-agent": self._CONFIG,
            },
        )
        out = dev.save_startup()
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["basis"], "saved_config")
        self.assertTrue(any("display saved-configuration" in cmd
                            for cmd in dev.channel.conn.sent))

    def test_unconfirmed_save_is_not_reported_as_saved(self):
        """回显不明 + 两份配置对不上 = **没存进去**，不许当成功。"""
        saved = self._CONFIG.replace(
            " snmp-agent target-host trap address udp-domain 192.127.32.11"
            " params securityname u2 v3 privacy\n", "")
        dev = self._dev(
            ["<SW-1>", "Are you sure to continue?[Y/N]", "Y"],
            chunks=[""],
            replies={
                "display current-configuration": self._CONFIG,
                "display saved-configuration | include snmp-agent": saved,
            },
        )
        out = dev.save_startup()
        self.assertFalse(out["ok"], out)
        self.assertEqual(out["reason"], "save_unconfirmed")


class SaveStartupGateTests(unittest.TestCase):
    """保存是一个**独立的写**：确认位、在册、厂商三道闸门 + 成败都落审计。"""

    def setUp(self):
        self.engine = _sqlite()
        self.now = datetime(2026, 11, 9, 9, 30, 0)
        with OrmSession(self.engine) as session:
            session.add(Switch(id=1, name="SW-1", ip_address="192.127.241.22",
                               vendor="huawei", firmware_version="V200R024C00SPC500",
                               is_active=True))
            session.add(Switch(id=2, name="SW-2", ip_address="192.127.241.23",
                               vendor="cisco", firmware_version="X", is_active=True))
            session.commit()

    def tearDown(self):
        self.engine.dispose()

    def _call(self, dev, **kwargs):
        params = dict(client_id=1, client_name="alice", switch_id=1, keys=["k"],
                      now=self.now, confirm=True, session_factory=lambda sw: dev,
                      lock=_FakeLock(), renewer_factory=lambda lock: _FakeRenewer())
        params.update(kwargs)
        return config_push.save_startup_config(self.engine, **params)

    def test_requires_explicit_confirm(self):
        from netpulse.errors import ApiError
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            with self.assertRaises(ApiError) as ctx:
                self._call(mock.Mock(), confirm=False)
        self.assertEqual(ctx.exception.message, "confirm")

    def test_disabled_switch_refuses_before_touching_device(self):
        from netpulse.errors import ApiError
        called = []
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            with self.assertRaises(ApiError) as ctx:
                self._call(mock.Mock(), switch_id=999,
                           session_factory=lambda sw: called.append(sw))
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(called, [])

    def test_unsupported_vendor_refuses(self):
        from netpulse.errors import ApiError
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            with self.assertRaises(ApiError) as ctx:
                self._call(mock.Mock(), switch_id=2)
        self.assertEqual(ctx.exception.message, "unsupported_vendor")

    def test_success_marks_ticket_and_audits(self):
        dev = mock.Mock()
        dev.save_startup.return_value = {"ok": True, "output": "Save the configuration successfully."}
        client_id = 7
        body = {"ticket_id": "t-1", "items": [
            {"switch_id": 1, "state": "applied", "startup_saved": False}]}
        with OrmSession(self.engine) as session:
            session.add(ApiIdempotency(client_id=client_id, idem_key="t-1",
                                       op_state="applied", response_status=200,
                                       response_body=json.dumps(body),
                                       created_at=datetime(2026, 11, 9, 9, 0, 0)))
            session.commit()
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = self._call(dev, client_id=client_id, ticket_id="t-1")
        self.assertTrue(data["saved"])
        with OrmSession(self.engine) as session:
            row = session.scalars(select(ApiIdempotency).where(
                ApiIdempotency.idem_key == "t-1")).first()
            saved = json.loads(row.response_body)["items"][0]["startup_saved"]
            audit = session.scalars(select(AuditLog).where(
                AuditLog.action == "trap_target_save_startup")).first()
        self.assertTrue(saved, "保存成功后票据要标 startup_saved，否则界面还在说「重启会丢」")
        self.assertIsNotNone(audit)
        self.assertEqual(audit.username, "alice")

    def test_failure_does_not_flip_the_ticket(self):
        dev = mock.Mock()
        dev.save_startup.return_value = {"ok": False, "reason": "cli_error", "output": "Error"}
        client_id = 8
        body = {"ticket_id": "t-2", "items": [
            {"switch_id": 1, "state": "applied", "startup_saved": False}]}
        with OrmSession(self.engine) as session:
            session.add(ApiIdempotency(client_id=client_id, idem_key="t-2",
                                       op_state="applied", response_status=200,
                                       response_body=json.dumps(body),
                                       created_at=datetime(2026, 11, 9, 9, 0, 0)))
            session.commit()
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = self._call(dev, client_id=client_id, ticket_id="t-2")
        self.assertFalse(data["saved"])
        with OrmSession(self.engine) as session:
            row = session.scalars(select(ApiIdempotency).where(
                ApiIdempotency.idem_key == "t-2")).first()
            saved = json.loads(row.response_body)["items"][0]["startup_saved"]
            audit = session.scalars(select(AuditLog).where(
                AuditLog.action == "trap_target_save_startup")).first()
        self.assertFalse(saved, "保存失败不许把票据标成已保存")
        self.assertIsNotNone(audit, "失败也要留审计：现场要能查「谁试过保存」")

    def test_lock_busy_refuses_without_touching_device(self):
        """§30.28 B3：拿不到 per-host 锁就拒绝，不裸写、不开 SSH。"""
        called = []
        dev = mock.Mock()
        dev.save_startup.side_effect = lambda: called.append("save")
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = self._call(dev, lock=_FakeLock(acquired=False))
        self.assertFalse(data["saved"])
        self.assertEqual(data["reason"], "per_host_lock_busy")
        self.assertEqual(called, [], "拿不到锁就不许开 SSH 写设备")

    def test_conditional_update_does_not_overwrite_non_applied_ticket(self):
        """§30.28 B3：`response_body` 条件更新（WHERE op_state='applied'）。
        若并发中票状态已变（不再是 applied），save 的回写不许覆盖它。"""
        dev = mock.Mock()
        dev.save_startup.return_value = {"ok": True, "output": "ok"}
        client_id = 9
        body = {"ticket_id": "t-3", "items": [
            {"switch_id": 1, "state": "applied", "startup_saved": False}]}
        with OrmSession(self.engine) as session:
            session.add(ApiIdempotency(client_id=client_id, idem_key="t-3",
                                       op_state="refused", response_status=200,
                                       response_body=json.dumps(body),
                                       created_at=datetime(2026, 11, 9, 9, 0, 0)))
            session.commit()
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = self._call(dev, client_id=client_id, ticket_id="t-3")
        # 票是 refused（不是 applied），条件更新 rowcount=0，startup_saved 不被翻。
        with OrmSession(self.engine) as session:
            row = session.scalars(select(ApiIdempotency).where(
                ApiIdempotency.idem_key == "t-3")).first()
            self.assertEqual(row.op_state, "refused")
            saved = json.loads(row.response_body)["items"][0]["startup_saved"]
        self.assertFalse(saved, "非 applied 票不许被 save 回写覆盖")


class VerifyTicketTests(unittest.TestCase):
    """二次核对：只读、按包的目标判、读不到就说读不到。"""

    class _Dev:
        def __init__(self, facts):
            self.facts = facts
            self.closed = False

        def read_facts(self):
            return self.facts

        def close(self):
            self.closed = True

    def setUp(self):
        self.engine = _sqlite()
        with OrmSession(self.engine) as session:
            session.add(Switch(id=1, name="SW-1", ip_address="192.127.241.22",
                               vendor="huawei", firmware_version="V200R024C00SPC500",
                               is_active=True))
            session.commit()

    def tearDown(self):
        self.engine.dispose()

    def _seed(self, pack="trap-target", *, address="192.127.32.11", user="u2",
              client_id=1, ticket="t-1"):
        plan = {"ticket_id": ticket, "pack": pack, "target_address": address,
                "security_name": user, "items": [
                    {"switch_id": 1, "state": "applied", "name": "SW-1",
                     "ip_address": "192.127.241.22", "startup_saved": False}]}
        with OrmSession(self.engine) as session:
            session.add(ApiIdempotency(client_id=client_id, idem_key=ticket,
                                       op_state="applied", response_status=200,
                                       response_body=json.dumps(plan),
                                       created_at=datetime(2026, 11, 9, 9, 0, 0)))
            session.commit()
        return client_id

    def test_target_host_present_verifies(self):
        dev = self._Dev(_facts(_config()))
        client_id = self._seed(client_id=11)
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = config_push.verify_ticket(
                self.engine, client_id=client_id, ticket_id="t-1", keys=["k"],
                session_factory=lambda sw: dev)
        self.assertTrue(data["all_ok"])
        self.assertTrue(dev.closed, "核对也要关连接")
        check = data["items"][0]["checks"][0]
        self.assertEqual(check["key"], "target_host")
        self.assertTrue(check["ok"])

    def test_different_address_is_a_mismatch_with_readings(self):
        dev = self._Dev(_facts(_config(address="192.127.32.99")))
        client_id = self._seed(client_id=12)
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = config_push.verify_ticket(
                self.engine, client_id=client_id, ticket_id="t-1", keys=["k"],
                session_factory=lambda sw: dev)
        self.assertFalse(data["all_ok"])
        check = data["items"][0]["checks"][0]
        self.assertFalse(check["ok"])
        self.assertEqual(check["detail"]["target_hosts"], ["192.127.32.99"],
                         "要说清设备现在指向谁，而不是只说「不符」")

    def test_link_pack_reads_current_column_of_trap_all(self):
        """link 包的目标在三块前置上，feature 开关的真值只在 trap all 的 Current 列。"""
        trap_all = ("linkDown           off                   on\n"
                    "linkUp             off                   on\n")
        dev = self._Dev(_facts(_config(with_target=False),
                               firmware="V200R010C00SPC600", trap_all=trap_all))
        client_id = self._seed("snmp-link-trap", address="", client_id=13)
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = config_push.verify_ticket(
                self.engine, client_id=client_id, ticket_id="t-1", keys=["k"],
                session_factory=lambda sw: dev)
        keys = {check["key"]: check for check in data["items"][0]["checks"]}
        self.assertTrue(keys["notify_view"]["ok"])
        self.assertTrue(keys["global_switch"]["ok"])
        self.assertTrue(keys["link_feature"]["ok"])
        self.assertTrue(data["all_ok"])

    def test_feature_off_is_reported_as_mismatch(self):
        trap_all = ("linkDown           off                   off\n"
                    "linkUp             off                   off\n")
        dev = self._Dev(_facts(_config(with_target=False),
                               firmware="V200R010C00SPC600", trap_all=trap_all))
        client_id = self._seed("snmp-link-trap", address="", client_id=14)
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = config_push.verify_ticket(
                self.engine, client_id=client_id, ticket_id="t-1", keys=["k"],
                session_factory=lambda sw: dev)
        keys = {check["key"]: check for check in data["items"][0]["checks"]}
        self.assertFalse(keys["link_feature"]["ok"])
        self.assertFalse(data["all_ok"])

    def test_unreachable_is_not_a_silent_pass(self):
        def boom(sw):
            raise config_push.DeviceReadError("device_unreachable", {"error": "Timeout"})
        client_id = self._seed(client_id=15)
        with mock.patch.dict(os.environ, {"CONFIG_PUSH_ENABLED": "1"}):
            data = config_push.verify_ticket(
                self.engine, client_id=client_id, ticket_id="t-1", keys=["k"],
                session_factory=boom)
        self.assertFalse(data["all_ok"])
        self.assertEqual(data["items"][0]["state"], "unreachable")
        self.assertEqual(data["items"][0]["checks"], [])


if __name__ == "__main__":
    unittest.main()


class FrontendPostApplyTests(unittest.TestCase):
    """界面上的三处契约，全部是模板/接线层面的——用 Python 侧的结构断言钉住。"""

    @classmethod
    def setUpClass(cls):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", "..", "frontend", "static")
        with open(os.path.join(root, "index.html"), encoding="utf-8") as fh:
            cls.html = fh.read()
        with open(os.path.join(root, "app.js"), encoding="utf-8") as fh:
            cls.js = fh.read()

    def test_security_name_is_prefilled_from_the_registry(self):
        # 不再是「一个空输入框 + u1 占位」：值来自台账，候选来自备份。
        self.assertIn("trapPushUserSource", self.html)
        self.assertIn("trapPushUserCandidates", self.html)
        self.assertIn("允许输入", self.html.replace("或直接输入", "允许输入"))
        self.assertIn('row.snmp_user || row.v3_user', self.js)
        self.assertIn("交换机台账的 SNMPv3 用户名", self.js)
        self.assertIn("区分大小写", self.html)
        # 旧的「默认 u1」必须消失：那正是用户看到错用户名的地方。
        self.assertNotIn('const trapPushUser = ref("u1")', self.js)
        self.assertNotIn('placeholder="u1"', self.html)

    def test_registry_prefill_is_not_a_judgement(self):
        """候选 ≠ 判据：真值仍由 dry-run 对设备原文逐行核对。"""
        self.assertIn("预演会核对", self.html)
        self.assertIn("usm_user_missing", self.js)   # 错误码中文文案仍登记

    def test_post_apply_actions_are_wired(self):
        self.assertIn('api("/api/v1/ops/trap-target:verify"', self.js)
        self.assertIn('api("/api/v1/ops/trap-target:save"', self.js)
        self.assertIn("重读设备核对（只读）", self.html)
        self.assertIn("保存启动配置（save）", self.html)
        # 保存必须显式带 confirm 与票号：漏了后端会 400，界面上就是「点不动」。
        save_src = self.js[self.js.index("async function trapPushSaveStartup"):]
        save_src = save_src[:save_src.index("// 核对项的一句话说明")]
        self.assertIn("confirm: true", save_src)
        self.assertIn("ticket_id: trapPushTicket.value", save_src)
        # 保存成功要就地抹掉「重启会丢」——它读的就是 startup_saved。
        self.assertIn("target.startup_saved = true", save_src)

    def test_save_button_only_for_the_written_or_ready_switch(self):
        """保存只给「运行配置里确实有这份配置」的台（§30.17 扩到 `noop`）。

        `noop` 也要能保存：现场有「上一次写成功了、票记 failed，重试变 noop」
        的形状（241.21），那时运行配置在、启动配置没存，再不给按钮就没入口了。
        `refused` / `planned` / `failed` 仍然不给——那三种没有可保存的依据。
        """
        self.assertIn("function trapPushSavableItem", self.js)
        self.assertIn('item.state === "applied" || item.state === "noop"', self.js)
        self.assertIn('trapPushSavableItem().startup_saved === true', self.html)
        # `noop` 那句不能再说「这次已经写进运行配置」
        self.assertIn("function trapPushSaveHint", self.js)
        self.assertIn("这台现在没有要写的动作", self.js)
        # 预演就已经 noop 的台（241.21 那种）也必须能在这里保存：
        # apply 发不出去（没有 planned 项），保存入口只能在预演页。
        self.assertIn("trapPushPlan.value && trapPushPlan.value.items", self.js)

    def test_legacy_api_window_is_explained(self):
        """前端即时生效、后端要重启：旧进程上这两个端点 404，别只印一句英文。"""
        self.assertIn("服务端还没加载这个端点（404/405）", self.js)
        self.assertIn("服务端还没加载保存端点（404/405）", self.js)

    # ---- §30.18（2026-11-10，241.21）：noop 不等于「trap 送得到」 -------------

    def test_delivery_warning_is_rendered_where_noop_is_claimed(self):
        """「无需下发」旁边必须有「本包不管 target-host」这句实话。

        241.21：预演 noop、复核三项全过，设备上一条 target-host 都没有——
        人去设备上找接收地址是找不到的，两份读数却都没错。
        """
        self.assertIn("function trapPushWarnings", self.js)
        # 预演页与结果页都要有；文案点名「本包不管 target-host」。
        self.assertIn("trapPushWarnings(trapPushPlan)", self.html)
        self.assertIn("trapPushWarnings(trapPushResult)", self.html)
        self.assertIn("本包不管 target-host", self.html)
        # 复核里逐台也带一句（tag：送达），否则「通过」会被读成「已经通了」。
        self.assertIn("item.warnings", self.html)
        self.assertIn('type="warning">送达', self.html)
        # 模板引用必须从 setup 导出，否则整页只剩页头（test_ui_templates 也钉）。
        self.assertIn("trapPushWarnings,", self.js)

    def test_noop_claim_is_scoped_to_the_pack(self):
        """`noop` 只说「本包负责的项就绪」；全被拒时不能说这句。"""
        self.assertIn("只代表本包，不代表 trap 已经能送到本机", self.html)
        self.assertIn("trapPushPlan.summary.noop", self.html)

    def test_exception_channel_has_an_entry_for_pack_1(self):
        """白名单外的固件，`trap-target` 过去**没有**例外通道入口。

        `risk_confirmed` 只发给 `snmp-link-trap`，于是「缺 target-host + 固件不在
        白名单」= 界面上无路可走（241.21 卡在这）。现在只在被拒之后出现入口，
        后端闸门一道没动（票据级确认 + 指纹 + 审计 + apply 两处复核）。
        """
        self.assertIn("risk_confirmed: !!trapPushRisk.value", self.js)
        self.assertNotIn('risk_confirmed: trapPushPack.value !== "trap-target"', self.js)
        self.assertIn("function trapPushNeedsException", self.js)
        self.assertIn('item.reason === "firmware_not_tested"', self.js)
        self.assertIn("确认风险，按例外通道重跑预演", self.html)
        self.assertIn("正确拒绝", self.html)


if __name__ == "__main__":
    unittest.main()
