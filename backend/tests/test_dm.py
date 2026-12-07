"""达梦往返。连不上就跳过；**在线采集正在写同一个库时也跳过**（水位线删除会连带删掉
真机轮次的 `task_runs` 行，判据与事故见 `tests/dm_batch_guard.py`）。不打印口令。"""

import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from netpulse.auth import (
    ALLOWED_SCOPES,
    epoch,
    hash_password,
    login,
    parse_scopes,
    principal_from_token,
    require_scope,
    token_hash,
    user_from_session,
    verify_hmac,
)
from netpulse.barrier import RoundGate
from netpulse.block_records import list_block_records
from netpulse.collect_round import run_round, start_round
from netpulse.collect_health import reset_interval_cache as collect_reset_interval_cache
from netpulse.collect_shell import apply_collect_clock, probe_enabled, snmp_enabled
from netpulse.collect_store import (
    bind_sightings,
    collect_targets,
    count_non_global_bindings,
    effective_authorized_macs,
    ledger_for_switch,
    load_inputs,
    load_ports,
    persist_round,
    persist_switch,
)
from netpulse.crypto import decrypt, load_keys
from netpulse.db import iso, make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401
from netpulse.enforce_plan import is_access_port
from netpulse.enforce_service import (
    drift_announced,
    load_block_effect,
    load_open_blocks,
    merge_block_record,
)
from netpulse.errors import ApiError
from netpulse.fingerprint import request_fingerprint
from netpulse.models import (
    AlertChannel,
    ApiClient,
    ApiIdempotency,
    ApiToken,
    AuditLog,
    BlockPolicy,
    BlockRecord,
    CredentialProfile,
    DeviceLedger,
    DeviceLocationHistory,
    DetectionEvent,
    PortConfigSnapshot,
    Switch,
    SwitchDeleted,
    SwitchPort,
    SwitchStatusHistoryModel,
    SwitchStatusModel,
    TaskRun,
    User,
    Whitelist,
)
from netpulse.policies import create_policy, enabled_policies, update_policy
from netpulse.collect_urge import urge
from netpulse.release_service import run_release
from netpulse.task_runs import _duration, recent_runs, record_round
from netpulse.services import (
    batch_probe_switches,
    set_collect_pause,
    batch_register_switches,
    change_own_password,
    confirm_replicas,
    create_credential_profile,
    create_api_client,
    create_manual_whitelist,
    create_switch,
    create_whitelist,
    deactivate_credential_profile,
    deactivate_switch,
    device_view,
    huawei_ids,
    issue_api_token,
    list_api_clients,
    list_credential_profiles,
    list_events,
    list_ports,
    list_switches,
    list_whitelists,
    mark_access_ports_user,
    probe_mac_source,
    probe_switch_status,
    rebind_switch_credentials,
    resolve_profile,
    set_manual_whitelist_status,
    set_port_role,
    set_whitelist_status,
    update_credential_profile,
    update_manual_whitelist,
)
from netpulse.services import switch_public
from netpulse.status_probe import GateResult
from netpulse.status_store import (
    record_round as status_record_round,
    record_sample,
    record_unconfigured,
)
from netpulse.stores import FileReplicaStore, MemoryNonce
from netpulse.settlement import (
    LedgerRow,
    PortState,
    Sighting,
    settle_switch,
)
from netpulse.sign import sign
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
# 2-4 建的调用方一律带这个前缀，_wipe 按前缀清 Token 与审计。**不要复用 CLIENT**：
# 它被白名单/幂等的用例按 `client_name` 精确查找。
API_PREFIX = "test-api-"
USER = "test-phase1-user"
# 本文件建的策略名一律带这个前缀，_wipe 按前缀清理（共享开发库）。
POLICY_PREFIX = "测试策略-"
# 告警通道同理：这张表没有归属交换机的外键，只能按名字前缀清。
CHANNEL_PREFIX = "测试通道-"
SNMP_PROFILE = "SNMP-默认"
SSH_PROFILE = "SSH-设备账号"
# 一把**与夹具不同**的密钥：告警通道的「密文解不开」用例要它——
# 换了 `master.key` 之后那条通道必须标 `config_error`，而不是让整张列表 500。
OTHER_KEYS = load_keys(Fernet.generate_key().decode("ascii"))
COMMUNITY = "public-secret"
SSH_SECRET = "ssh-secret-1"


def _password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    # 仓库根 = 本测试文件所在的 repo（backend/tests 往上两级），不写死盘符。
    path = Path(__file__).resolve().parents[2] / "dm8" / "netpulse.pwd"
    return path.read_text(encoding="utf-8").strip()


class DmFixture:
    """达梦往返的夹具。只放数据准备与清理，不含任何测试方法。

    单独拆出来是因为 MacSourceDmTests 需要同一套夹具，而继承 unittest.TestCase
    会把父类里的测试一起重跑一遍。
    """

    @staticmethod
    def _latest_write_age_sec(engine) -> int | None:
        """库里最近一行 `task_runs` 距今多少秒；**一行都没有时返回 `None`**。

        判据用 `task_runs` 而不是进程状态：它同时覆盖「beat 在投」「worker 在写」
        与「维护班车在跑」三种活着的形态，而 `systemctl is-active` 只证明进程在。
        """
        with Session(engine) as session:
            latest = session.execute(
                text("SELECT MAX(started_at) FROM task_runs")).scalar()
        if latest is None:
            return None
        # 列里没有时区，存的值是 **naive UTC**（写入方一律用 `datetime.now(timezone.utc)`，
        # 达梦 TIMESTAMP 丢掉 tz）。按本地时区减会得到 8 小时的假年龄 → 恒判「静止」。
        moment = latest if latest.tzinfo is None else latest.astimezone(timezone.utc).replace(tzinfo=None)
        return max(0, int((datetime.now(timezone.utc).replace(tzinfo=None) - moment).total_seconds()))

    @classmethod
    def setUpClass(cls):
        try:
            cls.engine = make_engine(_password())
            with cls.engine.connect() as conn:
                conn.execute(text("SELECT USER FROM DUAL"))
                conn.commit()
        except Exception as exc:
            raise unittest.SkipTest(exc.__class__.__name__) from None
        # **★ 在线采集正在写同一个库时，本套件一律 SKIP**（判据与事故见
        # `tests/dm_batch_guard.py`：2026-11-04 有人用 `unittest discover` 把本文件
        # 卷进全量运行，水位线删除连带删掉约 55 行真机轮次）。
        # 「少跑 176 条并显式 SKIP」比「全绿但删了真数据」是好得多的结果，
        # 而且本仓库的三态口径里 **SKIP 不算通过**，糊弄不过去。
        import dm_batch_guard as guard

        age = cls._latest_write_age_sec(cls.engine)
        allowed, reason = guard.batch_write_allowed(
            age, os.environ.get(guard.OVERRIDE_ENV))
        if not allowed:
            raise unittest.SkipTest(guard.skip_reason(age or 0))
        cls.raw_key = Fernet.generate_key()
        cls.keys = load_keys(cls.raw_key.decode("ascii"))

    def setUp(self):
        # 单元测试**绝不允许真的去连设备**。SNMP_PROBE_ENABLED 默认开，
        # 不在这里压住的话，MacSourceDmTests 里的探测用例会真的发 SNMP 请求，
        # 测试耗时会从 2 秒涨到一分多钟，而且结果取决于开发机上有没有到设备的路由。
        # 需要跑真实探测的用例自己用 _probe_enabled 上下文临时打开。
        self._probe_was = os.environ.get("SNMP_PROBE_ENABLED")
        os.environ["SNMP_PROBE_ENABLED"] = "0"
        # 同一类危险的第二条：`LOAD_POLL_ENABLED` 自 2026-10-29 拍板后**默认开**，
        # 而本夹具的交换机 IP 是 10.255.8.x（不可路由）。让它开着，
        # `probe_switch_status` / 采集轮就会对测试设备发两次 bulk walk，
        # 耗时取决于本机到那个网段有没有路由——所以在这里一起压成 0。
        self._load_was = os.environ.get("LOAD_POLL_ENABLED")
        os.environ["LOAD_POLL_ENABLED"] = "0"
        # ★ 停摆阈值现在读实测轮长（`2 × max(P, 间隔)`，2026-11-03）。共享开发库里
        # `task_runs` 有真机轮次（一轮 400~630 秒），不钉住的话同一句断言在
        # 「刚跑过一轮」与「刚重启过 worker」两种时刻会得到不同阈值——**用例的阈值
        # 必须由用例自己决定**。这里统一钉成「读不到实测 → 退回 2×P」，
        # 实测那一路由 `tests/test_stale_threshold.py`（内存 SQLite）负责。
        patcher = mock.patch("netpulse.collect_health._valid_round_lengths",
                             return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        collect_reset_interval_cache()
        self._wipe()
        # 共享开发库里的 task_runs 可能是真机轮次留下的。**只清本用例之后新增的行**，
        # 否则一次 discover 会连真历史一起删掉。见 2026-10-20 的 161 端口事故。
        # ⚠ 反过来也有坑：别的进程在 setUp 之后、tearDown 之前写入的行会被当成
        # 「本用例新增」删掉——2026-10-20 就误删过一轮真机手工轮。**不要在真机轮次
        # 运行时跑测试**，单用户开发库上这个水位线够用，并发时不够。
        with Session(self.engine) as session:
            self._task_run_watermark = int(session.scalar(select(func.max(TaskRun.id))) or 0)

    def tearDown(self):
        self._wipe()
        # 用例期间写进缓存的那份（被钉成「读不到实测」）不许留给下一个用例。
        collect_reset_interval_cache()
        if self._probe_was is None:
            os.environ.pop("SNMP_PROBE_ENABLED", None)
        else:
            os.environ["SNMP_PROBE_ENABLED"] = self._probe_was
        if self._load_was is None:
            os.environ.pop("LOAD_POLL_ENABLED", None)
        else:
            os.environ["LOAD_POLL_ENABLED"] = self._load_was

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
            # 2-4 建的调用方按前缀清；审计里的 `client_name` 也按前缀清（外部写接口拿它当 operator）。
            api_ids = list(session.scalars(
                select(ApiClient.id).where(ApiClient.client_name.like(f"{API_PREFIX}%"))))
            if api_ids:
                session.query(ApiIdempotency).filter(ApiIdempotency.client_id.in_(api_ids)).delete(synchronize_session=False)
                session.query(ApiToken).filter(ApiToken.client_id.in_(api_ids)).delete(synchronize_session=False)
                session.query(ApiClient).filter(ApiClient.id.in_(api_ids)).delete(synchronize_session=False)
                session.query(AuditLog).filter(AuditLog.username.like(f"{API_PREFIX}%")).delete(synchronize_session=False)
            # 台账先按 MAC 删，再按归属交换机删。交换机没了以后 current_switch_id 会被置空，
            # 只按 switch_id 删会漏掉上一轮失败留下的行。
            session.query(DeviceLedger).filter(DeviceLedger.mac_address.in_(COLLECT_MACS)).delete(synchronize_session=False)
            # 落库写的告警行也归本测试清。shared 开发库里还有别人的行，
            # 所以只按**本测试用的 MAC** 删，不按时间窗。
            session.query(DetectionEvent).filter(DetectionEvent.mac_address.in_(COLLECT_MACS)).delete(synchronize_session=False)
            # 位置历史同理（2026-10-26 补）：这张表以前**从没被清过**，同一个 MAC
            # 在 `discover` 连跑两遍就会攒出两倍的历史行——「清空位置留了几行历史」
            # 这类断言会变成一个与病因无关的假失败。
            session.query(DeviceLocationHistory).filter(
                DeviceLocationHistory.mac_address.in_(COLLECT_MACS)).delete(synchronize_session=False)
            switch_ids = list(session.scalars(select(Switch.id).where(Switch.ip_address.in_(IP_RANGE))))
            if switch_ids:
                # 3-2 的落库判据会写快照 / 阻断记录 / 漂移事件。**按本测试的交换机清**，
                # 不按时间窗——共享开发库里的真机行不能动。
                session.query(PortConfigSnapshot).filter(
                    PortConfigSnapshot.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(BlockRecord).filter(
                    BlockRecord.switch_id.in_(switch_ids)).delete(synchronize_session=False)
                session.query(DetectionEvent).filter(
                    DetectionEvent.switch_id.in_(switch_ids)).delete(synchronize_session=False)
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
            # 本文件建过的策略都带这个前缀。共享开发库里的策略不会被误删。
            session.query(BlockPolicy).filter(BlockPolicy.name.like(f"{POLICY_PREFIX}%")).delete(synchronize_session=False)
            # 告警通道没有交换机外键，只能按名字前缀清（V7 §二十七）。
            session.query(AlertChannel).filter(
                AlertChannel.name.like(f"{CHANNEL_PREFIX}%")).delete(synchronize_session=False)
            # task_runs 只删本用例新增的行（水位线在 setUp 里取），真机历史不动。
            watermark = getattr(self, "_task_run_watermark", None)
            if watermark is not None:
                session.query(TaskRun).filter(TaskRun.id > watermark).delete(synchronize_session=False)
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

    def test_port_role_does_not_overwrite_a_collected_name(self):
        """**登记端口只改角色，不改名字**（2026-10-21，§5.6 第 2 条「端口名自检」）。

        `switch_ports.port_name` 的真相是 SNMP `ifName`，由采集轮询回写。
        人工填的名字覆盖它，正是 2815 那次 `interface GE0/0/18` 报
        `Error: Wrong parameter` 的成因——名字一错，**快照、下发、解除整条链
        在那台上一条命令都发不出去**，而且 407 那台反而要短名，「填成全名」也修不好。
        """
        with Session(self.engine) as session:
            switch = self._switch(session, model="S5735")
            created = set_port_role(
                session, operator=USER, switch_id=switch["id"],
                port_ifindex=9, port_name="GE0/0/9", role="unknown", now=NOW,
            )
            self.assertTrue(created["port_name_changed"], "新建行应当写入名字")
            self.assertEqual(created["port_name"], "GE0/0/9")

            updated = set_port_role(
                session, operator=USER, switch_id=switch["id"],
                port_ifindex=9, port_name="GigabitEthernet0/0/9", role="user", now=NOW,
            )
            self.assertFalse(updated["port_name_changed"])
            self.assertEqual(updated["port_name"], "GE0/0/9", "名字被人工覆盖了")
            self.assertEqual(updated["role"], "user", "角色必须照常更新")
            session.commit()
        with Session(self.engine) as session:
            row = session.scalars(
                select(SwitchPort).where(
                    SwitchPort.switch_id == switch["id"],
                    SwitchPort.port_ifindex == 9)).one()
            self.assertEqual(row.port_name, "GE0/0/9")
            self.assertEqual(row.role, "user")
            details = [item.detail for item in self._audits(session, "port.role")]
            self.assertTrue(any("port_name_changed" in (text or "") for text in details))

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
            before = len(list_events(session))
            changed = set_manual_whitelist_status(session, operator=USER, mac=MAC2, status="disabled", now=NOW)
            session.commit()
            self.assertEqual(changed["status"], "disabled")
            # 断言「停用一条手工白名单不产生检测事件」，而不是「整张事件表为空」。
            # 后者把「跑这条用例时库恰好是空的」当成了规则：开发库被 2026-10-19 的真机轮
            # 写入 2737 条事件，这条用例于是必红；而它本来要防的回归（事件多写一条）
            # 用「绝对为空」也看不出来——只要库不是空的，两种结果都是红的。
            self.assertEqual(len(list_events(session)), before)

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


class WhitelistAttrDmTests(DmFixture, unittest.TestCase):
    """白名单资产属性（主机名 / 型号 / 位置 / 资产编码 / 备注）与位置派生。

    2026-10-26 加。要守住的四件事：
      ① 新字段能存能取，且**空白归一成 NULL**（空串与 NULL 是两个意思）；
      ② PATCH 只改请求里出现的键，别把没提交的字段清掉；
      ③ `mac_address` / `status` / `bind_type` 这类键一律 `400`，**不静默忽略**；
      ④ 「最近一次所在交换机 IP / 端口」来自台账，**白名单上不存副本**。
    """

    def _create(self, session, mac=MAC, **attrs):
        body = {"mac_address": mac}
        body.update(attrs)
        return create_manual_whitelist(session, operator=USER, body=body, now=NOW)

    def test_asset_attrs_roundtrip_and_blank_becomes_null(self):
        with Session(self.engine) as session:
            self._create(
                session,
                mac=MAC,
                hostname="FIN-PC-003",
                device_name="研发笔记本",
                device_model="ThinkPad T14",
                location="3F 东区 305 工位",
                asset_code="ZC-2026-0001",
                remark="临时借用",
                owner="   ",
            )
            session.commit()
        with Session(self.engine) as session:
            stored = session.scalars(select(Whitelist).where(Whitelist.mac_address == MAC)).one()
            self.assertEqual(stored.hostname, "FIN-PC-003")
            self.assertEqual(stored.device_model, "ThinkPad T14")
            self.assertEqual(stored.location, "3F 东区 305 工位")
            self.assertEqual(stored.asset_code, "ZC-2026-0001")
            self.assertEqual(stored.remark, "临时借用")
            # 只有空格 = 没填，记 NULL；空串与 NULL 混用会让「确认了没有」分不出来
            self.assertIsNone(stored.owner)
            row = [item for item in list_whitelists(session) if item["mac_address"] == MAC][0]
            self.assertEqual(row["hostname"], "FIN-PC-003")
            self.assertEqual(row["device_model"], "ThinkPad T14")
            self.assertEqual(row["asset_code"], "ZC-2026-0001")

    def test_hostname_and_device_name_do_not_overwrite_each_other(self):
        """主机名与设备名是两件事，谁也不许盖掉谁。

        `hostname` 是机器自报的名字（`FIN-PC-003`），`device_name` 是运维起的
        名字（「三楼财务打印机」）。两个都可能是空的、也都可以只知其一，
        合并成一列会让「设备自己叫什么」和「我们管它叫什么」互相覆盖。

        这条同时守一个更细的点：**PATCH 的字段遍历是按 `WHITELIST_ATTR_FIELDS`
        逐键做的**，`hostname` 加进那个元组之后，没提交它的请求不该把它清掉。
        """
        with Session(self.engine) as session:
            self._create(session, mac=MAC, hostname="FIN-PC-003", device_name="三楼财务打印机")
            session.commit()
        with Session(self.engine) as session:
            update_manual_whitelist(
                session, operator=USER, mac=MAC, body={"device_name": "四楼财务打印机"}, now=LATER
            )
            session.commit()
        with Session(self.engine) as session:
            stored = session.scalars(select(Whitelist).where(Whitelist.mac_address == MAC)).one()
            self.assertEqual(stored.device_name, "四楼财务打印机")
            self.assertEqual(stored.hostname, "FIN-PC-003", "改设备名不该把主机名清掉")

    def test_patch_only_touches_submitted_keys(self):
        with Session(self.engine) as session:
            self._create(session, mac=MAC, device_name="研发笔记本", device_model="旧型号", remark="原备注")
            session.commit()
        with Session(self.engine) as session:
            # 只提交 asset_code：其余一个都不许动
            update_manual_whitelist(
                session, operator=USER, mac=MAC, body={"asset_code": "ZC-9"}, now=LATER
            )
            session.commit()
        with Session(self.engine) as session:
            stored = session.scalars(select(Whitelist).where(Whitelist.mac_address == MAC)).one()
            self.assertEqual(stored.asset_code, "ZC-9")
            self.assertEqual(stored.device_name, "研发笔记本")
            self.assertEqual(stored.device_model, "旧型号")
            self.assertEqual(stored.remark, "原备注")
            audits = self._audits(session, "whitelist.update")
            self.assertEqual(len(audits), 1)
            detail = json.loads(audits[0].detail)
            self.assertEqual(list(detail["changed"]), ["asset_code"])
            self.assertEqual(detail["changed"]["asset_code"], {"from": None, "to": "ZC-9"})

    def test_patch_without_real_change_writes_no_audit(self):
        """反复保存同一个表单不该在审计里堆空改动。"""
        with Session(self.engine) as session:
            self._create(session, mac=MAC, device_model="ThinkPad T14")
            session.commit()
        with Session(self.engine) as session:
            update_manual_whitelist(
                session, operator=USER, mac=MAC, body={"device_model": "ThinkPad T14"}, now=LATER
            )
            session.commit()
        with Session(self.engine) as session:
            self.assertEqual(self._audits(session, "whitelist.update"), [])

    def test_patch_rejects_identity_and_status_keys(self):
        """改 MAC = 换设备；改状态走专门入口；位置是只读。

        静默忽略比报错更糟：调用方会以为改成功了。
        """
        with Session(self.engine) as session:
            self._create(session, mac=MAC, device_model="旧型号")
            session.commit()
        for body, expected in (
            ({"mac_address": MAC2}, "mac_address"),
            ({"status": "disabled"}, "status"),
            ({"bind_type": "port"}, "bind_type"),
            ({"bindings": [{"switch_id": 1, "port_ifindex": 1}]}, "bindings"),
            ({"last_switch_ip": "10.0.0.1"}, "last_switch_ip"),
        ):
            with Session(self.engine) as session:
                with self.assertRaises(ApiError) as caught:
                    update_manual_whitelist(session, operator=USER, mac=MAC, body=body, now=LATER)
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.message, expected)

    def test_patch_rejects_over_length_field(self):
        with Session(self.engine) as session:
            self._create(session, mac=MAC)
            session.commit()
        with Session(self.engine) as session:
            with self.assertRaises(ApiError) as caught:
                update_manual_whitelist(
                    session, operator=USER, mac=MAC, body={"remark": "x" * 201}, now=LATER
                )
            self.assertEqual(caught.exception.message, "remark")

        # 主机名单独卡一次：100 字符上限是新加的，`CHAR_CAP` 漏了这个键的话
        # 超长值会一路写到库里，直到达梦按字节截断（或直接报错）才暴露。
        with Session(self.engine) as session:
            with self.assertRaises(ApiError) as caught:
                update_manual_whitelist(
                    session, operator=USER, mac=MAC, body={"hostname": "h" * 101}, now=LATER
                )
            self.assertEqual(caught.exception.message, "hostname")

    def test_list_derives_position_from_ledger(self):
        """位置两项来自 `device_ledger`，白名单上没有这一列。

        台账没有行 / 从没定位成功（`current_switch_id` 为空）时必须是 `None`，
        **不能拿白名单自己的字段编一个位置出来**。
        """
        with Session(self.engine) as session:
            switch = self._switch(session, ip=IP_A)
            self._create(session, mac=MAC, device_model="ThinkPad T14")
            self._create(session, mac=MAC2)
            session.add(
                DeviceLedger(
                    mac_address=MAC,
                    current_switch_id=switch["id"],
                    current_port_ifindex=9,
                    current_port_name="GE0/0/9",
                    status="online",
                )
            )
            # MAC2 只出现在多个口上、定不下来（mac_flap 那类）：有台账行但没位置
            session.add(DeviceLedger(mac_address=MAC2, current_switch_id=None, status="online"))
            session.commit()
        with Session(self.engine) as session:
            rows = {item["mac_address"]: item for item in list_whitelists(session)}
            self.assertEqual(rows[MAC]["last_switch_ip"], IP_A)
            self.assertEqual(rows[MAC]["last_switch_port"], "GE0/0/9")
            self.assertIsNone(rows[MAC2]["last_switch_ip"])
            self.assertIsNone(rows[MAC2]["last_switch_port"])

    def test_list_carries_ledger_last_seen(self):
        """「最后看到」取 `device_ledger.last_seen`，与位置同源、不做二次加工。

        三种状态要分得开：
          - 有台账行且采集看到过 → 原样给出该时刻（前端按本地时区渲染）；
          - 有台账行但从没看到（`last_seen` 为空）→ `None`，界面显示 `—`；
          - 没有台账行 → 也是 `None`。
        **不能退回到 `created_at` / 配置备份时刻**：那会把「登记时间」或
        「读配置的时间」画成「最后一次发现它工作」，看着像有数据。
        """
        seen = datetime(2026, 12, 2, 3, 10, 0)
        with Session(self.engine) as session:
            self._create(session, mac=MAC)
            self._create(session, mac=MAC2)
            session.add(DeviceLedger(mac_address=MAC, status="online", last_seen=seen))
            session.add(DeviceLedger(mac_address=MAC2, status="offline", last_seen=None))
            session.commit()
        with Session(self.engine) as session:
            rows = {item["mac_address"]: item for item in list_whitelists(session)}
            self.assertEqual(rows[MAC]["last_seen"], "2026-12-02T03:10:00Z")
            self.assertIsNone(rows[MAC2]["last_seen"])

    def test_list_derives_terminal_ip_from_ledger(self):
        """终端 IP 与位置同源：都取 `device_ledger`，白名单上不存副本。

        三种状态必须分得开，别混成一个「空」：
          - 没台账行 → `ip_address` 是 `None`（白名单存在、这台终端还没被采集到）；
          - 有 IP → 值 + `ip_source` + `ip_observed_at` 一起给出，前端靠后两个
            判断这个地址该不该信（`snmp` 同台 ARP 最硬，`l3_reverse` 是跨交换机
            反查来的，地址可能已经漂给别人）；
          - 有台账行但从没观测到 IP → `ip_address` 与 `ip_observed_at` 都是 `None`。
        """
        observed = datetime(2026, 10, 26, 9, 22, 31)
        with Session(self.engine) as session:
            self._create(session, mac=MAC)
            self._create(session, mac=MAC2)
            session.add(
                DeviceLedger(
                    mac_address=MAC,
                    ip_address="192.127.241.37",
                    ip_source="l3_reverse",
                    ip_observed_at=observed,
                    status="online",
                )
            )
            # MAC2 有台账行，但这一轮没采到 IP
            session.add(DeviceLedger(mac_address=MAC2, current_port_name="GE0/0/7", status="online"))
            session.commit()
        with Session(self.engine) as session:
            rows = {item["mac_address"]: item for item in list_whitelists(session)}
            self.assertEqual(rows[MAC]["ip_address"], "192.127.241.37")
            self.assertEqual(rows[MAC]["ip_source"], "l3_reverse")
            self.assertEqual(rows[MAC]["ip_observed_at"], "2026-10-26T09:22:31Z")
            self.assertIsNone(rows[MAC2]["ip_address"])
            self.assertIsNone(rows[MAC2]["ip_observed_at"])

    def test_patch_rejects_ip_keys(self):
        """IP 是采集观测事实，人改不了——收进来就会出现与台账分叉的副本。"""
        with Session(self.engine) as session:
            self._create(session, mac=MAC)
            session.commit()
        for key, value in (
            ("ip_address", "10.0.0.9"),
            ("ip_source", "snmp"),
            ("ip_observed_at", "2026-10-26T00:00:00Z"),
        ):
            with Session(self.engine) as session:
                with self.assertRaises(ApiError) as caught:
                    update_manual_whitelist(
                        session, operator=USER, mac=MAC, body={key: value}, now=LATER
                    )
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.message, key)

    def test_list_is_newest_first_and_limit_cuts_from_the_tail(self):
        """列表按入库倒序（`id DESC`），`limit` 只截尾。

        前端把「筛选 / 排序 / 分页」都放在内存里做，靠的就是这一份稳定的
        初始顺序；`limit` 若从头截，最新加的白名单会「加完看不见」。

        断言**只看本用例插入的 MAC**：库里还有当天导入的真实白名单
        （293 条），拿全表当期望值的话，这个测试会随生产数据变化而红——
        2026-10-26 已经因为同样的事红过一次（见 `test_dm.py` 白名单授权用例）。
        """
        with Session(self.engine) as session:
            for mac in (MAC, MAC2, MAC3):
                self._create(session, mac=mac)
            session.commit()
        with Session(self.engine) as session:
            full = list_whitelists(session)
            mine = [row["mac_address"] for row in full if row["mac_address"].startswith("aa:bb:cc:81:00:")]
            self.assertEqual(mine, [MAC3, MAC2, MAC])
            # limit 取的是**开头**（最新）那一截，不是结尾
            self.assertEqual(list_whitelists(session, limit=2), full[:2])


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
                         "007 只加列不回填：回填要逐台开 SSH 读 display snmp-agent local-engineid"
                         "（SNMP 侧 snmpEngineID.0 华为不实现，GET 回 No Such Instance，见 V7 §7.6.9.7）")
        self.assertIn("SELECT COUNT(*)", engine_id, "脚本自带的核查 SELECT 要留着")

        link_type = self.read("008_link_type_no_default.sql")
        self.assertIn("MODIFY link_type", link_type)
        self.assertNotIn("UPDATE", link_type.upper(),
                         "008 只去掉默认值，不改已有行")
        self.assertNotIn("DELETE", link_type.upper())
        self.assertIn("DEFAULT NULL", link_type.upper())

        is_top = self.read("009_switch_is_top.sql")
        self.assertIn("ADD is_top", is_top)
        self.assertNotIn("UPDATE", is_top.upper())

        remote_port = self.read("010_lldp_remote_port_id.sql")
        self.assertIn("ADD remote_port_id", remote_port)
        self.assertNotIn("UPDATE", remote_port.upper())

        exempt = self.read("011_switch_admission_exempt.sql")
        self.assertIn("ADD admission_exempt", exempt)
        self.assertNotIn("UPDATE", exempt.upper())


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
    def test_load_inputs_carries_trunk_columns_into_port_state(self):
        """`load_inputs` 必须把 `link_type` / `allowed_vlans` 搬进 `PortState`。

        **回归用例（2026-10-28）**：`load_ports` 明明给出了 `trunk` 与放行位图，
        `load_inputs` 却只搬了 7 个字段，两列到 `PortState` 就成了 `None`，
        于是 `is_access_port` 把真 trunk 口判成 access ——
        **trunk 拒绝护栏自 2026-10-21 落地起在真实轮次里从未生效过**。
        此前测不出来，是因为既有用例直接构造 `PortState`，绕过了这条搬运。
        """
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            self._port(session, switch_id, 7, name="GE0/0/7")
            session.add_all([
                # 真 trunk：`link_type` 与放行位图都有
                SwitchPort(switch_id=switch_id, port_ifindex=8, port_name="GE0/0/8",
                           role="user", admin_status="up", oper_status="up",
                           mac_count=0, suspect_cascade=False, mac_count_threshold=5,
                           link_type="trunk", allowed_vlans="93 177 179"),
                # 只有放行位图、`link_type` 没采到：第二条 trunk 判据单独覆盖
                SwitchPort(switch_id=switch_id, port_ifindex=9, port_name="GE0/0/9",
                           role="user", admin_status="up", oper_status="up",
                           mac_count=0, suspect_cascade=False, mac_count_threshold=5,
                           link_type=None, allowed_vlans="321"),
            ])
            session.commit()

            ports = {(p.switch_id, p.port_ifindex): p
                     for p in load_inputs(session, [switch_id], now=NOW).ports}

            access = ports[(switch_id, 7)]
            self.assertIsNone(access.link_type, "默认 access 口的 link_type 不该被填值")
            self.assertTrue(is_access_port(access), "默认 access 口被误排除")

            trunk = ports[(switch_id, 8)]
            self.assertEqual(trunk.link_type, "trunk")
            self.assertEqual(trunk.allowed_vlans, "93 177 179")
            self.assertFalse(is_access_port(trunk), "真 trunk 口被判成 access")

            trunk_only_vlans = ports[(switch_id, 9)]
            self.assertEqual(trunk_only_vlans.allowed_vlans, "321")
            self.assertFalse(is_access_port(trunk_only_vlans),
                             "只有放行位图的 trunk 口被判成 access")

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
            # **不假设库里只有本测试插入的白名单**：共享开发库里有生产导入的真实白名单
            # （2026-10-26 起 `whitelists` 有 293 条 source=manual）。断言「等于 {MAC}」
            # 会被这些真实行打红——只断言「有效的那条在、过期/停用/非 global 的不在」。
            self.assertIn(MAC, authorized, "有效的全局白名单应被授权")
            self.assertNotIn(MAC2, authorized, "过期白名单不能授权")
            self.assertNotIn(MAC3, authorized, "停用白名单不能授权")
            self.assertNotIn(MAC4, authorized, "非 global 绑定不能进全局授权集合")
            self.assertGreaterEqual(count_non_global_bindings(session, now=NOW), 1,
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

    def test_a_trunk_port_does_not_take_the_location(self):
        """干道口 + 接入口同时看到 → **位置落在接入口**，且不判 `mac_flap`（2026-10-26，W3-4）。

        改之前：`Eth-Trunk1` 连端口行都没有，`role` 只能是 `unknown`，
        `settle` 把它当第二个「非上行口」→ `mac_flap` → **不定位、不准阻断**。
        现场这一条把 2895（汇聚）一条干道上的 218 个 MAC 全拖成了抖动。
        """
        with Session(self.engine) as session:
            access = self._switch(session, name="接入", ip=IP_A)
            core = self._switch(session, name="汇聚", ip=IP_B)
            access_id, core_id = int(access["id"]), int(core["id"])
            self._port(session, access_id, 7, name="GE0/0/7")
            # 干道行的 role 只能是 unknown（采集不写角色），靠名字排除
            self._port(session, core_id, 42, name="Eth-Trunk1", role="unknown")
            session.commit()

            def fetch(switch_id):
                if switch_id == access_id:
                    return [Sighting(access_id, 7, "GE0/0/7", "user", MAC)]
                return [Sighting(core_id, 42, "Eth-Trunk1", "unknown", MAC)]

            outcome, _ = self._round(session, RoundGate(), switch_ids={access_id, core_id},
                                     fetch=fetch)
            flap = [item for item in outcome.settled.events
                    if item["event_type"] == "mac_flap"]
            self.assertEqual(flap, [], "干道口不该产生 mac_flap")
            row = self._ledger(session, MAC)
            self.assertEqual(int(row.current_switch_id), access_id)
            self.assertEqual(int(row.current_port_ifindex), 7)

    def test_a_location_on_a_trunk_is_cleared_in_the_db(self):
        """旧位置指向干道 → **落库清空**（不能只清内存）。

        `persist_round` 原来把 `current_switch_id is None` 理解成「这轮不知道在哪，
        别动旧值」（`mac_flap` 的语义），所以清空根本落不了库——这里就是钉住这一条：
        清空要单独走 `location_cleared` 那一支，并且留一行 `unlocated` 位置历史。
        """
        with Session(self.engine) as session:
            core = self._switch(session, name="汇聚", ip=IP_B)
            core_id = int(core["id"])
            self._port(session, core_id, 42, name="Eth-Trunk1", role="unknown")
            session.add(DeviceLedger(mac_address=MAC, current_switch_id=core_id,
                                     current_port_ifindex=42, current_port_name=None,
                                     status="online", miss_rounds=0))
            session.commit()

            self._round(session, RoundGate(), table={core_id: []})
            row = self._ledger(session, MAC)
            self.assertIsNone(row.current_switch_id)
            self.assertIsNone(row.current_port_ifindex)
            history = session.scalars(
                select(DeviceLocationHistory)
                .where(DeviceLocationHistory.mac_address == MAC,
                       DeviceLocationHistory.change_type == "unlocated")).all()
            self.assertEqual(len(history), 1)
            self.assertEqual(int(history[0].switch_id), core_id)
            self.assertEqual(int(history[0].port_ifindex), 42)

    def test_aggregate_ports_get_a_row_without_a_role(self):
        """旁路列的接口表要为聚合口建行，**`role` 保持 `unknown`**（2026-10-26，W3-4）。

        建行是为了让名字存在——判定层才有办法按名字把干道排除出「终端位置」。
        **不能顺手把 `Eth-Trunk<N>` 写成 `uplink`**：干道也可能朝服务器区，
        「采集可以给出建议，但不能写 `role`」（V7 §5.2）是硬约束。
        """
        from netpulse.checks import IF_ADMIN_STATUS, IF_NAME, IF_OPER_STATUS
        from netpulse.collect_worker import apply_side_columns

        def column(base, rows):
            return {"oid_base": base, "completed": True, "stop_reason": "end_of_column",
                    "values": [{"oid": f"{base}.{index}", **value}
                               for index, value in rows]}

        blob = {
            "if_name": column(IF_NAME, [
                (42, {"text": "Eth-Trunk1", "text_encoding": "utf-8"}),
                (7, {"text": "GigabitEthernet0/0/1", "text_encoding": "utf-8"})]),
            "if_admin": column(IF_ADMIN_STATUS, [(42, {"int": 1}), (7, {"int": 1})]),
            "if_oper": column(IF_OPER_STATUS, [(42, {"int": 1}), (7, {"int": 1})]),
        }
        with Session(self.engine) as session:
            created = self._switch(session)
            switch_id = int(created["id"])
            report = apply_side_columns(session, switch_id, blob, now=NOW)
            session.commit()
            self.assertEqual(report["if_rows"], 2, "聚合口没进端口表")
            trunk = self._port_row(session, switch_id, 42)
            self.assertEqual(trunk.port_name, "Eth-Trunk1")
            self.assertEqual(trunk.role, "unknown")


class PolicyAndRoleDmTests(DmFixture, unittest.TestCase):
    """计划 2-5 / 2-6：策略动作原地更新、按交换机标角色。见 V7 §5.2.1。"""

    def _policy(self, session, *, name="测试策略-1", action="alert", switch_id=None):
        return create_policy(
            session,
            operator=USER,
            body={
                "name": name,
                "action": action,
                "scope_type": "switch",
                "switch_id": switch_id,
            },
            now=NOW,
        )

    def test_update_action_keeps_scope_key(self):
        """升级动作是「改这一条」，不是「停用再新建」——`scope_key` 与 `enabled` 都不许动。"""
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            created = self._policy(session, switch_id=switch["id"])
            session.commit()
            key = created["scope_key"]
            data = update_policy(
                session, created["id"], operator=USER,
                body={"action": "shutdown"}, now=NOW,
            )
            session.commit()
            self.assertEqual(data["action"], "shutdown")
            self.assertEqual(data["scope_key"], key)
            self.assertTrue(data["enabled"])
            row = session.get(BlockPolicy, created["id"])
            self.assertEqual(row.scope_key, key)
            audit = self._audits(session, "policy.update")[0]
            self.assertEqual(audit.target_id, str(created["id"]))
            detail = json.loads(audit.detail)
            self.assertEqual(detail["before"], {"action": "alert"})
            self.assertEqual(detail["after"], {"action": "shutdown"})
            self.assertFalse(detail["sends"])

    def test_create_isolate_vlan_defaults_and_validates(self):
        """2026-11-19 恢复 isolate（P3）：不填默认 3500，越界/非 isolate 带值都拒绝。"""
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            created = create_policy(
                session, operator=USER,
                body={"name": "隔离策略", "scope_type": "switch",
                      "switch_id": switch["id"], "action": "isolate_vlan"},
                now=NOW)
            self.assertEqual(created["action"], "isolate_vlan")
            self.assertEqual(created["isolate_vlan_id"], 3500)
            explicit = create_policy(
                session, operator=USER,
                body={"name": "隔离 177", "scope_type": "port",
                      "switch_id": switch["id"], "port_ifindex": 9,
                      "action": "isolate_vlan", "isolate_vlan_id": 177},
                now=NOW)
            self.assertEqual(explicit["isolate_vlan_id"], 177)
            for body, field in (
                ({"action": "shutdown", "isolate_vlan_id": 177}, "isolate_vlan_id"),
                ({"action": "isolate_vlan", "isolate_vlan_id": 0}, "isolate_vlan_id"),
                ({"action": "isolate_vlan", "isolate_vlan_id": "v177"}, "isolate_vlan_id"),
            ):
                with self.subTest(body=body):
                    with self.assertRaises(ApiError) as caught:
                        create_policy(
                            session, operator=USER,
                            body={"name": "坏策略", "scope_type": "global", **body},
                            now=NOW,
                        )
                    self.assertEqual(caught.exception.status, 400)
                    self.assertEqual(caught.exception.message, field)
            session.rollback()

    def test_update_rejects_scope_and_enabled(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            created = self._policy(session, switch_id=switch["id"])
            session.commit()
            for field, value in (("scope_type", "global"), ("switch_id", 1), ("port_ifindex", 3), ("enabled", False)):
                with self.subTest(field=field):
                    with self.assertRaises(ApiError) as caught:
                        update_policy(
                            session, created["id"], operator=USER,
                            body={field: value}, now=NOW,
                        )
                    self.assertEqual(caught.exception.status, 400)
                    self.assertEqual(caught.exception.message, field)
            session.rollback()

    def test_update_validates_action_and_limits(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            created = self._policy(session, switch_id=switch["id"])
            session.commit()
            cases = (
                ({"action": "block"}, "action"),
                # 非 isolate 策略上带目标 VLAN：不静默忽略。
                ({"isolate_vlan_id": 177}, "isolate_vlan_id"),
                ({"action": "isolate_vlan", "isolate_vlan_id": 0}, "isolate_vlan_id"),
                ({"action": "isolate_vlan", "isolate_vlan_id": "v177"}, "isolate_vlan_id"),
                ({"max_consecutive_false": 0}, "max_consecutive_false"),
                ({"max_consecutive_false": "x"}, "max_consecutive_false"),
            )
            for body, field in cases:
                with self.subTest(body=body):
                    with self.assertRaises(ApiError) as caught:
                        update_policy(session, created["id"], operator=USER, body=body, now=NOW)
                    self.assertEqual(caught.exception.status, 400)
                    self.assertEqual(caught.exception.message, field)
            session.rollback()

    def test_update_missing_policy_is_404(self):
        with Session(self.engine) as session:
            with self.assertRaises(ApiError) as caught:
                update_policy(session, 987654321, operator=USER, body={"action": "alert"}, now=NOW)
            self.assertEqual(caught.exception.status, 404)

    def test_update_without_change_writes_no_audit(self):
        """审计回答「什么时候变的」，不记每一次点击。"""
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            created = self._policy(session, switch_id=switch["id"])
            session.commit()
            update_policy(session, created["id"], operator=USER, body={"action": "alert"}, now=NOW)
            session.commit()
            self.assertEqual(self._audits(session, "policy.update"), [])

    def _ports(self, session, switch_id, *, access_role="unknown"):
        session.add(SwitchPort(
            switch_id=switch_id, port_ifindex=5, port_name="GigabitEthernet0/0/1",
            role=access_role, link_type="access", access_vlan=321,
        ))
        session.add(SwitchPort(
            switch_id=switch_id, port_ifindex=6, port_name="GigabitEthernet0/0/2",
            role="trusted", link_type="trunk",
        ))
        session.add(SwitchPort(
            switch_id=switch_id, port_ifindex=7, port_name="MEth0/0/1",
            role="unknown", link_type=None,
        ))
        session.flush()

    def test_mark_access_users_by_switch_only_touches_that_switch(self):
        """逐台开启准入时用这个：不传就是全网，传了就只动那一台。"""
        with Session(self.engine) as session:
            first = self._switch(session, name="策略A", ip=IP_A)
            second = self._switch(session, name="策略B", ip=IP_D)
            session.commit()
            self._ports(session, first["id"])
            self._ports(session, second["id"])
            session.commit()
            data = mark_access_ports_user(
                session, operator=USER, now=NOW, switch_id=first["id"],
            )
            session.commit()
            self.assertEqual(data["switch_ids"], [first["id"]])
            self.assertEqual(data["updated"], 1)
            self.assertEqual(data["skipped_management"], 1)
            first_roles = {
                row.port_ifindex: row.role
                for row in session.scalars(select(SwitchPort).where(SwitchPort.switch_id == first["id"]))
            }
            second_roles = {
                row.port_ifindex: row.role
                for row in session.scalars(select(SwitchPort).where(SwitchPort.switch_id == second["id"]))
            }
            self.assertEqual(first_roles, {5: "user", 6: "trusted", 7: "unknown"})
            # 没点名的那台一个口都不许动
            self.assertEqual(second_roles, {5: "unknown", 6: "trusted", 7: "unknown"})
            audit = self._audits(session, "port.role")[0]
            self.assertEqual(audit.target_id, f"access-user:{first['id']}")
            self.assertEqual(json.loads(audit.detail)["switch_ids"], [first["id"]])

    def test_mark_access_users_without_target_keeps_old_behaviour(self):
        """不传目标 = 全网（原行为）。

        ⚠ 开发库是**真库**：直接跑全网分支会把 77 台的真实端口一起改掉
        （本用例第一版就这么写错过，把 161 个 `unknown` 标成了 `user`）。
        所以这里在本事务里把其他交换机临时停用，跑完 `rollback`，一条都不提交。
        """
        with Session(self.engine) as session:
            first = self._switch(session, name="策略A", ip=IP_A)
            second = self._switch(session, name="策略B", ip=IP_D)
            session.commit()
            self._ports(session, first["id"])
            self._ports(session, second["id"])
            session.commit()
            mine = [first["id"], second["id"]]
            session.query(Switch).filter(~Switch.id.in_(mine)).update(
                {"is_active": False}, synchronize_session=False,
            )
            try:
                data = mark_access_ports_user(session, operator=USER, now=NOW)
                self.assertIsNone(data["switch_ids"])
                self.assertEqual(data["updated"], 2)
                second_roles = {
                    row.port_ifindex: row.role
                    for row in session.scalars(
                        select(SwitchPort).where(SwitchPort.switch_id == second["id"])
                    )
                }
                self.assertEqual(second_roles, {5: "user", 6: "trusted", 7: "unknown"})
                audit = self._audits(session, "port.role")[0]
                self.assertEqual(audit.target_id, "access-user")
                self.assertEqual(json.loads(audit.detail)["switch_ids"], "all")
            finally:
                session.rollback()

    def test_mark_access_users_target_must_be_live_huawei(self):
        with Session(self.engine) as session:
            first = self._switch(session, name="策略A", ip=IP_A)
            session.commit()
            with self.assertRaises(ApiError) as caught:
                mark_access_ports_user(session, operator=USER, now=NOW, switch_id=987654321)
            self.assertEqual(caught.exception.status, 404)
            row = session.get(Switch, first["id"])
            row.is_active = False
            session.flush()
            with self.assertRaises(ApiError) as caught:
                mark_access_ports_user(session, operator=USER, now=NOW, switch_id=first["id"])
            self.assertEqual(caught.exception.status, 404)
            session.rollback()

    def test_mark_access_users_rejects_string_switch_ids(self):
        """传字符串会被逐字符迭代成单字符 id，查不到任何交换机却不报错。"""
        with Session(self.engine) as session:
            with self.assertRaises(ApiError) as caught:
                mark_access_ports_user(session, operator=USER, now=NOW, switch_ids="12")
            self.assertEqual(caught.exception.status, 400)
            self.assertEqual(caught.exception.message, "switches")


class PortStatusViewDmTests(DmFixture, unittest.TestCase):
    """端口角色页的「状态」列（2026-10-26）。

    `admin_status` / `oper_status` 一直在采（`admin_status` 还是 `block_effect`
    的判据，见 V7 §5.2 第 5 条），但 `list_ports` 从来没往外给过，
    于是「这个口关没关、线还在不在」只能 SSH 上去 `display interface` 才知道。
    起点是 2797 的 `GE0/0/23`——`admin=up` + `oper=up` + 一个配置参数都没有 +
    345 个 MAC，判它能不能关缺的正是这两列。
    """

    def test_status_columns_are_exposed(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            for ifindex, name, admin, oper, polled in (
                (5, "GigabitEthernet0/0/1", "up", "up", NOW),
                (6, "GigabitEthernet0/0/2", "down", "down", NOW),
                (7, "GigabitEthernet0/0/3", "up", "down", None),
            ):
                session.add(SwitchPort(
                    switch_id=switch["id"], port_ifindex=ifindex, port_name=name,
                    admin_status=admin, oper_status=oper, last_poll_time=polled,
                ))
            session.commit()
            rows = {item["port_ifindex"]: item for item in list_ports(session, switch["id"])}
            # 活着的口，而且「没配置也活着」——2797 GE0/0/23 就是这一格
            self.assertEqual(rows[5]["admin_status"], "up")
            self.assertEqual(rows[5]["oper_status"], "up")
            self.assertEqual(rows[5]["last_poll_time"], iso(NOW))
            # 配置里 shutdown 的口。与 `block_effect` 用的是同一个判据，不能各读一份
            self.assertEqual(rows[6]["admin_status"], "down")
            self.assertEqual(rows[6]["oper_status"], "down")
            # **没采过的行**（`set_port_role` 在采集之前建的）：两个状态都是模型默认值，
            # 不是设备事实。只有 `last_poll_time` 为 None 能把这类行认出来，
            # 前端据此显示「未采集」而不是「up」。
            self.assertIsNone(rows[7]["last_poll_time"])
            self.assertEqual(rows[7]["admin_status"], "up")  # 这是 default，不是真值

    def test_status_is_not_invented_by_the_api(self):
        """列表接口**原样给库里的值**，不做「NULL 就当 up」的补全。

        ⚠ 补一个说明：这条守的是**接口层**，不是数据库层。`admin_status` 的
        Column 默认值是 `up`，ORM 插入时显式传 `None` 也会被填成 `up`
        （本用例第一版试图造一行 NULL 来断言，结果插入即变 `up`，断言必挂），
        所以库里根本造不出 NULL。能表达「不知道」的只有 `last_poll_time`：
        它为 None 就是没采过，前端据此显示「未采集」。
        因此这里退一步守**有值的照抄**——`down` 不许被抹成 `up`，
        它是 `block_effect` 判断「这个口还关着吗」的同一个字段。
        """
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            session.add(SwitchPort(
                switch_id=switch["id"], port_ifindex=9, port_name="GigabitEthernet0/0/9",
                admin_status="down", oper_status="down", last_poll_time=NOW,
            ))
            session.commit()
            row = next(
                item for item in list_ports(session, switch["id"])
                if item["port_ifindex"] == 9
            )
            self.assertEqual(row["admin_status"], "down")
            self.assertEqual(row["oper_status"], "down")


class _FakeOutcome:
    """只实现 `record_round` 用到的三个成员。"""

    def __init__(self, terminals: dict[int, str], skipped: dict | None = None,
                 settled: bool = True):
        self.terminals = terminals
        self.skipped = skipped or {}
        self.settled = object() if settled else None

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for kind in self.terminals.values():
            out[kind] = out.get(kind, 0) + 1
        return out


class TaskRunAndManualDmTests(DmFixture, unittest.TestCase):
    """计划 2-3 / 2-2：轮次落库与手工触发。"""

    def test_record_round_writes_counts_and_reasons(self):
        with Session(self.engine) as session:
            outcome = _FakeOutcome(
                {11: "success", 12: "failure", 13: "timeout"},
                {12: {"terminal": "failure", "reason": "partial_walk",
                      # `detail` 必须一起落库：同一个 partial_walk 可能是
                      # 「哪一列、stop_reason、error 原文」的任意一种（W1-4）。
                      "detail": "私有MAC 1.3.6.1.4.1.2011.5.25.42.1.1.1.10.1.4 "
                                "stop_reason=transport_error error='timeout'"},
                 13: {"terminal": "timeout", "reason": "timeout"}},
            )
            data = record_round(
                session, round_id="r-1", started_at=NOW,
                finished_at=NOW + timedelta(seconds=12.5),
                result={"outcome": outcome},
            )
            session.commit()
            self.assertEqual(data["status"], "partial")
            rows = [row for row in recent_runs(session, 200)
                    if row["message"].get("round_id") == "r-1"]
            self.assertEqual(rows[0]["id"], data["id"])
            self.assertEqual(rows[0]["task_name"], "collect_snmp")
            self.assertIsNone(rows[0]["switch_id"])
            message = rows[0]["message"]
            self.assertEqual(message["counts"], {"success": 1, "failure": 1, "timeout": 1})
            self.assertEqual([item["reason"] for item in message["failed"]],
                             ["partial_walk", "timeout"])
            # 归因线索：**没有它，事后只能说「某台 partial_walk」**。
            self.assertIn("1.3.6.1.4.1.2011.5.25.42.1.1.1.10.1.4",
                          message["failed"][0]["detail"])
            self.assertIn("stop_reason=transport_error", message["failed"][0]["detail"])
            # 没有 detail 的那台不能凭空长出一个字段值之外的错误
            self.assertIsNone(message["failed"][1]["detail"])
            self.assertEqual(message["duration_sec"], 12.5)
            self.assertTrue(message["settled"])
            self.assertFalse(message["sends"])

    def test_duration_handles_naive_and_aware_clock_mix(self):
        """HTTP 入口的 `clock()` 是 naive UTC，轮次收尾是 aware UTC。

        2026-10-20 真机复测撞上这条：相减抛 `TypeError` 被吞成 0.0，
        `duration_sec` 一直是 0，而两列时间戳都是对的。**两列对、算出来是 0，
        比没有时长更难发现**——所以这里直接钉住 1166 秒那个真实轮次。
        """
        naive = datetime(2026, 10, 20, 2, 18, 31)
        aware = datetime(2026, 10, 20, 2, 37, 57, tzinfo=timezone.utc)
        self.assertEqual(_duration(naive, aware), 1166.0)
        # 反向相减是负数，按既有规则取 0——**不要写成对称的 1166**。
        self.assertEqual(_duration(aware, naive), 0.0)

    def test_record_round_keeps_per_switch_seconds(self):
        """§2.5.3 的按台 P95 要的是每台自己的耗时，整轮均值不能替代。"""
        with Session(self.engine) as session:
            outcome = _FakeOutcome({11: "success", 12: "success"})
            record_round(
                session, round_id="r-4", started_at=NOW,
                finished_at=NOW + timedelta(seconds=9),
                result={"outcome": outcome,
                        "timings": {"11": {"mac": 1.5, "side": 2.5},
                                    "12": {"mac": 0.5, "side": None}},
                        "side_skipped": 1,
                        "side_skipped_ids": [12]},
            )
            session.commit()
            message = [row["message"] for row in recent_runs(session, 200)
                       if row["message"].get("round_id") == "r-4"][0]
            self.assertEqual(message["per_switch_sec"]["11"], {"mac": 1.5, "side": 2.5})
            self.assertIsNone(message["per_switch_sec"]["12"]["side"])
            self.assertEqual(message["side_skipped"], 1)
            self.assertEqual(message["side_skipped_ids"], [12])

    def test_record_round_unsettled_is_not_ok(self):
        """barrier 没收齐 = 没结算，**不能记成 ok**，否则轮次成功率失真。"""
        with Session(self.engine) as session:
            outcome = _FakeOutcome({11: "success", 12: "failure"}, settled=False)
            data = record_round(
                session, round_id="r-2", started_at=NOW,
                finished_at=NOW - timedelta(seconds=30),
                result={"outcome": outcome},
            )
            session.commit()
            self.assertEqual(data["status"], "incomplete")
            # 开发库上可能已有真机轮次的行，**按 round_id 找自己那条**，不要假设表是空的。
            message = [row["message"] for row in recent_runs(session, 200)
                       if row["message"].get("round_id") == "r-2"][0]
            self.assertEqual(message["reason"], "barrier_not_ready")
            # 固定 now 与真实时钟相减可能是负数，负时长比没有时长更容易误导。
            self.assertEqual(message["duration_sec"], 0.0)

    def test_record_round_skips_rounds_that_never_dispatched(self):
        """`round_busy` / 没有交换机：没有真的跑，不写轮次。"""
        with Session(self.engine) as session:
            self.assertIsNone(record_round(
                session, round_id="r-3", started_at=NOW, finished_at=NOW,
                result={"dispatched": False, "reason": "round_busy"},
            ))
            session.commit()
            self.assertFalse([row for row in recent_runs(session, 200)
                              if row["message"].get("round_id") == "r-3"])

    def test_recent_runs_limit_has_bounds(self):
        """`limit` 有上下界，且新的在前。**不要假设整表为空**——真机轮次也在同一张表里。"""
        with Session(self.engine) as session:
            for index in range(3):
                record_round(
                    session, round_id=f"r-{index}", started_at=NOW,
                    finished_at=NOW, result={"outcome": _FakeOutcome({1: "success"})},
                )
            session.commit()
            self.assertEqual(len(recent_runs(session, 0)), 1)
            ours = [row["message"]["round_id"] for row in recent_runs(session, 200)
                    if row["message"].get("round_id") in {"r-0", "r-1", "r-2"}]
            self.assertEqual(ours, ["r-2", "r-1", "r-0"])
            self.assertEqual(len(recent_runs(session, 10_000)), len(recent_runs(session, 200)))

    def test_urge_sets_the_flag_and_writes_an_audit(self):
        """**催采只置标志**（2026-11-03，单入口）：不跑轮、不写 task_runs。

        旧的两个用例测的是 `ManualCollector` 的并行轮（已删除）。现在这条
        盯的是「按钮点下去之后到底发生了什么」：一个 Redis 键 + 一条审计。
        """
        import netpulse.collect_schedule as schedule

        redis = _UrgeRedis()
        with mock.patch.dict(os.environ, {"SNMP_COLLECT_ENABLED": "1"}):
            with Session(self.engine) as session:
                data = urge(
                    session, redis=redis, period_sec=150, engine=self.engine,
                    user=_User(), now=NOW, ip_source="10.0.0.9",
                )
                session.commit()
                audits = self._audits(session, "collect.urge")
                self.assertEqual(len(audits), 1)
                detail = json.loads(audits[0].detail)
                self.assertTrue(detail["requested"])
                self.assertFalse(detail["coalesced"])
                self.assertFalse(detail["sends"])
                self.assertEqual(audits[0].ip_source, "10.0.0.9")
        self.assertTrue(data["requested"])
        self.assertFalse(data["coalesced"])
        self.assertIn(schedule.URGE_KEY, redis.store)
        self.assertGreaterEqual(redis.expiry[schedule.URGE_KEY], 180)

    def test_urge_is_coalesced_not_stacked(self):
        """连点两下 = 一次请求。**不延长 TTL、不叠加轮次**——排队会让操作者
        以为点两下跑两轮（旧 `ManualCollector` 的 409 就是防这个）。"""
        redis = _UrgeRedis()
        with mock.patch.dict(os.environ, {"SNMP_COLLECT_ENABLED": "1"}):
            with Session(self.engine) as session:
                first = urge(session, redis=redis, period_sec=150, engine=self.engine,
                             user=_User(), now=NOW, ip_source=None)
                ttl_after_first = redis.expiry[_urge_key()]
                second = urge(session, redis=redis, period_sec=150, engine=self.engine,
                              user=_User(), now=NOW, ip_source=None)
                session.commit()
        self.assertFalse(first["coalesced"])
        self.assertTrue(second["coalesced"])
        self.assertEqual(redis.expiry[_urge_key()], ttl_after_first)

    def test_urge_rejects_when_collect_is_disabled(self):
        """开关关着 → 409。**没有循环消费标志**，不能说「已请求」。"""
        redis = _UrgeRedis()
        with mock.patch.dict(os.environ, {"SNMP_COLLECT_ENABLED": "0"}):
            with Session(self.engine) as session:
                with self.assertRaises(ApiError) as caught:
                    urge(session, redis=redis, period_sec=150, engine=self.engine,
                         user=_User(), now=NOW, ip_source=None)
        self.assertEqual((caught.exception.status, caught.exception.message),
                         (409, "collect_disabled"))
        self.assertEqual(redis.store, {})

    def test_urge_rejects_without_redis(self):
        """Redis 不可用 → 503：标志写了也没人看，别假装成功。"""
        with mock.patch.dict(os.environ, {"SNMP_COLLECT_ENABLED": "1"}):
            with Session(self.engine) as session:
                with self.assertRaises(ApiError) as caught:
                    urge(session, redis=None, period_sec=150, engine=self.engine,
                         user=_User(), now=NOW, ip_source=None)
        self.assertEqual(caught.exception.status, 503)

class _UrgeRedis:
    """只实现催采用的 `set(NX, EX)`——不跑 Lua，那是 `test_collect_schedule.py` 的事。"""

    def __init__(self):
        self.store: dict = {}
        self.expiry: dict = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.store:
            return False
        self.store[key] = value
        if ex:
            self.expiry[key] = int(ex)
        return True


class _User:
    username = USER


def _urge_key() -> str:
    from netpulse.collect_schedule import URGE_KEY

    return URGE_KEY


class ApiTokenDmTests(DmFixture, unittest.TestCase):
    """计划 2-4：外部 Token 的录入路径、scope 与签名闭环。"""

    def _client(self, session, suffix="oa"):
        return create_api_client(
            session, operator=USER, body={"client_name": API_PREFIX + suffix}, now=NOW)

    def test_create_api_client_and_reject_duplicate(self):
        with Session(self.engine) as session:
            data = self._client(session)
            session.commit()
        self.assertEqual(data["client_name"], API_PREFIX + "oa")
        self.assertEqual(data["created_at"], NOW)
        with Session(self.engine) as session:
            with self.assertRaises(ApiError) as caught:
                self._client(session)
            # 重名不是 400：调用方看到 409 才知道「这个名字已经有人用了」，不会去改参数重试。
            self.assertEqual((caught.exception.status, caught.exception.message),
                             (409, "client_name"))

    def test_issue_token_returns_plaintext_once_and_stores_hash_and_cipher(self):
        with Session(self.engine) as session:
            client = self._client(session)
            data = issue_api_token(
                session, client["id"], operator=USER,
                body={"scopes": ["whitelist:write", "device:read"]},
                now=NOW, keys=self.keys,
            )
            session.commit()
            self.assertTrue(data["token"].startswith("npt_"))
            self.assertEqual(len(data["hmac_secret"]), 64)
            self.assertEqual(data["expires_at"], NOW + timedelta(days=30))
            self.assertEqual(data["scopes"], ["device:read", "whitelist:write"])
            row = session.get(ApiToken, data["id"])
            self.assertEqual(row.token_hash, token_hash(data["token"]))
            self.assertNotIn(data["hmac_secret"], row.hmac_secret_encrypted)
            self.assertEqual(decrypt(self.keys, row.hmac_secret_encrypted), data["hmac_secret"])
            self.assertEqual(row.scopes, "device:read,whitelist:write")
            self.assertEqual(row.client_id, client["id"])
            listed = list_api_clients(session)
            self.assertEqual(listed[-1]["token_count"], 1)
            # 列表接口永不回密钥。
            self.assertNotIn("token", listed[-1])
            self.assertNotIn("hmac_secret", listed[-1])
            audit = session.scalars(
                select(AuditLog).where(AuditLog.action == "api_token.issue")).one()
            # **审计表不是密钥仓库**：明文 token / secret 一个都不许进 detail。
            self.assertNotIn(data["token"], audit.detail)
            self.assertNotIn(data["hmac_secret"], audit.detail)
            self.assertIn("expires_at", audit.detail)

    def test_issue_token_validation(self):
        with Session(self.engine) as session:
            client = self._client(session, "bad")
            session.commit()
            cases = [
                ({"scopes": []}, 400, "scopes"),
                ({"scopes": ["nope"]}, 400, "scopes"),
                ({"scopes": "device:read, nope"}, 400, "scopes"),
                ({"scopes": ["device:read"], "expires_days": 0}, 400, "expires_days"),
                ({"scopes": ["device:read"], "expires_days": 366}, 400, "expires_days"),
                ({"scopes": ["device:read"], "expires_days": "x"}, 400, "expires_days"),
            ]
            for body, status, message in cases:
                with self.subTest(body=body):
                    with self.assertRaises(ApiError) as caught:
                        issue_api_token(session, client["id"], operator=USER, body=body,
                                        now=NOW, keys=self.keys)
                    self.assertEqual((caught.exception.status, caught.exception.message),
                                     (status, message))
            with self.assertRaises(ApiError) as caught:
                issue_api_token(session, 900000001, operator=USER,
                                body={"scopes": ["device:read"]}, now=NOW, keys=self.keys)
            self.assertEqual(caught.exception.status, 404)

    def test_principal_carries_scopes_and_expiry(self):
        self.assertEqual(parse_scopes("device:read, whitelist:write"),
                         ["device:read", "whitelist:write"])
        self.assertEqual(parse_scopes(["device:read", "device:read"]), ["device:read"])
        self.assertEqual(parse_scopes(None), [])
        self.assertTrue(set(parse_scopes(sorted(ALLOWED_SCOPES))) <= set(ALLOWED_SCOPES))
        with self.assertRaises(ApiError) as caught:
            require_scope({"device:read"}, "whitelist:write")
        self.assertEqual(caught.exception.status, 403)

        with Session(self.engine) as session:
            client = self._client(session, "scope")
            token = issue_api_token(session, client["id"], operator=USER,
                                    body={"scopes": ["whitelist:write"]},
                                    now=NOW, keys=self.keys)
            session.commit()
            principal, secret, scopes = principal_from_token(
                session, token["token"], self.keys, NOW)
            self.assertEqual(principal.id, client["id"])
            self.assertEqual(secret.decode("utf-8"), token["hmac_secret"])
            self.assertEqual(scopes, frozenset({"whitelist:write"}))
            require_scope(scopes, "whitelist:write")
            with self.assertRaises(ApiError):
                require_scope(scopes, "device:read")
            with self.assertRaises(ApiError) as caught:
                principal_from_token(session, token["token"], self.keys,
                                     NOW + timedelta(days=31))
            self.assertEqual(caught.exception.message, "token expired")

    def test_signed_request_and_idempotent_replay(self):
        """验签用**签发的那个 secret**，重放同一票据只执行一次（§8.2）。"""
        path = "/api/v1/external/whitelists"
        body = json.dumps({
            "mac_address": MAC,
            "device_name": "研发部-张三的笔记本",
            "device_type": "Windows Laptop",
            "department": "研发部",
            "owner": "张三",
            "bind_type": "global",
            "approval_ticket_id": "OA-2026-100801",
            "bindings": [],
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with Session(self.engine) as session:
            client = self._client(session, "sign")
            token = issue_api_token(session, client["id"], operator=USER,
                                    body={"scopes": ["whitelist:write"]},
                                    now=NOW, keys=self.keys)
            session.commit()

        nonce_store = MemoryNonce()
        with Session(self.engine) as session:
            principal, secret, scopes = principal_from_token(
                session, token["token"], self.keys, NOW)
            require_scope(scopes, "whitelist:write")
            stamp = str(epoch(NOW))
            headers = {"X-Timestamp": stamp, "X-Nonce": "n-1"}
            headers["X-Signature"] = sign(secret, "POST", path, stamp, "n-1", body)
            verify_hmac(secret, "POST", path, headers, body, NOW, nonce_store, principal.id)
            payload, status = create_whitelist(
                session, client_id=principal.id, client_name=principal.client_name,
                path=path, body=json.loads(body), headers=headers, now=NOW,
            )
            session.commit()
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["mac_address"], MAC)
            self.assertEqual(payload["data"]["status"], "active")

            again, again_status = create_whitelist(
                session, client_id=principal.id, client_name=principal.client_name,
                path=path, body=json.loads(body), headers=headers, now=NOW,
            )
            session.commit()
            self.assertEqual((again_status, again["data"]["id"]),
                             (200, payload["data"]["id"]))
            rows = session.scalars(
                select(Whitelist).where(Whitelist.mac_address == MAC)).all()
            self.assertEqual(len(rows), 1)

            # 同一个 nonce 再来一次必须被拒：防重放不靠幂等键。
            with self.assertRaises(ApiError) as caught:
                verify_hmac(secret, "POST", path, headers, body, NOW, nonce_store, principal.id)
            self.assertEqual(caught.exception.message, "nonce")

            # 篡改 body 后签名对不上。
            tampered = body.replace(b"Windows", b"Linux")
            bad = dict(headers, **{"X-Nonce": "n-2"})
            bad["X-Signature"] = sign(secret, "POST", path, stamp, "n-2", body)
            with self.assertRaises(ApiError) as caught:
                verify_hmac(secret, "POST", path, bad, tampered, NOW, nonce_store, principal.id)
            self.assertEqual(caught.exception.message, "signature")


class EnforceServiceDbTests(DmFixture, unittest.TestCase):
    """3-2 的 SQL 必须对达梦真跑一遍。

    这里的写法都有达梦的坑：`released == False`（不能用 `is_(False)`）、
    `LIKE 'snapshot_id=5 %'`、`order_by(id.desc())`。**离线 FakeSession 验不出这些。**
    """

    def test_open_blocks_merge_and_drift_dedupe(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            sid = switch["id"]
            session.add(SwitchPort(
                switch_id=sid, port_ifindex=13, port_name="GigabitEthernet0/0/9",
                role="user", admin_status="up", access_vlan=321,
            ))
            # `block_records.snapshot_id` 有外键，必须**先有快照行**。
            # 线上也是这个顺序：执行器先 `persist("snapshot")` 再下发，成功后才写记录。
            snapshot = PortConfigSnapshot(
                switch_id=sid, port_ifindex=13, port_name="GigabitEthernet0/0/9",
                access_vlan=321, admin_status="up", port_role="user", created_at=NOW,
            )
            session.add(snapshot)
            session.flush()
            payload = {
                "switch_id": sid, "port_ifindex": 13, "policy_id": None,
                "mac_address": MAC, "port_name": "GigabitEthernet0/0/9",
                "action_taken": "shutdown", "cmd_sent": "shutdown",
                "original_vlan": None, "snapshot_id": snapshot.id, "result": "success",
                "operator": "test", "ticket_id": None, "released": False,
            }
            first = merge_block_record(session, payload, now=NOW)
            session.flush()
            keys = {(sid, 13)}
            self.assertEqual(set(load_open_blocks(session)), keys)

            ports = {(row.switch_id, row.port_ifindex): row
                     for row in load_ports(session, [sid])}
            # `shutdown` 记录 + admin_status=up -> 运行态已回到启动配置
            self.assertEqual(load_block_effect(load_open_blocks(session), ports),
                             {(sid, 13): False})

            snapshot_two = PortConfigSnapshot(
                switch_id=sid, port_ifindex=13, port_name="GigabitEthernet0/0/9",
                access_vlan=321, admin_status="up", port_role="user", created_at=NOW,
            )
            session.add(snapshot_two)
            session.flush()
            self.assertEqual(drift_announced(session, load_open_blocks(session)), set())
            session.add(DetectionEvent(
                event_type="block_drift", switch_id=sid, port_ifindex=13,
                mac_address=MAC, detail=f"snapshot_id={snapshot.id} 运行态已回到启动配置",
                created_at=NOW,
            ))
            session.flush()
            self.assertEqual(drift_announced(session, load_open_blocks(session)), keys)

            # 重新下发：**合并到同一条**，不新增第二行未释放成功记录
            again = merge_block_record(
                session, dict(payload, snapshot_id=snapshot_two.id), now=NOW)
            session.flush()
            self.assertEqual(again.id, first.id)
            count = session.scalar(
                select(func.count()).select_from(BlockRecord)
                .where(BlockRecord.switch_id == sid))
            self.assertEqual(count, 1)
            self.assertEqual(again.snapshot_id, snapshot_two.id)

    def test_release_reads_the_device_and_marks_only_on_a_match(self):
        """3-3：解除阻断的读设备 → 比对 → 写回，在达梦上真跑一遍。

        离线 `FakeSession` 验不出列与时区：`released_at` 是带时区的日期列，
        `released` 是布尔列，审计的 `detail` 是一段 JSON 文本。
        """
        class FakeChannel:
            def __init__(self, text):
                self.text = text
                self.reads = []

            def read_port_config(self, port_name):
                self.reads.append(port_name)
                return self.text

        with Session(self.engine) as session:
            switch = self._switch(session)
            sid = switch["id"]
            port = "GigabitEthernet0/0/9"
            snapshot = PortConfigSnapshot(
                switch_id=sid, port_ifindex=13, port_name=port,
                link_type="access", access_vlan=321, admin_status="up",
                port_role="user", created_at=NOW,
            )
            session.add(snapshot)
            session.flush()
            record = BlockRecord(
                switch_id=sid, port_ifindex=13, port_name=port,
                mac_address=MAC, action_taken="shutdown", cmd_sent="shutdown",
                snapshot_id=snapshot.id, result="success", released=False,
                operator=USER, created_at=NOW,
            )
            session.add(record)
            session.flush()

            still_blocked = FakeChannel(
                f"#\ninterface {port}\n shutdown\n port link-type access\n"
                " port default vlan 321\n#\nreturn")
            # 先验「还没恢复」：**不释放，只给草稿**
            view = run_release(
                session, record.id, operator=USER, now=LATER, mode_value="apply",
                channel_factory=lambda _switch: still_blocked)
            session.flush()
            self.assertFalse(view["released"])
            self.assertFalse(record.released)
            self.assertEqual(still_blocked.reads, [port])
            self.assertEqual(view["steps"][0]["commands"], [f"interface {port}", "undo shutdown"])

            # 再验「已恢复」：一致才写 released
            restored = FakeChannel(
                f"#\ninterface {port}\n port link-type access\n"
                " port default vlan 321\n#\nreturn")
            view = run_release(
                session, record.id, operator=USER, now=LATER, mode_value="apply",
                channel_factory=lambda _switch: restored)
            session.flush()
            self.assertTrue(view["released"])
            self.assertTrue(record.released)
            self.assertEqual(record.released_by, USER)
            self.assertEqual(record.released_at.replace(tzinfo=None), LATER)
            actions = [row.action for row in self._audits(session, "block.release")]
            self.assertEqual(actions.count("block.release"), 2)

    def test_block_record_list_orders_filters_and_joins(self):
        """阻断记录列表：达梦上真跑 `outerjoin` + 布尔过滤 + 两列排序。

        离线夹具验不出这些：`released == False` 在达梦上必须写成比较而不是 `is_(False)`；
        `created_at DESC, id DESC` 两列排序在有同秒记录时才能定序；
        `outerjoin` 是为了让**已停用交换机**的记录仍能读出来（名称缺失即 `None`）。
        """
        with Session(self.engine) as session:
            switch = self._switch(session)
            sid = switch["id"]
            port = "GigabitEthernet0/0/9"
            snapshot = PortConfigSnapshot(
                switch_id=sid, port_ifindex=13, port_name=port,
                link_type="access", access_vlan=321, admin_status="up",
                port_role="user", created_at=NOW,
            )
            session.add(snapshot)
            session.flush()
            # 两条记录同一秒创建：只能靠 `id DESC` 定序。
            open_row = BlockRecord(
                switch_id=sid, port_ifindex=13, port_name=port,
                mac_address=MAC, action_taken="shutdown", cmd_sent="shutdown",
                snapshot_id=snapshot.id, result="success", released=False,
                operator=USER, created_at=NOW,
            )
            done_row = BlockRecord(
                switch_id=sid, port_ifindex=14, port_name="GigabitEthernet0/0/10",
                mac_address=MAC2, action_taken="shutdown", cmd_sent="shutdown",
                snapshot_id=snapshot.id, result="success", released=True,
                released_by=USER, released_at=LATER, operator=USER, created_at=NOW,
            )
            session.add(open_row)
            session.add(done_row)
            session.flush()

            # 全部：两列排序把后插入的那条排前面
            rows = list_block_records(session, switch_id=sid)
            self.assertEqual([row["port_ifindex"] for row in rows], [14, 13])
            self.assertEqual(rows[0]["switch_name"], switch["name"])
            self.assertTrue(rows[0]["released"])
            self.assertFalse(rows[1]["released"])
            self.assertEqual(rows[1]["cmd_sent"], "shutdown")

            # 只看未释放：布尔列必须按比较编译，`is_(False)` 会 `[CODE:-2007]`
            only_open = list_block_records(session, released=False, switch_id=sid)
            self.assertEqual([row["id"] for row in only_open], [open_row.id])

            # 分页：offset 跳过第一条
            paged = list_block_records(session, switch_id=sid, limit=1, offset=1)
            self.assertEqual([row["id"] for row in paged], [open_row.id])

            # 越界 limit 被夹到上限，不抛异常
            self.assertEqual(len(list_block_records(session, switch_id=sid, limit=99999)), 2)

            # 交换机停用后记录仍在，名称照读
            switch_row = session.get(Switch, sid)
            switch_row.is_active = False
            session.flush()
            self.assertEqual(len(list_block_records(session, switch_id=sid)), 2)

    def test_side_tiers_done_is_recorded_and_only_grows(self):
        """W2-1：`switches.side_tiers_done` 记「试过的档位」，只增不减。

        离线判据验不出这一列在达梦上的行为：它是 `VARCHAR(64)`，
        而 `mark_tiers_done` 拼的是逗号分隔的档位名——**空串与 NULL 的区别**
        正是「从没试过」与「试过但没成功」的分野。
        """
        with Session(self.engine) as session:
            switch = self._switch(session)
            sid = switch["id"]
            row = session.get(Switch, sid)
            self.assertIsNone(row.side_tiers_done)

            from netpulse.collect_worker import mark_tiers_done

            row.side_tiers_done = mark_tiers_done(row.side_tiers_done, ["T0", "T1"])
            session.flush()
            self.assertEqual(row.side_tiers_done, "T0,T1")
            # 再记一次同样的档位：**不重复、不乱序**
            row.side_tiers_done = mark_tiers_done(row.side_tiers_done, ["T0", "T2"])
            session.flush()
            self.assertEqual(row.side_tiers_done, "T0,T1,T2")

            session.commit()
            fresh = session.get(Switch, sid)
            self.assertEqual(fresh.side_tiers_done, "T0,T1,T2")

    def test_enabled_policies_compiles_the_boolean_for_dm(self):
        """`enabled == True` 在达梦上能跑；写成 `is_(True)` 会报 `[CODE:-2007]`。

        判定层每个入口都过这条查询，SQL 写错就是每一轮采集都 500。
        """
        with Session(self.engine) as session:
            rows = enabled_policies(session)
            self.assertIsInstance(rows, list)
            self.assertTrue(all(bool(row.enabled) for row in rows))


if __name__ == "__main__":
    unittest.main()


class StatusStoreTests(DmFixture, unittest.TestCase):
    """状态看板两张表的往返（V7 §26.2、§26.6）。表由 016 建出，连不上就跳过。

    状态行挂在测试交换机的外键上（CASCADE），_wipe 删交换机时一并清掉，
    不需要单独的水位线。
    """

    def _gate(self, state="online", icmp_ok=None, snmp_ok=True, rtt=None,
              uptime=None, error=None):
        from netpulse.status_probe import (
            STATE_ONLINE,
            STATE_SNMP_DOWN,
            STATE_UNREACHABLE,
        )

        mapping = {"online": STATE_ONLINE, "snmp_down": STATE_SNMP_DOWN,
                   "unreachable": STATE_UNREACHABLE}
        return GateResult(mapping.get(state, state), icmp_ok, rtt, snmp_ok,
                          uptime, error,
                          "unreachable_snmp" if state == "snmp_down" else None)

    def test_state_since_only_moves_on_a_state_change(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            first = record_sample(session, switch["id"], self._gate(),
                                  now=NOW, period_sec=90)
            second = record_sample(session, switch["id"], self._gate(),
                                   now=NOW, period_sec=90)
            session.commit()
            self.assertEqual(first["bucket_at"], "2026-10-11T08:00:00Z")
            self.assertFalse(second["changed"])
            row = session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id == switch["id"])).one()
            self.assertEqual(row.state, "online")
            self.assertEqual(row.state_since, NOW)
            # 状态不变：observed_at 走、state_since 不走（「持续时长」的真相）
            later = NOW + timedelta(seconds=90)
            record_sample(session, switch["id"],
                          self._gate(state="unreachable", icmp_ok=False, snmp_ok=False),
                          now=later, period_sec=90)
            session.commit()
            session.refresh(row)
            self.assertEqual(row.state, "unreachable")
            self.assertEqual(row.state_since, later)

    def test_bucket_counts_are_disjoint_and_sum_to_samples(self):
        """`ck_ssh_samples`：三列互斥，求和必须等于 samples。"""
        moment = datetime(2026, 10, 11, 8, 2, 0, tzinfo=timezone.utc)
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            record_sample(session, switch["id"], self._gate(),
                          now=moment, period_sec=90)
            record_sample(session, switch["id"],
                          self._gate(state="snmp_down", icmp_ok=True, snmp_ok=False, rtt=3),
                          now=moment, period_sec=90)
            record_sample(session, switch["id"],
                          self._gate(state="unreachable", icmp_ok=False, snmp_ok=False),
                          now=moment, period_sec=90)
            session.commit()
            bucket = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"],
                SwitchStatusHistoryModel.granularity == "5m")).one()
            self.assertEqual((bucket.samples, bucket.up_samples,
                              bucket.snmp_down_samples, bucket.unreachable_samples),
                             (3, 1, 1, 1))
            self.assertEqual(bucket.state_changes, 2)
            self.assertEqual(bucket.rtt_sum_ms, 3)
            self.assertEqual(bucket.rtt_samples, 1)

    def test_collect_ok_is_set_after_the_round(self):
        """门控通、walk 失败 → state 仍是 online 但 `collect_ok=0`（§26.3）。"""
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            # record_round 自己会写采样（samples=门控结果），不要再手动写一次
            status_record_round(session, {switch["id"]: self._gate()},
                                {switch["id"]: "success"}, now=NOW, period_sec=90)
            session.commit()
            row = session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id == switch["id"])).one()
            self.assertEqual(row.collect_ok, 1)
            self.assertIsNone(row.last_error)
            # 下一轮：门控仍通，采集失败
            record_sample(session, switch["id"], self._gate(),
                          now=NOW + timedelta(seconds=90), period_sec=90)
            status_record_round(session, {switch["id"]: self._gate()},
                                {switch["id"]: "failure"},
                                now=NOW + timedelta(seconds=90),
                                period_sec=90,
                                skipped={switch["id"]: {"reason": "partial_walk"}})
            session.commit()
            session.refresh(row)
            self.assertEqual(row.state, "online", "设备答了 SNMP，它就在线")
            self.assertEqual(row.collect_ok, 0)
            self.assertEqual(row.last_error, "partial_walk")

    def test_unconfigured_writes_no_bucket(self):
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            record_unconfigured(session, switch["id"], "snmp_community_encrypted 为空",
                                now=NOW)
            session.commit()
            row = session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id == switch["id"])).one()
            self.assertEqual(row.state, "unconfigured")
            self.assertIsNone(row.snmp_ok)
            buckets = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"])).all()
            self.assertEqual(buckets, [], "未配置凭证的台不产生历史样本")

    def test_collect_pause_takes_the_switch_out_of_the_denominator(self):
        with Session(self.engine) as session:
            switch = self._switch(session, name="停采机", ip="10.255.8.21")
            session.commit()
            self.assertIn(switch["id"], [s.id for s in collect_targets(session)])
            data = set_collect_pause(session, operator=USER, switch_id=switch["id"],
                                     paused=True, note="换设备", now=NOW)
            session.commit()
            self.assertTrue(data["collect_paused"])
            self.assertNotIn(switch["id"], [s.id for s in collect_targets(session)],
                             "停采的台必须退出分母")
            audits = self._audits(session, "switch.collect_pause")
            self.assertTrue(any(a.target_id == str(switch["id"]) for a in audits))
            with self.assertRaises(ApiError):
                set_collect_pause(session, operator=USER, switch_id=switch["id"],
                                  paused="true", note=None, now=NOW)

    def test_stale_collect_events_are_one_per_switch_per_hour(self):
        """§26.4：去重键 `(switch_id, hour)`。旧写法一夜上万行，告警被埋掉。"""
        from netpulse.collect_health import stale_collect_events

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            self.assertEqual(
                stale_collect_events(session, [switch["id"]], NOW, period_sec=90),
                [], "last_collect_time 为空是「从未采过」，不算过期")
            row = session.get(Switch, switch["id"])
            row.last_collect_time = NOW - timedelta(hours=2)
            session.commit()
            first = stale_collect_events(session, [switch["id"]], NOW, period_sec=90)
            self.assertEqual(len(first), 1)
            # 第一条由 persist_decision_events 落库；同一小时不得再来一条
            session.add(DetectionEvent(
                event_type="collect_stale", switch_id=switch["id"],
                severity="warning", created_at=NOW, detail=first[0]["detail"]))
            session.commit()
            self.assertEqual(
                stale_collect_events(session, [switch["id"]], NOW, period_sec=90), [])
            # 下一个小时允许再来一条
            self.assertEqual(len(stale_collect_events(
                session, [switch["id"]], NOW + timedelta(hours=1), period_sec=90)), 1)

    def test_list_status_derives_chain_and_availability_gate(self):
        """§26.3 派生链 + D15 显示门槛：样本不足时 `availability` 是 None 不是 0/1。"""
        from netpulse.status_service import list_status

        with Session(self.engine) as session:
            online = self._switch(session)
            paused = self._switch(session, name="停采看板机", ip="10.255.8.12")
            session.commit()
            record_sample(session, online["id"], self._gate(), now=NOW, period_sec=90)
            record_sample(session, paused["id"], self._gate(), now=NOW, period_sec=90)
            session.commit()
            set_collect_pause(session, operator=USER, switch_id=paused["id"],
                              paused=True, note="换设备", now=NOW)
            session.commit()
            # 24h 可用性读 1h 桶（§26.7），先滚动出桶再读
            from netpulse.status_rollup import rollup_hours

            rollup_hours(session, now=NOW, period_sec=90,
                         horizon=timedelta(hours=1))
            data = list_status(session, now=NOW, period_sec=90)
            rows = {row["id"]: row for row in data["switches"]}
            self.assertEqual(rows[online["id"]]["display_state"], "online")
            self.assertEqual(rows[online["id"]]["state_label"], "在线")
            # 样本只有 1 个 → displayable False → availability None（不是 100%）
            win = rows[online["id"]]["availability"]["24h"]
            self.assertEqual(win["samples"], 1)
            self.assertFalse(win["displayable"])
            self.assertIsNone(win["availability"])
            self.assertEqual(rows[paused["id"]]["display_state"], "paused")
            self.assertEqual(rows[paused["id"]]["paused_info"]["note"], "换设备")
            self.assertIn("online", data["summary"]["counts"])

    def _write_buckets(self, session, switch_id, rows):
        """直接写历史桶。读侧算术测试要的是「给定桶序列，百分比是多少」，
        不是「写路径能不能写出这个桶」（后者由 `test_bucket_counts_are_disjoint…` 守）。"""
        for granularity, moment, values in rows:
            session.add(SwitchStatusHistoryModel(
                switch_id=switch_id, granularity=granularity, bucket_at=moment,
                period_sec=3600, samples=values[0], up_samples=values[1],
                snmp_down_samples=values[2], unreachable_samples=values[3],
                state_changes=0))

    def test_shift_pattern_reads_33_percent_in_all_three_windows(self):
        """§26.9 判据 2：倒班设备（每天只开 8 小时）三个窗口都要是 **33.3% ± 0.5**、覆盖率 100%。

        这条是「撤销自动熔断」的算术验收：熔断时代被跳过的轮次不进分母，
        同一台设备会显示成 90% 以上甚至接近 100%——**一个看起来完全合理的错误结论**。
        """
        from netpulse.status_service import list_status

        with Session(self.engine) as session:
            switch = self._switch(session, name="倒班机", ip="10.255.8.13")
            session.commit()
            sid = switch["id"]
            rows = []
            # 24h 读 1h 桶：最近 24 小时里 8 个在线样本 + 16 个网络不可达样本
            for hour in range(24):
                at = NOW - timedelta(hours=hour)
                online = hour % 3 == 0 and hour < 24   # 8 个整点（0,3,…,21）
                rows.append(("1h", at, (1, 1 if online else 0, 0, 0 if online else 1)))
            # 7d / 180d 读 1d 桶：180 天里每天同样的 8/24 形状。
            # **桶必须落在日界上**——`>= since` 是闭区间，挂在 08:00 会让 7d
            # 窗口多算一天（168 → 192），判据就变成在测边界写法而不是测算术。
            today = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
            for day in range(180):
                rows.append(("1d", today - timedelta(days=day), (24, 8, 0, 16)))
            self._write_buckets(session, sid, rows)
            session.commit()

            data = list_status(session, now=NOW, period_sec=3600)
            win = {row["id"]: row for row in data["switches"]}[sid]["availability"]
            for label, expected_samples in (("24h", 24), ("7d", 168), ("180d", 4320)):
                item = win[label]
                self.assertEqual(item["samples"], expected_samples, label)
                self.assertAlmostEqual(item["coverage"], 1.0, places=3, msg=label)
                self.assertTrue(item["displayable"], label)
                self.assertAlmostEqual(item["availability"] * 100, 33.3, delta=0.5,
                                       msg=f"{label} 窗口不是 33.3%")
                # 不可达样本一个都不算在线，所以采集成功率与可用性在这里相等
                self.assertAlmostEqual(item["collect_rate"] * 100, 33.3, delta=0.5,
                                       msg=label)

    def test_icmp_reachable_switch_has_low_collect_rate(self):
        """§26.5 口径：**设备可用性 100% 而采集成功率 50%** 是可能同时成立的。

        `up_samples` 只计 `state='online'`，「可达」= `up + snmp_down` 在读时相加。
        按列名字面把它当可用性分子，就会把「community 被改、ACL 挡了 SNMP」
        这类**监控侧**故障报成设备故障。
        """
        from netpulse.status_service import list_status

        with Session(self.engine) as session:
            switch = self._switch(session, name="SNMP不通机", ip="10.255.8.14")
            session.commit()
            sid = switch["id"]
            rows = []
            for hour in range(24):
                at = NOW - timedelta(hours=hour)
                snmp_down = hour % 2 == 0
                rows.append(("1h", at, (1, 0 if snmp_down else 1,
                                        1 if snmp_down else 0, 0)))
            self._write_buckets(session, sid, rows)
            session.commit()

            data = list_status(session, now=NOW, period_sec=3600)
            item = {row["id"]: row for row in data["switches"]}[sid]["availability"]["24h"]
            self.assertEqual(item["samples"], 24)
            self.assertAlmostEqual(item["availability"], 1.0, places=3)
            self.assertAlmostEqual(item["collect_rate"], 0.5, places=3)

    def test_unreachable_hour_histogram_uses_the_callers_clock(self):
        """§26.7 时段分布：**钟点轴按传入的 `offset_min` 归格**，窗口跟着数据写。

        桶存的是 UTC。东八区的「夜里 12 点关机」落在 UTC 16:00 那一格，
        不传偏移就画在「下午 4 点」上——这张图唯一的用途是区分排班关机与随机掉线，
        轴错了整张图就是一个看起来合理的错结论。窗口也不能写死「180 天」：
        小时桶只留 30 天（§26.6），标题必须报实际跨度。
        """
        from netpulse.status_service import unreachable_hour_histogram

        with Session(self.engine) as session:
            switch = self._switch(session, name="夜关白天开", ip="10.255.8.15")
            session.commit()
            sid = switch["id"]
            # UTC 16:00 与 17:00 各一个不可达样本 = 东八区 00:00 与 01:00
            rows = [("1h", NOW - timedelta(hours=16), (1, 0, 0, 1)),
                    ("1h", NOW - timedelta(hours=15), (1, 0, 0, 1))]
            self._write_buckets(session, sid, rows)
            session.commit()

            east = unreachable_hour_histogram(session, sid, offset_min=480)
            self.assertEqual(east["counts"][0], 1, "UTC 16:00 应归到本机 0 点")
            self.assertEqual(east["counts"][1], 1, "UTC 17:00 应归到本机 1 点")
            self.assertEqual(sum(east["counts"]), 2)
            self.assertEqual(east["offset_min"], 480)

            utc = unreachable_hour_histogram(session, sid)
            self.assertEqual(utc["counts"][16], 1, "缺省按 UTC 归格")
            self.assertEqual(sum(utc["counts"]), 2)

            # 跨度由数据算出来：两个相邻小时桶 = 1 天
            self.assertEqual(east["days"], 1)
            self.assertEqual(east["buckets"], 2)
            self.assertTrue(east["from_at"].endswith("Z"))

            # 从来没有不可达样本的台：空图 + days=0，界面据此显示「这个窗口里没有」
            other = self._switch(session, name="一直在线", ip="10.255.8.16")
            session.commit()
            self._write_buckets(session, other["id"],
                                [("1h", NOW, (1, 1, 0, 0))])
            session.commit()
            empty = unreachable_hour_histogram(session, other["id"], offset_min=480)
            self.assertEqual(sum(empty["counts"]), 0)
            self.assertEqual(empty["days"], 0)
            self.assertIsNone(empty["from_at"])

    def test_load_absent_keeps_value_and_failed_read_writes_null(self):
        """§4.3.9 的「这轮没采的列，旧值保留」同样管着负载两列（P4，§26.6）。

        降频成 10 轮一次之后，一台的 `switch_status` 里有 9 轮是「没试过」，
        只有 1 轮真的读。若这 9 轮把列写成 NULL，页面上「CPU 32%」就会每十分钟
        闪一次空白——而 `switch_status` 是界面唯一的当前值来源。

        两种 NULL 必须分开：**没试** = `load_by_switch` 里没有这台（保留旧值）；
        **试过没读到** = 一条 `{"cpu": None}`（如实写 NULL，界面写「未采到」）。
        桶只累计非 NULL 的读数，所以失败的轮次也不会把 `cpu_samples` 灌水。
        """
        moment = NOW
        with Session(self.engine) as session:
            switch = self._switch(session, name="带负载机", ip="10.255.8.17")
            session.commit()
            sid = switch["id"]
            status_record_round(
                session, {sid: self._gate()}, {sid: "success"}, now=moment,
                period_sec=90, round_no=41,
                load_by_switch={sid: {"enabled": True, "cpu": 32, "mem": 61,
                                      "entity": 9}})
            # 第二轮：这台没到点，`load_by_switch` 里根本没有它
            status_record_round(session, {sid: self._gate()}, {sid: "success"},
                                now=moment + timedelta(seconds=90), period_sec=90,
                                round_no=42)
            session.commit()
            row = session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id == sid)).one()
            self.assertEqual((row.cpu_percent, row.mem_percent), (32, 61),
                             "没试的这一轮把上一次的真读数抹掉了")
            bucket = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == sid,
                SwitchStatusHistoryModel.granularity == "5m")).one()
            self.assertEqual(bucket.samples, 2, "两轮都该进可用性分母")
            self.assertEqual((bucket.cpu_sum, bucket.cpu_samples), (32, 1),
                             "降频轮次不该给负载样本数加一")

            # 第三轮：到点了，但整台读失败 → 如实写 NULL
            status_record_round(
                session, {sid: self._gate()}, {sid: "success"},
                now=moment + timedelta(seconds=180), period_sec=90, round_no=43,
                load_by_switch={sid: {"enabled": True, "cpu": None, "mem": None,
                                      "entity": None, "reason": "load_walk_failed"}})
            session.commit()
            session.refresh(row)
            self.assertIsNone(row.cpu_percent)
            self.assertIsNone(row.mem_percent)
            session.refresh(bucket)
            self.assertEqual((bucket.cpu_sum, bucket.cpu_samples), (32, 1))
            self.assertEqual(bucket.samples, 3)

    def test_stall_overrides_every_row(self):
        """D16：采集停摆时全部行降为「采样过期」，不许出现「全网离线」。"""
        from netpulse.status_service import list_status

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            record_sample(session, switch["id"], self._gate(), now=NOW, period_sec=90)
            session.commit()
            # NOW + 4 小时没有任何新样本：远超 2×P
            data = list_status(session, now=NOW + timedelta(hours=4), period_sec=90)
            rows = {row["id"]: row for row in data["switches"]}
            self.assertEqual(rows[switch["id"]]["display_state"], "stale")
            self.assertEqual(rows[switch["id"]]["state_label"], "采样过期")
            # 库里的 state 仍是观测事实，不许被覆盖
            self.assertEqual(rows[switch["id"]]["state"], "online")

    def test_series_and_probe_do_not_touch_buckets(self):
        """§26.2：单台手动探测**不写历史桶**，也不清 `collect_ok`。"""
        from netpulse.status_service import series as series_of

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            # record_round 自己会写采样（samples=门控结果），不要再手动写一次
            status_record_round(session, {switch["id"]: self._gate()},
                                {switch["id"]: "success"}, now=NOW, period_sec=90)
            session.commit()
            from netpulse.collect_worker import MemoryHostLock

            probed = probe_switch_status(
                session, operator=USER, switch_id=switch["id"], keys=self.keys,
                now=NOW + timedelta(minutes=1), lock=MemoryHostLock(),
                gate_fn=lambda cred, icmp=None: self._gate(state="snmp_down",
                                                           icmp_ok=True, snmp_ok=False,
                                                           rtt=5, error="snmp_get_failed"))
            session.commit()
            self.assertEqual(probed["state"], "snmp_down")
            row = session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id == switch["id"])).one()
            self.assertEqual(row.collect_ok, 1, "手动探测不许抹掉上一轮的采集结果")
            buckets = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"])).all()
            self.assertEqual(len(buckets), 1, "探测写历史桶就是污染分母")
            points = series_of(session, switch["id"], granularity="5m",
                               from_at=NOW - timedelta(minutes=5), to=NOW + timedelta(hours=1))
            self.assertEqual(len(points), 1)
            self.assertEqual(points[0]["samples"], 1)
            audits = self._audits(session, "switch.status_probe")
            self.assertTrue(any(a.target_id == str(switch["id"]) for a in audits))

    def test_probe_falls_back_to_memory_lock_when_redis_is_down(self):
        """§2.4「读可降级」在单台手动刷新这条路上的判据（2026-10-29 实点抓到）。

        这台开发机没起 Redis，而 `redis_client()` **是惰性的**（它自己的 docstring：
        连不上不抛）——只造客户端就永远拿不到 `None`，于是「Redis 不可用就回落进程内锁」
        那条注释里的判据从不成立，点一次「刷新这台」就是一个 503（界面还只说
        「nonce store」）。所以这里喂一个 **ping 会抛的客户端**：
        降级发生 → 拿到门控结果；不降级 → `RedisHostLock.try_acquire` 抛 `StoreDown`。
        """
        from unittest.mock import patch as _patch

        from netpulse.host_lock import MemoryHostLock

        class _Dead:
            def ping(self):
                raise ConnectionError("Connection refused")

        with Session(self.engine) as session:
            switch = self._switch(session, name="无Redis探测机", ip="10.255.8.18")
            session.commit()
            with _patch("netpulse.host_lock.redis_client", return_value=_Dead()), \
                    _patch("netpulse.host_lock.MemoryHostLock",
                           type("_Made", (MemoryHostLock,), {})), \
                    _patch.dict(os.environ, {"NETPULSE_HOST_LOCK": "redis"}):
                probed = probe_switch_status(
                    session, operator=USER, switch_id=switch["id"], keys=self.keys,
                    now=NOW, icmp=object(),
                    gate_fn=lambda cred, icmp=None: self._gate())
                session.commit()
            self.assertEqual(probed["state"], "online")
            row = session.scalars(select(SwitchStatusModel).where(
                SwitchStatusModel.switch_id == switch["id"])).one()
            self.assertEqual(row.state, "online", "降级的那一路也要把采样落库")

    def test_switch_public_no_longer_exposes_status(self):
        """D12 / §26.3：`switches.status` 恒真，不再回给前端。"""
        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            row = session.get(Switch, switch["id"])
            payload = switch_public(row)
            self.assertNotIn("status", payload)
            self.assertIn("collect_paused", payload)

    def test_rollup_hours_recomputes_whole_buckets_idempotently(self):
        """§26.6：重算整桶，不是增量加法——重跑一遍结果必须一样。"""
        from netpulse.status_rollup import (
            GRAN_1H,
            rollup_hours,
            rollup_days,
        )

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            base = datetime(2026, 10, 11, 8, 0, 0)
            record_sample(session, switch["id"], self._gate(), now=base, period_sec=90)
            record_sample(session, switch["id"], self._gate(), now=base + timedelta(minutes=1),
                          period_sec=90)
            record_sample(session, switch["id"],
                          self._gate(state="snmp_down", icmp_ok=True, snmp_ok=False, rtt=2),
                          now=base + timedelta(minutes=2), period_sec=90)
            session.commit()
            first = rollup_hours(session, now=base + timedelta(minutes=3), period_sec=90,
                                 horizon=timedelta(hours=2))
            self.assertGreaterEqual(first["written"], 1)
            bucket = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"],
                SwitchStatusHistoryModel.granularity == GRAN_1H)).one()
            self.assertEqual((bucket.samples, bucket.up_samples,
                              bucket.snmp_down_samples, bucket.state_changes),
                             (3, 2, 1, 1))
            # **重跑不得重复计数**：整桶重算的判据
            second = rollup_hours(session, now=base + timedelta(minutes=4), period_sec=90,
                                  horizon=timedelta(hours=2))
            self.assertEqual(second["written"], 0, "内容没变就不该写")
            session.refresh(bucket)
            self.assertEqual(bucket.samples, 3)
            day = rollup_days(session, now=base + timedelta(minutes=5), period_sec=90,
                              horizon=timedelta(days=2))
            self.assertGreaterEqual(day["written"], 1)
            daily = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"],
                SwitchStatusHistoryModel.granularity == "1d")).one()
            self.assertEqual(daily.samples, 3)

    def test_rollup_accepts_aware_now_from_beat(self):
        """生产入口传 aware UTC，桶列读出来是 naive——**滚动必须自己归一**。

        2026-10-30 beat 第一次真跑时，`max(first, hour_start(origin))` 当场抛
        `TypeError: can't compare offset-naive and offset-aware datetimes`，
        1h 滚动每天 144 次全失败。**本类其余用例全传 naive 常量，所以没抓到**；
        这条用例专门喂 aware `now`（反向用例）。
        """
        from netpulse.status_rollup import GRAN_1D, GRAN_1H, rollup_days, rollup_hours

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            base = datetime(2026, 10, 11, 8, 0, 0)
            record_sample(session, switch["id"], self._gate(), now=base, period_sec=90)
            session.commit()
            aware = (base + timedelta(minutes=3)).replace(tzinfo=timezone.utc)
            first = rollup_hours(session, now=aware, period_sec=90,
                                 horizon=timedelta(hours=2))
            self.assertNotIn("error", first)
            hourly = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"],
                SwitchStatusHistoryModel.granularity == GRAN_1H)).one()
            self.assertEqual(hourly.samples, 1)
            day = rollup_days(session, now=aware, period_sec=90,
                              horizon=timedelta(days=2))
            self.assertNotIn("error", day)
            daily = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"],
                SwitchStatusHistoryModel.granularity == GRAN_1D)).one()
            self.assertEqual(daily.samples, 1)

    def test_rollup_does_not_zero_fill_devices_that_never_sampled(self):
        """§26.6 模块头第 2 条：从未采样的设备不补零桶——那会把「从未启用」
        伪装成「采了 0 次」。"""
        from netpulse.status_rollup import GRAN_1H, rollup_hours

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            rollup_hours(session, now=NOW, period_sec=90,
                         horizon=timedelta(hours=2))
            rows = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"],
                SwitchStatusHistoryModel.granularity == GRAN_1H)).all()
            self.assertEqual(rows, [])

    def test_cleanup_respects_each_granularity_retention(self):
        """5m 7 天 / 1h 30 天 / 1d 180 天；**180 天是硬上限**（§26.6）。"""
        from netpulse.status_rollup import cleanup

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()

            def bucket(granularity, age_days):
                return SwitchStatusHistoryModel(
                    switch_id=switch["id"], granularity=granularity,
                    bucket_at=NOW - timedelta(days=age_days), samples=1,
                    period_sec=90, up_samples=1, snmp_down_samples=0,
                    unreachable_samples=0, state_changes=0)

            expired = [bucket("5m", 8), bucket("1h", 31), bucket("1d", 181)]
            kept = [bucket("5m", 6), bucket("1h", 29), bucket("1d", 179)]
            for row in expired + kept:
                session.add(row)
            session.commit()
            result = cleanup(session, now=NOW)
            self.assertEqual(result["deleted"],
                             {"5m": 1, "1h": 1, "1d": 1})
            left = session.scalars(select(SwitchStatusHistoryModel).where(
                SwitchStatusHistoryModel.switch_id == switch["id"])).all()
            self.assertEqual(len(left), 3, "保留期内的行不许被带走")
            self.assertEqual({row.granularity for row in left}, {"5m", "1h", "1d"})

    def test_maintenance_records_task_runs(self):
        """§26.6：滚动与清理写 `task_runs`，「数据为什么没滚上去」按 task_name 查它。"""
        from netpulse.status_rollup import (
            TASK_CLEANUP,
            TASK_ROLLUP_1D,
            TASK_ROLLUP_1H,
            run_maintenance,
        )
        from netpulse.task_runs import ROUND_TASK

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            watermark = int(session.scalar(select(func.max(TaskRun.id))) or 0)
            run_maintenance(session, now=NOW, period_sec=90)
            session.commit()
            rows = list(session.scalars(
                select(TaskRun).where(TaskRun.id > watermark,
                                      TaskRun.task_name.in_(
                                          [TASK_ROLLUP_1H, TASK_ROLLUP_1D, TASK_CLEANUP]))))
            self.assertEqual({row.task_name for row in rows},
                             {TASK_ROLLUP_1H, TASK_ROLLUP_1D, TASK_CLEANUP})
            self.assertTrue(all(row.status == "ok" for row in rows))


class AlertChannelDmTests(DmFixture, unittest.TestCase):
    """告警通道的达梦往返（V7 §二十七）。表是 §7.4 第 24 张，早就有，008 之前没人写过。

    这里只守**只有真库才能证伪**的几件：CLOB 能存下密文、`enabled` 的布尔往返、
    列表不带明文、改 config 被拒、试发用库里那份配置且不改它。
    纯函数判据在 `tests/test_alert_digest.py`，两边不重复。
    """

    def _body(self, name="测试通道-运维群"):
        return {"name": name, "channel_type": "webhook",
                "url": "https://hooks.example.com/netpulse?token=s3cret",
                "method": "POST", "headers": {"X-Tenant": "ops"},
                "auth": {"username": "np", "password": "pw-1"},
                "secret": "shared-secret"}

    def test_create_persists_ciphertext_and_list_never_leaks(self):
        from netpulse.alert_channels import create_channel, list_channels

        with Session(self.engine) as session:
            created = create_channel(session, operator=USER, body=self._body(),
                                     keys=self.keys, now=NOW, ip_source="127.0.0.1")
            session.commit()
            row = session.get(AlertChannel, created["id"])
            # 落库的是密文，不是明文 JSON
            self.assertNotIn("hooks.example.com", row.config_json)
            self.assertNotIn("shared-secret", row.config_json)
            self.assertTrue(row.enabled)

            views = [view for view in list_channels(session, self.keys)
                     if view["id"] == created["id"]]
            self.assertEqual(len(views), 1)
            text = json.dumps(views[0], ensure_ascii=False)
            self.assertNotIn("s3cret", text)
            self.assertNotIn("/netpulse", text)
            self.assertEqual(views[0]["url_host"], "https://hooks.example.com")
            self.assertTrue(views[0]["has_auth"])
            self.assertTrue(views[0]["has_secret"])

    def test_wrong_key_marks_config_error_instead_of_failing_the_list(self):
        """换了 master.key 之后列表仍要打得开——否则连「哪些通道是好的」都看不到。"""
        from netpulse.alert_channels import create_channel, list_channels

        with Session(self.engine) as session:
            created = create_channel(session, operator=USER, body=self._body(),
                                     keys=self.keys, now=NOW, ip_source=None)
            session.commit()
            view = [item for item in list_channels(session, OTHER_KEYS)
                    if item["id"] == created["id"]][0]
            self.assertIsNotNone(view["config_error"])
            self.assertIsNone(view["url_host"])

    def test_update_rejects_config_changes(self):
        """改 URL 或换口令等于重建一条：静默忽略会让调用方以为改成功了。"""
        from netpulse.alert_channels import create_channel, update_channel
        from netpulse.errors import ApiError

        with Session(self.engine) as session:
            created = create_channel(session, operator=USER, body=self._body(),
                                     keys=self.keys, now=NOW, ip_source=None)
            session.commit()
            with self.assertRaises(ApiError) as ctx:
                update_channel(session, operator=USER, channel_id=created["id"],
                               body={"url": "https://other.example.com/x"},
                               keys=self.keys, now=NOW, ip_source=None)
            self.assertEqual(ctx.exception.message, "immutable_field")

            updated = update_channel(session, operator=USER, channel_id=created["id"],
                                     body={"enabled": False}, keys=self.keys,
                                     now=NOW, ip_source=None)
            session.commit()
            self.assertFalse(updated["enabled"])
            from netpulse.alert_channels import enabled_channels

            self.assertNotIn(created["id"],
                             [row.id for row in enabled_channels(session)])

    def test_test_endpoint_uses_the_saved_config_and_keeps_it(self):
        from netpulse.alert_channels import create_channel, test_channel

        seen = {}

        def sender(config, headers, body):
            seen["url"] = config["url"]
            seen["body"] = json.loads(body.decode("utf-8"))
            seen["signature"] = headers.get("X-NetPulse-Signature")
            return 200, None

        with Session(self.engine) as session:
            created = create_channel(session, operator=USER, body=self._body(),
                                     keys=self.keys, now=NOW, ip_source=None)
            session.commit()
            before = session.get(AlertChannel, created["id"]).config_json
            result = test_channel(session, operator=USER, channel_id=created["id"],
                                  keys=self.keys, now=NOW, ip_source=None,
                                  sender=sender)
            session.commit()
            self.assertTrue(result["ok"])
            self.assertEqual(seen["url"], "https://hooks.example.com/netpulse?token=s3cret")
            self.assertTrue(seen["body"]["sample"])
            self.assertEqual(seen["body"]["kind"], "netpulse.test")
            self.assertTrue(seen["signature"].startswith("sha256="))
            # 试发不改已保存配置
            self.assertEqual(session.get(AlertChannel, created["id"]).config_json, before)
            audits = self._audits(session, "alert_channel.test")
            self.assertEqual(len(audits), 1)
            self.assertNotIn("s3cret", audits[0].detail or "")

    def test_digest_run_writes_one_task_run_per_channel_and_dedupes(self):
        """真库上跑一次摘要：只发一次、第二次被去重、每个通道一条 `task_runs`。

        **门控结果直接构造**（同 `StatusStoreTests._gate`）：本用例不连设备，
        只验「库里那一行状态 → 载荷」和「第二遍被去重」。
        """
        from netpulse import alert_digest
        from netpulse.alert_channels import create_channel
        from netpulse.status_probe import (
            STATE_UNREACHABLE,
            TERMINAL_UNREACHABLE,
        )

        gate = GateResult(STATE_UNREACHABLE, False, None, False, None,
                          "icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应",
                          TERMINAL_UNREACHABLE)
        sent = []

        def sender(config, headers, body):
            sent.append(json.loads(body.decode("utf-8")))
            return 200, None

        class Redis:
            def __init__(self):
                self.store = {}

            def set(self, key, value, nx=False, ex=None):
                if nx and key in self.store:
                    return False
                self.store[key] = value
                return True

        with Session(self.engine) as session:
            switch = self._switch(session)
            session.commit()
            create_channel(session, operator=USER, body=self._body(),
                           keys=self.keys, now=NOW, ip_source=None)
            session.commit()
            # 一台在窗口内进入不可达
            record_sample(session, switch["id"], gate, now=NOW, period_sec=150)
            session.commit()
            watermark = int(session.scalar(select(func.max(TaskRun.id))) or 0)

            redis = Redis()
            first = alert_digest.run(session, now=NOW, period_sec=150,
                                     keys=self.keys, redis=redis, sender=sender,
                                     sleep=lambda _s: None)
            session.commit()
            self.assertEqual(first["channels"][0]["status"], "ok")
            self.assertEqual([event["type"] for event in sent[0]["events"]],
                             ["entered_bad"])

            second = alert_digest.run(session, now=NOW, period_sec=150,
                                      keys=self.keys, redis=redis, sender=sender,
                                      sleep=lambda _s: None)
            session.commit()
            self.assertEqual(second["channels"][0]["reason"], "duplicate")
            self.assertEqual(len(sent), 1)

            rows = list(session.scalars(select(TaskRun).where(
                TaskRun.id > watermark,
                TaskRun.task_name == alert_digest.TASK_NAME)))
            self.assertEqual([row.status for row in rows], ["ok", "skipped"])

    def test_stalled_is_not_reported_when_collection_is_deliberately_off(self):
        """**关掉不等于坏了**：`SNMP_COLLECT_ENABLED=0` 时「采集停摆」不该发。

        一期默认就是关的；不加这道门，试运行形态会每小时收到一条假故障。
        与 §27.9「人工停采不进异常事件」同一条口径：决定 ≠ 故障。

        `freshness` 直接替身成 `stale=True`——依赖真库的「最后一次成功采集」
        会让这条用例随现场状态变红，正是 A6 踩过的那个坑。
        """
        from unittest import mock

        from netpulse import alert_digest

        def events_with(flag: str):
            was = os.environ.get("SNMP_COLLECT_ENABLED")
            os.environ["SNMP_COLLECT_ENABLED"] = flag
            try:
                with Session(self.engine) as session:
                    with mock.patch.object(alert_digest, "freshness", return_value={
                            "stale": True, "last_collect_at": "2026-10-11T03:00:00Z",
                            "age_sec": 99999, "threshold_sec": 300}):
                        events, summary = alert_digest.collect_events(
                            session, now=NOW, period_sec=150)
                        return [event["type"] for event in events], summary
            finally:
                if was is None:
                    os.environ.pop("SNMP_COLLECT_ENABLED", None)
                else:
                    os.environ["SNMP_COLLECT_ENABLED"] = was

        types_off, summary_off = events_with("0")
        self.assertNotIn("collect_stalled", types_off)
        self.assertFalse(summary_off["collect_stalled"])
        self.assertFalse(summary_off["collect_enabled"])

        types_on, summary_on = events_with("1")
        self.assertIn("collect_stalled", types_on)
        self.assertTrue(summary_on["collect_stalled"])


class WriteAmplificationDmTests(DmFixture, unittest.TestCase):
    """逐设备轮询的写放大三项改造（2026-11-04，任务 1~3）在库里的形状。

    纯逻辑那一半在 `tests/test_write_amp.py` 与 `tests/test_settle_switch.py`，
    这里只钉**只有落库才看得见**的四件事：

    | # | 判据 | 松了的后果 |
    |---|---|---|
    | 1 | 非终端 sighting 不写 `device_ledger`，但 `switch_ports.mac_count` 照数、`unauthorized` 照出 | 收多了把告警也收掉（违反 AGENTS「告警照常产生」）；收少了写放大没解决（实测单次重写 275 行、非终端承载 96.6% 的 MAC） |
    | 2 | **位置在本台的行即使本轮只在干道被看到，也照旧复位 `miss_rounds`** | `P=150` 时阈值 3 轮，三轮后在线终端被写成 `offline` 并补一条假 `disappear` |
    | 3 | 去重占键**晚于幂等栅栏**、且与写库同生死 | 栅栏不过那次占了键 = 这一小时再没有这条告警（比重复一条糟得多） |
    | 4 | `poll_switch` 的接线：预读锁与结算都吃同一个灰度位、两处锁谓词同判据 | 2026-10-30 那类「漏传一个参数就静默失效、单测全绿」的同款形状 |
    """

    def setUp(self):
        super().setUp()
        # 灰度开关**不许被部署环境带进来的值影响**：本组用例直接调 `persist_switch`，
        # 不经过 `runtime_flags`，但接线用例要读 `poll_switch` 的源码文本，
        # 而 `poll_switch` 里用的是环境变量——所以这里把两个开关显式压成「关」。
        self._flag_was = {
            name: os.environ.get(name)
            for name in ("COLLECT_TERMINAL_ONLY_LEDGER", "COLLECT_EVENT_DEDUPE")}
        os.environ.pop("COLLECT_TERMINAL_ONLY_LEDGER", None)
        os.environ.pop("COLLECT_EVENT_DEDUPE", None)

    def tearDown(self):
        for name, value in self._flag_was.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        super().tearDown()

    # ---- 夹具 ----
    def _port(self, session, switch_id, ifindex, *, name, role):
        session.add(SwitchPort(
            switch_id=switch_id, port_ifindex=ifindex, port_name=name, role=role,
            admin_status="up", oper_status="up", mac_count=0, suspect_cascade=False,
            mac_count_threshold=5))
        session.flush()

    def _view(self, switch_id, ifindex, *, name, role):
        return PortState(switch_id=switch_id, port_ifindex=ifindex, role=role,
                         port_name=name)

    def _events(self, session, mac, kind=None):
        query = select(DetectionEvent).where(DetectionEvent.mac_address == mac)
        if kind:
            query = query.where(DetectionEvent.event_type == kind)
        return list(session.scalars(query))

    def _ledger(self, session, mac):
        """`device_ledger` 按 MAC 查一行（本组用例的主判据）。"""
        return session.scalars(
            select(DeviceLedger).where(DeviceLedger.mac_address == mac)).one_or_none()

    def _persist(self, session, switch_id, sightings, *, token, views,
                 rows=None, authorized=(), terminal_only=True, recent=None,
                 event_filter=None):
        """跑一遍「结算 → 落库」，绕开 SNMP 与 Celery。

        不直接调 `poll_switch` 是有意的：那一层的接线用 `test_poll_switch_wiring`
        钉源码，落库口径用这里钉库——**混在一起的话，任一半场坏掉都只剩一个红**。
        """
        settled = settle_switch(
            rows or [], sightings, switch_id, period_sec=150, ports=views,
            whitelisted=set(authorized), recent_switch_ids=recent,
            terminal_only=terminal_only)
        return settled, persist_switch(
            session, switch_id, settled, sightings=sightings, terminal="success",
            token=token, now=NOW, port_views=views, authorized=set(authorized),
            event_filter=event_filter)

    # ---- 任务 1 ----
    def test_non_terminal_sighting_writes_no_ledger_row_but_keeps_the_alert(self):
        with Session(self.engine) as session:
            sw = self._switch(session, name="接入-写放大", ip=IP_A)
            sid = int(sw["id"])
            self._port(session, sid, 9, name="GE0/0/9", role="uplink")
            session.commit()
            views = [self._view(sid, 9, name="GE0/0/9", role="uplink")]
            sightings = [Sighting(sid, 9, "GE0/0/9", "uplink", MAC)]
            settled, report = self._persist(session, sid, sightings, token="t1",
                                            views=views)
            session.commit()

            self.assertIsNone(self._ledger(session, MAC), "非终端的新 MAC 不该进台账")
            self.assertEqual(report["ledger_inserted"], 0)
            self.assertEqual(report["ledger_updated"], 0)
            self.assertEqual(report["ignored_non_terminal"], 1,
                             "计数代替写入——没有它就无法区分「收了」与「坏了」")
            events = self._events(session, MAC, "unauthorized")
            self.assertEqual(len(events), 1, "AGENTS：告警照常产生")
            self.assertEqual(events[0].detail, "uplink_only",
                             "reason 现在落进 detail，历史行不必再靠 switch_id IS NULL 反推")
            self.assertEqual(events[0].switch_id, None)
            port = session.scalars(select(SwitchPort).where(
                SwitchPort.switch_id == sid,
                SwitchPort.port_ifindex == 9)).one()
            self.assertEqual(int(port.mac_count), 1,
                             "计数仍按全部 sighting（级联判定要看上联口）")

    def test_row_located_here_is_still_refreshed_when_only_on_trunk(self):
        """**P0-1 的落库形状**：位置在本台、本轮只在干道被看到 → 照旧复位 `miss_rounds`。

        收掉这一支就是「三轮之后在线终端变离线 + 一条假 `disappear`」。
        """
        with Session(self.engine) as session:
            sw = self._switch(session, name="接入-写放大", ip=IP_A)
            sid = int(sw["id"])
            self._port(session, sid, 7, name="GE0/0/7", role="user")
            self._port(session, sid, 42, name="Eth-Trunk1", role="unknown")
            session.add(DeviceLedger(mac_address=MAC, current_switch_id=sid,
                                     current_port_ifindex=7, current_port_name="GE0/0/7",
                                     status="online", miss_rounds=2,
                                     last_seen=NOW - timedelta(minutes=30)))
            session.commit()
            views = [self._view(sid, 7, name="GE0/0/7", role="user"),
                     self._view(sid, 42, name="Eth-Trunk1", role="unknown")]
            sightings = [Sighting(sid, 42, "Eth-Trunk1", "unknown", MAC)]
            rows = ledger_for_switch(session, sid, {MAC})
            settled, report = self._persist(session, sid, sightings, token="t1",
                                            views=views, rows=rows)
            session.commit()

            row = self._ledger(session, MAC)
            self.assertEqual(int(row.miss_rounds), 0, "本台的行必须照常复位")
            self.assertEqual(row.status, "online")
            self.assertEqual(row.last_seen, NOW, "`last_seen` 要跟着刷新（还看得见它）")
            self.assertEqual(int(row.current_port_ifindex), 7, "位置不许被干道改写")
            self.assertEqual(report["ignored_non_terminal"], 0)
            self.assertEqual(report["ledger_updated"], 1)
            self.assertEqual(self._events(session, MAC, "offline"), [])

    def test_whitelisted_terminal_mac_still_gets_a_row(self):
        """白名单不改变「要不要建行」——终端位置照样建行，只是不出告警。"""
        with Session(self.engine) as session:
            sw = self._switch(session, name="接入-写放大", ip=IP_A)
            sid = int(sw["id"])
            self._port(session, sid, 7, name="GE0/0/7", role="user")
            session.commit()
            views = [self._view(sid, 7, name="GE0/0/7", role="user")]
            sightings = [Sighting(sid, 7, "GE0/0/7", "user", MAC)]
            self._persist(session, sid, sightings, token="t1", views=views,
                          authorized=(MAC,))
            session.commit()
            row = self._ledger(session, MAC)
            self.assertIsNotNone(row, "终端位置必须建行，白名单只免告警")
            self.assertTrue(bool(row.is_authorized))
            self.assertEqual(self._events(session, MAC, "unauthorized"), [])

    # ---- 任务 3：时序与去重 ----
    def test_event_filter_is_not_called_before_the_fence(self):
        """**栅栏不过就不许占键**：同一 token 的第二次落库必须一次都不调用去重。"""
        with Session(self.engine) as session:
            sw = self._switch(session, name="接入-写放大", ip=IP_A)
            sid = int(sw["id"])
            self._port(session, sid, 9, name="GE0/0/9", role="uplink")
            session.commit()
            views = [self._view(sid, 9, name="GE0/0/9", role="uplink")]
            sightings = [Sighting(sid, 9, "GE0/0/9", "uplink", MAC)]
            calls: list[int] = []

            def counting(events):
                calls.append(len(events))
                return events, 0

            self._persist(session, sid, sightings, token="same", views=views,
                          event_filter=counting)
            session.commit()
            _settled, second = self._persist(session, sid, sightings, token="same",
                                             views=views, event_filter=counting)
            session.commit()
            self.assertEqual(calls, [1], "第二次栅栏没过，去重一次都不许问")
            self.assertFalse(second["applied"])

    def test_dedupe_writes_one_row_per_hour_and_release_restores_it(self):
        class Fake:
            def __init__(self):
                self.strings: dict[str, str] = {}
                self.pipelined = 0

            def set(self, key, value, nx=False, ex=None):
                if nx and key in self.strings:
                    return False
                self.strings[key] = str(value)
                return True

            def delete(self, *keys):
                return sum(int(self.strings.pop(k, None) is not None) for k in keys)

            def pipeline(self):
                return _DedupePipe(self)

        redis = Fake()
        claims: list[str] = []
        with Session(self.engine) as session:
            sw = self._switch(session, name="接入-写放大", ip=IP_A)
            sid = int(sw["id"])
            self._port(session, sid, 7, name="GE0/0/7", role="user")
            session.commit()
            views = [self._view(sid, 7, name="GE0/0/7", role="user")]
            sightings = [Sighting(sid, 7, "GE0/0/7", "user", MAC)]

            def filter_settle(events):
                from netpulse import event_dedupe

                return event_dedupe.filter_events(redis, sid, events,
                                                  source="settle", claims=claims)

            self._persist(session, sid, sightings, token="t1", views=views,
                          event_filter=filter_settle)
            session.commit()
            self.assertEqual(len(self._events(session, MAC, "unauthorized")), 1)
            self.assertEqual(len(claims), 1)

            _settled, second = self._persist(session, sid, sightings, token="t2",
                                             views=views, event_filter=filter_settle)
            session.commit()
            self.assertEqual(len(self._events(session, MAC, "unauthorized")), 1,
                             "同一小时内不重复写")
            self.assertEqual(second["events_deduped"], 1)
            self.assertEqual(second["events"], 0)

            # 回滚路径：把键退回去，下一轮照常报（判据 2：占键与写库同生死）。
            from netpulse import event_dedupe

            self.assertEqual(event_dedupe.release(redis, claims), 1)
            _settled, third = self._persist(session, sid, sightings, token="t3",
                                            views=views, event_filter=filter_settle)
            session.commit()
            self.assertEqual(len(self._events(session, MAC, "unauthorized")), 2,
                             "退回之后不许把这一小时的告警吞掉")

    def test_mac_flap_is_never_deduped(self):
        """只去重 `unauthorized`；`mac_flap` 是状态变化，每轮都要留痕。"""
        class Fake:
            def __init__(self):
                self.strings: dict[str, str] = {}

            def set(self, key, value, nx=False, ex=None):
                if nx and key in self.strings:
                    return False
                self.strings[key] = str(value)
                return True

            def pipeline(self):
                return _DedupePipe(self)

        redis = Fake()
        with Session(self.engine) as session:
            sw = self._switch(session, name="接入-写放大", ip=IP_A)
            sid = int(sw["id"])
            self._port(session, sid, 7, name="GE0/0/7", role="user")
            session.commit()
            views = [self._view(sid, 7, name="GE0/0/7", role="user")]
            sightings = [Sighting(sid, 7, "GE0/0/7", "user", MAC)]

            def filter_settle(events):
                from netpulse import event_dedupe

                return event_dedupe.filter_events(redis, sid, events, source="settle")

            self._persist(session, sid, sightings, token="t1", views=views,
                          recent={MAC: {sid + 1}}, event_filter=filter_settle)
            session.commit()
            self.assertEqual(len(self._events(session, MAC, "mac_flap")), 1)
            self._persist(session, sid, sightings, token="t2", views=views,
                          recent={MAC: {sid + 1}}, event_filter=filter_settle)
            session.commit()
            self.assertEqual(len(self._events(session, MAC, "mac_flap")), 2,
                             "抖动不去重")

    # ---- 任务 1/2/3 的接线（源码文本级，和 `CollectTickWiringTests` 同一手法）----
    def test_poll_switch_wiring(self):
        """接线漏一条都是**静默失效**：2026-10-30 那次「漏传锁」单测全绿也看不出来。"""
        import inspect

        from netpulse import celery_app, collect_worker

        poll = inspect.getsource(collect_worker.poll_switch)
        self.assertIn("terminal_only=terminal_only", poll,
                      "结算与窗口必须吃同一个灰度位；漏传=开关形同不存在")
        self.assertIn("event_filter=_settle_event_filter", poll,
                      "settle 侧不去重 = 每个未授权 MAC 每轮还是两行里的第一行")
        self.assertIn("source=event_dedupe.SOURCE_DECISION", poll,
                      "决策侧那一行也必须去重，否则 < 100 行/分钟达不到")
        self.assertIn("terminal_macs", poll, "预读的锁集合要按终端位置收窄")
        self.assertIn("read_macs", poll,
                      "读窗口的集合 = 终端 sighting ∪ 本台现有行；少了后半截会把在线终端推进 miss_rounds")

        stored = inspect.getsource(persist_switch)
        self.assertIn("terminal_places", stored,
                      "两处 `ledger_rows_locked` 的谓词必须同判据（另一处在 poll_switch）")
        self.assertLess(stored.index('summary["applied"] = True'),
                        stored.index("event_filter(list"),
                        "去重必须晚于幂等栅栏")

        task = inspect.getsource(celery_app.poll_switch_task)
        # 2026-11-04 P1（死锁止血）把两条回滚路径合并成一处：`run_with_deadlock_retry`
        # 的 `on_rollback` 里——**LedgerRace 与一般异常都从同一个出口过**，
        # 再在 `on_final` 里 abort。所以现在是 1 处而不是 2 处。
        # 「每条回滚路径都退键」这条判据改由行为测试钉住：
        # `tests/test_deadlock_retry.py::PollTaskWiringTests`
        # （死锁重试 / 用尽 / LedgerRace 三种形状各断言一次 `event_dedupe.release` 的调用序列）。
        self.assertEqual(task.count("event_dedupe.release(client, dedupe_claims)"), 1,
                         "去重键必须在**唯一的**回滚出口释放；出现第二处等于绕过重试形状")
        self.assertIn("dedupe_claims.clear()", task,
                      "放完要清空，否则第二次尝试会重新占键而第一批键永久占位")

    def test_runtime_flags_default_is_off(self):
        """**默认关**：部署了新代码不等于改了行为，改行为要显式改 `/etc/netpulse.env`。"""
        from netpulse import runtime_flags

        self.assertFalse(runtime_flags.enabled_for(runtime_flags.TERMINAL_ONLY, 320))
        self.assertFalse(runtime_flags.enabled_for(runtime_flags.EVENT_DEDUPE, 320))


class _DedupePipe:
    """`event_dedupe.filter_events` 只用到 `set(nx=True, ex=...)` 与 `execute()`。"""

    def __init__(self, owner):
        self.owner = owner
        self.queue: list = []

    def set(self, key, value, nx=False, ex=None):
        self.queue.append((key, nx))
        return self

    def execute(self):
        out = []
        for key, nx in self.queue:
            if nx and key in self.owner.strings:
                out.append(False)
            else:
                self.owner.strings[key] = "1"
                out.append(True)
        return out
