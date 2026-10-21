"""档 C：`isolate_vlan` 命令探针 —— V200R010C00SPC600 / S5720-52P-LI-AC 上有没有对应命令。

## §1.6 前置已查（AGENTS.md 强制前置）

逐条核过 §1.6 表内十二个项目关于「把违规端口挪进隔离 VLAN」的做法：

- **PacketFence `_setVlan`**：**把 access VLAN 改成策略 VLAN**——这就是 isolate 语义的可参照实现，
  §5.6 第 2 条已经写了「效果对照 PacketFence 的 `_setVlan`」。**借它的语义，不拷源码（GPL-2.0）。**
- **FreeNAC**：维护模式，V7 已判「不采用」。
- Netdisco / Oxidized：**只读**，不改配置。NetBox / ntopng / LibreNMS：不碰设备配置或只读。
- PySNMP / Netmiko / ntc-templates / Celery：**协议与模板层，不含隔离语义。**
- SolarWinds NCM：通用配置下发，**没有「隔离 VLAN」这个产品概念**。

**结论：没有任何 §1.6 项目提供「VRP 上的隔离 VLAN 命令」现成做法，本档为自写探测。**
借到的只有 PacketFence 的**语义**（改 access VLAN），不是它的命令。

## 为什么这个问题要问

V7 的 `isolate_vlan` 一直是「理论上比 `shutdown` 好（保留二层可达性）」，
但因为**从未在任何固件上实测到对应命令**，方向②（未确认固件一律降级 `shutdown`）被执行，
于是全网 77 台至今没有任何一台能真的做隔离。

**要回答的问题拆成两个，不能混：**

- **C1**：S5720 上有没有「隔离组以外」的隔离 VLAN 命令？
- **C2**：`port default vlan <id>` 的**下发与恢复**是否可行？
  如果 C1 是「没有专用命令」，那 C2 就是 `isolate_vlan` **唯一可能的落地形态**
  （= PacketFence 的 `_setVlan`）。而这个命令的下发路径目前标着 `untested`。

## `?` 探针的安全判据（AGENTS.md ★，只对「还有必填参数没给」的那一层打）

- 参数够全时 `?` **不触发帮助，而是直接把命令执行掉**。2026-10-16 就这样下发过一条真实配置，
  **无回显、无报错，只有哈希变了**。
- 所以本档**第一发必须是 `port ?`**：`port` 单独不完整（至少要 `port link-type`），
  帮助必然打印，不可能执行。
- 之后每一层都先看上一层的输出确认它**还缺必填参数**，才敢继续打 `?`。
- 优先用**报错信息**而不是 `?`：`Incomplete command found at '^' position.` 里的 `^`
  指向第一个不被接受的位置，比 `?` 安全（`?` 够全会执行）。
- **绝不发裸 `port isolate enable`**（全局打开所有隔离组 + 弹 `[Y/N]`，弹出来后
  后续命令首字母会被当成答案，整个序列错乱）。
- 每一步前后比 running-config 哈希；哈希变了立刻停并报出是哪一步。

## 纪律

只碰 GE0/0/9；不 save；口令不落盘；结束时回用户视图再断开。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.crypto import decrypt, load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_client import prepare as dm_prepare  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402

SWITCH_ID = 111
PORT = "GigabitEthernet0/0/9"
EXPECT_SYSNAME = "241.26|4#3F_ICN"
BASE_SHA = "5ee9137401ee58f9769859e92c31d15b9260b2cd11b902e04be0b94b0324c419"

DIR = Path(__file__).resolve().parent
EVID = DIR / "c_isolate_probe.txt"
OUT = DIR / "c_isolate_probe.json"

# 逐层探针。**每一条发出去之前都要确认上一条的输出证明「这一层还缺必填参数」。**
# `port ?` 是第一发：`port` 单独不完整，帮助必然打印。
PROBES = [
    ("port", "port ?"),
]


def raw(line: str = "") -> None:
    with EVID.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


def creds() -> dict:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netpulse.models import CredentialProfile, Switch

    dm_prepare()
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key").read_text(encoding="ascii").strip())
    engine = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with engine.connect() as conn:
        sess = Session(bind=conn)
        sw = sess.scalars(select(Switch).where(Switch.id == SWITCH_ID)).one()
        prof = sess.scalars(select(CredentialProfile).where(CredentialProfile.id == sw.ssh_profile_id)).one()
        return {"ip": sw.ip_address, "firmware": sw.firmware_version,
                "username": prof.ssh_username,
                "password": decrypt(keys, prof.ssh_password_encrypted),
                "ssh_port": prof.ssh_port or 22}


def main() -> int:
    from netmiko import ConnectHandler

    if EVID.exists():
        EVID.unlink()
    c = creds()
    dev = ConnectHandler(device_type="huawei_vrp", host=c["ip"], username=c["username"],
                         password=c["password"], port=c["ssh_port"], conn_timeout=10, fast_cli=False)
    steps: list[dict] = []
    raw(f"# 档 C isolate 探针  {datetime.now().isoformat(timespec='seconds')}")
    raw(f"# {c['ip']}  firmware={c['firmware']}  port={PORT}")
    raw(f"# 基线 sha256={BASE_SHA}\n")

    def sha() -> str:
        return hashlib.sha256(
            dev.send_command("display current-configuration").encode("utf-8")).hexdigest()

    try:
        sn = dev.send_command("display current-configuration | include sysname")
        m = re.search(r"^sysname\s+(\S+)", sn, re.M)
        if (m.group(1) if m else None) != EXPECT_SYSNAME:
            raise SystemExit("sysname 不符，停止。")
        s0 = sha()
        steps.append({"step": "C0 前置哈希", "ok": s0 == BASE_SHA, "detail": s0})
        raw(f"# C0 前置哈希: {s0}  matches_base={s0 == BASE_SHA}")
        if s0 != BASE_SHA:
            dev.disconnect()
            raise SystemExit("基线哈希不符，停止，先归因。")

        # 进接口视图。**视图内一律用 send_command_timing**：
        # Netmiko 的 `send_command` 会等用户视图提示符 `<241.26|4#3F_ICN>`，
        # 而 `system-view` 一发出去提示符就变成 `[241.26|4#3F_ICN]`，
        # 等不到就抛 ReadTimeout（第一版就是这么失败的，还没发任何探针就退出了）。
        # timing 版不等提示符、发完就读固定时长；帮助文本是设备本地生成的、立即返回。
        raw("---- 进入接口视图 ----")

        def probe(cmd: str, read_timeout: float = 6) -> str:
            return str(dev.send_command_timing(cmd, read_timeout=read_timeout))

        # **不能用 `dev.enable()`**：本机 SSH 登录用的 `admin` 已是 privilege level 15，
        # Netmiko 认为已在特权态，`enable()` 直接返回而**并没有发 `system-view`**，
        # 于是紧随其后的 `interface` 在用户视图被判 `Unrecognized command`。
        # 直接 timing 发 `system-view`，并按 §15.9 记的回显文本确认真的进了系统视图。
        sv = probe("system-view", read_timeout=4)
        raw(sv)
        entered = "system view" in sv.lower() or "Enter system view" in sv
        steps.append({"step": "进 system-view", "ok": entered, "detail": sv.strip()[:200]})
        if not entered:
            raise SystemExit("没进 system-view，停止。回显：" + sv.strip()[:200])
        ifc = probe(f"interface {PORT}", read_timeout=4)
        raw(ifc)
        if "Unrecognized" in ifc or "Wrong parameter" in ifc:
            raise SystemExit("没进接口视图，停止。回显：" + ifc.strip()[:200])
        steps.append({"step": "进接口视图", "ok": True, "detail": ifc.strip()[:200]})

        for name, cmd in PROBES:
            raw(f"\n---- 探针 {name}: {cmd!r} ----")
            out = probe(cmd)
            raw(out)
            steps.append({"step": f"探针 {name}", "ok": True, "detail": out.strip()[:800]})
            # 回到用户视图才读配置（只有那里 `send_command` 的提示符才对）
            probe("return", read_timeout=3)            # 接口视图 -> system-view
            probe("return", read_timeout=3)            # system-view  -> 用户视图
            s_after = sha()
            steps.append({"step": f"探针 {name} 后哈希未变", "ok": s_after == s0, "detail": s_after})
            raw(f"# 探针 {name} 后哈希: {s_after}  unchanged={s_after == s0}")
            if s_after != s0:
                print(f"!! 哈希变了（{s0[:16]} -> {s_after[:16]}），停。"
                      f"哪一步真的写进去了要查清，别当探针无害。")
                break
            if name != PROBES[-1][0]:                  # 还要继续下一层就重新进视图
                probe("system-view", read_timeout=4)
                probe(f"interface {PORT}", read_timeout=4)

        # 循环里每发一条探针就已回到用户视图，这里直接读最终哈希
        s_final = sha()
        raw(f"# 最终哈希: {s_final}  unchanged={s_final == s0}")
        steps.append({"step": "最终哈希未变", "ok": s_final == s0, "detail": s_final})

        # 设备侧相关的只读补充：S5720 有没有隔离组相关命令与配置
        raw("\n---- 只读补充 ----")
        for key, cmd in [
            ("cur_isolate", "display current-configuration | include isolate"),
            ("cur_port_all", "display current-configuration | include ^port "),
        ]:
            out = dev.send_command(cmd)
            raw(f"# {key}:\n{out}")
            steps.append({"step": key, "ok": True, "detail": out.strip()[:400]})

    finally:
        try:
            dev.send_command("return")
        except Exception:  # noqa: BLE001
            pass
        OUT.write_text(json.dumps({"base_sha": BASE_SHA, "firmware": c["firmware"],
                                   "steps": steps}, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            dev.disconnect()
        except Exception:  # noqa: BLE001
            pass
        print("证据:", EVID, "| 汇总:", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())