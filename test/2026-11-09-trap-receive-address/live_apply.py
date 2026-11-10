"""§30.14 线上验收：真 HTTP 打刚重启的 netpulse-api，把接收地址设进去。

与 `backend_e2e.py` 的区别：那发在独立进程里用 `main.build()`，设置文件指向
临时目录、审计是空操作；这一发走**线上 8080**，会真实写
`backend/.runtime/app_settings.json` 与一行 `audit_logs`——这正是「把地址补上」
这个动作的落点。地址由命令行传入，脚本不硬编码现场地址（留档纪律）。

用法（会话 token 必须在同一次调用里生成并使用，/tmp 会被回收）：
  cd /opt/test/NetPulse/backend && .venv/bin/python \
      ../test/2026-11-09-trap-receive-address/live_apply.py <IPv4>

只读检查不加参数：`live_apply.py --check`
"""
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, "/opt/test/NetPulse/backend")
from netpulse.auth import issue_session  # noqa: E402
from netpulse.main import load_master  # noqa: E402

BASE = "http://127.0.0.1:8080"
PATH = "/api/v1/settings/trap-receive-address"
token = issue_session("admin", load_master(), datetime.now(timezone.utc))


def request(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"})
    def decode(raw):
        # 首页是 HTML，不是 JSON；别让「顺手探一下首页」把整发验收炸掉。
        try:
            return json.loads(raw or b"{}")
        except (ValueError, UnicodeError):
            return {"_text": (raw or b"")[:80].decode("utf-8", "replace")}

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, decode(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, decode(exc.read())


failures = []


def check(label, ok, extra=""):
    print(("OK   " if ok else "FAIL ") + label + (" — " + extra if extra else ""))
    if not ok:
        failures.append(label)


status, home = request("GET", "/")
# 首页是 HTML，不是 JSON；这里只关心它没 500。
status, payload = request("GET", PATH)
check("GET 设置端点 200（新进程已加载端点）", status == 200,
      str(status) + " " + str(payload.get("message", "")))
before = payload.get("data", {})
print("     写入前：" + json.dumps(before, ensure_ascii=False))

if len(sys.argv) > 1 and sys.argv[1] != "--check":
    address = sys.argv[1]
    status, payload = request("POST", PATH, {"address": address, "confirm": True})
    after = payload.get("data", {})
    check("POST 保存 200", status == 200,
          str(status) + " " + str(payload.get("message", "")))
    check("来源=网页设置 / 地址一致",
          after.get("source") == "web" and after.get("address") == address,
          json.dumps(after, ensure_ascii=False)[:200])
    status, payload = request("GET", PATH)
    check("重读仍一致", payload.get("data", {}).get("address") == address)
    status, cap = request("GET", "/api/v1/switch-capabilities")
    data = cap.get("data", {})
    check("能力端点同步（判据同源）",
          status == 200 and data.get("receive_address") == address
          and data.get("receive_address_source") == "web",
          "rows=" + str(len(data.get("rows", []))))
    check("能力端点无回落警示", data.get("receive_address_warning") is None,
          str(data.get("receive_address_warning")))
    print("     写入后：" + json.dumps(payload.get("data", {}), ensure_ascii=False))
else:
    print("     --check：只做只读检查，未写入")

print("\n" + (("失败 %d 条：%s" % (len(failures), "、".join(failures)))
              if failures else "全部通过（线上端点，未连设备、未下发命令）"))
sys.exit(1 if failures else 0)
