"""读设备上的 SNMP 配置，确认 FDB 读不到是不是视图挡住了。

只读：display current-configuration / display 命令，不进入任何配置视图。

口令由环境变量传入，不打印。
"""

import os
import re
import time

import paramiko

HOST = os.environ["NP_SSH_HOST"]
USER = os.environ["NP_SSH_USER"]
PW = os.environ["NP_SSH_PW"]
PORT = int(os.environ.get("NP_SSH_PORT", "22"))

COMMANDS = [
    "display current-configuration | include snmp-agent",
    "display snmp-agent mib-view HWview",
    "display snmp-agent mib-view",
    "display snmp-agent usm-user",
    "display snmp-agent sys-info",
]

NOISE = re.compile(r"Info: The max number|^The current login time|^\s*current login")


def run(command, wait=30):
    t0 = time.perf_counter()
    transport = paramiko.Transport((HOST, PORT))
    transport.connect(username=USER, password=PW)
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
    return out.decode("utf-8", "replace"), time.perf_counter() - t0


def main():
    for command in COMMANDS:
        text, dt = run(command)
        lines = [ln.rstrip() for ln in text.splitlines() if ln.strip() and not NOISE.match(ln)]
        print("=" * 72)
        print(f"{command}    （{dt:.2f} 秒，{len(lines)} 行）")
        print("=" * 72)
        for ln in lines[:60]:
            print("   ", ln)
        if len(lines) > 60:
            print(f"    ...（另有 {len(lines) - 60} 行）")
        print()


if __name__ == "__main__":
    main()