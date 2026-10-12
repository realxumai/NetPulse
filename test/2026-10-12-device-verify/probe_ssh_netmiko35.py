"""paramiko 3.5.1 + netmiko 4.8.0 实测：走产品实际要走的代码路径。

分三步，全程只读：
  1. 裸 paramiko 跑 display mac-address —— 判定 FDB 是否真的非空
  2. 裸 paramiko 跑 display mac-address statistics —— 取 MAC 总数
  3. netmiko 跑 display version —— 验证产品锁定版本组合真能连上并拿到输出

VRP 一个连接只允许一个会话通道，所以每条命令单独建连。
口令不打印，由环境变量 NP_SSH_PW 传入。
"""

import os
import sys
import time

import paramiko

HOST = os.environ["NP_SSH_HOST"]
USER = os.environ["NP_SSH_USER"]
PW = os.environ["NP_SSH_PW"]
PORT = int(os.environ.get("NP_SSH_PORT", "22"))


def run_raw(command: str, wait: int = 25):
    """裸 paramiko 执行一条命令，返回文本。"""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    transport = paramiko.Transport((HOST, PORT))
    transport.connect(username=USER, password=PW)
    info = {
        "kex": None, "hostkey": None,
        "cipher": transport.remote_cipher, "mac": transport.remote_mac,
    }
    chan = transport.open_session(timeout=10)
    chan.settimeout(wait)
    chan.exec_command(command)
    out = b""
    try:
        while True:
            chunk = chan.recv(8192)
            if not chunk:
                break
            out += chunk
    except Exception:
        pass
    transport.close()
    info["kex"] = None
    return out.decode("utf-8", "replace"), info


def step1_mac_address():
    print("=" * 70)
    print("步骤 1  裸 paramiko：display mac-address")
    print("=" * 70)
    t0 = time.perf_counter()
    text, info = run_raw("display mac-address", wait=40)
    dt = time.perf_counter() - t0
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    rows = [ln for ln in lines if ln.count("-") == 5 and ":" in ln]
    print(f"耗时 {dt:.2f} 秒，返回 {len(lines)} 行，其中 MAC 条目 {len(rows)} 条")
    print(f"会话加密 {info['cipher']} / MAC {info['mac']}\n")
    for ln in lines[:16]:
        print("   ", ln)
    if len(lines) > 16:
        print(f"    ...（另有 {len(lines) - 16} 行）")
    print()
    return rows


def step2_statistics(total_rows):
    print("=" * 70)
    print("步骤 2  裸 paramiko：display mac-address statistics")
    print("=" * 70)
    text, _info = run_raw("display mac-address statistics", wait=40)
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    for ln in lines[:20]:
        print("   ", ln)
    print()
    return lines


def step3_netmiko():
    print("=" * 70)
    print("步骤 3  netmiko 4.8.0 + paramiko 3.5.1（产品锁定组合）")
    print("=" * 70)
    from netmiko import ConnectHandler
    from netmiko.exceptions import NetmikoTimeoutException

    t0 = time.perf_counter()
    try:
        conn = ConnectHandler(
            device_type="huawei_vrp",
            host=HOST,
            port=PORT,
            username=USER,
            password=PW,
            conn_timeout=15,
            timeout=30,
            fast_cli=False,
        )
    except NetmikoTimeoutException as exc:
        print(f"  连接超时: {exc}")
        return False
    except Exception as exc:
        print(f"  失败: {type(exc).__name__}: {exc}")
        return False

    dt = time.perf_counter() - t0
    print(f"  连接耗时 {dt:.2f} 秒")
    try:
        print(f"  协商到的 KEX      : {getattr(conn, 'kex_engine', '(未暴露)')}")
        print(f"  主机密钥          : {conn.hostkeys and list(conn.hostkeys) or '(无)'}")
    except Exception:
        pass

    for command in ("display version", "display current-configuration interface Vlanif241"):
        t1 = time.perf_counter()
        try:
            out = conn.send_command(command, read_timeout=40)
        except Exception as exc:
            print(f"  {command} 失败: {type(exc).__name__}: {exc}")
            continue
        print(f"\n  {command}   （{time.perf_counter() - t1:.2f} 秒，返回 {len(out)} 字符）")
        for ln in out.splitlines()[:14]:
            print("     ", ln.rstrip())
    conn.disconnect()
    print("\n  netmiko 路径可用")
    return True


if __name__ == "__main__":
    rows = step1_mac_address()
    step2_statistics(len(rows))
    ok = step3_netmiko()
    sys.exit(0 if ok else 1)