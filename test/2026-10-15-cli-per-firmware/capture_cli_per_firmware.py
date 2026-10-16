"""N3：给**缺 CLI 原始样本的每种固件**抓一份 `display mac-address`，一次跑完三件事。

台账 `test/2026-10-14-gap-list/NOTES.md` 必采项 **N3**（V7 §4.3 的 CLI 回退门槛）。

## 为什么必须趁窗口采

V7 §4.3 写死：**「该固件的现场样本未通过前，不得让该型号走 CLI 回退」**。
仓里现存的 `display mac-address` 原始输出只覆盖 **2 种固件**：

- `test/2026-10-12-device-verify/fdb_raw_display.txt`（另有一份 `fdb_cli_now.txt`，同为
  .111 / **V200R010C00SPC600**，是同一台的两次输出，按文件数会多数一种）
- `test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt`（**V600R023C00SPC500**，
  且锁定版模板吃不下它，见 C1）

采到的 72 台覆盖 **12 种固件**（`count_firmware_variants.py` 取并集的口径，
`4+9=13` 是把两组共有的 `V200R022C00SPC500` 数了两次）→ **其余 10 种固件的第④级一直被挡着**。

## 一台设备顺手拿到三样

1. **原始输出**落 `raw/<id>-<ip>.txt`（去登录横幅，**LF**），供模板决策题（C1）用；
2. **锁定版 ntc-templates 的解析结果**——同一份样本直接判「该固件能不能进 CLI 回退」：
   解析失败/缺端口即 `fail`，**fail 不代表设备有问题，是模板规则不合这一固件的输出形态**；
3. **E4 的 `T`**：`t_connect`（SSH 建链）与 `t_cmd`（发命令到读完）分开计时。
   §15.9 记的 `.27` 上 `display mac-address` **0.51s 不含建链**，不能当 `T_round`；
   这里的 `t_connect + t_cmd` 才是回退真会花的时间。

## 纯只读

只跑一条 `display`，**不进配置视图、不 SET、不 save、不调 Netmiko `save_config()`**。
凭证从 `credential_profiles` 经 `_probe_credentials()` 解密（与 10-13 抓 V600 同一条路径）。

## 用法

```powershell
backend\\.venv\\Scripts\\python.exe -X utf8 test\\2026-10-15-cli-per-firmware\\capture_cli_per_firmware.py
```
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
RAW = HERE / "raw"
SAMPLES = ROOT / "test" / "2026-10-15-56813-sampling" / "raw"
sys.path.insert(0, str(ROOT / "backend"))

CMD = "display mac-address"

# 已有 CLI 原始样本的固件（**按固件算，不按文件数**）
ALREADY = {
    "V200R010C00SPC600": "test/2026-10-12-device-verify/fdb_raw_display.txt（+ 同台 fdb_cli_now.txt）",
    "V600R023C00SPC500": "test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt（模板吃不下）",
}

# VRP 登录横幅。按**行首无空格**匹配（10-13 已验证：首行本身就是行首）
BANNER_MARKERS = (
    "Info: The max number of VTY users on line",
    "Info: The current login time is",
    "Info: The number of VTY users",
)


def strip_banner(raw: str) -> str:
    lines = raw.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("Info: ") and any(m.split(":")[0] + ":" in ln for m in BANNER_MARKERS):
            start = i + 1
    out = []
    for ln in lines[start:]:
        if any(m.split(":")[0] + ":" in ln for m in BANNER_MARKERS):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def pick_targets() -> list[dict]:
    """每种**缺样本**的固件挑一台。以 10-15 的有效样本为候选池（设备身份自带固件）。"""
    by_firmware: dict[str, dict] = {}
    for path in sorted(SAMPLES.glob("*.json")):
        sample = json.loads(path.read_text(encoding="utf-8"))
        if sample.get("valid") is False:
            continue
        fw = sample.get("db_firmware")
        if not fw or fw in ALREADY:
            continue
        item = {"switch_id": sample["switch_id"], "ip": sample["ip"],
                "firmware": fw, "model": (sample.get("identity", {}).get("sysDescr")
                                          or "").splitlines()[0].strip()}
        # 同固件取 switch_id 最小的一台，结果确定可复现
        if fw not in by_firmware or item["switch_id"] < by_firmware[fw]["switch_id"]:
            by_firmware[fw] = item
    return [by_firmware[fw] for fw in sorted(by_firmware)]


def capture(item: dict) -> dict:
    from netpulse.crypto import load_keys
    from netpulse.db import make_engine
    from netpulse.dm_dialect import DMDialect  # noqa: F401  **注册达梦方言，漏了会报
    # `Can't load plugin: sqlalchemy.dialects:dm.dmPython`（10-15 实测踩到）
    from netpulse.models import Switch
    from netpulse.services import _probe_credentials
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from netmiko import ConnectHandler

    rec: dict = dict(item)
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == item["switch_id"])).one_or_none()
        if sw is None:
            rec["skip_reason"] = "库内找不到该 switch"
            return rec
        if not sw.ssh_profile_id:
            rec["skip_reason"] = "该设备没绑 SSH 档案（ssh_profile_id 为空）"
            return rec
        creds = _probe_credentials(keys, sw)

    t0 = time.perf_counter()
    try:
        conn = ConnectHandler(
            device_type="huawei_vrp",
            host=creds["ip_address"],
            port=int(creds.get("ssh_port") or 22),
            username=creds["ssh_username"],
            password=creds["ssh_password"],
            conn_timeout=20, timeout=60, fast_cli=False,   # fast_cli=False 走翻页处理
        )
    except Exception as exc:
        rec["skip_reason"] = f"SSH 建链失败：{type(exc).__name__}: {str(exc)[:120]}"
        return rec
    t_connect = time.perf_counter() - t0
    rec["t_connect"] = round(t_connect, 3)

    try:
        t1 = time.perf_counter()
        out = conn.send_command(CMD, read_timeout=90)
        rec["t_cmd"] = round(time.perf_counter() - t1, 3)
    except Exception as exc:
        rec["skip_reason"] = f"命令失败：{type(exc).__name__}: {str(exc)[:120]}"
        return rec
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    if any(tag in out for tag in ("Unrecognized", "Wrong parameter")):
        rec["skip_reason"] = f"命令不被接受：{out.strip()[:120]}"
        return rec

    text = strip_banner(out)
    fixture = RAW / f"{item['switch_id']}-{item['ip']}.txt"
    fixture.write_text(text, encoding="utf-8", newline="\n")   # 行尾必须是 LF
    rec["fixture"] = fixture.name
    rec["chars"] = len(text)
    rec["lines"] = len(text.splitlines())
    rec["t_total"] = round(rec["t_connect"] + rec["t_cmd"], 3)

    # ---- 锁定版模板：这份样本能不能让该固件进 CLI 回退 --------------------
    from ntc_templates.parse import parse_output

    try:
        parsed = parse_output(platform="huawei_vrp", command=CMD, data=text)
        rows = len(parsed)
        no_port = sum(1 for r in parsed if not r.get("destination_port"))
        rec.update({"template": "pass" if rows and not no_port else "warn",
                    "parsed_rows": rows, "rows_without_port": no_port,
                    "template_detail": f"{rows} 条，缺端口 {no_port} 条"})
    except Exception as exc:
        rec.update({"template": "fail",
                    "template_detail": f"{type(exc).__name__}: {str(exc)[:160]}"})
    return rec


def reparse() -> int:
    """离线重解析**已落盘的夹具**：补 §4.3 门槛要看的「缺 VLAN」与四列齐全。**不连设备。**

    抓取时只记了 `rows_without_port`，而 §4.3 的门槛（V7 第 740 行）写的是
    `destination_address` / `destination_port` / `vlan_id` / `type` **四列齐全、
    缺端口 0、缺 VLAN 0**。**少记一列指标就是没过完门槛**，这里补齐再报结论。
    """
    from ntc_templates.parse import parse_output

    path = HERE / "timing_and_template.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    for rec in doc["results"]:
        fixture = rec.get("fixture")
        if not fixture:
            continue
        text = (RAW / fixture).read_text(encoding="utf-8")
        try:
            rows = parse_output(platform="huawei_vrp", command=CMD, data=text)
        except Exception as exc:
            rec["reparse"] = {"gate_pass": False,
                              "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
            continue
        columns = sorted(rows[0]) if rows else []
        need = {"destination_address", "destination_port", "vlan_id", "type"}
        missing = {
            "mac": sum(1 for r in rows if not r.get("destination_address")),
            "port": sum(1 for r in rows if not r.get("destination_port")),
            "vlan": sum(1 for r in rows if not r.get("vlan_id")),
        }
        rec["reparse"] = {
            "rows": len(rows), "columns": columns,
            "four_columns_ok": need.issubset(columns), **{f"rows_without_{k}": v
                                                          for k, v in missing.items()},
            "gate_pass": bool(rows) and need.issubset(columns)
                         and all(v == 0 for v in missing.values()),
        }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2),
                    encoding="utf-8", newline="\n")

    print("=== 重解析（§4.3 门槛：四列齐全 + 缺端口 0 + 缺 VLAN 0）===")
    passed = [r for r in doc["results"] if r.get("reparse", {}).get("gate_pass")]
    failed = [r for r in doc["results"] if r.get("fixture")
              and not r.get("reparse", {}).get("gate_pass")]
    for rec in passed:
        rep = rec["reparse"]
        print(f"  ★ pass {rec['firmware']:<22} {rep['rows']} 条，列 {rep['columns']}")
    for rec in failed:
        print(f"  ★ 未过 {rec['firmware']:<22} {json.dumps(rec['reparse'], ensure_ascii=False)}")
    print(f"  合计 {len(passed)} 过 / {len(failed)} 未过（含模板 fail 的老结论）")
    return 0 if not failed else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reparse", action="store_true",
                        help="只对已落盘夹具重解析（不连设备），补齐缺 VLAN / 四列指标")
    args = parser.parse_args()
    if args.reparse:
        return reparse()

    RAW.mkdir(exist_ok=True)
    targets = pick_targets()
    print(f"待抓固件 {len(targets)} 种（已有样本的 {len(ALREADY)} 种不抓）：")
    for t in targets:
        print(f"    {t['firmware']:<22} id={t['switch_id']:<5} {t['ip']:<16} {t['model']}")

    results = []
    for item in targets:
        print(f"\n→ {item['firmware']} ({item['ip']}) …")
        rec = capture(item)
        results.append(rec)
        if rec.get("skip_reason"):
            print(f"   ★ 跳过：{rec['skip_reason']}")
        else:
            print(f"   建链 {rec['t_connect']}s / 命令 {rec['t_cmd']}s / 合计 {rec['t_total']}s；"
                  f"落盘 {rec['fixture']}（{rec['lines']} 行）；模板 {rec['template']} —— {rec['template_detail']}")

    (HERE / "timing_and_template.json").write_text(
        json.dumps({"cmd": CMD, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8", newline="\n")

    print("\n=== 汇总 ===")
    tally: Counter = Counter(r.get("template", "skip") for r in results)
    print(f"  模板结果：{dict(tally)}")
    ok = [r for r in results if r.get("template") == "pass"]
    warn = [r for r in results if r.get("template") == "warn"]
    bad = [r for r in results if r.get("template") == "fail"]
    skipped = [r for r in results if r.get("skip_reason")]
    if ok:
        print("  ★ 样本通过（该固件可进第④级，仍需按 §4.3 逐条走夹具验收）：")
        for r in ok:
            print(f"      {r['firmware']:<22} {r['template_detail']}")
    if warn:
        print("  ★ 解析出行但有缺端口的行（缺端口条目在采集侧会被丢弃，需注意）：")
        for r in warn:
            print(f"      {r['firmware']:<22} {r['template_detail']}")
    if bad:
        print("  ★ 模板吃不下（同 V600 的性质，属模板决策题 C1，不是设备问题）：")
        for r in bad:
            print(f"      {r['firmware']:<22} {r['template_detail']}")
    if skipped:
        print("  ★ 未取到：")
        for r in skipped:
            print(f"      {r['firmware']:<22} {r['skip_reason']}")

    ts = [r["t_total"] for r in results if "t_total" in r]
    if ts:
        ts.sort()
        print(f"  E4 的 T（含 SSH 建链）：n={len(ts)} 中位={ts[len(ts) // 2]}s "
              f"最小={ts[0]}s 最大={ts[-1]}s")
    return 0 if not skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
