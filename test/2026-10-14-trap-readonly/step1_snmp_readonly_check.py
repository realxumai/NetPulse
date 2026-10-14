"""§15.10 第 1、3、5、8、10 条的前置只读检查。**这一步不下发任何配置命令。**

目的：在唯一可做写入实验的那台交换机上，拿清 §21.6 那批命令的**本固件真实形态**。
§21.6.3 的最小序列目前逐字抄自华为官方文档示例，**一个字都没在设备上验证过**；
而 §21.6.3 的四条硬约束（不写版本默认 v1、级别必须 ≥ group、
target-host 版本要与 sys-info 一致、端口默认 162）也都是文档断言。本脚本把能只读验的都验掉。

跑的命令分两类，都不改配置：

  A. display 类——看现状
       display snmp-agent target-host          §15.10 第 1、10 条（读回形态）
       display snmp-agent sys-info version      §15.10 第 3 条（版本一致性）
       display snmp-agent usm-user              §21.6.3 前置链的现状

  B. `?` 帮助——看**本固件接受哪些关键字**。这是本次价值最高的一类，
     因为它能一次性回答第 8 条（有没有 inform 变体）和第 5 条（ifnet/linkdown 关键字是否存在），
     **不用真去配一条 trap**。
       snmp-agent target-host ?                 trap 之后有哪些子关键字
       snmp-agent target-host trap ?            trap 之后有哪些子关键字
       snmp-agent trap enable ?                 启用通知的顶层形态
       snmp-agent trap enable feature-name ?    feature-name 的可选值

**进出 system-view 是为了打 `?`**。它不改配置，但确实离开了用户视图，
所以本脚本做两件额外的事：

  1. 进出各取一次 running config 的哈希，**比对证明没有意外改动**。
     §15.9 记的教训是「写动作与记录动作分离」，这里反过来——记录动作也不能带副作用。
  2. try/finally 保证一定 `return` 回用户视图再断开，不把设备留在配置视图。

**安全边界**：本脚本不调用 save_config()，不敲 save / write memory，
不下发任何改变配置的命令。`?` 只打印帮助。
"""

import hashlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import load_keys  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import netpulse.dm_dialect  # noqa: F401,E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.models import CredentialProfile, Switch  # noqa: E402
from netpulse.services import _switch_probe_credentials  # noqa: E402

OUT = Path(__file__).resolve().parent

# §15.9 明确记录的写入实验机：id=3172 = 192.127.241.27 = S5735S-S48T4X-A，
# sysname `test`，固件 V200R022C00SPC500。
#
# **为什么按 id 定位而不是按 ssh_profile_id（本次已踩）**：
# `ssh_profile_id=151` 是**76 台设备共用的 SSH 档案**，拿它当"唯一可写设备"的标记，
# 查出来的第一条是 id=111 / 192.127.241.26 —— **那是一台生产设备，而且是 .27 的
# 真实上联对端**（.27 的 GE0/0/48 就是 description uplink-trunk-to-26）。
# 第一次跑就按 151 查，结果连到了 .26 上，还进了 system-view。
# 幸好全是只读、且前后 config 哈希一致才没出事。**所以这里按 id 精确定位。**
TARGET_SWITCH_ID = 3172
# 连上之后的护栏：sysname 必须是这个，否则立刻退出，绝不在来路不明的设备上继续。
EXPECT_SYSNAME = "test"

DISPLAY_CMDS = [
    "display snmp-agent sys-info version",
    "display snmp-agent target-host",
    "display snmp-agent usm-user",
    "display snmp-agent group v3",
    "display snmp-agent mib-view",
]

HELP_CMDS = [
    "snmp-agent target-host ?",
    "snmp-agent target-host inform ?",
    "snmp-agent target-host trap ?",
    "snmp-agent target-host trap address ?",
    # **不列 `snmp-agent trap enable ?`（无参数那个）** —— 实测它会弹
    # `Warning: All switches of SNMP trap/notification will be open. Continue? [Y/N]:`，
    # 也就是说**它等价于「全局打开所有 trap」**。误发一个回车就会执行。
    # 这正是本次首跑把后续命令的 `n` 当成 Y/N 答案、序列错乱的原因。
    "snmp-agent trap enable feature-name ?",
    "snmp-agent trap enable feature-name ifnet ?",
]

BANNER_MARKS = (
    "Info: The max number of VTY",
    "of current VTY users on line",
    "The current login time is",
)


def _clean(raw: str) -> str:
    keep = []
    for line in raw.splitlines():
        if any(m in line for m in BANNER_MARKS):
            continue
        keep.append(line.rstrip())
    while keep and not keep[0].strip():
        keep.pop(0)
    while keep and not keep[-1].strip():
        keep.pop()
    return "\n".join(keep)


def _run(conn, cmd: str) -> dict:
    try:
        out = conn.send_command_timing(cmd, read_timeout=30)
        text = _clean(out if isinstance(out, str) else str(out))
        return {"cmd": cmd, "ok": True, "text": text}
    except Exception as exc:
        return {"cmd": cmd, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _cfg_hash(conn) -> str:
    out = conn.send_command_timing("display current-configuration", read_timeout=90)
    text = _clean(out if isinstance(out, str) else str(out))
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def main() -> None:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pwd)

    with Session(eng) as s:
        # **不用 `model` 列定位** —— MODEL 在达梦里是保留字，
        # `where(Switch.model == ...)` 会报 [CODE:-2007] 语法分析出错（本次已踩）。
        #
        # **也不写 `.is_(True)`** —— netpulse.dm_dialect 的 DMBoolean 只重写了
        # bind_processor（True→1），没重写 literal_processor；`.is_(True)` 走 literal
        # 路径，生成的是 `= true`，达梦同样报 [CODE:-2007]。改用 `== True` 走 bind 路径，
        # 会被绑成 `= 1`。（本条是本次实测发现的方言缺口，已记进 NOTES，待定是否修。）
        sw = s.scalars(select(Switch).where(
            Switch.id == TARGET_SWITCH_ID,
            Switch.is_active == True)).first()  # noqa: E712
        if sw is None:
            print(f"库里没找到 id={TARGET_SWITCH_ID} 的在册设备，终止")
            sys.exit(2)
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        ssh_prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, ssh_prof)
        meta = {"switch_id": sw.id, "model": sw.model, "ip": sw.ip_address,
                "firmware": sw.firmware_version, "name": sw.name,
                "ssh_profile": ssh_prof.name, "snmp_profile": prof.name}

    print(f"目标：id={meta['switch_id']} {meta['model']}  ({meta['ip']})  "
          f"固件 {meta['firmware']}  sysname={meta['name']!r}")

    from netmiko import ConnectHandler
    conn = ConnectHandler(
        device_type="huawei_vrp", host=sw.ip_address,
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False,
    )

    # ---- 护栏：sysname 不符就立刻退出，绝不在来路不明的设备上继续 -------------
    # 首跑就是栽在这里：按共享的 ssh_profile_id 查，连到了一台**生产设备**上，
    # 而且是目标设备的上联对端。护栏是「先认人，再干活」。
    got_name = (conn.find_prompt() or "").split("|")[0].strip().strip("<>").strip()
    print(f"实际登录到的 sysname = {got_name!r}（期望 {EXPECT_SYSNAME!r}）")
    if got_name != EXPECT_SYSNAME:
        print("!! sysname 不符，判定为**连错设备**，立即断开，不执行任何命令。")
        conn.disconnect()
        sys.exit(3)
    print("sysname 校验通过。")

    results = {"meta": meta, "display": [], "help": [], "cfg_hash": {}}
    try:
        # ---- A. display 类 -------------------------------------------------
        print("\n=== display ===")
        for cmd in DISPLAY_CMDS:
            r = _run(conn, cmd)
            results["display"].append(r)
            print(f"\n--- {cmd} ---")
            print(r["text"] if r["ok"] else f"!! {r['error']}")

        # ---- B. `?` 帮助类：进出 system-view -------------------------------
        # 先记一次 running config 哈希，证明下面这一段没有改动任何配置。
        print("\n=== help（进入 system-view 打 `?`） ===")
        before = _cfg_hash(conn)
        results["cfg_hash"]["before_help"] = before
        print(f"进入前 running config sha256 = {before[:16]}…")

        try:
            _run(conn, "system-view")
            for cmd in HELP_CMDS:
                r = _run(conn, cmd)
                results["help"].append(r)
                print(f"\n--- (system-view) {cmd} ---")
                print(r["text"] if r["ok"] else f"!! {r['error']}")
        finally:
            # 无论上面出了什么，都必须回到用户视图，不把设备留在配置视图里。
            back = _run(conn, "return")
            print(f"\n已回用户视图：{back['ok']}")

        # ---- C. 前后比对，证明没改东西 -------------------------------------
        after = _cfg_hash(conn)
        results["cfg_hash"]["after_help"] = after
        print(f"退出后 running config sha256 = {after[:16]}…")
        same = before == after
        results["cfg_hash"]["unchanged"] = same
        print(f"比对结果：{'**配置未变，符合预期**' if same else '**配置变了，必须查清为什么**'}")

    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    # **必须显式 newline="\n"** —— Python 的 open() 默认 newline=None，
    # 会把 '\n' 翻译成 os.linesep，Windows 上就是 CRLF。仓库里存的一律是 LF。
    # 这与 AGENTS.md 警告的 .NET 写文本方法是同一个坑，只是发生在 Python 侧。
    (OUT / "step1_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")
    print(f"\n留档：{(OUT / 'step1_results.json')}")


if __name__ == "__main__":
    # 注意：**main() 里一律不要调 sys.exit()** —— SystemExit 不是 Exception，
    # 下面的 except 抓不到，缓冲里的输出会随进程退出一起丢掉，表现为「什么都没打印」。
    # 统一抛 RuntimeError，最后统一转成退出码。
    buf = io.StringIO()
    real = sys.stdout
    sys.stdout = buf
    code = 0
    try:
        main()
    except SystemExit as exc:                      # noqa: B036
        code = int(exc.code or 0)
    except Exception:
        import traceback
        traceback.print_exc(file=buf)
        code = 2
    finally:
        sys.stdout = real
    text = buf.getvalue()
    real.write(text)
    (OUT / "run-output.txt").write_text(text, encoding="utf-8", newline="\n")
    sys.exit(code)