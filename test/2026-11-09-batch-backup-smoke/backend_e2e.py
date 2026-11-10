"""「一键备份」端到端验收：真 app + 真库 + 真会话 + 假 SSH（2026-11-09）。

浏览器被沙箱的 4GB `ulimit -v` 卡死（chrome 连 `data:` 页都 core dump），
所以这一发用 ASGI 直接打**生产同款 app**，走完整中间件 / 鉴权 / 达梦查询：

  POST /api/v1/config-backups:batch        -> 202 + batch_id
  GET  /api/v1/config-backups:batch/{id}   -> 逐帧过程状态，直到 finished
  GET  /api/v1/config-backups:batch/current -> F5 接回进度

只把 `backup_batch.run_one`（真正连设备那一步）换成假 runner，并把
`services._audit` 换成空操作：**不连任何交换机、不在审计表留幻影行**。
其余全是真的——在线集合是真的 77 台台账 + switch_status，并发池、锁、
状态机、序列化都是生产代码。

用法：cd /opt/test/NetPulse/backend && .venv/bin/python \
    ../test/2026-11-09-batch-backup-smoke/backend_e2e.py
"""

import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend", "tests"))

from asgi_support import call  # noqa: E402
from netpulse import backup_batch as bb  # noqa: E402
from netpulse import services  # noqa: E402
from netpulse.auth import issue_session  # noqa: E402
from netpulse.main import build, load_master  # noqa: E402

# —— 只替换「连设备」与「写审计」两处，避免污染现场 ——
_real_audit = services._audit
services._audit = lambda *a, **kw: None


def fake_run_one(switch_id, **kwargs):
    """模拟一台设备的读取结果：多数不变、少数新存、2 台按既有错误码失败。"""
    time.sleep(0.02)
    if switch_id % 31 == 0:
        from netpulse.errors import ApiError
        raise ApiError(409, "device_unreachable")
    return {
        "switch_id": switch_id,
        "stored": switch_id % 7 == 0,
        "size_bytes": 4096,
        "checksum": "fake%08d" % switch_id,
    }


bb.run_one = fake_run_one
bb.reset_for_tests()

app = build()
token = issue_session("admin", load_master(), datetime.now(timezone.utc))
headers = {"authorization": "Bearer " + token}

failures = []


def check(label, ok, extra=""):
    print(("OK   " if ok else "FAIL ") + label + (" — " + extra if extra else ""))
    if not ok:
        failures.append(label)


def request(method, path, body=b""):
    status, _, raw = call(app, method=method, path=path, body=body,
                          headers=headers)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        payload = {}
    return status, payload


# 1. 只读端点：当前在线集合（真库）
status, payload = request("GET", "/api/v1/config-backups:batch/current")
scope = (payload.get("data") or {}).get("scope") or {}
check("current 200", status == 200, str(status))
check("current 返回真实在册/在线台数",
      scope.get("in_register", 0) > 0 and "online" in scope,
      json.dumps(scope, ensure_ascii=False))
check("current 无历史批次时 task=null",
      (payload.get("data") or {}).get("task") is None)

# 2. 起批次：202 + batch_id，并发数被 clamp
status, payload = request(
    "POST", "/api/v1/config-backups:batch",
    json.dumps({"concurrency": 999}).encode())
data = payload.get("data") or {}
check("POST 202", status == 202, str(status))
check("并发被后端 clamp 到 8", data.get("concurrency") == 8,
      str(data.get("concurrency")))
check("目标 = current 的在线台数", data.get("total") == scope.get("online"),
      "%s vs %s" % (data.get("total"), scope.get("online")))
bid = data.get("batch_id")
check("返回 batch_id", bool(bid), str(bid))

# 3. 重复点击判重（不写第二条审计）
status2, payload2 = request("POST", "/api/v1/config-backups:batch", b"{}")
check("重复点击 409 batch_running",
      status2 == 409 and payload2.get("message") == "batch_running",
      "%s %s" % (status2, payload2.get("message")))

# 4. 逐帧轮询：观察 running -> finished、峰值、计数守恒
frames = []
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    st, body = request("GET", "/api/v1/config-backups:batch/" + bid)
    snap = body.get("data") or {}
    frames.append(snap)
    if snap.get("state") == "finished":
        break
    time.sleep(0.15)
last = frames[-1]
check("轮询看到 running 中间帧",
      any(f.get("state") == "running" for f in frames),
      "frames=%d" % len(frames))
check("终态 finished", last.get("state") == "finished", str(last.get("state")))
check("done == total", last.get("done") == last.get("total"),
      "%s/%s" % (last.get("done"), last.get("total")))
check("计数守恒 stored+unchanged+failed == total",
      sum(last.get(k, 0) for k in ("stored", "unchanged", "failed")) == last.get("total"))
check("实测峰值 <= 并发上限", 0 < last.get("peak", 0) <= last.get("concurrency", 0),
      "peak=%s W=%s" % (last.get("peak"), last.get("concurrency")))
check("终态 active 归零", last.get("active") == 0, str(last.get("active")))
check("逐台结果条数 == total", len(last.get("items", [])) == last.get("total"))
check("失败台带既有错误码",
      any(i.get("code") == "device_unreachable" for i in last.get("items", [])),
      "failed=%s" % last.get("failed"))
check("快照不含内部字段",
      all(not k.startswith("_") for k in last))

# 5. F5 接回：current 返回最近批次
status, payload = request("GET", "/api/v1/config-backups:batch/current")
cur = (payload.get("data") or {}).get("task") or {}
check("current 接回最近批次", cur.get("batch_id") == bid, str(cur.get("batch_id")))
check("接回的是终态", cur.get("state") == "finished", str(cur.get("state")))

# 6. 未知批次 404
status, payload = request("GET", "/api/v1/config-backups:batch/not-exist")
check("未知批次 404", status == 404 and payload.get("message") == "batch_not_found",
      str(status))

# 7. 新批次可以再起（判重锁已释放）
status, payload = request(
    "POST", "/api/v1/config-backups:batch",
    json.dumps({"concurrency": 2}).encode())
check("上一批结束后可再起", status == 202, str(status))
second = (payload.get("data") or {}).get("batch_id")
if second:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        _, body = request("GET", "/api/v1/config-backups:batch/" + second)
        if (body.get("data") or {}).get("state") == "finished":
            break
        time.sleep(0.15)

services._audit = _real_audit
bb.reset_for_tests()
print("\n" + ("失败 %d 条：%s" % (len(failures), "、".join(failures))
              if failures else "全部通过（真库只读 + 假 SSH，未连任何交换机）"))
sys.exit(1 if failures else 0)
