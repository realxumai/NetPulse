"""预检的达梦往返：护栏、`load_context` 的装载、`persist` 的三列、审计行。

**连不上就跳过**，不打印口令。用 `203.0.113.x`（TEST-NET-3）当本组的
交换机地址，**不碰真机行的 IP 段**——共享开发库里那些是真设备。

**不连设备**：本组只测库内往返，设备读取由 `test_precheck_service.py`
的假 reader 覆盖。
"""

import os
import unittest
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401 - 注册 dm 方言
from netpulse.errors import ApiError
from netpulse.models import AuditLog, Switch, SwitchPort
from netpulse.precheck_service import (
    load_context,
    persist,
    write_audit,
)

NOW = datetime(2026, 10, 20, 18, 30, 0)
IP = "203.0.113.71"
IP2 = "203.0.113.72"
IP3 = "203.0.113.73"
OPERATOR = "precheck-tester"


def _password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    path = Path(r"D:\test\NetPulse\dm8\netpulse.pwd")
    return path.read_text(encoding="utf-8").strip()


class PrecheckDmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.engine = make_engine(_password())
            with cls.engine.connect() as conn:
                conn.execute(text("SELECT USER FROM DUAL"))
                conn.commit()
        except Exception as exc:  # noqa: BLE001 - 连不上就跳过
            raise unittest.SkipTest(exc.__class__.__name__) from None
        cls.keys = load_keys(Fernet.generate_key().decode("ascii"))

    def setUp(self):
        self._wipe()

    def tearDown(self):
        self._wipe()

    def _wipe(self):
        with Session(self.engine) as session:
            ids = list(session.scalars(
                select(Switch.id).where(Switch.ip_address.in_([IP, IP2, IP3]))))
            if ids:
                session.query(SwitchPort).filter(
                    SwitchPort.switch_id.in_(ids)).delete(synchronize_session=False)
                session.query(Switch).filter(
                    Switch.id.in_(ids)).delete(synchronize_session=False)
            session.query(AuditLog).filter(
                AuditLog.username == OPERATOR).delete(synchronize_session=False)
            session.commit()

    def _switch(self, session, ip=IP, *, vendor="huawei", active=True):
        row = Switch(name=f"预检测试 {ip}", ip_address=ip, vendor=vendor,
                     is_active=active, snmp_version="v2c")
        session.add(row)
        session.flush()
        return row

    def _port(self, session, switch_id, ifindex=9, *, role="user",
              link_type="access", voice_vlan=None):
        row = SwitchPort(
            switch_id=switch_id, port_ifindex=ifindex,
            port_name=f"GE0/0/{ifindex}", role=role,
            link_type=link_type, voice_vlan=voice_vlan,
            admin_status="up", oper_status="up",
            mac_count=0, suspect_cascade=False, mac_count_threshold=5,
        )
        session.add(row)
        session.flush()
        return row

    def test_guard_rejects_a_non_user_port(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            self._port(session, switch.id, role="uplink")
            session.commit()
            with self.assertRaises(ApiError) as caught:
                load_context(session, switch.id, 9, 177, keys=self.keys)
            self.assertEqual(caught.exception.status, 400)
            self.assertEqual(caught.exception.message, "role_not_user")

    def test_guard_rejects_a_trunk_port(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            self._port(session, switch.id, link_type="trunk")
            session.commit()
            with self.assertRaises(ApiError) as caught:
                load_context(session, switch.id, 9, 177, keys=self.keys)
            self.assertEqual(caught.exception.status, 400)
            self.assertEqual(caught.exception.message, "port_not_access")

    def test_guard_rejects_a_voice_vlan_port(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            self._port(session, switch.id, voice_vlan=200)
            session.commit()
            with self.assertRaises(ApiError) as caught:
                load_context(session, switch.id, 9, 177, keys=self.keys)
            self.assertEqual(caught.exception.status, 400)
            self.assertEqual(caught.exception.message, "voice_vlan_present")

    def test_guard_rejects_a_missing_port_and_switch(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            with self.assertRaises(ApiError) as caught:
                load_context(session, switch.id, 9, 177, keys=self.keys)
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(caught.exception.message, "port")
            with self.assertRaises(ApiError) as caught:
                load_context(session, 999999, 9, 177, keys=self.keys)
            self.assertEqual(caught.exception.status, 404)

    def test_guard_rejects_a_non_huawei_or_stopped_switch(self):
        with Session(self.engine) as session:
            other = self._switch(session, IP2, vendor="cisco")
            session.commit()
            with self.assertRaises(ApiError) as caught:
                load_context(session, other.id, 9, 177, keys=self.keys)
            self.assertEqual(caught.exception.status, 404)
            stopped = self._switch(session, IP3, active=False)
            session.commit()
            with self.assertRaises(ApiError) as caught:
                load_context(session, stopped.id, 9, 177, keys=self.keys)
            self.assertEqual(caught.exception.status, 404)

    def test_guard_rejects_an_out_of_range_vlan(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            self._port(session, switch.id)
            session.commit()
            for vlan in (0, 4095, "177"):
                with self.assertRaises(ApiError) as caught:
                    load_context(session, switch.id, 9, vlan, keys=self.keys)
                self.assertEqual(caught.exception.status, 400)

    def test_persist_writes_the_three_columns_and_audit(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            port = self._port(session, switch.id)
            session.commit()
            persist(session, port, {"status": "pass", "reason": "egress_all_pass"},
                    vlan_id=177, now=NOW)
            write_audit(session, operator=OPERATOR, switch_id=switch.id,
                        port_ifindex=9, result={"status": "pass",
                                                "reason": "egress_all_pass",
                                                "vlan_id": 177}, now=NOW)
            session.commit()
            row = session.scalars(select(SwitchPort).where(
                SwitchPort.switch_id == switch.id)).one()
            self.assertEqual(row.precheck_status, "pass")
            self.assertEqual(row.isolate_vlan_id, 177)
            self.assertIsNotNone(row.precheck_time)
            audit = session.scalars(select(AuditLog).where(
                AuditLog.username == OPERATOR)).one()
            self.assertEqual(audit.action, "port.precheck")
            self.assertIn("177", audit.detail)


if __name__ == "__main__":
    unittest.main()
