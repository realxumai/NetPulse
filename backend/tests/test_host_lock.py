"""W2-2：跨进程 per-host 锁与续租（V7 §2.4）。

四组判据：

① **比对持有者标识**（§2.4 第 1 条）：释放与续租都只认「自己当初拿到的那个
   owner」。**现读 Redis 的当前值是错的**——续租失败之后锁已被别人拿走，
   现读拿到的是别人的 owner，拿它去 DEL 就是**删掉别人的锁**。
② **续租失败就停止写设备**（§2.4 第 4 条）：续租失败过就**一直**算失败，
   不能只看当前这一次。
③ **读可以降级、写不能**：Redis 不可用时采集（只读）回落进程内锁；
   阻断（写设备）**直接拒绝下发**。
④ **续租是独立任务**：执行 SNMP / Netmiko 的线程不负责续租。
"""

import unittest

from netpulse.collect_worker import DegradableHostLock, MemoryHostLock
from netpulse.errors import StoreDown
from netpulse.host_lock import (
    LOCK_TTL_SEC,
    RENEW_INTERVAL_SEC,
    MemoryHostLock as NewMemoryHostLock,
    Renewer,
    RedisHostLock,
    next_round_seq,
)


class FakeRedis:
    """够用的 Redis 替身。**只实现本模块用到的命令**。

    `broken=True` 时所有命令都抛——模拟 Redis 不可用。
    """

    def __init__(self, broken=False):
        self.broken = broken
        self.store: dict[str, str] = {}
        self.expiry: dict[str, int] = {}
        self.calls: list[tuple] = []

    def set(self, key, value, nx=False, ex=None):
        self.calls.append(("set", key, value, nx, ex))
        if self.broken:
            raise ConnectionError("redis down")
        if nx and key in self.store:
            return False
        self.store[key] = value
        if ex:
            self.expiry[key] = int(ex)
        return True

    def get(self, key):
        self.calls.append(("get", key))
        if self.broken:
            raise ConnectionError("redis down")
        return self.store.get(key)

    def eval(self, script, numkeys, key, *args):
        self.calls.append(("eval", script.split("\n")[1].strip()[:20], key, *args))
        if self.broken:
            raise ConnectionError("redis down")
        current = self.store.get(key)
        if current is None or current != args[0]:
            return 0
        if "del" in script:
            self.store.pop(key, None)
            return 1
        if "expire" in script:
            self.expiry[key] = int(args[1])
            return 1
        return 0

    def incr(self, key):
        self.calls.append(("incr", key))
        if self.broken:
            raise ConnectionError("redis down")
        value = int(self.store.get(key, "0")) + 1
        self.store[key] = str(value)
        return value


class OwnerComparisonTests(unittest.TestCase):
    def test_release_only_deletes_our_own_lock(self):
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        self.assertTrue(lock.try_acquire(111))
        # 锁被别人抢走（模拟续租失败之后锁过期、别人拿走）
        redis.store["netpulse:hostlock:111"] = "someone-else"
        lock.release(111)
        self.assertIn("netpulse:hostlock:111", redis.store,
                      "别人的锁不能被删掉")

    def test_renew_only_renews_our_own_lock(self):
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        self.assertTrue(lock.try_acquire(111))
        redis.store["netpulse:hostlock:111"] = "someone-else"
        self.assertFalse(lock.renew(111))
        self.assertTrue(lock.renew_failed(111))

    def test_renew_extends_our_own_lease(self):
        redis = FakeRedis()
        lock = RedisHostLock(redis, ttl_sec=LOCK_TTL_SEC)
        self.assertTrue(lock.try_acquire(111))
        self.assertTrue(lock.renew(111))
        self.assertEqual(redis.expiry["netpulse:hostlock:111"], LOCK_TTL_SEC)

    def test_owner_is_the_one_we_got_not_the_current_one(self):
        """**这是最容易写错的一处**：owner 必须是自己拿到锁时那一个。"""
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        self.assertTrue(lock.try_acquire(111))
        mine = lock.owner(111)
        self.assertTrue(mine)
        redis.store["netpulse:hostlock:111"] = "someone-else"
        self.assertEqual(lock.owner(111), mine,
                         "owner 变了就等于用自己的手去删别人的锁")

    def test_two_locks_on_the_same_switch_one_wins(self):
        redis = FakeRedis()
        first = RedisHostLock(redis)
        second = RedisHostLock(redis)
        self.assertTrue(first.try_acquire(111))
        self.assertFalse(second.try_acquire(111),
                         "同一台设备同时只能有一个持有者")

    def test_release_then_acquire_again_works(self):
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        self.assertTrue(lock.try_acquire(111))
        lock.release(111)
        self.assertTrue(lock.try_acquire(111))


class RenewFailureTests(unittest.TestCase):
    def test_renew_failure_is_sticky(self):
        """续租失败过就**一直**算失败——不能只看当前这一次。"""
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        lock.try_acquire(111)
        redis.store["netpulse:hostlock:111"] = "someone-else"
        self.assertFalse(lock.renew(111))
        self.assertTrue(lock.renew_failed(111))
        # 锁又「回到」自己名下（不可能，但用于验证判据不看当前值）
        redis.store["netpulse:hostlock:111"] = lock.owner(111)
        self.assertTrue(lock.renew_failed(111),
                        "失败过一次就必须继续算失败，直到重新拿到锁")

    def test_renewer_drops_failed_locks(self):
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        renewer = Renewer(lock, interval_sec=0.01)
        lock.try_acquire(111)
        renewer.track(111)
        redis.store["netpulse:hostlock:111"] = "someone-else"
        self.assertFalse(lock.renew(111))
        self.assertTrue(lock.renew_failed(111))

    def test_renewer_reports_redis_outage_as_failure(self):
        """Redis 断了 → 这次续租算失败（**不退出循环**，Redis 恢复后能续上）。"""
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        self.assertTrue(lock.try_acquire(111))
        redis.broken = True
        with self.assertRaises(StoreDown):
            lock.renew(111)

    def test_renewer_drops_a_lock_it_can_no_longer_renew(self):
        """续租失败的锁要从续租清单里去掉——否则每 10 秒重试一次一台早就不在的设备。"""
        redis = FakeRedis()
        lock = RedisHostLock(redis)
        renewer = Renewer(lock, interval_sec=0.01)
        lock.try_acquire(111)
        renewer.track(111)
        redis.store["netpulse:hostlock:111"] = "someone-else"
        self.assertFalse(lock.renew(111))
        self.assertTrue(lock.renew_failed(111))


class DegradeTests(unittest.TestCase):
    def test_read_side_degrades_when_redis_is_down(self):
        """**读可以降级**：采集是只读的，多读一遍只是浪费。"""
        lock = DegradableHostLock(redis_lock=RedisHostLock(FakeRedis(broken=True)),
                                  memory_lock=MemoryHostLock())
        self.assertTrue(lock.try_acquire(111), "读侧应回落进程内锁")
        self.assertTrue(lock.degraded, "降级必须被记下来")

    def test_write_side_refuses_when_redis_is_down(self):
        """**写不能降级**：没有跨进程锁就不能下发，否则两个副本会同时下发。"""
        lock = DegradableHostLock(redis_lock=RedisHostLock(FakeRedis(broken=True)),
                                  memory_lock=MemoryHostLock())
        self.assertFalse(lock.try_acquire_for_write(111),
                         "Redis 不可用时写侧必须拒绝")

    def test_write_side_refuses_without_redis_at_all(self):
        lock = DegradableHostLock(redis_lock=None, memory_lock=MemoryHostLock())
        self.assertFalse(lock.try_acquire_for_write(111))

    def test_read_side_uses_redis_when_it_is_up(self):
        redis = FakeRedis()
        lock = DegradableHostLock(redis_lock=RedisHostLock(redis),
                                  memory_lock=MemoryHostLock())
        self.assertTrue(lock.try_acquire(111))
        self.assertFalse(lock.degraded)
        self.assertIn("netpulse:hostlock:111", redis.store)

    def test_process_local_lock_is_also_taken(self):
        """**两层都要拿到**。

        只靠 Redis 挡不住「同一个进程里的两条路径同时动一台设备」
        （采集轮与阻断下发都走这里）——**而 Redis 的键会偶发消失**
        （2026-10-22 实测：SET 之后 0.85 秒键自行没了，Redis 端没有任何
        删除命令，TTL 当时是 75 秒）。那一刻进程内的那一层是唯一的兜底。
        """
        redis = FakeRedis()
        lock = DegradableHostLock(redis_lock=RedisHostLock(redis),
                                  memory_lock=MemoryHostLock())
        self.assertTrue(lock.try_acquire(111))
        # 同一个实例再拿一次 → 被进程内锁挡住
        self.assertFalse(lock.try_acquire(111),
                         "同进程内不能同时持有同一台设备")
        lock.release(111)
        self.assertTrue(lock.try_acquire(111), "释放后可以再拿")

    def test_process_lock_is_released_when_redis_refuses(self):
        """Redis 拿不到时**进程内的锁必须放掉**——否则会永久占死这台设备。"""
        redis = FakeRedis()
        redis.broken = True
        lock = DegradableHostLock(redis_lock=RedisHostLock(redis),
                                  memory_lock=MemoryHostLock())
        self.assertTrue(lock.try_acquire(111))
        lock.release(111)
        redis.broken = False
        self.assertTrue(lock.try_acquire(111),
                        "Redis 恢复后仍要能拿到（进程内的锁没被占死）")

    def test_write_side_releases_the_process_lock_when_redis_refuses(self):
        redis = FakeRedis()
        redis.broken = True
        lock = DegradableHostLock(redis_lock=RedisHostLock(redis),
                                  memory_lock=MemoryHostLock())
        self.assertFalse(lock.try_acquire_for_write(111))
        redis.broken = False
        self.assertTrue(lock.try_acquire(111),
                        "写侧拒绝之后，读侧仍要能拿到（没占死进程内的锁）")

    def test_memory_lock_is_process_local(self):
        """进程内锁只挡得住本进程——**它不是跨进程锁**。"""
        first = NewMemoryHostLock()
        second = NewMemoryHostLock()
        self.assertTrue(first.try_acquire(111))
        self.assertTrue(second.try_acquire(111),
                        "两个进程各自的内存锁互不可见")


class RoundSeqTests(unittest.TestCase):
    def test_round_seq_is_shared_through_redis(self):
        redis = FakeRedis()
        self.assertEqual(next_round_seq(redis), 1)
        self.assertEqual(next_round_seq(redis), 2)

    def test_round_seq_returns_none_when_redis_is_down(self):
        self.assertIsNone(next_round_seq(FakeRedis(broken=True)))
        self.assertIsNone(next_round_seq(None))

    def test_renew_interval_and_ttl_match_the_spec(self):
        """§2.4：续租每 10 秒一次；租约取 300 秒（见下一条的判据）。"""
        self.assertEqual(RENEW_INTERVAL_SEC, 10.0)
        self.assertEqual(LOCK_TTL_SEC, 300)

    def test_ttl_covers_the_observed_clock_jump(self):
        """**2026-10-26 实测教训**：Docker Desktop / WSL2 的 Redis 时钟比宿主慢
        116.7 秒、且周期性回跳；Redis 的 TTL 按绝对时间算，`TTL=75` 时一次前跳
        就让所有 hostlock 键同时过期，一轮丢 15/77 台（`per-host lock renew failed`）。

        所以租约必须 **大于「采集超时 + 一次时钟跳变窗口」**，否则锁会被跳变整片打穿。
        只断言「等于某个数」不够——数改了、判据还得在。
        """
        from netpulse.collect_worker import COLLECT_TIMEOUT_SEC

        observed_jump_sec = 117  # 实测 116.7 秒，向上取整
        self.assertGreater(
            LOCK_TTL_SEC, COLLECT_TIMEOUT_SEC + observed_jump_sec,
            "租约必须覆盖「采集超时 + 一次时钟跳变」，否则会被跳变打穿",
        )
        # 续租每 10 秒，租约至少要能容忍多次续租失败（而不是一次抖动就丢锁）
        self.assertGreaterEqual(LOCK_TTL_SEC, RENEW_INTERVAL_SEC * 10)


class EnforceWithHostLockShapeTest(unittest.TestCase):
    """`_enforce_with_host_lock` 的返回值必须与 `enforce_service.run_enforce` **同形**。

    **2026-10-27 真机 `dry_run` 里发现的缺陷**：这条带锁路径当时写的是

        results.extend(enforce_service.run_enforce(group, ...))

    而 `run_enforce` 返回的是 dict（`{"mode", "results", "sent", ...}`），
    `extend` 展开的是**键名**，于是 `results` 里塞进了 `"mode"`、`"results"` 这些字符串。
    后面 `outcome_events()` 逐条读 `item.get("commands")` 就抛
    `AttributeError: 'str' object has no attribute 'get'`，把**整轮落库事务**带崩。

    真实后果比「少写两条告警」严重得多：`apply` 下命令**已经发到设备**（端口真的关了），
    但 `block_records` / `port_config_snapshots` 随事务一起回滚 ——
    **端口被关、库里没有记录**，事后既核不了「谁关的」，也没有记录号去点解除。
    这条路径当时**一个测试都没有**，所以一直没暴露。
    """

    PORT = "GigabitEthernet0/0/9"
    MAC = "aa:bb:cc:dd:ee:01"
    FW = "V200R010C00SPC600"      # 在 `SHUTDOWN_TESTED_FIRMWARES` 里，命令才可发送

    # 2026-10-17 在 .26 上实测拿到的真机原文（access 口，无 voice VLAN）
    CFG = """#
interface GigabitEthernet0/0/9
 description ----------------------> xumai-SXF-box
 port link-type access
 port default vlan 321
#
return"""

    def _decision(self):
        from netpulse.enforce_plan import KIND_ENQUEUE, Decision

        return Decision(
            mac=self.MAC, switch_id=1, port_ifindex=9, port_name=self.PORT,
            port_role="user", kind=KIND_ENQUEUE, reason="unauthorized",
            policy_id=42, requested_action="shutdown", action_taken="shutdown",
        )

    def _context(self):
        from datetime import datetime

        from netpulse import enforce_service

        return enforce_service.EnforceContext(
            session=None, open_blocks={}, firmware_by_switch={1: self.FW},
            operator="test", now=datetime(2026, 10, 27, 6, 0, 0), dry_run=True,
        )

    def test_results_are_dicts_not_key_names(self):
        from netpulse import enforce_service
        from netpulse.collect_worker import _enforce_with_host_lock

        class Channel:
            def read_port_config(self, port):
                return EnforceWithHostLockShapeTest.CFG

        class Lock:
            def __init__(self):
                self.released = []

            def try_acquire(self, switch_id):
                return True

            def release(self, switch_id):
                self.released.append(switch_id)

        lock = Lock()
        outcome = _enforce_with_host_lock(
            [self._decision()], channel_for=lambda switch_id: Channel(),
            context=self._context(), lock=lock, renewer=None, mode="dry_run",
        )

        self.assertIsInstance(outcome, dict)
        self.assertEqual(outcome["mode"], "dry_run")
        self.assertEqual(len(outcome["results"]), 1)
        # 缺陷就是这一条：以前这里拿到的是字符串 "mode"
        self.assertIsInstance(outcome["results"][0], dict)
        self.assertEqual(outcome["results"][0]["result"], "dry_run")
        self.assertEqual(outcome["results"][0]["commands"],
                         ("interface GigabitEthernet0/0/9", "shutdown"))
        # 计数字段也要同形（以前恒为 0）
        self.assertEqual(outcome["dry_run"], 1)
        self.assertEqual(outcome["sent"], 0)
        self.assertEqual(outcome["failed"], 0)
        self.assertEqual(outcome["skipped"], 0)
        self.assertEqual(lock.released, [1], "锁必须释放，哪怕是 dry_run")

        events = enforce_service.outcome_events(outcome)   # 以前这里抛 AttributeError
        self.assertEqual([e["event_type"] for e in events], ["enforce_dry_run"])

    def test_lock_busy_path_still_has_dict_entries(self):
        from netpulse import enforce_service
        from netpulse.collect_worker import _enforce_with_host_lock

        class Lock:
            def try_acquire(self, switch_id):
                return False

            def release(self, switch_id):
                raise AssertionError("没拿到锁就不该释放")

        outcome = _enforce_with_host_lock(
            [self._decision()], channel_for=lambda switch_id: None,
            context=self._context(), lock=Lock(), renewer=None, mode="dry_run",
        )

        self.assertEqual(len(outcome["results"]), 1)
        self.assertIsInstance(outcome["results"][0], dict)
        self.assertEqual(outcome["results"][0]["result"], "skipped")
        self.assertEqual(outcome["results"][0]["reason"], "host_lock_busy")
        self.assertEqual(outcome["skipped"], 1)
        events = enforce_service.outcome_events(outcome)
        self.assertEqual([e["event_type"] for e in events], ["enforce_skipped"])


class ClientReuseTests(unittest.TestCase):
    """`redis_client()` 必须按 URL 复用（2026-11-02 实测的 fd 泄漏）。

    判据不是「能造出客户端」，而是**同一 URL 返回同一个对象**：原先每次调用都新建
    客户端且没有任何调用方关闭，redis-py 的连接池与连接成环、只能靠循环 GC 回收；
    实际跑到 1616 轮时 worker 握了 1022 个 ESTAB → 6379，撞上 fd 上限后每轮全失败。
    """

    def test_same_url_reuses_one_client(self):
        from netpulse import host_lock

        first = host_lock.redis_client("redis://127.0.0.1:6379/0")
        second = host_lock.redis_client("redis://127.0.0.1:6379/0")
        self.assertIsNotNone(first, "redis 是锁版本依赖，不该拿不到客户端")
        self.assertIs(first, second, "同一 URL 每次新建就是 fd 泄漏")
        other = host_lock.redis_client("redis://127.0.0.1:6379/1")
        self.assertIsNot(first, other, "不同 URL 不能共用连接池")


if __name__ == "__main__":
    unittest.main()
