"""人机界面下发入口的端到端冒烟（2026-11-07 P3）。

**为什么不用浏览器**：这一步要验的是「会话鉴权 + 服务层复用 + 状态机」，
不是渲染。前端的模板与交互由人眼验收，这里只钉接口事实：

1. 没有会话 → 401（不是 404，说明端点真的注册上了）；
2. 本会话的 dry-run 打到真设备（`.27`），拿到的是 `noop / target_present`
   ——**一条写命令都没有发**，因为设备上早就有那条 target-host；
3. 同一票据 apply → `409 nothing_to_apply`（全 noop 时不许入队）；
4. 查票 → `op_state=planned`，`result.items[0].state=noop`，`reason_text` 有中文指路。

用法（密码只走环境变量，不进命令行）：

    cd backend && NETPULSE_PASSWORD="$(cat ../dm8/netpulse.pwd)" \
      .venv/bin/python ../test/2026-11-07-trap-b4/ui_smoke.py

**这个脚本会连设备读配置**（只读三份原文），不会写设备、不会入队。
"""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

# 脚本放在 test/ 下，`netpulse` 包在 backend/ 里。约定是「在 backend/ 里跑这个脚本」，
# 所以把当前目录放进 sys.path（与 `__file__` 无关，别把脚本抄到别处再怨 import 失败）。
if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())

BASE = os.environ.get("NETPULSE_BASE", "http://127.0.0.1:8080")
SWITCH_ID = int(os.environ.get("NETPULSE_SWITCH_ID", "3172"))
TARGET = os.environ.get("NETPULSE_TRAP_TARGET", "192.127.32.11")
USER = os.environ.get("NETPULSE_TRAP_USER", "u1")
USERNAME = os.environ.get("NETPULSE_UI_USER", "admin")


def _session_token():
    from netpulse.auth import issue_session
    from netpulse.main import load_master

    return issue_session(USERNAME, load_master(), datetime.now(timezone.utc))


def _call(method, path, tok, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Authorization", "Bearer " + tok)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


def main() -> int:
    failures = []

    def check(label, ok, detail=""):
        print(("  OK   " if ok else "  FAIL ") + label + (("  — " + detail) if detail else ""))
        if not ok:
            failures.append(label)

    print("== 1. 无会话 ==")
    status, body = _call("POST", "/api/v1/ops/trap-target:dry-run", "",
                         {"switch_ids": [SWITCH_ID]})
    check("没有 Bearer → 401（端点注册上了）", status == 401, "实际 " + str(status))

    tok = _session_token()
    print("== 2. 只读走查（真连设备，不写）==")
    status, body = _call("POST", "/api/v1/ops/trap-target:dry-run", tok,
                         {"switch_ids": [SWITCH_ID], "target_address": TARGET,
                          "security_name": USER})
    data = (body or {}).get("data") or {}
    items = data.get("items") or []
    item = items[0] if items else {}
    check("HTTP 200", status == 200, "实际 " + str(status) + " " + json.dumps(body)[:200])
    check("票据号由服务端生成（ui- 前缀）",
          str(data.get("ticket_id", "")).startswith("ui-"), str(data.get("ticket_id")))
    state = item.get("state")
    check("判定落在 noop / planned / refused 之内",
          state in ("noop", "planned", "refused"), str(state) + " / " + str(item.get("reason")))
    if state == "planned":
        # 用诱饵地址跑时走这一支：计划里必须给命令，而且**正向只一条**。
        check("planned 带正向命令（预览页就靠它）", len(item.get("commands") or []) == 1,
              json.dumps(item.get("commands"), ensure_ascii=False))
        check("planned 带撤销命令", bool(item.get("undo_commands")),
              json.dumps(item.get("undo_commands"), ensure_ascii=False))
    else:
        # 用现状地址（设备已有同一行）跑时走这一支。**命令不许出现**：
        # `refused` / `noop` 带命令会诱导人直接复制执行。
        check(state + " 不带命令", "commands" not in item, str(list(item.keys())))
        check(state + " 有中文指路", bool(item.get("reason_text")), str(item.get("reason_text")))
    print("     summary =", data.get("summary"))

    ticket = data.get("ticket_id")
    print("== 3. 全 noop 时 apply 必须被挡 ==")
    # **只在 `noop` 时探 apply**。这是本脚本第一版踩出来的：
    # 拿诱饵地址跑时这台是 `planned`，脚本照样调了 apply，`ops` worker
    # 立刻真给设备写了一条 target-host（23.59 秒后 `applied`），只能再用
    # `undo_decoy.py` 撤销。**冒烟脚本不许有「顺手写一下设备」的分支**——
    # 要测写路径就明说、就走专门的脚本，并且准备好撤销。
    if item.get("state") != "noop":
        print("  跳过：本次判定是 " + str(item.get("state"))
              + "，脚本不自动下发（会写设备）。要测写路径请用专门的用例。")
        status, body = 0, {}
        check("跳过（不是失败）", True, "state=" + str(item.get("state")))
    else:
        status, body = _call("POST", "/api/v1/ops/trap-target:apply", tok,
                             {"ticket_id": ticket, "dry_run_digest": data.get("dry_run_digest"),
                              "confirm": True})
        check("409 nothing_to_apply",
              status == 409 and (body or {}).get("message") == "nothing_to_apply",
              str(status) + " " + str((body or {}).get("message")))

    print("== 4. 查票据 ==")
    status, body = _call("GET", "/api/v1/ops/trap-target/tickets/" + ticket, tok)
    got = (body or {}).get("data") or {}
    result = got.get("result") or {}
    check("HTTP 200", status == 200, str(status))
    check("op_state 仍是 planned（apply 被挡/跳过后不回退别的态）",
          got.get("op_state") == "planned", str(got.get("op_state")))
    check("result 里能读到逐台判定",
          (result.get("items") or [{}])[0].get("state") == state,
          json.dumps(result.get("summary")))

    print("== 5. 不存在的票据 ==")
    status, body = _call("GET", "/api/v1/ops/trap-target/tickets/ui-doesnotexist", tok)
    check("404 ticket（不是空结果）", status == 404, str(status))

    print("== 6. 台数上限由后端给 ==")
    status, body = _call("POST", "/api/v1/ops/trap-target:dry-run", tok,
                         {"switch_ids": [SWITCH_ID, SWITCH_ID],
                          "target_address": TARGET, "security_name": USER})
    payload = (body or {}).get("data") or {}
    check("超限 → 400 too_many_switches 带 limit 与 next",
          status == 400 and (body or {}).get("message") == "too_many_switches"
          and payload.get("limit") and payload.get("next"),
          str(status) + " " + json.dumps(payload, ensure_ascii=False)[:160])

    print()
    if failures:
        print("失败 " + str(len(failures)) + " 项：" + "；".join(failures))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
