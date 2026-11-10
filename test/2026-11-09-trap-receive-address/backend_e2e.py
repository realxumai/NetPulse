"""§30.14 后端端到端：真 app + 真达梦库（只读）+ 真会话 + ASGI 真打一次。

单测用的是 SQLite 内存库；这里用生产同款 `main.build()`，走完整中间件 /
鉴权 / 达梦查询，确认三件事接在同一根线上：

  POST /api/v1/settings/trap-receive-address  -> 网页设置落盘
  GET  /api/v1/settings/trap-receive-address  -> 读到同一值 + 来源
  GET  /api/v1/switch-capabilities           -> 判据用的也是同一值

**隔离**：设置文件指向临时目录、审计替换成空操作，所以这发不改线上设置、
不在 audit_logs 留幻影行、不连设备、不下发命令。真正写入线上由运维网页或
`curl` POST 完成（见 NOTES.md）。

用法：cd /opt/test/NetPulse/backend && .venv/bin/python \
    ../test/2026-11-09-trap-receive-address/backend_e2e.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend", "tests"))

from asgi_support import call  # noqa: E402
from netpulse import app_settings, services, switch_capability as sc  # noqa: E402
from netpulse.auth import issue_session  # noqa: E402
from netpulse.main import build, load_master  # noqa: E402

TMP = tempfile.TemporaryDirectory()
app_settings.SETTINGS_PATH = Path(TMP.name) / "app_settings.json"
services._audit = lambda *a, **kw: None  # 审计不进真库

PATH = "/api/v1/settings/trap-receive-address"
app = build()
token = issue_session("admin", load_master(), datetime.now(timezone.utc))
headers = {"authorization": "Bearer " + token}

failures = []


def check(label, ok, extra=""):
    print(("OK   " if ok else "FAIL ") + label + (" — " + extra if extra else ""))
    if not ok:
        failures.append(label)


def request(method, path=PATH, body=None):
    raw = json.dumps(body).encode("utf-8") if body is not None else b""
    status, _, payload = call(app, method=method, path=path, body=raw,
                              headers=headers)
    try:
        return status, json.loads(payload or b"{}")
    except ValueError:
        return status, {}


# 1. 初始：env 未配、文件不存在 ⇒ unset（如实说未配置，不折成空串）
status, payload = request("GET")
check("GET 200", status == 200, str(status))
check("初始来源 unset", payload.get("data", {}).get("source") == "unset",
      json.dumps(payload.get("data", {}), ensure_ascii=False)[:180])

# 2. 两个闸门：不确认不写、非法地址不写
status, payload = request("POST", body={"address": "192.127.32.11"})
check("无 confirm -> 400 settings_confirm",
      status == 400 and payload.get("message") == "settings_confirm",
      str(status) + " " + str(payload.get("message")))
status, payload = request("POST", body={"address": "999.1.1.1", "confirm": True})
check("非法 IPv4 -> 400 receive_address",
      status == 400 and payload.get("message") == "receive_address",
      str(status) + " " + str(payload.get("message")))
check("两次拒绝都没落盘", not app_settings.SETTINGS_PATH.exists())

# 3. 写入：网页设置立即成为判据的唯一有效地址
status, payload = request("POST", body={"address": "192.127.32.11", "confirm": True})
data = payload.get("data", {})
check("POST 200 + source=web",
      status == 200 and data.get("source") == "web" and data.get("address") == "192.127.32.11",
      str(status) + " " + json.dumps(data, ensure_ascii=False)[:180])
check("updated_by 记录操作人", data.get("updated_by") == "admin", str(data.get("updated_by")))
check("文件真的写了", app_settings.SETTINGS_PATH.is_file())

status, payload = request("GET")
check("GET 重读到同一值", payload.get("data", {}).get("address") == "192.127.32.11")
check("判据模块读到同一值", sc.receive_address() == "192.127.32.11",
      str(sc.receive_address()))

# 4. 能力端点：真库 77 台 + 最新备份，判据用的必须是网页设置
status, payload = request("GET", path="/api/v1/switch-capabilities")
cap = payload.get("data", {})
check("能力端点 200", status == 200, str(status))
check("能力端点 receive_address 同步",
      cap.get("receive_address") == "192.127.32.11", str(cap.get("receive_address")))
check("能力端点 source=web", cap.get("receive_address_source") == "web",
      str(cap.get("receive_address_source")))
check("能力端点逐台数据未丢", len(cap.get("rows", [])) > 0,
      "rows=" + str(len(cap.get("rows", []))))
check("能力端点 warning 为空", cap.get("receive_address_warning") is None,
      str(cap.get("receive_address_warning")))

# 5. 文本判据：指向相符才「具备」，指向别处仍判残缺
cfg_ok = "\n".join([
    "snmp-agent sys-info version v3",
    # usm-user 不能省：判据要拿 securityname 与 target-host 对上（真机 .26 同款形态）
    "snmp-agent usm-user v3 u1 group nms01 authentication-mode sha2a-256 x privacy aes256 x",
    "snmp-agent group v3 nms01 privacy read-view HWview notify-view HWview",
    "snmp-agent trap enable",
    "snmp-agent target-host trap address udp-domain 192.127.32.11 params securityname u1 v3 privacy",
    "snmp-agent mib-view included HWview 1.3.6.1",
    "snmp-agent trap enable feature-name IFNET",
])
check("指向网页设置地址判具备",
      sc.trap_capability(cfg_ok, firmware="V200R010C00SPC600").state == sc.OK)
check("指向别处判残缺",
      sc.trap_capability(cfg_ok.replace("192.127.32.11", "10.9.9.9"),
                         firmware="V200R010C00SPC600").state == sc.PARTIAL)

# 6. 清除：回落未配置，能力端点跟着回到「指向未核」的降级口径
status, payload = request("POST", body={"address": "", "confirm": True})
check("清除 200 + source=unset",
      status == 200 and payload.get("data", {}).get("source") == "unset",
      str(status) + " " + json.dumps(payload.get("data", {}), ensure_ascii=False)[:160])
status, payload = request("GET", path="/api/v1/switch-capabilities")
check("清除后能力端点 receive_address=null",
      payload.get("data", {}).get("receive_address") is None,
      str(payload.get("data", {}).get("receive_address")))

TMP.cleanup()
print("\n" + (("失败 %d 条：%s" % (len(failures), "、".join(failures)))
              if failures else "全部通过（真库只读、未连设备、未下发命令）"))
sys.exit(1 if failures else 0)
