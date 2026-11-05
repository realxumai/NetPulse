"""只读：把上一轮扫描里含糊的命中打实。

1. `info-center loghost` 的**目的地址去重**、每台几条、有没有指定端口/设施；
2. `info-center source` 到底收敛了什么（逐模块原文取样）；
3. `terminal_admission` 那 77 台命中的**原文**（怀疑匹配到无关的 authentication）；
4. `interface` 块名为何没取样到——直接看原文里接口行的写法；
5. `collect_switch` 的单台耗时与间隔中位（上一版查错了 task_name）。

IP 一律脱敏到前两段。
"""
from __future__ import annotations

import re
import statistics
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


def mask(text: str) -> str:
    return re.sub(r"\b(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}\b", r"\1.*.*.*", text)


def main() -> int:
    pwd = (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()
    engine = make_engine(pwd)
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("""
            SELECT b.switch_id, s.firmware_version, b.content, b.created_at
              FROM config_backups b
              JOIN (SELECT switch_id, MAX(id) AS mid FROM config_backups GROUP BY switch_id) t
                ON t.mid = b.id
              JOIN switches s ON s.id = b.switch_id
        """).fetchall()

        p(f"=== 覆盖 {len(rows)} 台 ===")
        p("备份时间范围："
          f"{min(r[3] for r in rows)} ~ {max(r[3] for r in rows)}")

        dests: Counter = Counter()
        per_switch_hosts = Counter()
        lines_seen: Counter = Counter()
        source_lines: Counter = Counter()
        auth_lines: Counter = Counter()
        iface_samples: dict[str, list[str]] = defaultdict(list)
        loghost_fw_missing: list[tuple] = []

        for sid, fw, content, created in rows:
            text = str(content or "")
            hosts = set()
            for line in text.splitlines():
                low = line.strip().lower()
                if low.startswith("info-center loghost"):
                    stripped = line.strip()
                    lines_seen[re.sub(r"\d", "N", stripped)[:60]] += 1
                    m = re.search(r"info-center\s+loghost\s+(\S+)", stripped, re.I)
                    if m and re.match(r"\d+\.\d+\.\d+\.\d+$", m.group(1)):
                        parts = m.group(1).split(".")
                        key = f"{parts[0]}.{parts[1]}.*.*" + (
                            f":{stripped.split()[-1]}" if " port" in low else "")
                        dests[key] += 1
                        hosts.add(key)
                elif low.startswith("info-center source"):
                    source_lines[re.sub(r"\d", "N", line.strip())[:80]] += 1
                if re.search(r"\b(authentication|terminal admission|mac-authentication"
                             r"|dot1x|port-security)\b", low):
                    auth_lines[re.sub(r"\d", "N", line.strip())[:70]] += 1
                if low.startswith("interface ") and len(iface_samples[fw or "(空)"]) < 4:
                    iface_samples[fw or "(空)"].append(line.strip())
            per_switch_hosts[len(hosts)] += 1
            if not hosts:
                loghost_fw_missing.append((sid, fw))

        p("\n=== loghost 目的地址（脱敏）===")
        for d, n in dests.most_common():
            p(f"  {n:>3} 台  {d}")
        p("  每台配置的 loghost 条数分布：" + str(dict(sorted(per_switch_hosts.items()))))
        p(f"  没配 loghost 的台数：{len(loghost_fw_missing)}")
        miss_fw = Counter(fw for _, fw in loghost_fw_missing)
        p("  没配 loghost 的按固件：" + str(dict(miss_fw)))
        p("  loghost 行形态（数字归一为 N）：")
        for form, n in lines_seen.most_common(8):
            p(f"    {n:>3}  {mask(form)}")

        p("\n=== info-center source 收敛行（取样）===")
        for form, n in source_lines.most_common(10):
            p(f"  {n:>3}  {mask(form)}")
        if not source_lines:
            p("  （无）")

        p("\n=== authentication / 准入类原文取样（上一版正则太宽）===")
        for form, n in auth_lines.most_common(12):
            p(f"  {n:>3}  {mask(form)}")
        if not auth_lines:
            p("  （无）")

        p("\n=== 各固件配置原文里 interface 行的写法 ===")
        for fw, samples in sorted(iface_samples.items()):
            p(f"  {fw:<24} {mask(', '.join(samples))}")

        p("\n=== collect_switch 单台耗时与间隔（近 400 条）===")
        trows = conn.exec_driver_sql("""
            SELECT status, message FROM (
              SELECT status, message FROM task_runs
               WHERE task_name = 'collect_switch' ORDER BY id DESC
            ) WHERE ROWNUM <= 400
        """).fetchall()
        import json
        durs, ivals = [], []
        st = Counter()
        for status, msg in trows:
            st[status] += 1
            try:
                obj = json.loads(msg) if msg else {}
            except (TypeError, ValueError):
                continue
            for key, bucket in (("poll_length_sec", durs), ("interval_sec", ivals)):
                v = obj.get(key)
                if isinstance(v, (int, float)) and v > 0:
                    bucket.append(float(v))
        p(f"  样本={len(trows)} 状态={dict(st)}")
        for name, bucket in (("单台耗时", durs), ("实际间隔", ivals)):
            if bucket:
                b = sorted(bucket)
                p(f"  {name} n={len(b)} 中位={statistics.median(b):.2f}s "
                  f"P90={b[max(0, int(len(b)*0.9)-1)]:.2f}s 最大={b[-1]:.2f}s")
    return 0


if __name__ == "__main__":
    main()
    Path(__file__).with_name("config_backups_detail_out.txt").write_text(
        "\n".join(OUT) + "\n", encoding="utf-8")
