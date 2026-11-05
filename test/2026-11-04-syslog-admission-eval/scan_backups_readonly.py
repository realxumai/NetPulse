"""只读：从 config_backups 的设备原文里回答 §15.12 的前三条必测项。

不问设备、不连设备——读的是人工触发备份下来的 `display current-configuration` 原文。

能答的：
  1. 现场是否已有日志服务器（`info-center loghost` 行）；
  2. 是否已有逐模块收敛（`info-center source` 行）；
  3. 有没有设备**已经**开了 MAC 通知（`mac-address trap notification` / `mac-address notification`）；
  4. 已经开了哪些 `snmp-agent trap enable feature-name`（Trap 路线的现状）；
  5. 配置原文里 `interface X` 块名是短名还是全名（§5.6 第 ⑥ 条那个坑）。

不能答的（仍然必须真机核）：备份有多旧、日志到底发不发得出来、报文长什么样。

管理 IP 与 loghost 地址按 `test/` 约定脱敏：只保留前两段。
"""
from __future__ import annotations

import ipaddress
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from netpulse.dm_dialect import DMDialect  # noqa: E402,F401
from netpulse.db import make_engine  # noqa: E402

OUT: list[str] = []


def p(*a):
    line = " ".join(str(x) for x in a)
    OUT.append(line)
    print(line)


def mask_ip(text: str) -> str:
    """把原文里的 IPv4 只保留前两段。"""
    def _sub(m):
        parts = m.group(0).split(".")
        return f"{parts[0]}.{parts[1]}.*.*"
    return re.sub(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", _sub, text)


INTERFACE_RE = re.compile(r"^interface\s+(\S+)\s*$", re.M)
IPV4_RE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")

PATTERNS = {
    "loghost": re.compile(r"^\s*info-center\s+loghost\b.*$", re.M | re.I),
    "source": re.compile(r"^\s*info-center\s+source\b.*$", re.M | re.I),
    "mac_notify_trap": re.compile(r"^\s*mac-address\s+trap\s+notification\b.*$", re.M | re.I),
    "mac_notify": re.compile(r"^\s*mac-address\s+notification\b.*$", re.M | re.I),
    "trap_enable": re.compile(r"^\s*snmp-agent\s+trap\s+enable\b.*$", re.M | re.I),
    "target_host": re.compile(r"^\s*snmp-agent\s+target-host\b.*$", re.M | re.I),
    "terminal_admission": re.compile(r"^\s*(terminal[-\s]?admission|authentication)\b.*$", re.M | re.I),
    "port_security": re.compile(r"^\s*port-security\b.*$", re.M | re.I),
    "mac_vty": re.compile(r"^\s*mac-address\s+(trap\s+)?notification", re.I),
}


def main() -> int:
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pwd)
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("""
            SELECT b.switch_id, s.name, s.firmware_version, s."model",
                   b.content, b.created_at
              FROM config_backups b
              JOIN (SELECT switch_id, MAX(id) AS mid FROM config_backups GROUP BY switch_id) t
                ON t.mid = b.id
              JOIN switches s ON s.id = b.switch_id
        """).fetchall()
        p(f"=== 备份覆盖：{len(rows)} 台有 config_backups（在册 77 台）===")
        ages = Counter()
        for r in rows:
            created = r[5]
            ages[str(created)[:7]] += 1
        p("  备份月份分布：" + ", ".join(f"{k}:{v}" for k, v in sorted(ages.items())))

        hits: dict[str, list] = defaultdict(list)
        by_fw: dict[str, Counter] = defaultdict(Counter)
        loghosts: Counter = Counter()
        trap_features: Counter = Counter()
        iface_style: dict[str, Counter] = defaultdict(Counter)
        for sid, name, fw, model, content, created in rows:
            fw = fw or "(空)"
            text = content or ""
            for key, rx in PATTERNS.items():
                if key == "mac_vty":
                    continue
                found = rx.findall(text)
                if found:
                    hits[key].append(sid)
                    by_fw[fw][key] += 1
            for m in PATTERNS["loghost"].finditer(text):
                line = m.group(0).strip()
                for ip in IPV4_RE.findall(line):
                    try:
                        addr = ipaddress.ip_address(ip)
                    except ValueError:
                        continue
                    if not addr.is_loopback:
                        parts = ip.split(".")
                        loghosts[f"{parts[0]}.{parts[1]}.*.*"] += 1
            for m in PATTERNS["trap_enable"].finditer(text):
                fn = re.search(r"feature-name\s+(\S+)", m.group(0), re.I)
                trap_features[fn.group(1) if fn else "(裸 enable)"] += 1
            # 接口块名形态：取前 5 个物理口
            names = INTERFACE_RE.findall(text)[:5]
            for n in names:
                if re.match(r"^(GE|XGE|Eth-Trunk|Vlanif|Meth|GigabitEthernet|"
                            r"100GE|40GE|10GE|Port-GigabitEthernet)\b", n):
                    long_form = n.startswith(("GigabitEthernet", "100GE", "40GE",
                                              "10GE", "Port-GigabitEthernet"))
                    iface_style[fw]["全名" if long_form else "短名"] += 1

        p("\n=== 逐条命中（台数）===")
        for key in ("loghost", "source", "mac_notify_trap", "mac_notify",
                    "trap_enable", "target_host", "terminal_admission", "port_security"):
            ids = sorted(set(hits[key]))
            p(f"  {key:<20} {len(ids):>3} 台")
            if ids and key in ("loghost", "mac_notify_trap", "mac_notify"):
                p(f"      switch_id: {ids[:12]}{' …' if len(ids) > 12 else ''}")

        p("\n=== loghost 目标（脱敏到前两段）===")
        for target, n in loghosts.most_common():
            p(f"  {n:>3} 台次  {target}")
        if not loghosts:
            p("  （没有任何 info-center loghost 行）")

        p("\n=== 已启用的 trap feature-name ===")
        for fn, n in trap_features.most_common(20):
            p(f"  {n:>3} 台  {fn}")
        if not trap_features:
            p("  （没有任何 snmp-agent trap enable 行）")

        p("\n=== 命中情况按固件 ===")
        for fw, counter in sorted(by_fw.items(), key=lambda kv: -sum(kv[1].values())):
            p(f"  {fw:<24} " + "  ".join(f"{k}={v}" for k, v in sorted(counter.items())))

        p("\n=== 配置原文里 interface 块名形态（前 5 个物理口取样）===")
        for fw, counter in sorted(iface_style.items()):
            p(f"  {fw:<24} " + "  ".join(f"{k}:{v}" for k, v in sorted(counter.items())))

        p("\n=== 样例：带 loghost / mac 通知的行原文（脱敏，最多 12 行）===")
        shown = 0
        for sid, name, fw, model, content, created in rows:
            for line in (content or "").splitlines():
                low = line.strip().lower()
                if low.startswith("info-center loghost") or "mac-address notification" in low \
                        or "mac-address trap notification" in low:
                    p(f"  [{fw}] {mask_ip(line.strip())}")
                    shown += 1
                    if shown >= 12:
                        break
            if shown >= 12:
                break
        if not shown:
            p("  （无）")
    return 0


if __name__ == "__main__":
    main()
    Path(__file__).with_name("config_backups_scan_out.txt").write_text(
        "\n".join(OUT) + "\n", encoding="utf-8")
