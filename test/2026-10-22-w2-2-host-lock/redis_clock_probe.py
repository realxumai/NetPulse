import sys, time
from pathlib import Path
sys.path.insert(0, r"D:\test\NetPulse\backend")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from netpulse.host_lock import redis_client
client = redis_client()
KEY = "netpulse:clockprobe"
client.delete(KEY)
client.set(KEY, "x", ex=300)
print("=== 连读 20 秒 PTTL（看是平滑衰减还是突变） ===")
prev_p = None
prev_t = None
for i in range(40):
    p = client.pttl(KEY)
    now = time.time()
    if prev_p is None:
        print(f"  t={i*0.5:4.1f}s  PTTL={p:>7}ms  存在=True")
    else:
        drop = prev_p - p
        elapsed = (now - prev_t) * 1000
        print(f"  t={i*0.5:4.1f}s  PTTL={p:>7}ms  存在={p > 0}  本机过了 {elapsed:6.0f}ms 而 PTTL 少了 {drop:6d}ms")
    prev_p, prev_t = p, now
    if p < 0:
        break
    time.sleep(0.5)
print("\n=== Redis TIME vs 本机 ===")
t = client.time()
print("  Redis:", t)
print("  本机 :", int(time.time()), " 差:", t["seconds"] - int(time.time()), "秒")
info = client.info("server")
print("  uptime_in_seconds:", info.get("uptime_in_seconds"), " expired_keys:", client.info("stats").get("expired_keys"))
client.delete(KEY)
