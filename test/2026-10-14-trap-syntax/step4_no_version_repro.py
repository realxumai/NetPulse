"""§15.10 第 2 条：复现「不写版本默认 v1」。

华为官方文档明写 *"If no SNMP version is specified… SNMPv1 is used by default"*。
**文档断言不算数**，本条要在这台设备上真的复现一遍。

## 为什么这条值得单独验

§21.6.3 的实现要求把 `v3 privacy` **显式写全**。而这次实验顺带发现 `params` 是**必填**的，
只是**版本与级别看起来可选**（写成 `params securityname u1` 不报 Incomplete）。

如果「可选」的同时「默认又是 v1」，那实现里少写两个关键字的后果是：
**设备照单全收、静默降级到 v1，而 NetPulse 侧只配置了 v3 凭据 → 永远收不到、且没有任何报错。**
这正是第 1 条那个回显为空的短命令最危险的地方：**它没报错。**

所以要验的是三件事：
1. 设备接不接受不带版本/级别的配置？
2. 接受的话，`display` 里的 **Version / Level / Security name** 显示成什么？
3. **`sys-info version` 的 Trap 行会跟着变成什么**——是 `SNMPv1:enable` 吗？

第 3 条最关键：第 1 条实测过「配 target-host 会自动把 Trap 侧对应版本置 enable」，
如果这里默认成 v1，**这台设备就会具备向对端发 v1 通知的能力**——
虽然目的地址 `192.0.2.100` 是 RFC 保留的不可路由地址、发不出去，
但这恰好印证了「静默降级」的真实后果，必须亲眼看到。

## 安全边界

- 目的地址仍用 `192.0.2.100`（RFC 5737 TEST-NET-1，不可路由），发不出去
- 读回后**立刻**撤销，撤销用第 1 条验出的形态（`params securityname u1`，不带版本级别）
- 不碰任何 trap feature，不保存
- 前后比 running config 哈希
"""

import hashlib
import io
import json
import pathlib
import sys
import time
import traceback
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
TARGET_SWITCH_ID = 3172
EXPECT_SYSNAME = "test"
PROBE_IP = "192.0.2.100"

# **故意漏掉 v3 privacy**
NO_VERSION_CMD = f"snmp-agent target-host inform address udp-domain {PROBE_IP} params securityname u1"
# 第 1 条验出的正确撤销形态（截断到用户名）
UNDO_CMD = NO_VERSION_CMD.replace("snmp-agent target-host", "undo snmp-agent target-host")

PROMPT = r"[\[<].+[>\]]"
BANNER = ("Info: The max number of VTY", "of current VTY users on line",
          "The current login time is")


def _clean(raw):
    keep = [ln.rstrip() for ln in raw.splitlines()
            if not any(m in ln for m in BANNER)]
    while keep and not keep[0].strip():
        keep.pop(0)
    while keep and not keep[-1].strip():
        keep.pop()
    return "\n".join(keep)


def _send(conn, cmd, tmo=25, expect=None):
    if expect:
        out = conn.send_command(cmd, expect_string=expect, read_timeout=tmo)
    else:
        out = conn.send_command_timing(cmd, read_timeout=tmo)
    return _clean(out if isinstance(out, str) else str(out))


def _hash(conn):
    return hashlib.sha256(
        _send(conn, "display current-configuration", 90).encode()).hexdigest()


def main():
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pwd)
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == TARGET_SWITCH_ID)).one()
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.snmp_profile_id)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == sw.ssh_profile_id)).one()
        creds = _switch_probe_credentials(keys, sw.ip_address, prof, sshp)
        meta = {"id": sw.id, "ip": sw.ip_address, "model": sw.model,
                "firmware": sw.firmware_version}

    from netmiko import ConnectHandler
    conn = ConnectHandler(
        device_type="huawei_vrp", host=meta["ip"],
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False)

    res = {"meta": meta, "no_version_cmd": NO_VERSION_CMD, "steps": []}

    def step(name, text):
        res["steps"].append({"name": name, "output": text})
        print(f"\n--- {name} ---")
        print(text if text else "（空）")

    try:
        got = (conn.find_prompt() or "").split("|")[0].strip().strip("<>").strip()
        print(f"目标 id={meta['id']} {meta['model']} sysname={got!r}")
        if got != EXPECT_SYSNAME:
            print("!! 连错设备，断开。")
            conn.disconnect()
            return

        h0 = _hash(conn)
        print(f"基线 sha256 = {h0[:16]}…")
        step("基线 sys-info version", _send(conn, "display snmp-agent sys-info version", 25))
        step("基线 target-host", _send(conn, "display snmp-agent target-host", 25))

        _send(conn, "system-view", expect=PROMPT)

        # === 故意漏版本 ===
        step("下发（故意漏 v3 privacy）", _send(conn, NO_VERSION_CMD, expect=PROMPT) or "（回显为空 = 设备照单全收）")

        step("读回 display snmp-agent target-host",
             _send(conn, "display snmp-agent target-host", 25))
        step("读回 sys-info version（Trap 行跟着变了吗）",
             _send(conn, "display snmp-agent sys-info version", 25))
        step("读回 running config target-host 行",
             "\n".join(ln.strip() for ln in _send(
                 conn, "display current-configuration | include target-host", 40
             ).splitlines() if "target-host" in ln) or "（空 —— 未生效）")

        # === 立刻撤销 ===
        step("撤销（用第 1 条验出的截断形态）", _send(conn, UNDO_CMD, expect=PROMPT))
        _send(conn, "return", expect=PROMPT)
        time.sleep(1)

        step("撤销后 target-host", _send(conn, "display snmp-agent target-host", 25))
        step("撤销后 sys-info version",
             _send(conn, "display snmp-agent sys-info version", 25))
        h1 = _hash(conn)
        res["hash"] = {"before": h0, "after": h1, "unchanged": h0 == h1}
        print(f"\n清理后 sha256 = {h1[:16]}…  "
              f"{'与基线一致 ✓' if h0 == h1 else '**与基线不同**'}")

        cfg = _send(conn, "display current-configuration", 90)
        res["final_trap_enable"] = [
            ln.strip() for ln in cfg.splitlines() if "trap enable" in ln.lower()]
        step("最终 trap enable 行", "\n".join(res["final_trap_enable"]) or "（无）")
        sc = _send(conn, "display saved-configuration", 90)
        step("saved-configuration 相关行",
             "\n".join(ln.strip() for ln in sc.splitlines()
                       if "target-host" in ln or "trap enable" in ln) or "（无 ✓）")
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    (OUT / "step4_results.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")
    print(f"\n留档：{(OUT / 'step4_results.json')}")


if __name__ == "__main__":
    buf = io.StringIO()
    real = sys.stdout
    sys.stdout = buf
    code = 0
    try:
        main()
    except Exception:
        traceback.print_exc(file=buf)
        code = 2
    finally:
        sys.stdout = real
    text = buf.getvalue()
    real.write(text)
    (OUT / "run-output.txt").write_text(text, encoding="utf-8", newline="\n")
    sys.exit(code)