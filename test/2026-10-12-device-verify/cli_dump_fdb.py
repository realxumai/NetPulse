"""从设备 CLI 取真实 FDB 条目，落成 JSON，供 SNMP 侧定点复核。

只读，一条命令一条连接。口令由环境变量传入，不打印。
"""

import json
import os
import re

import paramiko

HOST = os.environ["NP_SSH_HOST"]
USER = os.environ["NP_SSH_USER"]
PW = os.environ["NP_SSH_PW"]
PORT = int(os.environ.get("NP_SSH_PORT", "22"))
OUT = os.environ["NP_OUT"]

ROW = re.compile(
    r"^\s*((?:[0-9a-f]{4}[-:]){2}[0-9a-f]{4})\s+(\d+)/\S*\s+(\S+)\s+(\S+)"
)


def run(command, wait=30):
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
    return out.decode("utf-8", "replace")


def main():
    entries = []
    for command in ("display mac-address",
                    "display mac-address vlan 189",
                    "display mac-address vlan 190"):
        text = run(command)
        print(f"=== {command} ===")
        for line in text.splitlines():
            m = ROW.match(line)
            if not m:
                continue
            mac, vlan, port, kind = m.groups()
            entries.append({
                "mac": mac.replace("-", ":").lower(),
                "mac_hyphen": mac.lower(),
                "vlan": int(vlan),
                "port": port,
                "type": kind,
            })
        print(f"  累计 {len(entries)} 条\n")

    seen = {}
    for e in entries:
        seen[(e["mac_hyphen"], e["vlan"])] = e
    uniq = list(seen.values())
    by_vlan = {}
    for e in uniq:
        by_vlan.setdefault(e["vlan"], []).append(e)

    print(f"去重后 {len(uniq)} 条，按 VLAN：")
    for vlan in sorted(by_vlan):
        ports = sorted({e["port"] for e in by_vlan[vlan]})
        print(f"  VLAN {vlan}: {len(by_vlan[vlan])} 条，端口 {ports}")

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(uniq, fh, ensure_ascii=False, indent=2)
    print(f"\n已写入 {OUT}")


if __name__ == "__main__":
    main()