"""D10 · E + F 阶段：`ENFORCE_MODE=apply` 真机执行一次，取证，然后立刻解除回基线。

## 这是本项目**第一次真机 `apply`**

E 阶段要回答的不是「命令能不能发」（`dry_run` 已答），而是：

1. `block_records` / `port_config_snapshots` **到底有没有写进去**——
   §11 那个缺陷（`results.extend(dict)`）在 `apply` 下的后果就是
   「端口关了、库里一条记录都没有」，而它只在 `dry_run` 下修过；
2. 事件里有没有 `enforce_sent`（而不是被静默丢弃）；
3. 整轮事务有没有被回滚（`events_total` 必须增长）；
4. 设备侧真的 `ifAdmin/ifOper=2`、PHY `*down`；
5. F 阶段解除是不是「先给草稿、`undo shutdown` 后再调一次才 `released=true`」。

## 安全设计：**任何路径都不把设备留在 down**

| 观察到 | 走哪条路 |
|---|---|
| 两个口都拿到 `block_records`（`result=success`） | 走完整 F 阶段：`run_release` 取草稿 → 手动 `undo shutdown` → 再 `run_release` 落 `released=true` |
| 记录缺失 / 轮次报错 / 超时 | **紧急回退**：直连 SSH `undo shutdown`，并醒目报错（这条分支本身就是 §11 缺陷的兜底） |

模式只在**本进程内**打开，服务进程仍是 `off`（与 `d10_dry_run.py` 同一做法）。
所以「页面点采集触发的那一轮」仍然不会执行——这条缺口留档在 §14。

用法：
    cd backend
    .\\.venv\\Scripts\\python.exe ..\\test\\2026-10-27-progress-review\\d10_apply_e.py
"""

from __future__ import annotations

import json
import os
import sys
import time

# ---- 必须在 import netpulse.enforce_service 之前设好
os.environ["ENFORCE_MODE"] = "apply"

from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text  # noqa: E402

from netpulse import main  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.enforce_service import close_channel, connect, mode as enforce_mode  # noqa: E402
from netpulse.manual_collect import ManualCollector  # noqa: E402
from netpulse.models import BlockPolicy, Switch  # noqa: E402
from netpulse.release_service import run_release  # noqa: E402

DIR = Path(__file__).resolve().parent
EVID = DIR / "evidence"
SID = 3172
IP = "192.127.241.27"
PORTS = {8: "GigabitEthernet0/0/2", 9: "GigabitEthernet0/0/3"}
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"

report: dict = {"phases": [], "steps": []}
_ev = None


def head(title: str) -> None:
    print(f"\n{'=' * 62}\n{title}\n{'=' * 62}", flush=True)
    if _ev:
        _ev.write(f"\n{'=' * 62}\n{title}\n{'=' * 62}\n")


def line(text_: str = "") -> None:
    print(text_, flush=True)
    if _ev:
        _ev.write(text_ + "\n")


def step(name: str, ok: bool, detail: str) -> None:
    report["steps"].append({"step": name, "ok": ok, "detail": detail})
    print(f"[{'OK  ' if ok else 'FAIL'}] {name}: {detail}", flush=True)
    if _ev:
        _ev.write(f"[{'OK  ' if ok else 'FAIL'}] {name}: {detail}\n")


def counts(engine) -> dict:
    with engine.connect() as c:
        def one(sql, **p):
            return c.execute(text(sql), p).scalar()
        return {
            "block_records_3172": one("select count(*) from block_records where switch_id=:s", s=SID),
            "block_records_all": one("select count(*) from block_records"),
            "snapshots_3172": one("select count(*) from port_config_snapshots where switch_id=:s", s=SID),
            "snapshots_all": one("select count(*) from port_config_snapshots"),
            "events_total": one("select count(*) from detection_events"),
            "up_ports": one("select count(*) from switch_ports where switch_id=:s and oper_status='up'", s=SID),
        }


def snmp_state(cred, udata, ifindex: int) -> dict:
    import asyncio

    from netpulse.snmp_walk import get_instance

    async def go():
        out = {}
        for label, base in (("if_admin", IF_ADMIN), ("if_oper", IF_OPER)):
            read = await get_instance(cred, udata, f"{base}.{ifindex}", timeout=15.0)
            try:
                out[label] = int(read["value"]) if read["state"] == "value" else None
            except (TypeError, ValueError):
                out[label] = None
        return out

    return asyncio.run(go())


def main_() -> int:
    global _ev
    EVID.mkdir(exist_ok=True)
    _ev = (EVID / "apply_e_3172.txt").open("w", encoding="utf-8", newline="\n")

    master = main.load_master()
    keys = load_keys(master.decode("ascii"))
    engine = make_engine(main.load_password())
    now = datetime.now(timezone.utc)
    mark = now.replace(tzinfo=None)

    # ------------------------------------------------------------------ 前置
    head(f"PHASE 0 前置 · {now.isoformat(timespec='seconds')}")
    line(f"ENFORCE_MODE(本进程) = {enforce_mode()}")
    if enforce_mode() != "apply":
        step("前置 模式=apply", False, f"实际 {enforce_mode()}，退出（绝不在意外模式下跑）")
        return 2
    step("前置 模式=apply", True, "本进程内开启；服务进程仍为 off")

    with engine.connect() as c:
        pol = c.execute(text(
            "select id,name,action,enabled,scope_type,switch_id,scope_key "
            "from block_policies where enabled=1")).all()
        others = c.execute(text("select count(*) from block_policies where enabled=1 and id<>454")).scalar()
        exempt = c.execute(text("select admission_exempt from switches where id=:s"), {"s": SID}).scalar()
        ports = c.execute(text(
            "select port_ifindex,port_name,role,admin_status,oper_status,mac_count "
            "from switch_ports where switch_id=:s and port_ifindex in (7,8,9) order by port_ifindex"),
            {"s": SID}).all()

    line(f"启用策略：{pol}")
    step("前置 恰好 1 条启用策略且只指 3172",
         len(pol) == 1 and others == 0 and pol[0][2] == "shutdown"
         and pol[0][4] == "switch" and pol[0][5] == SID,
         f"id={pol[0][0] if pol else None} scope_key={pol[0][6] if pol else None}")
    step("前置 admission_exempt=0", exempt == 0, f"admission_exempt={exempt}")

    line("\n三个口（库内）：")
    for r in ports:
        line(f"  ifx={r[0]:>3} {r[1]:24} role={r[2]:6} admin={r[3]} oper={r[4]} mac={r[5]}")
    target = [r for r in ports if r[0] in PORTS]
    step("前置 目标两口都在 up 且有终端",
         len(target) == 2 and all(r[3] == "up" and r[4] == "up" and r[5] >= 1 for r in target),
         f"{[(r[1], r[4], r[5]) for r in target]}")

    with engine.connect() as c:
        last = c.execute(text("select max(last_collect_time) from switches where id=:s"),
                         {"s": SID}).scalar()
    if last and last.tzinfo is not None:
        last = last.astimezone(timezone.utc).replace(tzinfo=None)
    age = (mark - last).total_seconds() if last else None
    # 这一项**不判 pass/fail**：`apply` 轮自己会先采一遍，判定用的是当轮数据，
    # 不依赖上一轮。留在这里只为把「跑之前新鲜度有多旧」记下来。
    line(f"\n上一轮采集：{last}（距今 {None if age is None else round(age)}s）；本轮会重新采集")

    before = counts(engine)
    line(f"\n跑前计数：{json.dumps(before, ensure_ascii=False)}")

    # 设备侧基线
    from netpulse.db import Session as DbSession

    with DbSession(engine) as sess:
        switch = sess.get(Switch, SID)
        from netpulse.services import _probe_credentials
        cred = _probe_credentials(keys, switch)
        from netpulse.mac_probe import _userdata
        udata = _userdata(cred)
        state0 = {ifx: snmp_state(cred, udata, ifx) for ifx in PORTS}
        line(f"设备侧基线段状态：{state0}")
        ch = connect(switch, keys)
        try:
            import hashlib
            cfg0 = ch.conn.send_command("display current-configuration", read_timeout=60)
            sha0 = hashlib.sha256(cfg0.encode("utf-8")).hexdigest()
            line(f"基线 sha256={sha0}")
        finally:
            close_channel(ch)
    report["baseline_sha"] = sha0
    step("前置 设备侧两口 ifOper=1",
         all(v.get("if_oper") == 1 for v in state0.values()), str(state0))

    # ------------------------------------------------------------------ apply
    head("PHASE 1 apply 轮（真机，会真的下发 shutdown）")
    collector = ManualCollector(engine, keys)
    started = collector.start(operator="d10-apply-e", now=datetime.now(timezone.utc))
    line(f"已启动：{started}")

    phase = None
    deadline = time.monotonic() + 8 * 60
    last_print = 0.0
    while time.monotonic() < deadline:
        time.sleep(2)
        state = collector.status()
        phase = state.get("phase")
        if time.monotonic() - last_print > 15:
            line(f"  [{phase}] {state.get('done')}/{state.get('total')} 台")
            last_print = time.monotonic()
        if not state.get("running"):
            line(f"\n本轮结束：phase={phase} error={state.get('error')}")
            report["round_error"] = state.get("error")
            report["round_phase"] = phase
            break
    else:
        line("\n!! 超过 8 分钟未结束")
        report["round_error"] = "timeout"

    # ------------------------------------------------------------------ 取证
    head("PHASE 2 取证")
    after = counts(engine)
    for k in before:
        flag = "  " if before[k] == after[k] else "><"
        line(f"  {flag} {k:20} {before[k]}  ->  {after[k]}")
    events_grew = (after["events_total"] or 0) > (before["events_total"] or 0)
    step("整轮未回滚（events_total 增长）", events_grew,
         f"{before['events_total']} -> {after['events_total']}"
         + ("" if events_grew else "  ← 与 §11 缺陷同型，见下方紧急回退"))

    with engine.connect() as c:
        tr = c.execute(text("select id,status,message from task_runs order by id desc fetch first 1 rows only")).one()
        line(f"\n协作轮次：id={tr[0]} status={tr[1]}")
        try:
            msg = json.loads(tr[2])
            line(f"  counts={msg.get('counts')}")
            line(f"  failed={len(msg.get('failed') or [])} 台  duration={msg.get('duration_sec')}")
            line(f"  error={msg.get('error')}")
        except Exception:
            line(f"  message={str(tr[2])[:300]}")
        report["task_run"] = tr[0]

        line("\n本轮 3172 事件：")
        rows = c.execute(text(
            "select event_type,port_name,mac_address,port_role,detail from detection_events "
            "where switch_id=:s and created_at>=:t order by id"), {"s": SID, "t": mark}).all()
        for r in rows:
            line(f"  {r[0]:15} {str(r[1]):22} {str(r[2]):20} {str(r[3]):8} {str(r[4])[:150]}")
        if not rows:
            line("  （无）")

        line("\n本次新建 block_records（全库，按 id 降序）：")
        br = c.execute(text(
            "select id,policy_id,switch_id,port_ifindex,port_name,mac_address,action_taken,"
            "cmd_sent,original_vlan,snapshot_id,result,operator,released "
            "from block_records where switch_id=:s order by id desc"), {"s": SID}).all()
        for r in br:
            line(f"  id={r[0]} policy={r[1]} ifx={r[3]} {r[4]} mac={r[5]} "
                 f"action={r[6]}")
            line(f"     cmd_sent={r[7]!r}")
            line(f"     snapshot_id={r[9]} result={r[10]} operator={r[11]} released={r[12]}")
        if not br:
            line("  （无 —— 端口被关了但库里没有记录，这是最坏形态）")
        report["records"] = [r[0] for r in br]

        line("\n本次新建 port_config_snapshots：")
        sn = c.execute(text(
            "select id,port_ifindex,port_name,link_type,access_vlan,admin_status,port_role,reason,consumed "
            "from port_config_snapshots where switch_id=:s order by id desc"), {"s": SID}).all()
        for r in sn:
            line(f"  id={r[0]} ifx={r[1]} {r[2]} link={r[3]} vlan={r[4]} "
                 f"admin={r[5]} role={r[6]} reason={r[7]} consumed={r[8]}")
        if not sn:
            line("  （无）")

    with DbSession(engine) as sess:
        switch = sess.get(Switch, SID)
        state1 = {ifx: snmp_state(cred, udata, ifx) for ifx in PORTS}
        line(f"\n设备侧 apply 后：{state1}")
        ch = connect(switch, keys)
        try:
            import hashlib
            for ifx, pname in PORTS.items():
                brief = ch.read_port_oper_line(pname)
                line(f"  {pname}: {brief.strip()}")
            cfg1 = ch.conn.send_command("display current-configuration", read_timeout=60)
            sha1 = hashlib.sha256(cfg1.encode("utf-8")).hexdigest()
            line(f"apply 后 sha256={sha1}（基线 {sha0}）")
        finally:
            close_channel(ch)
    report["blocked_sha"] = sha1

    both_down = all(v.get("if_admin") == 2 and v.get("if_oper") == 2 for v in state1.values())
    step("设备侧两口 ifAdmin/ifOper=2", both_down, str(state1))
    step("配置哈希已变（命令真的落到配置里）", sha1 != sha0, f"{sha1[:16]} vs {sha0[:16]}")
    step("block_records 覆盖两个口", len(br) >= 2, f"{len(br)} 条")

    have_records = len(br) >= 2 and all(r[10] == "success" for r in br)

    # ------------------------------------------------------------------ 解除
    head("PHASE 3 F 阶段：解除（草稿 → undo shutdown → 再解除）")
    if not have_records:
        line("!! block_records 不完整 → 走紧急回退，不测解除流程")
        _emergency(switch, keys)
        report["verdict"] = "apply 有记录缺失，已紧急回退"
        return 4

    with DbSession(engine) as sess:
        for rid in report["records"]:
            got = run_release(sess, rid, operator="admin", now=datetime.now(timezone.utc),
                              mode_value="apply", keys=keys, ip_source="127.0.0.1")
            sess.commit()
            line(f"\n解除 record {rid}（第一次）：released={got.get('released')} "
                 f"reason={got.get('reason')} match={got.get('match')}")
            for st in got.get("steps") or ():
                line(f"  步骤 {st.get('step')}: {st.get('commands')} ok={st.get('ok')}")
            report.setdefault("release_first", []).append(
                {"id": rid, "released": got.get("released"), "reason": got.get("reason")})

    line("\n---- 按草稿下发 undo shutdown ----")
    with DbSession(engine) as sess:
        switch = sess.get(Switch, SID)
    ch = connect(switch, keys)
    try:
        for ifx, pname in PORTS.items():
            out = ch.send_config(pname, "undo shutdown")
            line(f"  {pname}: {out.strip()[:120]}")
    finally:
        close_channel(ch)

    # `undo shutdown` 之后 `ifOper` 要等对端重新协商链路，**不是立刻回 1**。
    # 2026-10-27 第一次跑就是只等 5 秒，`GE0/0/2` 当时还是 `if_admin=1 / if_oper=2`，
    # 被判成失败；再查一次已是 1/1、MAC 也回来了。所以这里改成「最多等 60 秒」。
    state2 = {}
    for _ in range(12):
        time.sleep(5)
        with DbSession(engine) as sess:
            state2 = {ifx: snmp_state(cred, udata, ifx) for ifx in PORTS}
        if all(v.get("if_admin") == 1 and v.get("if_oper") == 1 for v in state2.values()):
            break
    line(f"\n设备侧 undo 后：{state2}")
    with DbSession(engine) as sess:
        ch = connect(switch, keys)
        try:
            import hashlib
            cfg2 = ch.conn.send_command("display current-configuration", read_timeout=60)
            sha2 = hashlib.sha256(cfg2.encode("utf-8")).hexdigest()
        finally:
            close_channel(ch)
    report["restored_sha"] = sha2
    step("undo 后两口 ifAdmin/ifOper 回到 1",
         all(v.get("if_admin") == 1 and v.get("if_oper") == 1 for v in state2.values()), str(state2))
    step("undo 后哈希逐字节回基线", sha2 == sha0, f"{sha2[:16]} vs {sha0[:16]}")

    with DbSession(engine) as sess:
        for rid in report["records"]:
            got = run_release(sess, rid, operator="admin", now=datetime.now(timezone.utc),
                              mode_value="apply", keys=keys, ip_source="127.0.0.1")
            sess.commit()
            line(f"\n解除 record {rid}（第二次）：released={got.get('released')} "
                 f"reason={got.get('reason')} match={got.get('match')}")
            report.setdefault("release_second", []).append(
                {"id": rid, "released": got.get("released"), "reason": got.get("reason")})
        rows = sess.execute(text(
            "select id,port_name,released,released_by,released_at from block_records "
            "where switch_id=:s order by id"), {"s": SID}).all()
        line("\nblock_records 最终态：")
        for r in rows:
            line(f"  id={r[0]} {r[1]} released={r[2]} by={r[3]} at={r[4]}")

    all_released = all(x["released"] for x in report.get("release_second", []))
    step("第二次解除后 released=true", all_released, str(report.get("release_second")))
    report["verdict"] = "apply 与解除均已验证"
    return 0 if all_released and both_down and sha2 == sha0 else 5


def _emergency(switch, keys) -> None:
    """兜底：端口绝不能留在 down。"""
    line("\n!!! 紧急回退：直连 SSH undo shutdown !!!")
    try:
        ch = connect(switch, keys)
        try:
            for ifx, pname in PORTS.items():
                line(f"  {pname}: {ch.send_config(pname, 'undo shutdown').strip()[:120]}")
        finally:
            close_channel(ch)
        line("  已下发 undo shutdown，请人工复核设备侧状态")
    except Exception as exc:  # noqa: BLE001
        line(f"  紧急回退失败：{type(exc).__name__}: {exc} —— 立刻人工 SSH 到 {IP} 执行 undo shutdown")


if __name__ == "__main__":
    try:
        code = main_()
    finally:
        if _ev:
            _ev.close()
    out = DIR / "apply_test_3172.json"
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    bad = [s["step"] for s in report["steps"] if not s["ok"]]
    print(f"\n===== 结论：{report.get('verdict')}；未过项 {bad or '无'}；明细 {out.name}")
    raise SystemExit(code)
