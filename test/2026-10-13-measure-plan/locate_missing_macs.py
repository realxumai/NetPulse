"""在 407（V600 / YunShan）上用**华为官方命令**定位那 17 条 MAC 去哪了。

背景：`hwdbDynFdbTable` 的索引是 MAC + VLAN + VSI 名，**没有 BD、没有隧道这一维**。
华为官方命令列表里却有按 BD 和按隧道分类的子命令：
    display mac-address static bridge-domain bd-id
    display mac-address tunnel [ verbose ]
    display mac-address dynamic interface <type> <num>

所以要回答的是：那 17 条属于哪一类。只读命令，不改配置。
"""

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(r"D:\test\NetPulse")
HERE = ROOT / "test" / "2026-10-13-measure-plan"
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.models import Switch  # noqa: E402
from netpulse.services import _probe_credentials  # noqa: E402

TARGET = 407

# 全部是 display 开头的只读命令。不用 | include 之外的任何东西。
COMMANDS = [
    ("总表", "display mac-address"),
    ("隧道条目", "display mac-address tunnel verbose"),
    ("桥域列表", "display bridge-domain"),
    ("上联口的动态条目", "display mac-address dynamic interface 10GE 1/0/1"),
    ("VLAN 179 的动态条目", "display mac-address dynamic vlan 179"),
    ("MAC 学习限制", "display mac-limit"),
]


def main() -> int:
    keys = load_keys((ROOT / "backend" / ".runtime" / "master.key")
                     .read_text(encoding="ascii").strip())
    eng = make_engine((ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip())
    with Session(eng) as s:
        sw = s.scalars(select(Switch).where(Switch.id == TARGET)).one()
        creds = _probe_credentials(keys, sw)

    from netmiko import ConnectHandler

    conn = ConnectHandler(device_type="huawei_vrp", host=creds["ip_address"], port=22,
                          username=creds["ssh_username"], password=creds["ssh_password"],
                          conn_timeout=20, timeout=60, fast_cli=False)
    out = {}
    try:
        for label, cmd in COMMANDS:
            try:
                t0 = time.time()
                res = conn.send_command(cmd, read_timeout=120)
                out[label] = {"cmd": cmd, "chars": len(res), "lines": len(res.splitlines()),
                              "text": res}
                print(f"  [{label:<14}] 「{cmd}」 {len(res)} 字符 / "
                      f"{len(res.splitlines())} 行  用时 {time.time()-t0:.1f}s")
            except Exception as exc:  # noqa: BLE001
                out[label] = {"cmd": cmd, "error": f"{type(exc).__name__}: {exc}"}
                print(f"  [{label:<14}] 「{cmd}」 失败：{type(exc).__name__}: {exc}")
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass

    (HERE / "v600_cli_classify.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n原文已落 v600_cli_classify.json")

    # ---- 关键交叉核对：那 17 条出现在哪个命令的输出里 ----
    lost = set(json.loads((HERE / "v600_reconcile.json").read_text(encoding="utf-8"))["cli_only"])
    print(f"\n待定位的 {len(lost)} 条 MAC（SNMP 侧缺、CLI 总表有）：")
    for mac in sorted(lost):
        print("   ", mac)

    print(f"\n在各类命令的输出里找它们：")
    for label, _cmd in COMMANDS:
        blob = out.get(label, {}).get("text", "")
        if not blob:
            continue
        found = []
        for mac in sorted(lost):
            hyphen = mac.replace(":", "-")
            # CLI 用 4 位一组横杠、略前导零；两种写法都找
            groups = [mac[i:i + 2] for i in range(0, 12, 2)]
            cli_form = "-".join(groups)
            if hyphen in blob or cli_form.upper() in blob.upper():
                found.append(mac)
        print(f"   {label:<16} 命中 {len(found):>2} / {len(lost)}"
              f"{'   <<<' if found else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
