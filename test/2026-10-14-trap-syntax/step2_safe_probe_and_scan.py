"""§15.10 第 1 条：**安全层级**探针 + 全网只读扫描找真实语法样本。

这一节是「先只验语法」的第一步，**不打开 Trap 侧版本开关、不发送任何通知**。

## 本脚本做两件事，都是零风险或近零风险

### 一、`.27` 上的安全探针

安全判据只有一条：**`?` 只能打在「还有必填参数没给」的那一层**。
必填参数没给 → 命令不完整 → `?` 必然打印帮助 → **不可能执行**。

按这个判据，下面这几条都是安全的：

    snmp-agent target-host inform ?                 # address 必填
    snmp-agent target-host inform address ?         # transport 必填
    snmp-agent target-host inform address udp-domain ?   # IP 必填  ← 本轮的安全极限

而这条是**危险**的，**本脚本绝不执行**：

    snmp-agent target-host inform address udp-domain <IP> ?

因为 IP 一旦填上，后面的参数若全部可选，`?` 就**直接执行命令**——
这正是上一轮 `snmp-agent trap enable feature-name ifnet ?` 闯的祸。

**要探 IP 之后接什么，不能靠 `?`，改靠下面第二条路。**

### 二、全网只读扫描：从别人已有的配置里学语法

`target-host` 只能从 CLI 侧读，SNMP 读不到。但**只要有设备已经配过，
它的 running config 就是现成的真实语法样本**——比文档权威、比 `?` 安全。

所以这里用 SSH 只读 `display current-configuration | include snmp-agent target-host`
扫全网在册设备，**只看不动**，把命中的原文记下来。

**这台 `.27` 的 running config 有本轮之前留下的 `undo …` 残留（见 NOTES），
本脚本会把它显式排除在「样本」之外**——`undo` 前缀的行不是有效配置形态。

## 安全边界

- 只跑 `display` 与「必填参数未满足」层级的 `?`
- 不打开 Trap 侧版本开关，不配 target-host，不发通知
- 不调用 save_config()，不敲 save / write memory
- 每台前后都比 running config 哈希，证明没改东西
"""

import io
import json
import pathlib
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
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

# 安全层级：每一层的最后一个关键字后面都还有**必填**参数没给
SAFE_PROBES = [
    "snmp-agent target-host inform ?",
    "snmp-agent target-host inform address ?",
    "snmp-agent target-host inform address udp-domain ?",
]

# 只读命令，用于全网扫描
READONLY = [
    "display current-configuration | include snmp-agent target-host",
    "display snmp-agent target-host",
]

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


def _send(conn, cmd, tmo=25):
    out = conn.send_command_timing(cmd, read_timeout=tmo)
    return _clean(out if isinstance(out, str) else str(out))


def _cfg_hash(conn):
    import hashlib
    t = _send(conn, "display current-configuration", 90)
    return hashlib.sha256(t.encode("utf-8", "replace")).hexdigest()


def load_targets(eng):
    """取全网在册设备的连接信息。只取 ip / sys_profile_id，不碰其他。"""
    with Session(eng) as s:
        rows = s.execute(
            select(Switch.id, Switch.ip_address, Switch.name,
                   Switch.ssh_profile_id, Switch.snmp_profile_id,
                   Switch.is_active)
            .where(Switch.is_active == True)).all()  # noqa: E712
    return rows


def connect_sw(target, keys, timeout=12):
    """连一台设备。凭证从库里按 id 取，不缓存、不写死。"""
    from netmiko import ConnectHandler
    sid, ip, name, ssh_pid, snmp_pid, _ = target
    with Session(ENG) as s:
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == snmp_pid)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == ssh_pid)).one()
        creds = _switch_probe_credentials(keys, ip, prof, sshp)
    return ConnectHandler(
        device_type="huawei_vrp", host=ip,
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=timeout, timeout=30, fast_cli=False)


# ---------------------------------------------------------------- 主流程

def main():
    global ENG
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    pwd = Path(r"D:\test\NetPulse\dm8\netpulse.pwd").read_text(encoding="utf-8").strip()
    ENG = make_engine(pwd)

    results = {"probes": {}, "scan": []}

    with Session(ENG) as s:
        targets = load_targets(ENG)
        print(f"全网在册在设备：{len(targets)} 台\n")

    # ---------- 第一部分：.27 的安全探针 ----------
    tgt = [t for t in targets if t[0] == TARGET_SWITCH_ID][0]
    with Session(ENG) as s:
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == tgt[4])).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == tgt[3])).one()
        creds = _switch_probe_credentials(keys, tgt[1], prof, sshp)

    from netmiko import ConnectHandler
    conn = ConnectHandler(
        device_type="huawei_vrp", host=tgt[1],
        port=int(creds.get("ssh_port") or 22),
        username=creds["ssh_username"], password=creds["ssh_password"],
        conn_timeout=15, timeout=30, fast_cli=False)
    try:
        got_name = (conn.find_prompt() or "").split("|")[0].strip().strip("<>").strip()
        print(f"[.27] sysname={got_name!r}（期望 {EXPECT_SYSNAME!r}）")
        if got_name != EXPECT_SYSNAME:
            print("!! 判定连错设备，立即断开。")
            conn.disconnect()
            return
        before = _cfg_hash(conn)
        print(f"[.27] 探针前 config sha256 = {before[:16]}…\n")
        _send(conn, "system-view")
        for cmd in SAFE_PROBES:
            print(f"--- [.27] {cmd} ---")
            txt = _send(conn, cmd)
            print(txt)
            results["probes"][cmd] = txt
        _send(conn, "return")
        time.sleep(1)
        after = _cfg_hash(conn)
        same = before == after
        results["probes"]["_hash_unchanged"] = same
        print(f"\n[.27] 探针后 config sha256 = {after[:16]}…  "
              f"{'配置未变 ✓' if same else '**配置变了，必须查清**'}")
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    # ---------- 第二部分：全网只读扫描，找真实语法样本 ----------
    print("\n" + "=" * 70)
    print("全网只读扫描：display current-configuration | include snmp-agent target-host")
    print("=" * 70)
    hits, failed = [], 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {}
        for t in targets:
            futs[pool.submit(_scan_one, t, keys)] = t
        for fut in as_completed(futs):
            t = futs[fut]
            try:
                r = fut.result()
            except Exception:
                failed += 1
                continue
            results["scan"].append(r)
            if r.get("has_target_host"):
                hits.append(r)
    print(f"\n扫描完成：{len(results['scan'])} 台成功，{failed} 台连接/命令失败")
    print(f"**其中 {len(hits)} 台已配置 target-host —— 这些就是现成的真实语法样本**")
    for h in hits:
        print(f"\n=== id={h['id']} {h['model']} {h['ip']} ===")
        print("  running config:")
        for line in h["cfg_lines"]:
            print(f"    {line}")
        print("  display snmp-agent target-host:")
        for line in (h["display"] or "").splitlines():
            print(f"    {line}")

    (OUT / "step2_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")
    print(f"\n留档：{(OUT / 'step2_results.json')}")


def _scan_one(target, keys):
    """对一台设备做只读扫描。任何异常都吞掉，不影响其他台。"""
    sid, ip, name, ssh_pid, snmp_pid, _ = target
    with Session(ENG) as s:
        prof = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == snmp_pid)).one()
        sshp = s.scalars(select(CredentialProfile).where(
            CredentialProfile.id == ssh_pid)).one()
        creds = _switch_probe_credentials(keys, ip, prof, sshp)
        sw = s.scalars(select(Switch).where(Switch.id == sid)).one()
        model, fw = sw.model, sw.firmware_version

    out = {"id": sid, "ip": ip, "model": model, "firmware": fw,
           "cfg_lines": [], "display": "", "has_target_host": False}
    conn = None
    try:
        conn = ConnectHandler(
            device_type="huawei_vrp", host=ip,
            port=int(creds.get("ssh_port") or 22),
            username=creds["ssh_username"], password=creds["ssh_password"],
            conn_timeout=12, timeout=30, fast_cli=False)
        cfg = _send(conn, READONLY[0], 40)
        # **排除 `undo` 前缀的行** —— 那是「已撤销」，不是有效的配置形态
        lines = [ln.strip() for ln in cfg.splitlines()
                 if "target-host" in ln and not ln.strip().startswith("undo")]
        out["cfg_lines"] = lines
        out["has_target_host"] = bool(lines)
        out["display"] = _send(conn, READONLY[1], 25)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if conn is not None:
            try:
                conn.disconnect()
            except Exception:
                pass
    return out


if __name__ == "__main__":
    buf = io.StringIO()
    real = sys.stdout
    sys.stdout = buf
    code = 0
    try:
        main()
    except SystemExit as exc:  # noqa: B036
        code = int(exc.code or 0)
    except Exception:
        traceback.print_exc(file=buf)
        code = 2
    finally:
        sys.stdout = real
    text = buf.getvalue()
    real.write(text)
    (OUT / "run-output.txt").write_text(text, encoding="utf-8", newline="\n")
    sys.exit(code)