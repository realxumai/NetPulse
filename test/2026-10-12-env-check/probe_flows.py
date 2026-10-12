"""临时探针：走通一期界面用到的写入链路。用后即删。不打印任何口令原文。"""

import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8080"
TOKEN = None
SWITCH_IP = "10.255.9.11"
MAC = "aa:bb:cc:81:00:05"


def call(method, path, body=None, token=True):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json; charset=utf-8")
    if token and TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


def step(label, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + label + (" | " + extra if extra else ""))
    return ok


results = []

# 1. 登录
status, payload = call("POST", "/api/v1/session",
                       {"username": "admin", "password": "123456"}, token=False)
TOKEN = payload.get("data", {}).get("token") if isinstance(payload, dict) else None
if TOKEN is None and isinstance(payload, dict):
    TOKEN = payload.get("token")
results.append(step("登录 POST /session", status == 200 and bool(TOKEN), "status=%s" % status))

# 2. 错口令必须 401
status, _ = call("POST", "/api/v1/session",
                 {"username": "admin", "password": "wrong-password"}, token=False)
results.append(step("错口令 401", status == 401, "status=%s" % status))

# 3. 无 Token 必须 401
saved, TOKEN = TOKEN, None
status, _ = call("GET", "/api/v1/switches", token=False)
TOKEN = saved
results.append(step("无 Token 401", status == 401, "status=%s" % status))

# 4. 中文名登记华为
status, payload = call("POST", "/api/v1/switches", {
    "name": "验证机-核心",
    "ip_address": SWITCH_IP,
    "vendor": "huawei",
    "model": "S5735-L48T4S-A",
    "community": "public-secret",
    "ssh_username": "netadmin",
    "ssh_password": "ssh-secret-123",
})
created = payload.get("data", {}) if isinstance(payload, dict) else {}
sw_id = created.get("id")
results.append(step("登记华为 200 + 中文名不乱码",
                    status == 200 and created.get("name") == "验证机-核心",
                    "status=%s name=%r id=%s" % (status, created.get("name"), sw_id)))

# 5. 非华为必须 400（第一版只适配华为）
status, payload = call("POST", "/api/v1/switches", {
    "name": "不该存在", "ip_address": "10.255.9.99", "vendor": "cisco", "model": "C2960",
})
results.append(step("非华为 400", status == 400, "status=%s msg=%s" % (status, payload)))

# 6. 同 IP 重复登记必须 409
status, payload = call("POST", "/api/v1/switches", {
    "name": "重复机", "ip_address": SWITCH_IP, "vendor": "huawei", "model": "S5735",
})
results.append(step("同 IP 409", status == 409, "status=%s" % status))

# 7. 列表可见，且不回显凭证
status, payload = call("GET", "/api/v1/switches")
rows = payload.get("data", []) if isinstance(payload, dict) else []
blob = json.dumps(payload, ensure_ascii=False)
secret_free = ("public-secret" not in blob and "ssh-secret-123" not in blob
               and "snmp_community_encrypted" not in blob)
found = any(r.get("ip_address") == SWITCH_IP for r in rows)
results.append(step("列表可见且不回显凭证", status == 200 and found and secret_free,
                    "status=%s rows=%s" % (status, len(rows))))

# 8. 写端口角色
status, payload = call("POST", "/api/v1/switches/%s/ports" % sw_id, {
    "port_ifindex": 5, "port_name": "GigabitEthernet0/5", "role": "user",
})
results.append(step("写端口角色 200", status == 200, "status=%s msg=%s" % (status, payload)))

# 9. uplink 角色也要能写（白名单式护栏靠人工标注）
status, payload = call("POST", "/api/v1/switches/%s/ports" % sw_id, {
    "port_ifindex": 49, "port_name": "GigabitEthernet0/49", "role": "uplink",
})
results.append(step("写 uplink 角色 200", status == 200, "status=%s msg=%s" % (status, payload)))

# 10. 端口列表
status, payload = call("GET", "/api/v1/switches/%s/ports" % sw_id)
ports = payload.get("data", []) if isinstance(payload, dict) else []
results.append(step("端口列表 2 行", status == 200 and len(ports) == 2,
                    "status=%s rows=%s" % (status, len(ports))))

# 11. 白名单用界面 Token 开通
status, payload = call("POST", "/api/v1/whitelists", {
    "mac_address": MAC, "device_name": "验证终端", "source": "manual",
})
created_wl = payload.get("data", {}) if isinstance(payload, dict) else {}
results.append(step("白名单开通 200 + MAC 归一化",
                    status == 200 and created_wl.get("mac_address") == MAC,
                    "status=%s mac=%r" % (status, created_wl.get("mac_address"))))

# 12. 再开通同一条必须 409（幂等键冲突）
status, payload = call("POST", "/api/v1/whitelists", {
    "mac_address": MAC, "device_name": "验证终端", "source": "manual",
})
results.append(step("白名单重复开通 409", status == 409, "status=%s" % status))

# 13. 停用白名单
status, payload = call("PUT", "/api/v1/whitelists/%s/status" % MAC, {"status": "disabled"})
changed = payload.get("data", {}) if isinstance(payload, dict) else {}
results.append(step("白名单停用 200", status == 200 and changed.get("status") == "disabled",
                    "status=%s status=%s" % (status, changed.get("status"))))

# 14. 台账/告警/审计可读
for path in ("/api/v1/devices", "/api/v1/events", "/api/v1/audit-logs"):
    status, payload = call("GET", path)
    results.append(step("GET %s 200" % path, status == 200, "status=%s" % status))

# 15. 审计应记下本次写入（operator 取自 Token，不是请求体）
status, payload = call("GET", "/api/v1/audit-logs")
logs = payload.get("data", []) if isinstance(payload, dict) else []
actions = {row.get("action") for row in logs}
operators = {row.get("username") for row in logs}
results.append(step("审计含写入且 operator=admin",
                    status == 200 and "admin" in operators and len(logs) > 1,
                    "actions=%s" % sorted(a for a in actions if a)))

# 16. 副本数向导预览不写键
status, before = call("GET", "/api/v1/wizard/replicas/current")
status2, preview = call("POST", "/api/v1/wizard/replicas", {
    "confirm": False, "replicas": 5, "period_sec": 60,
})
status3, after = call("GET", "/api/v1/wizard/replicas/current")
results.append(step("向导未确认不写入",
                    before == after and status2 in (200, 400),
                    "preview=%s before=%s after=%s" % (status2, before, after)))

# 17. 未确认保存必须 400
status, payload = call("POST", "/api/v1/wizard/replicas", {
    "confirm": False, "replicas": 5, "period_sec": 60,
})
results.append(step("未勾选确认 400", status == 400, "status=%s" % status))

# 18. 一期禁止的阻断/解除/trunk 路由必须不存在。
# 用路由集合断言，与 test_app.test_routes_stay_in_phase1 同款口径。
# 注意：直接发请求会得到 405（未匹配的路径落到静态 mount，StaticFiles 拒绝非 GET），
# 那不等于路由存在，所以以路由表为准。
from netpulse.httpapi import create_app  # noqa: E402
from netpulse.stores import FileReplicaStore, MemoryNonce  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

_key = Fernet.generate_key()
_probe_app = create_app(engine=object(), nonce=MemoryNonce(),
                         replicas=FileReplicaStore("/dev/null"),
                         master_keys=[Fernet(_key)], master_raw=_key)
paths = {getattr(route, "path", "") for route in _probe_app.routes}
for banned in ("/api/v1/external/ports/unblock",
               "/api/v1/external/ops/trunk-vlan:apply",
               "/api/v1/external/ops/trunk-vlan:dry-run",
               "/api/v1/switches/{switch_id}/shutdown",
               "/api/v1/switches/{switch_id}/ports/{port_ifindex}/block"):
    results.append(step("一期无路由 %s" % banned, banned not in paths))
# 反向：一期该有的路由必须在
for required in ("/api/v1/switches", "/api/v1/devices",
                 "/api/v1/events", "/api/v1/audit-logs",
                 "/api/v1/whitelists", "/api/v1/session/password"):
    results.append(step("路由存在 %s" % required, required in paths))

print("-" * 60)
print("合计 %d 项，通过 %d 项" % (len(results), sum(results)))
raise SystemExit(0 if all(results) else 1)
