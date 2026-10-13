"""达梦往返。连不上就跳过。不打印口令。"""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from netpulse.auth import hash_password, login, user_from_session
from netpulse.collect_shell import apply_collect_clock, probe_enabled, snmp_enabled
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
    Switch,
    SwitchDeleted,
    SwitchPort,
    User,
    Whitelist,
)
from netpulse.services import (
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

NOW = datetime(2026, 10, 11, 8, 0, 0)
LATER = datetime(2026, 10, 12, 9, 0, 0)
IP_A = "10.255.8.11"
IP_B = "10.255.8.12"
IP_C = "10.255.8.13"
IP_D = "10.255.8.21"
MAC = "aa:bb:cc:81:00:01"
MAC2 = "aa:bb:cc:81:00:02"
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
        """把探测实现换掉，避免测试真的发包。返回原函数供还原。"""
        import netpulse.services as svc

        original = svc.probe
        svc.probe = lambda switch_id, credentials: result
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
            session.query(DeviceLedger).filter(DeviceLedger.mac_address.in_([MAC, MAC2])).delete(synchronize_session=False)
            switch_ids = list(session.scalars(select(Switch.id).where(Switch.ip_address.in_([IP_A, IP_B, IP_C, IP_D]))))
            if switch_ids:
                session.query(SwitchPort).filter(SwitchPort.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(DeviceLedger).filter(DeviceLedger.current_switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(SwitchDeleted).filter(SwitchDeleted.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(Switch).filter(Switch.id.in_(switch_ids)).delete(synchronize_session=False)
            session.query(Whitelist).filter(Whitelist.mac_address.in_([MAC, MAC2])).delete(synchronize_session=False)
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

    def test_probe_fills_in_model_from_sysdescr(self):
        """型号由采集回写。见 V7 §7.3——不由人工填。"""
        original = self._fake_probe({
            "mac_source": "snmp_l2mam",
            "model": "S5720-52P-LI-AC",
            "firmware": "V200R010C00SPC600",
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                created = self._switch(session)
                session.commit()
                row = session.scalars(select(Switch).where(Switch.id == created["id"])).one()
                self.assertIsNone(row.model, "前置：登记时没填型号")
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
        self.assertTrue(data["model_changed"])
        self.assertEqual(data["model"], "S5720-52P-LI-AC")
        self.assertEqual(data["firmware"], "V200R010C00SPC600")
        self.assertEqual(row.model, "S5720-52P-LI-AC", "型号要落库")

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

    def test_probe_model_is_reported_even_when_all_fdb_paths_fail(self):
        """FDB 三条路都不通时，型号照样有效——两件事互不依赖。"""
        original = self._fake_probe({
            "mac_source": "unknown",
            "model": "S2700-18TP-EI-AC",
            "firmware": "V100R006C05",
        })
        try:
            with self._probe_enabled(), Session(self.engine) as session:
                created = self._switch(session)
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

        self.assertEqual(data["mac_source"], "unknown")
        self.assertEqual(row.mac_source_checked_at, None, "没有结论就没有时间戳")
        self.assertEqual(row.model, "S2700-18TP-EI-AC", "型号不依赖 FDB 结果")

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
             "model", "model_changed", "firmware"},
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



if __name__ == "__main__":
    unittest.main()
