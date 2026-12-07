# NetPulse「白名单授权 VLAN + 隔离 VLAN 准入闭环」修改计划（2026-11-19）

**状态**：**已拍板（2026-11-19，D1–D10 全部按推荐值），复核后修订版。P1–P5 均已实施（2026-11-19）；
P5 另在 `test/2026-11-19-p5-watch-26/` 补了复核记录（恢复判据两处纠正、缺 MAC 数、manual_wait 抑制等）。**
**不改变当前产品运行状态**：`ENFORCE_MODE=off`，
`isolate_vlan` 仍是退场动作，`CONFIG_PUSH_ENABLED` 仍未打开。
**依据**：V7 当前规格；2026-11-19 库内实测；`test/2026-11-19-isolate-vlan-26/` 的 .26 最小验证；2026-11-19 代码复核。

> **本次修订收口的 6 个阻塞项**：① 隔离 `block_effect` 没有实时 PVID 来源；② trap 探测不能复用正常 `claim/finish`；③ P5 按 MAC 建状态与按端口规则冲突；④ 隔离升级 shutdown 会丢 `original_vlan`；⑤ `config_push` 与 trap 前置强耦合，不能直接复用；⑥ 8 条隔离固件证据实际只在 `evidence/`，`results.json` 只有 3 条。**这六项不解决，不进入编码。**

## 0. 当前基线（评估结论摘要）

| 项 | 现状 |
|---|---|
| 白名单 | 912 条有效全局；`whitelists` **没有 VLAN 列**（[models.py:229](file:///opt/test/NetPulse/backend/netpulse/models.py#L229)） |
| 可初始化 VLAN 的覆盖 | 695 条有台账位置，其中 **694 条**能落到具体 `switch_ports.access_vlan`；211 条无台账、6 条无位置、193 条离线、1 条位置在但 VLAN 为 NULL。**这是 2026-11-19 的只读快照，实施前必须重跑 dry-run** |
| `access_vlan` 时效 | 只在整份配置刷新/备份时由 `apply_link_fields()` 回写（[services.py:1746](file:///opt/test/NetPulse/backend/netpulse/services.py#L1746)）；采集虽读 `dot1qPvid`（T4），但**不写这一列**（[collect_worker.py:734](file:///opt/test/NetPulse/backend/netpulse/collect_worker.py#L734)）；`switch_ports` **没有列级时间戳** |
| PVID 运行时数据 | `parse_pvid()` 已存在但全仓没有调用点；`switch_ports` 没有 `pvid` / `pvid_observed_at`。隔离后无法从库里判当前 PVID |
| 能力自检 | 四项离线判据，页面加载不连设备（[switch_capability.py:69](file:///opt/test/NetPulse/backend/netpulse/switch_capability.py#L69)）；`get_instance()` 已区分 `absent` / `timeout` / `error`（[snmp_walk.py:126](file:///opt/test/NetPulse/backend/netpulse/snmp_walk.py#L126)） |
| 指令包 | 只有 `trap-target` / `snmp-link-trap`（[config_pack.py:1010](file:///opt/test/NetPulse/backend/netpulse/config_pack.py#L1010)）；`ConfigPack.prerequisites` 与 `config_push._normalize_inputs` 都带 trap 前置（SNMPv3 / notify-view / address / user）；`CONFIG_PUSH_ENABLED` 默认关（[config_push.py:63](file:///opt/test/NetPulse/backend/netpulse/config_push.py#L63)）；`ops` worker 已 active |
| trap | .27 的 `link_up/link_down` 可接收（trap_events 205–210）；但 **trap 不带 MAC、不驱动采集**（[trap_listener.py:21](file:///opt/test/NetPulse/backend/netpulse/trap_listener.py#L21)） |
| 隔离动作 | 已退场：`BLOCK_ACTIONS` 只有 alert/shutdown，接口对 isolate 返回 400（[checks.py:88](file:///opt/test/NetPulse/backend/netpulse/checks.py#L88)、[enforce_plan.py:355](file:///opt/test/NetPulse/backend/netpulse/enforce_plan.py#L355)）；`policies._reject_isolate` 仍会 400（[policies.py:20](file:///opt/test/NetPulse/backend/netpulse/policies.py#L20)） |
| `block_effect` | 只读 `admin_status`；隔离口是 up，必须改判 PVID；历史 isolate 记录一律按“仍在阻断”（[enforce_service.py:108](file:///opt/test/NetPulse/backend/netpulse/enforce_service.py#L108)） |
| 阻断记录 | `block_records` 有 `original_vlan`，**没有隔离目标 VLAN 列**（[models.py:470](file:///opt/test/NetPulse/backend/netpulse/models.py#L470)）；`merge_block_record` 会原地覆盖 `original_vlan`（[enforce_service.py:64](file:///opt/test/NetPulse/backend/netpulse/enforce_service.py#L64)） |
| 解除 | 只有人工 POST，且**不发配置命令**（[release_service.py:98](file:///opt/test/NetPulse/backend/netpulse/release_service.py#L98)）；`decide_release` 对 `access_vlan` 差异只记 `untested`，不生成 `port default vlan` 草稿（[enforce_draft.py:159](file:///opt/test/NetPulse/backend/netpulse/enforce_draft.py#L159)） |
| 物理前提 | .26 已验证：隔离后链路 up、FDB 在 VLAN 3500 可见、拔插 trap 215/216 accepted、哈希回基线（[NOTES.md](file:///opt/test/NetPulse/test/2026-11-19-isolate-vlan-26/NOTES.md)） |

## 1. 目标与边界

- 目标四件事：白名单授权 VLAN 列与初始化；能力自检加隔离 VLAN 3500 检查并可下发；.27 未授权接入划隔离 VLAN；隔离口按白名单恢复/3 次扫描后 shutdown。
- 只适配华为 VRP；默认动作仍是 `alert`，**不引入默认阻断**。
- 阻断/隔离路径**不保存启动配置**；能力前置 VLAN 按 D7：默认不保存，保存走现有独立 `:save` 动作（见 §2）。
- 本计划分五阶段，前两阶段是数据与配置管理，后三阶段才碰设备写动作与自动处置。
- **阶段 2 的边界**：隔离 VLAN 口链路保持 up，能被 trap/FDB 看见，所以可自动恢复；**`shutdown` 口没有 link trap、也没有 FDB，自动恢复不成立**，只能人工处理。P5 的“3 次后 shutdown”之后就是人工态。
- P5 的自动恢复/自动 shutdown **默认关闭**，必须在策略上显式开启；默认只告警、只保持隔离。

## 2. 拍板结果（2026-11-19，按推荐值）

**D1–D10 全部按推荐值拍板，作为后续实施的约束。** 执行中如发现与 V7 冲突，以 V7 为准并回来改本表。

| # | 决策 | 拍板值 | 落地规则 |
|---|---|---|---|
| D1 | “授权 VLAN”语义 | **静态授权属性** | 初始化一次后人工维护；**不随每轮采集自动刷新**；新增 `vlan_source` / `vlan_initialized_at` / `vlan_observed_at` 三列留痕（`manual` / `observed` / `observed_stale`），把“初始化时刻”和“观测时刻”分开 |
| D2 | 初始化数据源 | **只填明确可解析的 access/默认 access 终端口** | 在线且配置证据新鲜 → `observed`；离线或证据陈旧 → `observed_stale`；NULL 不猜 1；trunk/hybrid/uplink/downlink/management/phone/ap/trusted/聚合口不填；重跑跳过 `manual` 行 |
| D3 | 恢复目标 | **白名单 `authorized_vlan`**；无效/缺失则**保持隔离并告警** | 不回退猜测、不改用端口原 VLAN 自动恢复；人工解除时可显式选择目标，但界面必须标出“授权 VLAN 无效”，不许一键猜测 |
| D4 | 同口多 MAC | **有任一未授权 MAC 就不自动恢复**；**多 MAC 口不自动 shutdown** | 多 MAC 口一律转人工；自动 shutdown 只对“单终端口且 `suspect_cascade=false`”生效；白名单+未授权同口时至少告警。判据是当前 FDB 的端口 MAC 数，不是旧的 `switch_ports.mac_count` |
| D5 | “3 次扫描” | **连续 3 次该台成功周期轮** | 只算该台成功的周期轮（约 7.5 分钟）；失败/不可达/被跳过不计；同一 `last_poll_token` 不重复计数；**trap 触发的探测不计入 3 次**，只用于加速发现 |
| D6 | 能力检查数据源 | **能力页离线（配置备份）+ 可选的按需只读 SNMP 检查** | 页面加载仍不连设备；新增“当场核对”走 `dot1qVlanStaticName.<vid>` 定点 GET（不 walk）；`absent` 才是“不存在”，`timeout` / `error` 是“不知道”，不许折成 `none` |
| D7 | 能力下发保存 | **默认不 save；保存是独立显式动作** | 复用现有 `POST /api/v1/ops/trap-target:save`（`confirm:true` + `startup_saved`），不新增票据勾选项；包内不自动 `save`；不保存时提示“重启后该能力会回退” |
| D8 | 自动恢复/自动 shutdown | **默认关；只在显式开启的隔离策略上生效，`ENFORCE_MODE=apply` 才写设备** | 策略级 `auto_restore`（默认 `false`）/ `escalate_after`（默认 `NULL`；显式开启时填 3）；未开启时仍走人工；不得把默认动作改成阻断 |
| D9 | 外部告警 | **准入事件新增独立摘要通道** | 现有摘要只覆盖设备状态；给 `alert_channels` 增加 `kinds`（`device_status` / `admission`），现有通道默认仍只收设备状态；准入事件单独成组、单独启停、单独 `task_runs` 行 |
| D10 | 隔离 VLAN ID | **策略级字段，默认 3500；本机隔离、共享一个 VLAN** | 不做端口间二层隔离；如需端口间隔离另立项；precheck 固定检查该 VLAN 存在、无 SVI、不被 trunk/hybrid 承载；目标 VLAN 写进 `block_records.isolate_vlan_id` |

## 3. 分阶段计划

### P1 — 白名单授权 VLAN 列与初始化（低风险）

> **实施状态（2026-11-19）**：已落地。迁移 023 已在开发库执行；服务/API/页面/初始化命令与只读预演端点已上线；单测 `tests/test_whitelist_vlan.py` 13 条通过。**只读预演 685 可写（备份均 8 天，全部 `observed_stale`），未执行 `--confirm`**，授权值仍未写库。
> **2026-12-02 补**：页面加入落库入口（`POST /api/v1/whitelists/vlan-init/apply` + 弹窗「按当前位置落库」），与 CLI 共用 `apply_position()`；真库预演 915 条 / 703 可写（仍全为 `observed_stale`），由运维在页面确认后写入。详见 V7 §5.3.2。

**改动面**
- DDL：`sql/dm8/023_whitelist_vlan.sql`：`whitelists.authorized_vlan INTEGER NULL`，并加 **`vlan_source VARCHAR(20) NULL`**（`manual` / `observed` / `observed_stale`）、**`vlan_initialized_at`**（UTC，可空）、**`vlan_observed_at`**（UTC，可空）。四列都可空，不写默认值。`vlan_initialized_at` 是“这条授权值何时被写入”，`vlan_observed_at` 是“这个值来自哪一刻的配置证据”，两者不许混用。
- 模型：`Whitelist.authorized_vlan` / `vlan_source` / `vlan_initialized_at` / `vlan_observed_at`（[models.py:229](file:///opt/test/NetPulse/backend/netpulse/models.py#L229)）。
- 服务：`_whitelist_payload`、`create_manual_whitelist`、`update_manual_whitelist`、外部 `create_whitelist`；把 VLAN 作为**整数**校验（1–4094，`None` 表示清空），不放进 `WHITELIST_ATTR_FIELDS` 的文本白名单，避免 `_optional_text` 把 0/空串混淆。
  - 人工设置 VLAN 时：`vlan_source='manual'`、`vlan_initialized_at=now`、`vlan_observed_at=NULL`；**只有 VLAN 值真的变化时才刷新 `vlan_initialized_at`**，改备注/位置不刷新。
  - 人工清空 VLAN 时：`authorized_vlan=NULL`、`vlan_source=NULL`、`vlan_initialized_at=NULL`、`vlan_observed_at=NULL`。
  - `vlan_source` / `vlan_initialized_at` / `vlan_observed_at` 是系统字段：请求体出现一律 `400`，不静默忽略。
  - 外部 `create_whitelist` 的幂等指纹**必须包含 `authorized_vlan`**（[services.py:2270](file:///opt/test/NetPulse/backend/netpulse/services.py#L2270) 现在只带 path + mac），否则同一 `approval_ticket_id` 换 VLAN 会重放旧响应；审计 detail 也带 VLAN。
- 列表：`list_whitelists` 增加 `authorized_vlan` / `vlan_source` / `vlan_initialized_at` / `vlan_observed_at`，并继续现查台账拼“当前位置”；同时返回：
  - `current_vlan`（从 `switch_ports.access_vlan`）；
  - `current_vlan_observed_at`（取该台 `switches.last_backup_time`——`access_vlan` 没有列级时间戳，这是唯一能说明“这份值何时被设备证实”的时间）；
  - `current_vlan_known`（台账有位置 + 端口行存在 + `access_vlan` 非空 + `last_backup_time` 存在）；
  - `current_vlan_stale`（`current_vlan_observed_at` 超过 `WHITELIST_VLAN_FRESH_DAYS`）。
  这四项都**不落白名单表**，`current_vlan` 只是展示，不是授权值。
- 初始化：`backend/netpulse/whitelist_vlan.py`（默认 dry-run，`--confirm` 才写；`--refresh-observed` 才允许刷新已有 `observed` 行；**任何模式都不覆盖 `manual`**）；join `device_ledger` + `switch_ports` + `switches`：
  - **端口谓词**：`role in ('user', 'unknown')` 且 `is_terminal_place(role, port_name)`（[settlement.py:92](file:///opt/test/NetPulse/backend/netpulse/settlement.py#L92)）；再显式排除 `trusted` / `phone` / `ap` / `management` / 聚合口；`link_type in ('access', None)` 且 `allowed_vlans` 为空；`access_vlan` 非空。**不要用“只排除 trunk/hybrid/uplink/downlink”这种窄谓词**——它会把管理口、话机口和聚合口放进来。
  - **新鲜度**：以 `switches.last_backup_time`（配置证据时刻）为准，不看 `device_ledger.status` 单独下结论。证据在 `WHITELIST_VLAN_FRESH_DAYS`（默认 7 天）内 → `observed`；证据陈旧或台账离线 → `observed_stale`；从未有配置证据 → **不写**，进“无证据”报告。
  - 在线且证据新鲜 + VLAN 明确 → 写 `authorized_vlan`，`vlan_source='observed'`，`vlan_observed_at=last_backup_time`。
  - 离线或证据陈旧 + VLAN 明确 → 写 `authorized_vlan`，`vlan_source='observed_stale'`，`vlan_observed_at=last_backup_time`（**保留已知值但不冒充实时**）。
  - 无台账 / 无位置 / VLAN 为 NULL → **不写**，进“未知”报告。
  - 非终端口 / 无配置证据 / 已是 `manual` → **不写**，分别进“非终端”“无证据”“人工跳过”报告。
  输出七类计数：在线已填（observed）/ 陈旧已填（observed_stale）/ 人工跳过 / 无台账或无位置 / VLAN 未知 / 非终端 / 无配置证据。
- UI：白名单列表加“授权 VLAN”列（来源 tooltip 标 `manual` / `observed` / `observed_stale`，并显示 `vlan_observed_at`）与编辑项；当前 VLAN 与授权 VLAN 分两列，当前值陈旧时标“证据超龄”；初始化报告在页面上可查。

**验收**
- dry-run 报告：**694 是 2026-11-19 的旧快照，不作为验收数字**；重跑后按七类计数如实输出，不写任何行。特别验证：`management` / `phone` / `ap` / `trusted` / `Eth-Trunk` 不进填充集合；`last_backup_time` 过期的台即使 `device_ledger.status='online'` 也只进 `observed_stale`。
- `--confirm` 后只写明确值；默认不覆盖已有 `observed`，绝不覆盖 `manual`；`--refresh-observed` 只刷新非 `manual` 行。审计记录 `whitelist.vlan_init`（汇总）或 `whitelist.update`（人工），带 before/after 与 `vlan_source`。
- API 校验：0、4095、非数字、字符串 `"321"` 一律 400；`None` 合法（清空）；外部接口同口径；`vlan_source` / 两个时间戳不可由请求体改；外部同票换 VLAN 必须 `409` 或按新指纹重新走，不得重放旧响应。
- 现有 912 条的判定行为零变化（`effective_authorized_macs` 仍只看 MAC）。
- 单测：payload、整数/清空校验、dry-run 七类计数、NULL 不填充、`management/phone/ap/trusted/aggregate` 排除、离线/证据超龄标 stale、重跑跳过 manual、外部指纹含 VLAN、改备注不刷新 `vlan_initialized_at`。

**回滚**：列可空；不写入任何判定路径；清空列或保留均可。

### P2 — 能力自检加“隔离 VLAN 3500”与下发（中风险）

**改动面**
- `switch_capability.py`：新增能力码 `isolate_vlan`，状态扩为 **五态**：`ok`（存在、无 SVI、未被 trunk/hybrid 承载）、`partial`（存在但有 SVI 或被承载，**配置了但不可用于隔离**）、`none`（不存在）、`no_backup`（没有配置文本且没有成功的当场核对）、`unknown`（当场核对超时/报错/设备不支持，**不是“不存在”**）。
  - `detail` 至少给 `vlans`、`svi_lines`、`carried_by`、`source`（`backup` / `live`）、`checked_at`、`check_error`。
  - **解析必须复用**：`vlan batch` 支持 `3500`、`3500 3501`、`3500 to 3505`；`Vlanif` 用 `^interface Vlanif<vid>$` 整行匹配；trunk/hybrid 承载遍历所有 `interface` 块并展开 VLAN 范围。可直接复用 `test/2026-11-19-isolate-vlan-26/probe_isolate.py` 的 `_expand` / `_blocks`，不要用子串匹配（`3500` 会误命中 `35000`、`177` 会误命中 `192.127.177.251`）。
- 能力页：新增一列/一卡、筛选、抽屉；`CAP_CODES` 增加第五项（[switch_capability.py:69](file:///opt/test/NetPulse/backend/netpulse/switch_capability.py#L69)）；API 汇总增加 `isolate_vlan` 五态计数。
  - **`pushable` 只对 `none` 且固件在 pack 白名单时为真**；`partial` / `unknown` / `no_backup` 一律不可下发。`partial` 要能指出是 `Vlanif<vid>` 还是哪个 `port trunk/hybrid` 承载。
  - `push_route` 增加稳定键 `isolate-vlan`（**不要拿中文文案当键**）→ `isolate-vlan`，并加进 `_PUSH_ORDER`（排在 trap 两个包之后）。
- **按 D6 拍板**：页面加载仍不连设备；新增“当场核对”按钮，走只读端点，SNMP 定点 GET `1.3.6.1.2.1.17.7.1.4.3.1.1.<vid>`（**不 walk**），并按 per-host 锁串行，避免和采集轮抢设备。
  - `absent` 才可能是“不存在”，但要区分 `noSuchInstance`（实例不存在 → 可判 `none`）与 `noSuchObject`/设备不支持（→ `unknown`）。现有 `get_instance` 把两者都折成 `absent`（[snmp_walk.py:143](file:///opt/test/NetPulse/backend/netpulse/snmp_walk.py#L143)），**需要扩展返回 `kind`**，不能直接把 `absent` 全部当 `none`。
  - `timeout` / `error` → `unknown`，界面显示“无法核对”，保留上一次离线结论并标 `source=backup`；不写库、不覆盖 `config_backups`。
  - 空名字（`value` 为空串）表示 VLAN 存在，不能当不存在。
- 指令包：`config_pack.py` 新增**独立类** `IsolateVlanPack`（不要硬套 `ConfigPack`）：
  - `id="isolate-vlan"`、`form="isolate-vlan"`、`tested_firmwares` 先放 `.26` 已验证的 `V200R010C00SPC600`；`.27` 的 `V200R024C00SPC500` 实测通过后再入册（**不能抄 trap 的 R024 证据**）。
  - `needs_target_address=False`、**新增 `needs_user=False`**；`prerequisites` 只查华为、固件白名单、VLAN 五态，**不查 SNMPv3 / notify-view / target-host**。
  - `plan()`：不存在 → `vlan batch <vid>`；已存在且可用 → `noop_reason='vlan_present'`；已存在但 `partial` → `Prereq(False, "vlan_in_use", detail)`，**不返回 no-op 成功**；`undo_commands` 为 `undo vlan batch <vid>`（仅对本次新建的 VLAN）。
  - `readback_ok()` 必须**重新判“存在且可用”**（无 SVI、不被 trunk/hybrid 承载），不能只看 `vlan batch` 含 3500。
- 下发通道：复用 `config_push` 的 dry-run/apply、票据、per-host 锁、读回、审计，但必须先做两处解耦：
  - `config_push._normalize_inputs`（[config_push.py:431](file:///opt/test/NetPulse/backend/netpulse/config_push.py#L431)）在 `needs_user=False` 时跳过 `validate_user`；否则 VLAN 包没有 SNMPv3 用户，入参校验就 400。
  - `DeviceSession.read_facts`（[config_push.py:173](file:///opt/test/NetPulse/backend/netpulse/config_push.py#L173)）支持 `read_trap=False`（或由 pack 声明 `needs_trap_facts=False`），不要为建 VLAN 去读 `display snmp-agent trap all` 和 engine ID；trap 前置的失败不能拦住 VLAN 能力下发。
  - `CONFIG_PUSH_ENABLED=1` 仍是部署开关，不在代码里默认打开（[config_push.py:63](file:///opt/test/NetPulse/backend/netpulse/config_push.py#L63)）。
- **按 D7 拍板**：不新增票据勾选项。apply 保持 `startup_saved=false`；保存走现有独立 `POST /api/v1/ops/trap-target:save`（要求 `confirm:true`，回显/启动配置复核，[httpapi_protected.py:351](file:///opt/test/NetPulse/backend/netpulse/httpapi_protected.py#L351)）。不保存时界面提示“重启后该能力会回退”。
- 修复参考：`config_templates` 增加 `capability_code="isolate_vlan"` 的命令草案（只读参考，`executable=False`）。

**验收**
- 能力页对 77 台显示 `ok/partial/none/no_backup/unknown`；`partial` 必须能指出是 `Vlanif<vid>` 还是哪个 trunk/hybrid 接口承载；无备份显示 `no_backup`；当场核对超时显示 `unknown` 且明确写“无法核对”。
- 离线解析单测：`vlan batch 3500`、`3500 3501`、`3500 to 3505`、`interface Vlanif3500`、`port trunk allow-pass vlan 3500`、`port hybrid tagged vlan 3500`、`undo ...` 行、`35000`/`IP 含 177` 反例全部覆盖。
- `.26` dry-run（已存在 3500 则 no-op；删除后应 plan 出 `vlan batch 3500`）、apply、读回、哈希；`.27` 同样跑一遍后再入册。
- `partial` 设备不可下发；`none` 设备下发后读回必须仍为 `ok`；`undo vlan batch` 能把测试创建的 VLAN 回滚，哈希回基线。
- 不触发任何 `shutdown` / `port default vlan`；只动 VLAN 表。
- 当场核对：`noSuchInstance` → `none`；`timeout` / `error` / `noSuchObject` → `unknown`；空名字 → 存在；全程不写库、不写配置。

**风险/回滚**：关闭 `CONFIG_PUSH_ENABLED` 即停止下发；`vlan batch` 不 save 时重启自消；能力页只读；`unknown` 不产生下发入口。

### P3 — 恢复隔离动作 `isolate_vlan`（中高风险）

**改动面**
- **先修证据，再写代码**：当前 [results.json](file:///opt/test/NetPulse/test/2026-10-21-firmware-whitelist/results.json) 只有 3 条（848 / 2815 / 2892），而 `evidence/` 与 `NOTES.md` 是 **8 条**。从 8 份 `c3_*.txt` 重新生成 `results.json`，新增 `test/2026-11-19-plan/check_isolate_evidence.py` 校验“8 个固件串、8 份证据、无重复”；不通过就不得开始 P3。`checks.py` 与 V7 §5.2 继续指向这个文件。
- DDL：
  - `sql/dm8/024_switch_port_pvid.sql`：`switch_ports.pvid INTEGER NULL`、`pvid_observed_at`（UTC，可空）。
  - `sql/dm8/025_block_record_isolate.sql`：`block_records.isolate_vlan_id INTEGER NULL`。
- **实时 PVID（阻塞项 ①）**：把已存在但从未调用的 `parse_pvid()`（[collect_columns.py:217](file:///opt/test/NetPulse/backend/netpulse/collect_columns.py#L217)）接进旁路列落库：
  - `pvid_qbridge` + `bridge_ifindex` 一起解析，映射到 `port_ifindex` 后写 `switch_ports.pvid`；只在该列真的采到时写，`pvid_observed_at=now`；列残/读不到时**保留旧值**，不写 NULL。
  - **有未释放 isolate 记录的交换机，绕过 T4 降频**：该台每轮都取 `pvid_qbridge` + `bridge_ifindex`；其余台仍按 T4。
  - `PortView` / `PortState` 增加 `pvid`、`pvid_observed_at`；`load_ports` 带出。
  - **不允许**拿 `switch_ports.access_vlan` 当隔离效果的判据：它是配置备份值，隔离写入后不会回写（这是 AGENTS“单一真相”的既有约束）。
- `checks.py`：`BLOCK_ACTIONS` 加 `isolate_vlan`；固件白名单取重建后的 8 条，**不抄** `SHUTDOWN_TESTED_FIRMWARES` 的 9 条；`.27` 的 `V200R024C00SPC500` 先补 `port default vlan` 实测再入册。
- **策略入口（复核新增）**：
  - 删除 `policies._reject_isolate`（[policies.py:20](file:///opt/test/NetPulse/backend/netpulse/policies.py#L20)），`ACTIONS` 随 `BLOCK_ACTIONS` 纳入 isolate。
  - `create_policy`：`action='isolate_vlan'` 时 `isolate_vlan_id` 必填/默认 3500，校验 1–4094；非 isolate 时该字段必须为空（不静默忽略）。
  - `update_policy`：`UPDATABLE_FIELDS` 增加 `isolate_vlan_id`（[policies.py:108](file:///opt/test/NetPulse/backend/netpulse/policies.py#L108)）；只允许在 isolate 策略上改；`_policy_view`（[policies.py:197](file:///opt/test/NetPulse/backend/netpulse/policies.py#L197)）回显。
  - **按 D10 拍板**：策略级字段，新建默认 3500；本机隔离、同台共用一个 VLAN；同一台只允许一条启用策略（沿用 `scope_key`）。
- `enforce_plan.py`：允许 isolate；策略必须带有效 `isolate_vlan_id`；预检：该 VLAN 存在、无 SVI、未被 trunk/hybrid 承载（本机隔离）、access、无 voice VLAN、固件在清单；保留 `suspect_cascade`/`mac_flap`/配额护栏。
- **`block_effect` 三态（阻塞项 ①，不再用 bool 猜）**：
  - `shutdown`：仍看 `admin_status`。
  - `isolate_vlan`：目标 VLAN 取 `record.isolate_vlan_id`；历史记录没有该列时从 `cmd_sent` 解析 `port default vlan N`，解析不出就按“未知”处理。
  - `pvid == target` → `True`；`pvid != target` 且 `pvid_observed_at` 新鲜 → `False`；`pvid` 为空/`pvid_observed_at` 超过 `max(2P, 2×实测间隔)`/目标不可知 → **`None`**。
  - `enforce_plan` 对 `None` **跳过并写一条 `block_effect_unknown`**（同一快照只写一次），**不许当 `False` 反复重投，也不许当 `True` 永久不查**。
  - 历史 isolate 记录不再“一律仍在阻断”：有目标且能读到 PVID 就正常判；两者都不可知才保守跳过，并留痕。
- 预检：恢复一个**最小本机 precheck**（DNS/远端 egress 先不做；本机只查策略 VLAN 存在、无 SVI、不被 trunk 承载；TTL 1 小时；写 `switch_ports.isolate_vlan_id` / `precheck_status` / `precheck_time` 三列）。
- `enforce_draft.py` / `enforce_exec.py`：
  - 新增 `draft_isolate(port, vlan_id, firmware)`：命令 `port default vlan <id>`；固件在 8 条清单内才 `sendable`；不 save。
  - `execute` 接受 `requested_action='isolate_vlan'`：快照 → 下发 → 回显 → 读回 `access_vlan` 等于目标且与原值不同 → **再判链路仍 up**（`read_port_oper_line` 的 PHY 不为 `*down`；不是“有 up”而是“没有 down”）→ 才写 `block_records`。
  - `block_records` 写 `action_taken='isolate_vlan'`、`original_vlan=快照的 access_vlan`、`isolate_vlan_id=目标`、`cmd_sent`。
  - **升级 shutdown 时保留 `original_vlan` 与 `isolate_vlan_id`，`cmd_sent` 追加而不是替换**；`merge_block_record` 不能把隔离目标覆盖成 `None`（[enforce_service.py:64](file:///opt/test/NetPulse/backend/netpulse/enforce_service.py#L64)）。
- `release_service.py` / 接口：**P3 阶段人工解除仍只做只读判定 + 恢复草稿**（不改变“解除不发命令”的现有约束）；草稿目标按 **D3**：优先 `authorized_vlan`，无效/缺失时明确提示“需人工选择”，不猜原 VLAN。
  - 现有 `decide_release` 对 `access_vlan` 差异只记 `untested`（[enforce_draft.py:159](file:///opt/test/NetPulse/backend/netpulse/enforce_draft.py#L159)），**不生成 `port default vlan`**；需要新增草稿分支与 `target_vlan` 校验（1–4094、≠ 隔离 VLAN、不是从请求体读当前配置）。
  - 实际恢复命令在 P5 与自动恢复一起落地；P3 真机测试用脚本手动恢复。
- API/UI：策略动作下拉加“隔离 VLAN”，`isolate_vlan_id` 字段（默认 3500）；阻断记录页显示实际动作、目标 VLAN、原 VLAN 与恢复草稿。
- 策略：`.27` 现有 `id=454` 是 `shutdown`；验证前不改它；验证用 `.26` 或新建一条 `port` 作用域测试策略，避免一开 apply 就把 .27 现有两条 queued MAC 断掉。

**验收**
- 证据：`results.json` 8 条且与 8 份 `c3_*.txt` 一一对应；`check_isolate_evidence.py` 退出码 0；`checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` 与文件一致。
- `.26` 真机：未授权 → 隔离；白名单不触发；读回 `access_vlan`；`pvid` 落库并与设备一致；链路仍 up；哈希回基线；不 save；测试脚本手动恢复原 VLAN。
- `.27` 真机（R024 先补 `port default vlan` 实测再入册）：同样序列；trap 与 FDB 仍可见；链路保持 up。
- `block_effect` 三态单测：pvid==目标 → 不再下发；pvid!=目标且新鲜 → 一次 drift 后重投；pvid 缺失/超龄 → `block_effect_unknown` 只写一次、不重投；人工恢复后被下一轮发现。
- 解除草稿：`authorized_vlan` 有效 → 草稿含 `port default vlan <authorized_vlan>`；无效 → 无命令、明确“需人工选择”；请求体 `current_config` 仍 400。
- 策略 API：isolate 必填/默认 3500、范围校验、update 可改、非 isolate 不接受该字段；审计可查。
- 隔离后每轮不重复下发；单台单轮配额、`suspect_cascade`、voice VLAN、端口名护栏不变；`detection_events` 新增 `isolate_applied`/`isolate_held`/`isolate_drift`/`block_effect_unknown`。

**依赖**：P2 完成（3500 已存在）；D3/D10 已拍板；`.27` 固件实测；`results.json` 8 条证据重建。

### P4 — trap → 按台即时探测（中风险）

**改动面**
- `trap_listener.py`：只对 `accepted` 的 `link_up`/`link_down` 写探测请求；用两个 Redis 键：
  - `netpulse:collect:trap_probe`（ZSET，score=到期时刻，member=`switch_id`）；
  - `netpulse:collect:trap_probe:seen:<switch_id>`（`SET NX EX 10` 合并同一台的高频插拔）。
  **不直接改 `due`、不绕过 per-host 锁**；Redis 不可用时只记录、不写探测请求（写路径 fail-close）。
- **60 秒 recent-collect 抑制要分口处理（复核新增）**：`trap_throttle.decide` 里 `last_collect_at` 的 60 秒抑制（[trap_throttle.py:257](file:///opt/test/NetPulse/backend/netpulse/trap_throttle.py#L257)）会把“刚隔离后插拔”的 link 事件直接吞掉。给 `decide` 增加 `isolate_port` 入参：**只有处于未释放隔离态的口**跳过这条 60 秒抑制；自激、上联、10 秒端口去抖、队列上限照旧。隔离口集合由 P3/P5 写 Redis `netpulse:isolate:ports`，listener 只读；Redis 读不到时不跳过（宁可不探，不误探）。
- `collect_schedule.py`：新增 `_CLAIM_PROBE_LUA` 与 `claim_probe()`：
  - **只检查 `inflight`，不检查 `due`**；拿到后写 `inflight` / `inflight_exp`，token 仍用单调前缀；
  - `abort()` 复用现有 Lua 只删 inflight、**不碰 due**；
  - **探测任务结束绝不调用 `schedule.finish()`**——[celery_app.py:478](file:///opt/test/NetPulse/backend/netpulse/celery_app.py#L478) 的 `finish` 会把下一轮 due 重置，这正是计划要避免的。
  - 探测与周期轮共用 `last_poll_token` 单调栅栏：`claim_probe` 与 `claim` 用同一套 token 生成规则；probe 先完成时下一个周期轮 token 更晚，不会被挡住；**不许 probe 与周期轮复用同一个 token**。如果实现选择 probe 不写 `last_poll_token`，就必须在 `persist_switch` 显式跳过，不能一半写一半不写。
- `collect_dispatch`：每 10 秒在 `reap` 之后、due 派发之前处理探测请求：
  - 取到期探测 `limit=room`（`room = W − inflight`，[collect_shell.py:113](file:///opt/test/NetPulse/backend/netpulse/collect_shell.py#L113)）；
  - `claim_probe` 失败（该台已有轮询）就留在 ZSET，下一跳再试；
  - 投 `netpulse.trap_probe` 到 `collect` 队列，带 `probe=True`；
  - 探测请求 TTL 30 秒，过期丢弃，不无限堆。
  - `TrapListener` 的 `queue_depth` 改为 `ZCARD(netpulse:collect:trap_probe)`，`queue_limit=W`；Redis 读不到时记 `degraded`、不写新探测请求，避免 `suppressed_queue_full` 永远不触发。
- 新任务 `trap_probe_task`：取 `claim_probe` 的 token → 调用 `poll_switch(..., probe=True)` → `finally` 里 `schedule.abort(claim)`；**不调用 `finish`**。
  - `probe=True` 的落库分支必须显式排除：`switches.last_collect_time`、`poll_seq`、可用性样本、`status` 的周期样本、P5 的 `isolate_watch.consecutive_scans`。只允许写台账、事件、`task_runs(reason='trap')`、enforce 结果。
  - 现有 `record_sample(..., probe=True)` 的语义要复用并确认汇总侧排除；若汇总仍把 probe 计入分母，P4 先修汇总，不得让探测把可用性抬上去。
- 探测时机：link up 后立即读 FDB 可能还没学习；允许有限重试（5s / 15s / 30s 各一次，最多 3 次），由下一次周期轮兜底；**不能无限重试**，也不能把重试写成新的周期轮。
- **按 D5 拍板**：trap 触发的探测**不计入** P5 的“连续 3 次扫描”，只用于加速发现；探测写入独立 `probe_reason='trap'`，P5 读扫描计数时排除。
- 开关：`TRAP_TRIGGERED_PROBE=1`（默认关）灰度；改了 listener / worker / dispatch 代码要重启对应 unit，不能只改 env。
- 文档同步：`trap_listener.py` 顶部“本期不驱动采集”和 `trap_throttle.py` 顶部“四条抑制没有作用对象”必须随 P4 更新；V7 §3.2 / §4.3 同步，不能让代码与文档相反。

**验收**
- 物理插拔 → trap `accepted` → 目标台在 10–30 秒内出现一次 `trap_probe`（`task_runs` 可查 `reason=trap`）；**前后对比 `ZSCORE netpulse:collect:due <switch_id>`，值不变**；没有 `schedule.finish` 造成的下一轮推迟。
- 同一台多口 10 秒内多次插拔只产生一条探测请求；自激、上联、队列上限仍按原规则丢弃；Redis 不可用时零探测请求。
- 探测成功后 P5 的 `consecutive_scans` 不变；下一次周期轮才 +1。
- 探测失败/不可达不推进 `miss_rounds`、不写可用性样本；与 P3 的隔离动作互不重复。
- 隔离口 trap 不受 60 秒 recent-collect 抑制；非隔离口仍受抑制。隔离口集合 Redis 不可读时不探测，但事件照记。

**依赖**：P3 完成后才有意义（否则探测出来也只能 shutdown）；可与 P3 并行开发，但先不打开开关；P5 只读 `probe_reason`，不依赖 P4 才成立。

### P5 — 阶段 2 状态机：白名单恢复 / 3 次扫描后 shutdown（高风险）

**改动面**
- DDL：
  - `sql/dm8/026_isolate_watch.sql`：新表 `isolate_watch`，**按端口一行**，唯一键 `(switch_id, port_ifindex)`；`block_record_id` 唯一；字段 `last_unauthorized_mac`、`consecutive_scans`、`last_scan_token`、`state`（`isolated` / `restored` / `manual_wait`）、`hold_enforce`、`first_seen`、`last_seen`、`created_at`、`updated_at`（UTC）。
  - `sql/dm8/027_block_policy_auto.sql`：`block_policies.auto_restore`（默认 `false`）、`escalate_after`（默认 `NULL`；显式开启时填 3，最小 1）。
  - `sql/dm8/028_alert_channel_kinds.sql`：`alert_channels.kinds`（默认 `device_status`；可含 `admission`），现有通道保持只收设备状态，准入通道显式勾选。
- **按 D8 拍板**：两个策略字段只能人工显式开启；`ENFORCE_MODE=apply` 才写设备，`off`/`dry_run` 只判定、只记事件。
- **状态表按端口聚合（阻塞项 ③）**：每轮从当前 FDB 的该端口 sighting 汇总：
  - `unauthorized`：不在 `effective_authorized_macs` 的 MAC 集合；
  - `whitelisted`：在白名单且有效；
  - `mac_count`：该端口当前 sighting 数（用本轮 FDB，不用旧 `switch_ports.mac_count`）；
  - `suspect`：`suspect_cascade` 为真，或 `mac_count > 1`；
  - 全口没有 MAC → 不恢复、不升级、`consecutive_scans=0`，状态保持 `isolated`，记录原因。
  **禁止按单条 MAC 建状态行做恢复/升级判断**——一个口两个 MAC 会得出相反结论。
- **接线顺序（复核新增，必须照此落）**：
  1. `poll_switch` 成功取数并完成 `settle_switch`（台账/miss 口径不变）；
  2. 仅当这是**成功的周期轮**（`probe_reason` 为空）才求值 `isolate_watch`；trap 探测直接跳过；
  3. 生成 `restore` / `escalate` / `keep` / `manual_wait` 四类结果；
  4. `plan_round` 增加 `held_ports`：`manual_wait` 与本次正在恢复的端口不投递普通策略，避免 P5 与既有 `unauthorized` 决策打架；
  5. auto restore / auto shutdown 在 per-host 锁内执行，读回成功后才改 `block_records` / `isolate_watch`；
  6. `isolate_watch`、`block_records`、事件与 `task_runs.message.isolate` 在同一事务内提交；失败回滚时状态不前进。
- 每轮对每个未释放 isolate 记录读该端口 FDB；**只有该台成功的周期轮才参与计数**：
  - 只有白名单 MAC、无未授权 MAC、`authorized_vlan` 有效、且策略 `auto_restore=true` → 自动恢复。
  - **按 D3 拍板**：`authorized_vlan` 为空、越界、等于隔离 VLAN、设备上不存在 → **不恢复**，写一次 `isolate_keep` 并保持隔离；**不回退到 `original_vlan`、不猜测**。**恢复目标只有白名单 `authorized_vlan` 一个来源**：缺/错就保持隔离，运维补齐或修正该字段后下一轮自动恢复；也可按 §5.6.2 的解除草稿在设备上人工改回。**不提供「界面手填 VLAN 立即恢复」**——那是把人工输入直接写进设备，与「阻断/恢复命令只由判定链产生」的边界冲突。`isolate_keep` 按 `(block_record_id, reason)` 去重，不每轮刷。
    **★ 复核纠正（2026-11-19，真机前）**：**恢复不校验「无 SVI」与「未被 trunk/hybrid 承载」。**
    这两条是**隔离**预检的判据（隔离 VLAN 若有网关或被上联承载，隔离就形同虚设）；
    而恢复到**业务 VLAN** 时，有 SVI 网关、被上游 trunk 承载是常态——照抄会把正常业务 VLAN
    全部拒掉，`auto_restore` 在生产上永远不会生效。恢复只保留「VLAN 存在」与
    「端口仍是 access、无 voice VLAN」两条（`live_refusal_reason`）。
  - **按 D4 拍板**：该口有**任一未授权 MAC** → 不自动恢复（哪怕白名单 MAC 也在）；只告警并等待人工。
  - **按 D4/D5 拍板**：未授权 MAC 连续出现 → `consecutive_scans + 1`；`consecutive_scans >= escalate_after`（显式开启时）→ 尝试自动 `shutdown`，成功写 `manual_wait`。`suspect` 口（含 `mac_count > 1`）**永不自动 shutdown**，转人工。
  - **计数口径（D5）**：只算该台**成功的周期轮**；失败、不可达、被跳过、`last_poll_token` 相同都不 +1；trap 触发的探测不 +1；无 MAC 时清零。
- **自动恢复写路径（新）**：读当前配置 → 校验目标 VLAN 在设备上存在、端口仍是 access（trunk/hybrid/voice VLAN 一律不发） → `port default vlan <authorized_vlan>` → 读回 PVID/`access_vlan` 等于目标 → 判链路仍 up → 审计 → `block_records.released=true`、`isolate_watch.state='restored'`；不 save、不新建 block record。
- **自动 shutdown 写路径（新）**：复用 `enforce_exec` 的快照 → 下发 → 回显 → 读回 `admin_status=down` → 写/合并 `block_records`；**必须保留 `original_vlan` 与 `isolate_vlan_id`，`cmd_sent` 追加**（[enforce_service.py:64](file:///opt/test/NetPulse/backend/netpulse/enforce_service.py#L64)）；不 save。
  - **固件闸**：`firmware` 不在 `SHUTDOWN_TESTED_FIRMWARES` → 不 shutdown，`isolate_watch.state='manual_wait'`，写 `escalate_blocked_firmware`，保持隔离。
  - 受单台单轮配额、`suspect_cascade`、`mac_flap` 与 per-host 锁约束；失败写 `escalate_failed`，状态保持 `isolated`，下一轮可重试。
- **`manual_wait` 抑制（复核新增）**：自动 shutdown 后状态固定为 `manual_wait`，并由 `plan_round(held_ports=...)` 排除该口；人工 `undo shutdown` 不会被下一轮再次 shutdown，也不会被普通策略重新隔离。人工解除（或显式选择目标）才清除 `manual_wait`，并写审计。
  - **明确边界**：shutdown 口没有 link trap、也没有 FDB，**阶段 2 的“白名单设备插入后自动恢复”只对隔离 VLAN 口成立**；shutdown 口只能人工恢复。
- **按 D9 拍板**：准入事件走独立摘要，不混入设备状态摘要：
  - `alert_digest` 只选 `kinds` 含 `device_status` 的通道；新增 `admission_digest`（可搭同一 600 秒维护班车，但独立 `task_runs` 行）只选 `kinds` 含 `admission` 的通道；
  - `isolate_applied` / `isolate_restore` / `isolate_keep` / `isolate_escalate_shutdown` / `escalate_blocked_firmware` / `manual_wait` 各自成事件；
  - 没有事件就不发、不心跳；按事件键去重，通道关闭时事件仍在库。
- UI：阻断记录页显示隔离状态、连续扫描次数、端口 MAC 数（`switch_ports.mac_count`，上一轮采集值）、下一步（等待人工/已恢复/已关闭/授权 VLAN 无效）；`manual_wait` 明确写“人工处理中，系统不会再次自动动作”，并提供「复位看护」。
  **「人工提前关闭」不提供**：产品边界是**不提供手动阻断**（阻断只能由采集轮判定产生），人工只能「解除 / 复位看护 / 标误判」；要提前关端口应在设备上人工操作，系统不代发。

**验收（先在 .26，再 .27；`.27` 的 R024 不在隔离白名单，本轮只做 `.26`）**
- 白名单设备插入隔离口 → 恢复只发生一次，`authorized_vlan` 正确，审计完整；`auto_restore=false` 时**一条命令都不发**。
- 未授权设备插入 → 连续 3 次成功扫描后 shutdown；第 1/2 次只告警；失败轮与 trap 探测不计；设备离开后清零；`escalate_after` 未开启时**永不自动 shutdown**。
- 单口两个 MAC（一个白名单 + 一个未授权）：不自动恢复、不自动 shutdown；`mac_count > 1` 与 `suspect_cascade` 都转人工；**按端口判定，不按单 MAC 行**。
- `authorized_vlan` 无效/缺失：保持隔离并告警，**不回退原 VLAN**；界面要求人工选择；`isolate_keep` 只写一次。
- 固件不在 `SHUTDOWN_TESTED_FIRMWARES`：保持隔离，`escalate_blocked_firmware`，不尝试 shutdown。
- `manual_wait`：人工 `undo shutdown` 后下一轮不再自动 shutdown；无 trap/FDB 时系统不假装能自动恢复；人工解除后才清除。
- 静默设备/FDB 老化：无 MAC 时计数清零、状态保持 `isolated`，不判恢复、不当作设备已离开，并记录原因。
- 全程不 save；恢复/关闭后哈希与预期一致；`original_vlan` 与 `isolate_vlan_id` 在升级后仍可查。
- 准入摘要：只发准入事件，不混入设备状态摘要；通道关闭时不外发但事件仍在库。

**依赖**：P1（授权 VLAN）、P2（3500 已建）、P3（隔离动作、PVID、`isolate_vlan_id`）、P4（可选，用于加速“及时”）；D3/D4/D5/D8/D9 已拍板，按本表执行。

## 4. 跨阶段工程纪律

- **不提前打开生产写开关**：P1/P2 只读或能力创建；P3 前 `ENFORCE_MODE` 保持 `off`；P4 的 trap 探测开关默认关；P5 的自动恢复/自动 shutdown 默认关。
- **隔离效果的唯一判据是实时 PVID**：`switch_ports.access_vlan` 是配置备份值，隔离写入后不回写，**不许拿它判 `block_effect`**；没有 `pvid`/`pvid_observed_at` 就按“未知”跳过，不得当 drift。
- **trap 探测不能走正常 `claim` + `finish`**：`claim_probe` 只占 inflight、不检查 due；探测任务结束不 `finish`；探测不写可用性/`poll_seq`/P5 扫描计数。
- **`config_push` 的 trap 前置不适用于 VLAN 包**：新增独立 `IsolateVlanPack`，`needs_user=False`、`read_trap=False`；不要为了建 VLAN 去要求 SNMPv3 / notify-view。
- **`partial` 不是可下发状态**：VLAN 存在但有 SVI / 被 trunk 承载时，不能返回 no-op 成功；读回必须重判“存在且可用”。
- **shutdown 口不承诺自动恢复**：没有 link trap、没有 FDB；自动恢复只对隔离 VLAN 口成立，`manual_wait` 必须阻断下一轮自动动作。
- **计数与加速分开**：trap 触发的探测只用来缩短发现时间，**不参与 P5 的“连续 3 次扫描”**；扫描计数只认该台成功的周期轮。
- **恢复目标不回退**：`authorized_vlan` 无效时保持隔离并告警，**不回退 `original_vlan`、不按端口现值猜**；人工显式选择才允许恢复。
- **不 save 阻断配置**；能力 VLAN 的保存只走现有独立 `:save` 动作，不新增票据勾选项。
- **不跑 `unittest discover`**；按 `scripts/run-regression.sh`，`test_dm.py` 受 300 秒闸门。
- **HTTP 端点先扫描**：新增/改动端点跑 `test/2026-10-29-p6-verify/scan_endpoint_names.py`（本仓库没有 HTTP 测试）。
- **固件证据精确串**：每项设备能力/命令必须真机留档；`.26` 是写入实验台，`.27` 的 3500 与 isolate 命令另测；不抄别的固件清单。
- **P3 前置证据检查**：`results.json` 必须由 8 份 `c3_*.txt` 重建并通过 `check_isolate_evidence.py`；只有 3 条时不得开工。
- **文档回写**：每阶段完成回写 V7 对应章节（§5.2/§5.5/§5.6、§3.2、§7.3/§7.4、§26、§27）并记 `CHANGELOG.md`；`test/` 只放验证产物与报告。P4 上线必须同步改 `trap_listener.py` / `trap_throttle.py` 顶部“本期不驱动采集”的旧口径。
- **默认不删除证据**：退场时的 V7 §5.5/§15.9.2 留档与 `test/2026-10-21-*` 不删。

### 4.1 每个阶段的回归门槛

- 文档/计划改动：跑 `scripts/run-regression.sh all`；后端 runner 已排除在线连库套件，DM 批量写仍受闸门。
- 改 V7 / CHANGELOG：另跑 `python test/2026-11-03-v7-dedup/dedup_check.py`，结构唯一性与差异块不过就不算回写。
- 改 HTTP 端点：跑 `python test/2026-10-29-p6-verify/scan_endpoint_names.py`，并配一个反向用例。
- P3 证据：跑 `python test/2026-11-19-plan/check_isolate_evidence.py`，要求 8 条固件串、8 份证据、无重复。
- 计划结构：检查 D1–D10 各出现一次、P1–P5 各一个小节、无未决占位（D 决策都已给出落地规则）、LF 行尾。

## 5. 需求 → 阶段 → 验收映射（自查）

| 用户需求 | 覆盖阶段 | 关键验收 |
|---|---|---|
| 白名单授权 VLAN 列 + 初始化 | P1 | 七类 dry-run 报告；人工行不覆盖；当前 VLAN 标证据时效；判定行为不变 |
| 能力自检加 3500 + 下发 | P2 | 五态（含 unknown）；`.26`/`.27` dry-run/apply/读回；`partial` 不可下发；不 save |
| .27 未授权 → 隔离 VLAN + 告警 | P3（P4 加速） | `.27` 实测；`pvid` 判 `block_effect`；不重复下发；日志可查 |
| 隔离口白名单 → 恢复；非白名单 → 保持/3 次后 shutdown/人工 | P5（依赖 P1/P2/P3/P4） | 端口级聚合；恢复一次；3 次计数；失败轮与 trap 探测不计；多 MAC 规则；不 save |
| 授权 VLAN 无效时不误恢复 | P1/P5 | 保持隔离 + 告警；不猜原 VLAN；人工显式选择 |
| 自动动作默认关、按策略开启 | P5 | `auto_restore=false` / `escalate_after=NULL` 时不自动写设备 |
| shutdown 后不再声称自动恢复 | P5 | 明确“无 trap/FDB，只能人工”；`manual_wait` 不再自动动作 |

## 6. 建议发布顺序与回滚

1. P1（无设备影响）→ P2（先只读检查，再在 `.26`/`.27` 做 VLAN 创建）→ P3（先 `.26`，再 `.27`，策略逐台）→ P4（开关灰度）→ P5（先 `.26`，再 `.27`，默认关自动动作）。
2. 迁移顺序：`023_whitelist_vlan.sql` → `024_switch_port_pvid.sql` → `025_block_record_isolate.sql` → `026_isolate_watch.sql` → `027_block_policy_auto.sql` → `028_alert_channel_kinds.sql`；每步先在 `.26`/开发库验证再上生产。
3. 每阶段独立提交/验收；P3 之前 `.27` 的 `id=454` 策略保持 `shutdown`，不要在生产策略上直接改动作；P3 先重建 8 条证据。
4. 回滚点：P1 列可空；P2 关 `CONFIG_PUSH_ENABLED`；P3 把策略动作改回 `shutdown` 或停用策略（`pvid`/`isolate_vlan_id` 列可留）；P4 关 `TRAP_TRIGGERED_PROBE`；P5 把 `auto_restore` 置回 `false`、`escalate_after` 置回 `NULL`，保留人工解除；`alert_channels.kinds` 加回滚默认值不改变现有设备摘要。

## 7. 本计划明确不做的

- 不在策略接口恢复 isolate 之前，手工往 `block_policies` 插 `isolate_vlan` 行。
- 不把 `ENFORCE_MODE` 默认改成 `apply`；不引入默认阻断。
- 不在 `.27` 未做固件实测前，把 `V200R024C00SPC500` 加进隔离固件清单。
- 不以“端口在 isolate VLAN”为由删除或改写 `block_records` 历史。
- 不把“3 次扫描”实现成每 10 秒无条件计数（会产生假升级）。
- 不把 trap 触发的探测计入“连续 3 次扫描”。
- 不在 `authorized_vlan` 无效时回退到 `original_vlan` 或端口当前 VLAN 自动恢复。
- 不用 `switch_ports.access_vlan` 判隔离效果；不把 `pvid` 缺失当成“仍在阻断”或“已恢复”。
- 不把 trap 探测接到正常 `schedule.finish` 上；不让探测改 `due` 或写可用性分母。
- 不把 `partial`（有 SVI / 被 trunk 承载）当成可下发状态；不把 `noSuchObject` / 超时当成“VLAN 不存在”。
- 不把 `ConfigPack.prerequisites` 复用到 VLAN 包；不为建 VLAN 要求 SNMPv3 / notify-view。
- 不承诺 shutdown 口的自动恢复；`manual_wait` 下不自动再次 shutdown。
- 不做端口间二层隔离（本计划共用本机一个隔离 VLAN，端口间隔离另立项）。