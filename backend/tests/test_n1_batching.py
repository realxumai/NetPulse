"""§30.28 D4：N+1 群批量化的 query 次数断言（非连库，sqlite 内存库）。

六处批量化里，最容易回退成 N+1 的几处用 SQLAlchemy event 数 SQL 执行次数钉住。
只要有人把批查改回循环内单查，这里立刻红。

覆盖：
- `dispatch_due`：N 台候选只发 **1 条** Switch 查询（不是 N 条 `session.get`）；
- `drift_announced`：M 条 open_block 只发 **1 条** block_drift 查询（不是 M 条 LIKE）；
- `_neighbor_name_map`：K 个邻居名只发 **1 条** Switch 查询（不是 K 条）。
"""

import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from netpulse.models import Base, DetectionEvent, Switch

NOW = datetime(2026, 11, 11, 0, 0, tzinfo=timezone.utc)


def _sqlite():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


class _QueryCounter:
    def __init__(self, engine):
        self.count = 0
        self.statements = []

        def _on_execute(conn, cursor, statement, parameters, context, executemany):
            self.count += 1
            self.statements.append(statement)

        event.listen(engine, "before_cursor_execute", _on_execute)
        self._off = lambda: event.remove(engine, "before_cursor_execute", _on_execute)

    def stop(self):
        self._off()


class DispatchDueBatchingTests(unittest.TestCase):
    def test_many_candidates_single_switch_query(self):
        from netpulse.collect_shell import dispatch_due

        engine = _sqlite()
        self.addCleanup(engine.dispose)
        with Session(engine) as session:
            for i in range(8):
                session.add(Switch(name=f"s{i}", ip_address=f"10.0.0.{i}",
                                   vendor="huawei", is_active=True))
            session.commit()

        counter = _QueryCounter(engine)

        class _Sched:
            def heartbeat(self): pass
            def reap(self): return []
            def inflight_ids(self): return []
            def due_ids(self, limit): return list(range(1, 9))[:limit]
            def remove(self, sid): pass
            def claim(self, sid, lease_sec): return None  # 都 claim 失败，只验查询数
            def abort(self, c): pass

        from netpulse.collect_health import device_lease_sec
        orig = device_lease_sec
        import netpulse.collect_health as ch
        ch.device_lease_sec = lambda *a, **k: 300
        try:
            with Session(engine) as session:
                dispatch_due(session=session, schedule=_Sched(), limit=8,
                             period_sec=150, enqueue=lambda c: None)
        finally:
            ch.device_lease_sec = orig
            counter.stop()

        switch_queries = [s for s in counter.statements
                          if "FROM switches" in str(s)]
        self.assertEqual(len(switch_queries), 1,
                         f"8 台候选只应发 1 条 Switch 查询，实际 {len(switch_queries)}")


class DriftAnnouncedBatchingTests(unittest.TestCase):
    def test_many_open_blocks_single_query(self):
        from netpulse.enforce_service import drift_announced

        engine = _sqlite()
        self.addCleanup(engine.dispose)
        with Session(engine) as session:
            for i in range(5):
                session.add(DetectionEvent(
                    event_type="block_drift", mac_address=f"aa:bb:cc:00:00:0{i}",
                    switch_id=1, port_ifindex=10 + i,
                    detail=f"snapshot_id={100 + i} x", created_at=NOW))
            session.commit()

        class _Rec:
            def __init__(self, sid):
                self.snapshot_id = sid

        open_blocks = {(1, 10 + i): _Rec(100 + i) for i in range(5)}
        counter = _QueryCounter(engine)
        with Session(engine) as session:
            out = drift_announced(session, open_blocks)
        counter.stop()

        drift_queries = [s for s in counter.statements
                         if "detection_events" in str(s)]
        self.assertEqual(len(drift_queries), 1,
                         f"5 条 open_block 只应发 1 条 block_drift 查询，实际 {len(drift_queries)}")
        self.assertEqual(len(out), 5)


class NeighborNameMapBatchingTests(unittest.TestCase):
    def test_many_names_single_query(self):
        from netpulse.collect_worker import _neighbor_name_map

        engine = _sqlite()
        self.addCleanup(engine.dispose)
        with Session(engine) as session:
            for i in range(6):
                session.add(Switch(name=f"peer-{i}", ip_address=f"10.1.0.{i}",
                                   vendor="huawei", is_active=True))
            session.commit()

        names = [f"peer-{i}" for i in range(6)]
        counter = _QueryCounter(engine)
        with Session(engine) as session:
            result = _neighbor_name_map(session, switch_id=999, names=names)
        counter.stop()

        switch_queries = [s for s in counter.statements
                          if "FROM switches" in str(s)]
        self.assertEqual(len(switch_queries), 1,
                         f"6 个邻居名只应发 1 条 Switch 查询，实际 {len(switch_queries)}")
        self.assertEqual(len(result), 6)


if __name__ == "__main__":
    unittest.main()
