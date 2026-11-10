"""「一键备份」批量任务的判据（V7 §30.10，2026-11-09）。

这里全部是**离线**用例：不连设备、不连达梦。`run_one` 的 SSH 与事务通过注入的
`runner` 替身绕过，测的是三件容易静默失效的事：

1. 在线筛选是不是与设备状态页同一把尺子（§30.9），跳过原因有没有分清楚；
2. 并发是不是真的被 `W` 卡住（批量 ≠ 77 条 SSH 一起打出去），峰值有没有如实记；
3. 一台失败会不会连坐、重复点击会不会起第二个批次、快照会不会被外部改坏。
"""

import inspect
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from netpulse import backup_batch as bb
from netpulse.errors import ApiError


def _now():
    return datetime.now(timezone.utc)


def _switch(sid, *, name=None, active=True, vendor="huawei", paused=False):
    return SimpleNamespace(id=sid, name=name or ("sw-%d" % sid),
                           is_active=active, vendor=vendor,
                           collect_paused=paused)


def _status(state, *, age_sec=0, now=None):
    return SimpleNamespace(state=state,
                           observed_at=(now or _now()) - timedelta(seconds=age_sec))


def _wait(batch_id, timeout=5.0):
    """等后台线程把状态推到终态；超时直接失败，不靠 sleep 猜。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snap = bb.snapshot(batch_id)
        if snap is not None and snap["state"] == bb.STATE_FINISHED:
            return snap
        time.sleep(0.01)
    raise AssertionError("批量任务没有在 %.1fs 内结束" % timeout)


class BaseBatchTest(unittest.TestCase):
    def setUp(self):
        bb.reset_for_tests()

    def tearDown(self):
        bb.reset_for_tests()


class SelectOnlineTests(unittest.TestCase):
    """在线只有一把尺子；跳过的每一台都要有归属，不能被悄悄并进「失联」。"""

    def test_three_way_and_exclusion_reasons(self):
        now = _now()
        switches = [
            _switch(1),                                  # 在线
            _switch(2),                                  # 新鲜但答话 unreachable
            _switch(3),                                  # 从未采到
            _switch(4),                                  # 样本过期（结论不知道）
            _switch(5, paused=True),                     # 采集暂停
            _switch(6, active=False),                    # 已停用
            _switch(7, vendor="cisco"),                  # 非华为
        ]
        statuses = {
            1: _status("online", now=now),
            2: _status("unreachable", now=now),
            4: _status("online", age_sec=9999, now=now),
            5: _status("online", now=now),
        }
        picked = bb.select_online(switches, statuses, now=now, threshold_sec=300)
        self.assertEqual([1], [t["switch_id"] for t in picked["targets"]])
        self.assertEqual(picked["scope"]["in_register"], 7)
        self.assertEqual(picked["scope"]["online"], 1)
        self.assertEqual(picked["scope"]["skipped"], 6)
        self.assertEqual(picked["scope"]["excluded"], {
            "offline": 1, "status_unknown": 2, "paused": 1,
            "inactive_or_non_huawei": 2,
        })

    def test_stale_online_sample_is_unknown_not_offline(self):
        """采样过期时说设备掉线是在编造结论（§30.9 同一条纪律）。"""
        now = _now()
        picked = bb.select_online(
            [_switch(9)], {9: _status("online", age_sec=3600, now=now)},
            now=now, threshold_sec=300)
        self.assertEqual([], picked["targets"])
        self.assertEqual(1, picked["scope"]["excluded"]["status_unknown"])
        self.assertEqual(0, picked["scope"]["excluded"]["offline"])

    def test_no_targets_still_returns_a_readable_scope(self):
        picked = bb.select_online([], {}, now=_now(), threshold_sec=300)
        self.assertEqual(0, picked["scope"]["online"])
        self.assertEqual(0, picked["scope"]["skipped"])


class ConcurrencyTests(BaseBatchTest):
    """`W` 是硬上限：峰值不许超过它，但多台时必须真的并行（不是退化成串行）。"""

    def test_peak_never_exceeds_configured_workers(self):
        lock = threading.Lock()
        state = {"active": 0, "peak": 0}

        def runner(sid):
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            time.sleep(0.04)
            with lock:
                state["active"] -= 1
            return {"stored": True, "size_bytes": 10, "checksum": "x"}

        started = bb.start(
            targets=[{"switch_id": i, "name": "sw-%d" % i} for i in range(12)],
            scope={}, concurrency=3, runner=runner, operator="admin")
        snap = _wait(started["batch_id"])
        self.assertEqual(3, started["concurrency"])
        self.assertLessEqual(state["peak"], 3, "实测 SSH 并发越过了上限")
        self.assertGreater(state["peak"], 1, "批量退化成了串行")
        self.assertEqual(state["peak"], snap["peak"], "界面看到的峰值必须是实测峰值")
        self.assertEqual(12, snap["done"])
        self.assertEqual(12, snap["stored"])
        self.assertEqual(0, snap["failed"])
        self.assertEqual(0, snap["active"])
        self.assertEqual(bb.STATE_FINISHED, snap["state"])
        self.assertIsNotNone(snap["finished_at"])

    def test_clamp_concurrency(self):
        self.assertEqual(bb.DEFAULT_CONCURRENCY, bb.clamp_concurrency(None))
        self.assertEqual(bb.DEFAULT_CONCURRENCY, bb.clamp_concurrency("abc"))
        self.assertEqual(bb.MIN_CONCURRENCY, bb.clamp_concurrency(0))
        self.assertEqual(bb.MIN_CONCURRENCY, bb.clamp_concurrency(-7))
        self.assertEqual(5, bb.clamp_concurrency(5))
        self.assertEqual(bb.MAX_CONCURRENCY, bb.clamp_concurrency(77))
        self.assertEqual(bb.MAX_CONCURRENCY, bb.clamp_concurrency(9999))


class ResultTests(BaseBatchTest):
    """逐台独立事务：一台炸了不影响其它台，结果要能定位到原因码。"""

    def test_failure_isolated_and_counters_consistent(self):
        def runner(sid):
            if sid == 2:
                raise ApiError(409, "device_unreachable")
            if sid == 4:
                raise RuntimeError("boom")
            return {"stored": sid != 3, "size_bytes": 12, "checksum": "z"}

        started = bb.start(
            targets=[{"switch_id": i, "name": "sw-%d" % i} for i in range(1, 6)],
            scope={}, concurrency=2, runner=runner, operator="admin")
        snap = _wait(started["batch_id"])
        self.assertEqual(5, snap["done"])
        self.assertEqual(2, snap["stored"])
        self.assertEqual(1, snap["unchanged"])
        self.assertEqual(2, snap["failed"])
        by_id = {item["switch_id"]: item for item in snap["items"]}
        self.assertEqual("device_unreachable", by_id[2]["code"])
        # 非预期异常只带异常类名，绝不把异常文本（可能含连接串）塞进界面。
        self.assertEqual("batch_internal", by_id[4]["code"])
        self.assertEqual("RuntimeError", by_id[4]["message"])
        self.assertEqual(bb.UNCHANGED, by_id[3]["state"])
        self.assertEqual(12, by_id[1]["size_bytes"])
        for item in snap["items"]:
            self.assertIsNotNone(item["finished_at"])
            self.assertIsInstance(item["duration_sec"], float)

    def test_empty_batch_finishes_immediately(self):
        started = bb.start(targets=[], scope={}, concurrency=4,
                           runner=lambda sid: {}, operator="admin")
        snap = _wait(started["batch_id"])
        self.assertEqual(0, snap["total"])
        self.assertEqual(bb.STATE_FINISHED, snap["state"])


class TaskRegistryTests(BaseBatchTest):
    """重复点击、F5 接回进度、快照只读。"""

    def test_second_start_is_rejected_while_running(self):
        release = threading.Event()

        def runner(sid):
            release.wait(2.0)
            return {"stored": True, "size_bytes": 1, "checksum": "x"}

        first = bb.start(targets=[{"switch_id": 1, "name": "sw-1"}],
                         scope={}, concurrency=1, runner=runner, operator="admin")
        self.assertEqual(first["batch_id"], bb.running_id())
        with self.assertRaises(bb.BatchRunning) as ctx:
            bb.start(targets=[], scope={}, concurrency=1,
                     runner=runner, operator="admin")
        self.assertEqual(first["batch_id"], ctx.exception.batch_id)
        self.assertEqual(first["batch_id"], bb.current()["batch_id"])
        release.set()
        _wait(first["batch_id"])
        self.assertIsNone(bb.running_id())
        # 上一批结束后可以再起一批，不留「永远在跑」的锁。
        second = bb.start(targets=[], scope={}, concurrency=1,
                          runner=lambda sid: {}, operator="admin")
        _wait(second["batch_id"])

    def test_snapshot_is_a_deep_copy(self):
        started = bb.start(
            targets=[{"switch_id": 1, "name": "sw-1"}], scope={"online": 1},
            concurrency=1, runner=lambda sid: {"stored": True}, operator="admin")
        snap = bb.snapshot(started["batch_id"])
        snap["done"] = 999
        snap["items"][0]["name"] = "改坏了"
        snap["scope"]["online"] = -1
        again = bb.snapshot(started["batch_id"])
        self.assertNotEqual(999, again["done"])
        self.assertEqual("sw-1", again["items"][0]["name"])
        self.assertEqual(1, again["scope"]["online"])
        self.assertNotIn("_finished_mono", again)
        _wait(started["batch_id"])

    def test_unknown_batch_and_registry_cap(self):
        self.assertIsNone(bb.snapshot("does-not-exist"))
        for n in range(bb.MAX_TASKS + 3):
            started = bb.start(targets=[], scope={}, concurrency=1,
                               runner=lambda sid: {}, operator="admin")
            _wait(started["batch_id"])
        self.assertLessEqual(len(bb._TASKS), bb.MAX_TASKS)
        # 最近一次必须还在（F5 接回进度靠它）。
        self.assertEqual(started["batch_id"], bb.current()["batch_id"])


class WiringTests(unittest.TestCase):
    """源码级 ratchet：批量路径必须真的把超时放宽并复用单台备份语义。"""

    def test_conn_timeout_is_forwarded_to_ssh(self):
        from netpulse import running_config, services

        self.assertIn(
            "conn_timeout=conn_timeout",
            inspect.getsource(services.backup_switch_config),
            "批量备份显式传的 30 秒建链超时没有传到读配置函数")
        self.assertIn(
            "conn_timeout=conn_timeout or 20",
            inspect.getsource(running_config.fetch_running_config),
            "读配置没有接受 conn_timeout，慢固件会假失联")

    def test_verification_clock_is_unconditional(self):
        """§30.11：内容未变也必须刷新 `last_backup_time`。

        这条被写成「只在新增版本行时刷新」时，能力自检页会把一键备份「没变动」
        的设备全标超龄——纯函数测试发现不了，必须在源码层钉住。
        """
        import re

        from netpulse import services

        src = inspect.getsource(services.backup_switch_config)
        self.assertIn("switch.last_backup_time = now", src)
        # 只钉真正的条件语句，注释里说明「不能这么写」的话不算违规。
        self.assertIsNone(
            re.search(r"^\s*if\s+saved\[.stored.\]", src, re.M),
            "核实时刻被写成「只在新增版本行时刷新」")

    def test_batch_endpoints_are_on_protected_router(self):
        import os
        import sys

        from cryptography.fernet import Fernet
        from netpulse.httpapi import create_app
        from netpulse.stores import FileReplicaStore, MemoryNonce

        sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
        from asgi_support import call
        from test_asgi_smoke import _effective_routes

        key = Fernet.generate_key()
        app = create_app(engine=object(), nonce=MemoryNonce(),
                         replicas=FileReplicaStore(os.devnull),
                         master_keys=[Fernet(key)], master_raw=key)
        paths = {getattr(r, "path", "") for r in _effective_routes(app)}
        wanted = {
            "/api/v1/config-backups:batch",
            "/api/v1/config-backups:batch/current",
            "/api/v1/config-backups:batch/{batch_id}",
        }
        self.assertTrue(wanted <= paths, "新端点没挂上：%s" % sorted(wanted - paths))
        for route in _effective_routes(app):
            if getattr(route, "path", "") in wanted:
                self.assertTrue(
                    getattr(route, "dependencies", None)
                    or getattr(getattr(route, "dependant", None), "dependencies", None),
                    "%s 漏挂统一鉴权" % route.path)
        # 不带 Bearer 真打一次：401 证明鉴权依赖真的生效，且路由能走完注册链。
        for method, path in (("POST", "/api/v1/config-backups:batch"),
                             ("GET", "/api/v1/config-backups:batch/current"),
                             ("GET", "/api/v1/config-backups:batch/1")):
            status, _, _ = call(app, method=method, path=path,
                                body=b"{}" if method == "POST" else b"")
            self.assertEqual(401, status, "%s %s 没被会话鉴权挡住" % (method, path))


class VerificationClockTests(unittest.TestCase):
    """真实 SQLite 跑一次单台备份：内容未变 → 不插行，但核实时刻要刷新。

    这是 §30.11 判据的**数据来源**。`switches.last_backup_time` 一旦停更，
    能力自检页就再也分不出「21 天没改过配置」和「21 天没核对过配置」。
    """

    def test_unchanged_config_refreshes_clock_but_keeps_version_time(self):
        from unittest import mock

        from sqlalchemy import create_engine, func, select
        from sqlalchemy.orm import Session
        from sqlalchemy.pool import StaticPool

        from netpulse import services
        from netpulse.db import utcnow
        from netpulse.models import Base, ConfigBackup, Switch

        engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                               poolclass=StaticPool)
        Base.metadata.create_all(engine)
        try:
            # 必须是一份通过 `config_problem()` 的完整配置：缺 return / interface
            # 时 `apply_link_fields` 会抛 ConfigReadError，整台事务回滚。
            text = ("sysname sw-1\n#\ninterface GigabitEthernet0/0/1\n"
                    " port link-type access\n#\nreturn\n")
            seeded = utcnow() - timedelta(days=21)
            with Session(engine) as session:
                sw = Switch(name="sw-1", ip_address="198.51.100.1",
                            vendor="huawei", is_active=True,
                            last_backup_time=seeded)
                session.add(sw)
                session.flush()
                sid = sw.id
                session.add(ConfigBackup(
                    switch_id=sid, content=text,
                    checksum=services.checksum_of(text),
                    size_bytes=len(text.encode("utf-8")), created_at=seeded))
                session.commit()
            checked = utcnow()
            with mock.patch.object(services, "_probe_credentials", return_value={}), \
                    mock.patch.object(services, "fetch_running_config",
                                      return_value=text):
                with Session(engine) as session:
                    result = services.backup_switch_config(
                        session, operator="admin", switch_id=sid,
                        keys=[], now=checked)
                    session.commit()
            self.assertFalse(result["stored"], "内容相同不该新增版本行")
            with Session(engine) as session:
                self.assertEqual(
                    session.scalar(select(func.count()).select_from(ConfigBackup)),
                    1, "判重失效：插入了重复备份行")
                self.assertEqual(session.get(Switch, sid).last_backup_time, checked,
                                 "内容未变也必须刷新核实时刻")
                self.assertEqual(session.get(ConfigBackup, 1).created_at, seeded,
                                 "核实不许改写版本时间（伪造备份）")
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
