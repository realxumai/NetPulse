"""取一份 `display mac-address` 原始文本，用锁定版 ntc-templates 试解析。

§15.1 要求 CLI 回退必须用锁定版 ntc-templates 的 huawei_vrp_display_mac-address，
样本未通过前该型号不得进入 CLI 回退。这一步把「模板能不能用」这件事测出来，
而不是靠人工读输出判断。

两段：
  1. SSH 取原始文本（只读），落盘 fdb_raw_display.txt 作为夹具
  2. 用 backend/.venv 里锁定版本的 ntc-templates 解析，与 fdb_from_cli.json 对账

口令由环境变量传入，不打印。
"""

import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, "D:/test/NetPulse/backend")


async def grab_raw():
    """用 netmiko 抓原始输出。

    不要用裸 paramiko 的 exec_command：VRP 会按终端宽度分页，28 行就已经
    打出 `---- More ----`，模板直接抛 TextFSMError。V7 §九 写明
    「分页用该驱动的 screen-length 0 temporary，不自写分页状态机」，
    netmiko 建连时就会发这条，所以抓夹具也必须走 netmiko。
    """
    from netmiko import ConnectHandler

    def go():
        return ConnectHandler(
            device_type="huawei_vrp",
            host=os.environ["NP_SSH_HOST"],
            port=int(os.environ.get("NP_SSH_PORT", "22")),
            username=os.environ["NP_SSH_USER"],
            password=os.environ["NP_SSH_PW"],
            conn_timeout=15, timeout=30, fast_cli=False,
        )

    conn = await asyncio.get_running_loop().run_in_executor(None, go)
    try:
        return conn.send_command("display mac-address", read_timeout=40)
    finally:
        conn.disconnect()


def strip_noise(text: str) -> str:
    """去掉 VRP 每次登录都会在命令回显前打的那几行头。

    ntc-templates 的 huawei_vrp_display_mac-address 模板是按分隔线起解析的，
    这些 Info 行不在模板预期里，留着会直接抛 TextFSMError。
    注意第一行是 `Info: The max number...`，**行首没有空格**——按前导空格
    去匹配会漏掉它。
    """
    drop_exact = ("of current VTY users on line is", "The current login time is")
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("Info: The max number of VTY"):
            continue
        if stripped.startswith(drop_exact):
            continue
        lines.append(line)
    # 去掉命令回显本身（VRP 不回显命令名，但会留一个空行）
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines)


def main() -> int:
    print("=== 1. 取原始文本 ===")
    raw = asyncio.run(grab_raw())
    clean = strip_noise(raw)
    (HERE / "fdb_raw_display.txt").write_text(clean, encoding="utf-8")
    print(f"原始 {len(raw)} 字符，去头 {len(clean)} 字符，落盘 fdb_raw_display.txt")

    head = clean.splitlines()
    print(f"共 {len(head)} 行，前 8 行：")
    for line in head[:8]:
        print("   ", repr(line))

    print("\n=== 2. 用锁定版 ntc-templates 解析 ===")
    try:
        from ntc_templates.parse import parse_output
    except Exception as exc:
        print(f"  无法导入 ntc_templates: {type(exc).__name__}: {exc}")
        return 2

    try:
        parsed = parse_output(platform="huawei_vrp", command="display mac-address", data=clean)
    except Exception as exc:
        print(f"  解析抛异常: {type(exc).__name__}: {exc}")
        return 1

    print(f"  模板解析出 {len(parsed)} 条")
    if parsed:
        print(f"  表头: {list(parsed[0].keys())}")
        for row in parsed[:5]:
            print("   ", json.dumps(row, ensure_ascii=False))

    print("\n=== 3. 与自写正则的解析结果对账 ===")
    cli = json.loads((HERE / "fdb_from_cli.json").read_text(encoding="utf-8"))
    ref = {e["mac"]: e for e in cli}
    print(f"  正则基准 {len(ref)} 条")

    ok = miss = extra = 0
    problems = []
    for row in parsed:
        mac = (row.get("mac") or row.get("destination_address") or "").lower()
        mac = ":".join(p.rjust(2, "0") for p in mac.replace("-", ":").split(":") if p)
        if not mac:
            miss += 1
            problems.append(("空 MAC", row))
        elif mac in ref:
            ok += 1
        else:
            extra += 1
            problems.append(("多出", row))

    print(f"  对上 {ok} 条，多出 {extra} 条，取不到 MAC {miss} 条")
    if problems:
        print("  问题样例：")
        for kind, row in problems[:8]:
            print(f"    [{kind}] {json.dumps(row, ensure_ascii=False)}")

    # 反向：正则基准里的有没有被模板覆盖
    got = set()
    for row in parsed:
        mac = (row.get("mac") or row.get("destination_address") or "").lower()
        mac = ":".join(p.rjust(2, "0") for p in mac.replace("-", ":").split(":") if p)
        if mac:
            got.add(mac)
    missing = sorted(set(ref) - got)
    print(f"  正则有、模板没有: {len(missing)}")
    if missing:
        print(f"    例: {missing[:6]}")

    verdict = "通过" if (ok == len(ref) and not extra and not miss) else "不通过"
    print(f"\n判定: {verdict}")

    (HERE / "ntc_parse_result.json").write_text(json.dumps({
        "template_rows": len(parsed),
        "regex_rows": len(ref),
        "matched": ok, "extra": extra, "no_mac": miss,
        "missing_from_template": missing,
        "verdict": verdict,
        "problems": problems[:20],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if verdict == "通过" else 1


if __name__ == "__main__":
    sys.exit(main())