"""§30.12 真库只读核查：「缺 IFNET 开关」到底是不是设备没开（2026-11-09）。

**完全只读**：`main.build()` 起生产同款 app + 真达梦库 + 临时会话，
GET 一次 `/api/v1/switch-capabilities`，再从 `config_backups` 取每台最新
一份做逐行统计。不连设备、不写库、不发起备份、不下发任何配置。

要证明三件事：
1. `.27`（192.127.241.27）只缺 IFNET 一项，三件套齐 → 整机 trap 本来就能送达；
2. 真库 77/77 台配置里都没有显式 `feature-name IFNET` 行 ⇒ 这项恒缺、
   无区分度，且设备真实 Current 列不在备份里（离线证据不足）；
3. 修好 MULTILINE 后，配置里有裸 `snmp-agent trap enable` 的台能被读成
   `enable`，不再是 77/77 全 `default`。

用法：cd /opt/test/NetPulse/backend && .venv/bin/python \
    ../test/2026-11-09-capability-ifnet/real_db_check.py
"""

import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend", "tests"))

from asgi_support import call  # noqa: E402
from netpulse.auth import issue_session  # noqa: E402
from netpulse.main import build, load_master  # noqa: E402
from netpulse.models import ConfigBackup  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

app = build()
token = issue_session("admin", load_master(), datetime.now(timezone.utc))
status, _, body = call(app, method="GET", path="/api/v1/switch-capabilities",
                       headers={"authorization": "Bearer " + token})
assert status == 200, "端点没返回 200：%s %s" % (status, body[:300])
rows = json.loads(body)["data"]["rows"]

dot27 = [r for r in rows if r["ip_address"] == "192.127.241.27"]
assert len(dot27) == 1, "没找到 .27：%d" % len(dot27)
r = dot27[0]
cap = r["capabilities"]["trap_send"]
d = cap["detail"]

print("=== .27（%s / %s）===" % (r["name"], r["ip_address"]))
print("固件            :", r["firmware"])
print("state / summary :", cap["state"], "/", cap["summary"])
print("missing         :", d["missing"])
print("target_hosts    :", d["target_hosts"])
print("view_covers_trap:", d["view_covers_trap"], "| global_switch:", d["global_switch"])
print("ifnet 显式行    :", d["ifnet_feature_on"])
print("push.order      :", d["push"]["order"], "| uncovered:", d["push"]["uncovered"])
print("配置证据        : 版本=%s 核实=%s 距核对=%s 天 超龄=%s" % (
    r["backup_at"], r["verified_at"], r["evidence_age_days"], r["backup_stale"]))
print("归因            :", cap.get("cause"), "| 修复参考来源:",
      (cap.get("remediation") or {}).get("source"))
print()

ifnet = [x for x in rows
         if "IFNET 开关" in x["capabilities"]["trap_send"]["detail"]["missing"]]
only_ifnet = [x for x in ifnet
              if len(x["capabilities"]["trap_send"]["detail"]["missing"]) == 1]
gs = {}
for x in rows:
    v = x["capabilities"]["trap_send"]["detail"]["global_switch"]
    gs[v] = gs.get(v, 0) + 1
print("=== 全网 ===")
print("在册 %d | missing 含 IFNET 开关: %d | 只缺这一项: %d" % (
    len(rows), len(ifnet), len(only_ifnet)))
print("global_switch 读数分布:", gs)

# 逐行统计备份原文，核对端点读数与配置是否一致。
latest = {}
with Session(app.state.engine) as s:
    for bk in s.scalars(select(ConfigBackup).order_by(ConfigBackup.id)):
        if bk.switch_id not in latest or bk.id > latest[bk.switch_id].id:
            latest[bk.switch_id] = bk
enable = disable = neither = explicit_ifnet = 0
for x in rows:
    bk = latest.get(x["switch_id"])
    if bk is None:
        continue
    lines = [ln.strip() for ln in (bk.content or "").splitlines()]
    if "snmp-agent trap enable" in lines:
        enable += 1
    elif "snmp-agent trap disable" in lines:
        disable += 1
    else:
        neither += 1
    if any(ln.lower().startswith("snmp-agent trap enable feature-name ifnet")
           for ln in lines):
        explicit_ifnet += 1
print("备份原文逐行    : 裸 trap enable=%d | 裸 trap disable=%d | 都没有=%d | 显式 IFNET 行=%d"
      % (enable, disable, neither, explicit_ifnet))

checks = [
    (".27 只缺 IFNET 一项", d["missing"] == ["IFNET 开关"]),
    (".27 三件套齐（target-host 指向 NetPulse）",
     bool(d["target_hosts"]) and d["view_covers_trap"]),
    (".27 配置里确实没有显式 IFNET 行", d["ifnet_feature_on"] is False),
    (".27 按闸门不放行下发", cap["pushable"] is False and not d["push"]["order"]),
    (".27 的配置证据是新鲜的（不是读旧备份读出来的结论）",
     r["backup_stale"] is False and r["evidence_age_days"] < 1),
    ("全网都缺这一项 ⇒ 判据无区分度", len(ifnet) == len(rows)),
    ("全网配置里都没有显式 IFNET 行", explicit_ifnet == 0),
    ("MULTILINE 修复生效：有裸 enable 的台被读成 enable",
     sum(1 for x in rows
         if x["capabilities"]["trap_send"]["detail"]["global_switch"] == "enable") == enable),
    ("没有台被误判为 disable（真库无 trap disable 行）",
     gs.get("disable", 0) == 0 and disable == 0),
]

print()
failed = []
for name, ok in checks:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        failed.append(name)
print("\n%s（真库只读，未连设备、未写库、未下发）" %
      ("全部通过" if not failed else "失败 %d 条：%s" % (len(failed), failed)))
sys.exit(1 if failed else 0)
