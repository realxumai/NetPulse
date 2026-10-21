"""档 A 追查：`.26` 的 running-config 在 15:26 → 15:46 之间多了一行（257 → 258 行）。

**为什么必须查**：哈希变了。AGENTS.md 的护栏是「写动作前后比哈希，清不掉就停止所有写动作」，
而这里是**进入写实验之前**就已经变了——不明来源的改动必须先归因，
否则实验前后无法区分「我改的」与「别人改的」。

做法：取当前全文按段落拆开，逐段打印，人工定位可疑行。
本脚本只读。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

# ---------------------------------------------------------------- 脱敏
# ⚠ 本脚本第一版把 `display current-configuration` 全文原样落盘，**里面带着 4 行设备侧密文**
#   （`radius-server shared-key cipher ...` 与 `local-user admin password irreversible-cipher ...`）。
#   VRP 的 `cipher` 形态是可解密的，`irreversible-cipher` 虽是单向散列但同样是口令材料。
#   AGENTS.md 明令「社区和口令不写进本目录」，**这一版补上脱敏再落盘**。
#   公钥（`rsa peer-public-key` 的 public-key-code）不是秘密，保留——它本来就是公开的。
_CIPHER = re.compile(r"\b(cipher|irreversible-cipher)(\s+)\S+")


def redact(text: str) -> str:
    return _CIPHER.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", text)

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SWITCH_ID = 111
OUT_DIR = Path(__file__).resolve().parent


def creds() -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys(
        (ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip()
    )
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)).one()
        return {
            "ip": sw.ip_address, "expect_sysname": sw.name,
            "username": prof.ssh_username,
            "password": decrypt(keys, prof.ssh_password_encrypted),
            "ssh_port": prof.ssh_port or 22,
        }


def main() -> None:
    from netmiko import ConnectHandler

    c = creds()
    dev = ConnectHandler(device_type="huawei_vrp", host=c["ip"], username=c["username"],
                         password=c["password"], port=c["ssh_port"], conn_timeout=10, fast_cli=False)
    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        if (m.group(1) if m else None) != c["expect_sysname"]:
            raise SystemExit("sysname 不符，停止。")
        full = dev.send_command("display current-configuration")
        # 时间线辅助：设备运行时长与配置相关的时间戳
        version = dev.send_command("display version")
        loginfo = dev.send_command("display logbuffer | include CONFIG")
    finally:
        dev.disconnect()

    # 落盘前脱敏。哈希取**脱敏前**的原文，否则哈希会随脱敏规则变。
    (OUT_DIR / "dot26_running_config_1546.txt").write_text(redact(full), encoding="utf-8", newline="\n")
    sha = hashlib.sha256(full.encode("utf-8")).hexdigest()

    # 按 VRP 的段落分隔拆开：`#` 开头的视图块与顶层行各自成组
    blocks: list[tuple[str, list[str]]] = []
    current_head = "<top>"
    current: list[str] = []
    for line in full.splitlines():
        if line.startswith("#") and not line.startswith("# "):
            if current:
                blocks.append((current_head, current))
            current_head = line
            current = []
        elif line == "return" or line == "end":
            continue
        else:
            current.append(line)
    if current:
        blocks.append((current_head, current))

    # 只打印「有内容的段落」——VRP 里空的视图块有几百个，打出来全是噪声
    interesting = [(h, ls) for h, ls in blocks if ls]
    print(f"sha256={sha}")
    print(f"行数={len(full.splitlines())}  非空段落={len(interesting)} / 总段落={len(blocks)}")
    print("=" * 70)
    for head, lines in interesting:
        print(head)
        for ln in lines:
            print("   ", redact(ln))
        print("-" * 70)
    print("=== display version（看 uptime 是否重启）===")
    print("\n".join(l for l in version.splitlines() if "uptime" in l))
    print("=== logbuffer | include CONFIG ===")
    print(loginfo or "（无 CONFIG 相关日志）")


if __name__ == "__main__":
    main()