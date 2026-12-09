# NetPulse 变更日志

本文件记录对项目内容的实质性变更，用于后续追溯"某段结论/某个约束是什么时候、因为什么被改动的"。

维护规则见 `AGENTS.md` 的「变更日志维护」章节。**每次修改项目文件后必须同步更新本文件。**

## 分卷说明

本文件**只保留当月条目**。更早的条目按自然月归档到 `docs/changelog/`，原文逐字搬迁、不做改写。
每月 1 日把上月整段迁出，并在下表加一行。

| 期间 | 归档文件 | 规模 |
|---|---|---|
| 2026-11 | [`docs/changelog/2026-11.md`](docs/changelog/2026-11.md) | 3979 行（原文逐字搬迁，2026-12-02 归档） |
| 2026-10 及更早 | [`docs/changelog/2026-10.md`](docs/changelog/2026-10.md) | 3775 行 / 391 个日期记录点 |

> 归档于 2026-11-19。此前全部条目集中在单文件（7361 行 / 1.3 MB），本次按自然月切开，
> 切点落在 2026-11-02 与 2026-10-30 之间的列表项边界，未切断任何条目。

## 2026-12

### 2026-12-09 09:11:09 — 状态看板探测语义与负载时效落地

- 迁移 030 已执行：`switch_status.load_observed_at`；77 台回填 76、未知 1（818 从未读过）；3172 回填 12-02 09:30（159.7 小时），2802 已在线但负载 3.4 小时前 → `load_stale=true`。
- 前端「最后探测 / 数据新鲜度」、fresh 改中性色、超龄负载带年龄并沉底；后端 `load_state_of()` / `load_stale_after_sec`（2×10×150=3000 秒）；7 个 unit 已重启；V7 §7.4/§26.x 与 AGENTS 已同步。
- 回归：后端 61 项用例（status_load 4 / split 14 / probe 43）、前端夹具 34 项、V7 dedup、check-docs/`--self-test` 全过；手动探测 111 验证 `load_observed_at` 写入。详见 `docs/changes/2026-12-09-status-board-probe-semantics/evidence.md` §6。

### 2026-12-09 08:55:13 — 状态看板探测语义与负载时效方案（待拍板）

- 新增变更包 `docs/changes/2026-12-09-status-board-probe-semantics/`：状态列更名「最后探测」、采样列更名「数据新鲜度」且 fresh 改中性色；不可达/超龄的 CPU·内存必须带读数年龄并沉底。
- **撤销 V7 §26.6「不给最后一次读数时间」**：设备不可达后负载永不重读，旧值无上限（实测 3172 为 159 小时），改为 `switch_status.load_observed_at` + `load_stale`；撤销理由见包内 `proposal.md` §2.2/§4。
- 方案 A1+B1、阈值 `2×LOAD_POLL_EVERY×P`、回填 ±5 分钟已定稿；5 轮复核完成；仅读侧与一列迁移，不改采集判定、不新增 SNMP；代码未动。回归 check-docs PASS / `--self-test` PASS / 前端夹具 31 项通过。

### 2026-12-02 11:41:34 — 白名单页新增「最后看到」列（台账 last_seen）

- 原因：现场要在一屏里回答「这台最后一次发现它在工作是什么时候」，此前得去终端台账页按 MAC 搜。
- 改动：`services.list_whitelists()` 的 select 多取 `DeviceLedger.last_seen`（join 已存在，**零额外查询**），payload 加 `last_seen`（`_iso`，UTC 带 Z）；白名单页在「所在端口」后加「最后看到」列，`fmtTime` 渲染、空值 `—`；`compareWhiteField` 加 `last_seen` 分支按毫秒时刻比（不按显示文本，`fmtTime` 不带年份跨年会乱），空值当 0、正序聚最前。**语义钉死为「采集最后一次真的在某台交换机上读到这个 MAC 的时刻」**（`persist_switch()` 只在当轮 `seen` 含它时刷新），不是「本次上线时刻」——后者要新增字段并在 offline→online 跳变结算，未做；列名也因此不叫「上线时间」。V7 §5.3.1 与 API 表同步。
- 验证：新 jsdom 验收 `test/2026-12-02-whitelist-last-seen/render.mjs` 11 项通过（列位置、格式、空值 `—`、升降序含空值两端）；`test_frontend_b4` 时间列 ratchet 计数 10→11 并加 `last_seen` 断言；`test_dm.WhitelistAttrDmTests.test_list_carries_ledger_last_seen` 新增（在线套件按水位线 SKIP，采集正在跑，未强跑）。真库只读核对：915 条中 719 条有值、196 条空，最新 2026-12-02T03:36Z，与预期一致。前端全量回归 22 OK / 5 SKIP / 0 FAIL；后端离线 1859 项仍 4 项既有失败（同 10:40 条目）。
- 生效：前端读磁盘即时生效；**API 尚未重启**——`systemctl restart --no-block netpulse-api` 连续两次 `Method call timed out`（PID1 方法调用超时，`list-jobs` 无排队），需在宿主机执行；重启前该列取不到 `last_seen`，全显示 `—`。判据：`ActiveEnterTimestamp` 晚于源文件 mtime 2026-12-02 11:34:47。

### 2026-12-02 10:40:40 — 白名单页可按设备当前位置落库授权 VLAN

- 原因：授权 VLAN 初始化此前只能登录服务器跑 CLI（`python -m netpulse.whitelist_vlan --confirm YES`），现场 900+ 条白名单缺页面写入口；页面原先只有只读预演。
- 改动：新增 `POST /api/v1/whitelists/vlan-init/apply`（`confirm:true` 硬门槛、`refresh_observed` 可选、同进程并发回 `409 authorized_vlan_init_running`、缺确认回 `400 vlan_init_confirm`）；`GET .../vlan-init/preview` 增 `refresh_observed`，勾选即重算。页面「授权 VLAN 初始化」弹窗加勾选框与「按当前位置落库（N 条）」按钮，二次确认被拒时一个请求都不发。判据与审计复用 `whitelist_vlan.apply_position()`：只写终端 access 口 + 有配置证据的行，人工值永不覆盖，默认不重写已有 `observed`，汇总审计仍是一条 `whitelist.vlan_init`。V7 §5.3.2 与 API 表同步。
- 验证：`tests.test_whitelist_vlan` 17 项、`tests.test_asgi_smoke` 7 项通过；jsdom 验收 `test/2026-12-02-whitelist-vlan-apply/render.mjs` 20 项通过（含「勾选后计划条数同步」「取消不发请求」），前端回归 21 OK / 5 SKIP / 0 FAIL。真库 dry-run：915 条白名单中 703 条可写，**全部 `observed_stale`**（最近配置备份 2026-11-11，已超 7 天），未写库。后端离线全量 1859 项仍 4 项既有失败（`test_capability_ifnet` ×2 / `test_firmware_profiles` / `test_switch_capability` 的 trap-target 白名单旧断言，同 11-30 记录），与本次无关、未顺手修改。
- 生效：API 需重启，判据 `systemctl show -p ActiveEnterTimestamp --value netpulse-api` 晚于源文件 mtime；前端读磁盘即时生效。

