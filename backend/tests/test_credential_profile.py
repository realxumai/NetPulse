"""§30.28 D3：单条凭证档案直查 + 单 id 引用计数（非连库，sqlite 内存库）。

清单 D3：`GET /api/v1/credential-profiles/{id}` 原来遍历 `list_credential_profiles()`
全表 + `_reference_counts()` 两次全表 `GROUP BY`，只为匹配一个 id。

修法：`get_credential_profile()` 用 `session.get` 直查 + `_reference_count()` 两条
`COUNT ... WHERE 引用列 = pid`。本文件钉住「单条与列表对同一 id 输出全等」以及
「单 id 引用数正确」。
"""

import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.models import Base, CredentialProfile, Switch
from netpulse.services import (
    _reference_count,
    get_credential_profile,
    list_credential_profiles,
)

NOW = datetime(2026, 11, 11, 0, 0, tzinfo=timezone.utc)


class CredentialProfileDirectLookupTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)

    def _seed(self):
        with Session(self.engine) as session:
            snmp = CredentialProfile(name="snmp-a", kind="snmp", vendor="huawei",
                                     enabled=True, revision=1,
                                     created_at=NOW, updated_at=NOW)
            ssh = CredentialProfile(name="ssh-b", kind="ssh", vendor="huawei",
                                    enabled=True, revision=1,
                                    created_at=NOW, updated_at=NOW)
            session.add_all([snmp, ssh])
            session.flush()
            # 两台交换机引用 snmp-a，一台引用 ssh-b
            session.add_all([
                Switch(name="s1", ip_address="10.0.0.1", vendor="huawei",
                       is_active=True, snmp_profile_id=snmp.id, ssh_profile_id=ssh.id),
                Switch(name="s2", ip_address="10.0.0.2", vendor="huawei",
                       is_active=True, snmp_profile_id=snmp.id),
                Switch(name="s3", ip_address="10.0.0.3", vendor="huawei",
                       is_active=True),
            ])
            session.commit()
            return snmp.id, ssh.id

    def test_direct_lookup_matches_list_entry(self):
        """单条直查与列表接口对同一 id 输出**全等**。"""
        snmp_id, _ = self._seed()
        with Session(self.engine) as session:
            direct = get_credential_profile(session, snmp_id)
            listed = next(item for item in list_credential_profiles(session)
                          if item["id"] == snmp_id)
        self.assertIsNotNone(direct)
        self.assertEqual(direct, listed)

    def test_reference_count_is_per_profile(self):
        """单 id 引用计数：snmp-a 被 2 台引用、ssh-b 被 1 台引用。"""
        snmp_id, ssh_id = self._seed()
        with Session(self.engine) as session:
            self.assertEqual(_reference_count(session, snmp_id), 2)
            self.assertEqual(_reference_count(session, ssh_id), 1)
            self.assertEqual(_reference_count(session, 999999), 0)

    def test_missing_profile_returns_none(self):
        self._seed()
        with Session(self.engine) as session:
            self.assertIsNone(get_credential_profile(session, 999999))


if __name__ == "__main__":
    unittest.main()
