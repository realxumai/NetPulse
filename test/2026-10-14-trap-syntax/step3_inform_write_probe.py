"""§15.10 第 1 条：真机发一条 `snmp-agent target-host inform`，用**报错信息**反推完整语法。

前置已完成（`step2_safe_probe_and_scan.py`）：
  - 安全层级 `?` 已推到极限，最后一层显示 `X.X.X.X  IP address of target host`
  - 全网 77 台扫描：**0 台**配过 target-host，没有现成样本可抄
  - 安全判据成立：只对「必填参数未满足」的层级打 `?`，配置哈希前后一致

所以再往下只能**主动配一条**。这不是误触发——命令不带 `?`，是明确要写的配置。

## 为什么「先配不带 params 的短命令」是最省事的探法

华为 VRP 的报错格式是：

    Error: Wrong parameter found at '^' position.

而 `^` 指向的正是**第一个不被接受的位置**。所以：

- 短命令被接受 → `address udp-domain <IP>` 就是完整的地址形态，`params` 可选
- 短命令被拒且 `^` 落在 IP 之后 → 说明后面还有必填项，**报错本身就在告诉我们缺什么**

**报错信息就是答案**，比继续打 `?` 安全得多。

## 目的 IP 为什么用 192.0.2.100

RFC 5737 把 `192.0.2.0/24` 专门保留给文档示例（TEST-NET-1）。
配它而不是网段内的真实地址，是为了**万一设备真的尝试发包，也不会打扰任何真实设备**——
本节只验语法，不需要可达的对端。

## 安全边界

- 不打开 Trap 侧版本开关（本轮不开）
- 不启用任何 trap feature（`snmp-agent trap enable` 一律不碰）
- 不调用 save_config()，不敲 save / write memory
- 每一步前后都比 running config 哈希
- 结束时 undo 清理，并如实记录残留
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

# RFC 5737 TEST-NET-1，专门保留给文档示例，确保不会打扰真实设备
PROBE_IP = "192.0.2.100"

SHORT_CMD = f"snmp-agent target-host inform address udp-domain {PROBE_IP}"
LONG_CMD = SHORT_CMD + " params securityname u1 v3 privacy"
UNDO_CMD = f"undo snmp-agent target-host inform address udp-domain {PROBE_IP}"

PROMPT = r"[\[<].+[>\]]"
BANNER_MARKS = (
    "Info: The max number of VTY",
    "of current VTY users on line",
    "The current login time is",
)


def _clean(raw):
    keep = [ln.rstrip() for ln in raw.splitlines()
            if not any(m in ln for m in BANNER_MARKS)]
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
    t = _send(conn, "display current-configuration", 90)
    return hashlib.sha256(t.encode("utf-8", "replace")).hexdigest()


def _target_lines(conn):
    out = _send(conn, "display current-configuration | include target-host", 40)
    return [ln.strip() for ln in out.splitlines() if "target-host" in ln]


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
                "firmware": sw.firmware_version, "name": sw.name}

    from netmiko import ConnectHandler
    conn = ConnectHandler(
        device_type="huawei_vrp", host=meta["ip"],
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False)

    res = {"meta": meta, "probe_ip": PROBE_IP, "steps": []}

    def step(name, text):
        res["steps"].append({"name": name, "output": text})
        print(f"\n--- {name} ---")
        print(text if text else "（无输出）")

    try:
        got = (conn.find_prompt() or "").split("|")[0].strip().strip("<>").strip()
        print(f"目标 id={meta['id']} {meta['model']} {meta['ip']} sysname={got!r}")
        if got != EXPECT_SYSNAME:
            print("!! 连错设备，断开。")
            conn.disconnect()
            return

        h0 = _hash(conn)
        step("基线 target-host 行", "\n".join(_target_lines(conn)) or "（空）")
        print(f"基线 config sha256 = {h0[:16]}…")

        _send(conn, "system-view", expect=PROMPT)
        print(f"已进入 {conn.find_prompt()}")

        # ---- 第一次尝试：短命令，不带 params ----
        r1 = _send(conn, SHORT_CMD, expect=PROMPT)
        step("① 短命令（不带 params）", r1)
        after1 = _target_lines(conn)
        step("① 读回 running config target-host 行", "\n".join(after1) or "（空 —— 未生效）")

        short_ok = any("inform" in ln and not ln.startswith("undo") for ln in after1)

        # ---- 若短命令没生效，看报错决定要不要补 params ----
        r2 = None
        after2 = []
        if not short_ok:
            print("\n短命令未生效 —— 报错信息里的 '^' 位置就是答案，"
                  "按需补 params securityname 再试一次")
            r2 = _send(conn, LONG_CMD, expect=PROMPT)
            step("② 长命令（带 params securityname u1 v3 privacy）", r2)
            after2 = _target_lines(conn)
            step("② 读回 running config target-host 行",
                 "\n".join(after2) or "（空 —— 未生效）")
        else:
            print("\n短命令即被接受 → address 形态完整，params 可选或不需要")

        step("display snmp-agent target-host",
             _send(conn, "display snmp-agent target-host", 30))

        # ---- 清理 ----
        print("\n=== 清理 ===")
        undo_out = _send(conn, UNDO_CMD, expect=PROMPT)
        step("undo", undo_out)
        _send(conn, "return", expect=PROMPT)
        time.sleep(1)

        final_lines = _target_lines(conn)
        step("清理后 running config target-host 行",
             "\n".join(final_lines) or "（空 —— 已干净）")
        h1 = _hash(conn)
        res["hash"] = {"before": h0, "after": h1, "unchanged": h0 == h1}
        print(f"\n清理后 config sha256 = {h1[:16]}…  "
              f"{'与基线一致 ✓' if h0 == h1 else '**与基线不同（可能已有上轮残留或新残留）**'}")

        step("清理后 display snmp-agent target-host",
             _send(conn, "display snmp-agent target-host", 30))

        # 顺带记一下当前所有 trap enable 相关行，便于核对残留
        cfg = _send(conn, "display current-configuration", 90)
        res["final_trap_enable_lines"] = [
            ln.strip() for ln in cfg.splitlines() if "trap enable" in ln.lower()]
        step("最终 running config 里 trap enable 相关行",
             "\n".join(res["final_trap_enable_lines"]) or "（无）")

        res["verdict"] = {
            "short_cmd_accepted": short_ok,
            "short_cmd": SHORT_CMD,
            "long_cmd": LONG_CMD,
        }

    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    (OUT / "step3_results.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")
    print(f"\n留档：{(OUT / 'step3_results.json')}")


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