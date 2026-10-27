"""执行 D10 清单里的 R5（白名单样本）/ R6（配置基线）/ R7（试点策略）。

三件事都走**服务层函数**（不是裸 SQL），所以审计、唯一约束、scope_key 占位
与页面点按钮时完全一致。

- R5  `create_manual_whitelist`：把 00:2b:67:cf:24:52（GE0/0/1 那台）登记为
      **global 手工白名单**。⚠ 白名单是全局的、且创建接口不接受 `valid_to`，
      试点结束必须 `PUT /api/v1/whitelists/<mac>/status {"status":"inactive"}`。
- R6  `backup_switch_config`：**开一次 SSH 读 `display current-configuration`**
      （只读，不下发、不 save），顺带按配置修正该台端口的链路字段（不改 role）。
- R7  `create_policy`：建 `试点-3172-shutdown`，`scope_type=switch`、`switch_id=3172`、
      `action=shutdown`、**启用**（R7 的口径是「恰好 1 条启用策略且只指试点」）。
      `ENFORCE_MODE=off` 下它只会让下一轮记 `enforce_held`，**一条 SSH 都不开**。

幂等：已存在就跳过，不覆盖、不重复插。

用法：
    cd backend
    .\\.venv\\Scripts\\python.exe ..\\test\\2026-10-27-progress-review\\d10_apply_r5_r6_r7.py
"""

from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\test\NetPulse\backend")

from sqlalchemy import select, text  # noqa: E402

from netpulse import db, main, models  # noqa: E402
from netpulse.crypto import load_keys  # noqa: E402
from netpulse.db import utcnow  # noqa: E402
from netpulse.dm_dialect import DMDialect  # noqa: F401,E402
from netpulse.enforce_service import mode as enforce_mode  # noqa: E402
from netpulse.policies import create_policy  # noqa: E402
from netpulse.services import backup_switch_config, create_manual_whitelist  # noqa: E402

IP = "192.127.241.27"
MAC = "00:2b:67:cf:24:52"
OPERATOR = "admin"          # 与页面登录用户一致，审计里能看到「谁做的」
POLICY_NAME = "试点-3172-shutdown"

WL_BODY = {
    "mac_address": MAC,
    "device_name": "试点测试机-1（4#3F 实验台 GE0/0/1）",
    "device_type": "笔记本",
    "owner": "NetPulse 试点",
    "location": "4#3F 实验台 / 192.127.241.27 GigabitEthernet0/0/1",
    "remark": ("D10 试点白名单样本（该口应放行）。试点结束必须手工置 inactive："
               "白名单创建接口不接受 valid_to，条目不会自动过期。"),
}


def main_() -> None:
    engine = db.make_engine(main.load_password())
    keys = load_keys(main.load_master().decode("ascii"))
    print(f"ENFORCE_MODE(本进程)={enforce_mode()}")

    with db.Session(engine) as s:
        sw = s.scalars(select(models.Switch).where(models.Switch.ip_address == IP)).first()
        if sw is None:
            print(f"库里没有 {IP}")
            return
        sid = sw.id
        print(f"目标设备 id={sid} name={sw.name} firmware={sw.firmware_version}\n")

        # ---------------- R5 白名单 ----------------
        print("[R5] 白名单样本")
        exists = s.scalars(select(models.Whitelist).where(
            models.Whitelist.mac_address == MAC)).first()
        if exists:
            print(f"  SKIP 已存在 id={exists.id} status={exists.status} source={exists.source}")
        else:
            before = s.execute(text("select count(*) from whitelists")).scalar()
            data = create_manual_whitelist(
                s, operator=OPERATOR, body=WL_BODY, now=utcnow(), ip_source="127.0.0.1")
            s.commit()
            after = s.execute(text("select count(*) from whitelists")).scalar()
            print(f"  OK   id={data['id']} mac={data['mac_address']} status={data['status']} "
                  f"effective={data.get('effective')}")
            print(f"       白名单条数 {before} -> {after}")
            print("       ⚠ 收尾动作：PUT /api/v1/whitelists/{mac}/status 置 inactive")

        # ---------------- R6 配置基线 ----------------
        print("\n[R6] 配置基线（SSH 只读读一次 running-config）")
        try:
            data = backup_switch_config(
                s, operator=OPERATOR, switch_id=sid, keys=keys, now=utcnow(),
                ip_source="127.0.0.1")
            s.commit()
            print(f"  OK   checksum={data['checksum']}")
            print(f"       stored={data['stored']} 端口字段更新 {data.get('ports_updated')} 个，"
                  f"未匹配 {data.get('ports_unmatched')} 个")
        except Exception as exc:  # noqa: BLE001  读失败要说清楚，不静默
            s.rollback()
            print(f"  FAIL {type(exc).__name__}: {exc}")

        # ---------------- R7 试点策略 ----------------
        print("\n[R7] 试点策略")
        pol = s.scalars(select(models.BlockPolicy).where(
            models.BlockPolicy.name == POLICY_NAME)).first()
        if pol:
            print(f"  SKIP 已存在 id={pol.id} enabled={pol.enabled} scope_key={pol.scope_key}")
        else:
            data = create_policy(
                s, operator=OPERATOR,
                body={"name": POLICY_NAME, "scope_type": "switch", "switch_id": sid,
                      "action": "shutdown", "enabled": True},
                now=utcnow(), ip_source="127.0.0.1")
            s.commit()
            print(f"  OK   id={data.get('id')} action={data.get('action')} "
                  f"enabled={data.get('enabled')} scope_key={data.get('scope_key')}")
            print("       ⚠ 这条策略是「已装弹」状态：只要有人把 ENFORCE_MODE 设成 apply 并跑一轮采集，"
                  "该台 2 个非白名单口会被关。要退回：POST /api/v1/policies/{id}/disable")

        # ---------------- 收尾视图 ----------------
        print("\n[现状]")
        print("  白名单条数", s.execute(text("select count(*) from whitelists")).scalar())
        print("  3172 策略:", [(p.id, p.name, p.action, p.enabled, p.scope_key)
                              for p in s.scalars(select(models.BlockPolicy).where(
                                  models.BlockPolicy.switch_id == sid)).all()])
        print("  全库启用策略数",
              s.execute(text("select count(*) from block_policies where enabled=1")).scalar())
        print("  3172 配置备份:",
              s.execute(text("select count(*) from config_backups where switch_id=:s"),
                        {"s": sid}).scalar(),
              "最近:", s.execute(text("select max(created_at) from config_backups where switch_id=:s"),
                                 {"s": sid}).scalar())


if __name__ == "__main__":
    main_()
