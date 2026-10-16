"""达梦往返。连不上就跳过。不打印口令。"""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from netpulse.auth import hash_password, login, user_from_session
from netpulse.barrier import RoundGate
from netpulse.collect_round import run_round, start_round
from netpulse.collect_shell import apply_collect_clock, probe_enabled, snmp_enabled
from netpulse.collect_store import (
    bind_sightings,
    collect_targets,
    count_non_global_bindings,
    effective_authorized_macs,
    load_inputs,
    load_ports,
    persist_round,
)
from netpulse.crypto import decrypt, load_keys
from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401
from netpulse.errors import ApiError
from netpulse.fingerprint import request_fingerprint
from netpulse.models import (
    ApiClient,
    ApiIdempotency,
    ApiToken,
    AuditLog,
    CredentialProfile,
    DeviceLedger,
    DetectionEvent,
    Switch,
    SwitchDeleted,
    SwitchPort,
    User,
    Whitelist,
)
from netpulse.services import (
    batch_probe_switches,
    batch_register_switches,
    change_own_password,
    confirm_replicas,
    create_credential_profile,
    create_manual_whitelist,
    create_switch,
    create_whitelist,
    deactivate_credential_profile,
    deactivate_switch,
    device_view,
    huawei_ids,
    list_credential_profiles,
    list_events,
    list_switches,
    probe_mac_source,
    rebind_switch_credentials,
    resolve_profile,
    set_manual_whitelist_status,
    set_port_role,
    set_whitelist_status,
    update_credential_profile,
)
from netpulse.stores import FileReplicaStore
from netpulse.settlement import Sighting
from netpulse.snmp_source import CollectionFailed

NOW = datetime(2026, 10, 11, 8, 0, 0)
LATER = datetime(2026, 10, 12, 9, 0, 0)
IP_A = "10.255.8.11"
IP_B = "10.255.8.12"
IP_C = "10.255.8.13"
IP_D = "10.255.8.21"
# IP_A..IP_D 之间还夹着这些。**必须一并登记进 _wipe 的清理列表**：
# 批量登记的用例会展开整个区间逐台真插入，中间这些地址同样会被写进**共享的开发库**。
# 只清 A/B/C/D 的话，中间那些行会留在库里，下一轮 _wipe 的外键级联就会报 -6607，
# 而且报错指向的是 setUp，与真正的病因（上一个用例写脏了数据）隔着两层。
IP_RANGE = tuple(f"10.255.8.{n}" for n in range(11, 22))
MAC = "aa:bb:cc:81:00:01"
MAC2 = "aa:bb:cc:81:00:02"
# 采集落库判据要凑够「同一端口多个 MAC」才触发 suspect_cascade，所以另外几个 MAC。
# **必须一并进 _wipe 的清理列表**：落库会写 device_ledger 与 detection_events，
# 不清就会留在**共享的开发库**里，下一轮 _wipe 的外键级联会报 -6607，
# 而报错指向 setUp，与真正的病因（上一个用例写脏了数据）隔着两层（同 IP_RANGE 那条注释）。
MAC3 = "aa:bb:cc:81:00:03"
MAC4 = "aa:bb:cc:81:00:04"
MAC5 = "aa:bb:cc:81:00:05"
MAC6 = "aa:bb:cc:81:00:06"
COLLECT_MACS = (MAC, MAC2, MAC3, MAC4, MAC5, MAC6)
CLIENT = "test-phase1"
USER = "test-phase1-user"
SNMP_PROFILE = "SNMP-默认"
SSH_PROFILE = "SSH-设备账号"
COMMUNITY = "public-secret"
SSH_SECRET = "ssh-secret-1"


def _password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    path = Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
    return path.read_text(encoding="utf-8").strip()


class DmFixture:
    """达梦往返的夹具。只放数据准备与清理，不含任何测试方法。

    单独拆出来是因为 MacSourceDmTests 需要同一套夹具，而继承 unittest.TestCase
    会把父类里的测试一起重跑一遍。
    """

    @classmethod
    def setUpClass(cls):
        try:
            cls.engine = make_engine(_password())
            with cls.engine.connect() as conn:
                conn.execute(text("SELECT USER FROM DUAL"))
                conn.commit()
        except Exception as exc:
            raise unittest.SkipTest(exc.__class__.__name__) from None
        cls.raw_key = Fernet.generate_key()
        cls.keys = load_keys(cls.raw_key.decode("ascii"))

    def setUp(self):
        # 单元测试**绝不允许真的去连设备**。SNMP_PROBE_ENABLED 默认开，
        # 不在这里压住的话，MacSourceDmTests 里的探测用例会真的发 SNMP 请求，
        # 测试耗时会从 2 秒涨到一分多钟，而且结果取决于开发机上有没有到设备的路由。
        # 需要跑真实探测的用例自己用 _probe_enabled 上下文临时打开。
        self._probe_was = os.environ.get("SNMP_PROBE_ENABLED")
        os.environ["SNMP_PROBE_ENABLED"] = "0"
        self._wipe()

    def tearDown(self):
        self._wipe()
        if self._probe_was is None:
            os.environ.pop("SNMP_PROBE_ENABLED", None)
        else:
            os.environ["SNMP_PROBE_ENABLED"] = self._probe_was

    @contextmanager
    def _probe_enabled(self):
        """只在需要真跑探测的用例里临时放开。"""
        os.environ["SNMP_PROBE_ENABLED"] = "1"
        try:
            yield
        finally:
            os.environ["SNMP_PROBE_ENABLED"] = "0"

    def _fake_probe(self, result):
        """把探测实现换掉，避免测试真的发包。返回原函数供还原。

        **两个入口都要打**：`probe`（单个登记 / 重新探测）与 `probe_fast`（批量登记）。
        漏掉后者的后果不是断言失败，而是**真的往 10.255.8.x 发 127 个 SNMP 包**——
        测试从 3 秒涨到 25 秒，还把结果写成 `unknown`。这是「探针没接上」而不是
        「代码有问题」，靠读代码看不出来。
        """
        import netpulse.services as svc

        original = svc.probe
        original_fast = svc.probe_fast
        svc.probe = lambda switch_id, credentials: result
        svc.probe_fast = lambda credentials, budget=None: result
        self.addCleanup(lambda: setattr(svc, "probe", original))
        self.addCleanup(lambda: setattr(svc, "probe_fast", original_fast))
        return original

    def _wipe(self):
        with Session(self.engine) as session:
            client_ids = list(session.scalars(select(ApiClient.id).where(ApiClient.client_name == CLIENT)))
            if client_ids:
                session.query(ApiIdempotency).filter(ApiIdempotency.client_id.in_(client_ids)).delete(synchronize_session=False)
                session.query(ApiToken).filter(ApiToken.client_id.in_(client_ids)).delete(synchronize_session=False)
                session.query(ApiClient).filter(ApiClient.id.in_(client_ids)).delete(synchronize_session=False)
            # 台账先按 MAC 删，再按归属交换机删。交换机没了以后 current_switch_id 会被置空，
            # 只按 switch_id 删会漏掉上一轮失败留下的行。
            session.query(DeviceLedger).filter(DeviceLedger.mac_address.in_(COLLECT_MACS)).delete(synchronize_session=False)
            # 落库写的告警行也归本测试清。shared 开发库里还有别人的行，
            # 所以只按**本测试用的 MAC** 删，不按时间窗。
            session.query(DetectionEvent).filter(DetectionEvent.mac_address.in_(COLLECT_MACS)).delete(synchronize_session=False)
            switch_ids = list(session.scalars(select(Switch.id).where(Switch.ip_address.in_(IP_RANGE))))
            if switch_ids:
                session.query(SwitchPort).filter(SwitchPort.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(DeviceLedger).filter(DeviceLedger.current_switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(SwitchDeleted).filter(SwitchDeleted.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(Switch).filter(Switch.id.in_(switch_ids)).delete(synchronize_session=False)
            session.query(Whitelist).filter(Whitelist.mac_address.in_(COLLECT_MACS)).delete(synchronize_session=False)
            # 只删本测试写的档案。档案被引用时 switches 已在上一步清掉，这里不会撞 RESTRICT。
            session.query(CredentialProfile).filter(
                CredentialProfile.name.in_([SNMP_PROFILE, SSH_PROFILE, "SNMP-改绑", "档案-待接入"])
            ).delete(synchronize_session=False)
            session.query(AuditLog).filter(AuditLog.username.in_([USER, CLIENT])).delete(synchronize_session=False)
            session.query(User).filter(User.username == USER).delete(synchronize_session=False)
            session.commit()

    def _snmp_profile(self, session, name: str = SNMP_PROFILE, community: str = COMMUNITY):
        existing = session.scalars(
            select(CredentialProfile).where(CredentialProfile.name == name)
        ).one_or_none()
        if existing is not None:
            return {"id": int(existing.id), "revision": int(existing.revision)}
        return create_credential_profile(
            session,
            operator=USER,
            keys=self.keys,
            now=NOW,
            kind="snmp",
            name=name,
            vendor="huawei",
            description="测试用",
            version="v2c",
            community=community,
        )

    def _ssh_profile(self, session, name: str = SSH_PROFILE):
        return create_credential_profile(
            session,
            operator=USER,
            keys=self.keys,
            now=NOW,
            kind="ssh",
            name=name,
            vendor="huawei",
            description="测试用",
            ssh_port=22,
            ssh_username="device-admin",
            password=SSH_SECRET,
        )

    def _switch(self, session, *, name="接入交换机", ip=IP_A, model=None, profile=None, ssh_profile=None):
        if profile is None:
            profile = self._snmp_profile(session)
        return create_switch(
            session,
            operator=USER,
            name=name,
            ip_address=ip,
            vendor="huawei",
            model=model,
            snmp_profile_id=profile["id"],
            ssh_profile_id=ssh_profile["id"] if ssh_profile else None,
            keys=self.keys,
            now=NOW,
        )

    def _audits(self, session, action: str) -> list[AuditLog]:
        """只取本测试写的审计。共享开发库里还有 admin 等真实行，
        直接 select(...).one() 会因多行报 MultipleResultsFound。"""
        return list(
            session.scalars(
                select(AuditLog)
                .where(AuditLog.action == action)
                .where(AuditLog.username.in_([USER, CLIENT]))
            )
        )


    def _client(self, session, secret: str = "hmac-secret") -> ApiClient:
        from netpulse.auth import token_hash
        from netpulse.crypto import encrypt

        client = ApiClient(client_name=CLIENT, created_at=NOW)
        session.add(client)
        session.flush()
        session.expunge(client)
        client = session.scalars(select(ApiClient).where(ApiClient.client_name == CLIENT)).one()
        session.add(
            ApiToken(
                token_hash=token_hash("raw-token"),
                client_id=client.id,
                hmac_secret_encrypted=encrypt(self.keys, secret),
                is_active=True,
                created_at=NOW,
            )
        )
        session.flush()
        return client


class DmTests(DmFixture, unittest.TestCase):

    def test_rollback_discards_insert(self):
        with Session(self.engine) as session:
            session.add(Switch(name="回滚", ip_address=IP_A, vendor="huawei", model="S5735", is_active=True, arp_via_cli=False))
            session.flush()
            session.rollback()
        with Session(self.engine) as session:
            count = session.scalar(select(func.count()).select_from(Switch).where(Switch.ip_address == IP_A))
        self.assertEqual(count, 0)

    def test_huawei_roundtrip_and_reject_other_vendor(self):
        with Session(self.engine) as session:
            profile = self._snmp_profile(session)
            data = create_switch(
                session,
                operator=USER,
                name="接入交换机",
                ip_address=IP_A,
                vendor="huawei",
                model="S5735-L",
                snmp_profile_id=profile["id"],
                ssh_profile_id=None,
                keys=self.keys,
                now=NOW,
            )
            session.commit()
        self.assertEqual(data["model"], "S5735-L")
        with Session(self.engine) as session:
            row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            self.assertTrue(row.is_active)
            self.assertFalse(row.arp_via_cli)
            self.assertNotEqual(row.snmp_community_encrypted, COMMUNITY)
            self.assertEqual(decrypt(self.keys, row.snmp_community_encrypted), COMMUNITY)
            # 登记时服务端已经把档案解析成快照，版本戳与档案一致
            self.assertEqual(int(row.snmp_profile_revision), profile["revision"])
            with self.assertRaises(ApiError) as rejected:
                create_switch(
                    session,
                    operator=USER,
                    name="其他",
                    ip_address=IP_B,
                    vendor="cisco",
                    model=None,
                    snmp_profile_id=profile["id"],
                    ssh_profile_id=None,
                    keys=self.keys,
                    now=NOW,
                )
            self.assertEqual(rejected.exception.status, 400)
            session.commit()
            left = session.scalar(select(func.count()).select_from(Switch).where(Switch.ip_address == IP_B))
        self.assertEqual(left, 0)

    def test_registration_requires_snmp_profile(self):
        with Session(self.engine) as session:
            ssh_only = self._ssh_profile(session)
            with self.assertRaises(ApiError) as missing:
                create_switch(
                    session, operator=USER, name="缺档案", ip_address=IP_A, vendor="huawei", model=None,
                    snmp_profile_id=None, ssh_profile_id=ssh_only["id"], keys=self.keys, now=NOW,
                )
            self.assertEqual(missing.exception.status, 400)
            self.assertEqual(missing.exception.message, "snmp_profile_id")
            # SSH 档案不能顶 SNMP 档案用
            with self.assertRaises(ApiError) as wrong_kind:
                create_switch(
                    session, operator=USER, name="错类型", ip_address=IP_B, vendor="huawei", model=None,
                    snmp_profile_id=ssh_only["id"], keys=self.keys, now=NOW,
                )
            self.assertEqual(wrong_kind.exception.message, "snmp_profile_id")
            session.commit()
            # 只数本测试用过的 IP。开发库里可能还登记着真机，全表 COUNT 会把它算进来。
            count = session.scalar(
                select(func.count()).select_from(Switch).where(Switch.ip_address.in_([IP_A, IP_B]))
            )
        self.assertEqual(count, 0)

    def test_profile_version_and_resolve_lag(self):
        with Session(self.engine) as session:
            profile = self._snmp_profile(session)
            switch = self._switch(session, profile=profile)
            session.commit()
            first = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            before = first.snmp_community_encrypted
            # 改档案不自动改设备：版本戳落后即为待生效
            update_credential_profile(
                session, operator=USER, profile_id=profile["id"], keys=self.keys, now=LATER,
                community="rotated-community",
            )
            session.commit()
            still = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            self.assertEqual(int(still.snmp_profile_revision), profile["revision"])
            self.assertEqual(still.snmp_community_encrypted, before)
            listed = {item["ip_address"]: item for item in list_switches(session)}
            self.assertEqual(listed[IP_A]["credential_state"], "stale")
            # resolve 幂等：跑两次结果一致
            resolve_profile(session, operator=USER, profile_id=profile["id"], keys=self.keys, now=LATER)
            resolve_profile(session, operator=USER, profile_id=profile["id"], keys=self.keys, now=LATER)
            session.commit()
            after = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            self.assertEqual(decrypt(self.keys, after.snmp_community_encrypted), "rotated-community")
            self.assertEqual(int(after.snmp_profile_revision), 2)
            listed = {item["ip_address"]: item for item in list_switches(session)}
            self.assertEqual(listed[IP_A]["credential_state"], "active")
            self.assertEqual(listed[IP_A]["snmp_profile_name"], SNMP_PROFILE)
            self.assertEqual(switch["snmp_profile_id"], profile["id"])

    def test_description_only_edit_keeps_revision(self):
        with Session(self.engine) as session:
            profile = self._snmp_profile(session)
            self._switch(session, profile=profile)
            session.commit()
            update_credential_profile(
                session, operator=USER, profile_id=profile["id"], keys=self.keys, now=LATER,
                description="只改说明，不动凭证",
            )
            session.commit()
            row = session.get(CredentialProfile, profile["id"])
            self.assertEqual(int(row.revision), 1)
            switch = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            self.assertEqual(int(switch.snmp_profile_revision), 1)

    def test_deactivated_profile_is_rejected_by_reference(self):
        with Session(self.engine) as session:
            profile = self._snmp_profile(session)
            self._switch(session, profile=profile)
            session.commit()
            with self.assertRaises(ApiError) as busy:
                deactivate_credential_profile(
                    session, operator=USER, profile_id=profile["id"], now=NOW, reason="lab",
                )
            self.assertEqual(busy.exception.status, 409)
            self.assertIn("referenced_switches", busy.exception.data)
            self.assertTrue(busy.exception.data["referenced_switches"])
            session.commit()
            # 解绑之后才停用得动
            switch = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            switch.snmp_profile_id = None
            session.flush()
            data = deactivate_credential_profile(
                session, operator=USER, profile_id=profile["id"], now=NOW, reason="lab",
            )
            session.commit()
        self.assertFalse(data["enabled"])

    def test_profile_lists_never_return_secrets(self):
        with Session(self.engine) as session:
            profile = self._snmp_profile(session)
            ssh = self._ssh_profile(session)
            self._switch(session, profile=profile, ssh_profile=ssh)
            session.commit()
            listed = list_credential_profiles(session)
            for item in listed:
                blob = json.dumps(item, ensure_ascii=False)
                self.assertNotIn(COMMUNITY, blob)
                self.assertNotIn(SSH_SECRET, blob)
                for key in item:
                    self.assertNotIn("encrypted", key)
            snmp_row = next(item for item in listed if item["id"] == profile["id"])
            self.assertEqual(snmp_row["referenced_switches"], 1)
            self.assertTrue(snmp_row["has_read_community"])
            self.assertEqual(snmp_row["security_level"], "noAuthNoPriv")
            ssh_row = next(item for item in listed if item["id"] == ssh["id"])
            self.assertTrue(ssh_row["has_password"])
            for item in self._audits(session, "credential_profile.create"):
                self.assertNotIn(COMMUNITY, item.detail or "")
                self.assertNotIn(SSH_SECRET, item.detail or "")

    def test_port_role_and_soft_delete(self):
        with Session(self.engine) as session:
            switch = self._switch(session, model="S5735")
            port = set_port_role(
                session,
                operator=USER,
                switch_id=switch["id"],
                port_ifindex=5,
                port_name="GE0/0/5",
                role="user",
                now=NOW,
            )
            self.assertEqual(port["role"], "user")
            deactivate_switch(session, operator=USER, switch_id=switch["id"], reason="lab", now=NOW)
            session.commit()
        with Session(self.engine) as session:
            row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            self.assertFalse(row.is_active)
            log = session.scalars(select(SwitchDeleted).where(SwitchDeleted.switch_id == row.id)).one()
            self.assertEqual(log.operator, USER)

    def test_whitelist_idempotency(self):
        path = "/api/v1/external/whitelists"
        body = {
            "mac_address": "AA-BB-CC-81-00-01",
            "device_name": "研发笔记本",
            "device_type": "Windows Laptop",
            "approval_ticket_id": "OA-2026-1",
            "operator": "伪造",
        }
        with Session(self.engine) as session:
            client = self._client(session)
            payload, status = create_whitelist(
                session, client_id=client.id, client_name=client.client_name, path=path, body=body, headers={}, now=NOW
            )
            session.commit()
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["mac_address"], MAC)
        with Session(self.engine) as session:
            client = session.scalars(select(ApiClient).where(ApiClient.client_name == CLIENT)).one()
            again, again_status = create_whitelist(
                session, client_id=client.id, client_name=client.client_name, path=path, body=body, headers={}, now=NOW
            )
            session.commit()
            audit = self._audits(session, "whitelist.create")[0]
        self.assertEqual(again_status, 200)
        self.assertEqual(again, payload)
        self.assertEqual(audit.username, CLIENT)
        changed = dict(body)
        changed["device_name"] = "另一台"
        with Session(self.engine) as session:
            client = session.scalars(select(ApiClient).where(ApiClient.client_name == CLIENT)).one()
            replay, replay_status = create_whitelist(
                session,
                client_id=client.id,
                client_name=client.client_name,
                path=path,
                body=changed,
                headers={},
                now=NOW,
            )
            session.commit()
            stored = session.scalars(select(Whitelist).where(Whitelist.mac_address == MAC)).one()
        self.assertEqual(replay_status, 200)
        self.assertEqual(replay, payload)
        self.assertEqual(stored.device_name, "研发笔记本")

    def test_empty_idempotency_body_is_conflict(self):
        with Session(self.engine) as session:
            client = self._client(session)
            session.add(
                ApiIdempotency(
                    client_id=client.id,
                    idem_key="OA-EMPTY",
                    request_fingerprint=request_fingerprint("POST", "/api/v1/external/whitelists", MAC),
                    op_state="running",
                    response_body=None,
                    created_at=NOW,
                )
            )
            session.commit()
        body = {"mac_address": MAC, "approval_ticket_id": "OA-EMPTY"}
        with Session(self.engine) as session:
            client = session.scalars(select(ApiClient).where(ApiClient.client_name == CLIENT)).one()
            with self.assertRaises(ApiError) as empty:
                create_whitelist(
                    session,
                    client_id=client.id,
                    client_name=CLIENT,
                    path="/api/v1/external/whitelists",
                    body=body,
                    headers={},
                    now=NOW,
                )
        self.assertEqual(empty.exception.message, "in progress")

    def test_status_uses_a_new_ticket(self):
        with Session(self.engine) as session:
            client = self._client(session)
            create_whitelist(
                session,
                client_id=client.id,
                client_name=CLIENT,
                path="/api/v1/external/whitelists",
                body={"mac_address": MAC, "approval_ticket_id": "OA-OPEN"},
                headers={},
                now=NOW,
            )
            session.commit()
        status_path = f"/api/v1/external/whitelists/{MAC}/status"
        with Session(self.engine) as session:
            client = session.scalars(select(ApiClient).where(ApiClient.client_name == CLIENT)).one()
            with self.assertRaises(ApiError):
                set_whitelist_status(
                    session,
                    client_id=client.id,
                    client_name=CLIENT,
                    path=status_path,
                    mac=MAC,
                    body={"status": "disabled", "approval_ticket_id": "OA-OPEN"},
                    headers={},
                    now=NOW,
                )
            payload, status = set_whitelist_status(
                session,
                client_id=client.id,
                client_name=CLIENT,
                path=status_path,
                mac=MAC,
                body={"status": "disabled", "approval_ticket_id": "OA-STOP"},
                headers={},
                now=NOW,
            )
            session.commit()
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["status"], "disabled")

    def test_device_read_and_scheduler_filter(self):
        with Session(self.engine) as session:
            first = self._switch(session, name="甲", ip=IP_A)
            second = self._switch(session, name="乙", ip=IP_B)
            session.add(Switch(name="其他品牌", ip_address=IP_C, vendor="cisco", is_active=True, arp_via_cli=False))
            session.add(
                DeviceLedger(
                    mac_address=MAC,
                    status="online",
                    miss_rounds=1,
                    is_authorized=False,
                    current_switch_id=first["id"],
                    current_port_ifindex=5,
                    current_port_name="GE0/0/5",
                )
            )
            apply_collect_clock(session, {first["id"]: "success", second["id"]: "failure"}, NOW)
            deactivate_switch(session, operator=USER, switch_id=first["id"], reason="lab", now=NOW)
            ids = set(huawei_ids(session))
            session.commit()
        # 按 id 判断，不按集合相等：开发库里可能还登记着真机，它同样该出现在调度集合里。
        self.assertIn(second["id"], ids)
        self.assertNotIn(first["id"], ids)  # 已软删除，不该被调度
        with Session(self.engine) as session:
            view = device_view(session, "aabb.cc81.0001")
            first_row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            second_row = session.scalars(select(Switch).where(Switch.ip_address == IP_B)).one()
        self.assertEqual(view["data"]["miss_rounds"], 1)
        self.assertEqual(view["data"]["enforce"], [])
        self.assertIsNotNone(first_row.last_collect_time)
        self.assertIsNone(second_row.last_collect_time)

    def test_wizard_confirm_writes_operator_from_login(self):
        with Session(self.engine) as session:
            session.add(User(username=USER, password_hash=hash_password("pw", iterations=1000), is_active=True))
            session.commit()
        with Session(self.engine) as session:
            token = login(session, USER, "pw", self.raw_key, NOW)
            found = user_from_session(session, token, self.raw_key, NOW)
            with tempfile.TemporaryDirectory() as folder:
                store = FileReplicaStore(os.path.join(folder, "replicas.json"))
                data = confirm_replicas(
                    session,
                    store,
                    operator=found.username,
                    value=8,
                    confirm=True,
                    n=20,
                    period_sec=60,
                    now=NOW,
                )
                session.commit()
                self.assertEqual(store.get(), 8)
            self.assertEqual(data["value"], 8)
            audit = self._audits(session, "replica.confirm")[0]
            detail = json.loads(audit.detail)
        self.assertEqual(audit.username, USER)
        self.assertEqual(detail["source"], "wizard_init")
        self.assertNotIn("operator", detail)

    def test_change_own_password_keeps_session_identity(self):
        with Session(self.engine) as session:
            session.add(User(username=USER, password_hash=hash_password("pw", iterations=1000), is_active=True, created_at=NOW))
            session.commit()
        with Session(self.engine) as session:
            user = session.scalars(select(User).where(User.username == USER)).one()
            with self.assertRaises(ApiError) as wrong:
                change_own_password(session, user, "nope", "next-secret", "next-secret", NOW, "127.0.0.1")
            self.assertEqual(wrong.exception.status, 400)
            self.assertEqual(wrong.exception.message, "current_password")
            session.rollback()
        with Session(self.engine) as session:
            user = session.scalars(select(User).where(User.username == USER)).one()
            change_own_password(session, user, "pw", "next-secret", "next-secret", NOW, "127.0.0.1")
            session.commit()
            self.assertIsNotNone(login(session, USER, "next-secret", self.raw_key, NOW))
            with self.assertRaises(ApiError):
                login(session, USER, "pw", self.raw_key, NOW)
            audit = self._audits(session, "change_password")[0]
        self.assertEqual(audit.username, USER)
        self.assertNotIn("next-secret", audit.detail or "")

    def test_ui_lists_hide_secrets(self):
        with Session(self.engine) as session:
            profile = self._snmp_profile(session)
            self._switch(session, name="界面交换机", ip=IP_D, model="S5735", profile=profile)
            data = create_manual_whitelist(
                session, operator=USER, body={"mac_address": "AA-BB-CC-81-00-02", "device_name": "前台机"}, now=NOW,
            )
            session.commit()
        self.assertEqual(data["mac_address"], MAC2)
        with Session(self.engine) as session:
            listed = list_switches(session)
            row = next(item for item in listed if item["ip_address"] == IP_D)
            self.assertNotIn("snmp_community_encrypted", row)
            self.assertNotIn("snmp_auth_key_encrypted", row)
            self.assertEqual(row["vendor"], "huawei")
            changed = set_manual_whitelist_status(session, operator=USER, mac=MAC2, status="disabled", now=NOW)
            session.commit()
            self.assertEqual(changed["status"], "disabled")
            self.assertEqual(list_events(session), [])

    def test_header_key_must_match(self):
        with Session(self.engine) as session:
            client = self._client(session)
            with self.assertRaises(ApiError) as mismatch:
                create_whitelist(
                    session,
                    client_id=client.id,
                    client_name=CLIENT,
                    path="/api/v1/external/whitelists",
                    body={"mac_address": MAC, "approval_ticket_id": "OA-1"},
                    headers={"Idempotency-Key": "OTHER"},
                    now=NOW,
                )
        self.assertEqual(mismatch.exception.status, 400)


class MacSourceDmTests(DmFixture, unittest.TestCase):
    """MAC 采集路径落库的往返。见 V7 §4.3.1。"""

    def test_registration_defaults_to_unknown_not_snmp(self):
        """默认必须是 unknown。

        预设为 snmp 的话，一台没探测过的设备会直接按 SNMP 采 FDB。在不提供
        dot1qTpFdbTable 的固件上那是「成功但 0 行」，会被 §4.3 的空表语义当成
        「这台交换机没有 MAC」，于是按 §4.5 把在线终端静默打成离线。
        """
        with Session(self.engine) as session:
            self._switch(session)
            session.commit()
            row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            self.assertEqual(row.mac_source, "unknown")
            self.assertIsNone(row.mac_source_checked_at)

    def test_registration_ignores_client_supplied_mac_source(self):
        """mac_source 由探测写，不由请求体直填。"""
        with Session(self.engine) as session:
            created = create_switch(
                session, operator=USER, name="直填", ip_address=IP_A, vendor="huawei",
                model=None, snmp_profile_id=self._snmp_profile(session)["id"],
                keys=self.keys, now=NOW,
            )
            session.commit()
            row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
            self.assertEqual(row.mac_source, "unknown")

    def test_check_constraint_rejects_bogus_source(self):
        with Session(self.engine) as session:
            self._switch(session)
            session.commit()
            row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            row.mac_source = "netconf"
            with self.assertRaises(Exception):
                session.commit()
            session.rollback()

    def test_check_constraint_accepts_every_legal_source(self):
        """三级路径都是合法值，约束不能只认两级。见 V7 §4.3.1。"""
        legal = ("unknown", "snmp", "snmp_l2mam", "cli")
        with Session(self.engine) as session:
            self._switch(session)
            session.commit()
            row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            for value in legal:
                row.mac_source = value
                session.commit()
                got = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
                self.assertEqual(got.mac_source, value)
            # snmp_l2mam 是 10 个字符，列宽必须够
            self.assertEqual(len("snmp_l2mam"), 10)

    def test_listing_reports_whether_ssh_is_needed(self):
        """mac_via_snmp 是派生位，决定 §2.2 的 K_i 要不要加。"""
        with Session(self.engine) as session:
            created = self._switch(session)
            session.commit()
            row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
            expected = {
                "unknown": False, "snmp": True,
                "snmp_l2mam": True, "cli": False,
            }
            for value, via in expected.items():
                row.mac_source = value
                session.commit()
                item = next(s for s in list_switches(session) if s["id"] == created["id"])
                self.assertEqual(item["mac_via_snmp"], via, f"{value} 的 mac_via_snmp 不对")

    def test_probe_is_refused_while_probe_switch_is_off(self):
        """探测开关关着时不连设备，也不产生任何副作用。

        探测开关是独立的 SNMP_PROBE_ENABLED，默认开；一期保持关闭的是
        周期采集的 SNMP_COLLECT_ENABLED。两者不要混。
        """
        self.assertNotEqual(probe_enabled(), True, "本用例要求探测开关是关的")
        with Session(self.engine) as session:
            created = self._switch(session)
            session.commit()
            before = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
            data = probe_mac_source(
                session, operator=USER, switch_id=created["id"],
                keys=self.keys, now=NOW,
            )
            session.commit()
            after = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
        self.assertFalse(data["probed"])
        self.assertEqual(data["reason"], "probe_disabled")
        self.assertEqual(data["mac_source"], "unknown")
        # 没探测就没时间戳，型号也不动
        self.assertEqual(after.mac_source, before.mac_source)
        self.assertEqual(after.mac_source_checked_at, before.mac_source_checked_at)
        self.assertEqual(after.model, before.model)

    def test_probe_switch_is_independent_of_collect_switch(self):
        """两个开关必须互相独立：探测开着不代表周期采集也开。

        一期保持关闭的是周期采集（AGENTS.md 的 must），不能因为探测放开了
        就把 celery beat 的 60 秒空转 collect_tick 一起打开。
        """
        os.environ["SNMP_COLLECT_ENABLED"] = "0"
        try:
            self.assertFalse(snmp_enabled(), "周期采集应当是关的")
            self.assertFalse(probe_enabled(), "探测开关由 setUp 压成 0")
            os.environ["SNMP_PROBE_ENABLED"] = "1"
            self.assertTrue(probe_enabled(), "探测应当可以独立放开")
            self.assertFalse(snmp_enabled(), "放开探测**不得**影响周期采集")
        finally:
            os.environ.pop("SNMP_COLLECT_ENABLED", None)

    def test_registration_fills_in_model_from_sysdescr(self):
        """型号由设备回写，不由人工填。见 V7 §7.3。

        2026-10-13 起这条断言从「登记后为空」改成「登记后就是设备报的值」——
        登记现在也先探测一次（探不通的压根不登记），所以型号在入库那一刻就落库了，
        不必等人工点一次「重新探测」。请求体里 model=None，库里是设备自报的型号，
        「不由人工填」这个约束没有因为提前写入而放松。
        """
        import netpulse.services as svc

        original = self._fake_probe({
            "mac_source": "snmp_l2mam",
            "model": "S5720-52P-LI-AC",
            "firmware": "V200R010C00SPC600",
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                created = self._switch(session, model=None)
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
                self.assertEqual(row.model, "S5720-52P-LI-AC", "登记时就要落库")
                self.assertEqual(created["mac_source"], "snmp_l2mam", "登记时也要定下 MAC 来源")
                # 换一台设备自报的型号，再重探一次，确认重探这条路径也还写
                svc.probe = lambda switch_id, credentials: {
                    "mac_source": "snmp", "model": "S5735S-S24T4X-XA",
                    "firmware": "V200R009C00SPC500", "sys_name": None,
                }
                data = probe_mac_source(
                    session, operator=USER, switch_id=created["id"],
                    keys=self.keys, now=NOW,
                )
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
        finally:
            svc.probe = original

        self.assertTrue(data["probed"])
        self.assertTrue(data["model_changed"])
        self.assertEqual(data["model"], "S5735S-S24T4X-XA")
        self.assertEqual(row.model, "S5735S-S24T4X-XA", "型号要落库")

    def test_probe_keeps_existing_model_when_sysdescr_gives_nothing(self):
        """认不出型号时保持原值不动，**不能拿 None 覆盖**。

        覆盖掉之后，界面上就再也分不清是「这次没读到」还是「设备真没型号」，
        人工填的型号也会被一次空探测悄悄抹掉。
        """
        original = self._fake_probe({
            "mac_source": "cli", "model": None, "firmware": None,
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                created = self._switch(session)
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
                row.model = "人工填的型号"
                session.commit()
                data = probe_mac_source(
                    session, operator=USER, switch_id=created["id"],
                    keys=self.keys, now=NOW,
                )
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
        finally:
            import netpulse.services as svc
            svc.probe = original

        self.assertTrue(data["probed"])
        self.assertEqual(data["mac_source"], "cli")
        self.assertFalse(data["model_changed"])
        self.assertEqual(row.model, "人工填的型号", "认不出型号时不能覆盖已有值")

    def test_probe_persists_firmware_version_for_the_isolate_whitelist(self):
        """固件版本落库，随重探更新；认不出时保持原值不动。

        V7 §5.2 第 6 条（2026-10-14 定案方向②）：`isolate_vlan` 只在已实测固件上
        执行，白名单的键就是 `switches.firmware_version`。**键必须在库里**，否则
        enforce 只能去翻审计日志找固件串——审计是留痕，不是查询接口。
        这同时撤掉了代码里「固件版本不单独存列，只留在审计里备查」那条旧理由。
        """
        import netpulse.services as svc

        original = self._fake_probe({
            "mac_source": "snmp_l2mam", "model": "S5720-52P-LI-AC",
            "firmware": "V200R010C00SPC600",
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                created = self._switch(session, model=None)
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
                self.assertEqual(row.firmware_version, "V200R010C00SPC600", "登记时就要落库")
                self.assertEqual(created["firmware_version"], "V200R010C00SPC600",
                                 "接口要把这一列回出来，界面上才看得到")

                # 固件换版后重探要能跟着走——这正是 §十八 那条遗留缺的比对基线
                svc.probe = lambda switch_id, credentials: {
                    "mac_source": "snmp_l2mam", "model": "S5720-52P-LI-AC",
                    "firmware": "V200R022C00SPC500", "sys_name": None,
                }
                data = probe_mac_source(
                    session, operator=USER, switch_id=created["id"],
                    keys=self.keys, now=NOW,
                )
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
                self.assertEqual(data["firmware_version"], "V200R022C00SPC500")

                # 固件认不出了：保持原值不动，不用 None 覆盖
                svc.probe = lambda switch_id, credentials: {
                    "mac_source": "snmp_l2mam", "model": None,
                    "firmware": None, "sys_name": None,
                }
                probe_mac_source(
                    session, operator=USER, switch_id=created["id"],
                    keys=self.keys, now=NOW,
                )
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
        finally:
            svc.probe = original

        self.assertEqual(row.firmware_version, "V200R022C00SPC500",
                         "认不出时不能覆盖已有固件版本——那会让这台从白名单里静默掉出去")

    def test_probe_model_is_reported_even_when_all_fdb_paths_fail(self):
        """FDB 三条路都不通时，型号照样有效——两件事互不依赖。

        这里必须**先登记成功再重探**：登记的前提就是「至少有一条路进得去」
        （V7 §4.3.1），一台 FDB 全不通的设备压根进不了台账，所以拿不到
        「已登记但重探失败」这个状态。重探仍然可能失败——设备改过配置、
        档案过期、临时不通——那条路径要单独覆盖，见下一个用例。
        """
        import netpulse.services as svc

        original = self._fake_probe({
            "mac_source": "snmp_l2mam", "model": "S5720-52P-LI-AC", "firmware": None,
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                created = self._switch(session)
                session.commit()
                # 登记之后设备侧变了：三条路都读不到了，但系统组还答得上话
                svc.probe = lambda switch_id, credentials: {
                    "mac_source": "unknown", "model": "S2700-18TP-EI-AC",
                    "firmware": "V100R006C05", "sys_name": None,
                }
                data = probe_mac_source(
                    session, operator=USER, switch_id=created["id"],
                    keys=self.keys, now=NOW,
                )
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
        finally:
            svc.probe = original

        self.assertEqual(data["mac_source"], "unknown")
        self.assertEqual(row.mac_source_checked_at, None, "没有结论就没有时间戳")
        self.assertEqual(row.model, "S2700-18TP-EI-AC", "型号不依赖 FDB 结果")

    def test_registration_refuses_an_unreachable_device(self):
        """探不通的地址不进台账。这是「登记的前提是凭证进得去」那条约束本身。

        对照上一条：重探失败可以接受（设备后来不通了），登记时失败则必须拒绝——
        否则台账里会多出一台注定采不到 MAC 的设备，而 §4.3 的空表语义随后
        会把指向它的台账行静默推进 miss_rounds。
        """
        original = self._fake_probe({
            "mac_source": "unknown", "model": None, "firmware": None, "sys_name": None,
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                with self.assertRaises(ApiError) as caught:
                    self._switch(session, ip=IP_B)
                session.rollback()
                self.assertEqual(caught.exception.status, 502)
                self.assertEqual(caught.exception.message, "device_unreachable")
                # 前置校验仍先于探测：vendor 不对连设备都不该碰
                with self.assertRaises(ApiError):
                    create_switch(
                        session, operator=USER, name="外厂", ip_address=IP_B, vendor="cisco",
                        model=None, snmp_profile_id=self._snmp_profile(session)["id"],
                        keys=self.keys, now=NOW,
                    )
                session.rollback()
        finally:
            import netpulse.services as svc
            svc.probe = original

    def test_probe_never_touches_settlement_state(self):
        """探测只回答「走哪条路」，不结算任何东西。"""
        with Session(self.engine) as session:
            created = self._switch(session)
            session.add(
                DeviceLedger(
                    mac_address=MAC, status="online", miss_rounds=2,
                    is_authorized=False, current_switch_id=created["id"],
                    current_port_ifindex=5, current_port_name="GE0/0/5",
                )
            )
            session.commit()
            probe_mac_source(
                session, operator=USER, switch_id=created["id"],
                keys=self.keys, now=LATER,
            )
            session.commit()
            row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
            ledger = session.scalars(select(DeviceLedger).where(DeviceLedger.mac_address == MAC)).one()
        self.assertEqual(ledger.miss_rounds, 2)
        self.assertEqual(row.last_collect_time, None)

    def test_probe_404s_on_unknown_or_foreign_switch(self):
        with Session(self.engine) as session:
            session.add(Switch(name="外厂", ip_address=IP_C, vendor="cisco", is_active=True))
            foreign = session.scalars(select(Switch).where(Switch.ip_address == IP_C)).one()
            session.commit()
            with self.assertRaises(ApiError) as missing:
                probe_mac_source(session, operator=USER, switch_id=999999,
                                 keys=self.keys, now=NOW)
            self.assertEqual(missing.exception.status, 404)
            with self.assertRaises(ApiError) as other:
                probe_mac_source(session, operator=USER, switch_id=int(foreign.id),
                                 keys=self.keys, now=NOW)
            self.assertEqual(other.exception.status, 404)

    def test_listing_exposes_source_and_never_credentials(self):
        with Session(self.engine) as session:
            self._switch(session)
            session.commit()
            row = next(s for s in list_switches(session) if s["ip_address"] == IP_A)
        self.assertEqual(row["mac_source"], "unknown")
        self.assertIsNone(row["mac_source_checked_at"])
        blob = json.dumps(row, ensure_ascii=False)
        self.assertNotIn(COMMUNITY, blob)
        self.assertNotIn(SSH_SECRET, blob)

    def test_probe_result_carries_no_secrets(self):
        with Session(self.engine) as session:
            created = self._switch(session)
            session.commit()
            data = probe_mac_source(
                session, operator=USER, switch_id=created["id"],
                keys=self.keys, now=NOW,
            )
        blob = json.dumps(data, ensure_ascii=False)
        self.assertNotIn(COMMUNITY, blob)
        self.assertNotIn(SSH_SECRET, blob)
        # 结果里只该有这几项，不该把整行 switches 倒出去
        self.assertLessEqual(
            set(data),
            {"switch_id", "mac_source", "mac_source_checked_at",
             "mac_via_snmp", "probed", "reason", "changed",
             # 探测顺带补的型号与固件。固件不落列，只在结果与审计里备查，
             # 「固件升级后自动重探」需要持久化 sysDescr 快照，是 V7 §十八 的待补项。
             "model", "model_changed", "firmware",
             # 名称回填。见 V7 §4.3.1：name 只在还是 IP 兜底值时才被 sysName 接管，
             # 所以 name_changed 绝大多数时候是 false。sys_name 原样回传设备自报的值，
             # **不落列**——设备改过名之后台账里的名字不动，这个值只用于界面告知。
             "name", "name_changed", "name_truncated", "sys_name"},
        )

    def test_probe_never_leaks_the_sysdescr_whole_text(self):
        """型号是从 sysDescr 抽出来的，但**原文不回传**。

        sysDescr 原文里可能带内部版本标识、补丁号甚至工单号，回传给界面等于
        把设备管理信息挂在一个前端可读的口上。只给抽出来的型号与版本号。
        """
        original = self._fake_probe({
            "mac_source": "snmp",
            "model": "S5720-52P-LI-AC",
            "firmware": "V200R010C00SPC600",
            # 万一实现改了、把原文带出来，这里要能挡住
            "sysdescr": "S5720-52P-LI-AC Huawei Versatile Routing Platform Software "
                        "VRP (R) software,Version 5.170 (S5720 V200R010C00SPC600) "
                        "Copyright (C) 2007 Huawei Technologies Co., Ltd. "
                        "internal-ticket=HW-2026-0812345",
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                created = self._switch(session)
                session.commit()
                data = probe_mac_source(
                    session, operator=USER, switch_id=created["id"],
                    keys=self.keys, now=NOW,
                )
        finally:
            import netpulse.services as svc
            svc.probe = original

        blob = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("sysdescr", {k.lower() for k in data})
        self.assertNotIn("HW-2026", blob, "sysDescr 原文里的内部标识不能回传")
        self.assertNotIn("Copyright", blob)


class BatchRegisterDmTests(DmFixture, unittest.TestCase):
    """批量登记。三类结果各自要能被区分开：已存在、探不通、登记成功。

    之所以分开测：这三类在界面上是三种颜色，混在一起的话「这台没登记上」
    就分不清是地址填错了、凭证不对，还是它本来就在台账里。
    """

    def _fake_probe_by_ip(self, answers):
        """按 IP 给不同的探测结论。

        `answers` 是 {ip: mac_source 或 异常}。不认的 IP 一律判 unknown。
        认不出来的异常类型会原样抛，用来验证「一台失败不带走整段」。
        """
        import netpulse.services as svc

        def probe_one(switch_id, credentials):
            answer = answers.get(credentials["ip_address"], "unknown")
            if isinstance(answer, Exception):
                raise answer
            return {"mac_source": answer, "model": "S5720-52P-LI-AC", "firmware": None,
                    "vendor_oid": "1.3.6.1.4.1.2011.5.25"}

        original = svc.probe
        original_fast = svc.probe_fast
        svc.probe = probe_one
        # 批量走的是 probe_fast(credentials)，签名与 probe 不同：
        # probe(switch_id, credentials) vs probe_fast(credentials, budget=None)
        svc.probe_fast = lambda credentials, budget=None: probe_one(0, credentials)
        self.addCleanup(lambda: setattr(svc, "probe", original))
        self.addCleanup(lambda: setattr(svc, "probe_fast", original_fast))
        return original

    def _run(self, session, ip_range, answers, probe_fn=None, **kwargs):
        """跑一次批量登记。`probe_fn` 直接给自定义探测实现，否则按 `answers` 分派。"""
        import netpulse.services as svc

        original = svc.probe
        original_fast = svc.probe_fast
        if probe_fn is None:
            self._fake_probe_by_ip(answers)
        else:
            svc.probe = probe_fn
            svc.probe_fast = lambda credentials, budget=None: probe_fn(0, credentials)
        try:
            return batch_register_switches(
                session,
                operator=USER,
                ip_range=ip_range,
                vendor="huawei",
                snmp_profile_id=kwargs.pop("snmp_profile_id", None)
                or self._snmp_profile(session)["id"],
                ssh_profile_id=kwargs.pop("ssh_profile_id", None),
                keys=self.keys,
                now=NOW,
            )
        finally:
            import netpulse.services as svc
            svc.probe = original
            svc.probe_fast = original_fast
            self.doCleanups()

    def test_batch_registers_only_reachable_and_fills_name_from_sysname(self):
        """探不通的不进台账；登记上的名字来自设备 sysName，不由调用方给。"""

        def probe_one(switch_id, credentials):
            ip = credentials["ip_address"]
            return {
                "mac_source": "snmp_l2mam", "model": "S5720-52P-LI-AC",
                "firmware": None, "vendor_oid": "1.3.6.1.4.1.2011.5.25",
                "sys_name": f"ACC-{ip.split('.')[-1]}",
            }

        with self._probe_enabled(), Session(self.engine) as session:
            data = self._run(session, f"{IP_A}-{IP_C}", {}, probe_fn=probe_one)
            session.commit()

        self.assertEqual(data["total"], 3)
        self.assertEqual(data["registered"], 3)
        self.assertEqual(data["failed"], 0)
        for item in data["results"]:
            self.assertTrue(item["registered"])
            self.assertEqual(item["name"], f"ACC-{item['ip_address'].split('.')[-1]}",
                             "名称必须取自 sysName")
            self.assertEqual(item["name_from"], "sysname")
            self.assertEqual(item["mac_source"], "snmp_l2mam", "登记时就要定下 MAC 来源")
            self.assertTrue(item["is_huawei"])

        with Session(self.engine) as session:
            rows = {r.ip_address: r for r in session.scalars(
                select(Switch).where(Switch.ip_address.in_([IP_A, IP_B, IP_C])))}
        self.assertEqual(len(rows), 3)
        for ip, row in rows.items():
            self.assertTrue(row.name.startswith("ACC-"), f"{ip} 的名称没回填")
            self.assertEqual(row.mac_source, "snmp_l2mam")
            self.assertIsNotNone(row.mac_source_checked_at)

    def test_batch_skips_unreachable_devices(self):
        """探不通的不登记，但**要在结果里报出来**，不能悄悄少几台。

        静默少掉的那几台最坏：界面显示「登记 58 台」，运维以为整段都纳管了。
        """
        with self._probe_enabled(), Session(self.engine) as session:
            data = self._run(session, f"{IP_A}-{IP_C}", {
                IP_A: "snmp_l2mam",
                IP_B: "unknown",      # 三条路都进不去
                IP_C: "snmp_l2mam",
            })
            session.commit()

        self.assertEqual((data["total"], data["registered"], data["failed"]), (3, 2, 1))
        by_ip = {item["ip_address"]: item for item in data["results"]}
        self.assertTrue(by_ip[IP_A]["registered"])
        self.assertFalse(by_ip[IP_B]["registered"])
        self.assertEqual(by_ip[IP_B]["reason"], "device_unreachable")
        # 结果顺序必须与输入顺序一致
        self.assertEqual([item["ip_address"] for item in data["results"]], [IP_A, IP_B, IP_C])

        with Session(self.engine) as session:
            self.assertIsNone(session.scalars(
                select(Switch).where(Switch.ip_address == IP_B)).first())

    def test_batch_reports_already_registered_without_reprobing(self):
        """已登记的跳过，且**不浪费一次探测**。

        已停用的行同样挡着：ip_address 上有唯一约束，重新登记必然 409。
        提前说清楚比事后撞 409 省事。
        """
        with Session(self.engine) as session:
            self._switch(session, ip=IP_A, name="已有的那台")
            session.commit()

        with self._probe_enabled(), Session(self.engine) as session:
            # 只给 IP_B 一个可达的结论；IP_A 若被探测就会拿到 unknown 而多一条失败
            data = self._run(session, f"{IP_A}-{IP_B}", {IP_B: "snmp"})
            session.commit()

        self.assertEqual((data["total"], data["registered"], data["skipped"]), (2, 1, 1))
        by_ip = {item["ip_address"]: item for item in data["results"]}
        self.assertTrue(by_ip[IP_A]["skipped"])
        self.assertEqual(by_ip[IP_A]["reason"], "already_registered")
        self.assertEqual(by_ip[IP_A]["name"], "已有的那台")
        self.assertTrue(by_ip[IP_B]["registered"])

    def test_batch_keeps_earlier_registrations_when_a_later_one_fails(self):
        """一台失败**不得回滚整段**。

        整段是一个事务（路由层最后 commit 一次）。失败处理若把整段回滚掉，
        接口却仍按「这一台失败、其余成功」来报数，结果就是台账里一台都没有、
        界面上却显示大半成功——**数字与事实对不上**，比整段失败更难查。

        触发方式：让第 3 台（IP_C）在批量阶段查 `existing` 时**看不到**，
        但登记到它时已经被人抢先登记了，于是撞 `ip_address` 唯一约束，
        走 IntegrityError → savepoint 回滚这条路。前两台必须正常登记。
        """
        with self._probe_enabled(), Session(self.engine) as session:
            # 造一个「批量阶段查 existing 时不存在、登记时却已存在」的 IP_C。
            # 用另一个 session 提交：同一事务里插的行会被 autoflush 带出去，时序不可控。
            rival = Session(self.engine)
            rival.add(Switch(name="并发抢跑", ip_address=IP_C, vendor="huawei",
                             is_active=True, arp_via_cli=False))
            rival.commit()
            rival.close()

            # 批量跑之前把本段的 existing 查询结果「藏」起来：等价于
            # 「查询之后、插入之前这台被别人登记了」这个并发窗口。
            #
            # **只有第 3 台（IP_C）藏，前两台必须正常登记。** 冲突必须发生在
            # **前面已经成功登记过之后**——若冲突在第一台，无论怎么回滚都看不出差别，
            # 测试就成了空跑（这一点第一版就栽过：藏在第 2 台时，裸回滚与 SAVEPOINT
            # 的表现一模一样，用例恒过）。
            #
            # 达梦下的实测口径要写准，别说过头：同一事务里逐台 flush、第 N 台撞唯一约束时，
            # 裸 `session.rollback()` **会丢掉那些尚未被 SAVEPOINT 固化的行**；
            # 一旦前一台的 savepoint 已经 commit，那一行就留得住。
            # 所以「一台失败带走整段」不是任何一种写法的必然结果，
            # 真正兜住的是 savepoint 这层——两层都在才稳。
            import netpulse.services as svc

            class _Hidden:
                """既有 .all() 又可迭代的假结果。

                `session.scalars(...)` 的调用方有两种用法——字典推导里直接迭代，
                别处用 `.all()`。只实现一种会在别处炸 TypeError，白白打断一次回归。
                """

                def __init__(self, rows):
                    self._rows = list(rows)

                def all(self):
                    return list(self._rows)

                def __iter__(self):
                    return iter(self._rows)

            original_batch = svc.batch_register_switches
            original_scalars = session.scalars

            def scalars_without_c(*args, **kw):
                result = original_scalars(*args, **kw)
                text = str(args[0]) if args else ""
                if "ip_address IN" not in text:
                    return result
                return _Hidden([r for r in result.all() if str(r.ip_address) != IP_C])

            def batch_hiding_c(session, **kwargs):
                session.scalars = scalars_without_c
                try:
                    return original_batch(session, **kwargs)
                finally:
                    session.scalars = original_scalars

            svc.batch_register_switches = batch_hiding_c
            original_probe = self._fake_probe({
                "mac_source": "snmp", "model": "S5720-52P-LI-AC", "firmware": None,
                "vendor_oid": "1.3.6.1.4.1.2011.5.25", "sys_name": "ACC-SW",
            })
            try:
                data = batch_hiding_c(
                    session,
                    operator=USER,
                    ip_range=f"{IP_A}-{IP_C}",
                    vendor="huawei",
                    snmp_profile_id=self._snmp_profile(session)["id"],
                    ssh_profile_id=None,
                    keys=self.keys,
                    now=NOW,
                )
                # **在这里就 commit，然后退出 with。** 断言必须放在 commit 之后、
                # 用另一个 session 去查——放在 with 里面查，读到的还是同一个事务的
                # 内存状态，裸 rollback 之后那些行「看起来还在」，
                # 断言会永远通过，等于没测。这一条是本用例第一版的真实缺陷。
                session.commit()
            finally:
                svc.batch_register_switches = original_batch
                svc.probe = original_probe

        by_ip = {item["ip_address"]: item for item in data["results"]}
        self.assertFalse(by_ip[IP_C]["registered"], "IP_C 应当因唯一约束失败")
        self.assertEqual(by_ip[IP_C]["reason"], "ip_address")
        self.assertEqual(data["registered"], 2, "失败的这一台之外，其余两台都要留下")
        self.assertEqual(data["failed"], 1)

        with Session(self.engine) as session:
            rows = {r.ip_address for r in session.scalars(
                select(Switch).where(Switch.ip_address.in_([IP_A, IP_B])))}
        # 失败点之前的两台必须真的落库了。
        self.assertIn(IP_A, rows, "失败点之前的登记被回滚了")
        self.assertIn(IP_B, rows, "失败点之前的登记被回滚了")

    def test_savepoint_opens_before_the_row_is_added(self):
        """savepoint 必须开在 `session.add(row)` **之前**。

        `add` 只是把对象挂进 session，真正的 INSERT 发生在下一次 flush；
        而 `begin_nested()` 自己就会 autoflush。savepoint 开在 add 之后的话，
        那个 INSERT 落在**任何 savepoint 之外**，撞唯一约束时 IntegrityError 直接
        冲出去，整段事务作废——症状是测试里冒出一坨与病因无关的约束冲突，
        而真正的冲突点被埋在栈底。

        这是源码结构约束，靠调用顺序保证，跑一遍测试看不出来，
        所以直接断言源码里两行的先后。
        """
        import inspect
        import netpulse.services as svc

        src = inspect.getsource(svc.create_switch)
        # 只认**代码行**，不看注释——注释里同样会出现 `session.add(row)` 这个串，
        # 按整段文本找会先命中注释里的那次，断言就变成在测注释而不是测代码。
        code = [line.strip() for line in src.splitlines()
                if not line.strip().startswith("#")]
        begin = next(i for i, l in enumerate(code) if "savepoint = session.begin_nested()" in l)
        add = next(i for i, l in enumerate(code) if l == "session.add(row)")
        flush = next(i for i, l in enumerate(code) if l == "session.flush()")
        self.assertLess(begin, add, "savepoint 必须开在 session.add 之前")
        self.assertLess(add, flush, "add 之后紧跟 flush")

    def test_batch_probes_each_address_once(self):
        """同一台**只探一次**。

        批量阶段已经按 IP 并发探过一遍来判定可达性，登记时若再探一次就是两遍：
        不只是慢一倍，第二次的结论可能与第一次不同，于是「决定登记与否」用的是
        第一次的结论、真正落库的是第二次的——两者不一致时台账会记下一个从未被
        判定过的 mac_source。
        """
        seen = []

        def counting(switch_id, credentials):
            seen.append(credentials["ip_address"])
            return {"mac_source": "snmp", "model": "S5720-52P-LI-AC", "firmware": None,
                    "vendor_oid": "1.3.6.1.4.1.2011.5.25", "sys_name": "ACC-SW"}

        with self._probe_enabled(), Session(self.engine) as session:
            data = self._run(session, f"{IP_A}-{IP_C}", {}, probe_fn=counting)
            session.commit()

        self.assertEqual(data["registered"], 3)
        self.assertEqual(sorted(seen), sorted([IP_A, IP_B, IP_C]),
                         "每台只应被探测一次")

    def test_batch_survives_one_address_throwing(self):
        """一台抛异常不带走整段。

        60 台里有一台把线程打死就作废另外 59 台，是不能接受的。
        """
        with self._probe_enabled(), Session(self.engine) as session:
            data = self._run(session, f"{IP_A}-{IP_C}", {
                IP_A: "snmp",
                IP_B: RuntimeError("netmiko 炸了"),
                IP_C: "snmp_l2mam",
            })
            session.commit()

        self.assertEqual((data["registered"], data["failed"]), (2, 1))
        by_ip = {item["ip_address"]: item for item in data["results"]}
        self.assertIn("netmiko", by_ip[IP_B]["reason"])

    def test_batch_registers_without_probing_when_probe_is_switched_off(self):
        """SNMP_PROBE_ENABLED=0 时按一期最早的行为登记，不假装跑过。

        **开关管的是探测，不是登记**。把它扩大成「不许登记」会让这个开关
        一关就完全没法纳管设备，那不是任何人想要的效果。
        """
        with Session(self.engine) as session:  # setUp 已把开关压成 0
            data = self._run(session, f"{IP_A}-{IP_B}", {})
            session.commit()

        self.assertEqual(data["registered"], 2)
        for item in data["results"]:
            self.assertTrue(item["registered"])
            self.assertFalse(item["probed"])
            self.assertEqual(item["reason"], "probe_disabled")
            # 探不到 sysName 就用 IP 兜底，name 是 NOT NULL
            self.assertEqual(item["name"], item["ip_address"])
            self.assertEqual(item["name_from"], "ip_address")

    def test_batch_binds_both_profiles_and_resolves_them(self):
        """SNMP 与 SSH 档案都要绑上并解析到设备快照，否则 SSH 那条路等于没配。"""
        with self._probe_enabled(), Session(self.engine) as session:
            snmp = self._snmp_profile(session)
            ssh = self._ssh_profile(session)
            data = self._run(session, IP_A, {IP_A: "cli"},
                             snmp_profile_id=snmp["id"], ssh_profile_id=ssh["id"])
            session.commit()
            row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()

        self.assertTrue(data["registered"])
        self.assertEqual(row.ssh_profile_id, ssh["id"])
        self.assertEqual(row.ssh_username, "device-admin")
        self.assertEqual(row.snmp_profile_revision, snmp["revision"])
        self.assertEqual(row.ssh_profile_revision, ssh["revision"])
        self.assertIsNotNone(row.credential_resolved_at)

    def test_batch_audit_records_the_whole_run(self):
        """整段留一条审计，含四个计数。

        只有每台一条的话，事后没人能回答「那天到底扫了多少台、成了多少台」。
        """
        with self._probe_enabled(), Session(self.engine) as session:
            self._run(session, f"{IP_A}-{IP_C}", {
                IP_A: "snmp", IP_B: "unknown", IP_C: "unknown",
            }, probe_fn=lambda switch_id, credentials: {
                # 带 sysName，才好断言明细审计里记的是 name_from=sysname
                "mac_source": credentials["ip_address"] == IP_A and "snmp" or "unknown",
                "model": "S5720-52P-LI-AC", "firmware": None,
                "vendor_oid": "1.3.6.1.4.1.2011.5.25", "sys_name": "ACC-SW-01",
            })
            session.commit()

        with Session(self.engine) as session:
            batch = [r for r in session.scalars(
                select(AuditLog).where(AuditLog.action == "switch.batch_register"))]
            created = [r for r in session.scalars(
                select(AuditLog).where(AuditLog.action == "switch.create"))]
        self.assertTrue(batch, "批量登记要留一条汇总审计")
        detail = json.loads(batch[-1].detail)
        self.assertEqual((detail["total"], detail["registered"], detail["failed"]), (3, 1, 2))
        self.assertEqual(detail["skipped"], 0)
        # 每台一条明细审计，凭证只存档案 id
        self.assertTrue(any(json.loads(r.detail).get("name_from") == "sysname" for r in created))
        self.assertNotIn(COMMUNITY, json.dumps(
            [json.loads(r.detail) for r in created], ensure_ascii=False))

    def test_batch_never_leaks_credentials_in_results(self):
        """结果里不能出现任何凭证明文或密文。"""
        with self._probe_enabled(), Session(self.engine) as session:
            ssh = self._ssh_profile(session)
            data = self._run(session, IP_A, {IP_A: "snmp"}, ssh_profile_id=ssh["id"])
            session.commit()
        blob = json.dumps(data, ensure_ascii=False)
        self.assertNotIn(COMMUNITY, blob)
        self.assertNotIn(SSH_SECRET, blob)
        for item in data["results"]:
            self.assertNotIn("community", item)
            self.assertNotIn("password", item)


class BatchProbeDmTests(DmFixture, unittest.TestCase):
    """批量重探已登记设备。与批量登记的差别必须在测试里说清：

    批量登记是「往台账里加行」，探不通就不加；批量重探是「刷新已在册的结论」，
    **探不通的照旧留在台账里，结论保持原样**。所以这里的失败数不等于设备数，
    「未探测」也不该混进「失败」里数——两者在界面上的处置完全不同。
    """

    def _probe_by_ip(self, answers, calls=None):
        """按 IP 给探测结论。`calls` 是一个 list，事后用来数「有没有真的探这台」。

        `answers` 是 {ip: mac_source | dict | Exception}。值是 Exception 时原样抛，
        用来验证「一台失败不带走整段」。
        """
        import netpulse.services as svc

        def probe_one(switch_id, credentials):
            if calls is not None:
                calls.append(credentials["ip_address"])
            answer = answers.get(credentials["ip_address"])
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, dict):
                return dict(answer)
            return {
                "mac_source": answer if answer else "unknown",
                "model": "S5720-52P-LI-AC",
                "firmware": "V200R022C00SPC500",
                "sys_name": None,
                "vendor_oid": "1.3.6.1.4.1.2011.5.25",
            }

        original = svc.probe
        original_fast = svc.probe_fast
        svc.probe = probe_one
        svc.probe_fast = lambda credentials, budget=None: probe_one(0, credentials)
        self.addCleanup(lambda: setattr(svc, "probe", original))
        self.addCleanup(lambda: setattr(svc, "probe_fast", original_fast))

    def _two_switches(self, session):
        """登记两台。登记本身也要探测，所以先给一个「都通」的假结论。"""
        self._probe_by_ip({IP_A: "snmp_l2mam", IP_B: "snmp_l2mam"})
        first = self._switch(session, name="第一台", ip=IP_A)
        second = self._switch(session, name="第二台", ip=IP_B)
        session.commit()
        return first["id"], second["id"]

    def test_batch_probe_writes_the_conclusion_back(self):
        """两台都重探：MAC 来源、型号、固件都要落库，并逐台回结果。"""
        calls = []
        with self._probe_enabled(), Session(self.engine) as session:
            a_id, b_id = self._two_switches(session)
            # 存量设备的典型状态：固件列是空的（这一列 2026-10-14 才加，历史行没回填）
            session.scalars(select(Switch).where(Switch.id == a_id)).one().firmware_version = None
            session.commit()
            self._probe_by_ip({IP_A: "snmp_l2mam", IP_B: "snmp"}, calls)
            data = batch_probe_switches(
                session, operator=USER, switch_ids=[a_id, b_id],
                keys=self.keys, now=LATER,
            )
            session.commit()
            rows = {
                int(r.id): r for r in session.scalars(
                    select(Switch).where(Switch.id.in_([a_id, b_id])))
            }

        self.assertEqual(data["total"], 2)
        self.assertEqual(data["probed"], 2)
        self.assertEqual(data["failed"], 0)
        self.assertEqual(data["firmware_filled"], 1,
                         "只有从空变成有值的那台算回填；本来就有值的不算")
        # 顺序按请求给的 id，不按完成顺序——查问题时能对着选择列表逐行看
        self.assertEqual([r["switch_id"] for r in data["results"]], [a_id, b_id])
        self.assertEqual(rows[a_id].mac_source, "snmp_l2mam")
        self.assertEqual(rows[b_id].mac_source, "snmp")
        self.assertEqual(rows[a_id].firmware_version, "V200R022C00SPC500")
        self.assertEqual(rows[a_id].model, "S5720-52P-LI-AC")
        self.assertEqual(sorted(calls), sorted([IP_A, IP_B]), "每台探一次，不多不少")

    def test_batch_probe_does_not_probe_retired_or_missing(self):
        """停用与不存在的 id **不占网络往返**，按台报「不在册」。

        这是与批量登记的第三处差别：那边探不通是「不登记」，这边探不通是「不动结论」。
        把停用的设备也算进去会把 `mac_source` 刷掉，而它已经不再参与任何判断。
        """
        calls = []
        with self._probe_enabled(), Session(self.engine) as session:
            a_id, b_id = self._two_switches(session)
            deactivate_switch(session, operator=USER, switch_id=b_id,
                              reason="测试停用", now=LATER)
            session.commit()
            self._probe_by_ip({IP_A: "snmp_l2mam", IP_B: "snmp_l2mam"}, calls)
            data = batch_probe_switches(
                session, operator=USER, switch_ids=[a_id, b_id, 999999],
                keys=self.keys, now=LATER,
            )
            session.commit()

        self.assertEqual(calls, [IP_A], "只有仍在册的那台被探了")
        self.assertEqual(data["failed"], 2)
        by_id = {r["switch_id"]: r for r in data["results"]}
        self.assertEqual(by_id[b_id]["reason"], "switch")
        self.assertEqual(by_id[999999]["reason"], "switch")

    def test_batch_probe_one_failure_does_not_roll_back_the_others(self):
        """一台抛异常，其余照常落库。

        **这是 SAVEPOINT 存在的理由**：整段是一个事务（路由层最后 commit 一次），
        用 session.rollback() 会把本段里已经落库的行一起回滚掉，而接口还在报「成功 N 台」。
        """
        with self._probe_enabled(), Session(self.engine) as session:
            a_id, b_id = self._two_switches(session)
            # 登记已经完成，现在才让第一台炸掉
            self._probe_by_ip({IP_A: RuntimeError("这台炸了"), IP_B: "snmp_l2mam"})
            data = batch_probe_switches(
                session, operator=USER, switch_ids=[a_id, b_id],
                keys=self.keys, now=LATER,
            )
            session.commit()
            rows = {
                int(r.id): r for r in session.scalars(
                    select(Switch).where(Switch.id.in_([a_id, b_id])))
            }

        self.assertEqual(data["failed"], 1)
        self.assertEqual(data["probed"], 1)
        by_id = {r["switch_id"]: r for r in data["results"]}
        self.assertIn("RuntimeError", by_id[a_id]["reason"])
        self.assertEqual(rows[b_id].mac_source, "snmp_l2mam", "另一台必须已经落库")
        self.assertEqual(rows[b_id].firmware_version, "V200R022C00SPC500")

    def test_batch_probe_rejects_an_empty_or_oversized_list(self):
        """空列表是调用方写错；超上限要明确告诉他超了多少。

        不静默截断——截断之后界面上「选了 100 台」却只跑了 64 台，
        没人会发现少跑的那 36 台。
        """
        import netpulse.services as svc

        with self._probe_enabled(), Session(self.engine) as session:
            with self.assertRaises(ApiError) as empty:
                batch_probe_switches(
                    session, operator=USER, switch_ids=[], keys=self.keys, now=LATER)
            with self.assertRaises(ApiError) as over:
                batch_probe_switches(
                    session, operator=USER,
                    switch_ids=list(range(1, svc.BATCH_REPROBE_LIMIT + 2)),
                    keys=self.keys, now=LATER)
        self.assertEqual(empty.exception.status, 400)
        self.assertEqual(over.exception.status, 400)
        self.assertEqual(over.exception.data.get("limit"), svc.BATCH_REPROBE_LIMIT)

    def test_batch_probe_probes_each_switch_exactly_once(self):
        """**同一台不能探两遍。**

        两次探测的结论可能不同，于是「界面上显示的」与「真正落库的」不是同一份，
        而两边都用的是第二份——排查时会一直盯着错的那份看。
        `probe_mac_source` 的 `probed=` 参数就是为这件事存在的。
        """
        import netpulse.services as svc

        calls = []
        with self._probe_enabled(), Session(self.engine) as session:
            a_id, _b_id = self._two_switches(session)
            self._probe_by_ip({IP_A: "snmp_l2mam"}, calls)
            batch_probe_switches(
                session, operator=USER, switch_ids=[a_id, a_id],
                keys=self.keys, now=LATER,
            )
            session.commit()

        self.assertEqual(calls, [IP_A], "重复的 id 要去重，不能探两次")
        self.assertEqual(svc.BATCH_PROBE_WORKERS, 4)

    def test_batch_probe_is_refused_while_the_probe_switch_is_off(self):
        """探测开关关着时，批量不能偷偷探。

        两个开关必须独立：这里只关心 SNMP_PROBE_ENABLED。
        """
        calls = []
        with self._probe_enabled(), Session(self.engine) as session:
            a_id, b_id = self._two_switches(session)
        # 出了 with 之后回到 setUp 的环境：SNMP_PROBE_ENABLED 已被压成 0
        with Session(self.engine) as session:
            self.assertFalse(probe_enabled(), "本用例要求探测开关是关的")
            self._probe_by_ip({IP_A: "snmp_l2mam"}, calls)
            data = batch_probe_switches(
                session, operator=USER, switch_ids=[a_id, b_id],
                keys=self.keys, now=LATER,
            )
            session.commit()

        self.assertEqual(calls, [], "开关关着时不得发起任何设备连接")
        self.assertEqual(data["probed"], 0)
        self.assertEqual(data["failed"], 0, "没探测不是失败")
        for item in data["results"]:
            self.assertFalse(item["probed"])
            self.assertEqual(item["reason"], "probe_disabled")

    def test_batch_probe_writes_a_summary_audit(self):
        """逐台有 `switch.probe_mac_source`，整段还有一条 `switch.batch_probe`。

        只留逐台那条的话，事后没人能一眼看出「当时跑了多少台、成了多少台」。
        """
        with self._probe_enabled(), Session(self.engine) as session:
            a_id, b_id = self._two_switches(session)
            before = len(self._audits(session, "switch.batch_probe"))
            self._probe_by_ip({IP_A: "snmp_l2mam", IP_B: "snmp_l2mam"})
            batch_probe_switches(
                session, operator=USER, switch_ids=[a_id, b_id],
                keys=self.keys, now=LATER,
            )
            session.commit()
            summary = self._audits(session, "switch.batch_probe")

        self.assertEqual(len(summary) - before, 1, "整段要留一条汇总审计")
        detail = json.loads(summary[-1].detail)
        self.assertEqual(detail["total"], 2)
        self.assertEqual(detail["probed"], 2)
        self.assertEqual(detail["failed"], 0)


class MigrationScriptTests(unittest.TestCase):
    """增量脚本 `sql/dm8/003_credentials.sql` 的静态形态。

    **不需要连库**：这一类约束是「写法本身就不被达梦接受」，连不连库都得拦住。
    2026-10-15 的 D1 实测（`test/2026-10-15-offline-fixtures/run_d1_legacy_alter.py`）发现
    `ALTER TABLE … ADD COLUMN … REFERENCES … ON DELETE RESTRICT` 直接被拒：

        [CODE:-2751] 增加列时不允许同时建立引用约束

    分成 `ADD COLUMN` + `ADD CONSTRAINT … FOREIGN KEY` 两句则正常。
    脚本修好之后，这条断言就是防它改回去的护栏——**旧库升级脚本坏掉时没有任何现场会报错**，
    只有一个用户升级到一半才发现，而那已经晚了。
    """

    SCRIPT = Path(__file__).resolve().parents[2] / "sql" / "dm8" / "003_credentials.sql"
    DM8 = Path(__file__).resolve().parents[2] / "sql" / "dm8"

    def read(self, name: str) -> str:
        return (self.DM8 / name).read_text(encoding="utf-8")

    def statements_of(self, name: str) -> list[str]:
        body = []
        for line in self.read(name).splitlines():
            cut = line.find("--")
            body.append(line[:cut] if cut >= 0 else line)
        return [s.strip() for s in "\n".join(body).split(";") if s.strip()]

    def statements(self) -> list[str]:
        body = []
        for line in self.SCRIPT.read_text(encoding="utf-8").splitlines():
            cut = line.find("--")
            body.append(line[:cut] if cut >= 0 else line)
        return [s.strip() for s in "\n".join(body).split(";") if s.strip()]

    def test_no_add_column_may_carry_an_inline_reference(self):
        for statement in self.statements():
            upper = statement.upper()
            if upper.startswith("ALTER TABLE") and "ADD COLUMN" in upper:
                self.assertNotIn(
                    "REFERENCES", upper,
                    "达梦禁止在 ADD COLUMN 里同时建立引用约束（CODE -2751）：" + statement)

    def test_the_two_profile_foreign_keys_are_added_separately(self):
        adds = [s for s in self.statements() if "ADD CONSTRAINT" in s.upper()]
        joined = " ".join(adds).upper()
        self.assertEqual(len(adds), 2, "两个档案外键必须各自一句 ADD CONSTRAINT")
        self.assertIn("FOREIGN KEY (SNMP_PROFILE_ID)", joined)
        self.assertIn("FOREIGN KEY (SSH_PROFILE_ID)", joined)
        # 档案不物理删除：必须是 RESTRICT 而不是 CASCADE / SET NULL
        self.assertEqual(joined.count("ON DELETE RESTRICT"), 2)
        self.assertNotIn("ON DELETE CASCADE", joined)
        self.assertNotIn("ON DELETE SET NULL", joined)

    def test_all_five_columns_are_added_before_any_constraint(self):
        """先加列、再加约束。顺序反了会报「列不存在」。"""
        seen_constraint = False
        for statement in self.statements():
            upper = statement.upper()
            if "ADD CONSTRAINT" in upper:
                seen_constraint = True
            elif "ADD COLUMN" in upper and seen_constraint:
                self.fail(f"ADD COLUMN 出现在 ADD CONSTRAINT 之后：{statement}")

    def test_the_script_keeps_its_empty_database_ward(self):
        """空库不要执行本文件——这条注释是给操作者的，别在整理格式时删掉。"""
        head = self.SCRIPT.read_text(encoding="utf-8")[:400]
        self.assertIn("空库不要执行本文件", head)

    def test_the_other_two_legacy_scripts_keep_their_shape(self):
        """002 与 007 也在 2026-10-15 验过，同样用静态断言钉住形态。

        这两条与 003 的区别：它们的写法**本身**没有语法问题（真跑通过了），
        所以这里守的是「别把结论删掉」与「别加回退」——
        尤其 007 **不许加回填 UPDATE**，那会让「执行这条脚本」静默变成对全网发一轮 SNMP。
        """
        fk = self.read("002_legacy_fk.sql")
        adds = [s for s in self.statements_of("002_legacy_fk.sql")
                if "ADD CONSTRAINT" in s.upper()]
        self.assertEqual(len(adds), 2, "config_backups / task_runs 各一句")
        self.assertEqual(" ".join(adds).upper().count("ON DELETE RESTRICT"), 2)
        for name in ("config_backups_switch_id_fkey", "task_runs_switch_id_fkey"):
            self.assertIn(name, fk, "约束名固定下来，撤销脚本才找得到它")
        # 注释里记着「达梦是替换不是并存」，删掉就会有人以为必须手工 DROP
        self.assertIn("替换", fk)

        engine_id = self.read("007_snmp_engine_id.sql")
        self.assertIn("VARCHAR(128)", engine_id)
        self.assertNotIn("UPDATE", engine_id.upper(),
                         "007 只加列不回填：回填要逐台连设备读 SNMP")
        self.assertIn("SELECT COUNT(*)", engine_id, "脚本自带的核查 SELECT 要留着")


class CollectPersistDmTests(DmFixture, unittest.TestCase):
    """一轮结算落库的达梦往返。见 V7 §4.5、§5.2、§5.4 与 AGENTS.md 的不可回退约束。

    这组判据守的是**会静默出错**的那几条：
    失败的设备把终端推进离线、`suspect_cascade` 粘住不消、失败轮刷新了
    `last_collect_time` 导致采集健康度误报、落库顺手回写了端口配置列、
    白名单过期仍算放行。每一条错掉都不报错，只是界面上数字慢慢不对。
    """

    # ---- 夹具
    def setUp(self):
        super().setUp()
        self._round_seq = 0

    def _port(self, session, switch_id, ifindex, *, name=None, role="user",
              threshold=5):
        """建端口行。role 显式给，因为本组判据要验「只有 user 才可能标记级联」。"""
        session.add(SwitchPort(
            switch_id=switch_id, port_ifindex=ifindex,
            port_name=name or f"GE0/0/{ifindex}", role=role,
            admin_status="up", oper_status="up",
            mac_count=0, suspect_cascade=False, mac_count_threshold=threshold))
        session.flush()
        return ifindex

    def _round(self, session, gate, *, table=None, authorized=(), period_sec=60,
               switch_ids=None, now=NOW, fetch=None):
        """按 `table` 跑一轮完整流程：编排 -> 结算 -> 落库。

        `table` 是 `{switch_id: [(ifindex, mac), ...]}`，**直接给 sightings**，
        不经过 `MacSource.walk`——本组验的是落库口径，SNMP 那侧由
        `tests/test_mac_source.py` 单独钉住。
        `fetch` 非 None 时用它替换取数（用来造失败那一路）。
        """
        ids = set(table or {}) if switch_ids is None else set(switch_ids)
        inputs = load_inputs(session, sorted(ids), now=now)
        port_views = load_ports(session, sorted(ids))
        round_id = f"r{self._round_seq}"
        self._round_seq += 1
        if fetch is None:
            table = table or {}

            def fetch(switch_id):
                return [Sighting(switch_id=switch_id, port_ifindex=ifindex,
                                 port_name=f"GE0/0/{ifindex}", role="user", mac=mac)
                        for ifindex, mac in table.get(switch_id, [])]

        outcome = run_round(start_round(gate, round_id, ids), fetch=fetch,
                            ledger=inputs.ledger, period_sec=period_sec,
                            whitelisted=set(authorized), ports=inputs.ports)
        summary = persist_round(session, outcome, now=now,
                                authorized=set(authorized) | inputs.authorized,
                                port_views=port_views)
        session.commit()
        return outcome, summary

    def _ledger(self, session, mac):
        return session.scalars(
            select(DeviceLedger).where(DeviceLedger.mac_address == mac)).one_or_none()

    def _port_row(self, session, switch_id, ifindex):
        return session.scalars(select(SwitchPort).where(
            SwitchPort.switch_id == switch_id,
            SwitchPort.port_ifindex == ifindex)).one()

    def _events(self, session, mac, kind=None):
        query = select(DetectionEvent).where(DetectionEvent.mac_address == mac)
        if kind:
            query = query.where(DetectionEvent.event_type == kind)
        return list(session.scalars(query))

    # ---- 判据
    def test_a_good_round_writes_ledger_events_and_collect_time(self):
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 7, name="GE0/0/7")
            session.commit()

            outcome, summary = self._round(session, RoundGate(),
                                           table={switch_id: [(7, MAC), (7, MAC2)]})
            self.assertEqual(outcome.terminals, {switch_id: "success"})
            self.assertEqual(summary.ledger_inserted, 2)
            self.assertEqual(summary.last_collect_refreshed, 1)

            row = self._ledger(session, MAC)
            self.assertIsNotNone(row)
            self.assertEqual(row.current_switch_id, switch_id)
            self.assertEqual(row.current_port_ifindex, 7)
            self.assertEqual(row.current_port_name, "GE0/0/7")
            self.assertEqual(row.miss_rounds, 0)
            self.assertEqual(row.status, "online")
            self.assertIsNotNone(row.first_seen)
            self.assertEqual(row.last_seen, NOW)
            # 两个都不在白名单 -> 各写一条 unauthorized
            self.assertEqual(len(self._events(session, MAC, "unauthorized")), 1)

            switch = session.get(Switch, switch_id)
            self.assertEqual(switch.last_collect_time, NOW)

    def test_a_failed_device_advances_nothing_and_leaves_collect_time(self):
        """**最要紧的一条**：采集失败既不推进 miss_rounds，也不刷新 last_collect_time。"""
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 7)
            session.commit()
            self._round(session, RoundGate(), table={switch_id: [(7, MAC)]})

            # 第二轮：这张表读不到（残表 -> 采集失败）
            def fetch(_switch_id):
                raise CollectionFailed("partial_walk", "② stop_reason=timeout")

            outcome, summary = self._round(session, RoundGate(), fetch=fetch,
                                           switch_ids={switch_id}, now=LATER)
            self.assertEqual(outcome.terminals, {switch_id: "failure"})
            self.assertEqual(summary.last_collect_refreshed, 0)

            row = self._ledger(session, MAC)
            self.assertEqual(row.miss_rounds, 0, "采集失败却把终端推进离线了")
            self.assertEqual(row.status, "online")
            self.assertEqual(row.last_seen, NOW, "失败的一轮刷新了 last_seen")
            self.assertEqual(session.get(Switch, switch_id).last_collect_time, NOW,
                             "失败的一轮刷新了 last_collect_time")

    def test_a_failed_round_writes_nothing_at_all(self):
        """`settled is None`（barrier 没收齐）时**一个字都不写**。

        半轮落库的后果：台账变成「一半更新一半没更新」，下一轮结算的基线就是错的。
        构造方式是**给两台设备、只回一台**——`run_round` 自己会把 `waiting` 里的
        全部标完，所以要让 `settled is None` 只能直接造一个没收齐的 outcome。
        """
        from netpulse.collect_round import RoundOutcome

        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 7)
            session.commit()

            barrier = start_round(RoundGate(), "r1", {switch_id, -999})
            barrier.mark(switch_id, "success")
            self.assertFalse(barrier.ready())
            outcome = RoundOutcome(round_id="r1", barrier=barrier,
                                   terminals={switch_id: "success"})
            summary = persist_round(session, outcome, now=NOW)
            session.commit()
            self.assertIsNone(outcome.settled)
            self.assertEqual(summary.ledger_inserted, 0)
            self.assertEqual(summary.last_collect_refreshed, 0)
            self.assertIsNone(self._ledger(session, MAC))
            self.assertIsNone(session.get(Switch, switch_id).last_collect_time)

    def test_cascade_is_marked_then_cleared_not_sticky(self):
        """**标记不是粘住的**（§5.4 第 1 条）。粘住的后果是该端口永久禁止自动阻断。"""
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 7, threshold=2)
            session.commit()

            self._round(session, RoundGate(), table={switch_id: [(7, MAC), (7, MAC2),
                                                                  (7, MAC3)]})
            self.assertTrue(self._port_row(session, switch_id, 7).suspect_cascade)
            self.assertEqual(self._port_row(session, switch_id, 7).mac_count, 3)

            # 第二轮：MAC 都迁到别的端口，这台端口上只剩 1 个
            self._round(session, RoundGate(),
                        table={switch_id: [(8, MAC), (8, MAC2), (7, MAC3)]}, now=LATER)
            port = self._port_row(session, switch_id, 7)
            self.assertEqual(port.mac_count, 1)
            self.assertFalse(port.suspect_cascade, "suspect_cascade 粘住不消了")

    def test_only_user_ports_can_be_marked(self):
        """`uplink` 等端口不参与级联标记（§5.4 作用域仅限 role='user'）。"""
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 9, role="uplink", threshold=1)
            session.commit()
            self._round(session, RoundGate(),
                        table={switch_id: [(9, MAC), (9, MAC2), (9, MAC3)]})
            port = self._port_row(session, switch_id, 9)
            self.assertGreater(port.mac_count, 1)
            self.assertFalse(port.suspect_cascade, "非 user 端口被标记级联了")

    def test_persist_does_not_write_port_configuration_columns(self):
        """端口配置列**不由落库回写**（单一真相原则）：阻断快照与回放都靠它们。"""
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 7)
            session.commit()
            before = self._port_row(session, switch_id, 7)
            snapshot = (before.admin_status, before.oper_status, before.access_vlan,
                        before.allowed_vlans, before.link_type, before.port_name,
                        before.mac_count_threshold, before.enforce_suppressed)
            self._round(session, RoundGate(), table={switch_id: [(7, MAC)]})
            after = self._port_row(session, switch_id, 7)
            self.assertEqual(
                (after.admin_status, after.oper_status, after.access_vlan,
                 after.allowed_vlans, after.link_type, after.port_name,
                 after.mac_count_threshold, after.enforce_suppressed),
                snapshot,
                "落库改了端口配置列")

    def test_a_missing_port_row_keeps_the_mac_with_role_unknown(self):
        """端口没登记过**不丢这条 MAC**，记 `role='unknown'`。

        丢弃的话那条 MAC 从表里消失，§4.5 会当成终端离线；而 `unknown` 本来
        就永不阻断（护栏），保留它没有阻断风险。
        """
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            session.commit()          # **一个端口行都不建**

            views = load_ports(session, [switch_id])
            self.assertEqual(views, [])
            sightings, unknown = bind_sightings(
                [{"switch_id": switch_id, "port_ifindex": 7, "mac": MAC}], views)
            self.assertEqual(unknown, 1)
            self.assertEqual(sightings[0].role, "unknown")
            self.assertIsNone(sightings[0].port_name)

    def test_expired_or_disabled_whitelist_is_not_authorized(self):
        """过期或停用的白名单**视为未授权**（§5.2 末）。判据在库里做，不在 Python 里比。"""
        with Session(self.engine) as session:
            live = Whitelist(mac_address=MAC, status="active", bind_type="global",
                             created_at=NOW, updated_at=NOW)
            expired = Whitelist(mac_address=MAC2, status="active", bind_type="global",
                                valid_to=NOW - timedelta(days=1),
                                created_at=NOW, updated_at=NOW)
            disabled = Whitelist(mac_address=MAC3, status="disabled", bind_type="global",
                                 created_at=NOW, updated_at=NOW)
            bound = Whitelist(mac_address=MAC4, status="active", bind_type="port",
                              created_at=NOW, updated_at=NOW)
            session.add_all([live, expired, disabled, bound])
            session.commit()

            authorized = effective_authorized_macs(session, now=NOW)
            self.assertEqual(authorized, {MAC})
            self.assertEqual(count_non_global_bindings(session, now=NOW), 1,
                             "非 global 的绑定白名单条数要能报出来，不能静默当不存在")

    def test_flap_mac_keeps_no_owner_so_it_never_goes_offline(self):
        """两台交换机同时看到 = `mac_flap`，**不给归属**，于是永远不会被判离线。

        落库这一侧不许拿 sightings 里的某一处去补归属——那等于把抖动写成了
        「确定在 X 端口」，而下一轮它可能就不在了。
        """
        with Session(self.engine) as session:
            first = self._switch(session, name="A", ip=IP_A)
            second = self._switch(session, name="B", ip=IP_B)
            ids = (int(first["id"]), int(second["id"]))
            for switch_id in ids:
                self._port(session, switch_id, 7)
            session.commit()

            self._round(session, RoundGate(),
                        table={ids[0]: [(7, MAC)], ids[1]: [(7, MAC)]})
            row = self._ledger(session, MAC)
            self.assertIsNone(row.current_switch_id, "抖动 MAC 被写上了归属")
            self.assertEqual(row.status, "online")
            self.assertEqual(row.miss_rounds, 0)
            self.assertEqual(len(self._events(session, MAC, "mac_flap")), 1)

    def test_mac_leaving_writes_offline_event_and_bumps_miss_rounds(self):
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 7)
            session.commit()
            self._round(session, RoundGate(), table={switch_id: [(7, MAC), (7, MAC2)]})

            # 之后连着 6 轮这台表里没有 MAC -> 第 6 轮判离线
            for step in range(6):
                now = LATER.replace(second=step + 1)
                self._round(session, RoundGate(), table={switch_id: []}, now=now)
            row = self._ledger(session, MAC)
            self.assertEqual(row.miss_rounds, 6)
            self.assertEqual(row.status, "offline")
            self.assertEqual(len(self._events(session, MAC, "offline")), 1)

    def test_collect_targets_cover_active_huawei_only(self):
        """barrier 的分母口径：**vendor=huawei 且 is_active**，不按 mac_source 过滤。

        ⚠ **断言只看本测试建的设备**，不去数全库条数——这是**共享开发库**，
        里面本来就有一批真实在册的华为设备（本条实测 78 台）。按总数断言会得到
        「停用或非华为的设备进了采集分母」这种**与病因无关的报错**，
        而真正的口径问题会被它盖住。
        """
        with Session(self.engine) as session:
            live = self._switch(session, name="在用", ip=IP_A)
            stopped = self._switch(session, name="停用", ip=IP_B)
            other = self._switch(session, name="别家", ip=IP_C)
            mine = {live["id"], stopped["id"], other["id"]}
            rows = {row.id: row for row in session.scalars(
                select(Switch).where(Switch.id.in_(mine)))}
            rows[stopped["id"]].is_active = False
            rows[other["id"]].vendor = "cisco"
            session.commit()
            ids = {row.id for row in collect_targets(session)}
        self.assertIn(live["id"], ids)
        self.assertNotIn(stopped["id"], ids, "已停用的设备进了采集分母")
        self.assertNotIn(other["id"], ids, "非华为设备进了采集分母")

    def test_targets_are_not_filtered_by_mac_source(self):
        """**不按 `mac_source` 过滤**：`unknown` / `cli` 的设备在 `run_round` 里记 `drop`。

        在这里过滤掉会让**分母与实际投递的不一致**——barrier 等的是过滤后的集合，
        而运维看到的是「这台设备开着却一次没被采」。
        """
        with Session(self.engine) as session:
            created = self._switch(session)
            session.commit()
            row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
            self.assertEqual(row.mac_source, "unknown")
            self.assertIn(row.id, {target.id for target in collect_targets(session)})


if __name__ == "__main__":
    unittest.main()
