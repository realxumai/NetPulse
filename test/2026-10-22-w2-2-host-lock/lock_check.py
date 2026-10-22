"""W2-2 真机验证（第二版）：用**真 Redis** 验跨进程锁与跨进程轮次号。

**修正第一版脚本的错**：第一版在第 1 项里 `a` 拿到 3172 之后没释放，
后面 `d.try_acquire(3172)` 实际返回 False（没检查返回值），
于是「续租失败」被误读成代码坏了。**每个 try_acquire 的返回值都要断言。**
"""
import sys, time
from pathlib import Path
sys.path.insert(0, r"D:\test\NetPulse\backend")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from netpulse.host_lock import RedisHostLock, Renewer, next_round_seq, redis_client, LOCK_TTL_SEC
from netpulse.collect_worker import DegradableHostLock, MemoryHostLock

client = redis_client()
print("PING:", client.ping())
for sid in (111, 3172, 99999):
    client.delete(f"netpulse:hostlock:{sid}")
client.delete("netpulse:round_seq")

fails = []
def check(label, got, want):
    ok = got == want
    if not ok:
        fails.append(label)
    print(f"  {'OK ' if ok else 'FAIL'} {label}: {got!r}（应为 {want!r}）")

print("\n=== 1. 两个「进程」抢同一台设备 ===")
a = RedisHostLock(client); b = RedisHostLock(client)
check("A 拿 111", a.try_acquire(111), True)
check("B 拿 111（应失败）", b.try_acquire(111), False)
check("A 拿 3172", a.try_acquire(3172), True)
check("B 拿 3172（应失败）", b.try_acquire(3172), False)
a.release(111); a.release(3172)
check("A 释放后 B 拿 111", b.try_acquire(111), True)
b.release(111)

print("\n=== 2. 释放时不删别人的锁 ===")
c = RedisHostLock(client)
check("C 拿 99999", c.try_acquire(99999), True)
client.set("netpulse:hostlock:99999", "other-process", ex=LOCK_TTL_SEC)
c.release(99999)
check("别人的锁还在", client.get("netpulse:hostlock:99999"), b"other-process")
client.delete("netpulse:hostlock:99999")

print("\n=== 3. 续租（先确认拿到锁） ===")
d = RedisHostLock(client)
check("D 拿 3172", d.try_acquire(3172), True)
print("  续租前 TTL:", client.ttl("netpulse:hostlock:3172"))
time.sleep(1.2)
check("续租成功", d.renew(3172), True)
print("  续租后 TTL:", client.ttl("netpulse:hostlock:3172"), "（应回到 75）")
d.release(3172)

print("\n=== 4. 续租线程（独立任务） ===")
e = RedisHostLock(client)
renewer = Renewer(e, interval_sec=0.5)
renewer.start()
check("E 拿 111", e.try_acquire(111), True)
renewer.track(111)
time.sleep(1.6)
print("  续租中 TTL:", client.ttl("netpulse:hostlock:111"), "（应 ≥ 73，说明没掉到 0）")
renewer.stop(); renewer.untrack(111); e.release(111)

print("\n=== 5. 跨进程轮次号 ===")
check("INCR 连三次", [next_round_seq(client) for _ in range(3)], [1, 2, 3])
client.delete("netpulse:round_seq")
check("清键后重新开始", next_round_seq(client), 1)

print("\n=== 6. Redis 不可用时的降级 ===")
class Broken:
    def set(self, *a, **k): raise ConnectionError("down")
    def get(self, *a, **k): raise ConnectionError("down")
    def eval(self, *a, **k): raise ConnectionError("down")
deg = DegradableHostLock(redis_lock=RedisHostLock(Broken()), memory_lock=MemoryHostLock())
check("读侧（采集）可降级", deg.try_acquire(111), True)
check("写侧（阻断）必须拒绝", deg.try_acquire_for_write(111), False)
check("降级已记下", deg.degraded, True)

for sid in (111, 3172, 99999):
    client.delete(f"netpulse:hostlock:{sid}")
client.delete("netpulse:round_seq")
print("\n测试键已清理")
print("\n=== 结论 ===")
print("全部通过" if not fails else f"失败项: {fails}")
