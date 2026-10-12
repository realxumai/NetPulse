"""裸抓服务端的 SSH KEXINIT，把它的算法列表原样打出来。

手工做 SSH 握手的前半段：换版本串、发一个自造的 KEXINIT、读回服务端的 KEXINIT。
不认证、不建 shell、不发任何命令。
"""

import os
import socket
import struct
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402

FIELDS = [
    "kex",
    "server_host_key",
    "cipher_c2s",
    "cipher_s2c",
    "mac_c2s",
    "mac_s2c",
    "compress_c2s",
    "compress_s2c",
    "lang_c2s",
    "lang_s2c",
]


def load_target():
    from netpulse.db import make_engine
    from netpulse.dm_dialect import DMDialect  # noqa: F401
    from sqlalchemy import text

    key = os.environ.get("APP_MASTER_KEY")
    if not key:
        key = (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    keys = load_keys(key)
    pw = os.environ.get("NETPULSE_PASSWORD") or (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    eng = make_engine(pw)
    with eng.connect() as conn:
        row = conn.execute(text(
            'SELECT s.ip_address, p.ssh_port, p.ssh_username, p.ssh_password_encrypted '
            "FROM switches s JOIN credential_profiles p ON p.id = s.ssh_profile_id "
            "WHERE s.is_active = 1 AND s.ssh_profile_id IS NOT NULL ORDER BY s.id LIMIT 1"
        )).fetchone()
    return {"ip": row[0], "port": row[1] or 22,
            "username": row[2], "password": decrypt(keys, row[3]) if row[3] else None}


def read_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("连接被关闭")
        buf += chunk
    return buf


def build_kexinit():
    def nl(items):
        raw = ",".join(items).encode("ascii")
        return struct.pack(">I", len(raw)) + raw

    our = {
        "kex": ["curve25519-sha256", "ecdh-sha2-nistp256", "diffie-hellman-group-exchange-sha256"],
        "server_host_key": ["ssh-rsa", "rsa-sha2-256", "ecdsa-sha2-nistp256"],
        "cipher_c2s": ["aes128-ctr", "aes256-ctr"],
        "cipher_s2c": ["aes128-ctr", "aes256-ctr"],
        "mac_c2s": ["hmac-sha2-256"],
        "mac_s2c": ["hmac-sha2-256"],
        "compress_c2s": ["none"],
        "compress_s2c": ["none"],
        "lang_c2s": [""],
        "lang_s2c": [""],
    }
    payload = b"\x14" + b"\x00" * 16
    for field in FIELDS:
        payload += nl(our[field])
    payload += b"\x00" + struct.pack(">I", 0)
    padding = b"\x00" * 8
    length = len(payload) + 1
    return struct.pack(">IB", length, len(padding)) + payload + padding


def parse_name_list(buf, pos):
    (size,) = struct.unpack(">I", buf[pos:pos + 4])
    pos += 4
    text = buf[pos:pos + size].decode("ascii", "replace")
    return [item for item in text.split(",") if item], pos + size


def read_banner(sock):
    """这台设备的 banner 只有十来个字节，按固定长度读会一直等。读到换行为止。"""
    buf = b""
    while b"\n" not in buf and len(buf) < 512:
        chunk = sock.recv(256)
        if not chunk:
            break
        buf += chunk
    return buf.split(b"\n")[0].strip()


def main():
    target = load_target()
    sock = socket.create_connection((target["ip"], target["port"]), timeout=15)
    sock.settimeout(15)
    print("banner:", read_banner(sock))

    sock.sendall(b"SSH-2.0-probe_readonly\r\n")
    sock.sendall(build_kexinit())

    # 服务端可能先发 KEXINIT，也可能先发 banner 行，逐包读
    header = read_exact(sock, 5)
    (length,) = struct.unpack(">I", header[:4])
    padding_len = header[4]
    body = read_exact(sock, length - 1)
    if body[0] == 20:
        payload = body
    else:
        print("先收到的是消息类型", body[0], "，继续读下一个包")
        header = read_exact(sock, 5)
        (length,) = struct.unpack(">I", header[:4])
        body = read_exact(sock, length - 1)
        payload = body

    pos = 1 + 16
    server = {}
    for field in FIELDS:
        server[field], pos = parse_name_list(payload, pos)

    print()
    for field in FIELDS:
        print(f"{field:18}: {server[field]}")
    sock.close()

    # 与 paramiko 4.x 的实现对照
    import paramiko
    supported = set(paramiko.Transport._kex_info)
    offered = set(server["kex"])
    print()
    print("paramiko 4.x 实现的 kex :", sorted(supported))
    print("与设备提供列表的交集      :", sorted(offered & supported) or "空")


if __name__ == "__main__":
    main()