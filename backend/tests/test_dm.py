"""达梦往返。连不上就跳过。不打印口令。"""

import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from netpulse.auth import hash_password, login, user_from_session
from netpulse.collect_shell import apply_collect_clock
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
    create_manual_whitelist,
    create_switch,
    create_whitelist,
    deactivate_switch,
    device_view,
    huawei_ids,
    list_events,
    list_switches,
    set_manual_whitelist_status,
    set_port_role,
    set_whitelist_status,
)
from netpulse.stores import FileReplicaStore

NOW = datetime(2026, 10, 11, 8, 0, 0)
IP_A = "10.255.8.11"
IP_B = "10.255.8.12"
IP_C = "10.255.8.13"
IP_D = "10.255.8.21"
MAC = "aa:bb:cc:81:00:01"
MAC2 = "aa:bb:cc:81:00:02"
CLIENT = "test-phase1"
USER = "test-phase1-user"


def _password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    path = Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
    return path.read_text(encoding="utf-8").strip()


class DmTests(unittest.TestCase):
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
        self._wipe()

    def tearDown(self):
        self._wipe()

    def _wipe(self):
        with Session(self.engine) as session:
            client_ids = list(session.scalars(select(ApiClient.id).where(ApiClient.client_name == CLIENT)))
            if client_ids:
                session.query(ApiIdempotency).filter(ApiIdempotency.client_id.in_(client_ids)).delete(synchronize_session=False)
                session.query(ApiToken).filter(ApiToken.client_id.in_(client_ids)).delete(synchronize_session=False)
                session.query(ApiClient).filter(ApiClient.id.in_(client_ids)).delete(synchronize_session=False)
            switch_ids = list(session.scalars(select(Switch.id).where(Switch.ip_address.in_([IP_A, IP_B, IP_C, IP_D]))))
            if switch_ids:
                session.query(SwitchPort).filter(SwitchPort.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(DeviceLedger).filter(DeviceLedger.current_switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(SwitchDeleted).filter(SwitchDeleted.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(Switch).filter(Switch.id.in_(switch_ids)).delete(synchronize_session=False)
            session.query(Whitelist).filter(Whitelist.mac_address.in_([MAC, MAC2])).delete(synchronize_session=False)
            session.query(DeviceLedger).filter(DeviceLedger.mac_address.in_([MAC, MAC2])).delete(synchronize_session=False)
            session.query(AuditLog).filter(AuditLog.username.in_([USER, CLIENT])).delete(synchronize_session=False)
            session.query(User).filter(User.username == USER).delete(synchronize_session=False)
            session.commit()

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
            data = create_switch(
                session,
                operator=USER,
                name="接入交换机",
                ip_address=IP_A,
                vendor="huawei",
                model="S5735-L",
                community="public-secret",
                ssh_username=None,
                ssh_password=None,
                keys=self.keys,
                now=NOW,
            )
            session.commit()
        self.assertEqual(data["model"], "S5735-L")
        with Session(self.engine) as session:
            row = session.scalars(select(Switch).where(Switch.ip_address == IP_A)).one()
            self.assertTrue(row.is_active)
            self.assertFalse(row.arp_via_cli)
            self.assertNotEqual(row.snmp_community_encrypted, "public-secret")
            self.assertEqual(decrypt(self.keys, row.snmp_community_encrypted), "public-secret")
            with self.assertRaises(ApiError) as rejected:
                create_switch(
                    session,
                    operator=USER,
                    name="其他",
                    ip_address=IP_B,
                    vendor="cisco",
                    model=None,
                    community=None,
                    ssh_username=None,
                    ssh_password=None,
                    keys=self.keys,
                    now=NOW,
                )
            self.assertEqual(rejected.exception.status, 400)
            session.commit()
            left = session.scalar(select(func.count()).select_from(Switch).where(Switch.ip_address == IP_B))
        self.assertEqual(left, 0)

    def test_port_role_and_soft_delete(self):
        with Session(self.engine) as session:
            switch = create_switch(
                session,
                operator=USER,
                name="接入交换机",
                ip_address=IP_A,
                vendor="huawei",
                model="S5735",
                community=None,
                ssh_username=None,
                ssh_password=None,
                keys=self.keys,
                now=NOW,
            )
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
            audit = session.scalars(select(AuditLog).where(AuditLog.action == "whitelist.create")).one()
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
            first = create_switch(
                session, operator=USER, name="甲", ip_address=IP_A, vendor="huawei", model=None,
                community=None, ssh_username=None, ssh_password=None, keys=self.keys, now=NOW,
            )
            second = create_switch(
                session, operator=USER, name="乙", ip_address=IP_B, vendor="huawei", model=None,
                community=None, ssh_username=None, ssh_password=None, keys=self.keys, now=NOW,
            )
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
        self.assertEqual(ids, {second["id"]})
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
            audit = session.scalars(select(AuditLog).where(AuditLog.action == "replica.confirm")).one()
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
            audit = session.scalars(select(AuditLog).where(AuditLog.action == "change_password")).one()
        self.assertEqual(audit.username, USER)
        self.assertNotIn("next-secret", audit.detail or "")

    def test_ui_lists_hide_secrets(self):
        with Session(self.engine) as session:
            create_switch(
                session, operator=USER, name="界面交换机", ip_address=IP_D, vendor="huawei", model="S5735",
                community="hidden-community", ssh_username=None, ssh_password=None, keys=self.keys, now=NOW,
            )
            data = create_manual_whitelist(
                session, operator=USER, body={"mac_address": "AA-BB-CC-81-00-02", "device_name": "前台机"}, now=NOW,
            )
            session.commit()
        self.assertEqual(data["mac_address"], MAC2)
        with Session(self.engine) as session:
            listed = list_switches(session)
            row = next(item for item in listed if item["ip_address"] == IP_D)
            self.assertNotIn("snmp_community_encrypted", row)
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


if __name__ == "__main__":
    unittest.main()
