"""探一下设备的 SSH 服务端支持哪些算法。

只做握手与算法协商，不认证、不建 shell、不发任何命令。
目的是判断 Netmiko 默认能不能连上，以及需要放宽哪些参数。
"""

import os
import socket
import sys
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

import paramiko  # noqa: E402


from netpulse.crypto import decrypt, load_keys  # noqa: E402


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
    return {
        "ip": row[0],
        "port": row[1] or 22,
        "username": row[2],
        "password": decrypt(keys, row[3]) if row[3] else None,
    }


def main():
    target = load_target()
    sock = socket.create_connection((target["ip"], target["port"]), timeout=15)
    sock.settimeout(15)
    banner = sock.recv(256)
    print("server banner:", banner[:120])
    sock.close()

    # paramiko 默认算法集太窄，先放宽到超集，只为看清服务端提供什么。
    # 这一步只做握手与算法协商，不认证、不建 shell。
    transport = paramiko.Transport((target["ip"], target["port"]))
    transport.banner_timeout = 15
    transport._preferred_kex = [
        "curve25519-sha256", "curve25519-sha256@libssh.org",
        "ecdh-sha2-nistp521", "ecdh-sha2-nistp384", "ecdh-sha2-nistp256",
        "diffie-hellman-group-exchange-sha256", "diffie-hellman-group-exchange-sha1",
        "diffie-hellman-group18-sha512", "diffie-hellman-group17-sha512",
        "diffie-hellman-group16-sha512", "diffie-hellman-group15-sha512",
        "diffie-hellman-group14-sha256", "diffie-hellman-group14-sha1",
        "diffie-hellman-group1-sha1",
    ]
    try:
        transport.start_client(timeout=15)
    except Exception as exc:  # noqa: BLE001
        # _parse_kex_init 在挑到双方都支持的算法之后才会失败，
        # 此时服务端提供的列表已经挂在 transport 上了。
        print(f"[握手未完成] {exc.__class__.__name__}: {str(exc)[:100]}")
    print()
    print("服务端提供的 kex 算法:")
    for name in getattr(transport, "server_key_algorithms", []) or []:
        print("   ", name)
    print()
    print("服务端提供的 host key 算法:")
    for name in getattr(transport, "_server_key_algos", []) or []:
        print("   ", name)
    print()
    print("paramiko 4.x 仍实现的 kex:")
    for name in sorted(paramiko.Transport._kex_info):
        print("   ", name)
    transport.close()


if __name__ == "__main__":
    main()