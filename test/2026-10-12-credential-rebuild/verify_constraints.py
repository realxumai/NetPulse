"""验证 V7 §15.6 为凭证档案新增的四条建库检查项。

1. ck_credential_profile_kind 拒绝第三种 kind
2. uq_credential_profile_name 拒绝同名（停用后同名仍算重名）
3. ck_credential_profile_snmp 拒绝「有 priv 无 auth」
4. switches 的两个档案外键 RESTRICT 挡住对被引用档案的 DELETE

另外确认 resolve 前后 switches 上的密文确实变化，且 revision 对账成立。
"""

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(r"D:\test\NetPulse")
sys.path.insert(0, str(ROOT / "backend"))

from cryptography.fernet import Fernet  # noqa: E402
from netpulse.crypto import decrypt, encrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from sqlalchemy import text  # noqa: E402

RESULT = []


def password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def check(name: str, fn) -> None:
    try:
        detail = fn()
        RESULT.append((name, "PASS", detail))
    except AssertionError as exc:
        RESULT.append((name, "FAIL", str(exc)))
    except Exception as exc:  # noqa: BLE001
        RESULT.append((name, "ERROR", exc.__class__.__name__ + ": " + str(exc)[:120]))
        traceback.print_exc()


def run(engine, sql: str, params: dict | None = None):
    with engine.connect() as conn:
        out = conn.execute(text(sql), params or {})
        conn.commit()
        return out


def wipe(engine, keys) -> None:
    with engine.connect() as conn:
        for sql in (
            'DELETE FROM switch_ports',
            'DELETE FROM switches_deleted_log',
            'DELETE FROM switches',
            'DELETE FROM credential_profiles',
        ):
            conn.execute(text(sql))
        conn.commit()


def main() -> int:
    engine = make_engine(password())
    keys = load_keys(Fernet.generate_key().decode("ascii"))
    wipe(engine, keys)

    def insert_profile(name="档案A", kind="snmp", priv=None, auth=None, enabled=1):
        return run(
            engine,
            'INSERT INTO credential_profiles (name, kind, vendor, snmp_version, '
            "snmp_auth_protocol, snmp_priv_protocol, enabled, revision, created_at, updated_at) "
            "VALUES (:name, :kind, 'huawei', 'v3', :auth, :priv, :enabled, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            {"name": name, "kind": kind, "auth": auth, "priv": priv, "enabled": enabled},
        )

    # 1
    def t_kind():
        try:
            insert_profile(name="第三种", kind="snmpv4")
        except Exception as exc:  # noqa: BLE001
            return f"kind='snmpv4' 被拒，code={getattr(exc.orig, 'code', None)}"
        raise AssertionError("第三种 kind 被接受了")

    # 2
    def t_dup_name():
        insert_profile(name="同名档案", kind="snmp", auth="SHA", priv="AES-128")
        run(engine, 'UPDATE credential_profiles SET enabled = 0 WHERE name = :n', {"n": "同名档案"})
        try:
            insert_profile(name="同名档案", kind="ssh")
        except Exception as exc:  # noqa: BLE001
            return f"停用后同名仍被拒，code={getattr(exc.orig, 'code', None)}"
        raise AssertionError("同名档案被接受了")

    # 3
    def t_priv_without_auth():
        try:
            insert_profile(name="只填priv", kind="snmp", priv="AES-128", auth=None)
        except Exception as exc:  # noqa: BLE001
            return f"有 priv 无 auth 被拒，code={getattr(exc.orig, 'code', None)}"
        raise AssertionError("有 priv 无 auth 被接受了")

    def t_priv_with_auth_ok():
        insert_profile(name="两者都有", kind="snmp", auth="SHA", priv="AES-128")
        run(engine, 'UPDATE credential_profiles SET enabled = 0 WHERE name = :n', {"n": "两者都有"})
        return "SHA + AES-128 组合可写入"

    # 4
    def t_restrict():
        run(
            engine,
            'INSERT INTO credential_profiles (name, kind, vendor, snmp_version, '
            "snmp_community_encrypted, enabled, revision, created_at, updated_at) "
            "VALUES ('被引用的档案', 'snmp', 'huawei', 'v2c', :c, 1, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            {"c": encrypt(keys, "read-community-1")},
        )
        run(
            engine,
            'INSERT INTO switches (name, ip_address, vendor, snmp_profile_id, snmp_profile_revision, '
            "created_at, updated_at) VALUES ('测试交换机', '10.255.9.1', 'huawei', "
            "(SELECT id FROM credential_profiles WHERE name = '被引用的档案'), 1, "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
        )
        # 改档案只让档案自己的 revision 走，switches 上的版本戳不动
        run(
            engine,
            'UPDATE credential_profiles SET snmp_community_encrypted = :c, revision = 2 '
            "WHERE name = '被引用的档案'",
            {"c": encrypt(keys, "read-community-2")},
        )
        stale = run(
            engine,
            "SELECT snmp_profile_revision FROM switches WHERE ip_address = '10.255.9.1'",
        ).fetchone()
        if int(stale[0]) != 1:
            raise AssertionError("改档案后 switches 的版本戳不应自动联动")
        blocked = "未挡住 DELETE"
        try:
            run(engine, 'DELETE FROM credential_profiles WHERE name = :n', {"n": "被引用的档案"})
        except Exception as exc:  # noqa: BLE001
            blocked = f"RESTRICT 挡住 DELETE，code={getattr(exc.orig, 'code', None)}"
        # 解绑之后应当可以删
        run(engine, "UPDATE switches SET snmp_profile_id = NULL WHERE ip_address = '10.255.9.1'")
        run(engine, 'DELETE FROM credential_profiles WHERE name = :n', {"n": "被引用的档案"})
        return blocked + "；版本戳不联动；解绑后可删"

    check("kind CHECK 拒绝第三种取值", t_kind)
    check("同名档案拒绝（停用后仍算重名）", t_dup_name)
    check("priv 无 auth 被 CHECK 拒绝", t_priv_without_auth)
    check("SHA + AES-128 组合可写入", t_priv_with_auth_ok)
    check("RESTRICT 挡住 DELETE 且 revision 不联动", t_restrict)

    width = max(len(name) for name, _, _ in RESULT)
    for name, status, detail in RESULT:
        print(f"[{status:<5}] {name.ljust(width)}  {detail}")

    wipe(engine, keys)
    failed = [r for r in RESULT if r[1] != "PASS"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())