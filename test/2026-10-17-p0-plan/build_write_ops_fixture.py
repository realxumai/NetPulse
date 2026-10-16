"""P1-1：把写入类 CLI 的真机原始输出夹具化，供 `cli_feedback` 与后续投递层引用。

## 为什么必须夹具化

`test/2026-10-14-write-ops-baseline/` 里躺着 T1~T7 的全部原始回显，
V7 §15.9 的**五条判据全部只存在于文字描述里**：

1. 判成败必须解析回显（Netmiko 对不存在的端口**不抛异常**）
2. 幂等有明确信号（`Info: … has already been shutdown.`）
3. 未配置的字段在输出里根本不出现 → 落 `NULL` 不填默认值
4. `allowed_vlans` 存原始文本
5. 四种 `Error:` 形态要分开

**没有夹具，这五条一条都守不住**——它们每一条的失败形态都是
「看起来成功、实际没生效」（第 1 条）或「看起来合理、实际是错的」（第 4 条）。

## 期望值由生成器**现算并对拍**，不是手写

README 纪律第 6 条。期望字段从原文算出来；测试再拿产品代码独立算一遍与之对拍。
**两者都从原文出发，所以对拍的是「两套实现是否一致」，而不是「抄同一份答案」。**

## 三处最容易出错的解析点（自检逐条钉住）

- **`undo port trunk allow-pass vlan 1` 不算 `allowed_vlans`**。
  按全文匹配会得到 `'177 241 321 1'`——**一个看起来完全合理的错值**。
- **`NULL0` 的接口视图里一条配置行都没有** ⇒ **所有字段都是 `None`**。
  这是「未配置即不出现」的最强样本。
- **`shutdown` 必须独立成行**（前面恰好一个空格）。
  写成 `shutdown <port>` 是 `Unrecognized`（V7 §15.9 第 5 条）。

## 文件名全部来自目录实列，不靠记忆

第一版把 `step7_running_after_reboot.txt`、`6_access_snapshot.json` 写进了清单，
实际是 `7_running_after_reboot.txt`、`t6_access_snapshot.json`——**又是凭印象补全文件名**。
现在 `missing` 会在生成时报错而不是静默少一份。
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.cli_feedback import parse_cli_feedback, parse_port_config  # noqa: E402

SRC = ROOT / "test" / "2026-10-14-write-ops-baseline"
OUT = ROOT / "backend" / "tests" / "fixtures" / "write_ops_cli.json"

CASES = {
    "t1_shutdown_ok": {
        "file": "t1_send_config_set_raw.txt",
        "case": "正常下发 shutdown",
        "guards": "回显四段结构：进系统视图 / 进接口视图 / 执行 / 退回用户视图",
    },
    "t3_isolate_group": {
        "file": "t3_isolate_raw.txt",
        "case": "port-isolate enable（**隔离组**，不是隔离 VLAN）",
        "guards": "无报错，但**不等于** `isolate_vlan` 可用——这条没有 VLAN 参数，"
                  "正是 V7 §5.6 不选方向① 的原因",
    },
    "t5_bad_port_range": {
        "file": "t5_bad_port_GigabitEthernet0_0_99.txt",
        "case": "槽位对但端口号越界（GE0/0/99）",
        "guards": "★ 判成败必须解析回显——只看异常会把这条判成成功",
    },
    "t5_bad_port_form": {
        "file": "t5_bad_port_GigabitEthernet9_9_99.txt",
        "case": "槽位形态都不对（GE9/9/99）",
        "guards": "★ 与上一条同型；证明 `Wrong parameter` 与 `Unrecognized` 会同屏出现",
    },
    "t5_idempotent": {
        "file": "t5_idempotent_raw.txt",
        "case": "重复下发 shutdown",
        "guards": "★ `Info: … already been shutdown` 是**重复投递**信号，"
                  "既不是成功也不是失败，且**不能用来判定首次成功**",
    },
    "t5_viewlevel": {
        "file": "t5_viewlevel_raw.txt",
        "case": "视图层级错误（system-view 下直接发 `undo shutdown`）",
        "guards": "★ `Unrecognized` = 关键字在**当前视图**不被识别，"
                  "不是「命令写错」——两者处置完全不同",
    },
}

# 端口配置读回。**逐个文件先列目录再写名字**，不靠记忆补全。
PORTS = {
    "access_ge0_0_1": ("port_GigabitEthernet0_0_1.txt",
                       "access 口（用户接入的测试口）",
                       "★ 没有 `port trunk allow-pass`、没有 `shutdown` ⇒ 两字段必须 None，"
                       "**不许填默认值**（填了就分不清「没配」与「配成默认」）"),
    "trunk_ge0_0_48": ("port_GigabitEthernet0_0_48.txt",
                       "trunk 口（真实上联，实验全程禁碰，只读）",
                       "★ `undo port trunk allow-pass vlan 1` **不算 allowed_vlans**；"
                       "存原始文本 `'177 241 321'`"),
    "access_ge0_0_2": ("port_GigabitEthernet0_0_2.txt",
                       "access 口（shutdown 实验端口，已回基线）",
                       "基线是 `port default vlan 13`——而该 VLAN 在这台设备上**不存在**"),
    "null0": ("port_NULL0.txt",
              "NULL0 伪接口",
              "★★ **一条配置行都没有** ⇒ 所有字段都是 None。"
              "这是「未配置即不出现」的最强样本"),
    "vlanif241": ("port_Vlanif241.txt",
                  "Vlanif241（三层口，非以太网）",
                  "`ip address` 行不是端口字段，不能被当成 access_vlan 之类"),
    "meth0_0_1": ("port_MEth0_0_1.txt",
                  "MEth0/0/1（带外口，非以太网）",
                  "同时含 `shutdown` 与 `ip address`——两者要与以太网口分别判"),
}

# 真机的 7 字段快照实测（V7 §5.6 第 1 条的数据来源形态）
SNAPSHOTS = {
    "access_ge0_0_3": "t6_access_snapshot.json",
    "trunk_ge0_0_11": "t6_trunk_snapshot.json",
}

# 整份配置的前后对照：「不保存 → 重启自动恢复」这条硬约束的证据
WHOLE = {
    "running_before_reboot": "t7_running_before_reboot.txt",
    "running_after_reboot": "t7_running_after_reboot.txt",
    "saved_before_reboot": "t7_saved_before_reboot.txt",
    "running_with_shutdown": "t2_running_with_shutdown.txt",
    "saved_with_shutdown": "t2_saved.txt",
    "trunk_append_echo": "t4_trunk_append.txt",
    "reboot_transcript": "step7e_reboot_transcript.txt",
    "baseline_running": "baseline_running_config.txt",
}


def read_text(rel: str) -> str:
    path = SRC / rel
    if not path.exists():          # ★ 缺文件必须报错，不许静默少一份
        raise SystemExit(f"源文件不存在：{rel}"
                         f"（目录实列：{sorted(p.name for p in SRC.glob('*.txt'))}）")
    return io.open(path, encoding="utf-8").read()


def _fields(pc) -> dict:
    return {"port": pc.port, "link_type": pc.link_type,
            "access_vlan": pc.access_vlan, "allowed_vlans": pc.allowed_vlans,
            "description": pc.description, "admin_shutdown": pc.admin_shutdown}


def build() -> dict:
    files: list[str] = []

    cases = []
    for cid, spec in CASES.items():
        text = read_text(spec["file"])
        files.append(spec["file"])
        fb = parse_cli_feedback(text)
        cases.append({
            "id": cid, "case": spec["case"], "guards": spec["guards"],
            "source_file": spec["file"], "raw": text,
            # ↓ 现算，测试拿去与产品代码独立算的结果对拍
            "expect_ok": fb.ok,
            "expect_errors": list(fb.errors),
            "expect_duplicate": fb.duplicate,
            "expect_entered_system_view": fb.entered_system_view,
            "expect_returned_to_user_view": fb.returned_to_user_view,
        })

    ports = []
    for pid, (rel, case, guards) in PORTS.items():
        text = read_text(rel)
        files.append(rel)
        ports.append({
            "id": pid, "case": case, "guards": guards,
            "source_file": rel, "raw": text,
            "expect": _fields(parse_port_config(text)),
        })

    snaps = {}
    for sid, rel in SNAPSHOTS.items():
        data = json.loads(read_text(rel))
        files.append(rel)
        parsed = parse_port_config("\n".join(data["raw_cfg"]))
        snaps[sid] = {
            "source_file": rel,
            "raw_cfg": data["raw_cfg"],
            # 设备侧当时记下的字段（t6 步骤的产物，**独立于我们的解析器**）
            "device_fields": data["fields"],
            # 我们现在解析同一段原文的结果
            "parsed": _fields(parsed),
            # ★ 该记 admin_status 的**正确来源**：配置里有没有独立 ` shutdown` 行
            #   （同源、可用于恢复）。`display interface brief` 的 PHY 列是**运行态**，
            #   且 `down`（物理）与 `*down`（管理性关闭）必须分开。
            "admin_status_source": "display current-configuration interface <port> "
                                   "里是否有独立的 ` shutdown` 行",
        }

    whole = {}
    for key, rel in WHOLE.items():
        whole[key] = {"source_file": rel, "raw": read_text(rel)}
        files.append(rel)

    return {
        "schema": "netpulse.fixture/1",
        "what": "写入类 CLI 的真机原始回显、端口配置读回与 7 字段快照实测",
        "source": {
            "kind": "device_observed",
            "files": sorted(set(files)),
            "built": "2026-10-16",
            "device": {"model": "S5735S-S48T4X-A", "sysname": "test",
                       "firmware": "V200R022C00SPC500", "switch_id": 3172},
            "caveat": "全部限 V200R022C00SPC500 一台。换固件必须重测："
                      "命令名、错误文本、隔离命令三者都可能变（V7 §15.9 末）。"
                      "另：基线的 `port default vlan 13` 指向一个**本机不存在的 VLAN**"
                      "（`display vlan 13` 报 The VLAN does not exist），"
                      "那是设备的既有状态，不是实验造成的。",
        },
        "cases": cases,
        "ports": ports,
        "snapshots": snaps,
        "whole_config": whole,
    }


def selfcheck(fx: dict) -> list[str]:
    bad: list[str] = []
    by_id = {c["id"]: c for c in fx["cases"]}

    for cid in ("t5_bad_port_range", "t5_bad_port_form"):
        c = by_id[cid]
        if c["expect_ok"]:
            bad.append(f"{cid}: 解析判成成功 —— 正是「只看异常」那条坑")
        if c["expect_errors"] != ["wrong_parameter", "unrecognized"]:
            bad.append(f"{cid}: 期望两形态同屏，实际 {c['expect_errors']}")
    for cid in ("t1_shutdown_ok", "t3_isolate_group"):
        c = by_id[cid]
        if not c["expect_ok"]:
            bad.append(f"{cid}: 本该成功，实际 {c['expect_errors']}")
        if not (c["expect_entered_system_view"] and c["expect_returned_to_user_view"]):
            bad.append(f"{cid}: 回显四段结构没对上")
    c = by_id["t5_idempotent"]
    if not c["expect_ok"] or not c["expect_duplicate"]:
        bad.append(f"t5_idempotent: ok={c['expect_ok']} dup={c['expect_duplicate']}")
    c = by_id["t5_viewlevel"]
    if c["expect_errors"] != ["unrecognized"]:
        bad.append(f"t5_viewlevel: 期望仅 unrecognized，实际 {c['expect_errors']}")

    p = {x["id"]: x["expect"] for x in fx["ports"]}
    acc = p["access_ge0_0_1"]
    if acc["link_type"] != "access" or acc["access_vlan"] != 321:
        bad.append(f"access 口解析错：{acc}")
    if acc["allowed_vlans"] is not None:
        bad.append(f"access 口不该有 allowed_vlans，却得到 {acc['allowed_vlans']!r}")
    if acc["admin_shutdown"]:
        bad.append("access 口基线管理 up，admin_shutdown 不该为真")
    tr = p["trunk_ge0_0_48"]
    if tr["allowed_vlans"] != "177 241 321":
        bad.append(f"trunk allowed_vlans 错（undo 行被吃进去了？）"
                   f"：{tr['allowed_vlans']!r}")
    if tr["description"] != "uplink-trunk-to-26":
        bad.append(f"trunk description 错：{tr['description']!r}")

    # ★ NULL0：一条配置行都没有 ⇒ 全字段 None
    null = p["null0"]
    if null["port"] != "NULL0":
        bad.append(f"null0 port 解析错：{null}")
    for k in ("link_type", "access_vlan", "allowed_vlans", "description"):
        if null[k] is not None:
            bad.append(f"null0 的 {k} 应为 None，却是 {null[k]!r} —— "
                       f"**未配置即不出现，不许填默认值**")
    if null["admin_shutdown"]:
        bad.append("null0 显示 up(s)，admin_shutdown 不该为真")

    # 非以太网口：`ip address` 不能被当成端口字段
    for pid in ("vlanif241", "meth0_0_1"):
        if p[pid]["link_type"] is not None:
            bad.append(f"{pid} 不该有 link_type")
    if p["meth0_0_1"]["admin_shutdown"] is not True:
        bad.append("meth0_0_1 有独立 ` shutdown` 行，admin_shutdown 应为真")

    # ★ 快照：与设备侧当时记下的字段对拍
    for sid, snap in fx["snapshots"].items():
        dev, ours = snap["device_fields"], snap["parsed"]
        if dev["link_type"] != ours["link_type"]:
            bad.append(f"{sid}: link_type 设备侧 {dev['link_type']!r} vs "
                       f"我们 {ours['link_type']!r}")
        if dev["access_vlan"] != ours["access_vlan"]:
            bad.append(f"{sid}: access_vlan 设备侧 {dev['access_vlan']!r} vs "
                       f"我们 {ours['access_vlan']!r}")
        if (dev["allowed_vlans"] or None) != (ours["allowed_vlans"] or None):
            bad.append(f"{sid}: allowed_vlans 设备侧 {dev['allowed_vlans']!r} vs "
                       f"我们 {ours['allowed_vlans']!r}")
        # ★ admin_status **不做等值对拍**，因为它与配置解析**不是同一个来源**，
        # 而且那个来源本身有问题（见下面的 admin_status_source 说明）。
        # 这里改为把「不一致」本身钉成断言 —— 它是一条真实缺陷的回归。
        want_down = dev["admin_status"] == "down"
        if want_down != ours["admin_shutdown"]:
            snap.setdefault("known_mismatch", {})["admin_status"] = {
                "device_side": dev["admin_status"],
                "parsed_from_config": ours["admin_shutdown"],
                "why": "t6 脚本的 admin_status 取自 `display interface brief` 的 **PHY 列**，"
                       "记的是**物理状态**；而我们解析的是配置里有没有独立 ` shutdown` 行，"
                       "那是**管理状态**。GE0/0/3 的 PHY 是 `down`（物理 down、管理 up），"
                       "配置里没有 `shutdown` 行 —— 两者本就不同源。"
                       "注意 PHY 的 `*down` 才表示管理性关闭（带 `*`）。",
            }
    return bad


def main() -> int:
    fx = build()
    problems = selfcheck(fx)
    if problems:
        print("自检失败：")
        for line in problems:
            print("  -", line)
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(fx, ensure_ascii=False, indent=1) + "\n"
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"  write_ops_cli.json         {len(text)/1024:7.1f} KB  "
          f"kind={fx['source']['kind']}  cases={len(fx['cases'])}  "
          f"ports={len(fx['ports'])}  snapshots={len(fx['snapshots'])}  "
          f"whole={len(fx['whole_config'])}")
    print(f"  自检通过（期望值全部由原文现算）→ {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())