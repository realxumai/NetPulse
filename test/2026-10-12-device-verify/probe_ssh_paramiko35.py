"""用 paramiko 3.5.1 裸连设备，只发一条只读的 display version。

为什么是裸 paramiko 而不是 netmiko：
netmiko 建连后会先发若干会话配置命令（terminal length 0 等）。本次要判定的
只是 KEX 算法能不能协商成功，所以先排除这些干扰，确认「库能连上」这一件事。
口令不打印。

口令由主 venv 通过环境变量 NP_SSH_PW 传入。
"""

import os
import sys

import paramiko

HOST = os.environ["NP_SSH_HOST"]
USER = os.environ["NP_SSH_USER"]
PW = os.environ["NP_SSH_PW"]
PORT = int(os.environ.get("NP_SSH_PORT", "22"))


def main():
    print(f"paramiko {paramiko.__version__}")
    print(f"目标 {USER}@{HOST}:{PORT}\n")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    print("--- 建立传输层（这一步就是 KEX 协商）---")
    try:
        transport = paramiko.Transport((HOST, PORT))
        transport.connect(username=USER, password=PW)
    except paramiko.ssh_exception.BadHostKeyException as exc:
        print(f"  主机密钥不被接受: {exc}")
        return 2
    except Exception as exc:
        print(f"  失败: {type(exc).__name__}: {exc}")
        return 1

    print("  KEX 协商成功")
    print(f"  实际生效的 KEX 算法 : {transport.kex_engine if hasattr(transport, 'kex_engine') else '(未暴露)'}")
    print(f"  主机密钥类型       : {transport.get_remote_server_key().get_name()}")
    print(f"  会话加密           : {transport.local_cipher} / {transport.remote_cipher}")
    print(f"  会话 MAC           : {transport.local_mac} / {transport.remote_mac}")

    print("\n--- 只读执行 display version ---")
    chan = transport.open_session(timeout=10)
    chan.settimeout(15)
    chan.exec_command("display version")
    out = b""
    try:
        while True:
            chunk = chan.recv(4096)
            if not chunk:
                break
            out += chunk
    except Exception as exc:
        print(f"  读取中断: {type(exc).__name__}: {exc}")
    text = out.decode("utf-8", "replace")
    print(text.strip() or "  (无输出)")

    print("\n--- 只读执行 display mac-address 数量统计 ---")
    chan2 = transport.open_session(timeout=10)
    chan2.settimeout(30)
    chan2.exec_command("display mac-address")
    out2 = b""
    try:
        while True:
            chunk = chan2.recv(8192)
            if not chunk:
                break
            out2 += chunk
    except Exception as exc:
        print(f"  读取中断: {type(exc).__name__}: {exc}")
    text2 = out2.decode("utf-8", "replace")
    lines = [ln for ln in text2.splitlines() if ln.strip()]
    print(f"  返回 {len(lines)} 行，前 12 行：")
    for ln in lines[:12]:
        print("   ", ln.rstrip())
    mac_rows = [ln for ln in lines if ":" in ln and ln.count("-") == 5]
    print(f"\n  含 MAC 地址格式的行数：{len(mac_rows)}")

    transport.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())