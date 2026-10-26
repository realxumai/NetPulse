"""测 Redis 时钟与宿主机时间的偏差 / 是否回跳。只读，不改业务键。"""
from __future__ import annotations

import time

import redis

r = redis.Redis(host="127.0.0.1", port=6379, socket_timeout=3)
print("ping:", r.ping())

prev = None
jumps = []
for i in range(50):
    t = r.time()
    sec = t[0] + t[1] / 1e6
    host = time.time()
    diff = sec - host
    flag = ""
    if prev is not None and sec < prev - 0.001:
        jumps.append(round(prev - sec, 3))
        flag = f"  <-- 回跳 {prev - sec:.3f}s"
    print(f"{i:2d} redis={sec:.3f} host={host:.3f} diff={diff:+.3f}{flag}")
    prev = sec
    time.sleep(0.2)

print(f"\n回跳次数: {len(jumps)}  幅度: {jumps[:10]}")
# TTL 键行为
r.set("netpulse:clock_probe", "1", ex=75)
print("set ex=75 后 PTTL:", r.pttl("netpulse:clock_probe"))
time.sleep(1)
print("1s 后 PTTL:", r.pttl("netpulse:clock_probe"))
time.sleep(2)
print("3s 后 PTTL:", r.pttl("netpulse:clock_probe"))
r.delete("netpulse:clock_probe")
