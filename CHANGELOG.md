# NetPulse 变更日志

本文件记录对项目内容的实质性变更，用于后续追溯"某段结论/某个约束是什么时候、因为什么被改动的"。

维护规则见 `AGENTS.md` 的「变更日志维护」章节。**每次修改项目文件后必须同步更新本文件。**

## 分卷说明

本文件**只保留当月条目**。更早的条目按自然月归档到 `docs/changelog/`，原文逐字搬迁、不做改写。
每月 1 日把上月整段迁出，并在下表加一行。

| 期间 | 归档文件 | 规模 |
|---|---|---|
| 2026-10 及更早 | [`docs/changelog/2026-10.md`](docs/changelog/2026-10.md) | 3775 行 / 391 个日期记录点 |

> 归档于 2026-11-19。此前全部条目集中在单文件（7361 行 / 1.3 MB），本次按自然月切开，
> 切点落在 2026-11-02 与 2026-10-30 之间的列表项边界，未切断任何条目。

## 2026-11

### 2026-11-29 20:54:51 — 两个历史 UI 断言转绿，回归 SKIP 从 8 降到 6
`capability-ifnet`/`trap-push-address` 两个 jsdom 脚本按 §30.15「走查→只读预演」与 §30.16 确认闸门重写断言：按钮名改「只读预演」、警示文案改拆短版，readonly 护栏断言改成「勾确认后确认下发解锁」。以精确匹配避开抽屉同名按钮，避免误点重开对话框。两脚本移出 `run-regression.sh` 的 HISTORICAL_SKIPS 回到发现集合；全量 OK 22 / SKIP 6 / FAIL 0，剩 6 项仍是环境/归档无样本。结论与边界见 V7 §30.27。

### 2026-11-28 22:59:54 — index.html 按 gemini-frontend-design 收敛提示与控件形态

- 原因：能力自检抽屉、trap 下发对话框与采集副本页把数百字判据塞进 `el-alert title` 或单段 `<p>`；端口工具条四个筛选条件用四枚按钮，和「确认上联 / 标角色」动作混成一排按钮墙。
- 改动：`index.html` 把长提示改为短标题 + 同字号短句段落（原文逐步保留，IFNET「离线证据覆盖不到，不是缺件」等判据原样留着），端口筛选改 `el-select` 并用竖线分隔筛选与动作，拆分一键备份 / 采集副本 / 端口提示；`app.css` 补 `.role-filter` / `.role-bar-divider` 与短段落间距规则。
- 影响面：只改呈现与控件形态；`app.js` 未动，所有字段绑定、事件与判定口径不变，无数据时也不新增空白提示。
- 验收：IFNET 32、trap 下发 53、能力证据、端口 13、状态 31 项全过；全量回归 OK 20 / SKIP 8 / FAIL 0（SKIP 非通过）。

### 2026-11-28 22:46:42 — 全站按 gemini-frontend-design 做排版与对比度收敛

- 原因：上一轮只收敛设备状态页，其余页仍有 8.5/9.5/10.5/11.5/12.5px 小字、三套等宽字体声明（`.mono` 大多未生效）、多处低于 AA 的浅色正文（mute 3.24:1、琥珀 3.35:1、绿 3.39:1）。
- 改动：`app.css` 定义 `--np-mono` 与全局 `.mono`、compact/body/title/metric 四档 token，正文统一走 token；导语限 65ch/行高 1.7，告警长标题按正文排；文字态语义色换 AA 深色版（填充色不变），登录页改非对半栅格，reduced-motion 覆盖整站；`app.js` 仅调拓扑画布节点/边标签字号与孤儿节点色。
- 影响面：全前端读盘即时生效；状态/采样判定、告警文案、下发闸门与各页 HTML 结构均未改，V7 §8.7 记判据。
- 验收：状态列表 31、告警框 12、拓扑 25 项全过；全量回归 OK 20 / SKIP 8 / FAIL 0（SKIP 非通过）。

### 2026-11-28 22:34:38 — 设备状态页按 gemini-frontend-design 收敛视觉噪音

- 原因：字号散在 10 / 12 / 12.5 / 13 / 15 / 20px 六档、汇总 chip 带 tinted 底色、状态格叠 6 行不同字号小字、页尾说明是一整段；扫「哪台异常」要先读一堆样式噪音。
- 改动：`app.css` 加 `--np-ok` 与正文/标题/指标字号 token，状态页统一 13 / 14 / 20px、撤 chip 底色与边框、统一两绿；`index.html` 状态列拆首行与同字号诊断副行、页尾说明拆 4 段、窄屏隐藏运行时长/CPU/内存/180d 并在表上方明说。
- 影响面：仅前端静态文件，读盘即时生效；`app.js` 派生逻辑与 V7 §26 状态/采样口径未动。
- 验收：状态列表 31 项、告警框 12 项全过；全量回归 OK 20 / SKIP 8 / FAIL 0；设计判据见 V7 §26.7。

### 2026-11-28 22:07:08 — 设备状态页删掉重复卡头「设备状态 77 台」

- 原因：卡头标题与顶栏面包屑重复，计数「77 台」与分页条「共 77 条」重复（V7 §30.21 第 6 条「一个数字只说一次」）；筛选后分页条给命中数、汇总条各状态 chip 相加即总数，卡头没有非留不可的信息。
- 改动：`index.html` 删除 status 卡片的 `<template #header>` 整块（不是只藏标题文字，空 header 仍占一条横栏）；卡头下的告警、汇总、工具条、表格、分页与页尾说明全部不动。V7 §26.7 / §30.21 第 9 条同步标注个例。
- 影响面：仅前端静态文件，读盘即时生效；jsdom 渲染 19 项断言全过（有数据 / 请求失败两态，含「无数据时筛选项消失但刷新入口仍在」）。

### 2026-11-28 20:05:32 — 设备状态页去掉页头导语

- 原因：h2 收掉后页头只剩这段没有标题的说明，读起来悬空；它说的几件事在页内状态/采样两列、工具条提示、停摆横幅与详情时段分布里已各有落点。
- 改动：`app.js` status 的 `lead` 置空 → 模板连 `<header>` 都不渲染，与交换机 / 白名单页一致；面包屑仍显示「资产 / 设备状态」。
- 同步：V7 §26.7 与 §30.21 第 9 条个例说明；jsdom 16 页验收全过（含「无 h2 且无导语时整块页头不渲染」断言）。

### 2026-11-28 19:34:10 — 9 个页面收掉与卡头同名的页头 h2

- 原因：顶栏面包屑已写页名，这 9 页页头 h2 又与带计数的卡头同名，是纯重复。
- 改动：`app.js` 给 topology / status / events / trap / policies / blocks / capabilities / audits / system-switches 加 `heading: false`——**只收 h2**，导语与卡头保留；只是名字相近的 4 页（凭证档案 / 配置备份 / 终端台账 / 端口角色）不动。
- 同步：V7 §30.21 第 9 条（全局判定口径）与页头模板注释；jsdom 16 页逐一渲染全过（含导语保留断言）。

### 2026-11-28 19:02:18 — 设备状态页刷新动作并入查询工具条右端

- 原因：全页排查发现与白名单改前同类问题——卡头重复页面名，且「刷新列表 / 请求立即采集」与搜索框分在两行。
- 改动：按钮组从卡头移入 `.table-tools` 右端；工具条去掉 `v-if="statusData"`、只把筛选项包进条件（失败时刷新入口仍在）；补 `.table-tools .st-actions { flex: none; }`。
- 同步：V7 §26.7；jsdom 有数据 / 500 两态 19 项断言全过。

### 2026-11-28 18:52:21 — 白名单页去重复标题，「加入白名单」挪进查询工具条右端

- 原因：顶栏面包屑已有「准入 / 白名单」，页内页头 h2 再写一遍同名大标题；用户要求页面更紧凑。
- 改动：`pageCopy.whitelists` 加 `heading: false`（整块 `<header>` 不渲染，`title` 保留给面包屑）；按钮从页头移入 `.table-tools`，新增 `.white-add` 用 `margin-left: auto` 靠右；工具条移到 `el-empty` 外，空表仍可加第一条（V7 §30.21 / §24）。
- 同步：结构测试 `test/2026-10-26-w3-3-whitelist-seed/check_page_structure.js` 与 V7 §30.21 第 7 条改写；jsdom 有数据/空表两态 14 项断言全过，结构测试 16 项全过。

### 2026-11-27 20:08:38 — trap 接收端纳入脚本统一启停

- 原因：`netpulse-trap-listener` 原被排除在 `SERVICES` 外，本机 unit 实际为 `inactive`/`disabled`，UDP 4162 未监听；脚本与 RUNBOOK 的分散管理口径也无法保证 Agent 启动完整接收链。
- 改动：`netpulse.sh` 的 `SERVICES` 扩为 7 个并覆盖 `start/stop/restart/status/enable`；保留 `TRAP_LISTENER_ENABLED=1` 显式开关，未开启时提前拒绝整组启动，避免半启动（V7 §11.1）。
- 同步：`netpulse_manager.sh`、env 模板、RUNBOOK、AGENTS、V7、compose 与 deploy-ops-worker 注释统一为 7 个 unit；本机 enforce-worker 的 `enabled` 状态已按 2026-11-27 复核更正。

### 2026-11-27 14:51 — 时区统一整改 T3b/T4 收口：已执行完成，仅文档状态过期

- 排查「SYSDATE 陷阱」结论：系统无时区 bug——数据/DDL/代码三层均已统一 UTC（`detection_events`/`task_runs`/`switches` 时间戳一致，应用代码只用 `utcnow()`，无 `SYSDATE` 过滤残留）。「用 `SYSDATE - INTERVAL` 查不到数据」是排查脚本自身用本地钟对比 UTC 数据所致，非系统缺陷。
- 实为文档状态过期：`test/2026-11-05-timezone/NOTES.md:55` 早已记录「2026-11-05 14:10 维护窗口 T3b（4 分区列 DDL）+ T4（回填）执行完毕」，但 `CHANGELOG.md` 11-05 条目与 `docs/changes/2026-11-05-timezone-unification/README.md` 仍写「未执行 / 待维护窗口」。
- 收口：README 状态改「已落地 / 可归档」、未决清单清空；CHANGELOG 11-05 条目第 3/6 点更正为「已执行」，并补本收尾条目；`docs/changes/README.md` 索引总表该行同步「已落地」。无代码 / 数据改动。

### 2026-11-27 14:03 — 写放大三项灰度开关被覆盖装机打回 off，恢复 all 并改模板默认值防回归

- 起因：`task_runs.message.write_amp` 显示 `terminal_only=off`/`event_dedupe=off`，单次 `ledger_updated` 回到 ~200 行、`mac_flap` 从 11-04 修好的 0 行复活到 ~465 万行/天。根因是仓库模板 `scripts/systemd/netpulse.env` 两个开关一直是空值，某次覆盖装机/重建 unit 用模板覆盖了宿主机 11-04 部署时写的 `=all`，静默回退（症状只是「采样过期/库膨胀」，无报错）。
- 修复：宿主机 `/etc/netpulse.env` 改回 `COLLECT_TERMINAL_ONLY_LEDGER=all` + `COLLECT_EVENT_DEDUPE=all` 并重启 worker（用户执行）；验收 `ledger_updated` 降回 3~10、`ignored_non_terminal` 恢复 134~315、`events_deduped` 恢复 29~57。
- 防回归：模板 `scripts/systemd/netpulse.env` 两行默认改 `all`（与 `SNMP_COLLECT_ENABLED=1` 同理），并写清「覆盖装机打回 off 导致 mac_flap 复活」的教训，避免下次重建 env 再回退。
- 结论：`mac_flap` 去重方案搁置——根因是开关被关、不是缺少去重机制，开关打开后 `mac_flap` 已归零，去重无增量价值。

### 2026-11-26 17:41:53 — 启动前依赖检查改为三层（容器在不在 / 起没起 / 端口通不通）

- 起因：`restart: "no"` 之后「端口不通」的常见原因就是「没人 up」，而旧 `prereqs()` 只探 5236/6379、`netpulse.sh` 头部注释还写着「容器由各自 restart policy 负责」（**已反了**）。现 `prereqs()` 按三层判 `dm_NetPulse` / `redis`（先按 compose 标签找容器，找不到按容器名兜底），缺则拒绝 `start`/`restart` 并打印该跑的 `docker compose up -d <svc>`；新增 `precheck` 子命令（只查不动服务）与 `--allow-no-redis`（Redis 缺时先开界面，**达梦无降级选项**）。
- 口径差异是有意的并写进 AGENTS/RUNBOOK：**unit 层的 api 就绪门仍只等 5236 不等 6379**（Redis 坏时界面更要开着，V7 §2.4），脚本层拦得严是因为 `start` 一次起整组服务。`netpulse-wait-tcp.sh` 超时消息现在附带 `docker ps` 与 `up -d` 的处置命令——那是开机场景下 journald 里唯一会出现的一条。
- 顺带修：`install_hint` 用 `${SERVICES[*]}` 在 `IFS=$'\n\t'` 下把六个服务打印成六行（照抄进终端只会起第一个），改 `printf`；**本机实际只装了 3 个 unit**（api / worker / beat，`systemctl list-unit-files 'netpulse*'` 实证），与 RUNBOOK §1 的六个口径不符——`precheck` 报「unit 没安装」是**正确行为**，未擅自补装，等运维定是补 `deploy-*.sh` 还是改文档。
- 验证：三种容器形态用打桩 `docker` 真跑过（absent / stopped / running+端口不通 / ✓ ready——ready 靠临时监听 6379 验，非源码文本断言）；`--allow-no-redis` 与不加的分支分别验过；两个脚本 `bash -n` 过、无 CRLF。RUNBOOK §2/§2.1/§6/§7、AGENTS.md 部署段、六个 unit 模板注释已同步。

### 2026-11-26 17:21:03 — 文档分层与计划管理落地：docs/changes 变更包 + ADR 约定 + 机器判据

- 按业内 SDD 的「计划是临时工件、规格是长期工件」立规矩：AGENTS.md 新增「文档分层与计划管理（必须遵守）」七条（落点表、禁根目录新建带日期 md、一份计划一个目录、`tasks.md` 是唯一进度真相、归档硬判据、ADR 两条判据、`test/` 边界）；**不引 Spec-Kit/OpenSpec 依赖**，只借其 specs/changes 分层的形态，理由是仓库已有 AGENTS+V7+CHANGELOG 三层，再抄一套会制造第二个真相。
- 搬迁 10 份：根目录 9 份带日期的审计/方案/实施情况/复核/取证文档 + `test/2026-10-20-plan/` 整目录，归入 `docs/changes/` 四个包（`2026-10-20-followup-plan` / `2026-11-04-audit-remediation` / `2026-11-05-timezone-unification` / `2026-11-10-health-audit-review`），每包一张状态卡写明状态与**卡在谁手上**（批次 2 的 A3/A4/C1 等人工拍板、B5 等现场、T3b/T4 等维护窗口）。**文件名与内容一字未改**——全仓引用是《书名号+标题》而非路径，改名才断链；`backend/netpulse/models.py` 与 `backend/tests/test_frontend_b4.py` 两处注释补了新目录。
- 新机制带判据：`scripts/check-docs.py`（三态口径，含 `--self-test` 注入 6 项缺陷 + 合规对照不误报）并入 `scripts/run-regression.sh` 的 `docs` 档；总表在 `docs/changes/README.md`，**agent 开工先读它**。
- 未做（有意）：`test/` 其余 118 个日期目录**没有批量搬**——`dedup_check.py`、`scan_endpoint_names.py` 等被 AGENTS.md 当现行工具按路径引用，先跑引用检查再按月归档；根目录 `工控网拓扑.vsdx` 留在原地（`.gitignore` 已覆盖，且 `test/2026-10-30-topology-mold/build_template.py:38` 按该路径读它）。

### 2026-11-26 17:05:43 — 两份 compose 合并为根目录 `docker-compose.yml`，两个依赖容器改手动启动

- 人工拍板：`docker-compose.redis.yml` + `dm8/docker-compose.yml` 合并为根目录一份 `docker-compose.yml`（`name: netpulse`，Redis 容器名 `netpulse-redis-1` 不变），旧两份删除；达梦口令改 `env_file: ./dm8/.env` 注入——合并后 `${SYSDBA_PWD}` 的插值读的是不存在的根 `.env`，会静默成空串；bind 路径改按根目录解析（`./dm8/dm8_data` 5.9G 真数据，指错不报错而是重新初始化空实例）。
- **撤销 V7 §11.1 三条纪律中第 1、3 条对「开机自启」的要求**（理由是运维要人工掌握启停，不是发现 `unless-stopped` 有错）：两个服务都改 `restart: "no"`。后果已写进 RUNBOOK §1/§2.1/§6 与 AGENTS.md——整机重启后达梦与 Redis 都不回来，而 6 个 unit 是 `enabled`，必然出现「unit 全 active、界面能开、采集零轮次」，开机固定动作是先 `up -d` 再跑 §3 四条判据；多副本部署不适用这次撤销。
- 顺带两条实测更正（RUNBOOK §5.7）：`compose down` 不删 Redis 匿名卷，但重建容器时不会挂回来 → `down`+`up` 等于空库，暂停请用 `stop`；`dm8/dm.key` 在项目目录、git 索引和镜像里都不存在（旧 compose 同样引用它），达梦一直靠镜像内授权在跑，机器上两份哈希不同的候选**未采信、未拷动**。
- 引用同步：`scripts/netpulse.sh` 的依赖提示、`scripts/netpulse.ps1`（Windows 遗留，只改文件名）。**两个容器当前仍是停止状态**（本次 `down` 过），需要时 `docker compose -f /opt/test/NetPulse/docker-compose.yml up -d`。

### 2026-11-25 14:28:46 — 库恢复验收复核补充：恢复时刻、不可达对照、口径分家

达梦 `v$instance` = OPEN/NORMAL；最后一条 `-70019` 在 14:20:52（停机期旧连接），14:21 起零错误，
恢复口径改「14:18 起可用、14:20:52 后零错误」。三台不可达补对照：241.51/58/59:22 全 fail、
同网段 241.60:22 open ⇒ 设备侧。24h 滚动窗「ok=0」只剩 2797；「6 台」是「最后 ok 早于停机前
10h」，两个口径分问分答不再混用。全仓 grep 确认 P1 两函数只被 worker 引用，api 不必重启。
V7 §26.4 补线上实证块。见 `test/2026-11-25-collect-failure/NOTES.md`。

### 2026-11-25 14:25:41 — 库恢复后的线上验收：74/77 成功取数，P1 四条出口实证

达梦 14:18 恢复（停机 09:09〜14:18），worker 已换新代码：77 台全部被轮询，74 台
`collect_ok=True`（10 分钟内），余 3 台真不可达（192.127.241.51/58/59）。`terminal`、
`skipped`、「取数失败」WARNING、`collect_failed` 事件四条出口各取到实证。
把「17 台」更正为「最后 ok 早于 10h 的 6 台」，其中 3 台重启后自愈。见
`test/2026-11-25-collect-failure/NOTES.md`。

### 2026-11-25 11:23:02 — 采集失败四条可观测出口 + `collect_failed` 事件

失败原因以前一路没有出口：`except` 吞进 `skipped` 不打日志、`_public()` 剥掉 `terminal`、
`task_runs` 不存 reason，17 台设备十几小时零成功采集却查不出为什么。现在补 `_public`
带 `terminal`、失败 WARNING（同台同 terminal 限频 600s，Redis 坏了退回进程内而非静默）、
`report_summary`/`task_runs` 带 `skipped`、新事件 `collect_failed`（每台每小时一条，
带 terminal/reason/连续失败轮数）。`unconfigured` 不写、不进 webhook 摘要。
影响面：只加可观测性，不改判定与结算；需重启 `netpulse-worker`。V7 §26.4 已回写。

### 2026-11-25 08:19:32 — 降噪上线 16 小时实测：无位置行 −99.7%，有位置持平

等长窗口 79 571 → 3 696 行；无位置 4 697 → 14.9 行/小时（0.3%），有位置 210.2 → 213.0 行/小时。
四条判据全过：`unauthorized` 1 479 行全有位置（P2 消双写）、`offline` 全有位置、P3 漏网 0 个、
`:0:` 键 TTL≈21600 且旧形态键归零；24h `located` 5 273 ≥ 4794。
新增脚本 `test/2026-11-24-events-page-plan/check_16h_effect.py`，结论与顺带发现（17 台
online 设备 10+ 小时未被采集成功，与本次改动无关）见同目录 `NOTES.md`。

### 2026-11-24 15:36:19 — 告警降噪 P3：台账已定位在别台的 MAC 不再写无位置行

`persist_decision_events` 加显式开关 `suppress_located_unplaced`（默认关），仅
`collect_worker` 周期采集主路径传 `True`：台账 `current_switch_id` 非空的 MAC 不再写
「无位置 + `uplink_only`/`multi_port_same_switch`」行（实测 27.7% 无位置行）。
判据用 `in located_macs` 集合（`current_switch_id=0` 也是合法位置，真值判断会漏）。
影响面：4 处调用点其余 3 处零变化；需重启 `netpulse-worker`；V7 §27.4 已回写。

### 2026-11-24 15:34:02 — 告警降噪 P2：settle 侧不再写两类无位置行（消双写）

`persist_switch` + `persist_round` 跳过「`unauthorized` + 无位置 + `reason` 是
`uplink_only`/`multi_port_same_switch`」的行——同一件事判定侧已写一行，字段逐项相同。
只改落库不改输入（`settled.events` 仍全量给 `plan_round`），占键时序未动。
影响面：准入摘要 webhook 的 `unauthorized` 条数会明显下降（预期，需交代值班组）。

### 2026-11-24 15:04:07 — 告警去重 P1：无位置键去掉台号 + TTL 拉到 6 小时

`event_dedupe` 抽出 `_terms()` 统一「有无位置」判据；无位置键台号段固定 `0`
（原来填本轮轮询那台，同一件事在平均 15.8 台上各报一次），TTL 新档
`TTL_UNLOCATED_SEC=21600`，有位置键仍 3600（与 `alert_digest` 联动的那条不变）。
`filter_events` 的 `ttl_sec` 改 `None` 默认（按每键自己的档），显式传值仍全覆盖。
影响面：仅 worker 侧采集路径，需重启 `netpulse-worker`；预计无位置行 125321→~1.5 千/24h。
计划与回退脚本见 `test/2026-11-24-events-page-plan/`，V7 §27.4 三处已回写。

### 2026-11-24 11:12:40 — 告警页默认只看可定位告警 + 「未定位」单列一档

`page_events` 加 `located` 过滤（`switch_id` 非空/为空/不过滤），端点 `located=1|0`。
现场近 24h 131527 行里 96% 是 `uplink_only`（MAC 只在本机非终端口可见，物理上没有接入
端口），26:1 把能处置的告警整页挤掉。界面默认 `located=1`、加「含未能定位」开关，
`uplink_only` / `multi_port_same_switch` 类型与详情翻中文、位置列印「仅上联可见」而非「—」。
真库实测默认档 4870 条（每条带交换机名与端口）、未定位档 127070 条。

### 2026-11-24 10:05:12 — 告警页空态分清「真没告警」与「缺数据」

- `never_collected` 时页内提示「列表为空只表示没有数据来源」（框架层 `.stale-banner` 只判 stale，没覆盖这个态）；stale 时**不另画横幅**（顶部红条每页都在），只把空态换成「采集已停摆（见顶部提示）——空列表不等于没有事件」。
- 不新增拉取逻辑：`refresh()` 每次切页已先 `loadFreshness()`。来源：V7 §26.8、`test/2026-11-24-events-page-plan/render.mjs`。

### 2026-11-24 10:02:40 — 告警页交换机/IP 列 + 20 种类型中文

- 新增交换机列（名 + 管理 IP；无名退回 `#id`，排序走 `switch_id`）与 IP 列（无值显示「—」，不参与排序）；`detail` 列补 `show-overflow-tooltip`。
- 类型中文 8→20 种（补 `enforce_*` 5 种、`isolate_*` 8 种），筛选下拉按「判定 / 投递 / 隔离看护」分组；级别与端口角色一并翻中文（此前 `warning` / `user` 裸值）。`enforce_skipped` 不写死原因，统一「原因见详情」。
- 来源：`test/2026-11-24-events-page-plan/render.mjs`（22 项 jsdom 验收）、V7 §8.7。

### 2026-11-24 09:58:15 — `offline` 事件带最后已知位置

- `detection_events` 的 `offline` 行此前只写 `mac`，同一循环写 `device_location_history` 却有位置。现在两处写入点（`persist_round` / `persist_switch`）都带 `switch_id` / `port_ifindex` / `port_name`，取值与 `DeviceLocationHistory` 同一组表达式。
- 语义是「最后已知位置」：台账被 `unlocated` 清空后如实 NULL、不猜上一台；历史行不回填。逐设备版 `persist_switch` 是唯一生产路径（`persist_round` 已无生产调用），**生效必须重启 `netpulse-worker`**。
- 来源：`backend/tests/test_offline_event_location.py`、V7 §27.4。

### 2026-11-24 09:54:03 — 告警行序列化补齐 6 个键

- `/api/v1/events` 的 items 从 10 键扩到 16 键：服务层直取 `ip_address` / `ip_source` / `source_channel` / `handled`，端点层用现成的 `switch_brief_map` 补 `switch_name` / `switch_ip`（与 trap 端点同构）。这四列一直入表却不出接口，`switch_id` 给了 id 却不给名字。
- 只加键不删键；派生列不进排序白名单（`sort=switch_name` 仍 400）；查不到设备时派生键为 None 且**行不消失**。
- 来源：`backend/tests/test_list_paging.py`（`EventSerializationTests`）、`test/2026-11-24-events-page-plan/verify_events_api.py`（真走 ASGI）、V7 §8.7。

### 2026-11-23 18:48:13 — 列表页统一形态 + 服务端分页

- 所有主列表页对齐台账页：上方查询工具条、表头两态排序（对过滤后全集生效再切页）、分页默认 20 / 页长 20·50·100·200·500、行内操作列 `fixed="right"`；白名单与台账页长上限由 200 扩到 500；设备状态页默认 15→20（撤销 2026-10-30「用户指定 15」，V7 §26.3 已回写）。
- 终端台账 / 告警 / 审计 / trap / 阻断记录 / 配置备份改服务端分页：`/devices`、`/events` 响应改 `{items,total}`（原裸数组、写死 200 截断），`/audit-logs` 钳位 200→500（`services.AUDIT_MAX_LIMIT` 与 `httpapi` 两处同改），`/block-records` 补 `total`、`/config-backups` 补分页（原默认 50 静默截断），都加白名单排序参数（非法列 400）；前端缺 `items`/`total` 整块不画。
- **告警页加时间窗（默认最近 24 小时）**：`detection_events` 现场 847 万行且无保留期，全表 `COUNT` 实测 9.7~10.2 秒（直接计数与子查询一样慢），带 24h `since` 后 0.63 秒；「全部时间」显式标「较慢」。
- 来源：`test/2026-11-23-list-paging/verify_endpoints.py`（真走 ASGI 栈）、`backend/tests/test_list_paging.py`、V7 §8.7 / §8.8 / §26.3。

### 2026-11-23 14:52:25 — 去掉台账页的页面级竖向滚动条

- 根因不在列表：左侧菜单在矮屏上比视口高，`.shell` 只有 `min-height:100vh` 被内容撑到 969px，右侧台账跟着变高。桌面端改 `height:100vh; overflow:hidden`，菜单与主区各自滚动；菜单滚动条做窄/半透明。
- 窄屏（≤960px）不受影响，仍按页面自然滚动；`ledgerTableHeight` 按 `innerHeight` 计算的前提不变。V7 §8.7 已回写。
- 实测 1920×1080、1366×768、1280×720：页面级滚动 0；台账表格与分页仍正好占满一屏；390×844 手机宽度行为不变。

### 2026-11-23 14:19:27 — 系统能力开关查询页

- 新增 `GET /api/v1/system/switches`（挂 `protected`）与「系统 → 能力开关」页：19 项开关的 `raw / 生效 / 默认 / 联动 / 改动后重启哪些 unit`。清单是显式白名单，凭据类环境变量不进入响应。
- 生效值由服务端算：`TRAP_TRIGGERED_PROBE` 未配置时显示「开（跟随 ENFORCE_MODE=apply）」；`P`/`W` 只在 `source=stored` 时把值当配置原文，回落不当「已确认」。
- `system_switches.py` + `test_system_switches.py` 6 例（跟随语义、显式覆盖、回落值、未知 ENFORCE_MODE、哨兵不泄漏）。V7 §8.3/§8.9、AGENTS 同步。

### 2026-11-23 12:56:06 — 批次 2：审计筛选分页、阻断记录来源列、操作时间线

- `GET /audit-logs` 增服务端筛选（`actor_kind` 按 `username` 前缀判人/系统/CLI/客户端、`action`、`target_type`、UTC 时间窗）与分页，返回 `{items,total}`；非法值 400，不再「先截 200 再说」。
- `GET /block-records` 增 `operator_kind` 过滤与 `operator_kind/operator_source/trigger/related{snapshot_id,audit_id}`；触发者从该记录**最新一条**审计批量反查，审计已清时是 `null`（不知道），不写成「没有触发者」。
- 新增 `GET /api/v1/timeline`（挂 `protected`）：`switch_id` 必填，倒序聚合 `block`/`audit`/`event` 三类来源；审计无 `switch_id` 列，经记录 `target_id IN` 关联，policy 审计不进。迁移 `029` 加 `detection_events(switch_id, created_at)` 索引（唯一 DDL）。
- 前端：审计页筛选+分页（缺 `total` 整块不画）、阻断页来源/关联列与主体筛选、台账行「时间线」抽屉。`tests/test_timeline.py` 13 例；真发请求 + 浏览器实测通过；全量回归 1784 例 0 失败。V7 §8.3/§8.8、AGENTS 同步。

### 2026-11-23 12:02:06 — 批次 1：自动阻断入审计 + 审计保留 180 天

- 新增 `audit_actions.py`：自动下发成功写 `block.apply`、失败写 `block.apply_failed`（`username=system:enforce`，detail 带 `request_id/trigger/operator_source/block_record_id/commands/snapshot_id/result`）；判定与前置拒绝仍只进 `detection_events`。
- **审计写入包 SAVEPOINT**（`begin_nested` 在 `add` 之前）：与 `block_records` 同事务，裸 try/except 挡不住 flush 失败，会把阻断记录一起回滚成「端口被关、库无记录」。
- `block_records.operator` 新行统一 `system:enforce`（C1），触发者进审计的 `operator_source`；历史 12 条不回改。`decision_payload`/`EnforceContext` 增 `request_id`/`trigger`（celery 路径不丢轮次归属）。
- 自动恢复/升级补 `request_id`/`trigger`/`operator_source`；新增失败审计 `isolate.auto_restore_failed` / `isolate.auto_shutdown_failed`。
- `status_maintenance` 增 `audit_purge`（180 天；0 行也写 `task_runs`，失败不抛父任务）。V7 §8.8、AGENTS 同步；后端 1771 用例 0 失败。

### 2026-11-20 19:51:40 — Trap 加速改为跟随准入，并修「绕开抑制」的探测请求

- `trap_probe.enabled()` 改为**未配 `TRAP_TRIGGERED_PROBE` 时跟随 `ENFORCE_MODE`**（`dry_run`/`apply` 开、`off` 关）；显式 `=0` 仍可单独关，`=1` 在 `off` 下强制开。用户要求「对交换机开准入就联动打开」。
- **修一处静默绕开**：探测请求原先写在 `_record_event`、对所有结局都写，导致 `suppressed_uplink` / `suppressed_recent_collect` / `suppressed_debounce` 也会触发补采（违反 V7 §3.3 第 1–3 条）。现只对 accepted 的链路事件写（`trap_listener.py`），并补 uplink / recent-collect 两条反向用例。
- `.27` 真机验证：trap 380/381 落库后，投一条请求 10 秒内跑出 `probe=true / probe_reason=trap`，`poll_seq` 与 `last_collect_time` 均未变。V7 §3.3 / §30.31、AGENTS 与 `scripts/systemd/netpulse.env` 同步。
- 变更需同时重启 `netpulse-trap-listener` 与 `netpulse-worker`（`ENFORCE_MODE` 也在这两个进程的 env 里）。

### 2026-11-20 11:57:13 — `.27` 454 打开白名单自动恢复，实测按授权 VLAN 321 复原

- 454 `auto_restore` 打开（`escalate_after` 仍不开）；`a8:4a:63:0f:d5:1a` 白名单 `authorized_vlan=321` 后，11:45:36 先记 `auto_restore_off`，11:50:56 按 `whitelist_only` 下发 `port default vlan 321`、读回一致、链路 up，记录 555 标 `released`、看护转 `restored`。
- 同时把 454 的 `scope_key` 补回 `switch:3172`（此前为空，唯一约束处于失效状态）。
- 结论回写 V7 §30.34 ③（含「插拔网线不触发、DB PVID 按档位采样滞后」）。后端无代码改动。

### 2026-11-20 11:19:46 — `.27` 隔离动作入册（8→9），准入改走 isolate_vlan 3500

- `.27` 的 `GE0/0/2` 按 C3-1～C3-10 跑完 `port default vlan 3500`：读回 3500 / `ifOper=1` / 无 `shutdown`，改回 321 后整机哈希逐字节回基线 `bf9f1e72…`，**未 save**；证据 `test/2026-10-21-firmware-whitelist/`（8 条→9 条）。
- `checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` 由 8 条增到 9 条（加入 `V200R024C00SPC500`）。这打破了「两份清单互不相同」，因为 `.27` 的 `port default vlan` 现在有实测证据，不是抄 024 的包能力。
- **显式例外**：该口 `mac_count=1`（插着测试笔记本）。`.27` 是纯测试机且用户授权断网，才允许这条例外；生产仍必须 `mac_count=0`。
- `.27` 454 策略改 `isolate_vlan(3500)` 并临时 `ENFORCE_MODE=apply`：未授权 MAC `24:97:ed:1b:d3:29` 落 555 记录、设备 PVID 3500 且链路 up；`GE0/0/1` 白名单设备仍 321、无记录。V7 §30.34。

### 2026-11-20 10:15:06 — `.27` 隔离 VLAN 下发包入册（R024），能力页变为可下发

- `.27`（`V200R024C00SPC500`）跑通本包命令形态：`vlan batch 3500` → 读回存在且 Ports 列为空 → `undo` → 哈希逐字节回基线 `a8550edc…`，启动配置无 3500、**未 save、未碰端口**；证据 `test/2026-11-20-isolate-vlan-27/`。
- `config_pack.ISOLATE_VLAN_TESTED_FIRMWARES` 加入 R024；`isolate_pushable` 1→2，能力页 `.27` 行显示「无 VLAN 3500 / 可下发」，产品 dry-run 返回 `planned: vlan batch 3500`（未执行）。
- **两份清单仍不同**：`ISOLATE_VLAN_CONFIRMED_FIRMWARES`（端口 `port default vlan` 动作）仍是 8 条、不含 R024；`.27` 的准入动作目前仍只能用 `shutdown`。（**11:19:46 已被取代**：`.27` 动作证据补齐后该清单增至 9 条，见上一条。）
- 后端 1759 用例 0 失败；V7 §30.29⑥、AGENTS 与 `NOTES.md` 同步。

### 2026-11-20 09:14:04 — P2/P3/P5 真机闭环 + 修旧 token 栅栏与升级快照两处静默缺陷

- `.26` 首次 apply `isolate-vlan`（VLAN 3500，readback ok、未 save）；周期轮走通「隔离 → 白名单自动恢复 → 3 次扫描升级 shutdown → 人工恢复」，`ENFORCE_MODE` 测完已回 `off`，证据 `test/2026-11-20-p5-escalation-26/`。
- **栅栏缺陷**：11-05 token 改格式未处理存量，旧的 32 位十六进制恒大于新 token，**73/77 台 15 天 `applied=false`**（台账 / `poll_seq` / `last_collect_time` 冻结，检测仍出事件）；栅栏按长度放行旧值一次，上线 15 分钟 76/77 追平、0 死锁（V7 §2.5.2 / §30.33②）。
- **升级换快照缺陷**：升级后 `snapshot_id` 指向隔离态（PVID 3500），端口恢复后解除仍 `config_differs`；改为保留隔离前快照并补断言（§30.33③）。
- 部署：`netpulse-ops-worker` 旧模块缓存导致 `ImportError`、票据永久 `applying`；**六个 unit 都要重启**，卡票按同一 `ticket_id + digest` 重投（§30.33④）。
- 后端 1759 用例 0 失败；V7 §2.5.2/§5.2.2/§30.32/§30.33、AGENTS 与两份 NOTES 同步；未覆盖「升级失败保持隔离」与多 MAC 转人工真机。

### 2026-11-19 19:51:28 — 二次复核 P5：锁忙仍下发、护栏缺口与探测轮 held

- **拿不到 per-host 锁时一条命令都不发**：初版把记录标 `skipped` 却仍走执行循环，等于绕开跨进程锁；现在 `allowed` 集合把未入选记录挡在执行段外（`test_host_lock_busy_never_touches_the_device`）。
- 恢复/升级补 `role='user'` + access 口护栏（不满足转 `manual_wait`）；白名单 MAC 抖动时同样不恢复；trap 探测轮按 `manual_wait_ports` 把口交给 `plan_round` 记 held，避免人工 `undo shutdown` 后又被探测关回去。
- 人工解除（含升级成 shutdown 的记录）清看护 `restored`，`reset` 对 shutdown 记录返回 409；策略开关严格布尔（`"false"` 不再当开）、VLAN 空读判 `vlan_unreadable` 不下发、`watch.mac_count` 保留 NULL。
- 后端 1758 用例 0 失败；前端 OK 17 / SKIP 7 / FAIL 0（SKIP 不算通过）；`dedup_check.py` PASS。V7 §5.2.2/§30.32⑨ 与两份 NOTES、AGENTS 同步；**自动升级 shutdown 仍未上真机**。

### 2026-11-19 18:53:58 — 复核 P5：六处判定/接线纠正 + 计划文档收口

- **求值改到结算之后**（`assemble_round(isolate_fn=…)`）：初版在取数前算，`suspect_cascade` 与 `mac_flap` 用的是上一轮/旧快照数据，与计划接线顺序不符。补 `mac_flap` 守卫（抖动轮不升级、计数照 +1）与单台单轮升级配额（`skipped_quota`）。
- **看护行改按端口复用**：初版按 `block_record_id` 查，同口旧记录释放后再隔离会 INSERT 同端口 → 撞 `uq_isolate_watch_port`，整个 poll 事务回滚。现重绑旧行并清零（用例 `test_watch_row_rebinds_when_new_record_on_same_port`）。
- **`manual_wait` 先于动作过滤**：升级后记录已是 `shutdown`，先按动作过滤会漏掉抑制承诺——人工 `undo shutdown` 后下一轮会被普通策略再次关掉。策略停用也一并关闭 `auto_restore/escalate_after`。
- **计划 D3 两处判据纠正**：恢复**不校验「无 SVI」与「未被 trunk 承载」**（那是隔离预检；业务 VLAN 有网关/被上联承载是常态，照抄会让自动恢复永不生效）。只保留「VLAN 存在 + 端口仍 access/无 voice VLAN」；**恢复目标只有白名单 `authorized_vlan`**，不提供界面手填 VLAN 立即恢复。
- 附带：`watch` 块补 `mac_count`（上一轮采集值）；`reset` 对已升级 shutdown 记录返回 `409 port_shutdown_manual`；释放时清 `manual_wait`；审计 `detail` 改 JSON；准入摘要补 `isolate_applied`。后端 1750 用例全过；V7 §5.2.2/§27.7/§30.32 与计划文档同步。

### 2026-11-19 18:16:10 — P5 隔离口看护与准入摘要（自动动作默认关，升级 shutdown 未上真机）

- 新增 `isolate_watch`（一端口一行，`026`）、策略 `auto_restore / escalate_after`（`027`）、通道 `kinds`（`028`）。判定按端口聚合：**有未授权就不恢复；多 MAC 或 `suspect_cascade` 一律转人工**；只剩白名单且开关打开才 `port default vlan <authorized_vlan>`；连续成功扫描达阈值且固件在 `SHUTDOWN_TESTED_FIRMWARES` 才升级 shutdown，失败保持隔离、不降级。
- 计数只在 `persist_switch` 幂等栅栏通过后推进（`commit_scans`），同 token 不重复、trap 探测不算扫描、无 MAC 清零；阶段 2 动作先于普通阻断，占用端口在 `plan_round` 记 `held_by_isolate_watch`，同一轮不会既恢复又重投。
- **恢复目标只判 VLAN 存在**：`vlan_has_gateway / vlan_carried_by_trunk` 是隔离预检的判据，用在恢复上会把「有网关、被 trunk 承载」的正常业务 VLAN 全拒掉（真机前发现并移除，回归用例钉住）。
- `.26` 真机：`isolate_watch._restore` 返回 `success/restored`、`released=True`、PVID 回 321、链路 up，删 VLAN 后 running-config 哈希 `d7d03621…` 回基线、未 save（`test/2026-11-19-p5-watch-26/`）。**自动升级 shutdown 未上真机**，仅离线用例覆盖。
- 阻断记录接口多 `watch` 块与「复位看护」端点（`POST /block-records/{id}/watch/reset`，挂 `protected`）；准入摘要 `run_admission` 按事件 id 去重、独立写 `admission_digest` 行，通道默认不订阅。后端 1740 用例全过；V7 §5.2.2/§7.4.1/§27.10/§30.32。

### 2026-11-19 17:30:52 — P4 trap 按台即时探测（默认关，物理插拔待验）

- accepted 的 `link_up/link_down` 写 `netpulse:collect:trap_probe`（ZSET，30 秒过期、同台 10 秒合并）；Redis 不可用时不写请求。派发器先 `claim_probe`（只避让 inflight、不读写 due）再用剩余 `W − inflight` 派周期轮，新任务 `netpulse.trap_probe`。
- `poll_switch(probe=True)` 取数/结算/台账/事件/阻断照常，但**不推进 `poll_seq`、不刷新 `last_collect_time`、不写状态与可用性样本、不跑旁路/负载列**；任务结束只 `abort()` 绝不 `finish()`。`task_runs.message` 带 `probe=True/probe_reason=trap` 供 P5 排除。
- 隔离口豁免 60 秒 recent-collect：Redis SET `netpulse:isolate:ports`，隔离成功写入、PVID 离开目标或释放后移除；**只豁免这一条**，自激/上联/去抖/队列上限不变。开关 `TRAP_TRIGGERED_PROBE=0` 已写进 `scripts/systemd/netpulse.env`。
- 后端 1702 用例 0 失败；真实 Redis 验过 `claim_probe → abort` 前后 `due` 不变、listener 产物进 ZSET。**物理拔插未做**：`.26` 只有测试箱口与上联口是 up，需现场拔插一次（V7 §30.31）。

### 2026-11-19 16:56:20 — P3 隔离动作恢复：策略入口、实时 PVID、三态效果与 .26 真机执行

- `isolate_vlan` 从退场恢复为第三个动作（`BLOCK_ACTIONS`），策略接口接受目标 VLAN（缺省 3500），**任何失败都不降级 `shutdown`**；8 条隔离白名单从 8 份 `c3_*.txt` 重建并通过 `check_isolate_evidence.py`（不含 `.27` R024）。
- 迁移 `024_switch_port_pvid.sql` / `025_block_record_isolate.sql`：采集按 `dot1qPvid` + `dot1dBasePortIfIndex` 写实时 PVID，带未释放隔离记录的台强制每轮 T4；`block_effect` 三态（True/False/None），`None` 只公告一次。
- 执行器全程实读预检（VLAN 存在 / 无 SVI / Ports 列无 `TG:`）、下发 `port default vlan`、回显 + PVID 读回 + 链路 up 才成功；解除草稿按白名单 `authorized_vlan`，仍不自动恢复。**修一个真机抓到的假拒绝**：`display vlan` 表头图例自带 `TG:`，扫全文会把每个 VLAN 判成被 trunk 承载（`enforce_exec.py`，用例 `test_vlan_carried_ignores_header_legend`）。
- `.26` 用产品执行器跑通隔离：`success / tested_isolate`，SNMP PVID 读回 3500、PHY up，恢复后 running-config 哈希 `d7d03621…` 回基线，未 save；证据 `test/2026-11-19-p3-isolate-26/`。浏览器已验策略页 isolate 选项与目标 VLAN、阻断记录「原 VLAN / 隔离 VLAN」列。
- 后端 1682 用例 0 失败；V7 更新 §5.2/§5.5/§5.6.2/§7.4/§15.9.2/§30.30。`ENFORCE_MODE=off` 未改——动作可用不等于自动下发。

### 2026-11-19 15:25:04 — P2 隔离 VLAN 五态判据、当场核对与 isolate-vlan 下发包

- 能力页第五列「隔离 VLAN（3500）」：离线五态 `ok/partial/none/no_backup/unknown`（`isolate_vlan.py`，读最新备份的 `vlan batch` / `Vlanif` / trunk-hybrid 承载）；`partial` 不可下发，`pushable` 只在 `none` 且固件在 `isolate-vlan` 白名单时为真。真库 77 台全 `none`，`isolate_pushable=1`（`.26`）。
- 当场核对端点 `POST /api/v1/switches/{id}/isolate-vlan:check`：**由 SNMP 定点 GET 改为 SSH 只读 `display vlan <vid>`**——`.26`（`V200R010C00SPC600`）实测 Q-BRIDGE 静态/current 表对不存在的 3500/3999 也返回 `present`（rowStatus=1、egress 与 VLAN 1 相同），只有越界索引才 `noSuchInstance`，CLI 才有判别力；证据 `test/2026-11-19-isolate-vlan-26/evidence/vlan_oid_probe.json`。仅 `does not exist` 判 `absent`，其余一律 `unknown`。
- 新指令包 `isolate-vlan`：只发 `vlan batch <id>`、默认不 save、不碰端口/trunk；`needs_user / needs_target_address / needs_trap_facts` 均假，`config_push` 不再为它读 trap all 与 engineID。白名单暂只有 `V200R010C00SPC600`。`.26` dry-run 真跑通过（计划 `vlan batch 3500`）；**未对任何设备 apply，VLAN 3500 不存在**。复核 `/etc/netpulse.env` 现为 `CONFIG_PUSH_ENABLED=1`（P1 条目里「未开」不再成立，本轮仍以只读预演为限）。
- 前端：五态筛选与「隔离可下发」汇总、抽屉当场核对、下发对话框隐藏地址/securityname/风险确认；修 `switch_id`/`id` 未归一导致的 `400 switch_ids`。测试 `tests/test_isolate_vlan.py` 24 条；三处「指令包注册表只有两个包」的 ratchet 同步为三个包。`scripts/run-regression.sh all` → **OK 18 / SKIP 7 / FAIL 0**（后端 1666 用例 0 失败）；浏览器已验当场核对（3500 absent）与 dry-run（计划 `vlan batch 3500`）。
- V7 §5.5 补 2026-11-19 更正（SNMP 不能证明 VLAN 存在）、新增 §30.29；动作能力仍退场，P3 才做端口划入与运行时 PVID。

### 2026-11-19 14:11:01 — P1 白名单授权 VLAN 落地

- `sql/dm8/023_whitelist_vlan.sql` + `models.Whitelist`：四列可空；人工/API 只写整数 1–4094 或 `null`，`vlan_source` 与两个时间戳是系统字段（请求体出现即 400）；外部创建指纹含 VLAN（同票换 VLAN 409）。迁移已在开发库执行。
- 列表加 `authorized_vlan` 与当前位置 VLAN 四判据（`current_vlan_known/stale`，取 `switches.last_backup_time`，超 7 天标“证据超龄”）；前端加列、编辑项与只读初始化预演（`GET /api/v1/whitelists/vlan-init/preview`）。
- 初始化命令 `python -m netpulse.whitelist_vlan`（默认 dry-run；`--refresh-observed` 才刷非 manual；manual 永不覆盖）。2026-11-19 只读预演：912 条 → 685 可写（备份均已 8 天，全部 `observed_stale`）/ 217 无位置 / 1 VLAN 未知 / 9 非终端；**未执行 `--confirm`，未写授权值**。
- 判定路径零变化：`effective_authorized_macs` 仍只看 MAC。测试 `tests/test_whitelist_vlan.py` 13 条通过；全量回归 OK 18 / SKIP 7 / FAIL 0（后端 1642）；路由扫描无未解析全局名。V7 §5.3.2 / §7.4 / §8.3 / §8.7 已回写。

### 2026-11-19 13:31:23 — 隔离 VLAN 改造计划复核修订（6 个阻塞项收口）

- 改 `test/2026-11-19-plan/`：隔离 `block_effect` 改用实时 `pvid`（新增 `switch_ports.pvid`/`pvid_observed_at`）；trap 探测新增 `claim_probe`、不走 `schedule.finish`；P5 改按端口聚合；升级 shutdown 保留 `original_vlan` 与 `isolate_vlan_id`；`config_push` 为 VLAN 包解耦 address/user/trap 前置；P3 先重建 8 条固件证据。
- 同步收口 P1 观测时效/角色谓词/外部幂等指纹、P2 `unknown` 态与 `partial` 不可下发、P3 `policies.py` 与解除草稿、P4 60 秒抑制、P5 `manual_wait` 抑制与 `alert_channels.kinds`。
- 明确边界：shutdown 口无 link trap/FDB，阶段 2 自动恢复只对隔离 VLAN 口成立；P5 自动动作默认关。
- **未改产品代码、数据库或设备配置**；当前仍 `ENFORCE_MODE=off`、`isolate_vlan` 退场、`CONFIG_PUSH_ENABLED` 未开。回归：`scripts/run-regression.sh all` → OK 18 / SKIP 7 / FAIL 0，后端 1629 用例 0 失败；`dedup_check.py` PASS。P3 证据闸门仍为红：`results.json` 3/8，开工前必须先重建。

### 2026-11-19 12:38:02 — 白名单 VLAN + 隔离 VLAN 改造计划拍板（D1–D10，待实施）

- 计划落盘 `test/2026-11-19-plan/`：P1 白名单 `authorized_vlan` 初始化（静态属性、离线标 `observed_stale`、NULL 不猜 1）；P2 能力页加隔离 VLAN 检查与下发（默认不 save）；P3 恢复 `isolate_vlan`（策略级 VLAN，默认 3500，本机共享）；P4 trap 按台即时探测；P5 白名单恢复 / 3 次成功周期轮后 shutdown 状态机。
- 关键约束：`authorized_vlan` 无效时**保持隔离并告警、不回退原 VLAN**；trap 探测**不计入** 3 次扫描；自动恢复/自动升级默认关、`ENFORCE_MODE=apply` 才写设备；多 MAC/`suspect_cascade` 口不自动 shutdown。
- **未改产品代码、数据库或设备配置**，当前仍 `ENFORCE_MODE=off`、`isolate_vlan` 退场、`CONFIG_PUSH_ENABLED` 未开；各阶段完成后按计划回写 V7 并另记条目。

### 2026-11-19 11:22:29 — 隔离 VLAN 在 .26 完成最小验证（产品动作仍未恢复）

- 在 `.26`（`V200R010C00SPC600`）`GE0/0/9` 新建本机 VLAN 3500（无 SVI、不在任何 trunk/hybrid 放行集合），`port default vlan 3500` 后 **ifAdmin/ifOper 均为 1**，私有 FDB 在 **VLAN 3500** 仍看到原 MAC；物理拔插产生 `trap_events` 215/216 两条 `link_down`/`link_up` 均 `accepted`；`undo` 后 running-config 哈希逐字节回基线，全程未 `save`。
- 结论：隔离口的链路事件不会消失，可作阶段 2「被阻断端口仍能看见接入设备」的形态；**不改变 `isolate_vlan` 的退场状态**（策略接口仍 `400`、执行器仍 `action_disabled`），恢复仍按 V7 §5.2 三条前置。
- 证据：`test/2026-11-19-isolate-vlan-26/`；V7 §5.6 已补同款验证框。

### 2026-11-19 09:43:00 — CHANGELOG 按月分卷：主文件 1.3 MB → 470 KB

- 主文件只留当月（`## 2026-11`），2026-10 及更早的 3775 行迁到 `docs/changelog/2026-10.md`；顺带修掉错位的 `## [未发布]`——11-09~11-11 的 90 条原本写在它**上面**，按 Keep a Changelog 读会得出「最新改动不在未发布区」的误判。
- 校验口径：切点落在 2026-11-02 与 2026-10-30 之间的列表项边界；**521 个日期记录点、6473 行正文零丢失、顺序一致**（用 `git show HEAD:CHANGELOG.md` 对拍得出，不是人工数）。
- 规则已同步进 `AGENTS.md`「变更日志维护」：按月分卷（每月 1 日迁上月，索引表加一行）+ 新条目 ≤5 行（结论 + 影响面 + 指向 commit/`test/`/V7）。本条即示范。

### 2026-11-11 14:13:07 — 修 1l 引入的首页白屏：限长中间件截断了静态资源响应体

- **事故**：1l 上线后（api 14:06 之前的进程）打开首页白屏。实测 `/app.js`、`/app.css`、
  `/vendor/*` 全部返回 **`HTTP 200` + `Content-Length` 正确 + 实际 body 0 字节**
  （curl exit 18），api 日志刷 `h11._util.LocalProtocolError: Too little data for
  declared Content-Length`。`index.html` 本身正常（224KB），只有静态资源坏。
- **根因**：`BodySizeLimitMiddleware` 把请求体读进内存后重放，**重放队列耗尽时自造
  `{"type": "http.disconnect"}`**。Starlette 的 `FileResponse` 是「一边发 body、一边
  并发 `listen_for_disconnect(receive)`」，一收到 disconnect 就
  `task_group.cancel_scope.cancel()` —— 正在发送的 body 被取消，于是「200 + 长度对 +
  0 字节」。首页 HTML 走普通 `Response`（不监听 disconnect），所以没受影响，掩盖了范围。
- **为什么全量回归没抓住**：`test_static_cache_policy_survived_the_middleware_move`
  写的是**空文件**（`write_text("")`）且**只断言响应头**，从不看 body 长度。空文件的
  期望 body 本来也是 0 字节，所以「被截断」与「正常」不可区分，全绿上线。
- **修复**（`httpapi.BodySizeLimitMiddleware`）：
  1. **无 body 的请求（GET/HEAD 静态资源占绝大多数）原样透传 `receive`** —— 只把探到的
     第一条消息塞回队首，其余一律走原始 `receive`，完全不参与重放；
  2. **重放队列耗尽后交回原始 `receive`**（`return await receive()`），不再自造
     disconnect；原始 `receive` 在 body 结束后会阻塞到对端真正断开，正是 `FileResponse`
     需要的语义。
- **回归加固**（3 条，均为「对旧代码必红」）：
  - `test_static_file_body_is_not_truncated_by_body_limit_middleware`：文件写**非空**
    内容，断言 `200` + `content-length` 等于实际字节数 + **body 逐字节相同**；
  - `test_get_without_body_never_fabricates_disconnect`：直接钉住中间件语义——GET 无
    body 时下游第二次 `receive` 必须**阻塞**（用 `wait_for` 超时判定），不得凭空返回 disconnect；
  - `test_post_body_is_replayed_then_falls_back_to_original_receive`：有 body 时分块
    原样重放、耗尽后拿到的是**原始** disconnect。
  - `tests/asgi_support.call` 新增 `hold_disconnect` 参数：模拟真实 uvicorn「body 读完
    后阻塞到对端断开」，否则桩会立即给 disconnect，测不出这条语义。
- **验证**：`app.js` 268729 / `app.css` 29757 / `vue.global.prod.js` 168331 /
  `element-plus.full.min.js` 1057566 / `index.html` 224347 —— 全部与磁盘文件字节数一致；
  新进程启动后 `Too little data` **0 条**（旧进程 13:57~14:05 累计 60+ 条，正是白屏时段）；
  1l 的 413 判据仍成立（无 `Content-Length` 的 chunked 4MB → `413 body_too_large`）。
- **回归**：后端 **1629 OK / 0 skip / 0 failures / 0 errors**（1626 + 新增 3 条）；
  前端 **17 OK / 7 SKIP / 0 FAIL**。
- **部署**：需重启 `netpulse-api`。**踩到一个运维坑**：该 unit 的
  `ExecStartPre=netpulse-wait-tcp.sh 90 127.0.0.1:5236` 让 stop→start 超过 systemctl
  的 dbus 等待，`systemctl restart` 直接报 `Failed to restart: Method call timed out`，
  **而进程根本没换**（`ActiveEnterTimestamp` 不变、静态资源仍 0 字节）。改用
  `systemctl restart --no-block netpulse-api` 提交后轮询 `ActiveEnterTimestamp` 才成功
  （14:06:02 换新进程）。**今后重启 api 一律带 `--no-block` + 轮询时间戳确认**。
- 仅 api 受影响，`worker` / `beat` / `ops-worker` 无需重启（中间件只在 api 进程里）。

### 2026-11-11 12:57:24 — 批次 1 全部 12 项落地：纯代码离线修复 + 全量回归（A6/B1/B2/B3/D1~D5/E5②/C2/C3）

- **为什么**：执行《待审核问题修改计划 2026-11-11》批次 1，把 12 项「有把握、纯代码、
  可离线回归」的修复一次性落地。全程不连真机、不改设备、不写 `/etc`。
- **1a A6 低影响四连**：① `enforce_exec` 读回判定加幂等豁免——`before.admin_shutdown +
  fb.duplicate`（端口本已 shutdown）不再误判 `readback_unchanged`；② `switch_capability.
  parse_timezone` 返回 dict 补 `seconds` 键；③ `config_pack.get_pack` 返回注解精确化；
  ④ `config_push.fingerprint` 注解同步、`:verify` 的 `pack_label` 改 `pack.id`（前端零消费）。
- **1b B1 传 interval_sec**：`celery_app` 的 `schedule.finish(...)` 显式传
  `interval_sec=max(period, 墙钟差)`，把排队时间计入停摆阈值（防御性，p50 仅 0.019s）。
- **1c B2 not_eligible 补 abort**：`collect_worker` 在 `not_eligible` 分支补
  `schedule.abort(job)`，释放 inflight，避免该设备一直被占着槽。
- **1d B3 :save 并发保护**：`config_push.save_startup_config` 加可注入
  `lock`/`renewer_factory`，进 per-host 锁后才开 SSH；`response_body` 改条件更新
  （`WHERE op_state='applied'`），并发 save 不互相覆盖。
- **1e D1 能力页历史份上限**：`httpapi_protected` 新增 `_HISTORICAL_KEEP=5`，每台只留
  5 份历史备份**正文**（`cause_for`/`peer_reference_for` 判「曾经具备过」要全文，不能只查元数据）。
- **1f D2 删 trap counts**：`trap_event_list` 删去无前端消费的
  `count_by_outcome` 计数（`/trap/stats` 的 counts 保留，有消费）。
- **1g D3 单条凭证直查**：`services` 新增 `get_credential_profile` + `_reference_count`
  （两条 COUNT where 引用列 = pid），`credential_profile` 端点改单条直查，不再全表扫。
- **1h D4 N+1 批量化**：`collect_shell.dispatch_due` / `collect_worker._update_ports` /
  `collect_store.persist_switch` / `enforce_service.drift_announced` / `iprange.expand_ip_range`
  六处改为一次 `IN` 批查建字典，消除 N+1。
- **1i D5 去重复读**：`config_pack.target_present`/`target_conflict` 加可选 `entries` 参数，
  `prerequisites` 解析一次 target-host 复用于三处，不再重复 `display`。
- **1j E5② 前端消费 source**：`app.js` 旧 API 兜底改读 `cap.receive_address_source`，
  删「有值猜 env」，旧后端无字段标「未知（后端版本过旧）」。
- **1k C2 收敛 ALLOWED_SCOPES**：`auth.py` 移除 `block:write`/`ops:trunk-vlan`/
  `policy:write`/`credential:write` 四个无端点 scope（`parse_scopes` 对未知值本就 400）；
  存量 token 不受影响（`require_scope` 只查交集）。
- **1l C3 请求体流式限长**：新增 `BodySizeLimitMiddleware`（纯 ASGI），流式读 body 累计
  到 `MAX_BODY_BYTES`/`MAX_LAYOUT_BODY_BYTES` 越限立即 413 并停读，未超限重放给下游；
  拦住了原来 `Content-Length` 早拒拦不住的 **chunked 无长度大 body**。注册在
  `_security_policy`（BaseHTTPMiddleware）之后、更靠外层。
- **回归**：后端 `regression_runner.py` **1626 OK / 0 skip / 0 errors / 0 failures**
  （基线 1606，+20 条本次新增）；前端 **17 OK / 7 SKIP / 0 FAIL**（与基线一致，7 SKIP
  仍是 4 个过期历史资产 + 2 个要 token + 1 个要第二实例）。`git diff --check` / `compileall` 过。
- **需重启 unit**：改后端 Python 需重启（RUNBOOK §3）——`netpulse-api`（1a/1d/1e/1f/1g/
  1h/1k/1l 涉及的 `httpapi`/`httpapi_protected`/`services`/`auth` 都在 api 进程）；
  `netpulse-worker` 与 `netpulse-ops-worker`（`collect_worker`/`collect_shell`/
  `collect_store`/`enforce_service`/`config_push`/`config_pack`）。前端静态文件即时生效，无需重启。
- **部署验证（2026-11-11 13:52:xx 实测）**：复核发现**只有 api 于 13:43:59 重启**，
  `netpulse-worker`（11-05 17:21 启动）/ `netpulse-beat`（11-05 17:21）/
  `netpulse-ops-worker`（11-10 09:30）仍是旧进程、缓存着旧代码——正是 RUNBOOK §4
  「只重启 api 不会换采集代码，这是『界面新、采集旧』的经典成因」。已按该节补齐：
  `beat` + `ops-worker` 于 **13:50:24** 重启、`worker` 温关机 **38.8 秒**后于 **13:51:17**
  重启（当时 2 台 in-flight 先跑完）。验证：worker 干净启动 `concurrency: 10 (prefork)` →
  `ready.`，重启后 42 条 `poll_switch` 全成功、`collect_dispatch` 返回
  `{'due':5,'claimed':[...],'reaped':[]}`（1h 批量化后的结构）、无 failed/traceback；
  beat 重启后投出 13 次 `collect_dispatch`；ops-worker `concurrency: 1` → `ready.`。
  **api 新代码的功能级铁证**：手工发**无 `Content-Length`** 的 chunked 4MB body 到
  `POST /api/v1/session`，返回 `413 body_too_large` 且带全套安全头——旧代码此路径只有
  `Content-Length` 早拒、无长度头会读满再按非法 JSON 返 400，故 413 只可能来自 1l 的
  `BodySizeLimitMiddleware`。
  - **一处已知噪音非本次引入**：带 `Content-Length` 的超限请求（如 2MB 声明长度）
    会在 h11 侧记一条 `LocalProtocolError: Too little data for declared Content-Length`
    ——「声明了长度却没读完就回 413」是既有行为，旧的早拒分支同样如此；chunked 无长度
    路径日志干净。是否需要 drain 式收尾（会重读超大 body）留待将来单独评估。
  - **`maintenance-worker`（11-07）/ `trap-listener`（11-10）无需重启**：`status_rollup` /
    `alert_digest` / `trap_listener` 均不 import 本次改动的任何模块（已 grep 确认）。


### 2026-11-11 11:54:34 — 批次 0 只读取证：A2/A5/B1 影响面量化（零代码 diff）

- **为什么**：执行《待审核问题修改计划 2026-11-11》批次 0，为 A2/A5/B1/C1 的修法
  先出真库只读数据。新增 3 个只读脚本 + 1 份报告，零代码改动、零 diff、未连真机、
  未写库。
- **0-1 A2 对拍**：77 台最新备份两套 target-host 解析口径**全一致**，其中仅 2 台
  实际下发过 target-host（两套都认、无分歧），75 台两套都不认。「有行缺 securityname」
  的第三种状态**命中 0 台** ⇒ 统一口径翻转影响面 0 台，可安全合入。
- **0-2 B1 量化（方向修正）**：`finish()` 返回的 `gap_sec` 在 `celery_app.py:474`
  **被丢弃、从未落库**，故改按「墙钟差 − poll_length」量化排队开销：500 条全部
  `>0` 但 p50 仅 0.019 秒、最坏 1.915 秒；2000 条 wall_delta 与 poll_length 几乎重合
  （max 42.43s vs 42.41s）⇒ 排队 Q 近乎为 0，`Q+执行>P` 从未触发。B1 定性为**防御性
  修复**，仍按方案 A（传 `interval_sec`）走，不紧急。
- **0-3 A5 查库**：77 台 engine_id 全非空、全单一形态（十六进制十六位大写），含
  `.`/`-`/大小写混合各 **0** 台 ⇒ 可零风险统一到 `trap_usm.normalize_engine_id`，
  仅需适配 `""` vs `None` 返回类型差异。
- **0-4 C1 角色矩阵草案**：三档（viewer/operator/admin）矩阵 + 三点待拍板（档位、
  role 缺省值、落地范围）已写入报告，待用户拍板。
- **产出**：`test/2026-11-11-batch0-evidence/{0-1,0-2,0-3}_*.py + *.json`、
  《NetPulse 批次0 只读取证报告 2026-11-11.md》。

### 2026-11-11 11:28:15 — 复核修改计划：修正 4 处不准确引用（仍纯规划，零代码）

- **为什么**：用户要求复核刚制定的修改计划，发现问题则修复。逐条把计划里引用的
  文件名 / 函数名 / 行号 / 改法回到当前代码核验，发现 4 处与代码实际不符，已修进
  计划文档。
- **A6 第 4 点（实质性）**：原计划照抄清单「`judge_shutdown_feedback` 没接进
  `enforce_exec.execute()`」——复核确认 `execute()` 已通过 `parse_cli_feedback` 识别
  `duplicate`（`already_shutdown_ports`），`judge_shutdown_feedback` 只是它的薄封装、
  只在测试里被调。**真正的问题在 `shutdown_applied(before, after) = (not
  before.admin_shutdown) and after.admin_shutdown`**：端口本已 shutdown 时 `before`
  已是 down ⇒ 恒 False ⇒ 误判 `readback_unchanged`。修法改为「读回判定前识别
  `before.admin_shutdown` + `fb.duplicate` 的幂等场景」，并明确 `execute()` 已有
  `firmware` 参数（与 A3 无关）。
- **A3 方案 a（实质性）**：原计划写「由 `load_target` 从 `Switch.firmware_version`
  传入」——复核确认 `release_service.load_target` 返回 `(record, snapshot)` **不含
  switch**；固件须在 `run_release` 里按 `record.switch_id` 另查后传给
  `decide_release`（调用点 `release_service.py:170`）。
- **D5（实质性）**：原计划写「`read_targets()` 与 `read_config()` 合并」——复核确认
  两者读**不同命令**（`display snmp-agent target-host` vs `display current-configuration`），
  不能合并。真正可收敛的是 `DeviceFacts` 构造里的 `trap all` / engineID 重复读，
  且 dry-run / apply 是两次独立会话，只做各自内部去重、跨会话不合并。
- **C2（1k）**：原计划「同步 `test_app.py` 的端点不存在断言」——复核确认断言的是
  **端点路径**（`assertNotIn("/api/v1/external/ports/unblock")`、
  `"/api/v1/external/ops/trunk-vlan:apply"`），不是 scope 字符串；`policy:write` /
  `credential:write` 无对应断言。已精确化（两个 assertNotIn 仍成立，只订正注释）。
- **本轮零改动**：不连真机、不改代码、不改 `/etc`、不重启服务、不写库；仅修订
  `NetPulse 待审核问题修改计划 2026-11-11.md` 与本 CHANGELOG。

### 2026-11-11 09:49:54 — 按 20 项复核结论制定分批修改计划（纯规划，零代码）

- **为什么**：用户要求按推荐方式为待审核 20 项制定修改计划。以复核报告
  （20 项全部成立 + 三处口径修正）为输入，细化到文件与用例级别。
- **产出**：《NetPulse 待审核问题修改计划 2026-11-11.md》。四批 + 一个专项：
  批次 0 只读取证（A2 对拍 / B1 gap 统计 / A5 查库 / C1 角色矩阵草案，零 diff）；
  批次 1 纯代码离线回归（A6 / B1 / B2 / B3 / D1~D5 / E5② / C2 / C3，每 2~3 项跑一次全量）；
  批次 2 等数据或拍板（A2 / A3 / A4 / A5 / C1 / C4，每项先写「钉旧缺陷」红测）；
  批次 3 一次性退役清理（B4 / E1 先出 diff 预览交确认、E2 / E3 / E4）；
  B5 专项取证（时序单测，证据前不改）。
- **计划里的三处防呆**：B4 退役清单显式标注 `task_runs.record_round` 与
  `status_store.record_round` **同名不同物**，后者生产在用绝不能按函数名搜删；
  A2 统一口径前必须先拿对拍翻转台数；`4.3.5` / §30.12 等文档
  整理与功能改动分开提交。
- **本轮零改动**：不连真机、不改代码、不改 `/etc`、不重启服务。

### 2026-11-11 09:41:28 — 待审核清单 20 项逐条只读复核：全部仍成立，交付复核报告

- **为什么**：用户要求复核《NetPulse 全仓体检与待审核清单 2026-11-10.md》第 3 节
  待审核项的现状——两轮修复（§30.27 / §30.28）之后，清单是否仍与代码一致。
- **结论**：20 项（A2~A6、B1~B5、C1~C4、D1~D5、E1~E4、E5②）**全部仍然成立**，
  无一项被顺带解决；行号级证据见《NetPulse 待审核清单复核报告 2026-11-11.md》。
- **三处口径修正**（不影响成立结论，做退役/修复时要用）：
  ① B4 的 `record_round` 有两个同名函数——`task_runs.record_round`（清单所指，
  测试专用）与 `status_store.record_round`（生产在用，`collect_worker.py:122`），
  退役清单**不能按函数名全局搜删**；② E5② 的 `warning` / `env_conflict` 在设置端点
  那份是被前端消费的（`app.js:4568-4576`），零引用的是能力页响应里的
  `receive_address_*` 四份拷贝；③ E3 的 `requirements.txt` 直接依赖是 **12 个**，
  清单写 13。
- **两条处理意见**（A2 加严、B1 可先量化）：A2 统一解析口径后会翻出
  「有 target-host 行但缺 securityname」的第三种状态，且 `_delivery_warnings`
  会把它压掉，修前必须只读对拍量命中；B1 的 `gap_sec > 0` 在 `task_runs` 里
  已经可见，可先只读统计占比再决定修法。
- **本轮零改动**：不连真机、不改代码、不改 `/etc`、不重启服务、不写库。

### 2026-11-11 09:06:44 — 两处口径拍板落地：跨列事件数 + 按固件撤销（V7 §30.28）

- **为什么**：用户按《全仓体检与待审核清单》里 E5① / A1 的推荐方案要求实施。
  两条都**不需要真机窗口**——A1 的真机三段证据 2026-11-10 已入册（`probe_undo_*`），
  E5① 只动纯逻辑与合成夹具。§30.27 中「E5① 特意没改」的决定在本条撤销。
- **E5① `crossed_mid_walk` 定为事件数**：`snmp_walk.py` 的 `pending_cross`
  在「越列 → 回列」记 1 后复位；一次「越列 → 后面的包里又出现本列的行」记 1，
  **不是包数**。夹具 `cross_mid_then_back` 期望 **5 → 1** 并重写 `why`，新增
  `cross_mid_twice`（两次独立越列期望 2，防实现退化成全局布尔）；
  `test_mid_crossing_is_reported_once` 补显式断言；docstring / AGENTS / V7 §4.3.3
  口径统一。`test_rules.py` 那条断言仍是 1——它只有一个后续包，两种口径都过、
  **钉不住差异**，这正是矛盾长期存在的原因。
- **顺带补上 V7 早有承诺却一直没做的上报**：`collect_columns.py` 与
  `mac_probe.py` 的 blob 带 `crossed_mid_walk`，配 2 条假 walk 契约测试。
  复核确认该指标**生产侧原本零消费**（只 `completed` / `stop_reason` 被读），
  因此改判据不动任何线上判定；真机 A4/A4′ 1540 次 walk 全 0 的历史结论不变。
  `test_fixtures.py` 把 case 数写死成 4 的断言改为「四种基线形态都在 + 每格自带
  预期/why/包序列」，避免以后扩展夹具再被误报成「夹具坏了」。
- **A1 pack-1 撤销骨架按固件分派**：`TRAP_TESTED_FIRMWARES` 的 R024 用长形态、
  `V100R006C05` 用短形态 `undo snmp-agent target-host <IP> securityname <USER>`。
  形态以**固件字典为单一真相源**：`firmware_profiles.py` 登记
  `UNDO_TARGET_HOST_DRAFTS` 两张严格模板 → `UNDO_SHAPE_SHORT/LONG`，
  `undo_target_host_shape()` 整串精确匹配（不解析占位符、不做前缀推断），
  `all_profiles()` 加载时遇未登记形态直接报错；`drafts()` 恒 `executable=False`
  与「形态可引用」不冲突。产品命令出口仍是 `config_pack.undo_commands()`，
  增 `firmware=` 参数并照旧跑 `validate_target()`；`plan()` 传
  `DeviceFacts.firmware`（字段已存在，不需新读设备 / 不改 SSH）。
  **未建档固件给 `[]` 并标 `undo_shape_unknown` + 票内可见警示**，宁缺勿滥。
- **复核新发现的漂移**：① 字典 `command_drafts.undo_target_host` **早已按固件
  分派**、`config_templates` / 能力页给的是对的，只有 pack-1 票据给错的；
  ② 生成脚本 `test/2026-11-07-firmware-probe/build_profiles.py` 只有
  `COMMON_DRAFTS` 长形态，JSON 里的短形态是后补的 —— **按脚本重建会把 A1
  原样带回来**，故补 `UNDO_TARGET_HOST_BY_FIRMWARE` 覆盖并订正该脚本里过期的
  `write_command_policy`（「第二个指令包未注册」）。③ `config_push` 里 undo
  只写票 / 审计、不自动下发，风险是运维照票手工撤销被拒，不是系统写坏设备。
- **ratchet**：`test_config_pack_registry`（R024 长 / 老 VRP 短 / 未建档给空 /
  `plan()` 标记四态）、`test_config_push`（老 VRP 票据短形态）、
  `test_firmware_profiles`（13 个固件形态都登记）、`test_config_templates`
  （模板库与票据**逐固件对拍**，占位符替换后全等，专防两套再漂移）。
  字典 JSON 的 `write_command_policy` 与 `V100R006C05.notes` 同步回写。
- **回归**：`bash scripts/run-regression.sh all` → 后端 **1606 OK / 0 skip / 0 fail**
  （新增 9 条钉子，`online_excluded=151`），前端 **17 OK / 7 SKIP / 0 FAIL**；
  `git diff --check` / `compileall` / 两份 JSON 解析 / 生成脚本 `py_compile` 全过。
  7 个 SKIP 仍是 4 个历史资产 + 2 个要 token + 1 个要第二实例，**不算通过**。
- **本轮没做**：不连真机、不重跑 `probe_undo_*`（已证实的形态也不在干净台重跑）、
  不改设备配置 / `/etc` / DDL、不重启服务、不提升证据等级 ⇒ **后端 Python 改动
  需按 RUNBOOK 重启对应 unit 才生效**。待审核项由 24 项降为 **22 项**，
  当前最高优先是 A2（target-host 两套解析）与 C1（`User.role` 未参与鉴权）。

### 2026-11-11 01:04:34 — 全仓体检：确定性偏差收敛 + 回归入口隔离真库（V7 §30.27）

- **为什么**：用户要「通读整个项目，找出所有出错 / 前后不一致 / 效率低下 / 已不再
  需要的部分，修有把握的并回归，其余交审核」。先拿离线基线（后端 **1581 OK / 0 skip**），
  再分六区只读审查、逐条复核证据。**只修「有确定证据、不需真机、不需写 /etc、
  能离线回归」的**；改判据、改设备命令形态、改权限模型、删整块历史代码的一律不动，
  列进《NetPulse 全仓体检与待审核清单 2026-11-10.md》。
- **判定与数据（4 处）**：`run_enforce()` 的 `already_blocked` 原来记 `failed` 并发
  `enforce_failed` 告警 → 改 `skipped` + `enforce_skipped` 留痕，订正那条「测试名说无
  事件、断言却写 enforce_failed」的用例；`collect_health.DEFAULT_PERIOD_SEC` 的 60
  改为引用 `stores.DEFAULT_COLLECT_PERIOD_SEC`（90），连带订正 `test_round_lease` 的
  断言与 `test_offline_rest` 的 119/121 秒边界（显式固定 P=60，不再吃产品默认值）；
  `status_rollup.run_maintenance()` 在 `SQLAlchemyError` 后回滚并重放本班已成功的
  `task_runs`（原样会让后续两步与父任务 commit 全废）；`backup_batch.select_online()`
  把 paused 提到样本年龄之前，否则「人工停采」这一格恒为 0。
- **输入边界与信息泄漏（6 处）**：`_check_webhook_target()` 补 `socket.inet_aton()`
  二次解析（`127.1` / `2130706433` / `0x7f000001` / `0177.0.0.1` 原来被当域名放行，
  可打本机 Redis）；`alert_channels` 两处不再回显异常原文，只给错误类型名；
  `auth.idem_key()` 非字符串、`wizard_confirm*` 的 `int("abc")`、
  `topology_layout_io` 的 `float("abc")` 由 500 改为 400；`app_settings.state()` 两个
  warning 都保留、`_timestamp()` 改走 `db.iso()` 唯一出口。
- **下发链路纯逻辑（4 处）**：读回配置失败给 `after_sha=None` +
  `readback_config_failed`，前端显示「未知（读回配置失败）」，不再把「不知道」画成
  「指纹 A → A」；`:save` 标 `startup_saved` 前校验票据 `op_state == "applied"`；
  `read_device()` / `_apply_one()` 统一透传 `fp_timeout(firmware)`（慢固件不再出现
  dry-run 判不可达而 verify 能连上）；`config_templates.harvest_from_db()` 复用
  `engine_id.latest_backups()`，不再把全库备份正文读进内存。
- **前端（8 处）**：`go()` + `hashchange` 双 `refresh()` 收敛为一次；能力页两个筛选
  下拉去掉会重拉全库备份的 `@change`；下发弹层重开复位三个 busy ref；`preview()`
  接住异常并登记 `wizard` 中文文案；保存接收地址少一次重复 GET；终端/告警/审计
  200 条静默截断给显式提示；登录页与副本数页过期文案；`after_sha` 空值展示。
- **前后不一致与死代码**：`PACKS`「仍只有 trap-target」的 5 处注释 / JSON / 测试名
  订正为两个包；`Snapshot`「refresh() 周期刷新」改为「只在启动时读一次」；
  `release_service` 引用已删除的 `ISOLATE_VLAN_CONFIRMED_FIRMWARES`、
  `enforce_draft` 的「8 条固件」、`resolve_policy` 的「后者胜」、`barrier` / `status_store`
  注释订正；删 `iprange.count_ip_range()`、`enforce_service._ISOLATE_CMD`、
  `enforce_plan._decide` 的死赋值；`services.huawei_ids` 的 `== 1` 统一为 `== True`。
- **空库部署与表号（P0 文档缺口）**：`sql/dm8/001_schema.sql` 头部原写「空库只执行
  本文件」，但它只有 28 张表、V7 §7.4 有 31 个 `CREATE`、`config_templates` 还只在
  022。逐个脚本核对 DDL 冲突后给出**空库执行顺序清单**，并订正 017（「001 已带这张
  表」是错的，跳过会让 019 的 ALTER 断链）、018、021、022 头部。V7 §7.2 弃用「第 N 张」
  编号、§7.5 / §30.6 / `models.py` / 021 / 022 同步。**只改注释与执行顺序，不改 DDL、
  不动现有库。**
- **部署文案**：V7 §11.1 的「装机全集」补 `netpulse-ops-worker`；RUNBOOK / AGENTS /
  netpulse.env / netpulse_manager.sh / deploy-ops-worker.sh / beat.service /
  docker-compose 的「5 个 / 三件套」统一为 SERVICES 6 个 + 可选 trap-listener；
  AGENTS.md 与 beat.service 里「改 P 必须重启 beat」与同文件 / V7 §11.1 直接冲突，
  改为「改 P 不用重启，只有 `SNMP_COLLECT_ENABLED` 这类 import 时读的开关才要」；
  运维菜单日志选项扩到 6 个 unit。
- **回归入口**：新增 `scripts/regression_runner.py` —— `unittest discover` 会把
  `test_dm.py` 的批量写套件与两组没有闸门的连库类卷进来，库静止时真会按水位线删
  真机轮次的 `task_runs`；runner 显式排除这三组，其余与 discover 完全一致。
  `run-regression.sh` 前端纳入 11-09/11-10 的 `*.mjs`（原来 12 个一个都没跑），
  四个无法自动验收的历史资产显式标 SKIP 并写明原因；撤掉「skipped>0 就把整个后端
  判 SKIP 并归因采集窗口」的旧口径。
- **回归结果**：新增 `backend/tests/test_full_audit_20261110.py` **16 条**全绿；
  后端离线全量 **1597 OK / 0 skip**（排除 151 条在线连库用例），前端 **17 OK /
  7 SKIP / 0 FAIL**；`git diff --check` 与 `compileall` 通过，JSON 字典可解析。
  7 个 SKIP 是 4 个历史验收资产 + 2 个需要会话 token 的旧脚本 + 1 个需要第二实例的
  契约对照，**均已在脚本里写明原因，不算通过**。
- **本轮没做**：不连真机、不改设备配置、不改 `/etc`、不提升任何真机证据等级；
  待审核项（判据、命令形态、权限模型、调度并发、大块死代码、N+1、wheels 漂移等）
  共 24 条，见报告。**另记一条更正**：CHANGELOG:6505 引用的 V7 `§7.6.10` 不存在，
  对应功能实际在 §4.3.6；历史条目按纪律不回改，在此留痕。

### 2026-11-10 18:42:08 — 阶段性整体体检：修 15 处 bug、补 20 条回归用例与 13 条 jsdom 验收（§30.26）

- **为什么**：用户要一次「体检 → 找 bug → 修复 → 回归」。先跑全量拿基线
  （**1568 OK / 14 skip**），再对最近 §30.x 改动链路、trap 接收/落库、备份链、
  前后端契约与安全分区做只读审计；所有候选问题都先写内存复现，**只修能复现、
  且不需要连真机就能回归的**，其余写进报告与 V7 的「本期明确不做」。
- **改判据的两处（V7 §30.26 ①②）**：
  - 能力自检页把「`mib-view` 覆盖 trap OID」当成「group 行已有 notify-view」，
    于是对 820/822 显示「可下发」、点预演必被 `missing_notify_view` 拒
    （§30.25 末尾记为「未修，留待决」的正是这条）。`trap_capability()` 改为
    `notify_view is None or not view_covers_trap` 才算缺件，与 pack-1
    `prerequisites()` 同源；`_trap_verify_checks()` 的 blocking `notify_view`
    随之不再虚报通过。
  - `push_route()` 逐项映射漏了「pack-1 的前置只能由 pack-2 补」这条顺序依赖：
    固件只认 pack-1 且前置落进 `uncovered` 时仍预选 `trap-target`。现在把
    `trap-target` 摘到 `uncovered`，与「先 pack-2 后 pack-1」一致。
    订正 `test_r024_pushable_when_target_host_is_the_gap` 的 fixture：原配置只补
    了 group 行的 notify-view、没有 `mib-view` 行，按 pack-1 自己的前置是
    `view_not_covering_trap` refused —— 它钉的其实是虚报，不是就绪。
- **数据/事件正确性（V7 §30.26 ②③）**：故障去重键补 `probable_cause`
  （同一 `129.2.1.9` 下光功率与温度不再被 30 分钟窗口合并成「零痕迹」）；
  `normalize()` 源头 strip OID + `event_type_of()` 防御，让 decide / 落库类型 /
  忽略分桶 / 入库四处同源；`trap_stats` 把「缺 snmpTrapOID.0」定为**保留桶**，
  OID 刷满 64 个之后不再被挤进 `__other__`（§30.23 判据 3）。
- **不改判据的偏差（V7 §30.26 ④）**：配置模板 `enable_link_traps` 的撤销键
  应是 `undo_link_traps`（13 固件的 `undo_command` 原来恒 None）；
  `_normalize_inputs()` 的 `cp.PACK` 不存在（唯一调用点短路才没炸）；
  `switch_public()` 补 `snmp_user`，两个下发入口不再给出相反提示；
  一键备份的批次审计移到 `start()` 成功之后（并发 POST 不留假「开始」）；
  `_ui_client_id()` 并发首建改 `.first()` + 503，不再 `NoResultFound` 变 500；
  `TrapListener.run()` 用实例上的 `session_factory`；前端三处——空态文案不再拿
  进程累计计数冒充筛选窗口、下发轮询单次失败会重试而不是永久卡在 sending、
  `loadCapabilities()` 补齐四项默认形状避免降级数据打断整段渲染。
- **回归**：后端全量 **1588 OK / 14 skip**（比基线 +20 条用例，全绿）；
  新增 `test_stage_audit_20261110.py` 集中钉跨模块修复，其余用例分散补在
  `test_switch_capability` / `test_trap_events` / `test_trap_listener` /
  `test_config_templates` / `test_config_pack_link_trap` / `test_trap_delivery`。
  前端新建 `test/2026-11-10-stage-audit/render.mjs`（**13 条全过**，含降级
  能力行、空态文案、轮询失败重试三个真 Vue 场景）；既有 9 个 jsdom 脚本
  7 过 2 红，那 2 个用 `git show HEAD:frontend/static/app.js` 对照实跑确认
  **改动前就已红**（各 3 条，过期脚本，非本次回归）。
- **回写**：V7 新增 **§30.26**（含「本期明确不做」留档）；新增根目录
  `NetPulse 阶段性体检审计报告 2026-11-10.md`。
- **边界**：本次全部离线——未连设备、未写真库、未碰 Redis，真机证据等级
  与三套固件白名单一字未动。`:save` 的 per-host 锁 / 票据状态校验、会话侧
  角色授权、target-host 两套解析口径、读回失败时 `after_sha` 的展示，
  属需真机验证或产品拍板项，只列风险未改代码。

### 2026-11-10 16:10:47 — 加：`V100R006C05` 入册 pack-2；查清「同固件为何一边能下发一边被拒」（§30.25）

- **为什么**：用户报「241.22 与 241.21 固件一样，点 trap 下发预演被拒」。
  固件串相同 ⇒ 白名单不是原因。实时读数（`probe_prereq.py`，只读一次登录）显示
  两台的 **group 行**不同：241.21 有 `notify-view HWview`、241.22 没有。
  pack-1 的前置要求 group 行**已经**有 `notify-view`（缺则 `missing_notify_view`，
  因为「补它是改 group，不是本包的动作」），而能补 group 的只有 pack-2，
  pack-2 当时不认这代固件 ⇒ 两个包同时关门。
- **实测（switch_id 820，写生产设备，可回滚部分）**：pack-2 在这台会发两条，
  只做 group 那条：
  正向 `snmp-agent group v3 nms01 privacy  read-view HWview notify-view HWview`
  （running 哈希 `de27ac28…`→`cd5dafb8…`、读回含 notify-view），
  撤销 = **原样重下发原 group 行**（不是 `undo`）→ 哈希**逐字节回 `de27ac28…`**，
  未 save、未重启；两轮独立跑都成立（`test/2026-11-10-trap-24122-why-refused/run_group_820.json`）。
- **入册**：`LINK_TRAP_TESTED_FIRMWARES` 加 `V100R006C05`（2 条 → 3 条）。
  **IFNET 那条不在 820 上重跑**：撤销形态两代否证（按纪律不在干净台重跑已否证的撤销），
  正向有效性由同串 `241.21` 佐证（IFNET 已 on、真机收到 #62–#65 link_down/link_up）
  ⇒ 本串 feature 级 enable 仍是「正向已证、撤销不可得」，下发必须带 `risk_confirmed`。
  入册**只**免除 `firmware_not_tested`，不免除风险确认（该包恒 `requires_risk_confirmation=True`）。
- **入册会把「反面样本」翻掉（这次踩到，与上次 pack-1 入册同一个位置）**：
  `test_trap_readback_gate` 里的 `FW_UNTESTED` 原本正是 `V100R006C05`，
  用来证明「不传豁免就永远被 `firmware_not_tested` 拦」。它一入册，
  `test_without_exemption_firmware_gate_blocks_readback` 立刻 `True is not false`、
  `test_written_on_untested_firmware_is_applied_not_failed` 报 `KeyError:
  firmware_gate_override`。改用 `V200R008C00SPC500`（两个 trap 包都不认、但确实在册），
  并在常量上写明选串判据，免得下次入册再翻一次。
- **验证**：入册后实测 `pack-2 = ok（2 条命令）`、`pack-1 = missing_notify_view`
  ⇒ 「先 pack-2 后 pack-1」的顺序依赖在判据里成立。新增 3 条用例
  （pack-2 白名单 ratchet 钉 3 条串、老固件 plan 的 `undo_commands` 只有 group 行一条、
  入册不豁免风险确认），`test_config_pack_link_trap` **28 OK**；后端全量
  **1568 OK / 14 skip**（+3 条）；前端未改，jsdom 不需重跑。
- **回写**：`firmware_profiles.json` 的 `V100R006C05.notes` 加 2 条（pack-2 实测与入册、
  写 group 行同样**回显为空只能按读回判**）；V7 新增 **§30.25**。
- **顺带查出的口径缺陷（未修，留待决）**：能力自检页对 820 显示「可下发」，
  点进去却被 `missing_notify_view` 拒 ⇒ 页面承诺了做不到的动作。根因是离线
  `view_covers_trap` 只看 `mib-view` 覆盖、不看 group 行的 `notify-view`；
  `push_route()` 也未考虑「必先补的前三项落在 uncovered 时 pack-1 必然 refused」。
  影响面实测 3 台（319/820/822，全是本串），其中 319 已补过、真正会踩的是 820/822。
  修它要动判据与页面预选，属产品行为变更，未在本次改动范围内。

### 2026-11-10 14:49:12 — 验：设备告警落库的真机验收通过（§30.24 收口）

- **为什么**：14:16 那次的改动只在单测与 jsdom 上验证过，`entity_fault` 到底能不能
  在真实链路上落库、30 分钟去重会不会把界面刷屏，都还没有现场证据。
  宿主机 14:29:09 重启 `netpulse-trap-listener`（PID 1525266）后补做验收。
- **验收三步（顺序不能换）**：
  1. **先证告警源还在**：新增只读脚本 `check_rx.py`，只发一条
     `display transceiver interface GigabitEthernet0/0/2 verbose`，
     前后 running 哈希 `79df24cd9c974dc7` 不变。读数 `RX Power = -25.16 dBm`，
     阈值 `-19.01 dBm` ⇒ 仍低于阈值，设备会继续报。**这一步不能省**——若收光已恢复，
     设备就不发，「没有新行」是正常现象，极易被误读成功能失效。
  2. **第一条自己来的告警**（14:37:56 `#67`）：`event_type=entity_fault`、
     `port_name=GigabitEthernet0/0/2`、`outcome=accepted`、`switch_id=319`，
     `reason` 为设备原文并带 `probable_cause=67697`。
  3. **第二条重发**（约 14:47）：`packets_seen 1→2`、`suppressed_debounce 0→1`、
     **事件行 +0** ⇒ 30 分钟去重按设计工作（计数留、行不留）。
  最终 `packets_seen=2 / decoded_ok=2 / accepted=1 / ignored_type=0 /
  suppressed_debounce=1`，`ignored_by_oid={}`。
- **同一条报文、改前改后去处不同**：改前 `ignored_type +1` 且 `ignored_by_oid`
  里挂着 `129.2.1.9`、事件表零痕迹；改后 `accepted +1`、忽略为零、事件表里有一行
  带设备原文的告警。这是本次改动唯一有力的证据形式。
- **新增只读脚本**（都在 `test/2026-11-10-trap-entity-fault/`，不写库不写 Redis）：
  `check_rx.py`（告警源是否还在，唯一连设备，只发一条 `display`）、
  `wait_entity_fault.py`（等它来，超时给三种可区分的诊断）、
  `watch_dedupe.py`（盯「只涨计数不落行」，出现新行退 2）、
  以及既有的 `verify_entity_fault.py`（总览）。
- **踩坑**：`display trapbuffer` 这次只回 81 行、最新停在 12:57，而库里 13:49 / 14:28
  明确有事件 ⇒ **它的输出会分页截断**，不能拿「最新时间戳」判断「设备还发不发」。
  trapbuffer 只适合事后取「OID → 设备原文名」，不是心跳。
- **代码改动只有一行注释**：`trap_events.build_row` 里的两段式 `should_persist`
  容易被人误合并（第一段没传 `event_type` 是有意的），补注释说明第二刀在拿到 OID 之后。
  行为未变，`test_trap_events` + `test_trap_throttle` **89 OK**。
- **`entity_resume` 仍未实测**：设备光功率一直没恢复，没有 resume 回声，
  证据等级维持「只有 MIB 定义」，首次真机观测到再升级。



- **为什么**：上一轮给 `ignored_type` 加了「按 OID 记明细」后，241.21 上立刻显出两个 OID。
  用设备自己的 `display trapbuffer`（只读，前后 running 哈希不变）对照，拿到权威名字：
  `191.3.1` = `DS/4/DATASYNC_CFGCHANGE`（我们自己改配置的回声，忽略正确）；
  `129.2.1.9` = `SRM/3/RXPOWER_EXCEEDMINOR`「Optical module exception, RX power too low」，
  `GigabitEthernet0/0/2` 收光 **-25.04dBm**（阈值 -19.01dBm），**每 10 分钟一条**、08:08 起连续 15 条。
  也就是说：**一条真实的硬件劣化告警被当成「非链路事件」丢了整整一天**，
  而产品侧 `grep 光功率/optical/rx_power` 零命中——不是漏解析，是压根没这一类。
- **关键认知**：同一条 OID 承载多种告警（MIB 里 `129.2.1.9` 是通用的 `hwEntityInvalid`），
  是光功率还是温度/电源由 `hwBaseTrapReasonDescr` / `hwBaseTrapProbableCause` 决定
  ⇒ 「OID→中文名」的表本身是错的，事件上必须存设备原文。
- **改动**：
  - `trap_throttle`：白名单加 `entity_fault` / `entity_resume` 两条；
    `FAULT_DEDUPE_SEC = 1800`；`decide()` 新增 `fault_seen_at` 参数，
    故障类**排在自激之前**、走自己的去重窗口，**不套用** uplink / 刚采过 / 10 秒去抖
    （自激的目的是「别让自己下的命令触发重采」，故障事件不驱动采集；把操作期间到达的
    真实告警当自激丢掉，是拿规则盖住事实）。
  - `trap_listener.normalize`：多读 `entPhysicalName` / `hwBaseTrapReasonDescr` /
    `hwBaseTrapProbableCause` 三列；链路报文里没有这几列就保持 `None`（**不猜**）。
    监听器新增 `_fault_seen`（键 = 来源+实体名+OID，与 10 秒那个 `_seen` 分开）。
  - `trap_events`：`event_type` 认这两个类型；`port_name` 优先级
    `ifDescr` → `entPhysicalName` → 台账补名；`reason` 存设备原文 + `probable_cause`；
    `should_persist()` 对「`suppressed_debounce` 且故障类」返回 False——
    **计数留、行不留**（否则一天一个实体 144 行全同）。
  - 前端：事件标签「设备告警 / 告警恢复」（danger / success）、筛选下拉加两项、
    页面提示写明「同一条 30 分钟内只记一行」。
- **不新增列、不新增结局**：`event_type` 是字符串、`port_name` 就是实体名、`reason` 存原文，
  够用；加一列要跑达梦迁移，而「迁移没跑 ⇒ 整批事件写不进去」的风险远大于收益
  （与 §30.22 不做 `port_name_source` 同一个理由）。
- **验证**：后端全量 **1565 OK / 14 skip**（新增 22 条：判定层 9 / 事件层 6 / 监听器 7，
  含「故障不被自激/上联/刚采过抑制」「不同实体不合并」「链路抑制照旧落行」等反向用例）；
  jsdom **13/13**（标签与配色、不落进「其他」、原因列是设备原文、提示写明 30 分钟去重）。
  真机取证留档 `test/2026-11-10-trap-entity-fault/`（`trapbuffer.json`、
  `read_trapbuffer.py`、只读验收 `verify_entity_fault.py`）。
- **待办**：`netpulse-trap-listener` 需重启（沙箱内 `systemctl restart` 仍 D-Bus 超时，
  由宿主机执行）。重启后**不用改设备配置**——设备自己每 10 分钟会发那条光功率告警，
  等它来即可验收。

### 2026-11-10 11:52:10 — 加：`ignored_type` 按 OID 记明细（老待办收口，§30.23）

- **为什么**：`ignored_type` 此前只有总数 + 按源 IP 分桶，答不出「是哪一类事件被挡的」。
  2026-11-10 在 241.21 上每次链路实验都稳定产生 2 条伴生忽略，只知道「319 发了 2 条」——
  是 MSTP 转发通知还是别的，处置完全相反（前者该考虑进白名单，后者该继续忽略）。
  而这类事件按设计**不落库、不进 recent**，不在这里记就永久丢了。
- **改动**：
  - `trap_stats.TrapCounters`：新增 `_ignored_by_oid`（`{oid: {count, sources}}`）与
    `_bucket_oid()`；`record()` 加 `trap_oid` 参数（**只对 `ignored_type` 生效**，
    既有调用点不传也不影响总数与对账）。
  - 新 Redis 键 `netpulse:trap:ignored_by_oid`（单独一个键，不动 `mget` 的位置约定）；
    `publish_counts` / `read_published` / 新 `read_ignored_by_oid`（三态：`None` / `{}` / 明细）。
  - `trap_listener.handle_varbinds`：产出 `ignored_type` 的那一处带 `normalized.trap_oid`。
  - 前端：trap 页「非链路已忽略 N」改成 `el-popover`，悬停看 OID / 条数 / 来源；
    三句话分开写（有明细 / 上报了但为空 / 旧进程没上报→提示重启 listener）。
    `.ignored-*` 样式加在 `app.css`。
- **两条纪律**：① **有上限**（64 个 OID），超限并入 `__other__` 且**计数一条不丢**，
  溢出桶自身也可见、也记来源——OID 空间可被刷，无上限会让内存无限长；
  ② **不写死 OID→中文名**：项目里没有权威华为通知 OID 表，界面直接给 OID，
  并说明去设备 `display snmp-agent trap all` 对照 Trap-Name 列。
- **验证**：后端全量 **1543 OK / 14 skip**（新增 13 条 `IgnoredByOidTests`，含
  上限/溢出/深拷贝/三态/脏数据/端到端带 OID）；jsdom `render.mjs` **16 项全过**
  （有明细 / 旧进程未上报 / 上报了但为空）。
- **待办**：listener 需重启才记录 OID（沙箱内 `systemctl restart` 仍 D-Bus 超时，
  由宿主机执行）；重启后对 241.21 再做一次 shutdown/undo，即可看到那 2 条伴生的真实 OID。

### 2026-11-10 11:33:05 — 验：`port_name` 补名真机端到端通过（#62/#63，§30.22）

- **为什么**：上一轮只做到「代码 + 库内核实」，`Snapshot` 在 listener 进程内存里，
  线上跑的仍是 11-07 的旧代码，`port_name` 是否真有值**没有实证**。用户已重启
  `netpulse-trap-listener`（11:23:40 / PID 1070621，USM 注册 77 台失败 0）。
- **前置只读预检**（`test/2026-11-10-trap-port-name/precheck_port.py`）：
  `Ethernet0/0/1` 是 `up/up`（空口 shutdown 不产生 trap），管理 IP 在
  `Vlanif241`、**不在**该口（不会把自己踢下线），running 基线 `79df24cd9c974dc7`。
- **端到端**（`trig_link_event.py`）：`shutdown → 等 12s → undo shutdown`，
  每步换一条新登录读回；`finally` 里**无条件** `ensure_up`（不看中间结论，
  异常路径也不会把口留在 down）。读数：
  `up/up 79df24cd…` → `*down 53842d88…` → `up/up 79df24cd…`（逐字节回基线）。
- **判据**：新事件 `#62 link_down` / `#63 link_up`，`ifindex=5`，
  `port_name='Ethernet0/0/1'`、`accepted`、`source=192.127.241.21`。
  独立只读脚本 `verify_port_name.py 319 --since-id 61`：
  `events=2 / filled=2 / matches_ledger=2`（修复前 #59/#60 是 `filled=0`）。
- **纪律验证**：历史 #59/#60 **仍是 null**（不回填），前后对照恰好证明
  「修的是以后写进去的行」。全程未 `save`，running/startup 无 `shutdown` 残留。
- **未改代码**：本轮只加两个验收脚本（预检 + 触发），后端全量 1530 OK / 14 skip 不变。

### 2026-11-10 11:19:21 — 修：241.21 的 trap 事件 `port_name` 恒为 null（按端口台账补名，§30.22）

- **为什么**：241.21（`V100R006C05`）的链路 trap 确实收到了（`trap_events` #59 / #60，
  `accepted`、`port_ifindex=5`），但 `port_name` 是 `null`，界面只能显示「端口 —（5）」。
  根因不是解析漏了：`port_name` 取自 varbind 的 `ifDescr`，**这代固件不发这个 varbind**，
  设备能给的只有 ifIndex。
- **修法**：按 `(switch_id, port_ifindex)` 到 `switch_ports` 反查补空——
  `Snapshot` 新增 `name_by_port` 与 `port_name()`，`load_snapshot()` 与 `role_by_port`
  **同一趟**读出来（分两趟多一次全表扫，还有「读到角色没读到名字」的空窗），
  `trap_events.build_row()` 新增 `port_name_fallback`（仍不碰库，这条路径照旧可用假对象全测）。
- **三条纪律**：① 设备给了 `ifDescr` 就不许被台账覆盖（设备是事实，台账是采集快照）；
  ② 补名**不参与任何判定**（去抖/抑制/准入只看 ifIndex，台账会短暂过期）；
  ③ 历史 `null` **不回填**——`UPDATE trap_events` 是伪造审计证据，验收只认新 id。
- **不做 `port_name_source` 列**：代码一旦写它，达梦迁移没跑就会让整批事件写失败；
  为一个显示字段冒「接收链路写不进」的风险不值。
- **验证**：真库快照 2485 个端口全带名字、`(319, 5) → Ethernet0/0/1`（只读核实）；
  单测新增 `PortNameTests`（缺了补 / 空的也算缺 / 设备名不被盖 / 补不出来留 null /
  补的也截断）、`LedgerPortNameTests`（端到端行 + 最小快照不丢行）、
  `SnapshotLoadTests`（名字与角色同一趟读出）。留档
  `test/2026-11-10-trap-port-name/verify_port_name.py` 只读核对新行。
- **待办**：`Snapshot` 在 listener 进程内存里，**重启 `netpulse-trap-listener` 才生效**
  （沙箱内 `systemctl restart` 两次 D-Bus 超时，需宿主机执行）；重启后一条真实链路事件
  即可看到 `port_name` 有值。

### 2026-11-10 10:59:25 — 修：撤销骨架≠正向骨架（`undo … <IP> securityname <U>`），`V100R006C05` 入册 pack-1（§30.21）

- **为什么**：上一轮 `V100R006C05`（241.21）的撤销六试全被拒，结论是「撤销做不到 ⇒ 永不入册」。
  用户在现场 console 上人工敲 `undo snmp-agent target-host ?`，回显
  `x.x.x.x  IP address or target host` —— 这个节点**直接吃 IP**，前面不该有任何关键字。
  也就是说六试错的不是参数，是**槽位**：把 `trap` 放进了本该是 IP 的位置（`^` 一直钉在同一列
  就是这个意思）。撤销形态实际是 `undo snmp-agent target-host <IP> securityname <USER>`，
  与正向骨架完全不同。
- **怎么问出来的（零写入）**：① 故意写错的尾巴（`<IP> zzz` / `<IP> params zzz` / `<IP> trap zzz`）
  看 `^` 落在哪个 token，全回 `Unrecognized command` 且配置哈希不变；
  ② `?` 用**不写回车**的写法（`write_channel` 不带 `\r`，再 `Ctrl-U` 清行），拿到参数表——
  IP 之后只认 `securityname`。`?` 的危险点是回车，不是 `?` 本身；对可 `<cr>` 的命令照旧绝对禁止。
- **实测（`test/2026-11-10-trap-whitelist-24121/probe_undo_single.py`）**：
  `undo snmp-agent target-host 192.127.32.11 securityname u2` **回显为空**（这代固件 undo 成功
  不打印任何字样），新登录读回 target-host 段消失、`display snmp-agent target-host` 为空、
  哈希 `79df24cd…` → `0db3bb0b…`；把正向命令加回去后**逐字节回基线** `79df24cd…`。
- **改动**：
  - `config_pack.TRAP_TESTED_FIRMWARES` 加 `V100R006C05`（覆盖 1/77 → 4/77：`.27` + 319/820/822）；
  - `firmware_profiles.json`：`command_drafts.undo_target_host` 改成实测形态、
    `verified_writes` = `target_host` + `undo_target_host`、风险条目
    `undo_target_host_shape_differs` 换成实测命令并补「撤销成功无回显」；
    `notes` 追加「`?` 的正确用法」与「单会话边下发边判会错位」两条；
  - 测试同步：`test_firmware_profiles`（白名单两条、`verified_writes` 三条）、
    `test_trap_readiness`（原「老 VRP 被白名单拦」改用 `V200R008C00SPC500` 钉闸，
    另加入册后的判据码 `missing_notify_view`）、`test_trap_delivery`（pack-1 无豁免被拒改用
    白名单外固件，另加「入册后不需要例外通道」）。
- **顺带验伪一条错读数**：`probe_undo_ip.py --apply` 一轮连发 6 探针 + 1 undo + 读回时，
  读数自相矛盾（被拒却读成已删除、加回去回空串、最后又是基线）。独立复核
  `verify_state.py`：uptime 2h25m 未重启、哈希仍是基线 ⇒ **中间读数不可信**。
  纪律：判「改动生效没有」必须一步一条命令、每步换一条新登录读回。
- **验证**：后端全量 1519 OK / 14 skip；设备 running 与 saved 均回基线，全程未 `save`。

### 2026-11-10 10:14:02 — 修：`save` 的假失败（成功形态不止 `successfully`）+ 白名单入册实验结论（§30.19 / §30.20）

- **为什么**：用户在 `241.21` 页面上点「保存启动配置」，界面报失败、回显停在
  `Are you sure to continue?[Y/N]`，看起来像「卡在等 Y」。取证（审计 #94365）发现
  **设备其实存进去了**：`display saved-configuration | include snmp-agent` 里
  target-host 在位。真实回显序列是 `save` → `[Y/N]`（第一次调用到此为止）→
  `Y`（`send_command_timing` 只回一个 `Y`）→ **下一段**输出
  `Now saving the current configuration to the slot 0 .`。
- **根因两条**：① 成功字样在答 `Y` 之后的**下一段**输出里，旧实现一次调用就判定；
  ② **这代固件保存成功不说 `successfully`**，只说 `Now saving the current
  configuration to the slot 0 .`（`0` 与 `.` 之间还有一个空格），形态不在判定表里。
  与 §30.17 的读回假否定同型：**判据只认了一种措辞**。
- **修法**（`config_push.DeviceSession`）：`_drain_save_output()` 在答完 `Y` 后继续读
  通道（最多 5 秒 / 连续 10 次空读），成功表加 `now saving the current configuration`
  等三种形态；回显**既无成功也无失败**时，用「启动配置与运行配置的 `snmp-agent` 段
  是否一致」复核（`_saved_matches_running`），结论带 `basis`（`echo` / `saved_config`）。
  **明确失败不许被复核翻案**（有 `Error:`/`failed` 直接 `cli_error`）。新码
  `save_unconfirmed` 只在两边都不成立时用。前端 `trapPushSaveText()` 按 `basis`
  分开说，两种证据强度不拉平。
- **实测**：`test/2026-11-10-trap-whitelist-24121/verify_save.py` → `ok=True / basis=echo`，
  回显完整。**未生效**：`netpulse-api` 两次 restart 都 D-Bus 超时，需宿主机重启。
- **白名单粒度（§30.20）**：键是 `switches.firmware_version` **精确串**，一条串入册 =
  该串下所有在册设备一起放行（`V100R006C05` = 3 台：319/820/822，两种型号）。
  项目里三套白名单互不通用（shutdown 9 条/71 台、pack-1 1 条/1 台、pack-2 2 条/27 台）。
- **入册实验（241.21）**：② trap 端到端**通过**——`Ethernet0/0/1` shutdown/undo 后
  `trap_events` 收到 #59 `link_down` / #60 `link_up`，均 `accepted`、`security_name=u2`；
  ① target-host **撤销六种形态全被拒**（五种 `Wrong parameter`、不带参数
  `Incomplete command`），六次前后哈希不变 ⇒ **`V100R006C05` 不进
  `TRAP_TESTED_FIRMWARES`**，3 台继续走例外通道。撤销做不到就永远进不了，
  与 pack-2 feature 撤销否证同一条纪律。
- **字典回写**：`V100R006C05.notes` 记两条（撤销六试未通过 + 端到端已通/`port_name`
  为 null）；并点明档案里 `command_drafts.undo_target_host` 正是被判否证的形态之一
  ——**草案不是实测**，别再照它下发。
- **待办**：① 宿主机重启 `netpulse-api`（保存修复）与 `netpulse-trap-listener`
  （若要按 ifIndex 反查端口名）；② `port_name` 为 null（这代不发 `ifDescr`）；
  ③ 要撤销语法只能人工在 console 上敲 `?` 或查官方命令参考，**不许再猜**。
- **回归**：`test_trap_post_apply.py` 的 `DeviceSaveCommandTests` 从 4 条扩到 7 条
  （真实回显 / 配置复核兜底 / 未确认不当成功 / 明确失败不翻案）；后端全量
  **1517 OK / 14 skip**。全程未 `save`、未提交 git。

### 2026-11-10 09:10:51 — 修：「无需下发」被读成「trap 通了」——送达判定独立成项 + 例外通道对 pack 1 开入口（§30.18）

- **为什么**：用户在 `241.21` 看到只读预演「无需下发」，登录设备却找不到
  `192.127.32.11` 配在哪。只读探测（`test/2026-11-10-trap-delivery-24121/`）：
  该机 running config **一条 `snmp-agent target-host` 都没有**，
  `display snmp-agent target-host` 输出为空 ⇒ notify-view / 全局开关 / IFNET
  三块齐了，但**没有接收端，trap 一条也发不出去**。
- **两份读数都不假**：`snmp-link-trap` 的判据里本来就没有 target-host（§30.13），
  `:verify` 的三项 blocking 也不涉及它。错在**判据沉默**——没人把「送不送得到」
  说出来，于是「本包不用发命令」被读成「已经通了」。
- **新增 `config_pack.trap_delivery_state()`**：四态不猜（`ok` /
  `no_target_host` / `points_elsewhere` / `receive_unknown`），接收地址沿用
  §30.14 的网页设置。`LinkTrapPack.plan()` 把 `delivery` 放进 `detail`，
  `dry_run` / `verify_ticket` 每台带 `warnings`。**警告不是阻断**——本包补不了
  target-host，改成阻断只会让人连前置都补不上（顺序仍是「先 pack 2 后 pack 1」）；
  pack 1 自己就有 blocking 的 `target_host` 核对项，不重复说。
- **前端**：预演页与结果页各一条 warning 条（「本包不管 target-host」+ 点明下一步），
  复核逐台加「送达」tag。`noop` 那句改成「本包负责的项都已就绪（只代表本包，
  不代表 trap 已经能送到本机）」，且**只在真有 `noop` 时**出现——全被拒时
  `planned` 也是 0，那时说「都已就绪」是谎话（顺手修掉的旧谎话）。
- **例外通道对 `trap-target` 开入口**：此前 `risk_confirmed` 只发给
  `snmp-link-trap`，于是「缺 target-host + 固件不在白名单」在界面上**无路可走**
  （这台就是）。现在预演被判 `firmware_not_tested` 后出现「确认风险，按例外通道
  重跑预演」，重跑带 `risk_confirmed:true`。后端闸门一道没动（票据级确认、指纹、
  写前重算、读回、审计），且明写「这个拒绝是正确拒绝，不是故障」。
- **口径**（防止再退回去）：`snmp-link-trap` 的 `noop` = 「本包没有可写的命令」；
  `trap 具备` = target-host 指向 NetPulse + notify-view 覆盖 + 全局开关未 disable。
  两者永远不是同一件事，界面上必须并排出现。
- **字典回写**：`V100R006C05.notes` 记「pack-1 首次实跑」——`snmp-agent target-host
  trap address udp-domain … params securityname u2 v3 privacy` 被接受、读回三项一致；
  **撤销形态仍未实测**，白名单不放行（`TRAP_TESTED_FIRMWARES` 仍只认 R024）。
- **现场闭环（用户拍板走例外通道）**：`241.21` dry-run 带 `risk_confirmed:true`
  → `planned` → apply **applied**（`before 0db3bb0b → after 79df24cd`），
  探针复跑 `delivery.state = ok`、`target-host 条目=['192.127.32.11']`。
  启动配置的 `save` 由用户在页面执行（这台已因未 save 丢过一次）。
- **回归**：新增 `tests/test_trap_delivery.py` 13 条；`test_trap_post_apply.py`
  +3 条模板 ratchet；`test/2026-11-09-trap-post-apply/render.mjs` 增场景 ⑤/⑥，
  共 53 条。后端全量 **1514 OK / 14 skip**、前端静态 9 OK / 3 SKIP。

### 2026-11-10 08:41:07 — 修：读回门禁的假否定（豁免没贯穿读回）+ 失败措辞按包区分（§30.17）

- **为什么**：用户在 `241.21`（S2700 / `V100R006C05`）下发 trap，界面报
  「命令回显正常但读回三项不一致」。只读取证（`test/2026-11-10-trap-readback-24121/`）
  证明**设备其实写成功了**：running config 里 `notify-view HWview` 已追加、
  `display snmp-agent trap all` 的 IFNET 12 条 `Current` 全 `on`；
  而票的 `detail.readback.reason` 装的是 `firmware_not_tested`——**一次三项比对都没发生过**。
- **根因①（真 bug）**：`LinkTrapPack.readback_ok()` 重跑 `plan()` 时没带
  `skip_firmware_gate`。例外通道（`risk_confirmed`）的意义就是「白名单外也允许写」，
  写前豁免、读回不豁免 ⇒ 这类票**永远**判不过。现在两个包同签名
  `readback_ok(..., skip_firmware_gate=False)`，`_apply_one` 用 `gate_override`
  把写前那次豁免原样带进读回；pack 1 收同签名但不参与（它只比对 target-host 三项，
  不重跑前置）。豁免**不是放行**：写后还剩动作照旧 `failed`。
- **根因②（措辞）**：任何读回不通过都被折成 `readback_mismatch`，而那句中文是
  pack 1（三项）的说法。新增 `readback_blocked`：只有真的比对过
  （`fields_mismatch` / pack 2 的剩余动作）才叫 `readback_mismatch`，其余
  （读回为空/过短/前置不通过）一律 `blocked`，并把**判定码**写进那句中文
  （「（读回判定码：firmware_not_tested）」），人不必翻 detail 才知道该查什么。
- **前端**：`trapPushAppliedItem` → `trapPushSavableItem`（`applied` 或 `noop`）。
  `noop` 只说明**这一次**没写，不代表运行配置已落 flash——这台正是
  「先前写成功、票记 failed、重试变 noop」的活例子，再不给保存入口就没处补。
  保存区那句话按状态分岔（`trapPushSaveHint`），`noop` 不再谎称「这次已经写进运行配置」。
  **入口放在预演页**：这台预演就是 `noop`，apply 发不出去（没有 `planned` 项），
  结果页永远不会出现——不给预演页一个入口，「保存」就只存在于文档里。
  `save` 不改运行配置，放在预演页不会「顺手改设备」。
- **现场时间线的另一条教训**：`00:05` 的 dry-run 说 noop、`00:14` 又说缺件，是因为
  设备在两者之间**重启过**（探针读到 uptime 16 分钟），而下发默认不 `save`
  ⇒ 重启即回启动配置。「noop 之后又缺件」先看设备是否重启过，别急着当解析错。
- **字典回写**：`V100R006C05.notes` 记两条首次实跑证据——这代固件 feature 级 enable
  **展开成 12 条 `trap-name` 行**（不是单行，读回只能看 `Current` 列）；
  以及「未 save 就重启会全丢」，是 §30.16 保存入口的真实用例。
- **回归**：新增 `tests/test_trap_readback_gate.py` 10 条（豁免贯穿读回 / 读回码映射 /
  白名单外固件端到端判 `applied` / 仍缺件判 mismatch / 读回带码）；把
  `test_config_push.py` 那条「读回为空 = mismatch」拆成「地址不同 = mismatch」+
  「读回为空 = blocked」；`test/2026-11-09-trap-post-apply/render.mjs` 增场景 ④
  （noop 也要能保存，走真实路径：预演 noop → 页内保存），40 条全绿。后端全量 **1498 OK / 14 skip**、前端静态 9 OK / 3 SKIP。
  全程未再下发、未写生产库。

### 2026-11-09 18:06:01 — 修：安全名按台账预填、确认下发不再假禁用、下发后核对与保存（§30.16）

- **为什么**：用户在 `241.22` 上遇到三件事——① 表单 `securityname` 默认 `u1`，
  而台账里明明记着 `u2`；② 只读预演通过、勾了确认，「确认下发」还是灰的且无解释，
  点也点不动；③ 下发完没有「再核一遍」和「保存到启动配置」的入口。
- **① 预填**：能力端点每行新增 `snmp_user`（`switches.snmp_v3_user`）与 `trap_users`
  （`config_pack.usm_users()` 从最新备份解析的候选，去重保序、上限 12）。
  `openTrapPush()` 取值顺序：调用方指定 → 台账 → 上次用过的值 → 空，**`u1` 不再是默认值**；
  表单改 `el-select`（`filterable` + `allow-create`），并写明来源/区分大小写/预演会核对。
  候选**不是判据**：不存在仍由 dry-run 报 `usm_user_missing`。
- **② 灰按钮**：根因是 `:disabled="!trapPushAck || trapPushReadonly"`——`readonly` 来自
  **离线**缺件，而预演的 `planned` 是**在线**读数。现在只由 `!trapPushAck` 禁用，
  `trapPushApply()` 也删掉 `trapPushReadonly` 判断；前端不再替后端做「能不能下发」，
  白名单 / 风险确认 / 指纹 / `confirm` 四道闸门全在 `request_apply`。
  从「连设备核对」进来的那次补一句「勾了才会真的写，不勾直接关闭什么都没改」。
- **③ 新增两个端点**（均 protected）：
  `POST /api/v1/ops/trap-target:verify` 只读重读设备，按**包的目标**逐项核对
  （trap-target 看 target-host；snmp-link-trap 看 notify-view / 全局开关 /
  `trap all` 的 Current 列），读不到记 `unreachable` 不算通过，审计 `trap_target_verify`；
  `POST /api/v1/ops/trap-target:save` 执行 `save`，三条纪律——先 `return` 回用户视图、
  `[Y/N]` 只在回显里真出现时才答、成功只认回显（`failed`/`error:` 优先判负），
  必须 `confirm:true`，审计 `trap_target_save_startup`（成败都落），成功且带票号时
  回写票据 `startup_saved=true`（界面「重启后会丢」读的就是它）。
- 前端结果页新增「重读设备核对（只读）」与「保存启动配置（save）」；保存只对真写成功的
  那台出现，保存后按钮变「启动配置已保存」、警示消失。确认项文案补「下发完成后可保存」。
  旧进程窗口（前端已新、后端未重启）下这两个端点回 404/405，界面直说「服务端还没加载，
  请重启 netpulse-api」，不印一句英文了事。
- 回归：新增 `test_trap_post_apply.py` 21 条；jsdom 真 Vue 三场景 31 条
  （`test/2026-11-09-trap-post-apply/render.mjs`）；真库只读端到端 12 条
  （`backend_e2e.py`，`.22` 的 `snmp_user == u2`）。未连设备、未下发、未写生产库。

### 2026-11-09 17:10:36 — 修：IFNET 从「缺件」降为「离线未证实」，判据与指令包同源（§30.15）

- **为什么**：用户点 `.26` 的「在此下发（预填这台）」后得到 `noop`「三块前置已就绪」，
  与列表的「缺 IFNET 开关 / 可下发」正相反。根因是两套判据：能力页读**离线配置
  文本**（没有显式 `feature-name IFNET` 行 ⇒ 判缺），指令包读**设备 `trap all` 的
  Current 列**（on ⇒ 已就绪）。离线读不到 Current 列，就不该拿它判缺件——真库
  77/77 台都没有这行（零区分度），`.27` 无此行仍实测收到 4 条链路 trap，
  `.26` 连设备读到 Current=on。用户拍板：降为「未证实」，不算缺件。
- `switch_capability.trap_capability()`：`missing` 不再含 `IFNET 开关`；新增
  `detail.unverified`。`state` / `pushable` / `push_route` 只由 `missing` 决定。
  `.26`、`.27` 由「残缺」变「具备」，全网 `pushable` 1 → 0。
- `_TRAP_DRAFT_MAP` / `_PUSH_ROUTES` 里 `"IFNET 开关"` 的映射**保留**（在线确认
  Current=off 时才用得上），中文串仍逐字不可改，`test_capability_ifnet` 钉住。
- `config_pack.trap_feature_state()`：先剔纯分隔符 token、再去名字尾部冒号。
  原实现遇 `linkDown : off : on` 会把冒号当一列，`parts[2]` 落在 Default 列，
  「出厂 off、此刻 on」被读成 off ⇒ 多发一条 feature enable（真机上是一次多余写）。
- `config_pack.ALREADY_CONFIGURED`：补一句读数来源（设备侧 `trap all` + running
  config 的 Current 列，权威性高于离线文本），避免两处读数不一致时让人重下发。
- 前端：`IFNET` 改独立灰标「IFNET 待核」（与「可下发」动作角标分列）；抽屉文案
  改口径「离线证据覆盖不到，不是缺件」；两个入口分开——「在此下发」只在有缺件时
  出现，「连设备核对（只读预演）」任何 trap 台都有且固定用 `snmp-link-trap`
  （只有它读 `trap all`；旧实现预选 `trap-target`，白名单外先吃
  `firmware_not_tested`，说核对却读不到东西）。
- 术语：dry-run 中文名「走查」→「只读预演」（用户问过「走查是什么意思」）；
  对话框区分 `verify` / `push` 两种意图，核对不出现「确认下发」按钮。
- 过渡态：旧 API 仍把 IFNET 算缺件时，`capLegacyIfnetJudge()` 在抽屉里直言
  「判据来自旧版 API，重启 netpulse-api 后提示消失」，避免「不是缺件」与
  「可下发」并排冒充新结论。
- 回归：`test_capability_ifnet.py` 20 条（含新的 `OfflineOnlineAgreementTests`
  钉「离线 ok ⇔ 包无写动作」、`TrapAllParsingTests` 4 条两种列写法）；
  `test/2026-11-09-ifnet-unverified/render.mjs` 三场景 26 条真 Vue 挂载。
  全程未连设备、未下发命令。

### 2026-11-09 16:29:11 — 新增：trap 接收地址改为网页可设置（§30.14）

- **为什么**：用户要求把接收地址补上，且「最好能做成在网页中设置」。此前唯一
  入口是 `/etc/netpulse.env` 的 `TRAP_RECEIVE_ADDRESS`：改一次要写 `/etc`、要重启
  API；受管环境里该文件 root:root 0644、会话账号 uid=1000 且 CapEff=0，
  `/etc` 写不了，§30.13 事故的根源正是「env 没配」。
- **设计**：新增 `backend/netpulse/app_settings.py`，真相来源
  `backend/.runtime/app_settings.json`，**不新增第 32 张表**（§7.2 表清单纪律，
  与 `collect_replicas.json` 同类）。优先级网页设置 > env > 未配置；env 保留为
  部署兜底但换地址不再需要改它、也不用重启。文件按 `(mtime_ns, size)` 缓存、
  判据每次现读；原子写（同目录 tmp + `os.replace`）+ 进程内锁。
- **诚实性**：能力端点随行返回 `receive_address_source` / `_warning` /
  `_env_conflict` / `_updated_at`；文件坏、值非法、env 非法都忽略该来源并给
  warning，不静默用另一来源顶替；两边都配且不同时页面明写「生效的是网页设置」。
  `switch_capability.receive_address()` 改为转调 `app_settings`，判据、能力页
  导语、下发预填只认一个入口（`RECEIVE_ADDRESS_ENV` 保留为兼容别名）。
- **端点**（`httpapi_protected.protected`）：GET / POST
  `/api/v1/settings/trap-receive-address`。POST 必须 `confirm:true`、地址过
  `normalize_address()`（合法 IPv4，拒绝未指定/回环/多播/保留），空串或 null
  为清除；写成功才落 `audit_logs`（`.set` / `.clear`，含 old/new/source），
  审计失败返回 `settings_audit_failed` 并带上已生效值，不谎报「没改」。
  四个新错误码在前端 `explain()` 登记中文。`normalize_address()` 收下的值
  必能过 `config_pack.validate_target()`，不制造「网页存了、下发说非法」。
- **前端**：能力自检页导语上方增设「trap 接收地址」卡（来源徽标 / 生效值 /
  修改人与时刻 / 输入 / 保存 / 清除 / 重新读取 / 未配置后果 / 冲突与回落警示）；
  保存走二次确认 + 本地 IPv4 校验，成功后重读设置并重算能力列表。
  `api()` 异常保留 `status`，GET 404/405 判为新前端 + 旧 API，提示重启而非
  伪装成「地址没配」。抽 `ipv4Valid()` 供设置卡与 trap-target 走查共用。
  同步改掉地址框 / 抽屉里「必须改 /etc/netpulse.env」的旧文案。
- **线上动作**：`systemctl restart netpulse-api` 第一次 D-Bus 超时、第二次成功
  （16:26:05，新 PID 2251320）。用临时会话走真实 HTTP POST 把用户指定的 NAC
  接收 IPv4 写入，`GET` 重读一致、`/api/v1/switch-capabilities` 77 行同步为
  `source=web`、`warning=null`。**`/etc/netpulse.env` 未改**（权限不允许，且
  网页设置已让地址生效，env 退化为可选兜底；如仍需补，命令见 V7 §30.14）。
- **顺带确认 §30.13 已生效**：线上判别式（snmp-link-trap + 空地址 + 非法
  securityname，两步都在连设备/写库之前）返回 `400 security_name` 而非旧的
  `target_address`，证明用户 15:46 那次重启已加载新后端；本次重启后同样成立。
- **验收**：`test_app_settings.py` 18 条、`test_ui_templates.py` 新增 3 条、
  `test_switch_capability.py` 加 `setUpModule` 隔离设置文件（避免线上真写地址后
  「未配置降级」用例假红）；全量 `scripts/run-regression.sh be`
  **1457 OK / 0 FAIL（14 条惯例 skip）**；jsdom 六场景 35 条、真库 ASGI
  端到端 20 条、线上端点 6 条全过。留档
  `test/2026-11-09-trap-receive-address/`。全程未连设备、未下发配置。
- **边界**：单 API 实例内串行写有保证，多实例部署需另定共享存储；设置文件
  不含凭证。后续 NTP / 时区 / syslog 若也要网页可设，在同一文件加键，不新增表。

### 2026-11-09 15:29:05 — 修：能力页「在此下发」报裸码 `target_address`（§30.13）

- 现象：`.26` 点缺项 → 抽屉 → 「在此下发」→ 走查，红条只有 `target_address`。
- 根因三层：`/etc/netpulse.env` 未配 `TRAP_RECEIVE_ADDRESS` ⇒ 预填空串；
  地址框只在 `trap-target` 包显示，而 `.26` 预选的 `snmp-link-trap` 命令里
  不写 target-host；`config_push._normalize_inputs()` 却对所有包强制
  `validate_target()`，前端 `explain()` 没登记该码就把字段名原样印出。
- 后端：`config_pack.py` 给两个包声明 `needs_target_address`（link-trap=False），
  抽 `validate_user()`；`config_push.py` 的 `_normalize_inputs(..., pack=pack)`
  按包决定地址是否必填——不需要地址的包只校验 securityname，但传入的非空
  地址仍必须合法 IPv4；未知包默认从严。trap-target 地址必填未放宽。
- 前端：`app.js` 补齐 trap 下发链路 6 个裸错误码的人话文案，trap-target 提交前
  本地校验 IPv4（对齐 `ipaddress`）；`index.html` 在 env 未配置且地址为空时
  给出「为什么空/填什么/填错后果」的警示，抽屉不再谎称「地址预填」。
  另补重启窗口兜底：`api()` 保留原始 `code`，旧 API 对不需地址的包报
  `target_address` 时提示「请重启 netpulse-api」，不叫人去填不存在的地址框。
- 测试：`test_config_pack_link_trap.py` 加 `AddressRequirementTests` 6 条、
  `test_ui_templates.py` 加 3 条；留档
  `test/2026-11-09-trap-push-address/`（jsdom 真 Vue 两场景 25 条）。
- 待运维处理（本次未改，属配置决策）：在 `/etc/netpulse.env` 补
  `TRAP_RECEIVE_ADDRESS` 并重启 API；否则 trap「具备」判据始终是「指向未核」
  的降级口径，且 trap-target 下发需每次手填接收地址。

### 2026-11-09 14:56:44 — 修：能力自检「缺 IFNET 开关」误读 + 下发入口就地化（§30.12）

- **为什么**：`.27`（192.127.241.27）实测发过 trap（11-06 的 9 条里含 4 条链路
  up/down，GE0/0/2 拔插的 link_down/link_up 还进了 `trap_events`），能力页却判
  「缺 IFNET 开关」，抽屉还把人指到「交换机」页下发。真因是两套独立判据被一个
  列头糊在一起：整机送达看 `target-host` / `notify-view` / 全局
  `snmp-agent trap enable`，IFNET feature 只管接口类通知；设备真实开关在
  `display snmp-agent trap all` 的 **Current 列**，配置备份没有这份读数。真库
  **77/77 台**配置都缺显式 IFNET 行 ⇒ 这项恒真、零区分度，还引导人去补一条
  在 R024 上有已实证不可撤销残留的 feature 级命令。
- **后端**：`_GLOBAL_TRAP_ON_RX` / `_GLOBAL_TRAP_OFF_RX` 补 `re.MULTILINE`
  （原来 `^…$` 对整份多行文本恒不匹配，77/77 台全读成 `default`；修后
  `3 enable / 74 default / 0 disable`，与备份逐行统计逐一吻合）；
  `_trap_parts()` / `trap_capability()` 的 docstring 把「IFNET 缺行 = off」
  订正为「配置未见显式行 = 未证实」。**不改 `missing` 中文串**
  （`_TRAP_DRAFT_MAP` 逐字 + `push_route` 前缀两处映射共用），
  **不改 §30.1 四态判定结果**（改口径会动全网 77 台 state 与下发通路，须另拍板）。
- **前端**：下发 `el-dialog` 加 `append-to-body`（Element Plus 默认
  `appendToBody=false` 会关掉 Teleport，弹层跟着隐藏的 `v-show` section 一起
  `display:none`——这才是原来必须先跳页的真正原因）；`capGotoTrapPush` 去掉
  `location.hash`、抽屉保持打开，点了就在能力自检页就地弹同一个对话框；
  `openTrapPush(..., readonly)` + `trapPushReadonly` 双护栏，白名单外的台只给
  「在此只读走查（不写设备）」，`确认下发` disabled 且 `trapPushApply()` 再拦一道。
  **后端三端点与 dry-run → apply 闸门一行未改**（会话鉴权、digest+fingerprint、
  单台上限、总开关、逐条 username 审计原样保留）。
- **文案**：列头改 `trap 配置（离线）`、列表标签加「（未证实）」、证据表改
  「配置里有 IFNET 显式开启行」、抽屉新增证据边界说明（只影响链路 up/down、
  缺行是证据不足不是设备没开、看真实报文去 trap 事件页、撤销有残留别直接补）、
  修复参考加同样警示、导语补「具备 = 四项全齐」。
- **验收**：真库只读 9 条全过（`test/2026-11-09-capability-ifnet/real_db_check.py`），
  jsdom + 真 Vue/Element Plus 挂载 22 条全过（含不跳页 / 弹层在 body 层 /
  假 API 走到 preview 且确认下发禁用），新增 `test_capability_ifnet.py` 17 条，
  全量回归 **1426 OK / 0 FAIL**（14 条按惯例因周期采集同库批量写 skip）。
  全程未连设备、未写库、未下发任何配置。

### 2026-11-09 12:18:18 — 验：§30.11 三层验收 + 重启窗口兼容

- **重启窗口**：前端读磁盘即时生效、后端端点要重启才生效。旧响应不带
  `evidence_age_days`，模板把天数包进 `v-if != null` 并用 `&nbsp;` 占位
  （Vue 会 trim 普通前导空格，否则出现「核对21.1 天」连字），避免印出
  `undefined 天`。改的是 `frontend/static/index.html` 两处（列表行 + 抽屉首段）。
- **验收留档** `test/2026-11-09-capability-evidence/`：`real_db_check.py`
  （真库只读 GET 能力端点，8 条断言）、`render.mjs`（jsdom + 真 Vue/Element
  Plus 挂载，15 条：文案、两行时间、抽屉、无渲染期异常）、`NOTES.md`。
- **最终全量回归** `scripts/run-regression.sh be`：1409 OK / 0 FAIL
  （14 条按惯例 skip）。前端 ratchet `test_ui_templates` + `test_frontend_b4`
  单独复跑 22 条 OK。
- **待用户在宿主机执行**：`systemctl restart netpulse-api`。本沙箱
  `systemctl restart` 连试两次均 `Connection timed out`（进程仍是 11:03:00
  那个），后端新判据尚未在线上进程生效；重启后超龄/缺失应从 74 降到 2。
  前端改动无需重启。

### 2026-11-09 12:12:26 — 修：能力自检把「配置未变」误判成备份超龄（§30.11）

- **为什么**：一键备份报「2 台更新、其余没变动」，但能力自检页把这批「没变动」的
  台标成「超龄，能力读数不可当真」。`store_config_backup()` 按 checksum 判重、
  内容没变不插新行 ⇒ `config_backups.created_at` 是**版本时间**（真库 74 台停在
  21 天前）；而每次成功读到设备配置都会刷新 `switches.last_backup_time`
  （内容未变也刷）。只读版本时间 = 把「版本行老」错当成「读数不可信」。
  真库实测 72 台刚核对过却被误标。
- **判据**：新增 `switch_capability.config_evidence()`，证据时刻 =
  `max(版本时间, 核实时刻)`，`judge()` 加可选 `verified_at`。三条边界：核实时刻
  早于版本时间不作数；无备份行 = 无证据；读失败/跳过的台不刷核实时刻，证据随
  时间自然变旧、超时照常红显。**不改 `backup_at`、不给「未变」补行、不加表列**。
- **改动**：`switch_capability.py`（新判据 + 模块说明）、`httpapi_protected.py`
  （能力端点传 `verified_at=sw.last_backup_time`，逐行返回 `verified_at /
  evidence_at / evidence_age_days / unchanged_verified`，`backup_stale` 语义改为
  「配置证据超龄」）、`services.py`（把「核实时刻无条件刷新」写成注释并钉住）、
  `frontend/static/index.html` + `app.css`（列头改「配置版本 / 核实」，两行分别
  显示版本与核实、绿字「内容未变 · … 已核对」、红字「距上次核对 N 天，读数带时效」，
  汇总标签改「证据超龄/缺失」，抽屉首段说明版本时间为何不变；「不可当真」退役）。
- **回归钉子**：`test_switch_capability.py` 加 `ConfigEvidenceTests` + 端点 3 条；
  `test_backup_batch.py` 加 `VerificationClockTests`（真 SQLite 跑单台备份，证明
  未变不插行但核实时钟刷新、版本时间不改写）与源码 ratchet；
  `test_ui_templates.py` 钉文案、`test_frontend_b4.py` 的 `fmtTime` 计数 9→10。
- **验收**：真库只读 GET 能力端点 → 旧口径 74 台超龄/缺失，新口径 **2 台**
  （剩下 2 台确实 12.1/21.1 天没核对过，仍红显，没被洗白）；73 台「版本旧但
  刚核对过」、72 台被纠正。`test/2026-11-09-capability-evidence/` 留了
  `real_db_check.py`（真库只读）与 `render.mjs`（jsdom + 真 Vue 挂载，15 条全过）。
  全量回归 `scripts/run-regression.sh be`：1409 OK / 0 FAIL（14 条按惯例 skip）。
- 设计只写入 V7 §30.11，旧版本文档不新增。

### 2026-11-09 11:22:22 — 验：一键备份三层验收（不连设备）

- api 于 11:03:00 重启后新端点生效（无 Bearer 返 401）、静态页取到新卡片。
- `test/2026-11-09-batch-backup-smoke/backend_e2e.py`：真 ASGI app + 真达梦库 +
  真会话，只把 `run_one`（SSH）与 `_audit` 换假实现。21 条全过：真库 77 在册 /
  76 在线 / 1 失联，POST 202、重复点击 409、实测峰值 8 ≤ 上限 8、76/76 完成、
  计数守恒、F5 接回、未知批次 404、结束后可再起第二批。
- 同目录 `render.mjs`：jsdom + 仓库自带 Vue/Element Plus 真挂载配置备份页，
  19 条全过（卡片、进度条、并发反馈、逐台结果、点击→轮询→终态、按钮禁用与恢复、
  0 渲染期异常）。合成快照驱动，不连设备不连库。
- 真浏览器（`smoke.mjs`）本沙箱跑不了：`ulimit -v` 硬上限 4 GB，chrome 连
  `data:` 页都 core dump，Node undici 的 WASM 也 OOM；脚本与复现步骤留在目录里，
  供无此限制的机器执行。详见该目录 `NOTES.md`。
- **明确没有在真机上发起全网备份**：76 台同时 SSH 是运维动作，不是实现验证，
  留给操作者在页面上点。

### 2026-11-09 10:58:54 — 加：配置备份页「一键备份」（并发上限 + 过程状态，§30.10）

- 用户要求：配置备份页加一个按钮，点一次把所有在线交换机各备份一次，要管住备份任务并发数量并显示过程状态。
  原来只有「选一台 → 读取并备份这一台」的同步端点，批量入口不存在；`collect/round` 与
  `status/refresh` 催的是 SNMP 轮询，那条链**不写** `config_backups`，不能拿来当一键备份。
- 新增 `backend/netpulse/backup_batch.py`：在线筛选（与状态页共用 `status_service.reach_of`，
  失联/状态未知/暂停/非华为或停用四类跳过原因分别报数）、`ThreadPoolExecutor` 硬并发上限
  （默认 4，后端 clamp 到 1..8）、进程内批次状态机（含**实测**峰值并发、逐台结果、
  深拷贝只读快照、TTL/数量回收、重复 `start` 拒绝、达梦 `-6403` 死锁单次重试）。
  **不复用** `stores.configured_workers()`：那是 SNMP 采集的 W（可配到 19），与 SSH 读配置
  是两条独立链路。
- 三个新端点挂在 `protected`（统一鉴权）：`POST /api/v1/config-backups:batch` → 202 +
  `batch_id`；`GET /api/v1/config-backups:batch/{id}` → 过程快照（前端每秒轮询）；
  `GET /api/v1/config-backups:batch/current` → 最近批次 + 当前在线快照（进页面 / F5 接回进度）。
  0 台在线返回 `409 no_online_switch` 并带 scope；已有批次在跑返回 `409 batch_running`。
- 逐台仍原样复用 `services.backup_switch_config`（checksum 相同不新增、按原文修正链路字段、
  逐台写 `config.backup` 审计），每个工人自己开 `Session` 并提交，一台失败不连坐；批次开始
  另写一条 `config.backup.batch` 审计。
- `running_config.fetch_running_config` / `services.backup_switch_config` 加可选
  `conn_timeout`：批量路径显式传 30（R019C10 / R020C10 建链实测 14.7~17.7 秒，原 20 秒
  压在边缘，见 §21.6.10）；单台按钮缺省仍是 20，既有行为不变。
- 前端 `index.html` / `app.js` / `app.css`：一键备份卡片（并发台数可调 1..8、按钮禁用与
  loading、在册/在线/跳过说明、进度条、新存/未变/失败/在跑/峰值/用时、逐台结果表 +
  「只看失败」），跑完不撤进度；轮询定时器在 `onUnmounted` 成对注销，换批次丢旧回包；
  `messages` 补 4 条人话错误。所有模板引用的名字都在 setup 定义并导出（§30.8 纪律）。
- **顺带补一个 ratchet 洞**：FastAPI 0.143 起 `include_router` 只往 `app.routes` 放一个
  `_IncludedRouter` 懒占位，`test_asgi_smoke.py` 此前遍历 `app.routes` 时 protected 上
  10 条路由一条都看不到（缺 import / 漏鉴权都能全绿上线）。新增 `_effective_routes()`
  展开后再交给「新端点必须带鉴权依赖」与「每条路由冒烟不 500」两条判据。
- 新增 `backend/tests/test_backup_batch.py`（12 条，全部离线：不连设备、不连达梦）。
  全量回归 1396 OK（skipped=14，仍是周期采集同库批量写套件）。
- 设计只写 V7 §30.10；旧版本文档不再新增。

### 2026-11-09 09:39:23 — 修：能力自检页「在线」与设备状态页对不上（两套口径合一，§30.9）

- 用户对出来：状态页 76 台在线、能力页 4 台在线。成因是两页各自定义在线——
  状态页读状态探测（`switch_status.state`），能力页读 `switches.last_collect_time`
  （**配置采集**节奏，现场 73/77 台超过一天才采一次，最久 135 小时）。
  采集节奏不是可达性：拿它当在线，等于把「昨天备份过配置」说成「此刻设备在线」，
  而这张页面的用途恰恰是判断「现在能不能对这台下发」。
- 定案：在线只有一把尺子。`status_service.reach_of()` 从 `_row()` 抽出，两页共用；
  阈值取 `collect_health.freshness()` 的 `threshold_sec`（与状态页横幅同一个数）。
- 三分而不是两分：在线 / 失联（样本新鲜但不在线）/ **状态未知**（样本过期或从未
  采到）。界面把未知画成灰色「未知」+ 最后采样时间 tooltip，**不许并进失联**——
  采样过期时说设备掉线是在编造结论（同 §26.3 两个正交维度）。
- 端点：`summary` 新增 `offline` / `status_unknown`，行级新增
  `reach` / `status_fresh` / `status_at` / `status_age_sec`；`online_window_sec`
  退役为 `status_window_sec`（状态样本过期阈值）。
- 顺手清掉已否证的死代码 `_TRAP_PUSHABLE_FW`（并集白名单口径，§30.7 已否证）。
- 真库（09:33 重启后实测）：在册 77 / 在线 **76** / 失联 1 / 未知 0，与状态页一致；
  唯一非在线 `241.51|17-2#_BZJ3`（unreachable，样本新鲜）。
- 测试 +3（口径共用、过期≠失联、阈值同源），全量回归 1384 OK（skipped=14）。

### 2026-11-09 09:10:57 — 修：能力自检页「只剩一段文本」＝模板引用未定义变量（+ 页面级冒烟留档）

- 用户反馈能力页打开「只有一大段文本」。服务、端点、静态文件全正常，用真浏览器
  （puppeteer-core + 系统 chrome）复现出真因：页面模板汇总条用了 6 处
  `capSummary.total` 等，而 `app.js` 的 setup 里**从未定义 `capSummary`**
  （Phase 1 只在模板里写了名字）⇒ `TypeError: Cannot read properties of
  undefined (reading 'total')`，渲染在那一行中断，页面停在页头导语。
- 修复：`capSummary` 由端点 `summary` 派生（`computed`）并导出；顺手修同类隐患
  `probeReasonText`（在批量探测结果明细里被引用但没导出，展开那一刻才炸）。
- 抽屉证据表不再渲染嵌套对象：`push`（缺件→指令包映射）原样塞进
  `el-descriptions` 会显示成一串 JSON，改由下面的结构化区块呈现。
- trap 列「可下发/部分可下发」角标改独占一行——挤在「残缺 缺 …」后面会被列宽
  裁成「部分可…」，而「部分」正是必须看见的字。
- 新增 ratchet `backend/tests/test_ui_templates.py`（3 条）：模板表达式里的根
  标识符必须在 `app.js` 定义**并**从 setup 导出（剔除属性名、对象键、箭头形参、
  `v-for`/插槽局部量、`#pp-body` 子组件模板）。修 `capSummary` 前这条是红的。
- 新增 `test/2026-11-09-ui-smoke/`：真浏览器逐页冒烟（15 页 0 异常、能力页 77 行），
  静态扫描只能查名字存不存在，**渲染有没有炸只有真浏览器知道**。
- 全量回归 1381 OK（skipped=14）。

### 2026-11-09 08:48:06 — 修：能力自检页在桌面端**点不到**（只进了 quick-nav）

- 用户重启 api 后反馈「网页中没找到能力页」。排查：服务在 8080、静态文件已是
  最新（`curl /` 里 4 处「能力自检」、`app.js` 有 `capGotoTrapPush`），排除缓存。
- 真因：`能力自检` 只加进了 `<nav class="quick-nav">`，而 `.quick-nav` 在
  `app.css:214` 是 `display: none`，只在窄屏媒体查询里显示；桌面端走的是
  `el-menu`，14 项里没有它 ⇒ 桌面上**没有任何入口**，只能手输 `#capabilities`。
- 修：`el-menu` 新增「运维」子菜单装 `设备能力自检`，与 `pageMeta.capabilities.group
  ="运维"` 对齐；`default-openeds` 补 `ops`。
- 加 ratchet `backend/tests/test_ui_nav.py`（5 条）：每个 `<section v-show>` 与
  `pageMeta` 键都必须能在桌面菜单里点到；菜单项反过来不许指向不存在的页面；
  `quick-nav` 不要求全覆盖（`credentials` 历来不在），但不许有幽灵目标；
  另钉一条「capabilities 两处导航都在」的复现用例。修前该测试会红。

### 2026-11-09 08:26:38 — 「可下发」接成动作入口（Phase B 第一段，§30.7）+ 修正 pushable 虚报

- 用户重启 api 后要求继续。先验生产：api 08:09:31 起、`/api/v1/config-templates`
  与 `/api/v1/switch-capabilities` 均 401（路由在位）、日志无异常；签发临时会话实测，
  77 行 / 模板 84 行 / 修复参考 trap 77 台走模板库。
- **修虚报**：`pushable` 原取「固件在任一指令包白名单里」的并集，但两包白名单
  互不相交（`trap-target`={R024}、`snmp-link-trap`={R010,R021C01}），R024 缺
  notify-view 时其实一件都补不了却显示可下发。改为「缺的件真被某个包覆盖」。
- 新增 `switch_capability.push_route(missing, firmware)`：缺件按前缀映射到包
  （notify-view/全局开关/IFNET→snmp-link-trap，target-host→trap-target），
  不在该包白名单的进 `uncovered` 不许预选；`order` 恒 link-trap 在前（.26 实证）。
  挂进 `trap_send.detail.push`，与 `PACKS` 同源。
- 前端：角标在 `uncovered` 非空时写「部分可下发」；抽屉加「下发（缺的件 → 指令包）」
  块与「去下发（预填这台）」按钮（切到交换机页再开既有对话框，对话框是该 section
  的子节点）；对话框加指令包选择 + `snmp-link-trap` 的风险确认勾（未勾前端直接拦，
  不靠后端 400），该包不显示接收地址、预览文案改为「按缺件逐条生成」。
- 真库：可下发 28 台 = link-trap 27 + trap-target 1，49 台一件都补不了（缺
  target-host 的 76 台中多数固件不在 pack 1 白名单）——计数与旧口径巧合相同、
  构成完全不同。单测 +7（能力自检 29→36），全量回归 1373 条 OK（skipped=14）。

### 2026-11-08 14:45:36 — 配置模板库落地：第 31 张表 `config_templates` + 种子导入 + 能力页查表优先（§30.6）

- 用户问「有没有专用表存不同固件的配置模板，以后要把 NTP/时区/syslog 都纳入」——
  拍板**双层**：`firmware_profiles.json` 仍是证据底账（代码管理、普查可重建、恒
  executable=False，不动）；新建 `config_templates` 表存**可下发模板**，运营可维护、
  改模板不发版。
- DDL `sql/dm8/022_config_templates.sql`（已在达梦执行）：固件×能力×缺件键唯一，
  `write_verified`/`hazard_note`/`source`（dictionary / peer_backup / manual）/
  `created_by` 随行——「可维护」不豁免证据纪律。
- 种子 `netpulse/config_templates.py`（CLI `--dry-run` 幂等）：字典 13 固件 trap 家族
  52 行 + 同固件具备备份真实行参数化（IP→`<IP>`、时区名→`<NAME>`）32 行 = 84 行落库；
  manual 行绝不覆盖、异源冲突不动行、同源重导=修正。修了一个 bug：peer 采样原按
  「每台」取样本导致同固件重复行撞唯一键，改为每固件每能力一条。
- 查询端点 `GET /api/v1/config-templates`（只读、可按能力/固件过滤）；能力页修复参考
  **查表优先**（trap 全件命中才用表，否则回退 §30.5 字典/同固件备份），抽屉逐行展示
  write_verified 与 hazard。新增 `switch_capability.remediation_from_templates()`。
- 测试 +12 条（收割/幂等/查表优先/端点）；单测 41 条绿。真库冒烟：修复参考来源
  trap 77 台全模板库、非 trap 26 台模板库 + 1 台本机历史。全量回归见下一条目。

---

### 2026-11-08 14:16:50 — 能力自检第二轮：残缺归因（丢失 vs 未配置过）+ 修复参考从固件命令记录生成（§30.5）

- 用户指出的缺口：残缺可能是**配置丢失**也可能是**从未配置过**，只看最新备份分不开；
  修复不能靠「从备份整份还原」，要按缺的件从**已知固件版本的配置命令记录**里找对应条目定点下发。
- 后端 `switch_capability.py` 新增三函数：`cause_for()`（历史备份用同一套判据函数复判——
  判出过「具备」→ lost 疑似丢失；从未 → never；无历史 → unknown；线索不是定论）、
  `trap_remediation()`（缺失件**逐字映射**固件字典 `command_drafts`，原样透传
  executable=False / verification_pending / write_hazards 与撤销残留警示；未建档固件拒绝）、
  `peer_reference_for()`（syslog/时区/NTP：先本机更早备份——丢失前原值即恢复值，
  再同固件具备设备的最新备份真实行；查不到如实给 null 待字典补录，不许编造标准语法）。
- 端点改一次取**全部**备份（82 份/447KB 全内存无压力）：最新份判能力、历史份归因、
  最新备份集兼做同固件样本池；响应每能力新增 `cause` / `remediation` 两键，四态不动。
- 前端抽屉：归因标签（lost=warning 色）+ 修复参考块（命令行 mono + 三层警示：
  代际默认需逐台核 running config / undo 残留 / 下发走 dry-run→apply 闸门）。
- 测试 21→29 条；全量回归 1354 绿。真库冒烟：归因抓到**时区 lost 1 台**
  （历史判过 ok 现已无时区行，参考行即丢失前原值）；trap 修复参考 77/77 全字典映射；
  同固件参考 27 条、无参考 8 条。api 需重启生效。

---

### 2026-11-08 12:10:31 — 设备能力自检页面 Phase 1：四态判据后端 + 前端页面（§30）

- 新增 `netpulse/switch_capability.py` + `GET /api/v1/switch-capabilities`（统一鉴权、只读、不连设备）；
  前端新增「能力自检」页（列表 + 汇总条 + 筛选 + 证据抽屉）。判据全部来自最新配置备份离线解析。
- 四态语义按用户拍板钉死：**残缺 = 有部分命令但使能不完整（纯配置维度）**；
  **可下发 = 叠加在残缺/无上的动作角标**（固件在指令包实测白名单内，白名单并集直接读
  `PACKS` 不另抄口径）；trap 具备要求 target-host 指向 NetPulse（env
  `TRAP_RECEIVE_ADDRESS`，未配置降级「配了即具备（指向未核）」并如实标注）；
  syslog/时区/NTP 预留下发入口但禁用（无指令包）。
- 备份超龄（D5）：照常判、红显时效、不隐藏读数——真库全网备份停在 10-28，
  「整行降无备份」会让页面没用；`no_backup` 只留给真没有备份的行。
- 测试 21 条（判据边界 + 端点层）；`test_frontend_b4` 的 fmtTime 计数 ratchet 8→9。
  真库冒烟：trap 77 残缺 / 可下发 28；syslog 51/26；时区 71/6；NTP 73+1+3；
  在线窗口内 3、备份全部超龄——页面如实暴露，不是故障。全量回归 1346 绿。
- api 需重启才有该端点。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。时间戳格式为 `YYYY-MM-DD HH:mm:ss`（本机时间，24 小时制），**精确到秒，不使用纯日期**。

---


### 2026-11-08 11:05:19 — PLAN §11 完成度总账：第一波+试点 ≈95%，接收侧 ≈100%，下发核心 ≈90%，收益面 2/77

- 对照计划全部批次与 §6 判据逐条评估；未闭合 8 项按后果排序（自激环防护
  从未真机验证排第一——`self_loop_dropped` 恒 0，批量下发前必须补
  「锁窗口内下发 + 观测丢弃」；前端无第二包入口次之）。

### 2026-11-08 10:48:51 — `.26` 试点端到端闭环：真实 link_down/link_up 落 `trap_events`（accepted）

- 授权范围内对 G0/0/48（weixiujian，唯一 oper=up user 口，ifIndex=52）执行
  `shutdown → undo shutdown`（中断 ~10 秒）：`trap_events` id=27 `link_down`、
  id=28 `link_up`，均 accepted、端口名解析正确；口恢复 up/up，IFNET 开关未受影响。
- **ignored_type 模式钉死**：每次链路变化 `.26` 发 1 条 IFNET trap（accepted）
  + 2 条伴生其它类型（ignored）；listener 不记 OID，点名列为改进项。
- 外部端点修复（`8b14366`）经宿主机重启 api 后实测生效（pack 正确识别）。
- 留档 `link_event_26.py` / `link-event-26.json`。

### 2026-11-08 10:32:47 — `.26` 试点 apply 闭环：pack-2 / pack-1 双 applied，配置面三件套+target-host 全部真机在位

- pack-2（`snmp-link-trap`）apply **48.9 秒 applied**：notify-view 追加、全局
  `trap enable`（**R010 的 `[Y/N]` 交互确认由产品通道 `confirm_prompt` 实测答上**）、
  IFNET feature on；读回门禁 `all_configured=true`。`risk_confirmed=true`
  进指纹 / 票据 / 审计。
- pack-1（`trap-target`）apply **applied**：`risk_confirmed` 豁免固件白名单
  （detail 记 `firmware_gate_override`），读回 target-host 块匹配。
- 设备端只读复核（`inspect_26.py`）：target-host / IFNET `Current=on` 双确认；
  `display trapbuffer` 空。
- listener：`.26` 包到达且 v3 解码成功（`ignored_by_source` 有它，端口疑虑
  解除——§21.6.9 的 162→4162 转发在位）；2 个 `ignored_type` 类型不可考，
  「ignored_type 记 OID 明细」列为改进项。
- 剩余：真实链路事件验证（等现场拔插）；api 再重启一次吃进 `8b14366`。

### 2026-11-08 10:12:02 — 修复外部 HMAC 端点漏传 `pack` / `risk_confirmed`（B 例外通道收口）

- `POST /api/v1/external/ops/trap-target:dry-run` 此前不认识请求体里的 `pack` 与
  `risk_confirmed`，恒按 `trap-target` 判——外部调用方传了也会被静默忽略
  （2026-11-08 上午 `.26` 试点实测暴露：pack-2 请求得到 pack-1 的
  `firmware_not_tested` 拒绝）。现与会话端点同口径透传；apply 侧本就靠
  `dry_run_digest` 绑定，无需改。
- 相关套件 59 条 OK。

### 2026-11-07 23:19:45 — `snmp-link-trap` 在 `.26` 真机 dry-run 通过；`LINK_FEATURES` 硬编码退役出闸

- **例外通道补第二种用法**：`risk_confirmed` 可显式豁免**任何包**的固件白名单
  （`skip_firmware_gate`，豁免进 detail/审计；不传确认位时行为与历史票据逐字节兼容）。
  试点需要 pack-1（target-host）跑在 R010 上，而它的白名单只有 R024——豁免即答案。
- **`LINK_FEATURES` 硬编码退役出闸**（§21.6.10 硬结论 1 的落地）：pack-1 前置的
  feature 判据改按固件字典 `link_trap_names_for()`（IFNET linkUp/linkDown），
  56 台不再被 RUMNG 名字误判 `missing_feature_trap_switch`；常量仅剩
  `firmware_capability` 对照展示在用。
- **`.26` 真机 dry-run（只读，零写命令）**：`snmp-link-trap` → **planned**
  （3 条命令与设计一致：notify-view 逐字追加 / 全局 `trap enable` / feature 级
  enable；undo = `trap disable` + 原 group 行，均为 `.26` 实测形态）；
  `trap-target` → **refused `missing_notify_view`** —— 顺序约束（先 pack 2 后
  pack 1）由真机证实。留档 `test/2026-11-07-link-trap-pilot/`（脚本 + 两份
  票据 JSON + NOTES，含 apply 须知与三个未验证点）。
- 全量回归 1325 条 OK（skipped=14 既有闸门）。**停在 apply 前**：
  需 api + ops-worker 重启换新代码后，按 NOTES 的顺序执行。

### 2026-11-07 22:58:54 — B 拍板落地：第二个指令包 `snmp-link-trap` 注册，例外通道与交互应答实现（试点 `.26`）

用户拍板选 B、试点台 `.26`（id=111 / V200R010C00SPC600；三张底牌——pack-1 白名单不含
R010、交互式 Y、零残留基线将消失——已摊明并接受）。本轮交付：

- **`snmp-link-trap` 包**（`config_pack.py`）：把链路 trap 的设备侧三块前置
  （`notify-view` / 全局开关 / feature 开关）补到指定台。命令按台现算、逐字追加
  group 行；前置查「还缺什么」（与 pack 1 的「缺即拒绝」相反）；固件白名单
  {R010, R021C01} = 本包命令形态有写证据的代际，与 pack 1 的 {R024} 不互推。
  撤销命令**只收录实测过的正向形态**（`trap disable` + 原 group 行，均为 `.26`
  五次零残留验证；feature 级撤销不收录，语义回滚靠全局 disable、零残留靠重启）。
- **例外通道**：`requires_risk_confirmation=True` 的包 dry-run 必须
  `risk_confirmed=true`（400 否决）；确认位进指纹（确认前后是两张票）、票据、审计；
  `request_apply` 与 `_apply_one` 各自复核（纵深防御）。白名单、sysname、
  per-host 锁、Redis 写拒绝等其余门禁全部不变。
- **通道交互应答**：`NetmikoChannel.send_config_line(confirm_prompt=…)` 只在回显
  真出现提示才补发 Y（V200R010 实测非交互形态直接通过的同一路径、行为不变）。
- **dry-run/apply 流程 plan 化**：`pack.plan()` 统一「前置 → noop → 命令」，apply
  支持多命令逐条 feedback 门禁；读回门禁按包分派（pack 2 = 重读三份原文重跑
  plan，noop 才算成功——Current 没变 on 就 `readback_mismatch` 不假成功）。
  会话端点接受可选 `pack` / `risk_confirmed`，缺省行为不变。
- 已知未验证点（试点即验证，见 PLAN §8）：feature-name enable 在 V200R010 的
  接受性/交互性/与全局 disable 行并存行为；pack-1 `undo target-host` 在该代。
- 单测：新增 `tests.test_config_pack_link_trap` 17 条；更新三处注册表 ratchet；
  全量回归 **1323 条 OK（skipped=14，既有闸门）**。

### 2026-11-07 22:08:46 — 更正 21:20 后果评估：feature 开关开启即时生效、无需重启，「重启窗口」不是开启路径（PLAN §8）

用户追问「开启 ifnet 开关是不是要 save 并重启才生效」暴露了 21:20 评估里的表述错误：
**开启是运行配置改动，立即生效**（`.26` / `.27` 实测开关打开即发通知），不 save 是为留
重启回基线的退路；重启只是清除撤销残留的手段。21:20 写的「开 feature 两条路之一是
不 save 重启」已撤销。修正后的选项：**A. 维持门禁、现场人工逐台敲**（立即生效、无需
重启，代价 77 台人工 + 回滚留一行）；**B. 放宽产品门禁**（接受「语义可回滚、零残留
需重启」例外，V7 §21.6.5 需开显式例外通道，不许悄悄改 `executable` 语义）后批量下发
三件套（feature 开关 + notify-view + target-host），同样无需重启；**C. 不铺开**。
「纯 notify-view 包收益面 ≈ 0」的结论仅在 C 成立。

### 2026-11-07 21:20:10 — write-67 实测后果评估：纯 notify-view 包收益面 ≈ 0，批量下发原前提不成立（PLAN §8 待拍板）

部署验收（用户 21:12:59/21:13:00 重启 api + trap-listener；ops-worker 因
`firmware_profiles` 仅被独立 CLI 引用、`config_pack` 未改而无需重启）五条判据全绿：
USM 注册 `{'local': 2, 'device': 77}`、跳过 `{}`、失败 0；Redis
`netpulse:trap:registration` 与**新键 `ignored_by_source`（值 `{}`）**生效；
计数全部归零、`published_at` 持续刷新；api 端点 401 正常、启动日志无错误；
worker/beat/maintenance active、`collect:due` 77 成员，采集未受扰动。

**只读推断（不连设备、不改代码，已记 PLAN §8 第 4 条待拍板）**：feature 开关
写命令族被 write-67 排除后，第二个指令包若只含 `notify-view`：
出站关能通，但 77 台 `IFNET linkUp/linkDown` Default 全 off（仅 `.27` 已人工开
且已配 target-host）⇒ **配完无新设备发链路 trap**；开 feature 只剩被排除的
写命令或逐台重启两条路，均不可批量 ⇒ **「批量下发可灰度化」原前提不成立**。
建议降级为「按台评估的现场动作」，Trap 收益面暂锁定单台；
`ifLastChange` 作为替代信号的相对收益上升。等用户拍板：接受现状 or 立重启窗口专项。

### 2026-11-07 21:05:12 — write-67 受控实测收尾：撤销否证升级为两固件代际，字典与 V7 同步回写

把 19:00–19:57 那轮已闭环但未回写的实验补齐文档与代码回写（实验本体上一会话完成，本轮只做回写与提交）。

**实验事实（`test/2026-11-07-trap-write-67/`，`241.67` = id 2819 / `V200R021C01SPC200`）**：
① `undo snmp-agent trap enable feature-name IFNET` 后 running config 哈希停在
`1bb335d5…`、`undo` 重发回显为空 ⇒ **「undo 撤不掉 undo」跨固件代际成立**（此前只有
10-14 一次非受控事故）；② **正向下发原值 `snmp-agent trap disable feature-name IFNET`
也未能恢复基线**——推翻 V7 §21.6.10 原推荐「撤销一律正向下发原值」的通用性；
③ 精确配对形态（`… IFNET linkDown`）被设备拒绝 `Too many parameters`；
④ 恢复路径 = 不 save 重启：授权重启 319 秒后哈希**精确回**基线 `49a5f47ca654…`、
残留清零、IFNET 仍 off/off、启动配置全程无 trap 行。首跑脚本曾被外层 `timeout 300`
SIGTERM 打断（`finally` 不执行），`finish_67.py` 补完 + 只读复核后确认无半条命令挂设备——
教训已写进该目录新增的 `NOTES.md`。

**回写内容**：
- `test/2026-11-07-firmware-probe/build_profiles.py` 两条 `write_hazards` 更新并重建
  `backend/netpulse/firmware_profiles.json`（13 profiles 同步）：`undo_feature_switch_leaves_residue`
  证据补第二代际与恢复路径；`global_trap_enable_is_interactive` 结论由「撤销一律正向下发
  原值」改为「撤销形态没有跨固件通用的安全解，必须逐固件实测」。
- V7 §21.6.10：硬结论 5 补「不改默认 15s」的评估闭环（`assess_conn_timeout.py`：
  13 种固件 15s 下仅 1 种失败且 30s 同样失败、非超时故障 ⇒ 改默认值没有收益）；
  四条下发纪律第 2 条与风险台账两行按实测更新；否证段落升级为两代际证据。
- `test/2026-11-05-trap-plan/PLAN.md` §8 第 4 条追加 ★ 闭合记录。
- `test/2026-11-07-trap-write-67/`（NOTES + 3 脚本 + 3 结果 JSON）、
  `assess_conn_timeout.py` 与评估留档一并入库；均不含管理 IP，cipher 已打码。
- 单测 `tests.test_firmware_profiles` + `tests.test_firmware_capability` 39 条全绿
  （hazards 只改文本，id 与条数钉点不受影响）。

### 2026-11-07 18:25:22 — 13/13 固件实测闭环：超时假失联订正、只读能力自查、撤销否证与 `ignored_type` 分桶

承接上一轮给的三条后续建议，先回查再动手，其中两条旧结论被证据推翻。

**① 「2 种固件全网段不可达」是错的**：这 9 台 TCP 22 全通且回 `SSH-2.0--`
banner；对 `id=405` 逐组试 netmiko 参数，`timeout=60 + banner_timeout=30 +
auth_timeout=30 + global_delay_factor=2` 仍在第 10.1 秒抛 `No existing session`，
只有 `conn_timeout=25` 能成功（15.9s）。⇒ **只有 `conn_timeout` 起作用**，
这两代设备建 SSH transport 要 15~17 秒，`probe.py` 原先的 10/12s 把它们
误判成 `unreachable`。改 30s 复测（17.66s / 14.73s，两台都 `ok`）⇒
**13/13 全 `live_probe`、`backup_only` 归零**，字典已重建。产品
`enforce_service.connect()` 默认 15s 正好压在边缘，但**本轮不改默认值**
（会改变全网采集节奏，须单独评估），只在 `profile.connection` 与
`fp.min_conn_timeout_for()` 给出 ≥30s 的结论交给后期能力自查 / 命令下发。

**② 「逐代验证 `trap enable` 能否撤销」不该重跑**：回查
`test/2026-10-14-trap-readonly/NOTES.md`，`.27` 事故已完整实证：`?` 探针因
`trap-name` 可选而**把命令真实执行了** ⇒ `snmp-agent trap enable feature-name
IFNET` 被接受；随后 `undo` 让原行消失却多出 `undo …` 这一行，再 `undo` 无效，
VRP 全局视图没有「删除某行配置」操作 ⇒ running config 无法零残留。在唯一
干净的 `.26` 上重复一次只会永久留下同一条残留、且得不到任何新信息。
⇒ 本轮 **0 条写命令**，改为 `recheck_baseline.py` 零写入复核（running config
sha256 仍逐字节等于 `ae6e9018…`、11 行 SNMP、无 target-host / notify-view、
`IFNET linkUp/linkDown = off/off`，`baseline_intact`），并把 4 条
`write_hazards`（2 条 blocking）随 `drafts()` 一起返回。

**交付**：

- `firmware_capability.capability_report()`：把 `inspect_config()`（配置前置）、
  `self_check()`（feature 开关）、`write_hazards`（撤销风险）摆在一起的只读报告；
  `verdict` 恒 `inspection_only`、`feature_switch_reversibility` 恒 `fail`，
  **从不给下发许可**。
- `config_pack.trap_feature_state()` 改小写比对：YunShan 的 `linkup/linkdown`
  原先会静默返回 `None`，在 `prerequisites()` 里与「feature 不存在」同形。
- `trap_stats` / `trap_listener`：补 `ignored_type` 按源 IP 分桶，快照写独立
  Redis 键并在 `/api/v1/trap/stats` 的 `published.ignored_by_source` 读回；
  `None`（旧进程没上报）与 `{}`（没有忽略事件）分开，不参与对账、不落库。
- 文档：V7 §21.6.10 订正 13/13、连接参数、写命令风险台账、可观测性；
  `NOTES.md` 增 §7 超时归因 / §8 撤销否证；PLAN §8 第 4 条回写；
  `probe.py` / `retry.py` 默认超时改 30s 并留可复跑脚本 `slow_retry.py`。

**刻意不改**：`config_pack.PACKS` 仍只有 `trap-target`、
`TRAP_TESTED_FIRMWARES` 仍 1/77、`prerequisites()` 门禁不变、
产品 `connect()` 默认超时不变。第二个指令包**仍不注册**。

验证：新增 25 条单测；全量 `Ran 1306 tests OK (skipped=14)`、0 失败
（14 条批量写套件因周期采集在跑被既有闸门跳过，非本轮引入）。
管理 IP 与密钥已脱敏。

### 2026-11-07 17:24:19 — 固件命令字典：13 种固件只读普查，把「单固件事实」改成按代际查表

用户要求「把各种不同固件对应的命令都记录好，后期做设备能力自查、命令下发都用得到」。
回查发现 `config_pack.prerequisites()` 把三样东西写死成单固件事实：固件白名单
`TRAP_TESTED_FIRMWARES`（1/77）、`LINK_FEATURES` 硬编码的
`FMRuMngRuPortLinkUp/Down`、以及「按这两个名字读 `trap all` 的 Current 列」。
`.26`（V200R010）单变量实验已提示后两条不普适，本轮用真机只读普查把它坐实并沉淀。

**做法**：13 种固件各抽 1 台，只发白名单里 6 条 `display`（守卫自检拦下 9 条
写形态/全文读反向用例），不进 `system-view`、不写配置、不写库、不 `save`；
连上先比 `base_prompt` 与台账名，cipher/community 解析前打码，`trap all`
全文不落盘。首轮 8 台可达、5 台 `NetmikoTimeoutException`，按网段优先级换
同固件其它设备补测又拿下 3 种；`V200R019C10SPC500`（5 台）与
`V200R020C10SPC500`（4 台）**全数试完仍不可达**，如实留 `backup_only`，
不从同代固件外推。另读 77 份最新 `config_backups` 做离线语法矩阵。

**为什么改**：普查结果否掉了「按固件版本号就能唯一决定命令」这个隐含前提。

1. `FMRuMngRuPortLinkUp/Down` 只在 **2 种固件**（R021C10 20 台、R024 1 台，
   feature `RUMNG`）存在；**9 种固件（47 台）实测根本没有**，另 2 种未验
   ⇒ 硬编码让这 47 台永远判 `missing_feature_trap_switch`。
2. 11 种实测固件都有 `IFNET` 段的链路通知且 Default=off；V600R023（YunShan）
   是**全小写 `linkup`/`linkdown`**，而 `trap_feature_state()` 精确匹配会失配。
3. **同固件内部语法不一致**（V100R006C05 / R019C00 / R019C10 的 `mib-view` 根、
   全局开关、缩进）⇒ 字典只给代际默认值，下发前仍必须逐台读 running config。
4. 配置语法按代际分叉：`u2` / `%@%@` / `iso` / 省略 `group`（V100R006）、
   `%+%##` + 两行 `proxy protocol source-status`（YunShan）、
   `protocol source-status` 从 R020 起；`display version` 与
   `sys-info version` 的回显格式也分代。

**交付**：`backend/netpulse/firmware_profiles.py`（查询 API：精确串匹配、
`link_trap_names_for()`、大小写宽容的 `self_check()`、`coverage()`）+
`firmware_profiles.json`（13 种 / 77 台，证据分 `live_probe` 11 / `backup_only` 2）+
`backend/tests/test_firmware_profiles.py`（22 条）+
`test/2026-11-07-firmware-probe/`（普查脚本、三份留档、`build_profiles.py`
生成器、`NOTES.md` 完整命令对照表）。V7 新增 §21.6.10；
`test/2026-11-05-trap-plan/PLAN.md` §8 第 4 条补指向。

**没有改的**（刻意为之）：`config_pack.PACKS` 仍只有 `trap-target`、
`TRAP_TESTED_FIRMWARES` 仍 1/77、§21.6.5 步骤 5/6 门禁判据不变。
本轮**一条写命令都没验证**，所有命令草案恒 `executable=False /
verification_pending=True`；留了 8 类草案（开/关 feature、补/撤 notify-view、
开/撤全局开关、下发/撤销 target-host）与四条撤销纪律（正向重下发、
`undo target-host` 截断形态、交互式 `[Y/N]`、`<USER>` 不能写死 `u1`），
仅供后期设计指令包时查表，不构成下发能力。

**验证**：`tests.test_firmware_profiles` 22 条全绿；
`scripts/run-regression.sh be` 全量 `Ran 1281 tests OK (skipped=14)`、
0 失败（14 条批量写套件被既有闸门跳过，因周期采集在跑，非本轮引入）。
生产数据文件与全部留档的管理 IP / 密钥均已脱敏。

### 2026-11-07 16:30:23 — `.26` 真机单变量分离：`notify-view` 是出站硬阻塞，「未分离」闭合；第二个指令包的卡点改为固件代际

用户执行了上一轮留的重启（`netpulse-api` / `netpulse-maintenance-worker` 均 15:28:56 起、
`active`），并授权 **`.27` 之外再用 `241.26` 做真机测试**。本轮只做了验证与留档，
**没有改任何生产代码、没有注册第二个指令包、没有改动周期采集或数据库**。

**核心结论：V7 §15.10.1.4 记的「`notify-view` 与全局 `trap enable` 未分离」已解除。**
11-06 让 `.27` 发出来的是两行同时加，无法判定谁是真阻塞；`.27` 又带着不可再撤的
`undo … feature-name IFNET` 残留行，V7 §十五明写不宜再做写入实验。
`.26`（`id=111` / `192.127.241.26` / **V200R010C00SPC600**）是 §15.9.1 做过
`shutdown`+`undo` 复测的第二固件，配置里 `snmp-agent trap disable` 是显式行、
无 target-host、无 notify-view、接收端零包 ⇒ 干净起点。

`test/2026-11-07-trap-single-var/single_var.py` 把 `target-host`（产品模板）与
全局 `trap enable` 固定为满足，**唯一变量**是 group 行末尾的 ` notify-view HWview`；
出站探针是一次 SSH 登录/登出，**不下发 `shutdown`、不插拔、不中断业务、不 `save`**：

| 阶段 | notify-view | 动作 | `packets_seen` 增量 |
|---|---|---|---|
| C | 无 | 空等 | 0 |
| A | 无 | 一次 SSH 登录/登出 | 0 |
| B | **有** | 一次 SSH 登录/登出 | **+2** |
| D | 无（已回退） | 一次 SSH 登录/登出 | 0 |

设备侧 `display trapbuffer` 在 A（16:19:37/41）、B（16:20:33/37）、D（16:21:29/33）
三阶段**都**记了 `VTYUSERLOGIN`+`VTYUSERLOGOUT` ⇒ 排除「A/D 设备没产生事件」
与「恰好是 `.27` 的包」两个替代解释。判读 `notify_view_required`。
五次实跑 running config sha256 每次精确回到 `ae6e9018…`，撤销后独立再读一次：
SNMP 11 行 / `target-host` 空 / `trap disable` 在 / group 行无 notify-view，**零残留**。

**途中定位两处判据失误，都写进代码注释**：
1. V200R010 的 `snmp-agent trap enable/disable` 是**交互式**（`Continue? [Y/N]`），
   产品 `NetmikoChannel.send_config_line()` 发完命令立即两次 `return` 退出视图，
   答不了 `Y` ⇒ 命令被**静默取消且 running config 哈希不变**（第一次实跑就中招）。
   脚本自己实现进/退视图只为答 `Y`，并在预置后读回确认开关行变成 `… enable`。
2. **`recent` 数不到这类包**：`recent_push` 只在 `_remember()` 里、仅 `accepted` 才调，
   `ignored_type` 被 `trap_events.should_persist()` 排除，只进全局计数。
   改用 `packets_seen` + 空白/回退对照；计数快照每 10 秒发布，阶段两端各等 12 秒，
   并把写/撤配置触发的 `DATASYNC_CFGCHANGE` 排除在游标之外。
   ⇒ 顺带定位一个**产品可观测性缺口**：`ignored_type` 没有按源 IP 的读数，
   「某台设备到底发没发」界面上答不了；本轮靠设备侧 trapbuffer 绕过，不是通用判据。

**结论边界（不许外推）**：探针是 VTY 类通知、**不是链路事件**；全局 `trap enable`
被固定为满足，**「全局开关是否也必要」仍未分离**；只覆盖 1 台 1 种固件。
只读取证另查出决定性的固件代际差异：`.26` 的 `display snmp-agent trap all` 里
链路事件在 `IFNET` feature 下叫 `linkDown`/`linkUp`（**Default/Current 都 off**），
**根本没有** `FMRuMngRuPortLinkUp/Down`，而 `config_pack.LINK_FEATURES` 硬编码的
正是后两个名字 ⇒ 老固件上 `prerequisites()` 永远判 `missing_feature_trap_switch`；
全网 13 种固件、`TRAP_TESTED_FIRMWARES` 仍 **1/77**。

⇒ **第二个指令包仍不注册**，但理由从「归因未分离」升级为：补 `notify-view` 确实解出站，
老固件还压着三道闸（交互式全局开关、代际不同的链路 feature、白名单 1/77），
要做的是**按固件代际的多行指令包**，不是「补一行」。V7 §21.6.5 的禁令不撤销。

**交付**：`test/2026-11-07-trap-single-var/`（`single_var.py` 默认只读预演、
`--confirm YES` 才写、`finally` 强制逆序撤销 + 哈希回归、撤销失败重连兜底；
`NOTES.md`；4 份 `result-*.json`，SNMP 行的 cipher 一律打码）。
口径回写 V7 §15.10.1.4 更正框、V7 §21.6.5、PLAN §8 第 3/4 条、AGENTS、CHANGELOG。
**本轮无生产代码改动 ⇒ 不需要重启任何 unit**。

### 2026-11-07 15:20:21 — ifLastChange 接线前的只读评估：修换算器的 K 缺口，撤销「逐台 K 分布」提法；全量回归补齐 5 处既有红

**先说结论：接线仍未开工，且上一轮推荐的「用已有样本算逐台 K 分布」这个提法作废。**

- **两层原因都不许只写在文档里**。① 全网 77 台的 `ifLastChange` 值**从未落盘**：
  `switch_ports` 无列、`sql/dm8/` 无 `last_change`、`collect_columns.py` 未引
  `IF_LAST_CHANGE`；10-16 / 10-17 两批「8 列含 ifLastChange」波次留档存的是**每轮耗时与
  行数**，只有 `with_if_last_change: true` 这个布尔，**没有一格列值** ⇒ 可标定 **0/77**。
  ② 就算补齐列值也标不出 K：`age = sysUpTime − ifLastChange = K + 距上次真实变化的时长`
  是**一个方程两个未知数**，静止 14 小时的口读出 `age≈50900s` 与「K 很大但刚变过」
  逐字同形。分离必须靠**已知时刻的可控事件** ⇒ 逐台标定是 77 次现场动作，不是离线计算。
- **`K` 的观测值是上界，不是 `K` 本身**：`age = K + 检测延迟`，延迟 ≥ 0 ⇒
  最紧上界是 `min(观测)`。`.27` 16 次复位落在 285.3~288.1s（中位 **286.5**），
  严格只能写 **`K ≤ 285.3` 秒**；V7 里的 `≈285.5` 是取整近似、**不是这 16 个观测的统计量**。
  新增 `observed_k_upper_bound()` 把这个方向固化成函数。

**修了一个产品代码的真 bug**：`if_change.py` 的模块文档明明警告「接线时漏掉 K 会
系统性早几分钟」，旧 `decode_if_last_change()` 的签名里**根本没有 `K`**，默认按 `K=0`
直接返回 `changed_at` —— 等于把文档警告的 bug 原样实现了一遍。现在：
不显式给 `k_seconds` **绝不返回绝对时刻**（三态 `never_changed` / `uncalibrated` /
`calibrated`），`raw_age_seconds` 仍给相对量；确认该台符合标准 IF-MIB 要显式传 `0.0`。
`K > age` 会把时刻算到采样之后，改为报错而非静默夹逼。`IfChange` 新增三态字段，
旧单测里「按 K=0 算」的调用全部改成显式传参，另加 9 条校准单测（23 条全绿）。

**新增** `backend/netpulse/if_change_readiness.py`（`python -m netpulse.if_change_readiness`，
`--json`）：**不写库、不改表、不下发、不连设备**，只读 `task_runs` / `trap_events` /
`switches` 与两份判别实验留档；源码里没有 `commit` / `add` / `--confirm`，
并由 `ReadOnlyTests` 用 AST 剥掉 docstring 后逐字钉住。`fleet_calibratable=0` 是
**由「无落盘列值 ∩ 无可控事件」推导出来的**，不是写死的常数。
真库实跑：77 台 / 可标定 0 / 样本 200 行 16 次事件 / K 上界 285.3 /
轮询间隔 150.2·**160.0**·169.6s / trap 22 行配出 8 对 down→up（8.5~65.8s）
**8 对全在盲区**，其中 **4 对夹了别的口事件**（疑似「拔 A 插 B」交替实验，
`cross_port_pairs` 单独标出，不许当单变量实测读）。
⇒ `ifLastChange` 的**差值**只能补「发生过」，补不了时刻与断开时长（一个格会被 up 覆盖）；
**trap 的增量价值仍是「带时刻的瞬时事件」**，PLAN §8 第 11 条口径不变。

**两轮回归共抓到 6 条既有红（4 类），一并修掉**（都不属于本轮功能，但会误导后续）：
先是 15 套件 336 条抓到 2 条，再跑全量 1258 条抓到 4 条；最终 **1259 条全绿（14 skip）**。
1. `test_maintenance_queue` 3 条：P0-1 把 90 天清理接进 `status_maintenance` 后，
   测试假 Session 缺 `execute()` ⇒ `run_purge` 走失败分支、父行被判 `failed`。
   **顺带暴露真缺陷**：`run_purge` 末尾的 `session.flush()` 在 `try` 之外，
   一旦抛异常就违反它自己「不抛异常给父任务」的契约，且父任务 `rollback()` 会把
   刚 `add` 的 `task_runs` 一起回滚 ⇒ **清理失败零留痕**。父任务紧接着 `commit()`
   （自带 flush），已删掉这句，并加一条「无 flush 的最小会话也能写完失败行」的契约单测。
   另把 `steps` 断言改成「三个滚动步骤逐字相等 + `trap_events_purge` 键存在」
   —— 多出来这个键正是接线生效的证据。
2. `test_trap_events` 1 条定时炸弹：`trap_stats_view` 用真实 `utcnow()` 算 24h 窗口，
   fixture 事件写死 11-06 06:42:11Z，到 11-07 06:43Z 刚好超窗 49 秒 ⇒ 代码没动测试自己变红。
   改成相对当前时刻。同一套件补两条注册摘要单测：假 Redis 原来只有 `mget`，
   `read_registration()` 的 `get` 被 `except` 兜成 `None`（**不报错但字段永远空**），
   已补桩并钉住「缺键 ⇒ `None`，不许折成 `{'device': 0}`」。
3. `test_utc_timestamps` 1 条：`engine_id.py` / `httpapi_protected.py` 各有一处
   `.isoformat()`，违反「跨线时间串唯一出口 `db.iso()`」（不带 Z 会被浏览器早解析 8 小时）。
   两处改用 `iso()`。
4. `test_oid_sources` 1 条：trap 的两条**子树前缀** `1.3.6.1.6.3` / `…1.1.5`
   未登记例外（11-06 只登记了三条叶子通知 OID）。已补登记理由：它们是
   `mib-view` 覆盖判定的前缀比较基准，不是要读的叶子；对应标准 MIB 未落盘、
   工具索引也不收 OBJECT IDENTIFIER 赋值。**不许归到「厂商私有」**。
5. 上述修复共改动 4 个 `backend/tests/` 文件 + 1 个 OID 闭包工具脚本；
   `test_trap_events.py` 现 41 条、`test_if_change.py` 23 条、新增
   `test_if_change_readiness.py` 17 条。**其中「定时炸弹」与「不报错但字段永远空」
   两种形状最值得记**：前者代码一行没动、测试自己变红，后者日志里一句警告
   被当噪声忽略，两者都会把下一次全量回归带偏。

**部署影响**：改了 `httpapi_protected.py`（`created_at` 现在带 Z）与
`trap_events.py`（`run_purge` 去 flush）⇒ 建议下次部署窗口
`sudo systemctl restart netpulse-api netpulse-maintenance-worker`；
`if_change.py` 与 `if_change_readiness.py` 在生产代码里仍是**零引用**，不需要重启任何服务。

### 2026-11-07 14:35:29 — 第二个指令包的开工前评估：撤销「只缺一个参数」，修两处解析误判，交付只读预筛

**结论：第二个指令包仍不能开工。** 计划里「77 台只缺 `notify-view` 一个参数」是从
字符串匹配推出的过度简化；用产品自己的解析函数逐台跑同 77 份备份，形状是三类的，
而且「只补一行就能发」从未单变量验证过。所以本轮**不注册第二个包、不产出可执行命令**，
只交付一份可复跑的离线预筛 + 两处真 bug 修复。

- `backend/netpulse/trap_readiness.py`（新增）：`python -m netpulse.trap_readiness`
  （`--all` 看明细 / `--json` 给机器读），逐台取最新一份 `config_backups`
  （`max(id)`，与 `engine_id.collect()` 同口径）分类，**不连设备、不写库、不下发**。
  分类 `one_line_candidate` / `needs_view_setup` / `notify_view_present` / 四种缺件；
  每条 `executable=False` + `verification_pending=True`，**两个值是常量、没有开关**。
  `draft` 只在 group 行**逐字追加** ` notify-view <view>`，不重写原有 `privacy` / `read-view`。
- **实测（真库只读）**：77 台 → `one_line_candidate 74` / `needs_view_setup 3`
  （`851` / `853` / `2876`，group 行连 `read-view` 都没有、整份配置没有 `mib-view` 行）
  / `notify_view_present 0`；`legacy_usm_syntax 3`；用户名 `u1` 74 / `u2` 3；
  备份 10-19 共 75 份、10-28 共 2 份；`executable_drafts 0`。
  **结论一律带「截至最后一份备份」**：`config_push.dry_run` 读 SSH 实时配置，
  这里读的是三周前的备份，`.27` 人工补过的两行就不在它的备份里。
- `backend/netpulse/config_pack.py` 修两处**误判**（都是「设备配置是对的、产品说不对」）：
  ① `usm_user_group()` 认老 VRP 的 `usm-user v3 u2 nms01 …`（**省略 `group` 关键字**），
  三条边界卡住「`v3 u1` 单独一行」「用户名后直接跟 `authentication-mode`」「用户名不对」；
  ② `_VIEW_ALIASES` 补 `iso: "1"`（全 MIB 树根），此前 3 台被判 `view_not_covering_trap`。
  顺带把 `MISSING_ENGINE_ID` / `ENGINE_ID_MISMATCH` 的指路从过期的单台 PoC 脚本
  换成 `python -m netpulse.engine_id`，`USM_USER_NOT_IN_GROUP` 文案改准。
- **★ 修判据没有扩大下发面**（`NoExpansionTests` 整组钉住）：缺 `notify-view` 仍
  `refused missing_notify_view`；老 VRP 与 851/853/2876 仍被固件白名单挡在
  第一道闸（`firmware_not_tested`）；
  `config_pack.PACKS` 仍只有 `trap-target`；草稿不等于 `TRAP_TARGET.commands()`。
- `backend/tests/test_trap_readiness.py`（新增 **28 条**）；trap + 下发相关 **11 套件
  241 条全绿**（含既有 `test_config_pack_registry` 25 条 / `test_config_push` 无回归）。
- 文档回写：V7 §21.6.5 的 11-07 更正框（撤销「只缺一个参数」）、
  **V7 §15.10.1.4 补记「未分离」**（计划 §8 第 3 条欠的那条：11-06 是
  `notify-view` 与全局 `trap enable` **同时**加，不能判定谁是真阻塞，本期不分离）、
  PLAN §8 第 4 条、AGENTS、RUNBOOK（新增预筛入口与「草稿不是下发许可」）。
- **部署影响**：`config_pack.py` 被 `config_push.py` import ⇒
  `netpulse-api` 与 `netpulse-ops-worker` 要重启才换代码。当前无批量下发、且判据变化
  只落在被固件白名单拦住的 6 台上，**不急，下次部署窗口一并重启即可**：
  `sudo systemctl restart netpulse-api netpulse-ops-worker`。

### 2026-11-07 14:21:08 — P4-1 部署验收通过（三条判据全中）；订正注册摘要的期望值

用户在宿主机执行 `sudo systemctl restart netpulse-api netpulse-trap-listener`（本会话的
`systemctl` 写操作挂住，见下一条的「未部署」说明）。三条判据逐条：

1. `journalctl -u netpulse-trap-listener` 启动行 `11月 07 14:16:58 … USM 注册：
   {'local': 2, 'device': 77}；跳过：{}；失败：0`；同一段日志里还留着 11-06 19:27 的
   `device: 1 / missing_engine_id: 76`，前后对照不用另找证据。
2. Redis `netpulse:trap:registration` =
   `{"registered": {"local": 2, "device": 77}, "skipped": {}, "devices_without_engine_id": 0}`。
3. `GET /api/v1/trap/stats` 的 `data.published` 多出 `registration` 键，值与 Redis 一致；
   `published_at=2026-11-07T06:20:18Z`（14:20 新快照）、`packets_seen=0` 是**新进程计数归零**，
   不是丢包。重启前基线是「`published` 里根本没有 `registration` 这个字段」。

**顺手订正一处自己写错的期望值**：`trap_usm.describe()` 返回**三个**字段，第三个
`devices_without_engine_id` = `missing_engine_id` + `bad_engine_id` 的台数，意思是
「有多少台即使开了 trap 也一定收不到」，是现场第一眼要看的数。上一条 CHANGELOG 与 RUNBOOK
里写的期望值都只有两个字段 ⇒ 照文档逐字比对会误判成「格式不对」。三处已补齐。

### 2026-11-07 11:05:12 — P4-1：`snmp_engine_id` 从 `config_backups` 全量回填 77/77，`registration` 进快照

**为什么改做法**：计划里的做法是「SSH 逐台读 `display snmp-agent local-engineid`，76 台 = 76 次登录」。
先做只读普查发现**根本不用连设备**：`display current-configuration` 本来就会带
` snmp-agent local-engineid 8000DDED…` 这一行（**行首有空格**），而 77 台的配置备份早已在库里
（82 行覆盖 77 台）。实测 77/77 命中、**77 个值互不重复**、长度全部合法
（74 台 11 字节 `8000…`，3 台老 VRP `V100R006C05` 是 12 字节 `0000…`）。

- `backend/netpulse/engine_id.py`（新增）：`parse_values()` / `validate()` / `collect()` / `plan()` /
  `apply_plan()` / `describe()` + `python -m netpulse.engine_id` 运维入口（默认预演，`--confirm YES` 才写）。
  - **校验复用 `trap_usm.normalize_engine_id`**，不另写一份判据：十六进制、偶数长度、5~32 字节
    （RFC 3411 §5）、且不是 PySNMP 自己的 `80004FB8…`。不合法**留空记原因，不写占位值**。
  - 跳过原因分开计数：`no_backup` / `no_engine_id_line` / `conflicting_lines` / `bad_engine_id`。
  - 动作分开计数：`fill` / `overwrite` / `noop` / **`conflict`（默认不覆盖，只报）**。
  - 「最新备份」按 `max(id)` 取，**与 `services.store_config_backup()` 的「上一份」口径一致**；
    按 `created_at` 取会让两条路径指向不同的行。
  - 每写一台落一行 `audit_logs(action='engine_id_backfill')`，`detail` 带 `before/after/backup_at/source`。
- **「最新备份 = 设备现值」这条前提有实证**：`id=3172`（`.27`）四份备份是
  `…D87450`(10-19 02:28)、`…D87450`(10-27 06:04)、`…DE2240`(10-27 07:26)、`…DE2240`(10-28)，
  而 11-06 设备实测正是 `…DE2240` ⇒ **值在 10-27 06:04~07:26 之间被改过**，
  这也解释了 V7 §15.10.1.3 为何记的是 `…D87450`（**那是旧值，不是记错**）。
- **实跑**：预演 `fill=76 / noop=1 / 跳过=0` → `--confirm YES` 写 76 行（整条命令 8.5 秒，含启动与连库）
  → 库 `77/77`、`77` 个独立值、审计 76 行 → 重启 `netpulse-trap-listener` 后启动行
  **`USM 注册：{'local': 2, 'device': 77}；跳过：{}；失败：0`**（重启前是 `device: 1` +
  `missing_engine_id: 76`）。**USM 注册只在 `main()` 里算一次，回填后不重启等于没回填。**
- `backend/netpulse/trap_stats.py` / `trap_listener.py`：**注册摘要进 Redis 快照**
  （新键 `netpulse:trap:registration`），`GET /api/v1/trap/stats` 的 `published.registration`
  从此能读到 `trap_usm.describe()` 的完整摘要
  （`registered` / `skipped` / **`devices_without_engine_id`** 三个字段）。
  此前它只存在于 `TrapListener.stats()`（**没有外部调用方**）与 journald，
  于是「77 台里注册上几台」在页面上读不到——**注册数 77 与 0 在页面上同形**，
  这正是 `missing_engine_id=76` 能潜伏一整天的原因。`None`（旧进程没写）与 `{}`（真注册 0 条）分开。
  **走单独一个键而不是塞进 `read_published` 的 `mget`**：那串位置被
  `zip(ALL_RESULTS, raw[3:])` 与 `raw[-1] == published_at` 占着，插键会让「最后一个」不再是时刻。
- `backend/tests/test_engine_id.py`（新增 34 条）、`test_trap_listener.py` 加 `RegistrationPublishTests` 8 条
  （含两条**接线判据**：`main()` 必须在 `run()` 前把 `describe()` 结果赋给
  `listener.registration`，且 `flush()` 与 `run()` 两处 `publish_counts` 都要传 `registration=`
  ——漏掉任一行都不抛异常，只是 Redis 永远没那个键，接口一直「未上报」）；
  trap 相关 8 个套件 **164 条全绿**。
- **★ 必须同时说清的一件事**：注册上 77 台 ≠ 77 台会发。按最新备份普查，`target-host` **0/77**、
  `notify-view` **0/77**、全局 `trap enable` 只有 `id=850` 一台 ⇒ 设备侧仍然只有 `.27` 在发
  （`trap_events` 现有 22 行全部来自 `192.127.241.27`）。回填解掉的是**接收端**这一半。
- **未部署（待宿主机执行）**：`trap_stats.py` 同时被 **api** 与 **listener** 两个进程 import，
  所以**两个都要重启**——只重启 listener 会写出新键，但 api 的 `read_published()` 仍是旧代码，
  接口照样读不到 `registration`。全库只有 `httpapi_protected.py` / `trap_listener.py` 用
  `trap_stats`，worker / beat / maintenance / enforce / ops 均不受本次改动影响，
  **不要图省事跑 `netpulse.sh restart`**（Celery 温关机最长 420 秒，且会打断周期采集）。

  ```bash
  sudo systemctl restart netpulse-api netpulse-trap-listener
  ```

  验收三条：① `journalctl -u netpulse-trap-listener -n 20 | grep 'USM 注册'` 出
  `{'local': 2, 'device': 77}；跳过：{}；失败：0`；
  ② `docker exec netpulse-redis-1 redis-cli get netpulse:trap:registration` 出
  `{"registered": {"local": 2, "device": 77}, "skipped": {}, "devices_without_engine_id": 0}`；
  ③ 带会话 Token 读 `GET /api/v1/trap/stats`，`data.published.registration` 不是 `null`。
  **本会话做不到这一步**：`systemctl` 的写操作（`restart` / `start`，连 `--no-block`）全部挂住
  （读操作 `is-active` / `show` 正常），且 listener 的 MainPID 不在本容器的 PID namespace
  （`kill -0` 报无此进程），`Restart=on-failure` 那条自愈路径也够不着——与 P1 装 unit 时同因。
  **库里的 77/77 与启动日志 `device: 77` 已经生效**（10:54 那次重启换的是回填后的库快照），
  未生效的只是「注册摘要进接口」这一项。
- 执行计划 `test/2026-11-05-trap-plan/PLAN.md` 三处 `1/77` 口径同步订正
  （§0「代价要一起接」、§4.2「已接受的代价」、§8 第 7 条）；**V7 是规格、已回写，
  但 PLAN 会直接决定下一步做什么，留着旧口径会把已闭合的事再列成阻塞**。

### 2026-11-07 10:25:30 — trap 下发的人机界面入口（P3）：三条会话鉴权端点 + 台账弹层

**为什么另开一套端点**：外部路径 `/api/v1/external/ops/trap-target:*` 要求 HMAC 签名与
`ops:trap-target` scope，`hmac_secret` 只发给机器调用方。**前端拿不到、也不该拿它**——
把它塞进浏览器等于把签名能力公开。所以加一套会话鉴权的入口，**判据、幂等、状态机一行不复制**，
全部复用 `config_push.dry_run` / `request_apply`；只有「调用者是谁」从 Token 换成会话用户。

- `backend/netpulse/httpapi_protected.py`：新增
  `POST /api/v1/ops/trap-target:dry-run`、`POST …:apply`、`GET …/tickets/{ticket_id}`，
  全部挂 `protected`（统一鉴权依赖）。**票据的 `client_id` 是固定的内部 client `ui-console`**
  （`api_idempotency.client_id` 是 NOT NULL 外键，人机界面没有 client 记录），
  **`username` 仍逐条进 `audit_logs`**——共用 client_id 不会让「谁点的」丢失；
  反过来把 username 当 client 会污染 `api_clients` 的语义。
- **台数上限只有一个来源**：直接用 `config_push.MAX_SWITCHES_PER_TICKET`（拍板 5，本期 = 1），
  超出返回 `400 too_many_switches` 并带 `limit` 与 `next`。**不在这一层另立数字**。
- `GET tickets` 的 `result` 为 `null` 有两种含义（worker 还没接手 / 票不存在 404），
  端点用 `404` 与 `null` 区分，界面必须分开说。
- `frontend/static/`：台账工具条加「Trap 下发」（**只对 1 台开放**，多选时置灰并说明原因，
  不让人点了才收 400）；弹层四段——填参数 → 只读走查 → 预览（逐台判定 + **将要执行的那一条命令**）
  → 结果。**没有「直接下发」入口**（§21.2 规则 1）。下发后每 2 秒轮询票据，最多 2 分钟；
  **超时不画成失败**（票可能仍是 `applying`，判成失败会诱人再点一次）。
- **结果页三件事分三处**：`state`（设备接不接受）/ `startup_saved`（启动配置没保存，
  设备重启后失效）/ 「有没有包来」（**配置下发 ≠ 链路已通**，去 trap 事件页看）。
  **撤销只展示 `undo_commands` 原文并注明「不会自动下发」**——本节没有 undo 端点。
- `frontend/static/app.js`：`explain()` 增加 `too_many_switches` 特判（文案取后端 `next`），
  `messages` 补 9 条（`config_push_disabled` / `nothing_to_apply` / `fingerprint` / `in_progress` 等）。
- `backend/tests/test_asgi_smoke.py`：B2-5 的路径基线 ratchet **豁免 `/api/v1/external/` 前缀**。
  那批端点面向机器调用方（`principal_from_token` + `verify_hmac` + `require_scope`），
  挂到 `protected`（会话依赖）会长出第二条鉴权路径，出事时分不清是哪条放的行。
  **这是给前缀豁免，不是放宽「未挂鉴权」的判据**。
- 新增 `backend/tests/test_ui_trap_push.py`（10 条）：会话鉴权真生效、**上限只从前端拿不到的地方来**
  （把 `MAX_SWITCHES_PER_TICKET` 调小，端点立刻跟着变）、`username` 进审计、
  内部 client 只建一行（含并发首调）、票据 404 与「结果还没出」分开、坏 `response_body` 不 500。
- 新增 `test/2026-11-07-trap-b4/ui_smoke.py`：端到端冒烟（401 / `noop` / `nothing_to_apply` /
  `404 ticket` / `too_many_switches`）。

**真机验收（`id=3172` / `.27`）**：会话 → 内部 dry-run → `noop/target_present` → apply 被
`409 nothing_to_apply` 挡住；换诱饵地址 `192.127.32.99` 后走通 `planned` → `applied`（23.59 秒，
`startup_saved=false`）→ `undo_decoy.py` 撤销，running config 哈希**精确回到基线 `2640e3ed…`**。

**两条踩坑记录，都已写进代码注释**：
① `ui_smoke.py` 第一版对 `planned` 的票也调了 apply，`ops` worker 立刻真给设备写了一条
target-host（只能再撤销）。**冒烟脚本不许有「顺手写一下设备」的分支**，现在非 `noop` 一律跳过。
② 容器里的 chrome / headless_shell **一律 SIGTRAP**（`--no-sandbox` 也不行），所以前端不能用
截图验收；`Vue.compile()` 在 node 环境对这种大模板会抛
`Cannot read properties of undefined (reading '0')`——**改动前的版本同样抛**，是假阳性。
改用的判据是「严格标签配平 0 错误」+「模板引用的绑定都在 `setup()` 返回值里」。

### 2026-11-07 10:02:15 — `netpulse-ops-worker` 正式入 `SERVICES`，RUNBOOK 全景改 9 项

**改动**：`scripts/netpulse.sh` 的 `SERVICES` 加 `netpulse-ops-worker`（`status`/`start`/
`stop`/`restart` 从此统一管理它）；`RUNBOOK.md` §1 表格补第 9 行（少了它的症状 = apply 一直
`applying`、API 侧无错误）、「3–7 是一个整体」改成「3–7 与 9」、「5 个 enabled 的 unit」改「6 个」。

**为什么**：部署脚本末尾那条「若希望 `netpulse.sh` 管它就把 SERVICES 加一项」是**可选项**，
但可选项的代价是「运维按 RUNBOOK 的 `restart` 做完，`ops` worker 还是旧代码」——这正是
RUNBOOK §4「改了什么 → 重启什么」最想避免的形态。它现在与其余 5 个 unit 同等常驻，就不该例外。

**安全性**：`netpulse.sh` 对**没装**的 unit 本来就有 `[ -f … ] || return 1` 分支（不算故障），
所以别的机器没装 ops worker 时 `status` 不会误报。

### 2026-11-07 09:58:40 — B4 首次实跑完成：`ops` worker 上线、`.27` 走通 dry-run → apply → undo

**部署（P1）**：`netpulse-ops-worker` 于 09:40:01 起 `active`/`enabled`，banner 只有
`[queues] .> ops`；`CONFIG_PUSH_ENABLED=1` 写入 `/etc/netpulse.env`，API 09:40:13 重启
（端点从 `409` 变 `401 bearer`，说明开关读到了）。签发 `client_id=2575` 两个临时 Token，
带 `ops:trap-target` 的能进业务分支，不带的打同一端点 **`403 scope`**——scope 真在卡。

**实跑（B4，设备 `id=3172` / `.27` / `V200R024C00SPC500`）**：
- 票据 `…-01`（`192.127.32.11`/`u1`）→ **`noop/target_present`**（设备已有完全相同一行），
  `task_runs` 零行，`api_idempotency` 一行 `planned/200`，审计 `trap_target_dry_run`。
- 三条负向判据真端点验过：全 noop → `409 nothing_to_apply`、缺 `confirm` → `400 confirm`、
  digest 不符 → `409 fingerprint`。
- 因全 noop 挡住 apply，**没有去删基线那行**（中途会处于「无 target-host」状态），
  改用**诱饵地址** `192.127.32.99`：dry-run `planned` → apply `202` → worker 26.46 秒
  `applied`（`startup_saved=false`、`before_sha 2640e3ed…` → `after_sha c1dbb505…`）。
  设备读回出现 `Target-host NO. 2`，`NO. 1` 未变。
- 幂等重放：同票据再 apply 回放原结果，`task_runs` 仍 1 行、设备侧条目数仍 1，**未二次入队**。
- 撤销：用产品模板 `undo_commands` + `send_config_line` 撤掉诱饵，读回诱饵消失、基线 `.11`
  仍在，**running config 哈希精确回到 `before_sha`**（`2640e3ed…`）——这是最硬的一条，
  前两条只看 `target-host` 段，看不出别处被动过。

**自激环这轮没观测到，且原因是顺序正确**：`self_loop_dropped=0`，但
`packets_seen=20 = ignored_type 16 + accepted 3 + debounce 1`，16 条是本轮反复 SSH 登录
`.27` 产生的 VTY 类通知——它们**不在白名单**，在 `decide()` 第一步就被记 `ignored_type`，
根本到不了自激判据（与 V7 §21.6 第 0 条「先过滤、再抑制」一致）。**所以自激判据仍未实测**，
不要拿这个 0 写成「已验证」。

**新增文件**：`test/2026-11-07-trap-b4/` —— `ops_call.py`（带 HMAC 的外部调用器）、
`undo_decoy.py`（产品模板撤销 + 三条判据）、`NOTES.md`（全程留档与判据）。
Token 明文只落 `backend/.runtime/ops-check-tokens.txt`（0600，已被 `.gitignore` 忽略）。

### 2026-11-07 09:41:20 — `deploy-ops-worker.sh` 在受限环境里自杀式卡住；RUNBOOK 补 §5.8

**改动**（脚本 + 文档）：
- `scripts/deploy-ops-worker.sh` 的自检不再无条件 `runuser -u xumai`，改为 `as_py()`
  ——先探 `runuser` 可用性，不可用则退化为「当前用户直接跑」。那段只 `import`
  `netpulse.celery_app` 读路由表、不写任何文件，**以哪个用户跑结论一样**；真跑 worker
  仍由 unit 的 `User=` 决定。
- 同脚本第 2 步加一条早失败：`[ -w /etc/systemd/system ]` 不成立就打印
  `CapEff` 与「请在宿主机执行 `sudo bash …`」后 `exit 1`。
- `RUNBOOK.md` 新增 §5.8：`netpulse-ops-worker` 未装时的症状（apply 一直 `applying`、
  API 侧无错误）、安装命令、以及**为什么必须在宿主机装**。

**为什么**：本机受管 shell 是 `uid=0` 但 **`CapEff=0000000000000000`**，`/etc/systemd/system`
与 `/etc/netpulse.env` 属主是 `nobody:nobody` ⇒ 写 `/etc` 一律 `Permission denied`；
同一原因让 `runuser -u xumai` 报「无法设置 组: Operation not permitted」。**症状是脚本
停在 1/5、`tail` 只看到一行 runuser 错误、unit 一行都没装**，看着像「用户不存在」。
这条与「`systemctl restart` 能用」不矛盾——restart 走 D-Bus 操作已有 unit，装 unit 要新建文件。

**验证**：修好后重跑脚本，1/5 打印 `（runuser 不可用，改用当前用户跑自检）` +
`task_routes=trap_target_apply -> ops`，2/5 打印 `CapEff=0000000000000000` 与正确命令后退出 1。
另用前台 30 秒实跑确认 `ops` 队列确有消费者：`Connected to redis://127.0.0.1:6379/0` →
`ready` → banner `[queues] .> ops exchange=ops(direct) key=ops`，跑完无残留进程。

### 2026-11-07 09:24:10 — 撤销 `AGENTS.md` 里与 11-06 拍板相反的 inform/trap 口径

**改动**（只改文档，不动代码）：`AGENTS.md` 四处过期表述按 V7 §21.6.2 决定框改写——
① 原「**Trap destination 走 `inform`，不走 `trap`**」整条撤销，改成「本期定 `trap`，`inform` 推迟」，
并写明依据不是「trap 更好」而是「trap 已端到端证明、`inform` 在正确状态下从未测过」（11-05 的 A/B
两臂都跑在缺 `notify-view` 的配置代上，**没有判别力**）；10-14 那两条事实（VRP 支持
`target-host inform`、INFORM 权威引擎在接收方、PySNMP 内建 `return_response_pdu`）**降级为历史记录保留**，
它们没错、将来重测还要用；② 「`snmp_engine_id` 与 `007` **只服务 TRAP 路线**，INFORM 跑通后即可撤」
改成「**本期 TRAP 的硬前置**」（`localize_key` 要用它，传错即验签失败；设备重建 EID 会变），
并记明全库 **1/77**、批量前必须回填 76 台；③ `backend/` 段落尾「Trap destination 下发…**代码未写，属三期**」
改成「代码已落地（`config_pack` / `config_push` / `ops` 队列 / 两个端点 / `ops` unit）**但默认可下发能力是关的**：
`CONFIG_PUSH_ENABLED` 未写进 env ⇒ `409`、`ops` worker 未安装、`.27` 一次都没真跑（`api_idempotency` 空表）」；
④ `syslog` 段落里「§21.6 走 INFORM 有应答」这句已不再是选型理由，标注改回 trap。

**顺带纠正两处固件号事实**（**不是笔误**，是设备 2026-10-27 升级过）：库里 `id=3172`（`.27`）
`firmware_version` 现为 **`V200R024C00SPC500`**，而 `AGENTS.md` 把「写入实验机」写成 `V200R022C00SPC500`。
处理方式是**标代而不是替换**——10-14/10-16 那批 `?` 探针与该节的「漏写版本不会静默降级」结论
**是在 022 代测的**，直接改成 024 等于伪造测试条件。所以：写入实验机那处补「2026-10-27 起为 024C00、
此前是 022C00，引用旧结论要标固件代」；`sys-info version` Trap 行联动那处补「这条是 10-14 用 `inform` 测的，
11-06 用 `trap` 下发后**没有逐条复核**，联动对象是有无 `target-host`、与 `form` 无关，但那一点仍属未验」。

**为什么**：`AGENTS.md` 是后续所有会话的第一入口，它写着「走 inform」而规格 §21.6.2 已定 trap，
后来者会按错的那份去实现、甚至把 `snmp_engine_id` 当可撤字段跳过回填——而它恰好是批量下发的硬前置。
另需注意 `TRAP_TESTED_FIRMWARES={V200R024C00SPC500}` 指的是 11-06 下发实测那一代，
与上面 022 代的语法结论**不是同一件事**，已写清避免互引。

### 2026-11-07 09:03:03 — trap 事件的 90 天清理接进维护班车（此前只有函数、没有调用点）

**改动**：`trap_events.run_purge()` 新增，由 `celery_app.status_maintenance` 在滚动之后、
告警摘要之前调用；每班写一行 `task_runs(task_name='trap_events_purge')`，**0 行删除也记**，
`message` 带 `deleted` / `cutoff` / `duration_sec`，失败时记 `failed` + `error`。
保留期仍是 `RETENTION_DAYS=90`，不提供配大入口。

**为什么**：`purge_before()` 与 `RETENTION_DAYS` 在 B2.5 就写好了、单测也绿，但
**生产代码里一个调用点都没有**——`grep` 全仓只有 `tests/test_trap_events.py` 在调。
后果是表无限长，而且**一行错都不报**，与「`beat_schedule()` 从来没被调用过」是同一类
静默缺陷。清理失败不抛给父任务（否则整班维护记 `failed`），但父行 `errors` 会带上
`trap_events_purge`，`message.trap_purge` 里留 `status/deleted/cutoff`。

**测试**：`test_trap_events.py` 新增 `PurgeWiringTests` 4 条——落 `task_runs`、0 行也落、
失败不抛且记 `failed`、**`status_maintenance` 任务体里真的出现 `trap_events.run_purge`
且不出现裸 `purge_before(`**（调用点判据，防退回「函数存在但没人用」）。全套 39 条全绿；
`test_trap_*` + `test_app` 共 101 条全绿。

**实跑**：开发库直接调一次——`deleted=0`、`cutoff=2026-08-09T01:03:03Z`、0.113 秒、
`task_runs` 行已落（达梦 `rowcount` 与 UTC 时刻都对）。`netpulse-maintenance-worker`
已于 09:04:09 重启，下一班（≤10 分钟）起生效。

### 2026-11-06 20:49:05 — trap 事件列表补交换机管理 IP（`switch_ip`）

**改动**：`GET /api/v1/trap/events` 的每条事件新增 `switch_ip`（`switches.ip_address`）。
`httpapi.switch_name_map()` 改为 `switch_brief_map()`，一次查询同时取名称与 IP；
`trap_event_json()` 的 `switch_name` 语义不变。`trap` 页「交换机」列在 sysname 下显示管理 IP，
trap 报源（`source_ip`）与台账 IP 不一致时再列一行「trap 报源」，两者**不合并**——
前者是台账当前值、后者是这次报文的 UDP 源地址，混了就看不出「台账 IP 在事件之后改过」。
**关联只认源 IP**：设备若从非台账地址发，`switch_id` 为空、页面按「不在册」只显示 `source_ip`；
`engine_id` 虽已落库，当前不参与关联。
设备已删除时名称与 IP 都为 `null`，界面仍退回显示 `source_ip` 并标「不在册」，**不隐藏该行**。

**测试**：`test_trap_events.py` 新增/加强 2 条（接口返回 `switch_ip`；设备删除后两字段为 `null`
且行仍在），35 条全绿。**页面已实测**：临时 Web 实例（18091）+ 独立无头 Chrome，
`trap` 表 8 行，交换机列实际渲染为 `test` / `192.127.241.27`；临时用户与临时实例已清理。

**文档**：V7 §3.2 的 `switch_id` 段补「管理 IP 与报源 IP 分开显示」的契约说明。

### 2026-11-06 20:28:17 — B3 第二增量：trap-target apply 与 `ops` 队列接线（未部署、未上设备）

**新增**：
- `config_push.request_apply()`：apply 的 HTTP 侧入口只做票据校验与状态迁移，**不连设备**。
  要求 `confirm is True`、`digest` 与票据指纹一致、票为 `planned` 且至少一台 `planned`；
  条件更新 `planned → applying`（`rowcount != 1` 判 `in_progress`），随后把
  `netpulse.trap_target_apply` 投到 **`ops`** 队列。**入队失败回滚到 `planned` 并 `503 ops_enqueue`**，
  不留下「票卡在 applying、任务不存在」的死状态。
- `config_push.apply_ticket()` 与 `_apply_one()`：worker 侧逐台执行。每台先拿 **per-host Redis 锁**
  （写路径 Redis 不可用直接失败，不降级），等锁上限 `LOCK_WAIT_SEC=10` 秒；持锁覆盖
  「读现状 → 再跑前置 → 下发 → 读回」整段，`Renewer` 在写前、写后各查一次 `renew_failed`，
  **续租失败立即停手**。下发前重跑 `prerequisites()`（dry-run 与 apply 之间设备可能被改），
  若目标已被别人补上则记 **`noop`/`target_present`**（不记 `applied`——`applied` 必须意味着
  设备接受了本包命令）。成功门禁是读回 IP / security name / type=v3 / Level=Privacy 四项齐全，
  读回不一致记 `failed/readback_mismatch`。逐台结果**立即提交 `response_body`**，进程被杀也能
  按「做到哪一台」恢复。**全程 `startup_saved=false`，不调 `save_config()`。**
- `_finalize()`：写终态（`applied` / `failed` / `refused`）、审计 `trap_target_apply`、
  一行 `task_runs(task_name='trap_target_apply')`（带 `duration_sec`、逐台 state/reason）。
- `NetmikoChannel.send_config_line()`（`enforce_exec.py`）：进 `system-view` 校验
  `Enter system view`，下发单行，`finally` 连发两次 `return` 回用户视图。
- `celery_app.py`：路由 `netpulse.trap_target_apply → ops`，同名任务读引擎 / 解密钥后调
  `apply_ticket`；**不进 beat**（只由 HTTP 触发）。
- `POST /api/v1/external/ops/trap-target:apply`（HMAC + `ops:trap-target`），返回 `202` +
  `op_state=applying`；`CONFIG_PUSH_ENABLED` 关闭时 `409` 且不连设备、不入队。
- `scripts/systemd/netpulse-ops-worker.service` 与 `scripts/deploy-ops-worker.sh`：
  `ops` 独立队列、`--concurrency=1 --prefetch-multiplier=1`，部署脚本自检路由并拒绝 beat 条目。
- `config_pack.GUIDANCE` 补 apply 侧失败码（锁忙 / Redis 不可用 / 续租失败 / CLI 报错 /
  读回不一致 / `system-view` 失败 / 未预期异常），`failed` 项同样带 `reason_text`。
- 测试：`test_config_push.py` 增 12 条 apply 用例（成功写+读回、读回不一致、前置消失、
  锁忙不开 SSH、续租失败不下发、CLI 报错、二次 apply 不重写、apply 前目标被补上判 `noop` 等），
  全套 `test_config_pack_registry + test_config_push + test_app` **55 条全绿**；
  `scan_endpoint_names.py` 104 个全局名无未解析。

**为什么 apply 走 `ops` 而不是 `enforce` / `collect`**：`enforce` 的 SSH 会话不能被配置下发挤占；
`collect` 的 `room = W − inflight` 只数 `poll_switch`，长任务进去会隐形占容量（§2.5.2 维护班车同款）。
`ops` worker 故意**不在** `scripts/netpulse.sh` 的 `SERVICES` 数组里，本期也不装 unit——B4 窗口
之前没有任务会投到这个队列。

**未做**：`.27` 的 apply 实测（需先撤旧 target-host，再走 `planned → apply → readback → undo`）、
`ops` worker 安装与入 `SERVICES`、批量下发、`trap_events.purge_before()` 接维护班车。

### 2026-11-06 19:57:06 — B3 第一增量：trap-target 指令包与 dry-run 落地（apply 未做）

**新增**：
- `backend/netpulse/config_pack.py`：指令包注册表 + `trap-target` 单形态实现。`prerequisites()`
  查实五项（固件精确白名单、`sys-info version` 含 v3、usm-user 属组、group 的 `notify-view`、
  view 覆盖 `1.3.6.1.6.3.1.1.5.3/.4`、链路 feature 的 **`Current` 列**、engineID 非空且与设备
  `local-engineid` 一致），并区分 `noop`（已有完全相同的 target-host）与 `target_conflict`
  （同地址/用户但版本或级别不对，**不自动改写别人的目标**）。
- `backend/netpulse/config_push.py`：票据 + dry-run。一张票一台（`MAX_SWITCHES_PER_TICKET=1`，
  拍板 5）；`api_idempotency.op_state='planned'`，指纹 = 设备集合 + 包 id + 形态 + 目标地址 +
  用户名；每台一条 SSH 读三份原文（`display current-configuration` / `display snmp-agent trap all` /
  `display snmp-agent local-engineid`），连上先比 sysname；逐台 `planned` / `noop` / `refused`，
  `refused` 一律带 `reason_text` 指路且**不带命令**。
- `ops:trap-target` scope（`auth.py`）与 `POST /api/v1/external/ops/trap-target:dry-run`
  （`httpapi.py`，接线走线程池；`CONFIG_PUSH_ENABLED` 缺省关，关着 `409` 且不连设备）。
- `backend/tests/test_config_pack_registry.py`（24 条）与 `test_config_push.py`（11 条）；
  `test_app.py` 加路由存在性断言。**35 条全绿**；`scan_endpoint_names.py` 无未解析全局名。

**为什么先只做 dry-run**：它是 `.27` 上唯一不写设备的动作，能先把「`planned` / `noop` / `refused`
三种形状」和「77/77 缺 `notify-view` ⇒ `refused` 是主路径」验实；apply 的读回、`undo`、per-host 锁
与滚动写 `response_body` 等 B4 窗口再进。

**两个实现要点**：① `tested_firmwares` 用 **`V200R024C00SPC500`**（`.27` 当前固件），不抄历史
记录的 R022；② 命令只从 `config_pack.commands()` / `undo_commands()` 出，`undo` 截断到用户名、
不含 `v3`/`privacy`；地址与用户名是结构化 token，拒绝空格/换行/分号注入。

**`.27` 只读走查（2026-11-06 19:59，SSH 只读三份原文，未写设备）**：`read_device()` 实际读回
`config=5,750` 字符 / `display snmp-agent trap all=99,097` 字符，`group` 行含 `notify-view HWview`、
`HWview` 覆盖 `internet`、`FMRuMngRuPortLinkUp/Down` 的 `Current` 都是 `on`、live engineID 与库
逐字相等、已有 `trap 192.127.32.11 u1 v3 privacy` ⇒ `prerequisites()` 全过、`target_present=True`。
**所以当前对 `.27` 跑 dry-run 的正确结果是 `noop`，不是 `planned`**；B4 要先撤掉这条旧 target-host
再走 `planned → apply → readback → undo`。

**未做**：apply、`ops` 队列与 worker、`trap_target_apply` 任务、读回校验接线、B4 实测。

### 2026-11-06 19:47:19 — 拍板：本期 trap 路线定稿，inform 推迟；V7 §21.6.2 改回 TRAP

**决定（用户 19:45 拍板）**：本期 `config_pack` 只注册 `trap` 形态，`inform` 推迟到后续阶段。
B1.6 的 inform 对照臂**不再跑**，它从「B3 的前置」降为「后续阶段的待办」。

**依据**（不是「trap 更好」）：trap 已于 16:55 在 `.27` 完成真实插拔端到端验收；`inform` 在
11-05 的 A/B 两臂都跑在缺 `notify-view` 的配置代上、无判别力，修复后**从未重测** ⇒ 它是「未测」，
**不是「不通」**。V7 与计划都明确禁止用「trap 通」推出「inform 差」。

**顺带更正一条此前被误读的事实**：`inform` **并不必然省掉 engineID**——V7 §21.6.2 的 2026-10-16
更正已实测到 `.27` 的 `u1` 绑定了自己的 EID；INFORM 只是**不把空值判成 `refused`**，空值时接收端
只有本地那条注册，能否收到取决于设备用哪个权威引擎。所以推迟 inform **不会额外增加** engineID 负担。

**已知并接受的代价**：① `snmp_engine_id` 是 trap 的硬前置，全库 **1/77**，批量下发前必须回填 76 台；
② trap 无重传，11-06 那 9 条 `msgID` 缺 82/83/85/91（原因未分离），不能假设每次翻转都收到。

**文档改动**：V7 §21.6.2 标题与决定框、§21.6.3 命令/`undo`（trap 为主、inform 为备选）、
§21.6.5 步骤 3 门禁（trap 本期路线：空值 `refused`；inform 只记 warning 且不保证收得到）、
§21.6.8 补决定框、§7.6.9 汇总恢复 engineID 条目的原强度；`dedup_check.py --max-diff-blocks 16`
退出码 0（14 个差异块）。`PLAN.md` §0/§4.2/§6/§8/§9 同步。**代码不变**：`trap_usm.py` 的双注册保留，
`config_pack` 接口保留 `form` 参数，将来加 inform 只加一个注册项。

### 2026-11-06 19:32:59 — trap 接收端落到 systemd unit（部署完成）；更正 RUNBOOK 的「本机未安装」事实

**部署（操作，不改产品代码）**：`netpulse-trap-listener.service` 已装到 `/etc/systemd/system/`；
部署侧 `/etc/netpulse.env` 补 `TRAP_LISTENER_ENABLED=1` 与 `TRAP_LISTEN_PORT=4162`（仓库模板仍是 `0`，因为
开关归环境文件、不归脚本）；`systemctl enable --now`。**为什么必须做**：17:17 那个手工前台 listener
随 `timeout 1500` 到期退出后，接收链已断了约 40 分钟——代码通过验收不等于它在跑。

**验证（2026-11-06 19:27 起）**：`is-enabled=enabled`、`is-active=active`、`NRestarts=0`、
`0.0.0.0:4162` 在听；启动日志 `USM 注册：{'local': 2, 'device': 1}；跳过：{'missing_engine_id': 76}`；
`task_runs(task_name='trap_ingest')` 每分钟一行、`status=ok`、`reconcile.ok=true`；
Redis 快照 `published_at` 持续刷新。**`missing_engine_id=76` 与库中 `snmp_engine_id` 只有 `.27` 一行
（1/77）一致**——本期只要求 `.27` 闭环，但第二台设备要收 TRAP 前必须先回填。

**文档更正**：`RUNBOOK.md` §1 / §2.1 / §5.1 / §7 的「本机未安装、4162 无监听」改为现状；
§2.1 的「4 个 enabled unit」改为 5 个（含 trap-listener）。`scripts/systemd/netpulse.env` 的
`Restart=always` 注释改为 17:25 起实际使用的 `on-failure`。**仍然不把 listener 加进 `netpulse.sh`
的 `SERVICES`**：进了数组就变成「装完即起」，而开关必须由环境文件显式给。

**登记一个未修的观测缺陷**：`/trap/stats` 与 `task_runs.message` 里的 `self_loop_guard` 在
**还没收到任何包**时报 `degraded`——`TrapListener.__init__` 把它初始化成 `True`，只在
`handle_varbinds()` 里才更新。这会把「防护尚未验证」显示成「Redis 读不到」，与本仓库
「两种形状不许混」的口径冲突。建议改成 `unknown` 初值（或在 stats 里主动调一次
`guard.ids()`），本轮未改。

### 2026-11-06 17:57:11 — 复核 `RUNBOOK.md` 的「整机重启」场景：新增 §2.1；更正已失效的全局轮次锁口径；修 §6 与 Redis 重启策略的冲突

**起因**：上一轮交付 `RUNBOOK.md` 后，需要回答「电脑重启后靠 `./scripts/netpulse.sh` 能否让项目正常运行」。
只读核验了开机自启链路（systemd `is-enabled` / `ExecMainStartTimestamp` / 上次 boot 的 journal）、
容器 restart policy、Redis RDB 持久化、就绪门、`prereqs()` 探测逻辑，以及逐设备化之后锁的实际调用点。
结论是**核心链路能自愈，但不是靠脚本**，且文档里有三处会在开机场景把 Agent 带偏。

**核验到的硬事实**

- `docker.service` 是 `enabled`；`dm8-NetPulse` = `restart: always`、`netpulse-redis-1` = `restart: unless-stopped`。
  4 个 unit `enabled`（api / worker / maintenance / beat）；`enforce-worker` `active` 但 `disabled`；
  `trap-listener` 连 unit 都未安装。5 个已装 unit 与 `scripts/systemd/*.service` **逐字节一致**，
  `collect_replicas.json` 的 `W=10` 与 worker `--concurrency=10` 相等。
- 上次开机 `uptime -s` = 2026-11-05 17:20:11；journal 显示 17:21:10 三个 unit 自动起来、
  17:21:11 就绪门打印「TCP 就绪：127.0.0.1:5236 / 6379」，**约 60 秒核心链路自愈**。
  `enforce-worker` 的 `ExecMainStartTimestamp` 是 17:30:29（人工起的），证明「开机不自启」已真实发生过。
- 实测 `./scripts/netpulse.sh start` 在 5 个 unit 全 `active` 时是**幂等空操作**：
  前后 `ExecMainStartTimestamp` 都是 `Thu 2026-11-05 17:21:10 CST`。§3.1 判据复测 `/`=200、
  `/api/v1/collect/freshness`=401，与文档一致。
- **全局轮次锁已不接线**：`RoundLock` / `RoundRenewer` 只剩 `host_lock.py` 里的类定义，
  全 backend 生产代码无 `try_acquire` / `process_round_lock` 调用点，`poll_switch_task` 不传 `round_lock`；
  当前 Redis 里 `netpulse:collect:round` 的 `TTL` = `-2`（键根本不存在）。
  真正会跨重启残留的是 `netpulse:hostlock:{id}`（TTL 300 秒）与 `inflight` / `inflight_exp`，
  后者由 `reap()` 按绝对 epoch 在 `collect_dispatch` 第一跳回收。RDB 在 docker 匿名卷，
  机器重启保留；`due` 全空时 `seed_if_empty()` / 每 60 秒 `reconcile_due()` 会自举。

**改了什么**

- `RUNBOOK.md`：新增 **§2.1「整机重启后不需要跑 `start`，更不要一开机就跑」**（自启分工、上次开机实录、
  `prereqs()` 单次 1.5 秒探测会在开机窗口误报失败的原因）；§1 补两种 restart policy 的名字与差别；
  §3 加开机前置说明（`status` 退出码 1 是预期内的）；**§3.4 删掉 `netpulse:collect:round` 判据**
  （恒为空，是骗人的判据），改为 `inflight_exp` 与 reap 自愈说明；§5.2 补上次开机实证；
  **§5.7 整节重写**为「断电/强杀后真正会残留的三样」（最长 5 分钟，不再是 30 分钟）；
  **§6 补警告**：`unless-stopped` 与表格里「整机下线 = compose stop」冲突——人工 stop 过 Redis
  再开机它不会回来，而达梦会，正好复现「界面能开、采集零轮次」；§7 增两行开机症状、
  第一行去掉残锁误导；§8 第 2 / 8 条改口径；§9 加维护纪律。
- `scripts/netpulse.sh`：只改 `systemctl_do` 的注释（原写「轮次锁上界 30 分钟」，已过时），
  **未改任何脚本行为**。开机窗口 `start` 误报属行为变更，留待拍板，文档先写清。
- `AGENTS.md`：RUNBOOK 入口补开机场景的四条要点，Agent 不必先翻 RUNBOOK 也不会踩。

**未改的部署事实（需人拍板，Agent 不擅自动）**：`enforce-worker` 仍 `disabled`；
`trap-listener` 仍未安装；`/etc/netpulse.env` 仍缺两个 trap 键；8080 不在 firewalld 永久规则里。

### 2026-11-06 17:36:42 — 新增 `RUNBOOK.md`（启停执行手册）；修掉 `netpulse.sh status` 里两条会误导人的判据

**起因**：项目已经是「5 个 systemd unit + 2 个容器依赖 + 1 个可选接收端」，启停要点散落在
`AGENTS.md`、V7 §11.1、各 unit 注释与脚本注释里，而且其中若干条**已经过时**（见下）。
人和 agent 每次启停都要重新拼一遍，拼漏一条的症状恰好是「服务全 `active`、界面能开、采集零轮次」
——最不该靠猜的一种。

**新增 `RUNBOOK.md`**（仓库根；`AGENTS.md` 的文件清单已加入口，否则 agent 不会读到它）：
§1 服务全景与依赖顺序、§2 五条命令、§3 启动后四条硬判据（含本机实录）、
§4「改了什么 → 重启什么」矩阵、§5 七个易漏点、§6 四种停机粒度、§7 症状对照表、§8 禁止事项。
事实均于 2026-11-06 本机实核（77 台在册 / `W=10` / `P=150` / 5 个 unit 全 `active`）。

**同批修掉 `scripts/netpulse.sh` 的四处**——不修就写不进文档，写进去就是教错：

1. `status` 的「worker 最近一轮结果」grep 的是 `collect_tick.*succeeded`，而 2026-11-03 逐设备化之后
   任务叫 `netpulse.poll_switch`、派发器是 `netpulse.collect_dispatch`——**这个 grep 永远返回空**，
   采集跑得好好的也打空白，而空白会被读成「采集没跑」。改为打印最近一条 `poll_switch succeeded`
   原文 + 「最近 5 分钟成功 N 台次」：只看最后一条分不出「刚采过」与「两小时前采过」。
2. `status` 的「改 P 后必须重启 beat」是 2026-11-02 锚定排程之前的口径。11-03 起 `P` 由
   `collect_schedule.finish()` 每轮结算现读、**不用重启 beat**；仍要重启的是 `SNMP_COLLECT_ENABLED`。
   仓库模板 `netpulse-beat.service` 的注释也还是旧口径（本次未改 unit，RUNBOOK §5.4 已标出这处冲突）。
3. 端口在听但 `ss` 看不到 PID 时，原输出写「被别人占着（看不到 PID），NetPulse 未必在跑」，
   `start` 分支更会因此 `return 1`，把一次成功的启动报成失败——本机实测正是这个形态
   （`netpulse-api` 好好的、`curl /` 返 200，`status` 却说端口被占）。改为用
   `systemctl is-active netpulse-api` 交叉判断，并在 `start` 里以「端口在听」兜底。
4. `stop` / `restart` 现在先打印「Celery 温关机，有长任务时最长等 420 秒；不要 `kill -9`」。
   不打印就会被读成卡死，而 `kill -9` 正是残锁（轮次锁上界 1800 秒）的成因。

**为什么只写这些「不显然」的**：命令与端口从 `--help` 和 `systemctl status` 就能查到，不需要文档；
真正需要文档的是「改 `P` 不用重启 beat」「trap 接收端不在 `SERVICES` 数组里」
「`/etc/netpulse.env` 与仓库模板已经不同、`cp` 一次就静默关掉灰度」
「`kill -9` 之后要等 30 分钟」这类**从代码与状态里看不出来的差异**。
本轮同时记录两处**部署事实**（未改动，只写进 RUNBOOK）：`netpulse-enforce-worker` 是
`active` + `disabled`（开机不自启）；`netpulse-trap-listener` 本机**尚未安装**、`4162` 无监听。

### 2026-11-06 17:25 — listener 的 `Restart=always` 改 `on-failure`；发现部署侧 `/etc/netpulse.env` 缺两个 trap 键

**起因**：验收完那一轮手工前台 listener 是包在 `timeout 1500` 里的，**17:17:11 SIGTERM 到期退出**，
接收链断过一次（17:18 已用同一命令在后台重启，进程内计数从 0 重来，库里那两行不受影响）。
这次断线把「它必须落到 unit 上」从待办变成了事实，随之查出两个部署侧的坑：

1. **`/etc/netpulse.env` 一个 trap 键都没有**（那份文件最后更新是 11-04 08:34，
   而 `TRAP_LISTENER_ENABLED` / `TRAP_LISTEN_PORT` 是 11-06 才加进**仓库模板**的）。
   后果有两层，都会伪装成别的问题：
   - 开关缺省 ⇒ `main()` 记一行「未开启」后 **return 0**，进程立刻退出；
   - 漏了端口 ⇒ 退回代码缺省 **162**，而宿主机转发落到 **4162** ⇒ **收 0 条且没有任何报错**，
     正是 §21.6.9 那一整轮排查的同一个形状。
2. **`Restart=always` 对「干净退出」也重启**：装上 unit 但没改开关，就是每 5 秒一次重启风暴，
   journal 被刷满、`is-active` 长期 `activating`，看起来像「一直在起」而不是「没开」。
   改成 **`on-failure`**：未开启时落成 `inactive (dead)` + 那一行日志，一眼分得清；
   崩溃 / OOM / 被 SIGKILL 仍然重启，可用性没退让。

`test/2026-11-06-trap-arms/NOTES.md` §9.8 补了「装 unit 前必须 `sudo` 补的那两行」与
`Restart` 语义的取舍理由。**这条经验的可复用形式**：凡是「开关在环境文件、默认关」的常驻 unit，
`Restart=always` 都是错的——默认关的干净退出会被读成崩溃重启循环。

### 2026-11-06 17:12 — trap 接收链端到端验收完成（真实插拔两行进库），顺带修掉 `/trap/stats` 的 500

**验收**：用户 16:55 对 `.27` 的 `GE0/0/2` 做了一次真实拔下 / 插回，两条事件都落进 `trap_events`：

| id | 收到时刻 | `event_type` | ifIndex | 端口 | admin | oper |
|---|---|---|---|---|---|---|
| 4 | 16:55:46.432 | `link_down` | 8 | `GigabitEthernet0/0/2` | 1 | **2** |
| 5 | 16:56:00.008 | `link_up` | 8 | `GigabitEthernet0/0/2` | 1 | **1** |

三处互证，缺一条都不算验收：① Redis 快照 `packets_seen=3 / decoded_ok=3 / accepted=2 /
ignored_type=1`、`reconcile.ok=true`（那次 `ignored_type` 是同段登录类通知，按 §3.3 第 0 条只计数不落行，
**行为符合设计**）；② 行的 `engine_id=0x8000dded033cc786de2240` 与设备 `local-engineid` 一致
⇒ USM 真解开了，不是靠源 IP 猜的，`security_name=u1`；`sys_uptime_ticks` 两条差 1363
⇒ 同一台先后发，不是重放；③ `trap_events.query()` 与两个端点函数在真库上跑通
（`total=2`、按 `event_type=link_down` 过滤得 1 条）。
**至此 B1.6 的「接收链通不通」已结案，剩下的只有「`inform` 还是 `trap`」这个选择本身。**

**修掉的 bug**：`/api/v1/trap/stats` 一调就 **500** —— 代码写的是
`trap_stats.DEVICE_SIDE_SUPPRESSION`，而该常量在 **`trap_throttle`**。
它躲过三层检查：路径基线只问「挂没挂鉴权」、真接口**未登录先返 401**（鉴权在处理器之前，
401 把 500 挡住了）、`test_trap_events` 当时只测到 `should_persist` / `query` 那一层。
修法：`httpapi_protected.py` 改从 `trap_throttle` 取；新增 `TrapEndpointShapeTests`
（3 条，**直接调处理器函数**，把 `AttributeError` 变成红测），`test_trap_events` 现 34 条全绿。
**这条经验要留住：路由挂上了 ≠ 处理器跑得通；401 与 500 在浏览器里长得一样。**

**运维动作**：`netpulse-api` 已重启两次（15:21 的新代码 + 本次修 bug）。重启前
`/api/v1/trap/events` 返 **404 而不是 401**——这是「静态文件改了立刻生效、后端必须重启」的又一次实例，
**验收新接口前先看 `systemctl show netpulse-api -p ActiveEnterTimestamp`**。

**仍未做**：listener 的 unit 没装上（`/etc/systemd/system/netpulse-trap-listener.service` 不存在，
本轮把模板 `install` 到 `/etc/systemd/system` 被沙箱拒绝）；现在 4162 上跑的是手工前台进程，
**装 unit 前必须先停它**，否则 unit 抢端口会进重启循环。

### 2026-11-06 17:00 — trap 收不到的根因定到 `firewalld public zone`（**不是设备、不是宿主机转发**）

**一句话**：`ens33` 挂在 `public` zone，该 zone 只放行 `51820/udp` + `ssh`/`mdns`/`dhcpv6-client`，
**没有 `4162/udp`**；包在 netfilter 就被丢，从来进不了 USM 层。放行后同一分钟、同一发送方
**0 → 10 个真包**（源 `192.127.241.27:58924`，258 字节），真 listener 起来后
`packets_seen=6 / decoded_ok=6 / rejected=0`、`ignored_type=6`、两条对账 `ok: True`。

**连带纠正三条旧结论**：

1. **11-05 上午那 9 个包从来没到过应用层** —— `tcpdump` 走 `AF_PACKET`，在 netfilter **之前**，
   抓得到不等于收到了。当时 `trap_rx.py` 0 条被记成「未定因」，其实同一个因。
2. **「从 docker 容器发到 4162 收到了 ⇒ 入站没问题」是错的**：容器流量从 `br-*` 进，
   那在 `docker` zone（trusted），**不经过 `public` 的规则**。对照必须走 `ens33`。
3. **「重启后不通」的机理是 `--add-port` 不带 `--permanent`**：`/etc/firewalld/zones/` 里
   从来没有过 4162，运行时那条在 11-05 17:20 重启时被丢掉。

**改了什么**：`scripts/open-trap-firewall.sh`（新增，幂等，自动识别承载物理网卡的 zone，
运行时 + 永久两步都做）；`scripts/systemd/netpulse.env` 的 `TRAP_LISTEN_PORT` 162 → **4162**
（宿主机转发落点是 4162），并写死「**转发目标端口 = `TRAP_LISTEN_PORT` = 放行端口，三处必须一致**」；
unit 里加防火墙注释；V7 新增 §21.6.9；`test/2026-11-06-trap-arms/NOTES.md` 补 §9 定因全链。

**仍需现场一次**：链路事件（`link_up`/`link_down`）未验收——上面 6 条是 `hwUserLogin` 类，
按 §3.3 第 0 条只计数不落行，`trap_events` 仍 0 行。

### 2026-11-06 16:15 — B1.6 第一轮：设备侧已证「生成 + 发送」，到达侧 0 包（未完成，阻塞在观测路径）

**判据先纠正**：`display snmp-agent statistics` 里 `Trap-PDU accepted and processed` **是入向**
（本轮我们一条没发，它在 26 分钟里自己从 42 → 48 → 59 → 65）；出向只有 `Inform-PDU sent`，
**trap 臂没有出向计数**。所以两臂判据不对称：`trap` 用 `display trapbuffer` 证「生成」、
用 `Inform-PDU sent` Δ=0 做负对照；`inform` 再加 `Inform ACK ok` 证「对端收到了」。
已回写 V7 §21.6.8（含 `trapbuffer` 原文样例与三次插拔时间线）。

**设备侧拿到的一手读数**：`local-engineid=8000DDED033CC786DE2240`（**已回填 `.27`，engineID 1/77**）、
`notify-view HWview` 在、`snmp-agent trap enable` 在、两次真实拔插（`07:53:14→35`、`07:58:05→26`，各 21 秒）、
`trapbuffer` 有 `IFNET/1/IF_LINKUP … Interface 8`、`ping 192.127.32.11` 0% 丢包、`Inform-PDU sent 0→25`。

**没拿到的**：4162 上 **0 个数据报**（三个窗口）。`tcpdump -i any` 本轮被拒
（`You don't have permission to perform this capture`）、`bind(162)` 报 `PermissionError`，
所以自写 `udp_recorder.py`（绑 4162、原始 hex 落盘、窗口内做本机正向对照）替代它。
**断点只剩两处，都不在设备侧**：宿主机 `192.127.32.11` 的 `UDP/162→VM:4162` 转发、本机容器入站。
**按纪律：在第二项排除之前，不许把「0 包」写成「设备/路径不通」**。

**新增**（`test/2026-11-06-trap-arms/`）：`state_snapshot.py`（只读快照）、`backfill_engine_id.py`
（engineID 回填，默认预演、拒绝 `80004FB8…` 前缀）、`udp_recorder.py`（用户态载荷记录器，可多端口）、
`capture_window.sh`、`NOTES.md`。设备配置已恢复为开工形态（`Type: trap` 一行，其余未动）。

### 2026-11-06 15:22:13 — 第 30 张表 `trap_events` + `/trap/events` / `/trap/stats` 两个端点 + 前端「trap 事件」页

用户提出「方便在 web 端看到最近收到了什么 trap 事件」。**这不是 §9 里 B1–B5 的任何一项**
（B5 只有下发界面与 `/trap/stats`），是新增项；先做它的理由是它正好是 B1.6 对照臂的观测工具——
在此之前判读 `inform`/`trap` 哪条通，只能靠 tcpdump 手数包。

**先说清楚它修的是什么**：B2 交付后，trap 只写两个地方——Redis `netpulse:trap:recent`
（LPUSH + LTRIM 500 条，是**环形缓冲**）与每分钟一行 `task_runs`（**只有计数没有事件**）。
于是「昨天 14:32 那个口 up 过没有」没有任何地方能回答。页面要回答它，判据必须是持久事实。

- **新增 `sql/dm8/021_trap_events.sql`（第 30 张表）**——**已在开发库执行**（0.41 秒：建表 + 2 索引，
  `user_tables` 校验 = 1）。字段按「一条 trap 能回答什么」取：`received_at`（UTC，到达本机的时间）/
  `source_ip` / `switch_id` / `trap_oid` / `event_type` / `port_ifindex` / `port_name` /
  `admin_status` / `oper_status` / `outcome` / `reason` / `security_name` / `engine_id` /
  `msg_id` / `sys_uptime_ticks`。索引 `received_at` 与 `(source_ip, port_ifindex, received_at)`。
  **`switch_id` 故意不加外键**：事件是审计证据，级联删会丢掉「当时它发过什么」；
  `SET NULL` 更糟（抹掉 id 后连是哪台都对不上，而 IP 可能已被复用）。
- **新增 `backend/netpulse/trap_events.py`**：`should_persist()`（**只排除 `ignored_type`**）+
  `build_row()`（纯函数）+ `EventBuffer`（内存缓冲）+ `flush_once()`（批量 executemany）+
  `query()` / `count_by_outcome()` / `purge_before()`。
  **批量写是硬约束**：1 秒或 50 条 flush，库慢不阻塞收包（§4.3.8 记过 7.2 秒被写库拖到 435.9 秒）。
  缓冲满丢新的并计数（`dropped`）；`session_factory()` **在 try 里面**——连接池耗尽时工厂自己就抛，
  写在外面会让「库慢」升级成「接收端停了」（单测抓到过这个真 bug）。
- **`trap_listener.py` 接线**：`handle_varbinds()` 的**每个结局**都摊一行入缓冲
  （`accepted` 正题 / `suppressed_*` 是被我们挡的 / `undecoded` 是故障证据），
  `ignored_type` 由 `should_persist()` 挡掉、**只计数不落行**（V7 §3.3 第 0 条）。
  observer 顺带抓 `securityName` 与 `msgID`（前者回答「哪组凭据收的」，后者判丢包空洞）。
  `run()` 里每秒 `flush_events()`（`asyncio.to_thread`，上一次没写完就跳过）。
- **`trap_stats.py` 补 `published_at`**：快照原先**没有时刻**，于是「进程停了」与
  「进程在跑但一包没收到」读出来是同一份旧数字。这是 §26.3「陈旧与正常不许同形」的同一条纪律。
  `read_published()` 的 `mget` 末尾追加该键；旧快照（没有这个键）返回 `None`，
  **不许折成 0 或「刚刚」**。
- **新增两个端点，挂在 `httpapi_protected.protected` 上**（B2-5 纪律：新端点不许再手写 `user_from_session`）：
  `GET /api/v1/trap/events`（分页 + 按设备/端口/类型/时间过滤 + `include_suppressed`；
  `total` 是**过滤后全集**，不是这一页）、`GET /api/v1/trap/stats`（Redis 快照 + 库内结局分布 +
  最近一行 `trap_ingest`）。`test_asgi_smoke` 的路径基线 ratchet 一开始就红了，正好说明这条纪律有效。
- **前端「trap 事件」页**（导航「准入」组，quick-nav 同步加）：健康条按**五种形状**分开——
  从未上报 / 对账不平 / 快照陈旧（>60 秒）/ 一包没收到 / 收到了没解开。
  **一条都没有不等于设备没发**，这句话在 `trapEmptyText` 里按读数分别成句。
  列表 15 行/页、服务端分页、30 秒静默刷新（只刷第一页、后台不拉、失败连续计数要显示）、
  端口状态区分 `admin down（阻断）` 与 `admin up/oper down`。
- **新增测试 `backend/tests/test_trap_events.py`（31 条）**：落库判据 / 字段摊平（含超长截断、aware→naive）/
  缓冲（满丢新、requeue 回队首）/ flush 成功与失败 / 查询三条口径 / 清理 / listener 接线三条纪律。
  **trap 相关共 104 条全过**；`MigrationScriptTests` 5 条全过；前端静态校验 9 OK / 3 SKIP / 0 FAIL。
- **端到端实跑**（`test/2026-11-06-trap-events/verify_ingest.py`，真 UDP 回环、不连设备）：
  两个包 → `packets_seen=2 / decoded_ok=2 / accepted=1 / ignored_type=1`、对账平、
  **落库 1 行**（`link_down` / `ifIndex=8` / `Gi0/0/2` / `admin=1` / `oper=2` / `security_name=u1`），
  非白名单那条**只计数不落行**。
- **达梦上验过批量落库**：`flush_once` 写 3 行 **0.05 秒**、IDENTITY 自增正常、`query(limit=2)` 回
  「2 行 / total 3」、`count_by_outcome` 正确；试跑数据已删（表清零）。

**没有做的（别读大）**：`purge_before()` 还没接进维护任务，90 天保留目前只是一条可调用的函数；
`trap_events` 与 `trap_stats` 都还没在**真机上**跑过（engineID 仍 77/77 为 NULL，listener 服务未安装）。

**顺手修了三条「只跑局部单测看不到、全量回归才红」的既有红**（都是 B2 留下的，不是本轮引入）：

- `trap_listener._remember()` 自己拼 `%Y-%m-%dT…Z` 时间串，违反「时间串只有一个出口」
  （`test_utc_timestamps.IsoContractTests`）→ 改走 `db.iso()`。
  **注意该测试连注释里的格式串也会抓到**，所以说明文字里不能出现那个字面量。
- `test/2026-10-15-oid-closure/check_oid_sources.py` 的 `KNOWN_UNDOCUMENTED` 补三条标准通知 OID
  （`linkDown` / `linkUp` / `snmpTrapOID.0`）。理由不是「没有原文」——IF-MIB 原文在
  `vendor/mibs/huawei/IF-MIB:1272`，而是**本工具的索引只索引 OBJECT-TYPE，不索引
  NOTIFICATION-TYPE 的 `::= { snmpTraps N }` 相对定义**。同时写明**不许把它们归成「厂商私有」**。
- `test_utc_timestamps.EXPECTED_DEFAULT_COLUMNS` 加 `trap_events` 两列；
  `test_frontend_b4` 的 `fmtTime` 计数 7 → 8（trap 页的 `received_at`）。

### 2026-11-06 14:38:29 — B2 完成：trap 接收侧四个模块 + 67 条新单测 + unit/开关，并对账公式按实现更正

用户「开始做 B2」。计划 §9 的 B2 = `trap_usm` / `trap_throttle` / `trap_listener` + unit + 开关。
实际落了**四个**模块（多了 `trap_stats`，因为计分与对账无法塞进 listener 又不破坏可测性）。

- **新增 `backend/netpulse/trap_usm.py`**：USM 双注册。判据抽成 `plan_registrations()`（纯函数）——
  本地一条 + 每台设备 engineID 一条，**77 台共用凭据时本地那条只注册一次**；跳过原因逐条可数
  （`not_v3` / `missing_user` / `missing_auth_key` / `missing_engine_id` / `bad_engine_id` /
  `unsupported_auth_protocol` / `unsupported_priv_protocol` / `duplicate_engine_id`）。
  `register_all()` 单条失败只记 `failed`，**不中断其余**（中断的代价是全部收不到）。
  **不含 timeline 预热/保活**（12:20 的结论已被 13:5x 真机重放推翻，注释与单测双重钉住）。
- **新增 `backend/netpulse/trap_throttle.py`**：`decide()` 一条判定函数，七种结局
  （`accepted` / `ignored_type` / `self_loop_dropped` / `suppressed_uplink` /
  `suppressed_recent_collect` / `suppressed_debounce` / `suppressed_queue_full`）。
  **自激判定排在去抖之前**：否则我们自己 `shutdown` 产生的 linkDown 会占掉去抖槽，
  把紧随其后的真实事件也挡成 `suppressed_debounce`（两条都丢，而日志显示「去抖正常」）。
  `held_by_us()` 只读 Redis `netpulse:hostlock:*`（**不是**文档里的 `netpulse:lock:host:*`），
  拿不到时 `degraded=True` 并必须下发。
- **新增 `backend/netpulse/trap_stats.py`**：`TrapCounters` + `reconcile()` + Redis 近期列表/计数副本 +
  每分钟一行 `task_runs(task_name='trap_ingest')`。`usm_counters()` 导出六个 `usmStats*`。
- **新增 `backend/netpulse/trap_listener.py`**：`normalize()`（纯函数）+ `TrapListener` + `main()`。
  `ifIndex` **取列实例后缀并断言后缀==值**（`…2.2.1.1.8=8`，不是 `ifIndex.1`），不一致记 `ifindex_mismatch`；
  `admin`/`oper` 必存（`admin=2` 是我们自己的 shutdown）；未翻译 OID 记 `misconfigured_mibs`。
  源 IP 走 `observer.register_observer("rfc3412.prepareDataElements:unconfirmed")`——
  回调签名里没有传输地址，`Cache` 只有 `pop_*`，而 `ntfrcv.py` 自己就是用同一模式存 community 的。
  `CountingUdpTransport` 覆盖 `datagram_received` 数入口包（唯一能数到 USM 之前的位置）。
  两条时间轴分开：快照 10 秒写 Redis、`task_runs` 60 秒一行。
- **新增 3 个测试文件共 67 条**（全部离线、不连设备）：`test_trap_usm_plan.py`(17) /
  `test_trap_throttle.py`(28) / `test_trap_listener.py`(22，含一条真 UDP 端到端)。
  连同上一轮的 `test_trap_usm.py` 与 `test_trap_receive_path.py`，**trap 相关 73 条全过**
  （再加 `test_dm.MigrationScriptTests` 5 条共 78 条一次跑完、13.7 秒）。每条抑制都配了反向用例。
- **新增 `scripts/systemd/netpulse-trap-listener.service`**：`AmbientCapabilities=CAP_NET_BIND_SERVICE`
  （给 unit 的能力，**不是**给解释器 `setcap`）、就绪门只等 5236（Redis 不参与，拿不到就降级）、
  `Restart=always`。`netpulse.env` 加 `TRAP_LISTENER_ENABLED=0` / `TRAP_LISTEN_PORT=162`。
  **不进 `netpulse.sh` 的 `SERVICES` 数组**（拍板 3），脚本里写了为什么。
- **对账公式按实现更正（V7 §3.2 与计划 §3.4 各一处）**：原单条公式
  `packets_seen = accepted + ΣusmStats拒绝 + rejected_protocol_error + ignored_type`
  **漏了所有 `suppressed_*`**，第一次去抖命中就不平——而那不是故障。改成两条：
  ① `packets_seen = decoded_ok + rejected`；② `decoded_ok = accepted + …全部结局`。
  `rejected` 是**差值不是捕获值**：`ProtocolError` 在 `rfc3412` 内部就被吞了，外部拿不到分桶。
- **实跑验证（非模拟）**：非特权端口起真进程 → 外部发 2 条 INFORM →
  `packets_seen=2 / decoded_ok=1 / accepted=1 / rejected=1`、两条对账都平、
  近期列表字段逐个正确、`task_runs` 自动落一行 `trap_ingest(status=ok)`；试跑数据（1 行 `task_runs`、
  14 个 Redis 键）已清理。
- **实查读数（重要）**：注册摘要 `local=2 / device=0 / missing_engine_id=77`。
  `snmp_engine_id` 全为 NULL ⇒ **当前上线一台也收不到 TRAP**（INFORM 可收，走本地那条）；
  `local=2` 说明 77 台用**两组**不同凭据，按「一份档案」假设写会漏一组。
- 自检：`dedup_check.py --max-diff-blocks 34` 退出码 **0**。

### 2026-11-06 14:10:37 — 执行 `007` + 补 `snmp_engine_id` 字段；B2-0 定因被真机原包推翻并改写 V7/计划；新增接收路径单测

用户「按你推荐的先做 1、2、4 项」⇒ 执行上一轮列的 1（`007` + `models.py`）、2（B2-0 固化单测）、4（文档四处一致性）。
**第 2 项在写单测之前先跑了探针，结果推翻了 12:20 的定因**，所以这一轮同时是一次规格纠错。

- **`007` 已执行**（开发库，非重跑）：`ALTER TABLE switches ADD COLUMN snmp_engine_id VARCHAR(128)` 用时 **10.00 秒**；
  核查 `total=77 / null_cnt=77`、列数 **40 → 41**。执行前确认库静止（`task_runs` 最近一行距今 **28807 秒**、
  `netpulse-collect-{worker,beat}` 均 `inactive`），未与周期采集并发。
- **`models.py`** 补 `Switch.snmp_engine_id`（`String(128)`、nullable），注释写明四条：轮询侧为什么不需要、
  取值**只能走 SSH `display snmp-agent local-engineid`**（`snmpEngineID.0` 华为不实现、`1.3.6.1.2.1.1.5.0` 是 sysName）、
  明文存不加密（不是密钥）、空值门禁按路线分支。ORM 读回 `id=3172` 正常（`engine_id=None`、`firmware=V200R024C00SPC500`）。
- **★ 推翻 12:20 的定因（B2-0）**：把 `/tmp/capture-C.pcap`（**还在**，2849 字节）里 `.27` 的 **9 个真机 trap 原字节**
  重放给**全新启动、未做任何预热**的 listener → **9/9 收下，六项 `usmStats` 全 0**，varbind 与
  `trap-decoded-C-20261106.ndjson` 逐字一致。**只**注册本地 engineID 时 → **0 条 + `usmStatsUnknownUserNames=9`**。
  读漏的一层：`processIncomingMsg` 的 **3.2.6 在 3.2.7 之前**，对合法 v3 报文**无条件**用报文自带 `boots/time`
  写 `__timeline` ⇒ 3.2.7 的 `raise ProtocolError(...)` **对合法报文不可达**。⇒ **不做预热、不做保活**。
  台架 11-06 的 0 条因此**仍未定因**，但已排除 USM 凭据与 timeline，候选缩到**进程/端口/窗口**。
- **新增 `backend/tests/test_trap_receive_path.py`**（真 UDP 回环、不连设备、不读库，3 条 5.9 秒全绿）：
  ① 未预热也能收下第一条（且六项计数全 0）；② 只注册本地 ⇒ 0 条 + `UnknownUserNames=1`（把「双注册可简化成一条」的退化挡住）；
  ③ `ifIndex=8` 落在 `…2.2.1.1.8`、**不是 `.1`**（钉住 §4.2 的更正）。
  与 `test_dm.MigrationScriptTests`、`test_trap_usm` 一起跑 **11 条全过**。
- **V7 三处改写**：§21.6.2 的「timeline 预热 + <300 秒保活」整段→**「不需要预热/保活」**并给出两臂实测表；
  §3.2 的观测缺口段去掉「`ProtocolError` 是主流形态」这个错误前提（**入口计数仍然要，理由换成「socket 到 secmod 之间不留痕」**）；
  §15.10.1.4 那句「定因是 USM timeline 缺失」→ **「定因未明，已排除凭据与 timeline」**。
- **`PLAN.md` 10 处**：顶部加**第五轮修订**索引；§2.2 / §2.3 / §3.2 / §3.6 / §3.4 / §4.2 / §5「2 前」/ §9 第 1 条 / §10 B2-0 行
  逐处改写；`trap_usm.py` 的职责从「三件」收回「双注册」；B2-0 从「待写夹具」改为**已完成**。
- **`test/2026-11-05-trap-retest/NOTES.md`**：新增 §6.4.2（两臂实测表 + 「6.4.1 错在哪」），并给文末「V7 回写状态」加撤回框。
- **第 4 项复核（判据实测）**：`拒绝 apply 并报错` = **0**、`apply 一律 refused` = **0**、`算法取值必须落在` 重复 = **1**；
  `007_snmp_engine_id.sql:60` 已按路线分支；§15.10.1.4 的 6192 有撤销框、§21.6.5 步骤 6（7120）也有。
  全仓非 `test/` 命中只剩 `.workbuddy/memory/` 的历史记录（不影响判据）。
- **自检**：`dedup_check.py --max-diff-blocks 30` **退出码 0（全部判据通过）**；`PLAN.md` 605 行、表格行无未闭合。
- **本轮未连设备、未写业务数据**（唯一写库操作是 `007` 的那条 DDL）。

### 2026-11-06 13:32:04 — 开工评估：普查 77/77 台缺 `notify-view`（收益面为 0），按用户拍板把本期收敛到 `.27`；顺手修掉 4 处文档不一致

- **13:32:04** **起因**：用户问「现在评估这个计划中哪些可以动工了」。评估时顺手跑了计划 §8 第 4 条那件「成本极低」的只读普查（`config_backups` 每台取最新一份，**读库不连设备**），结论**改写了 §21.6 的价值判断**：**77/77 台全部缺 `notify-view`**（任意位置 0 命中），而 77/77 都有 group 行与 `usm-user v3` 行 ⇒ 只缺这一个参数；有全局 `snmp-agent trap enable` 的仅 1 台，是 `switches.id=850`（`192.127.241.34` / R019），**不是 `.27`**（其备份停在 10-28，早于 11-06 人工补）；`target-host` 全库 0 台（备份代早于下发，属预期）。**时效限制一并写死**：75 台最新备份停在 10-19、2 台 10-28，是三周前快照 ⇒ 准确表述是「**截至最后一份备份，全网 0 台具备出站资格**」，不许写成「此刻」。
- **13:32:04** **由此反转一条测试权重**：`prerequisites()` 一上线，76/77 台会 `refused missing_notify_view` ⇒ **`refused` 是主路径、`planned` 是 `.27` 那个特例**，与计划 §6 原来的「正常路径 planned / 异常路径 refused」正好相反，已在该条更正。并如实记一条**未验证**：`.27` 的恢复是 `notify-view` 与全局 `trap enable` **同时**加（§8 第 3 条未分离）⇒「只补 group 一行就够」**从未在任何设备上验证过**，给 76 台开补偿草稿这件事本身还缺一条已验证路径。
- **13:32:04** **用户拍板（本轮新增 §1 第 5 条）**：「计划中交换机配置下发这项功能就是为了给其它交换机补 trap 配置而提前做的，现在只需要先在 `.27` 实现即可，后续再把 trap 配置下发给其他交换机」⇒ 本期成功判据是 `.27` 端到端闭环，**不是全网可下发**；B3 估算从 3–4 天收窄到 **2.5–3.5 天**（批量侧场景与压测随下一阶段走）。
- **13:32:04** **连带改一条语义（§4.2 末）**：既然批量下发是这条链路的目的，`refused` 就**不能是死路**——`response_body` 必须逐台写清「缺哪一项、当前值、要补成什么」，`config_pack` 注册表**预留第二个包位**（候选 id `snmp-group-notify-view`），**但本期不实现、不给它的写命令**（拍板 1 +「下发范围窄于修复范围时宁可 refused」）。
- **13:32:04** **B1 剩余清单新增四处（§2.3 末，全部文档级、不占拍板位）**：① `sql/dm8/007_snmp_engine_id.sql:60` 仍写「本列为空时拒绝 apply 并报错」——上一轮「归零」只覆盖 V7，**这份待执行脚本漏了**；② V7 §15.10.1.4 的 `6193` 与 §21.6.5 步骤 6 引用块 `7104` **都没有 11-06 撤销框**，而 `6237` 已撤销同一结论，`7104` 在八步里面会被照抄；③ §21.6.5 **步骤 1** 只查「usm-user 存在且组别存在」，没查 `notify-view` 与 feature `Current`，与 §4.2（V7:1259）成两套口径；④ `.27` 库里 `firmware_version = V200R024C00SPC500`，§21.6.2 标注写 R022 ⇒ B3 的 `tested_firmwares` 照抄会把自己唯一能测的那台判 `refused`。
- **13:32:04** **只读实查另确认**：`switches` **40 列、无 `snmp_engine_id`**（游标元数据核得）⇒ `007` 确实未执行，B1 的代码部分是真实工作量。**本轮未写库、未连设备。**
- **13:33:37** **顺手把上面那四处文档不一致修掉了**（它们只有对错、没有取舍，不占拍板位）：① `sql/dm8/007_snmp_engine_id.sql:60` 的旧门禁改成**按路线分支**（INFORM 不因空值 refused / TRAP refused / 两条共用 `engine_id_mismatch`），`grep 拒绝 apply 并报错` 在代码与文档里**归零**（只剩 `test/` 留档与本文件）；② V7 §15.10.1.4 的 `6193` 段**直接加撤销框**（「④ 与换设备的判断恢复原强度」整段结论作废，方法与留档保留）；③ §21.6.5 **步骤 6 引用块**（原 `7104`）的「卡点确定在设备的事件生成侧」也加撤销框——**这处最要紧，它在八步里，是会被照抄的那一页**；④ §21.6.5 **步骤 1** 从「查对象在不在」扩成**三项参数判据**（`notify-view` 覆盖 trap OID / `usm-user` 属于该组 / feature 的 **`Current`** 列非 `Default`）并写明 `refused` 只给指路与不可照抄的草稿、本包不许补 `notify-view` 与全局 `trap enable`。**自检**：`dedup_check.py --max-diff-blocks 26` **退出码 0**（6 个差异块全为本次编辑）。**产品代码仍零改动。**

### 2026-11-06 12:35:33 — 把 9 个真机 trap 的结论回写进 V7（8 处）：接收端 timeline 补进 §21.6.2、`ifIndex.1` 错句更正、`usmStats` 全 0 的观测缺口、本期收窄为「只记录」

- **12:35:33** **起因**：用户要求「按你推荐的修改计划」执行。上一轮只改了 `PLAN.md`/`NOTES.md`，规格没动；本条把实测事实写进 V7，并把计划 §10 回写清单里的三处文档矛盾一起清掉。**产品代码仍零改动**。
- **12:35:33** **§21.6.2 新增「接收端还必须维护 per-engine timeline」**（原规格完全没写这一环，按它实现出来仍是 0 条）：判据在 `service.py` 是「`msgAuthoritativeEngineId` 等不等于自己」而**不是 PDU 类型**——不等于就走非权威分支、要求该 engineID 在 `__timeline` 里，否则 `ProtocolError("Peer SNMP engine info missing")`，且**这个 raise 在 `usmStats` 计数之前**。TRAP 形态必中（9 个包 `0xA7`，`msgAuthoritativeEngineID` 逐字等于设备 `local-engineid`）；**INFORM 形态理论上不需要（RFC 3414 §3.2 确认类 PDU 的权威引擎是接收方），但这是推算不是实测**，设备若把自己的 engineID 塞进 INFORM 就退回非权威分支 ⇒ **B1.6 必须打日志确认到底是哪一个，不许按 PDU 类型假设**。落地要求：预热用 `sysUpTime.0`（**不能用 `snmpEngineID.0`，华为不实现**）+ 保活 < 300 秒（`__expire_timeline_info` 300 秒删条目）、**listener 启动即预热**、**常驻定时任务与 `collect` 分开计数**（77 台 ≈ 0.32 请求/秒）。另记一条好处与一条风险：预热走 GET 拿的是**此刻**的 engineID，对 engineID 变更天然免疫；而双注册的 `usmUser` 按库里旧值建，**列一过期那条就废**（`.27` 实测 `…D87450`→`…DE2240`）。
- **12:35:33** **§4.2 更正「从 `ifIndex.1` 取 ifIndex」**：真机 varbind 是 `1.3.6.1.2.1.2.2.1.1.8 = 8`，`ifIndex` 是**列**、实例后缀是**端口自己的 ifIndex**；`ifIndex.1` 只对 1 号口存在，照原句实现 8 号口要么取不到要么永远读成 1，**且不报错**。归一字段从 `{trapType, trapIfIndex}` 扩到 `{trap_type, trap_ifindex, source_ip, received_at, admin, oper, ifname}`——**`admin`/`oper` 不是可选项**：`admin=1+oper=2` 是物理断链、`admin=2+oper=2` 是**有人把它关了（包括我们自己）**，两者 `snmpTrapOID` 完全一样。同时补 `msgID` 缺号（81/84/86/87/88/89/90/92/93，**缺 82/83/85/91**）这条丢包硬证据 ⇒ **trap 只提供「事件时刻」，不提供「当前状态」**。
- **12:35:33** **§3.2 补观测缺口**：timeline 缺失时**六个 `usmStats` 全 0**，与「设备没发」同形。新增 socket 层 `packets_seen` / `decoded_ok` / `rejected.protocol_error`，给对账公式 `packets_seen == decoded_ok + Σ rejected`，并要求 `packets_seen>0 ∧ decoded_ok=0` 显示成「链路已通、接收端未解开」，**不许写「设备没发」**。
- **12:35:33** **§3.3 按拍板 4 收窄并补两处**：① 新增第 0 条 **OID 白名单先于抑制**（只认 `linkDown`/`linkUp`，依据是 9 条实测分布里 5 条非端口事件，**噪声第一来源是 VTY 登录**，不能按「标准/私有」二分）；② 去抖键写死 `(source_ip, port_ifindex)`，并给出一次插拔**三条**通知（linkDown→linkUp→MSTP，后两条 263ms）；③ 防自激环从一种扩到三种——**新增「阻断动作自激」**：我们自己 `shutdown` 也产生 `linkDown`，判据只能用消息自带的 `ifAdminStatus`（`held_by_us()` 在锁释放后归不了因）；④ 明确**本期只记录 + 计数、生产调用点为空**，第 3、4 条连作用对象都没有，**界面不许写「六条抑制已生效」**。
- **12:35:33** **清掉计划 §2.3 列的三处文档矛盾**：`拒绝 apply 并报错` 从 **2 处归零**（§7.6.9.7 与 §21.6.2 统一指向 §21.6.5 步骤 3 的分路线门禁，另补一条两条路线共用的 `engine_id_mismatch`）；`算法取值必须落在 §7.6.9 的交集里` 的**重复段删掉一遍**（保留带 `.27` 实测细节的那一遍）；`§21.6 的 apply 一律 refused` 这条**总闸解除**——语法已被 `inform`(10-14) 与 `trap`(11-06) 双向实测覆盖、`agent-engine` 两条路线都有不配也成功的实例，`refused` 收回到只有门禁项；**仍未验的改写为两条行为**（`inform` 收不收链路事件、`notify-view` 是前置状态且不进指纹）。另在 §15.10.1.3 的 10-14 回环记录里给 `1.3.6.1.2.1.2.2.1.1 = 7` 加一句限定（那条 `.1` 是我造包时把 ifIndex 填成 1 造成的），免得后人拿它当取法依据。
- **12:35:33** **§4.2 第一条命令归属也一并更正**（本轮第 8 处）：`snmp-agent trap enable feature-name ifnet …` 在 VRP 上**开不出链路事件**——2026-10-16 实测 `IFNET` 列表里没有 linkUp/linkDown，接口链路事件在 `RUMNG`（`FMRuMngRuPortLinkUp/Down` 的 Default 与 Current 都是 `on`）。11-06 那些包是「全局 `snmp-agent trap enable` + v3 group 补 `notify-view`」之后才发出来的 ⇒ **§21.6 的下发判据不能是「有没有 `trap enable`」，必须是两样前置都查实**；**本产品不下发全局 `trap enable`**（它把 ARP/STP/登录一起打开，实测 9 条里 5 条因此产生）。这一条与 §15.10.1.2、§21.6.5 步骤 5 的既有结论对齐，改前 §4.2 与它们互相矛盾。
- **12:35:33** **自检**：`test/2026-11-03-v7-dedup/dedup_check.py --max-diff-blocks 18` **退出码 0**（12 个差异块、行数 8687→8809；`HEAD 有而工作区没有`的 6 行逐条核对全部是本次被替换的旧原文）。`grep -c '拒绝 apply 并报错'` = **0**、`grep -c '的 apply 一律 \`refused\`'` = **0**、`grep -c '算法取值必须落在 §7.6.9 的交集里'` = **1**。

### 2026-11-06 12:24:07 — ★ 9 个真机 trap 全部解密成功；接收端「0 条」定因到 USM timeline 缺失；trap 计划按这轮事实再改 9 处（产品代码零改动）

- **12:24:07** **起因**：用户要求核实「上午抓到的 trap 报文能否解析内容」。答案分两层：**报文本身是 SNMPv3 authPriv（`msgFlags=0x03`、用户 `u1`、SHA + AES-128、engineID `8000DDED033CC786DE2240`），无口令只能看到 `msgID/engineID/boots/time/user` 与密文长度；有口令则全部可解。**用开发库 `.27` 的 `snmp_auth_key_encrypted`/`snmp_priv_key_encrypted`（`master.key` Fernet 解出）做 RFC 3414 本地化，**HMAC-SHA-96 与包中 12 字节逐字相等**；再按 RFC 3826 `IV = boots(4)‖engineTime(4)‖salt(8)` 解 AES-128-CFB，**9/9 条 varbind 全部还原**。
- **12:24:07** **★ 定因（这条是本条的核心）**：台架 `trap_rx.py` 对同一批包**收到 0 条**，卡点**不是** `msgFlags`（设备的 `0x03` 合规）、**不是**口令（HMAC 9/9）、**也不是**时间窗或解密（`usmStatsNotInTimeWindows` / `usmStatsDecryptionErrors` 实测均为 0），而是 **USM 的 per-engine timeline 从未建立**：`pysnmp/proto/secmod/rfc3414/service.py` 对「非权威引擎」要求 `msgAuthoritativeEngineId in self.__timeline`，否则 `raise error.ProtocolError("Peer SNMP engine info missing")` **直接丢包，且这个 raise 发生在 3.2.7a/3.2.7b 的 `usmStats*` 计数之前** ⇒ **六个 `usmStats` 全 0，不能反推「没收到」**。回环 PoC 能过是因为收发两端同一个栈、发的时候 timeline 已存在；真机 trap 是对方主动发，接收端从未与它通信过 ⇒ 必丢。
- **12:24:07** **判据（离线复现，不占插拔窗口，`/tmp/trap_probe.py`）**：用开发库口令按 RFC 3414/3826 **现场构造**一条 linkDown（同 engineID、同 `ifIndex=8 / admin=1 / oper=2 / Gi0/0/2`，时间取当前以排除「时间窗过期」干扰）。① timeline 为空 ⇒ 收到 **0 条 + 六项 `usmStats` 全 0**；② 给该 engineID 注入 `boots/time`（等价于先做一次 v3 GET 发现）⇒ **收到 1 条，varbind 逐字正确**。⇒ **解法**：`trap_usm.py` 除双注册外必须 **预热 timeline + < 300 秒保活**（`__expire_timeline_info()` 在最后一次收到该引擎报文 300 秒后删条目，设备安静 5 分钟后下一条又会丢；保活间隔不能与采集周期 `P` 绑）。
- **12:24:07** **解出来的事件（9 条，明文留档 `test/2026-11-05-trap-retest/trap-decoded-C-20261106.ndjson`）**：linkDown ×2、linkUp ×2、`hwMstpiPortStateForwarding` ×2、`hwUserLogin` ×2、`hwUserLogout` ×1。时间线是两次真实插拔（`linkDown` → `linkUp` → MSTP 进转发，后两条相距 263ms），中间夹着 `admin@192.127.32.11` 的 VTY0/VTY1 登录与 VTY1 登出。**`msgID` = 81/84/86/87/88/89/90/92/93，缺 82/83/85/91，至少 4 个序号没到**（原因未分离），⇒ **不能假设「每次端口翻转都收得到」**，trap 只能写「瞬时事件加速器」。
- **12:24:07** **计划修订（`test/2026-11-05-trap-plan/PLAN.md`，逐处标「⚠ 12:20」）**：① §0 的 B2-0 与 §8 第 1 条**从「未定因」改为「已定因」**，删除「三个候选逐个点名」与「必须 pcap + 日志同窗」的现场判据；② §3.2 **`trap_usm.py` 职责加 timeline 预热与保活**（原计划只有双注册，缺这一环，按原规格实现出来仍然 0 条）；③ §3.3 **「`ifIndex.1` 取端口」是错句**——真机是 `ifIndex.<自身>`（`…2.2.1.1.8 = 8`），照原句实现**取不到 8 号口**；同时补 `if_descr` / `if_admin_status` / `if_oper_status` 三个字段（用来区分物理断链与配置 shutdown，**本产品自己阻断也会产生 linkDown**）、补 `snmpTrapOID` 白名单、**把去抖键写死成 `(source_ip, ifindex)` 并保留第一条**（一次插拔来三条：linkDown → linkUp → MSTP，后两条相距 263ms）；④ §3.4 与 §6 第 1 条 **推翻「导出六个 `usmStats` 就分得开」**，必须再加 socket 层 `packets_seen` 与 `rejected_protocol_error`，并给对账公式；⑤ §4.2 步骤 5 澄清「`IFNET` 里没有 linkUp/linkDown」不等于「不存在这类通知」（实际收到的是标准 IF-MIB `1.3.6.1.6.3.1.1.5.3/.4`）；⑥ §8 第 5 条**噪声归因更正**——10:18:58/10:19:03 那两个包是 **VTY 登录/登出**，不是 ARP/STP；⑦ §7 补 `msgID` 空洞这条硬证据。**B2-0 由 0.3 天降到 0.1 天、不再占插拔窗口、也不再需要与 B1.6 同轮**（原「合并省钱」的前提随定因而失效）。
- **12:24:07** **纪律与范围**：**产品代码零改动**、**未回写 V7**（回写清单新增第 7 项：§21.6.2 要写「接收端必须维护 per-engine timeline（预热 + <300 秒保活）」，这是原设计完全没写的一环）。**一手抓包 `/tmp/capture-C.pcap` 已被临时目录清理**，解码明文已固化进仓库，证据不再只活在 `/tmp`。**本轮自己的错**：造包时把 `msgAuthenticationParameters` 填成 `0xAA` 占位符再算 HMAC（RFC 要求**置零**），得到 `WrongDigests=1`；且差点把「实验 A 0 条」当定因证据——那次 HMAC 本身就是错的，被 timeline 检查挡在前面才「看起来对」，**修掉 HMAC 重跑后结论才成立**。

### 2026-11-06 11:33:10 — ★ 四轮「`.27` 不发 trap」的真阻塞定到具体一行：v3 group 缺 `notify-view`；A/B 两臂的归因作废重开；trap 计划按新事实整节修订（产品代码零改动）

- **11:33:10** **起因是用户提出自己去宿主机抓包**，要我先把 trap 发送指到 `192.127.32.11`。我只发了 `snmp-agent target-host trap … v3 privacy` **一条**（读回五项一致、Trap 行联动 `enable`、基线 `9df01350…`→`7190760f…`）；**真正让它开始发的是人工补的两行**：`snmp-agent group v3 nms01 privacy read-view HWview` → **追加 `notify-view HWview`**，以及全局 `snmp-agent trap enable`。当前基线 `a28db48d…`（`test/2026-11-05-trap-retest/baseline-config-20261106-usertrap-redacted.txt`，cipher 段已替换）。
- **11:33:10** **★ 机理与判据（这是本条的核心）**：v3 group 没有 `notify-view` 时，通知在**出站前被视图过滤器整块丢弃**，所以 `Inform-PDU sent`、per-target 六项、`current notification count` **全部为 0 且一动不动**——**这正是 10-16 与 11-05 那四轮「四层设备侧证据互相自洽却全错」的形状**。修复后**同一台、同一个 `GE0/0/2`、同一种 NAT 路径**发出 **9 个 SNMPv3 包**，被我这边 `tcpdump udp port 4162` 抓到（源 `192.127.241.27:64670`）；包里 `msgSecurityName=u1`、`msgAuthoritativeEngineID=8000DDED033CC786DE2240` **逐字等于** `display snmp-agent local-engineid` ⇒ **V7 §21.6.2「trap 型发端用自己那个 engineID」由推测升为实测**。
- **11:33:10** **撤销两条既有结论（包括我自己昨天写的，谁写的都要撤）**：① 「A/B 两臂都 0 包 ⇒ **目的地类型候选已排除**」与「**换设备确定需要**」**作废**——两臂跑在**缺 `notify-view` 的配置代**（一手对比：`baseline-config-redacted.txt:195` 只有 `read-view` ↔ 新基线第 194 行两样都有；两臂 undo 后哈希回到 `9df01350…` 同一代），**当时设备对两种类型都不发 ⇒ 对照没有判别力**；`inform` 型在修复后**从未重测，是「未测」不是「不通」**。② 「`Trap-PDU accepted and processed` 是接收侧、在 trap 实验里毫无解释力」**收窄**——今天它 29→37 且**每次增长都对应一次真实翻转、静止段 Δ=0**（`phy-C-20261106-021147.jsonl` 15 个采样点），而同段 `GetResponse-PDU accepted` 显然是发出方向 ⇒ 这段是混合计数，**本台上这一行读作「实体发出并处理了一条 Trap-PDU」**。**V7 §15.10.1.4 与 §21.6.5 的相应句子列入 B1 回写，本轮不改 V7**（归因还差一次 B2-0，先写会留下一版半对半错的规格）。
- **11:33:10** **★ 新阻塞（比原阻塞便宜得多，且在我们这一侧）**：包到了虚拟机，**台架接收端解出 0 条**。已排除两个候选——① ~~`msgFlags=0x03` 说明设备少置 Authentication 位~~**是我的位表错**：PySNMP 7.1.30 `proto/mpmod/rfc3412.py` 解码表写明 `msgFlags & 0x03 == 0x03 ⇒ securityLevel 3 = authPriv`、`0x04` 才是 reportable，**设备的 `0x03` 完全合规**；② ~~口令不对~~：按 RFC 3414 A.2.1 用开发库 profile 的 SHA 口令离线重算，**HMAC-SHA-96 与包中 12 字节 9/9 逐字相等 ⇒ 认证是真的**。**因此「要不要放弃来源认证」这个问题不成立**；剩下 `usmStatsUnknownEngineIDs` / `usmStatsNotInTimeWindows` / `usmStatsDecryptionErrors` 三个候选**必须逐个点名再动代码**（AES 本地化的 32 字节扩展我还没做到，**这一路尚未验证**）。⚠ 第二个窗口 11:02–11:07 的 pcap 是 **0 包**，那轮「0 条」不作数——**判据是「同一条报文同时被 pcap 抓到 + 日志/计数器打出拒绝原因」**。
- **11:33:10** **计划修订（用户拍板「先做 A」）**：`test/2026-11-05-trap-plan/PLAN.md` 改到 422 行、§8 整节按「能不能开工」重排为 11 条。六处实质改动：① §0 阻塞段与「验收两层」撤销，改为**单层 + 新增前置 B2-0**；② §2.2 四条缺项**逐条坐实**（`trap_listener/trap_usm/trap_throttle/config_push/config_pack` **五个模块全不存在**、listener 与 ops 两个 unit 不存在、`ops:trap-target` scope 不存在、`httpapi.py` 里 `trap-target`/`trap/stats` **零命中**、四个新单测只有改造前的 `test_trap_usm.py` 在、开发库 `switches` **40 列无 `snmp_engine_id`** 且 `007` 未执行）⇒ **「trap 计划是否开发完成」的答案是：B1–B5 零进度，只有 B1.5 执行过而其结论已作废**；③ §2.3 加注四处 V7 矛盾**一处都没改**（`grep -c`：`拒绝 apply 并报错` 2、`apply 一律` 1、`取值必须落在` 2）；④ §4.2 命令形态从「已定稿 inform」**重开为两候选并列**，前置链判据从「三条对象已存在」重写为**四项逐参数查实**（`notify-view` / `u1` 属于 group / `HWview` 含 `internet` / feature `Current`）——**「对象存在 ≠ 参数齐全」就是本轮的根因**；⑤ §6 新增两条硬判据：**`usmStats*` 必须导出**（否则「解不开」会被显示成「设备没发」）+ 状态词**从三个扩到四个**（`applied` / `startup_saved` / **`delivered`** / **`decoded`**），并给前置检查配**反向用例**；⑥ §9 新增 **B2-0（0.3 天，定因）** 与 **B1.6（0.3 天，重跑对照臂）**，并把两者**合并成同一次现场插拔窗口**——`inform` 有 Report 协商、`trap` 没有，一次插拔各覆盖时间窗候选的一半，**插拔窗口是稀缺资源，这条省钱是实测换来的**。
- **11:33:10** **顺带三条现场事实**：① **全局 `snmp-agent trap enable` 有背景噪声**——10:18:58 与 10:19:03 两个包**不对应任何插拔**，所以「收到包」不能直接读成「链路事件」，这条给 §3.3 防自激与将来接采集的风暴量级提供了下界；② **`notify-view` 与全局 `trap enable` 同时加 ⇒ 真阻塞归谁还没分离**（一条旁证偏向 `notify-view`：11-05 还没有全局 enable 时 `FMRuMngRuPortLinkDown/Up` 的 Default/Current 已是 `on/on`），**建议不在 `.27` 上做单变量分离**（撤全局 enable 留不可再撤的 `undo` 行、撤 `notify-view` 要动人工补的行），落点改成「前置两样都查实」；③ **全网有多少台缺 `notify-view` 是 §21.6 收益面的前置事实**，判据来自 `config_backups` 原文，只读不连设备、成本极低 ⇒ 列入 B1。
- **11:33:10** **本轮我自己踩的四个新探针错**（接 `trap-retest/NOTES.md` 那份清单，累计十条）：① **拿 net-snmp 的位表当通用事实**判设备缺陷（不读锁定版本源码就引枚举，本仓库同族第 7 类）；② **HMAC 置零偏移差一字节**（`spv+(aj-1)` 应为 `spv+aj`）得到 0/9 并差点上报「口令不对」，**且第一次还同时漏了 tcpdump 行尾的 2 位十六进制组——两处错叠在一起恰好自洽**，只有靠「载荷 = IP 总长 − IHL − UDP 头」这种独立长度校验才抓得住；③ **连续四次按印象写库 API**（`add_transport` 参数 / `getMibBuilder` / `setLogger` / `setEventLoop`）+ 造出一个不存在的 `usmStatsReplays`（真名 `usmStatsNotInTimeWindows`），**白等三个 300 秒窗口**，最后改用仓库里那份跑通过的 `trap_rx.listen()` 才成；④ **差点把「0 条」与「0 包」混用**（第二窗口 pcap 只有文件头）。
- **11:33:10** **纪律与范围**：**本轮没有写任何产品代码**；提交前复核发现 V7 里「这台设备不产生 trap / 换设备确定需要」还原样留着，**补了三处撤销标记**（§15.10.1.2 的 10-16 更新框、§15.10.1.4 的 11-05 18:07 补记块、§15.10.1.4 第 ④ 段），**只标「已撤销、依据在哪」，正文结论与归因一律留给 B1 重写**（不在没有 B2-0 的情况下写半套新规格）；`ifLastChange` 那轮改了四处 V7 见上一条目。设备侧留下三行 trap 配置：我发的 `target-host` 那行**可干净撤销**（撤销判据按 `--baseline-sha`，昨天已验过回基线），**人工补的两行不在本期撤销范围内**，界面与留档不许报「已回到干净基线」。全程未发 `save`、未动端口/VLAN/trunk/`role`、未改 `u1` 的 auth/priv。

### 2026-11-06 08:47:30 — ★ 轮询延迟有了实测数（36 秒的 down 整段夹在两次采样之间，一次都没看到）；`ifLastChange` 判别实验判掉「不刷新」这个候选，代之以逐台常数 `K ≈ 285.5` 秒

- **08:47:30** 用户的问题是「**轮询拿到端口变化，距离真正的变化晚了多少秒**」。**这个问题有两个答案，混在一起必然得到一个错的数**，所以本轮分开量（`test/2026-11-05-trap-retest/poll_latency.py`）：① 「**状态被看到**的延迟」——轮询只知道采样那一刻的状态；② 「**变化时刻被知道**的延迟」——这才是 `ifLastChange` 存在的意义。
- **08:47:30** **① 的实测答案**：`task_runs` 只读查 `.27`（`switch_id=3172`）今天 12 次轮询，**逐次间隔 160.0 ± 0.1 秒**（`P=150` + 本台 2.3~3.9 秒）。用户 00:22:29 UTC 拔线、00:23:05 插回（**断开 36 秒**），生产轮询落在 **00:21:43 与 00:24:23 UTC** ⇒ **整段 down 夹在两次采样之间，一次都没采到**，库里与界面与「从没断过」逐字相同。**所以「晚了多久」不能报成一个常数**：它是 **0 ~ 一个实测间隔（本机 160 秒）的均匀分布**（中位 ~80 秒），且**短于该间隔的断开有 ≈`1 − 时长/间隔` 的概率整段不可见**。另记一条数据模型的限制：**库里没有端口状态历史表**，「哪一轮第一次看到 down」这类问题现在**无法回答**——这次连「看到」都没发生。
- **08:47:30** **② 的判别实验（`iflc_hold.py`，需现场配合，纯 GET 不写设备）**：上一轮 `iflc_watch.py` 看到 `age = sysUpTime − ifLastChange` 恒在 285~288 秒、**从没接近 0**，这个形状有两种成因（A 时间基不同源 / B 那本来就是真实间隔），**只能靠「制造一次已知事件」分开，靠拉长观测时间是平均不出来的**。判据一条：拔下保持 ≥20 秒，期间 `ifOperStatus.8` 必须读到 `down`。结果：down 连续 18 个读数（00:22:30→00:23:04）里 `age` 从 **286.2 线性涨到 320.4**（1:1，与 `sysUpTime` 同步）、**没有一个样本接近 0**；插回后 stamp 前进 **3667 ticks = 36.67 秒**（= 真实断开时长），`age` 立刻复位到 **285.7**。**⇒ 解释 A 成立，但「哪一半坏了」要说准**：**这一列确实随真实插拔刷新**（两次实验合计 16 次前进，`age` 复位值全落在 **285.3~288.1 秒**，极差 2.8 秒），**差值可信、分辨率确实是 0.01 秒**；**坏的是绝对时刻** —— 本固件写的是 `ifLastChange = sysUpTime_at_event − K`，`K ≈ 285.5` 秒，**IF-MIB 那句 "The value of sysUpTime at the time…" 在这台不成立**。
- **08:47:30** `K` 在小时级不漂（**这条是推算不是直测，只支撑「不漂」，不支撑「精确到秒」**）：用 14 小时前那次真实插拔（昨天 10:05:21 UTC 插回，`phy-B-*.jsonl:21`）反推得 `K = 290.0` 秒，与 285.3~288.1 相差在昨天 ≤17 秒的采样粒度之内。**落地要求三条已写进 V7 §4.3**：① **不许把 285.5 写进代码**（单台单固件，与「实测赢文档只能限定在这一台这一版」同一条纪律）；② 要绝对时刻必须**逐台标定 `K`**（对一个刚变化的口采一次样，`age` 即 `K + 检测延迟`；标定本身需要一次可观测事件）；③ **未标定只许用差值**——「stamp 变了 ⇒ 这个口自上次采样以来变过」这条判据不受偏差影响。
- **08:47:30** **另两条本轮测到的上限**：① `ifLastChange` **只有一个格**，存的是**最后一次进入当前状态的时刻**——down 的 stamp 在 36 秒内就被 up 的 stamp 覆盖，**中间那次短断开只能知道「发生过」，拿不到时刻**；② **这一列代码里根本没接线**：`checks.py:214` 有 `IF_LAST_CHANGE` 常量但**没有任何一处 walk 用它**，`if_change.py` 的换算器只被 `tests/test_if_change.py` 引用，`sql/dm8/` grep `last_change` **为空**、`switch_ports` 没有列。**V7 §4.3 写的「必采列」目前是纸面能力**，而 10-16 那次实测通过的是「77/77 台采到这一列」，**不是「换算出的时刻可用」**。
- **08:47:30** **回写 V7 四处**（同一句「精确到 0.01 秒」在文档里出现三处，按「一条事实散在多处」的规矩一起改）：**§4.3** 换算式加 `K` 项、~~「换算时刻与人工操作吻合」~~ 与 ~~「精确到 0.01 秒」~~ 划掉并给收窄说法、追加 `K` 判别实验框（含实验形状、16 次数据、三条落地要求、两条上限）与轮询延迟实测框、**新增「本节写的是必采列但代码未接线」**；**§15.10.1**（⑥ 段末）「一条可用的替代（已回写 §4.3 并实测通过）」改为「通过的是能采到、不通过的是换算可用」；**§22.2** 末段「给的是精确到 0.01 秒的时刻」补三处限定（`K` / 只有一个格 / 未接线）。**没有改判据**：Trap 仍不作判定依据、仍不推迟周期轮询、`ifLastChange` 仍不依赖 Trap。**另在 §4.3 显式声明这里的 `K` 是时间基偏差的秒数，与 §2.2 的并发度 `K_i` / 包络 `K(P)` 不是同一个东西**（同一个字母在本文档里已有两个含义，不写出来后人会互填）。
- **08:47:30** **对 trap 计划的影响（`test/2026-11-05-trap-plan/PLAN.md`）**：§7 那条「`ifLastChange` 这条替代信号**已经可用**」**更正为「设计上可用、代码未接线、且未标定 `K` 只给相对量」**；§8 新增待拍板 7「`ifLastChange` 要不要本期接线（列 + 每轮多采一列 + 换算接进结算 + 逐台 `K` 标定）」，推荐**排在 B3 之后**，理由是它把「端口变过」从 0~160 秒里救出来**比 trap 便宜得多**（不改设备、不加监听端口），**而 trap 的增量价值此刻应重新表述为「瞬时事件」而不是「精确时刻」——两件事不许混着卖**。§8 待拍板 6 标注 11-05 傍晚已答（A/B 两臂同样 0 包）。
- **08:47:30** **本轮我自己踩的两条探针错**（按「先查探针」的规矩记）：① `iflc_watch.py` **只取 `sysUpTime` + `ifLastChange`，没取 `ifOperStatus`** ⇒ 那 13 次 stamp 前进**没有一条独立证据说明口真的动了**，只剩「差值像拔插节奏」的间接推理；`iflc_hold.py` 补第三个对象才成立——**判别实验必须同时观测「事件本身」，不能只观测被考察的那个量**。② **把「`age` 恒 ~285 秒」读成「这一列不刷新」**：昨天 18:0x 之后它显示 50547.8 秒，第一反应是「十几轮插拔它都没动」，其实 `age = 真实间隔 + K`，14 小时静止本来就该是 5 万秒——**恒定值有两种成因时只能制造已知事件来分开**。
- **08:47:30** **自检**：`test/2026-11-03-v7-dedup/dedup_check.py` 退出码 **0**。结构判据（标题行 1 次、28 个章节行无重复、无表内硬换行）全过；差异块按 **11** 跑（默认预算 8）——**多出的 3 块是 11-05 那次尚未提交的 §15.10.1.3 / §15.10.1.4 / §21.6.3 回写**，逐块核对过：本次 7 块全部对应上面列出的四处改动，被替换掉的 8 行**逐条都是旧版原文**，无整段重复、无误删。行数 HEAD 8538 → 工作区 8667（+129）。**产品代码只动了一处、且是模块说明不是逻辑**：`backend/netpulse/if_change.py` 的 docstring把「时间基准的两个坑」改成三个（补上 `K` 那条，并写明**接线时漏掉它会算出一个看起来仍然合理的错时刻**）、开头的延迟叙述改成实测 160 秒 + 36 秒漏检那条。**换算器一行未改**（`K` 属未决项，写进代码就等于把单台观测当全局结论），`tests.test_if_change` 14 条仍全绿。

### 2026-11-05 18:11:14 — ★ A/B 两臂真机跑完：`trap` 型目的地同样 0 包，「目的地类型」这个候选被排除；B 臂的判据退化一并记档

- **18:11:14** 用户现场配合完成拔插。**两臂只变一个变量**（目的地类型 `inform` → `trap`），同一台 `.27`、同一个口 `GE0/0/2`、同一套接收端，每臂 6~8 轮真实拔插。**结果两臂都是 0**：接收端 0 条、`udp/4162` 抓包 0 包、设备 `current notification count 0`。**V7 下午那条「先跑 trap 型对照臂再谈换设备」的收窄就此闭环——归因仍指向设备的事件生成侧，「换一台能制造事件的设备」恢复为「确定需要」。**
- **18:11:14** **新实测事实：`target-host trap` 形态在这台固件上能被下发并读回**（`Port 162 / Type trap / v3 / Privacy` 五项一致），填掉了「四轮实验只配过 inform、trap 从未真配」这个空白。所以 **§21.6.2 选 INFORM 的决定不变，但理由要补一句**：不是「trap 型收不到 vs inform 收得到」，而是**两者在这台都收不到，INFORM 至少带应答**。§21.6.5 步骤 6 的判据保持（端到端确认仍不可验证、仍不得写成 apply 的通过条件）。
- **18:11:14** **★ B 臂的判据比 A 臂弱，这条不许糊过去**：`display snmp-agent statistics` 整段原文里**没有任何「trap 已发送」的计数行**——`Trap-PDU accepted and processed` 与 `GetRequest/GetNext/Set` 同组，是**接收侧**计数（下午我把这格标成「方向不可判定」，本轮证实是接收侧，**在 trap 型实验里毫无解释力**）；且 `display snmp-agent inform` 的 per-target `Status:` 行**只在 inform 型目的地时出现**。于是 B 臂的负证据只剩 `current notification count 0` + 抓包 0 包 + 接收端 0 条，**「设备试过发但发不出去」这一类在 B 臂里无法被计数器证伪**。换设备复测时必须把这条判据补回来。
- **18:11:14** 撤销与残留判据：A、B 两臂各自撤销后**配置哈希逐字回到最初基线 `9df01350d3085ac3…`**、`target-host` 读回为空、**没有 `undo …` 残留行**（`trap` 型的撤销截断形态与 `inform` 相同，15:35 只读探针的预判被真机证实）；`GE0/0/2` 恢复 `up/up`；台架进程全部停止、`4162` 已释放。**设备侧零残留是由哈希逐字相等给的，不是由「我撤了」给的。**
- **18:11:14** **环境变化**：机器 17:20 重启过，虚拟机管理 IP 已是 `192.168.168.168`（不再是历次留档的 `192.127.32.20`）；用户改为在宿主机 `192.127.32.11` 做 **UDP/162 → 虚拟机:4162** 的 NAT 转发，故接收端绑 `0.0.0.0:4162`、设备目的地填 `192.127.32.11` 且**端口保持 VRP 缺省 162**（不赌 `udp-port` 这种没实测过的关键字）。**VM→宿主机→回本 VM 的发夹探测无应答（4.2 秒超时）**——这是 vmnat 的常见行为，**不能反推设备路径不通**，所以本轮把 `tcpdump udp port 4162` 提到主判据之一。**另：`enforce` 是 `disabled`，重启后不会自启**，本轮按 `scripts/netpulse.sh start` 起满五个 unit，采集重启后正常落地（`poll_switch` 7.3~13.2 秒逐台成功）。
- **18:11:14** **预检抓到的两件现场事实**（都影响能不能动这台）：① `GE0/0/2` 与 `GE0/0/3` 上 `display mac-address` **学到 0 条 MAC**、都不在 `Vlanif241` 成员里（按 token 整列相等判，不用子串），设备 `ping 192.127.32.11` 3/3 通；② **`GE0/0/3` 的 `authentication-profile hlnaca` 在 15:30→17:38 之间被别人删了**——逐行 diff 抓到，不是我造成的，但这台此刻有人在动，故用户选定只用 `GE0/0/2`。**教训：跨时段的 sha256 必须配逐行 diff，光看哈希会把别人的改动算成自己造成的。**
- **18:11:14** **本轮我自己踩的四个探针错**（按「先查探针」的规矩逐条记，它们都会重复发生）：① `phy_monitor` 第一版正则按「标签 数字」匹配，而 VRP 是**「数字 标签」**（`      0 Inform-PDU sent`）→ PDU 计数整块漏读，**差点把「没匹配到」读成「没发生」**；② A 臂每 16 秒才落一行样本，6 次插拔只记到 1 次翻转，**留档不足以支撑「事件确实发生了」**（B 臂改 2 秒才拿到 16 次翻转、10 个 down 样本）；③ `apply_target.py` 的撤销判据基准取错——拿「撤销那一刻的运行前值」比，而那一版正带着要撤掉的行，**于是永远报「有残留」**，A 臂那条警告是假警报；已加 `--baseline-sha` 与正确说明；④ **`pkill -f trap_rx.py` 把我自己那条命令也匹配上、连带打死执行它的 shell（exit 143）**——停进程必须先 `ps` 取显式 PID 再 `kill`。
- **18:13:26** **给「0 包」补了一条正向对照**（否则「工具坏了」与「没有包」在留档上长得一样，10-16 那轮是靠 161/162 对照做的，本轮同样做）：同一命令再抓一次，本机向 `127.0.0.1:4162` 发 5 个 UDP 包 → 对照 pcap **5 条全在**；而 `capture-A.pcap` / `capture-B.pcap` 各 24 字节（只有文件头）→ **确实没有包到达 4162**。`tcpdump -i any` 覆盖所有接口，NAT 转发进来的外部包（走 `ens33`）落在这同一个过滤器下，所以这条对照对被测路径是成立的。
- **18:11:14** **回写与自检**：V7 §15.10.1.4 追加傍晚的 A/B 两臂补记（含 B 臂判据退化与「INFORM 理由补一句」）、§15.10.1.3 的 engineID 订正框保持不变、§21.6.3 的 `trap` undo 规则补记由真机证实；`test/2026-11-05-trap-retest/NOTES.md` 全量留档；`PLAN.md` §10 标注写臂已跑完。`dedup_check.py` 退出码 **0**（3 个纯 insert 块、+80 行、**0 删除**）。**本轮没有写任何产品代码**：接收端、取样器、下发稿都在 `test/` 下，产品的 `trap_listener` / `config_push` 仍按 §9 的批次走（B1.5 的实测问题已有答案，不再阻塞 B3）。

### 2026-11-05 15:37:21 — ★ 复查「`.27` 不发 trap」的归因：六向排除里漏了一个没变过的变量（目的地址类型）；已回写 V7 三处

- **15:37:21** **起因是用户的反问**：「`.27` 真机测试时会不会是**没配置 trap 发送**而没数据？要不再测试一次」。**查一手留档后，「没配发送」这一条确实已在 2026-10-16 排除**：target-host 真下发并逐字段读回（`Port 162 / Type inform / v3 / Privacy`，V7 §15.10.1.2 ①）；特征开关不是没开——`display snmp-agent trap all` 里 `FMRuMngRuPortLinkDown/Up` 的 **Default 与 Current 两列都是 `on`**；**拔线口不切断接收链路**（默认路由出接口 `Vlanif241`，`test/2026-10-17-p0-plan/step0-readonly-20261016-135205.json` 记 `route_risk = false`）；抓包工具由 161/162 对照自证。
- **15:37:21** **★ 但有一个变量四轮实验从头到尾没变过：目的地址的类型。** `test/2026-10-17-p0-plan/apply_target_host.py:64` 把命令写死成 `snmp-agent target-host **inform**`，而 `target-host **trap**` 形态在 10-14 只打过 `?` 看子关键字（`test/2026-10-14-trap-readonly/step1_results.json:50`），**一次都没真配过**。若这台固件的链路事件只往 `trap` 型地址发，10-16 的所有读数照样成立，**但归因要从「不生成事件」改成「生成了，但没往这个类型的地址发」**——而 §21.6.2 选 INFORM 的核心理由正是「有应答、丢包可发现」，它不收链路事件时这个优点归零。**这条改变下一步该动什么**（原「换设备确定需要」收窄为「先跑 trap 型对照臂」），**但不改变判据**：端到端确认仍不可验证、仍不得写成 apply 的通过条件。
- **15:37:21** **已执行只读臂 + 命令形态探针**（`test/2026-11-05-trap-retest/`，`readonly_probe.py` / `readonly_usm.py`，用户选「先跑只读臂」）。**全程零写入**：8 条探针全部是「还缺必填值」或「**撤销一个故意不存在的对象**」（IP 用 TEST-NET-1 的 `192.0.2.1`，「找不到对象 = 本来就没有」）——**这是在不写配置的前提下唯一能问出语法裁决的路**；收尾 `running config` sha256 与起点逐字节一致。**问出来的三条**：① `target-host trap address udp-domain <IP>` 之后 **`params` 必填**（与 `inform` 同）；② `undo … trap … params securityname u1` → **`The specified target host does not exist.`**（语法被接受），带 `v3` / `v3 privacy` → **`Too many parameters`**，即 **`inform` 的 undo 截断规则对 `trap` 同样成立**；③ 反向对照 `boguskeyword` → `Unrecognized`，证明 `Incomplete` / `Too many` / `Unrecognized` / `does not exist` 四类读数彼此分得开（守卫另有反向用例：真实写入形态必须被白名单拦下，脚本自检不放行就退出非 0）。
- **15:37:21** **★ 两条预期外的现场变化（都已回写 V7）**：① **`.27` 的 engineID 变了**——`display snmp-agent local-engineid` 与 `display snmp-agent usm-user` 里 `u1` 绑定值现在都是 **`8000DDED033CC786DE2240`**，而 V7 §15.10.1.3 记的是 `8000DDED033CC786D87450`；且 running config 里有一条**显式的** `snmp-agent local-engineid …` 行（说明它**可被配置固定，不是只读派生值**）。**后果**：§21.6.2「设备重建后 engineID 会变」由推测变现成实例，`switches.snmp_engine_id` 与刷新路径不是理论需求；`backend/tests/test_trap_usm.py:31` 把旧值注释成「这是真机值」**现已过期**（常量作夹具仍可用，判据是「两条本地化密钥不同」，与具体值无关）。② **10-16 记录的基线哈希 `3963c554…` 不再作数**，本轮新基线是 `310fe78f…`（235 行）——**后续任何写实验必须用本轮新取的基线做前后比对**。
- **15:37:21** **顺带查出一条计数口径问题**：V7 §15.10.1.4 的「四层证据」表把 `Trap-PDU accepted = 0` 当作「设备没生成 trap」的证据，但本轮取到整段 `display snmp-agent statistics` 原文后**该格方向无法从输出本身判定**——同段 `GetResponse-PDU accepted and processed = 221991` 明显是**发出**的计数也写作 `accepted`，可见这段按 PDU 类型混合计数、不严格分收发。**承重的是另外三条**：`Inform-PDU sent = 0`（方向无歧义）、`current notification count 0`（设备自己的待发队列）、162 抓 0 包 / 161 抓 1240 包。**今后那一格不许单独当作「设备没生成」的证据**（AGENTS「计数口径本身对吗」的又一次落地）。
- **15:37:21** **回写与自检**：V7 §15.10.1.3（engineID 现值订正框）、§15.10.1.4（目的地类型限定框 + 那一格口径 + 新基线）、§21.6.3（`trap` 的 undo 截断规则补记）；`dedup_check.py` 退出码 **0**（3 个纯 insert 块、+49 行、**0 删除**）。`test/2026-11-05-trap-plan/PLAN.md` 新增 §10 并把 **B1.5（写臂 A/B）排到 B3 之前**——按错路线写完骨架，返工的是整个下发骨架。
- **15:37:21** **仍未做、需授权**：`trap` 型地址**收不收得到链路事件**只能靠真配一次 + 真插拔判定。B 臂的正向命令形态本轮**问不出来**（「版本与级别是否必需」在零写入前提下不可判定），首次下发要按「先给全、读回为空再逐步减」试，每条之后立即读回。**这一步是写设备操作且需要人到现场配合拔线，未获授权前不发。**本轮没有连过第二次设备写视图、没发 `save`、没发 `snmp-agent trap enable`。

### 2026-11-05 14:55:46 — 制定「trap 接收 + 配置下发」计划 `test/2026-11-05-trap-plan/`（纯计划；未改代码、未连设备、未下发命令、未回写 V7）

- **14:55:46** 用户提出两件事：新增 SNMP trap 消息接收模块；做一个「对选中交换机下发配置」的功能，第一台用 `.27`（`switches.id=3172`）验证，第一波只下发「设置 trap 接收服务器」。**先读 CHANGELOG 与 git 记录摸清现状**，再出计划——不落码。
- **14:55:46** **需求与既有规格的关系要说清：这两件事 V7 里都已定稿**，本轮是落地不是新设计——接收侧归 §3.2（V7:1149）/ §3.3（1158，防自激环第 5 条 1165）/ §4.2（1197）/ §21.6.2（6559），下发侧归 §21.6（6549–6897，含 §21.6.4 端点、§21.6.5 八步、§21.6.6 防自激环、§21.6.7 与准入的边界）。**产品侧实现为零**（V7:5812 自证：`NotificationReceiver`、`target-host` 命令序列、apply 流程全都没有），可复用的只有 `test/` 里的一次性 PoC、`backend/tests/test_trap_usm.py`（双注册判据）与 `inform_engine.py` 那 6 行纯函数。
- **14:55:46** **★ 本轮计划的核心限制来自一条既有实测，不是新发现**：`.27` 已被 §15.10.1.4（V7:5973）用四层设备侧证据 + 抓包钉死——**6 次真实物理插拔、162 抓 0 个包而 161 抓 1240 个包、`Inform-PDU sent=0`、`current notification count 0`**，接收端/路由/USM/版本联动/特征关联/事件有效性六向全排除，卡点在**设备的事件生成侧**，V7 结论是「换一台能制造事件的设备**确定需要**」。所以计划把验收**拆成两层且不许合并**：下发侧（读回三项一致 + 干净撤销 + sha256 回基线）与接收侧（本地回环发一条真实 v3 INFORM）可验；**端到端「设备主动发通知」在 `.27` 上不可验**，按 §21.6.5 步骤 6 的既有规定，**不把「链路已通」写成 apply 的通过条件**。
- **14:55:46** 四项拍板（用户选定，均取推荐值）：① 下发形态 = **先窄后通用**，同一套票据骨架、指令包可插拔，第一波只注册 `trap-target`，命令白名单写死在代码、界面不给自由输入；② 验证 = 只验下发侧 + 回环验接收；③ **确认把「Trap destination 下发」从三期提前**（撤销 AGENTS/V7 §21.6.1「一期不做 Trap」这条边界的理由在此留档：用户需要该能力先具备，故**按开关关着落地**——`TRAP_LISTENER_ENABLED` 代码缺省关、listener 不进 `SERVICES` 数组、`ops:trap-target` scope 默认不发放）；④ trap 收到后**只记录 + 计数，不驱动采集**（不触发 `poll_switch`、不改 due、不进判定、不加 `miss_rounds`）。
- **14:55:46** **查到三处 V7 内部矛盾，登记为开工前必须澄清项（本轮未改 V7）**：① V7:6686 仍写「语法未验完前 §21.6 的 apply **一律 `refused`**」，而 V7:6696 已写「INFORM 完整语法 2026-10-14 在 `.27` 真机下发并读回验证」——**前者是被推翻未删的旧句**，只剩 `agent-engine` 那半句仍属未验；② V7:6692 写「`snmp_engine_id` 为空拒绝 apply 并报错」，与 §21.6.5 步骤 3（V7:6815-6819）「走 INFORM 时该列为空**不构成 refused**」**直接冲突**，后者才是 2026-10-16 的更正；③「算法取值必须落在 §7.6.9 的交集里」在 V7:6690 与 V7:6694 **近乎逐字出现两遍**。**不澄清就开工等于实现一个自相矛盾的规格**，故列为计划批次 B1 的第一项。
- **14:55:46** 现状复核记录（只读）：五个 unit 于 14:22:15 全部 `active`；`ENFORCE_MODE=off` / `SNMP_COLLECT_ENABLED=1` / `P=150`；**本机 UDP/162 空闲**（`ss -ultn`）；`switches.snmp_engine_id` 在 `models.py` **无对应字段**、`sql/dm8/007_snmp_engine_id.sql` **未在开发库执行**（`test/2026-10-17-port-ge09/NOTES.md:62`），而 `test_dm.py:2263-2267` 钉着「007 不许加回填 `UPDATE`」；`auth.py:61-68` 只有 `ops:trunk-vlan`，**没有 `ops:trap-target`**；`celery_app.py:38-56` 只有 collect/enforce/maintenance 三条路由，**`ops` 队列与 `netpulse-ops-worker` 需新增**；仓库里**从来没有常驻 asyncio 进程**（`main.py:63-71` 只 `uvicorn.run`），listener 属新增的第一类进程形态，绑定 162 走 unit 的 `AmbientCapabilities=CAP_NET_BIND_SERVICE`（**与 ICMP 那条「禁止给 Python 解释器 `setcap`」不是同一件事，已在计划里写明防混淆**）。

- **15:07:25** **对这份计划本身做了一次独立复核**（对照 AGENTS must 清单、V7 原文、被引文件的行号），结果三类问题：**未踩不可回退约束**（拍板 4 比 V7 §4.2:1201「端口 up ⇒ 触发一次该设备的 MAC 表采集」更严，方向安全）；**3 处引用错位**已改——V7:6698→**6682**（「改坏即断采集」那句的位置）、重复段落 6690/6694→**6688/6690** 且「哪一遍带 `.27` 实测」原本写反、`services.py:615-626`→**`1415` 的 `_probe_credentials`**（615 是批量登记路径的 `_switch_probe_credentials`，不是 `enforce_service.connect` 用的那个）。
- **15:13:10** **复核又抓出 5 项我漏写的门禁，已补进 PLAN**：① `audit_logs` 全文零提及——而 §21.2 六条（V7:6483）明写计划与结果要进 `audit_logs.detail`，`action` 沿用下划线形态 `trap_target_dry_run` / `trap_target_apply`（仓库里另有 `block.release` 这种点号风格，**本期不混用**）；② ops 任务自身的 `task_runs` 记账（初版只给 `trap_ingest` 记了行）；③ **自激环判据只能取 Redis 那层锁名单**——listener 是第三个进程，看不见 `MemoryHostLock`，Redis 失联时**本期 fail-open（只多几条记录）、接采集那一轮必须改 fail-close**；④ **ops 与 `ENFORCE_MODE` 的关系必须表态**：`ENFORCE_MODE` 只管阻断、不 gate ops，配置下发另立 `CONFIG_PUSH_ENABLED`（代码缺省关），**绑在一起的后果是「设了 trap 接收服务器」等于「阻断进了 dry_run/apply」**；⑤ 「续租失败即停写」要在正文显式复述，不许靠「八步逐条实现」那句话间接带过。**另查出第 ② 处矛盾的旧句有两个落点**（除 V7:6692 外，V7:4495 §7.6.9.7 同款），只删一处会留下另一处继续矛盾——验收判据改成 `grep '拒绝 apply 并报错'` 在 V7 里归零。§3.3 四条抑制在拍板 4 下**第 3、4 条连作用对象都没有**，形态定为「判据存在且被单测覆盖、生产调用点为空」，并**列入回写清单（§3.3 与 §4.2:1201 要按收窄后的口径改写）**。

### 2026-11-05 11:45:00 — 时区统一 T1–T7（写侧 / 读侧 / DDL / 入站 / 日志）

**依据**：`NetPulse 时区统一整改方案 2026-11-05.md`（复核后版本，含 R-1~R-6）。
一句话：**读侧本来就对，缝在写侧的 `models._now()` 与日志层**。实测同一条 `switches`
记录 `last_collect_time=01:17`（代码写 UTC）而 `updated_at=09:17`（库默认值 CST），差 8 小时。

1. **T1 写侧（`models.py`）**：删掉 `_now()` / `func.now()`，8 列改
   `default=utcnow, onupdate=utcnow`——**函数对象，不带括号**。带括号是类定义期求值一次的
   常量（对照实验：INSERT / UPDATE 相隔 1.1 秒同一时间戳），照抄会造出「全表时间冻结在
   进程启动时刻」，比原 bug 更糟。删 `server_default` 而不是只改 `_now()`：两者并存时
   SQLAlchemy 优先用 Python `default`，看起来生效了、库里仍留着 CST 默认值等下一个漏赋值路径。
2. **T2 读侧（`db.iso()`）**：9 处缺 `Z` 修复（3 处 `isoformat()` + 6 处裸 datetime），
   7 个本地 helper + 5 处 inline `strftime` 全部收口到 `db.iso`。其中
   `task_runs.started_at` 是**可见错误**：`app.js` 的「多久以前」用 `Date.parse` 按本地解析
   UTC 值，多报 8 小时。归一化是故意的——aware 输入先转 UTC 再丢 tzinfo，否则 `+08:00`
   的墙上钟会被直接加 `Z`（同样错 8 小时，V7 §647 的 `duration_sec` 事故同源）。
   **T1 与 T2 必须同批**：`topology_node_layout.updated_at` 原本靠「存 CST + 不带 Z」两个
   错误互相抵消才显示正确，只修任一端立刻 −8h。
3. **T3a DDL**：`001/003/016/017` 共 30 处 `DEFAULT CURRENT_TIMESTAMP` 改为
   `DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')`；新增 `019_utc_defaults.sql`（23 条
   `ALTER`，**已在开发库执行完毕**）与 `020_utc_defaults_partition.sql`（4 条，**已于 11-05 14:10
   维护窗口执行完毕**）。
   **方案写的「2 个分区列」是错的，实际 4 个**——`AUDIT_LOGS` / `API_IDEMPOTENCY` 也是
   按月分区表。实测 `ALTER ... MODIFY ... DEFAULT` **只改元数据**（影子表 2 千 / 2 万行都
   ≈50ms），但**要排他锁**：生产上 `device_ledger` 等了 3~5 秒、`switches` 撞到 `-6407 锁超时`。
4. **T5 入站时间**：`httpapi.parse_moment` / `time_window` 把两端归一成 aware UTC。
   原来的洞不是「窗口偏 8 小时」（`series()` 的 `_naive()` 本来就按 UTC 解释，符合 V7），
   而是**混用形式直接 500**：`?from_at=2026-11-05T09:00&to=2026-11-05T17:00Z` 一个 naive
   一个 aware，`end <= start` 抛 `TypeError`。**默认值也要归一**：`clock()` 给的是 naive，
   只归一入参时「不给 from_at、只给带 Z 的 to」照样炸。
5. **T6 日志**：新增 `netpulse/logsetup.py`。`install_utc_time()` 改
   `logging.Formatter` 的 3 个类属性（`converter` / `default_time_format` /
   `default_msec_format`）——**不换 formatter**：celery 的 `ColorFormatter`、uvicorn 的
   `DefaultFormatter`/`AccessFormatter` 各自覆盖 `format`/`formatMessage` 填
   `%(levelprefix)s` / `%(request_line)s`，换掉就丢字段；三者都**不覆盖 `formatTime`**，
   所以类属性全覆盖。**不许连 celery 的 `setup_logging` 信号**（有接收者它会跳过整套配置）。
   uvicorn 的 fmt 原本**不含 `%(asctime)s`**，所以补前缀——只覆盖 `formatTime` 是空转。
   `configure_root()` 修 TZ-06：原来 `root.handlers=[]` + `lastResort` 只接 WARNING+，
   api 进程里 `netpulse.*` 的 **INFO 一条都不出**。
   `scripts/netpulse.sh logs` 加 `--utc -o short-iso-precise`：journald 行首是本地时间，
   不加就会出现「行首 11:58 / 正文 03:58Z」同一行两个时区。
6. **T4 回填**：`test/2026-11-05-timezone/`（preflight / backfill / rollback / measure_alter /
   verify_utc）。**已执行**——2026-11-05 14:10 维护窗口完成，现场记录见
   `test/2026-11-05-timezone/NOTES.md`。脚本自己踩过一个坑：
   `recent_writes()` 第一版把 `since` 写成「现在」，计数恒为 0，而 0 会被读成「安静窗口」。

**测试**：新增 `tests/test_utc_timestamps.py`（15 条）与 `tests/test_logging_utc.py`（10 条）。
**刻意不写「插一行断言 `updated_at` 等于 UTC」**：sqlite 的 `CURRENT_TIMESTAMP` 本来就是
UTC（实测 01:47 vs 本机 09:47），那种用例改前改后都绿。断言全部指向机制
（`callable(default.arg)`、源码无 `func.now()`、`%Y-%m-%dT%H:%M:%SZ` 只在 `db.py`）。
全量回归 993 条 OK（14 SKIP 为 dm_batch_guard 既有口径）。

**复核时改掉的两处方案错误**：① 方案 §4.4 把 `port_panel_service._config_facts` 的 `at`
列为「裸 datetime 直出」是误报——它由外层 `_iso(facts["at"])` 序列化，提前序列化反而
在回归里炸出 `AttributeError: 'str' object has no attribute 'tzinfo'`（7 条用例）；
② 方案 §5 #4 的期望值写错：`+08:00` 的 `2026-01-01T00:00` 转 UTC 是
`2025-12-31T16:00:00Z`，不是原钟点。

### 2026-11-05 08:40:00 — 审计整改 B4 前端（M-01/M-01b/M-02/M-03/M-04/M-05/M-08/L-03/L-04/B0-5）

**依据**：整改方案 §7（B4 前端批次，可与 B2/B3 并行）。改动全部在
`frontend/static/app.js` / `index.html` 与 `httpapi.py` 一处 400 化，**不引构建、不引依赖**。

1. **M-01 批量登记 catch 崩溃**：`i` 声明在 `for` 里，中途失败时 catch 读 `i`
   直接 `ReferenceError`——既看不到已完成段数，`error.value` 还被盖掉。改用
   循环外的 `done` 计数（`done = i + 1`）。
2. **M-01b 批量探测 catch 拼串**：`"已完成 " + probeBatchBatchCount` 把 computed ref
   拼成 `[object Object]`，且它是「计划总批数」不是「已完成批数」。同样改 `done`；
   `probeBatchBatchCount` 本体保留（确认框提示仍用它）。
3. **M-02 异步竞态**：五处读路径补「记发起时 key、回包不一致即丢弃」的守卫
   （`openStatusDetail` / `loadStatusSeries` / `openPortPanel` / `loadPorts` /
   `loadTopology`），判据抄 `loadPortsPanel` 的现成模式：状态详情按 **id** 比对
   （成功后 `statusDetail.value` 换成 detail 对象，row 引用比对会失效），
   时间线同时比对粒度，拓扑比对 root+hops 且过期回包**不碰 loading**
   （否则会把新请求的 loading 提前关掉）。
4. **M-03 时间列印 UTC**：`eventText()` 的 `slice(0,19)` 印的是 UTC 字面量，
   比本地钟点早 8 小时。改走 `fmtTime`（本地时区）；`index.html` 的
   `created_at`（备份/告警/审计/阻断记录四张表）、`last_seen`、`released_at`
   共 6 处直印列同步改模板渲染，全文不再有 `prop="created_at" label="时间"`。
5. **M-04 阻断记录静默截断**：后端先按 `released` 过滤全库再 `limit=200`
   （**未改后端**），筛选结果超 200 条时表头计数会被读成总数。加
   `blockTruncated`（取回条数 ≥ 200 才置位）+ `el-alert`，形态抄白名单页
   `whiteTruncated`。
6. **M-05 写操作互斥**：新增 `withBusy(fn)`（busy 已置位即忽略，**异常统一落
   `error.value`**，包进来的函数体不再自带 catch）；`addWhite` / `saveWhiteEdit` /
   `flagFalsePositive` 包进去，`releaseBlock` 补确认框后的重入守卫；
   四个按钮（加入/保存/解除/标误判）补 `:loading="busy"`。
7. **M-08 401 不跳登录**：导出与版面上传走裸 `fetch`，会话过期只报
   「导出失败（401）」。抽 `authFetch()` 统一带 token + 401 走 `logout()`。
8. **L-03 `port_ifindex` 500 → 400**：`httpapi.add_port` 的 `int(body.get(...))`
   包 `try/except (TypeError, ValueError)`；**前端 `addPort` / `portForm` 死代码
   整体删除**（模板零引用，它正是把 `port_ifindex: NaN` 发出去的唯一入口）。
9. **L-04 revokeObjectURL 断流**：`click()` 后立刻 revoke 在 Firefox 里会把
   下载断成 0 字节。改 `setTimeout(..., 30000)`。
10. **B0-5 版面上传早拒**：`importTopologyFile` 补 `file.size > 10MB` 前端
    早检查（与后端 `MAX_LAYOUT_BODY_BYTES` 同值）。

**测试**：新增 `test_frontend_b4.py` 18 条（源码文本断言，与 `test_rules.py`
前端常量断言同惯例），钉住 done 计数、fmtTime 接线、截断提示、withBusy
包装、authFetch、延迟 revoke、死代码不回流。`node --check` 通过。
**方案 §695「源码文本断言改行为断言」仍留 B6**，本批先沿用仓库既有惯例。

### 2026-11-05 08:15:00 — 审计整改 B3 排程与阻断

**依据**：整改方案 §6（H-01 / H-02 / H-03 / H-14 / H-15）。

1. **B3-1 due 对账补种（H-01）**：`collect_shell.reconcile_due()` 按**在册设备**
   对账——`collect_targets` 全集减 `due_members()`（按 Redis 原样解码，避免
   `b'2822'` 字面量坑），缺的用 `ZADD NX` 补种（`jitter=False`，恢复台立即到期）。
   `collect_dispatch` 里用 Redis `SET NX EX 60` 节流：**只有抢到的那一跳才开数据库**。
   修复「停采恢复 / 新登记 / 重新激活 / vendor 修正后分母有它、due 没它，永远不再被采」。
2. **B3-2 落库幂等单调化（H-02）**：`claim()` 的 token 改「毫秒时间戳前缀 +
   12 位随机」共 26 字符（`last_poll_token VARCHAR(64)` 放得下，`_FINISH_LUA` /
   `_ABORT_LUA` 的 `token|` 前缀比对不受影响）；`persist_switch` 的栅栏从
   `!= token` 改 **`< token`**（`or_(is_(None), <)`），拦住「A 慢任务被 reap →
   B 新 token → A 后到」的跨 token 双结算。
3. **B3-3 `PortState` 补 `admin_status`（H-03）**：`PortState` 加 `admin_status` /
   `access_vlan` 字段，`poll_switch` 两处构造与 `collect_store.load_ports` 回读
   全部带上。修复「`block_effect` 恒 True：端口被手工 `undo shutdown` 后系统
   永久不知情，`block_drift` 发现能力失效」。
4. **B3-4 flap 窗口与 commit 同生死（H-14）**：`remember_sightings` 从
   `poll_switch` 落库**前**移到 `celery_app.poll_switch_task` 的 `session.commit()`
   **之后**；待写清单挂在 `CollectRuntime.pending_sightings` 等运行时字段上
   （异常中途抛出时返回值路径走不到调用方）。`-6403` / `LedgerRace` 回滚后
   不再留下「台账行没了、窗口还在」的脏窗口。
5. **B3-5 心跳只由派发器写（H-15）**：与 B1-2 同批原子完成——`_FINISH_LUA`
   删掉 `SET HEARTBEAT_KEY`（worker 续心跳会把停摆判成未停摆），
   `HEARTBEAT_TTL_SEC` 30 → 300（TTL 远大于停摆判据窗口，派发器死后留出
   `age` 持续增长的可观测区间；`status_service` 的 30 秒判据**保持不变**，
   `age is None → stalled=None`「不知道」是有意设计也不变）。
6. **B1-3（H-16）可见性补全**：`collect_dispatch` 的补种异常不再只有
   `log.exception`——`SEED_FAIL_KEY` 计数（1 小时窗口），`Scheduler.state()`
   暴露 `seed_fail_count`，`status_service` 的 `schedule` 块带上；成功补种清零。

**测试**：新增 `test_due_reconcile.py`、`test_port_state_wiring.py`、
`test_poll_token_fence.py`、`test_flap_window_wiring.py`（真 SQLite 端到端）。
**全量回归 `Ran 968 tests`，0 FAIL**（14 条 SKIP 为 `dm_batch_guard` 既有口径）。

**规格回写（本批 + B0/B1/B2）**：V7 §4.5（B1-1 逐设备路径不结算）、
§4.3.8（B1-2 催采按台消费 + B3-5 心跳）、§8.1（B2-1 nonce 已实现更正）、
§8.7（B0-2 删默认账号 + B2-2 会话撤销 + 接口表加 `DELETE /api/v1/session`）。
`dedup_check.py`：6 项里 5 项 PASS；「与 HEAD 差异块 ≤ 8」为 34 块——其中约
29 块是**本会话开始前就存在的未提交 V7 改动**（syslog / SolarWinds 补核等，
见 2026-11-04 各条目），本次新增 5 块，该项超限非本批造成。

**全程 `ENFORCE_MODE=off`，未连设备、未下发任何配置。**

### 2026-11-05 08:03:32 — 审计整改 B2 身份与边界

**依据**：整改方案 §5（H-09 / H-08 / H-07 / S-05b / H-11）。

1. **B2-1 `RedisNonce` 接线**：`main.py::build()` 从 `MemoryNonce()` 改为
   `RedisNonce(redis_client(), ttl_sec=600)`，落实 V7 **§8.1**「同一 `client_id` 的
   nonce 在 Redis 里保留 10 分钟」。**不**加「Redis 挂了回退 MemoryNonce」——
   那会重新打开重放窗口；`httpapi` 的 `StoreDown` 处理器转 503。
2. **B2-2 会话可撤销 + jti**：`auth.py` 的 token 从 4 段改为
   `s1.<user>.<exp>.<jti>.<sig>`，`jti` 纳入 HMAC；新增 `session_parts()` /
   `revoke_session()`，`read_session()` **保持原签名**（70 条老路由逐条调它，
   不能靠改签名接线）。黑名单 `netpulse:session:revoked:{jti}` 的 TTL 取
   `exp - now`；**查黑名单失败 fail-closed**（拒绝会话），否则让 Redis 不可用
   就能绕过撤销。新增 `DELETE /api/v1/session`（撤销 + 审计），前端 `logout()`
   改为 async，**用裸 `fetch` 而不是 `api()`**——后者 401 分支会回调 `logout()`，
   会话过期时会无限递归；请求失败仍清本地。
   **★ 部署影响**：旧 4 段 token 一律失效，需维护窗口重启 api 并通知全员重新登录。
3. **B2-3 SSRF 目标校验**：新增 `iprange.validate_managed_ip()`（拒绝
   loopback / link-local / multicast / reserved / unspecified，可选
   `NETPULSE_MANAGED_CIDRS` 白名单，未配置时保持现状）；`create_switch` 与
   `expand_ip_range` 展开后的**每个**地址都过同一判据。`alert_channels` 独立实现
   `_check_webhook_target()`：默认拒绝 loopback / 链路本地（含 169.254.169.254）/
   私网 / 保留段，现场内网告警平台用 `NETPULSE_WEBHOOK_ALLOW_CIDRS` 显式放行。
   **两条判据刻意不复用**：交换机全是内网地址，禁私网等于关掉整个产品。
4. **B2-4 enforce worker 侧模式复核**：`enforce_round_task` 开头判
   `enforce_service.mode() != "apply"` 即返回 `enforce_mode_not_apply`，
   连库/连设备之前就挡住。这是**补齐信任边界**（伪造队列消息不经过调用方门控），
   不是修「绕过 `off`」——调用方 `collect_worker.py:1057` 本来就有门控。
5. **B2-5 新端点统一鉴权**：新增 `netpulse/httpapi_protected.py`
   （`APIRouter(dependencies=[Depends(require_session)])`，从 `app.state` 取
   engine/主密钥/时钟，不复制闭包），`create_app` 在静态挂载之前 `include_router`。
   **不改现有 70 条老路由**。`test_asgi_smoke.py` 写入 58 条路径基线做 ratchet：
   基线之外新增 `/api/v1/` 路由若没有 `dependencies` 即测试红。

**方案偏差与实施判断**：
- 方案 B2-3 写「webhook 禁止私网」但未给现场内网告警平台的迁移路径；实际加了
  `NETPULSE_WEBHOOK_ALLOW_CIDRS` 显式白名单，**默认拒绝、可运维放行**。
  **残余风险**：域名型 webhook 不做静态解析（DNS rebinding），需出网防火墙/代理白名单兜底。
- 方案 §12 要求「V7 §8.1 删去『Token 的轮换与撤销还没有接口』」——**不能照删**：
  那句说的是**外部 `api_tokens`**，本批做的是**人机会话**；外部 Token 轮换仍属缺口。
  回写时改成「人机会话撤销已实现；外部 Token 轮换/撤销仍未做」，避免把缺口写成已实现。
- `logout` 审计整体包在 `try` 里（含 `Session(engine)` 构造）：撤销成功后审计失败
  不能把响应变成 500，否则调用方会以为撤销没生效而反复重试。

**测试**：新增 `test_session_revocation.py`（9 条）、`test_ssrf_guards.py`（8 条）、
`test_enforce_mode_guard.py`（2 条）、`test_protected_router.py`（3 条），
并给 `test_asgi_smoke.py` 补 ratchet 与 logout 接线断言。
**全量回归 `Ran 935 tests`，0 FAIL**（14 条 SKIP 仍是 `dm_batch_guard` 的既有口径）。

**全程 `ENFORCE_MODE=off`，未连设备、未下发任何配置。**

### 2026-11-05 07:52:27 — 审计整改 B1 判定正确性（★ 切 `apply` 前必做批次）

**依据**：整改方案 §4；S-02（严重）、S-01（高，复核下调）、H-16（复核新增），
并把 B3-5 的 Lua 部分按方案 §2 的排期例外**原子并入本批**。

1. **B1-1 S-02 取数失败不结算**：`collect_worker.py::poll_switch` 把
   「结算 → 落库 → flap 窗口 → 决策计划」整段收进 `if terminal == "success"`；
   失败时保留 `_write_status` / 过期事件 / `task_runs` / 阶段计时，
   **台账一行不动**。原来异常被吞后 `sightings=[]` 仍走 `assemble_round` →
   `settle_switch` 对本台全部台账行 `miss_rounds+1`，设备连续超时会把在线终端写成 `offline`。
   新增 `backend/tests/test_poll_switch_failure.py`（5 条，真实 sqlite 台账行断言数值不变，
   含「成功路径仍进结算」反向用例）。
2. **B1-2 S-01 催采按台消费**：新增 `URGE_SEEN_KEY`（SET）。`request_urge` 改为
   `_REQUEST_URGE_LUA`（`SET NX EX` 成功才 `DEL` seen）；`_CLAIM_LUA` 加
   `SISMEMBER` 判据；`_FINISH_LUA` 在 `SADD` 后才把 due 写成 now，seen 的过期
   用 `TTL URGE_KEY` 动态取（不用写死的 `HEARTBEAT_TTL_SEC`，`P>150` 时不会提前失效）。
   **不能用简单 `GETDEL`**：`URGE_KEY` 是全局单键，第一台删掉会让其余 76 台收不到催采。
   `request_urge` 增加可选 `now` 参数供假时钟测试注入（生产调用方不传，行为不变）。
3. **B3-5 心跳只由派发器写（并入 B1-2）**：`_FINISH_LUA` 删掉 `SET HEARTBEAT_KEY`，
   `HEARTBEAT_TTL_SEC` 从 30 调到 **300**（`status_service` 的 `age > 3*watchdog` 判据不变）。
   原来 worker 的 `finish` 会用 finish 时刻的 `now` 续写心跳，派发器已死时把 `age` 重置为 0，
   既让 `dispatcher_heartbeat_stale` 不可达、又主动掩盖停摆。
4. **B1-3 H-16 补种失败可见**：`celery_app.collect_dispatch` 的补种异常除
   `log.exception` 外，写 Redis `netpulse:collect:seed_fail` 计数（1 小时 TTL，补种成功即清零）；
   `Scheduler.state()` 暴露 `seed_fail_count`；`status_service._schedule_state()` 在
   连续 ≥3 跳且 `due_total==0` 时给 `stalled=True / reason="seed_failed"`，
   **不复用** `age is None` 的「不知道」语义。新增 `test_seed_failure_visibility.py`（5 条，
   覆盖「派发器写计数 → 状态接口报停摆」全链）。
5. **B1-4 接线可验证性**：`test_endpoint_names.py`（`dis` 扫端点闭包 `LOAD_GLOBAL`，
   含「拿掉 `probe_switch_status` 必须报出来」的反向用例）、`test_asgi_smoke.py`
   （零依赖 ASGI 直调，逐个打全部 `/api/v1/` 注册点断言无 500）、
   `asgi_support.py`（共用 ASGI 助手，不引 httpx）。这些文件由
   `scripts/run-regression.sh` 的 `unittest discover` 自动纳入。

**★ 真实 Redis 验证**：FakeRedis 是 Python 模拟，测不到 Lua 语法。用生产 Redis 容器的
**独立 DB 15**（键名同、库不同，不碰 DB 0 的排程）跑 `_CLAIM_LUA` / `_FINISH_LUA` /
`_REQUEST_URGE_LUA` 全流程：3 台各消费一次、第二次 `urged=False`、`HEARTBEAT_KEY`
不被 `finish` 写且心跳 TTL=300、seen TTL=300 与 URGE 同寿命、重复点击 coalesced、
新一轮重置 seen 后 3 台再次全部收到催采——**全部通过**，脚本在 `/tmp`（临时产物，不入库）。

**回归**：`scripts/run-regression.sh be` → `Ran 911 tests`，**0 FAIL**；
14 条 SKIP 是 `dm_batch_guard` 因「周期采集正在写同一个库」整批跳过（既有三态口径，
不是本批引入；需要真跑时按脚本提示先停 beat/worker 或用隔离库）。

**待运维动作**：B0-3 的 `docker-compose.redis.yml` 改了绑定但**尚未重建容器**
——实测 `netpulse-redis-1` 当前仍是 `0.0.0.0:6379->6379/tcp`，需在维护窗口
`docker compose up -d` 才生效（会短暂中断采集，未擅自执行）。

**全程 `ENFORCE_MODE=off` 不变，未连设备、未下发任何配置。**

### 2026-11-05 07:34:41 — 审计整改 B0 配置止血（安全基线，不改采集逻辑）

**起因**：按 `NetPulse 审计整改方案 2026-11-05.md` 批次实施，依据为复核修订后的
`NetPulse 代码审计与技术评估报告 2026-11-04.md`（S-03/S-04/S-05a/H-11/H-12）。

**改动**：

1. **B0-1 密钥文件权限**：`main.py::load_master()` 改用 `os.open(..., 0o600)` 并在文件已存在时补 `chmod`，
   避免重建密钥时又落成 0664；实测把 `backend/.runtime/master.key`、`dm8/.env`、
   `dm8/netpulse.pwd`、`dm8/dm.key` 从 664/766 收紧为 **600**（`dm.key` 属主 UID 1001，
   经 `sudo -n chmod` 完成）。部署模板与 `install_hint()` 的 `cp` 改为 `install -m 600 -o root -g root`。
2. **B0-2 删除默认账号**：`sql/dm8/001_schema.sql` 移除写死 `admin/admin` 哈希的 `INSERT`。
   新增 `scripts/netpulse.sh init-admin`，`ensure_user.py` 在没给 `NETPULSE_ADMIN_PASSWORD` 时
   用 `secrets.token_urlsafe(18)` 生成口令**只打印一次、不落盘、不写 `/etc/netpulse.env`**。
   **注意**：旧哈希仍在 Git 历史里，删 SQL 不等于改密——**已初始化的库必须另行走
   `PUT /api/v1/session/password` 或由 DBA 更新 `users.password_hash`**；禁止 `DELETE FROM users`（丢审计关联）。
3. **B0-3 Redis 暴露面**：`docker-compose.redis.yml` 端口从 `"6379:6379"` 改为
   `"127.0.0.1:6379:6379"`。**按方案刻意不启用 `requirepass`**：它会一次性牵动
   `CELERY_BROKER_URL`、`NETPULSE_REDIS_URL` 与 5 个 unit，只改一半会造成「三个服务全 active、采集零轮次」。
4. **B0-5 文档端点 / 安全头 / 请求体限长**：`FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`
   （`app.openapi()` 仍可调用，契约测试不受影响）；把原来只注册在 `if static_dir` 分支里的
   `_static_cache_policy` 上移为 `create_app` 顶层 `_security_policy`，统一发
   `X-Frame-Options` / `X-Content-Type-Options` / `Referrer-Policy` / CSP，并按路径限制
   `Content-Length`（通用 1MB，`/api/v1/topology/layout` 10MB；413 早返回也带头）。
5. **B0-6 登录限速与审计**：新增 `login_fail_key` / `check_login_throttle` /
   `note_login_failure` / `clear_login_failures` / `audit_login`（同一 IP+用户名 5 次/5 分钟，
   键名经 SHA-256 哈希，**不读 `X-Forwarded-For`** 以免伪造绕过）；登录成功/失败都写
   `audit_logs`，**绝不记口令或 token**，审计写失败不改变 401/200 结果；
   `auth.py` 加 `DUMMY_HASH`，用户不存在/停用时也跑满 200000 轮 PBKDF2，消除用户名枚举时序差。
6. **B0-7 模板**：`scripts/systemd/netpulse.env` 头部写明「禁止写入任何秘密」。

**★ 实施中发现并修正的方案偏差（重要）**：方案 B0-5 给的 CSP 是 `script-src 'self'`，
但 `frontend/static/vendor/vue.global.prod.js` 是 **Vue 完整版**构建，含 `Function(...)()`
运行时编译 `index.html` 的 `text/x-template` 模板——照抄会让**整站白屏**。实际落地为
`script-src 'self' 'unsafe-eval'`（另补 `style-src 'unsafe-inline'`、`img/font-src data:`、
`connect-src 'self'`、`object-src 'none'`、`base-uri`/`form-action`），并在代码注释与
`test_http_security.py::test_csp_keeps_unsafe_eval_for_vue_full_build` 钉住原因。
去掉 `unsafe-eval` 的前提是换 CSP 兼容构建并预编译模板，与「不引前端构建链」的离线约束冲突。

**测试**：新增 `backend/tests/asgi_support.py`（零依赖 ASGI 调用助手，不引 httpx）
与 `backend/tests/test_http_security.py`（9 条，覆盖 404 / 安全头 / 413 / 缓存策略 /
限速 / dummy hash）；`test_app.py` 6 条、`test_collect_schedule.py` 15 条回归通过；
`compileall`、`bash -n` 通过。

**未做 / 待现场动作**：B0-4 告警通道需真实 https webhook 地址，由运维调
`POST /api/v1/alert-channels` + `test` 建立；已初始化的库改密；Redis `requirepass`
与所有连接串同步切换；`/etc/netpulse.env` 实际权限（模板已改，现场文件需 `install -m 600` 重装）。
**全程 `ENFORCE_MODE=off` 不变，未连设备、未下发任何配置。**

### 2026-11-04 22:00:24 — 华为命令文档回捞可行性评估：不落盘原文（V7 §1.6）

**起因**：用户提出「评估能否将已登记在库的交换机对应固件版本的交换机命令文档从华为官网下载回来、分类落盘在项目目录下」。按 `AGENTS.md`「先查有没有做过」的纪律，复用 2026-10-30 / 2026-11-04 两轮 syslog 评估已核过的 77 台 / 13 种固件结论，**只做增量评估，不执行下载**。

**结论（三条判据）**：

1. **技术上有通路但不等于「能整本下载」**：清单本地纯文件即可读出（`test/2026-11-04-syslog-admission-eval/inventory_out.txt`，77 台 / 13 固件 / 18 型号串 / 22 组合）；HedEx 静态页 `.../hedex/api/pages/<EDOC>/<ver>/<rev>/resources/<topic>.html` 匿名直连 `200` 且含正文（本次实测 2,708 B 与 91,294 B 两例，2026-11-02 评估抓 174 页走的就是这条）；但官网 `.../enterprise/.../doc/...` 只返回 **386 字节的 `C3VK` cookie 挑战**，带 cookie 重放、`/download`、`/pdf` 仍是同一挑战；官方「文档批量下载」页明示**每批 ≤20 篇**且需账号登录，`toc.xml` / `map.xml` 返回 **0 字节**、无公开整本目录 → 凑齐一本只能链式递归，等于成千上万次自动请求。
2. **合规是硬阻断**：HedEx 文档自带版权页逐字「非经本公司书面许可，任何单位和个人不得擅自摘抄、复制本文档内容的部分或全部，并不得以任何形式传播」；站点法律声明禁止自动化抓取、镜像与「存储于信息检索系统」。V7 §1.6 原口径即「只读公开文档、不拷代码、不作依赖」，仓库里唯一落盘原文的例外是 `vendor/mibs/huawei/` 的 MIB（来源表 + `MANIFEST.sha256` + 五项 CI 闸 + 本文件三问）。
3. **版本不能 1:1**：13 个精确到 SPC 的串 ≠ 13 本官网文档，华为按「产品族 + 大版本」发布；§22.7.1 已核 `V200R008C00SPC500`（1 台）官网无该版本在线文档、`V100R006C05`（3 台）该版命令参考无相关命令页，`V600R023C00SPC500`（1 台 YunShan OS）属另一体系。取不到必须留白，不拿相邻版本顶替。

**定案**：推荐方案 A「不落原文，落 `index/firmware_to_doc.csv` + `command_matrix.csv` + `sources.md`（仅本产品实际用到的命令页，带 URL / EDOC / 版本 / 日期 / sha256 / 证据强度）」；确需原文走方案 B（先取得授权 → 官方批量下载或客户侧 HedEx Lite 离线包 → 按 MIB 纪律落 `vendor/docs/huawei/`，目录按「产品族 / 大版本 / 文档类型」分类）。**明确否决写逐页爬虫**。待拍板 5 项见评估正文第七节。

**改动**：新增 `test/2026-11-04-cmdref-download-eval/华为命令文档回捞可行性评估 2026-11-04.md` 与同目录 `NOTES.md`；V7 §1.6 末尾补「华为命令参考原文不落盘」定案引用块；本条。

**未做**：未连设备、未启动/连接数据库、未把任何华为文档正文写入项目目录、未批量抓取、未改 `backend/` / `sql/` / 前端 / V3~V6 任何文件。官网探测响应只落在 `/tmp`。**【未核实】**：批量下载页「点击下载是否强制跳登录」本次未实测；论坛帖（2018 年 PDF 不能下载、HedEx Lite FAQ）只作旁证不作判据。

### 2026-11-04 20:56:12 — syslog 触发准入：增量复核后判据换人（V7 §22.7.1 / §15.12 状态框 / §4.1 更正 / §1.6 六行补核）

**起因**：用户提出「调研已登记交换机的官网资料，评估能否把交换机 syslog 配成发到本项目，
用来在设备接入后触发准入判断」。这件事 **2026-10-30 已评过一轮**（V7 §22.7 + §15.12，
留档 `test/2026-10-30-syslog-eval/`），按 `AGENTS.md`「先查有没有做过」的纪律本轮**只做增量**：
① 按现场**具体型号 + 具体固件**逐份查官网；② 用库里已有的 `config_backups` 设备原文回答
「现场到底有没有日志服务器」这条当时只能挂着的问题；③ 补核 §1.6 全部开源项目的 syslog/trap 能力
（那一轮只核了 LibreNMS 并显式留痕"没逐项核"）；④ 用 2026-11-03/04 之后的逐设备排程与 prefork
实测**重算成本与延迟**。**全程未连设备、未下发任何命令、未改一行产品代码。**

**★ 三条旧前提被实测推翻或证实（这是本轮的全部价值所在）**

1. **「单台轮是动判据地盘的改动、目前没有任何入口构造单台轮」——已过时。**
   逐设备排程（§2.5.2）之后，"唤醒一台"= 把它在 `netpulse:collect:due` 的分数改到过去，走的就是正常路径；
   而 §22.7 要求的「唤醒要**替代**该台下一轮名额、不是叠加」**已免费成立**——
   `Scheduler.finish()` 写的是 `next_at = claim.started_wall + max(P, 本轮耗时)`，锚点前移即名额用掉。
   真正的代码增量只剩一处：**`collect_urge` 目前只有全局催采键，没有 per-switch 入口**。
   连续唤醒仍会抬高该台总次数，所以 §3.3 第 2 条那条 60 秒最小间隔**必须真的接上，不能只写在文档里**。
2. **「现场很可能已有日志服务器」——已由库内原文证实，且方向不利。**
   51/77 台已配 `info-center loghost`，**目的地只有 3 个**；51 台一字不差地写着
   `info-center source default channel 2 log level warning`，而**通道 2 = 日志主机**已由三份华为文档互证
   （EDOC1100407960 表 1 / EDOC1100409148 参数表"输出方向为 syslog 服务器" / EDOC1100559988 表 6-4；
   **通道 4 才是 logbuffer**）。**于是待拍板第 3 项的性质变了**：不再是"要不要给 77 台开一条新输出"，
   而是"要不要挤进一条已经在跑的流"。0 台配 `snmp-agent target-host`、0 台开 MAC 通知、
   0 台 `undo info-center enable`。备份是 2026-10-19~10-28 的一次性人工批量，**只能当"当时的配置形态"**。
3. **「两支 MAC 通知命令的适用系列都不覆盖本现场主力」——不成立，且解开后更不利。**
   EDOC1100407954 把 **S5735S-L1/L2、S5735S-S-X、S5735-L1/L2、S5720S-LI、S500** 归入共用族
   （版本含 V200R021C01 / C10、V200R022C00、V200R024C00，**盖住 66/77 台**），该族命令参考里只有
   **`mac-address trap notification { aging | learn | all }`**（关键字 `learn`），**同目录没有
   `mac-address notification` 那一页**；后者属 CloudEngine 新平台族（EDOC1100411508）。
   而这一支的官方口径是**告警/Trap**（EDOC1100064951："通过 SNMP 将生成的告警上送给网管"），
   本地 MIB 一手对得上：`vendor/mibs/huawei/HUAWEI-SWITCH-L2MAM-EXT-MIB:280` 的
   `hwMacTrapAlarm NOTIFICATION-TYPE`（`1.3.6.1.4.1.2011.5.25.315.3.1`，"The trap when
   mac-address is learned or aging."）。**⇒ MAC 变化事件是 Trap，不是 syslog。**
   仍取不到文档的：`V200R008C00SPC500`（1 台，官网无该版本）、`V100R006C05`（3 台 S2700，该版无此命令页，负向证据）。

**新得出的现场判据：级别闸单独就够否掉"MAC 事件走 syslog"。** 按"日志 ID 中间那位 = severity"这一常规，
`IFNET/4/IF_STATE` 是 warning（**能过现场那 51 台的通道 2 过滤**）、`L2IFPPI/5/…` 是 informational（**被挡**）。
要收后者就得把 `info-center source default channel 2` 的级别抬到 informational，而那是**全局缺省行**——
**抬它等于把 51 台送往现有日志平台的日志量一起放大，是动别人的采集面。**

**结论（本轮改判）**：**syslog 这条写路径不做**。A 信号 Trap 严格优于 syslog（varbind 直接给 `ifIndex`，
不碰 §5.6 第 ⑥ 条那个短名/全名坑；§21.6 走 INFORM 有应答与重传；命令已在 `.27` 真机核过），
B 信号只有 Trap 形态。真正该先做的是**降 `P` 的容量实测**：prefork 之后库里近 400 条 `collect_switch`
实测**单台耗时中位 4.65 秒 / P90 10.89 / 最大 28.52**，基线槽位需求 `77 × 4.65 / 150 ≈ 2.4`
（`W=10` 的约 24%），**`P=150 → 90` 不改设备、不新增组件就能把最坏发现延迟砍到 90 秒**（`P=60` 时 6.0 / 7.3 槽，
已贴上界须实测；代价是 §4.3.9 那些按"轮数"定的旁路列档**绝对周期同步缩短**）。
唯一能让 syslog 重新有价值的条件是**现有日志平台愿意转发一份 IFNET 流过来**（借数据，不给设备新增 loghost）。
待拍板由四项收敛为三项（排期降 `P` / Trap 是否进三期 / 是否向运维问那 3 个 loghost 的归属与级别限制）。

**撤销的旧说法（显式写明，不静默改掉）**

- §22.7 那句「`IFNET/4/IF_STATE` / `IFNET/4/PHY_UPDOWN` / `IFNET/5/LINK_UPDOWN` 三种写法按固件取其一」
  **是抄错的**：后两条不是华为的日志名（`LINK_UPDOWN` 是 H3C 写法），华为是 `IFNET/4/IF_STATE` +
  `IFNET/4/LINK_STATE`（V200R011C10 / V200R021C00-C01 / V200R023C00 / V200R024C10 四版《日志参考》逐字相同）。
- §22.7 与 §15.12 里「逐模块收敛要写 `info-center source IFNET loghost level …`」同样是 **H3C 形态**，
  华为的语法是 `info-center source { default | module-name } channel { number | name }
  [ log { state | level } | trap { … } | debug { … } ]`。
- §4.1 第 1 条「标准 MIB 拿不到新 MAC 事件，**要拿到需先开 port-security**」——前半句经本地
  `vendor/mibs/huawei/BRIDGE-MIB:137` 与 RFC 1493 / 4188 一手复核仍成立（标准 BRIDGE-MIB 只有
  `newRoot` / `topologyChange`），但**"需先开 port-security"不再唯一**：私有 `hwMacTrapAlarm`
  不需要它，也就不与本产品策略引擎抢 err-disable。**B 信号照旧不采用**，但理由从
  「设备给不出」改成「逐口下发（现场 2041 个 `user` 口）+ 现场零启用 + `hwMacTrapMacInfo` 布局无公开定义」——
  **后者才是可以拿去拍板的说法**。
- §1.6 Oxidized 行原写"只读不写、配置设备是它照顾不到的场景"——**该结论保留但补一条边界**：
  "只读不写"不等于"没有事件源"，仓库 `extra/syslog.rb` 逐字读到（GitHub Contents API，raw 域名本机不可达）
  监听 514 并在匹配配置变更行后调 `RestClient.next` 把该节点提到下一次抓取，
  **是"syslog → 单台即时抓取"的同型先例**。
- §1.6 LibreNMS 行只记了"外部守护 + 固定分隔模板"的**接收结构**，本轮补上关键的**用途一侧**：
  它的 syslog 只入库展示 + 定时评估告警规则，**不触发重轮询**；trap 直写端口状态也不调 poller。
  **业界口径随之定死：没有任何成熟项目用 syslog 触发一次完整周期采集。**

**§15.12 九条前置必测随之收敛**：第 1、8 条由库内原文关闭，第 3、4、5、7 条由"官网逐版本核对 + 本地 MIB"
部分关闭（状态框逐条标注依据与残余），第 2、6、9 条仍开放但**全部挂在"是否仍要做 syslog"这个前提下**。
真必测收敛为四条：问运维那 3 个 loghost 的归属与级别限制 / 一台实验机 `info-center loghost` + 插拔 + 抓包 /
（走 Trap 时）`linkUp/linkDown` 与 `hwMacTrapAlarm` 的实际发出与载荷 / `P=90 与 60` 的容量实测。

**改了什么**：V7 新增 §22.7.1（增量复核，§22.7 标题已标注"判据见 §22.7.1"，原节保留作历史）、
§15.12 加状态框与四条真必测、§4.1 第 1 条加更正框、§1.6 六行（Netdisco / PacketFence / Oxidized /
ntopng / LibreNMS / SolarWinds）各补一句带日期的核查结论；**AGENTS.md 的 `backend/` 那条补一句
「syslog 已两轮评估、结论不做、先读 §22.7.1 不要重做」**（防第三轮重复劳动）。
留档 `test/2026-11-04-syslog-admission-eval/`（评估正文 + NOTES + 三个只读查库脚本与输出；
管理 IP 与 loghost 目的地址一律脱敏到前两段）。
**回写后自检**：`python test/2026-11-03-v7-dedup/dedup_check.py --max-diff-blocks 32` **六项判据全过**
（差异块 28 / 行数 8257 → 8463 / 被替换行 20，其中 13 行是本轮之前工作区既有的未提交改动，
本轮新增 7 行被替换＝§1.6 那六行 + §22.7 标题一行；§4.1 与 §15.12 是纯插入）。

**踩到的三个坑（写下来免得重复）**：① `model` 是达梦保留字，裸 SQL 必须写 `"model"`
（第一次跑 `[CODE:-2007]`）；② **`task_runs.task_name` 是 `collect_switch`，不是 celery 任务名 `poll_switch`**——
按后者查得到 0 行，而"0 行"与"这轮没采到"在返回值上完全一样，第一版脚本就在这里静默拿到空样本；
③ **一次 WebFetch 摘要把"通道 2"读成"日志缓冲区"**（与三份文档表格相反，通道 4 才是 logbuffer）——
**单句摘要不能当结论**，参数名/编号这类必须多取一份原文交叉，属本仓库"拿没核实过的标识符去问设备"的第 7 次同款形状。
另记一条引用纪律：SNMP 章那句"不支持发送 Log 日志信息"说的是**通道 5 `snmpagent` 的输出方向**，
**不能拿来当"MAC 事件不发 syslog"的凭据**——撑起后者的是"它是 NOTIFICATION-TYPE"这一条。

### 2026-11-04 19:37:27 — P2 上线后第一班的验收读数；顺手更正两个被实测推翻的基线数字

**起因**：上一条写完时（19:24）新 worker 的第一班还没跑出来。19:29:09 那一班落地，
判据可以交了，另外在核对读数时发现**两个我自己写进代码注释与 V7 的数都是估算当实测**，一并更正。

**验收读数（判据来自计划 §5.5）**

- `task_name='status_maintenance'` 父行第一次出现：**`status=ok`、`span=3.24 秒`、
  `guard=redis`、`steps={status_rollup_1h: 2.499, status_rollup_1d: 0.571, status_cleanup: 0.019}`**；
  四行子记录的 `started_at != finished_at` 全部成立，`alert_digest` 那行是
  `skipped / no_channel / duration_sec=0.09`。celery 侧 `succeeded in 3.78s`（多出的 0.5 秒是任务框架与建会话）。
- **闸门 ①「2B-1 之后整班 ≤ 20 秒」通过**（3.24 秒）。改前 55.8~150.6 秒。
  **这不是受控 A/B**——同期 10 个采集槽在抢同一个达梦，所以只能说「降到 3.24 秒、方向与 N+1 一致」，
  不能说「省下 52~147 秒」。
- **闸门 ②「2B-2 是否要做」判据未满足**：整班没有 > 20 秒，
  **所以标记表 `status_rollup_state` 仍不建**（V7 §7.2 那张表的 DDL 保持在规格里待用，
  上一条 17:23:26 拍的板这次没被推翻，只是**触发条件没到**）。
- **队列隔离生效**：`journalctl -u netpulse-worker` 在 19:21 之后 `status_maintenance` **0 条**；
  维护 worker 只监听 `.> maintenance`；`netpulse:collect` 积压 0；采集照常（`poll_switch` 4~8 秒）。

**★ 两个被实测推翻的数（都错在「拿设计上限或理论值当实测」）**

- 逐桶 SELECT 次数我按 `77 × 169 = 13,013` 写，**实测 `buckets_checked = 11,473`**：
  循环会跳过「该台还没有任何 5m 样本的那些小时」。按 6.75 ms/条折算是 **≈77 秒**，不是 88 秒。
- `5m` 表我按 `77 × 288 × 7 ≈ 15.5 万行` 写进过注释与 unit 文件，**库里实际只有 38,970 行**
  （按台中位 ≈506 行 / 6 天）。成因：这张表**只在有样本落地的桶里建行**，
  机器没开、beat/worker 没跑、整台停采的那些天一个桶都没有——**10-31 与 11-01 两天全 0 行**。
  15.5 万是「全网全天在线」的设计上界，判断「达梦压不压得住」用它没问题，
  **但拿它解释 `read_sec` 就错 4 倍**。已把三处「实测 ≈15.5 万」改成实测值并标口径
  （`celery_app.py` 路由注释、`netpulse-maintenance-worker.service`、V7 §11.1 那行），
  V7 §26.6 的容量估算下补了一段**两个口径不许互填**的说明。

**改了哪些文件**：`backend/netpulse/celery_app.py`（注释数字）、
`scripts/systemd/netpulse-maintenance-worker.service`（同上，已重新 `cp` + `daemon-reload`，
安装副本与仓库一致，**没有再重启服务**）、V7 §26.6 / §11.1、
`test/2026-11-04-next-steps-plan/baseline.md`（新增 §8 上线读数、§9 数字更正、§10 事故）、
同目录 `NOTES.md`。**没有动判定逻辑、没有动运行参数。**

**复跑**：`bash scripts/run-regression.sh be` → `Ran 880 tests`、`OK (skipped=14)` →
入口判定 **SKIP**（批量写那 14 类被上一条的闸门拦住，这是**期望结果**，
`test_dm.py` 那一整套要在停采窗口补跑）。

**仍未验**：`-6403` 归零的 24 小时判据（最早明天 19:20 之后）；达梦对
`IN (…) + ORDER BY + FOR UPDATE` 在**不存在的 MAC** 上的间隙锁行为（真库并发验证）；
P3 三项与 6.1 三项基准未开始；**全部改动未提交、未推送**。

### 2026-11-04 19:24:24 — 执行「2026-11-04 开发计划」：P1 死锁止血与 P2 维护班车隔离已上线；并记一条我自己造成的删行事故（已补代码闸门）

**起因**：用户「现在开始执行这个修改计划」。按已复核的计划顺序走
**P0 基线 → P1 止血 `-6403` → P2 维护埋点 + 一次读回 + 队列隔离**；P3 三项尚未开始。
**这一条里同时记一次事故**：我在 P2 期间裸跑 `unittest discover`，把 `tests/test_dm.py` 卷进去，
连带删掉了约 55 行真机 `task_runs`（见 D 段）。改了什么、为什么改、验到哪一步，分五段写。

**A. P0 基线固化**（`test/2026-11-04-next-steps-plan/baseline.md`，全部只读取数）

- 逐台实测间隔 **中位 160.0 / p90 208.1 / max 659.8 秒**，`<150 秒` 占 **0.0%**——
  160 是**结构地板**（`P=150` + 派发粒度 10 秒），不是「踩线无余量」。槽位利用率 **≈37%**。
- 维护班车 **整班 55.8~150.6 秒**（按 celery 自报 `succeeded in`，14:54 prefork 上线后 16 次、互不重叠）；
  库里那四行 `task_runs` 的 `started_at == finished_at` → **耗时读出来恒为 0**，所以只能去翻日志。
- `rollup_hours` 每台每小时一次 `_bucket_row()` SELECT = **13,013 次**（77 × 169），写侧 `written` 只有 77 行，
  `cleanup.deleted` 三档全 0。
- `-6403`：**32 次/12 小时**，最后一次 17:36:01；同期「投了没行」32 台次（整台回滚、`record_poll` 一起回滚）。
- 另两处静默失效建档：`record_poll` 读 `side` 的 `error` 键而写入方只给 `skipped`
  （`task_runs.py:225` vs `collect_worker.py:1603`）→ `side_skipped` 恒空；
  续租线程只在 `host_lock.py:538` 被停，`poll_switch` 路径新建的从不停。
- **`expires` / `time_limit` 在 `celery_app.py` 里零处**——单槽化之后必须有重叠保护，这条是 P2 的前置。

**B. P1 达梦 `-6403` 止血（**19:19:26 已上线**，`systemctl restart netpulse-worker`）**

- **锁序**：`collect_worker._fill_arp_ips()` 原来按 **ARP 表行序逐条无锁 SELECT 再 UPDATE**，
  而 `collect_store.ledger_rows_locked()` 按 **`mac_address` 排序 `FOR UPDATE`**——同一张
  `device_ledger` 两种加锁顺序就是死锁本体。现在两处**同一个键**，且改成
  「每块 ≤ 500 个 MAC（`ARP_LEDGER_LOCK_CHUNK`）一次取 + 内存批改」，N 个 MAC 不再问 N 次库。
  **判据不是「有没有重试」而是「两个入口排序的是不是同一个键」**：按计划改成按 `id` 排序
  等于把死锁换个方向，所以 `test_deadlock_retry.py::ArpBackfillLockShapeTests` 直接比两处的
  `_order_column()` 必须相等。
- **重试**：`celery_app.run_with_deadlock_retry()`，`DEADLOCK_ATTEMPTS=2`、退避 `(1.0, 3.0)` 秒带抖动。
  **只认错误码 `-6403`**（`_is_deadlock()` 查 `exc` / `orig` / `orig.args` 三处），
  文案里出现「死锁」两个字**不算**——那会把已回滚成功的轮误判成可重试。
  形状判据四条：每次失败先放掉本批去重键（`event_dedupe.release` + `dedupe_claims.clear()`）、
  **中间那次不许 `schedule.abort()`**（清了 inflight 会被派发器 10 秒后重复投递）、
  **每次尝试各自停自己的续租线程**（否则重试把线程翻倍）、两次都失败才 abort。
- **不再静默**：两次都失败由 `_record_deadlock()` **另起一个会话**写一行
  `task_runs(task_name='collect_switch', status='deadlock')`，`message` 带
  `error_code=-6403` / `attempts` / `rolled_back=true`；**这一行自己写失败时不盖掉原异常**。
  `LedgerRace` 与非 `-6403` 的 `DatabaseError` **都不重试**（真故障不该被拖成两次 9 秒）。
- 测试：本步先有 `tests/test_deadlock_retry.py` **28 条**，全离线（`make_engine` / `Session` /
  `redis_client` 都用替身），
  外加三条反向突变（按 `id` 排序 → 红；撤掉重试 → 红；最终失败不写行 → 红）。
  `tests/test_dm.py::test_poll_switch_wiring` 里「`event_dedupe.release` 被调用 2 次」的断言
  **改成 1 次**并把行为判据移交 `PollTaskWiringTests`——重试合并到统一回滚出口后调用点确实少一次，
  留着旧断言只会把重构钉死成旧形状。

**C. P2 维护班车：埋点 → 一次读回 → 队列隔离（**19:20:50 已上线**，`scripts/deploy-maintenance-worker.sh`）**

- **耗时进库**：`status_rollup.run_maintenance()` 与 `alert_digest._record()` 不再把 `now` 同时当
  `started_at` / `finished_at`，`message` 里带 `duration_sec`；`rollup_hours` / `rollup_days` 另带
  `read_sec` / `sum_sec` / `rows_5m`(`rows_1h`) / `buckets_checked`。**撤掉了原来那句注释**
  （「任务本身是纯 SQL，用真实时钟算出的耗时只反映机器负载，不反映任何有用的东西」）——
  **耗时恰恰是这里唯一有用的东西**，它反映这一班占了 worker 多久，而当时排查只能翻 `journalctl`。
  新增父记录 `task_name='status_maintenance'`（整班时长 + `guard` + 各步耗时），三条路
  （跑完 / 被跳过 / 整班异常）**都留一行**。
- **2B-1 一次读回**：新增 `_existing_buckets()`，把逐桶 `_bucket_row()`（13,013 次）换成
  「窗口内已有桶一次读回 + 内存比对」。**「内容没变的行不动」这条比较逻辑一行没改**；
  `≈88 秒` 是算术推断、**不是实测归因**，真正的判据留给改完之后的 `read_sec` / `sum_sec`。
  2B-2（增量窗口 + 标记表 `status_rollup_state`）**没做**，触发条件仍是「2B-1 之后整班 > 20 秒」。
- **队列隔离**：`task_routes["netpulse.status_maintenance"]` 与 beat 的 `options.queue` 一起从
  `collect` 改成 **`maintenance`**，新增 unit `scripts/systemd/netpulse-maintenance-worker.service`
  （`-Q maintenance --pool=prefork --concurrency=1 --max-tasks-per-child=20`、`TimeoutStopSec=300`）。
  **单槽必须带重叠保护**：`netpulse:maintenance:busy` 短锁（TTL 1800 秒 > 单班上界）、
  **拿不到就跳过并写一行**（跳过不许静默）、**不排队**、**Redis 读不到时照跑**并记 `guard=degraded`
  （滚动是幂等的，被保护的不是写正确性而是槽位）、释放走 `_RELEASE_LUA` **比对 owner**。
  部署脚本第一步**自检两半是否同值**并**重启 beat**——`beat_schedule()` 在 import 时求值一次，
  而 beat 投消息时带的队列**优先于路由表**，只改一处是「新 worker 在听 maintenance、
  beat 仍投 collect」，两边都不报错。
- `scripts/netpulse.sh` 的 `SERVICES` 加上这个 unit，`install_hint` 改成**从数组生成**
  （原来手写三个名字，漏一个就是「那个队列从不消费」）；V7 §11.1 的 unit 表补齐
  `netpulse-enforce-worker`（早就存在但一直漏记）与 `netpulse-maintenance-worker`，
  「三个 unit」这个说法在 V7 与 `AGENTS.md` 里全部改掉。
- `status_service.SCHEDULE_STALL_GRACE_SEC=180` 的**依据换成现在还成立的那条**
  （派发器与 `poll_switch` 同队列、槽全忙时那一跳要排队）；原依据「维护占槽 103.8 秒」随隔离失效。
  **值本身不动**——调小需要一次新实测。
- 测试：新增 `tests/test_maintenance_queue.py` **27 条**（离线），含
  「问库次数不随桶数增长」「`_bucket_row()` 零调用」「起止不相等 + `duration_sec`」
  「`task_routes` 与 beat `options.queue` **相等**」「跳过也要留一行」「degraded/busy 的 handle
  一次 eval 都不发」。反向突变六次全部抓到（退回逐桶 → `_bucket_row` 被叫 75 次；只改路由；
  起止恒等 ×2；Redis 挂了就不滚；跳过时静默），并带一条**对照**：撤掉突变后同一条必须绿。
  `tests/test_app.py::test_collect_queue_only` 的队列期望同步改成 `maintenance`。

**D. ★ 事故（我自己造成的，已补代码闸门）**

- **事实**：18:52~18:58 CST 我用 `unittest discover -s tests -t tests` 跑全量后端单测，
  **把 `tests/test_dm.py` 一起卷进了在线库**。它每个用例 `tearDown` 那句
  `TaskRun.id > 水位线 → DELETE` 的水位线取的是「`setUp` 时 `MAX(id)`，之后新增的都算本用例写的」——
  **这个假设只在静止的库里成立**，而采集每 10 秒就在写这张表。
- **损失**：`task_runs` 少约 **55 行**（正常 24~35 行/分钟，事故窗口 UTC 10:56 / 10:57 / 10:58 =
  CST 18:56~18:58 只有 20 / 5 / 4；id 空洞 8 处、缺 70 个 id）。
  **采集本身没停**（同期 `journalctl` 里 `poll_switch` 照常 `succeeded in 4~8s`），
  **界面与可用性数字也看不出异常**——那两个读的是 `switch_status_history` 的桶，不是 `task_runs`。
  这是「丢了你看不见的历史行」，不是「服务出问题」，所以比慢一点更危险。
- **闸门**（不再只靠纪律）：新增 `tests/dm_batch_guard.py`（纯判据）+
  `DmFixture.setUpClass` 先读 `MAX(task_runs.started_at)`，**最近 300 秒内有写入就整批 `SkipTest`**，
  原因文案里写清两条出路（按安全顺序停 beat/worker，或显式 `NETPULSE_ALLOW_DM_BATCH=1`）。
  窗口取 300 秒 = 2×`P`，**必须大于两台之间的正常间隔**（实测中位 160 秒），否则采集刚落地一台
  就被判成「静止」而放行。`tests/test_dm_batch_guard.py` **12 条**钉两半：纯函数那一半
  （含「开关必须是 `1` 而不是非空」与边界不差一秒），**接线那一半是真的调用 `setUpClass()` 断言它抛
  `SkipTest`**——撤掉那两行 `raise` 立刻变红（已做突变验证）。
- **回归入口跟着改**：`scripts/run-regression.sh` 的 `run_be` 现在**认汇总行的 `OK (skipped=N)`**
  并报 SKIP。以前非 `-v` 时 unittest 的跳过只出现在那一行，**整批没跑会被印成 OK**——
  这正是本仓库三态口径里「SKIP 不算通过」要防的形状。顺带把 `LOAD_POLL_ENABLED=0` 补进后端那一步
  （原来只压了 `SNMP_PROBE_ENABLED`）。
- **现在的真实测试状态**：`bash scripts/run-regression.sh be` → **Ran 880 tests, OK (skipped=14)**，
  判定为 **SKIP**。**`test_dm.py` 那一整套今天没跑过**，要在停采窗口里补跑。

**E. 判据与未验**

- 已验：P1/P2 的单测形状与六次反向突变；19:20:50 维护 worker 只监听 `.> maintenance`、
  beat 已按新 schedule 投；`netpulse:collect` 积压 0；77 台在册、采集照常（`poll_switch` 4~8 秒）。
- **未验（都还挂着，别当成已完成）**：① `-6403` 的 24 小时判据（`journalctl … CODE:-6403` 应为 0、
  不再出现「投了没行」、`deadlock` 行可查）；② **2B-1 的整班 ≤ 20 秒判据**——上线后第一班
  还没跑出来，读数要等 `task_name='status_maintenance'` 那一行；③ 达梦对
  `IN (…) + ORDER BY + FOR UPDATE` 在不存在的 MAC 上的**间隙锁**行为仍需真库并发验证；
  ④ P3 三项（`side_skipped` 键名、协作式截止、续租正式修复）与 6.1 的三项基准**未开始**；
  ⑤ 全部改动**未提交、未推送**。

**范围**：改了 `collect_worker.py` / `celery_app.py` / `status_rollup.py` / `alert_digest.py` /
`status_service.py`、新增 `netpulse-maintenance-worker.service` + `deploy-maintenance-worker.sh`、
新增三个测试文件与 `dm_batch_guard.py`、改 `netpulse.sh` / `run-regression.sh` / `test_app.py` /
`test_dm.py`，回写 V7 §2.5 / §4.3.8 / §11.1 / §26.6 / §27.2 / §27.8、`AGENTS.md` 与本文件；
**没有新增表**（`status_rollup_state` 仍等 2B-2），**没有下发任何设备命令**（`ENFORCE_MODE=off` 不动），
**没有动 `P` 与 `W`**。

### 2026-11-04 17:55:54 — 复核开发计划：三条前提被实测推翻，P2/P3 的理由、判据与工期改写（纯复核；未改代码、未连设备、未回写 V7）

**起因**：用户要求复核 `test/2026-11-04-next-steps-plan/NetPulse 开发计划 2026-11-04.md`。
复核方式是「拿计划里每一条一手事实回到代码与运行态重取一遍」，结果**计划里三处关键前提不成立**。

**三条被推翻的前提（都已在计划与上游评估里就地改写）**：

- **「`status_maintenance` 单次 4,020~5,909 秒、常驻约 7~10 个采集槽」是 prefork 之前的读数。**
  正确取法是抓 celery 自报的 `Task … succeeded in Xs`（**不是日志行之间的时间差**）：近 24h n=47
  为 min 55.8 / 中位 635 / p90 3,258 / max 5,909 秒，但**按 14:54 的部署时刻分段后，
  之后 16 次全部落在 55.8~150.6 秒且彼此不重叠**。那 4,000~5,900 秒是纯 SQL 任务在
  `--pool=threads` 的 19 个线程共享 GIL 时被饿到的，不是任务本身有多重。
- **「采样间隔中位 ≤150s」是一条数学上过不了的判据。** `next_due = started_wall + max(P, 耗时)`
  而认领只发生在每 10 秒一跳的 beat 上，**间隔下界就是 `P`~`P+10`**；近 3 小时 n=4,534：
  中位 160.0s / p10 159.9s / p90 208.1s / max 659.8s，**`<150s` 的样本占 0.0%**。
  所以 160s 是**地板不是余量不足**；余量要用槽位利用率（单台一轮 ≈7.28s × 77 ÷ 150 ÷ 10 ≈ **37%**）
  与尾部判。计划 P2 的判据改成「中位停在 155~165s + p90 ≤200s + max ≤600s」。
- **「`persist` 11.4 秒 → 批量写省时间」的靶子已经不存在。** 近 3 小时 n=4,611 的阶段中位：
  fetch 4.00 / side 2.41 / **persist 0.41** / events 0.20 / settle 0.11 / status 0.09 / pre 0.06；
  11.4 秒是 threads/19 时代的基线（容量 NOTES 第 33 行）。P3 因此重排为**三处缺陷优先**
  （`side_skipped` 键名恒空、续租线程不回收、`_run_with_timeout` 僵尸线程），批量写降为条件项。

**两条新定位（复核顺带查出来的，比原计划更有用）**：

- **维护任务那 ~90 秒的大头是 13,013 次逐桶 SELECT**：`rollup_hours` 对每台每小时调一次
  `_bucket_row()`（77 × 169），按达梦单条往返 6.75 ms ≈ 88 秒——**与实测吻合**。写侧只有 77 行、
  `cleanup.deleted` 三档全 0（保留期未到）。所以最划算的一步是「一次读回窗口内已有的 1h/1d 桶」，
  **不动 schema、不需要标记表**；增量窗口 + `status_rollup_state` 降为**条件触发的 2B-2**。
- **队列隔离的理由换成一条结构性缺陷**：派发器的额度 `room = W − len(inflight)`
  （`collect_shell.py:86-88`）里 `inflight` **只数 `poll_switch` 的认领**，同队列的非 poll 任务
  对它不可见 → 维护在跑的 90 秒里派发器仍按满额 `W` 认领，多出来的那台排队。**换成独立队列后
  `W` 才真的等于采集并发**。这条与耗时无关，所以隔离仍要做，但不再需要「抢光槽」这个前提。
- **顺带查出缺一条保护**：`celery_app.py` 里 `expires` / `time_limit` 一处都没有（已 grep），
  独立队列 + `--concurrency=1` 下一次超过 600 秒的运行会把后续消息堆起来且无人可见——计划补了
  「二选一的重叠保护 + 人为拖长实测」的判据。
- **P1 补两条只能真库验的点**：DM8 对 `WHERE mac_address IN (...) FOR UPDATE` 里**不存在的 MAC**
  是否取间隙锁（并发两批部分重叠各 200 条对拍）；以及重试 1~3 秒后能否重新拿到 per-host 锁
  （`collect_worker.py:489-492` 的 `finally` 确实释放，判据已写成测试）。

**仍然成立、因此顺序不变**：`-6403` 近 12h 32 次、**最近一次 17:36:01（prefork 之后）**；
维护耗时在 `task_runs` 里恒为 0（`run_maintenance` 传 `now, now`）；`side_skipped` 读 `error`
而 `side` 条目只带 `skipped`（`task_runs.py:225` vs `collect_worker.py:1603`）→ 恒空；
`renewer.stop()` 全仓只有 `host_lock.py:538` 一处、不在 `poll_switch` 路径上。

**范围**：只改 `test/2026-11-04-next-steps-plan/` 与 `test/2026-11-04-progress-review/` 的文档
（计划的 §0 更正框、§1、§2 总表、§3 基线表、§4.3、§5.1~5.5、§6 全节、§11、§12、§13、§14、§16，
评估的 §一 头条与更正框、§五、§七 1/2/3/6/8、§八 5/9/10、§九，两份 NOTES）。
**未动代码、未改运行参数、未连设备、未跑单测、未改 V7**。P2 工期 2~3 → 1.5~2.5 工程日，
P3 3~5 → 1.5~3；省出来的 2~4 天明确**不往前挪**，只换成 2B-2 的触发额度与 P7 准备。



### 2026-11-04 17:23:26 — 三项拍板落地：回填标记新表 `status_rollup_state`、告警维持 API-only、`P` 逐台化等读数

**起因**：用户对 2026-11-04 17:16 计划 §12 的三项「按推荐做」拍板。这三项都是设计决定，
所以只回写规格，**不动代码、不跑迁移**。

- **回填标记选 A（新表）**：`status_rollup_state` 成为**第 30 张表**（`switch_id` + `granularity`
  + `backfilled_at` + `last_success_at`，唯一键 `(switch_id, granularity)`，粒度限 `1h` / `1d`）。
  为什么不用「有没有桶」推断：桶存不存在分不开「没数据」与「没回填」，会让「完全没采到」的设备
  每次全量回填 7 天（与 §26.5「覆盖率不存列」同一条纪律：不能从结果反推过程）。为什么不放
  `switches`：每 10 分钟的维护写会压到最热的表上，且语义不搭。**V7 改动**：§7.1 空库 `CREATE`
  28→30；§7.2 标题 28→30、表清单加入该表、正文 29→30、新增第 30 张的说明块；§7.4 增加第 30 段
  DDL；§7.5 旧库说明 28→30。**§28.3 原计划的 `port_remediation` 顺延为第 31 张**（仍未建）。
  `AGENTS.md` 不用改：它只记「第 29 张是 `topology_node_layout`」，这句仍然成立。
  增量脚本 `sql/dm8/019_status_rollup_state.sql` 与 `models.py` **随容量第 2 步落地**，本轮不建。
  **（17:55 复核后收窄：该表降为「2B-2 条件触发」才建——实测维护耗时的大头是 13,013 次逐桶 SELECT，
  一次读回就能解决，不需要标记表。规格里的 DDL 保留不动。）**
- **告警通道维持 API-only**：V7 §27 开头补一句「有生产端点之前不排前端页面（C4）」。
  理由：`alert_channels` 当前仍是 0 行，先解决「有判据没出口」；给一条没人收的通道加配置界面
  只是把空转做得更好看。计划 §7 的范围边界同步改写，C4 从「待拍板」变为「明确不做」。
- **`P` 逐台化等 P2 读数**：本轮**零代码**。当前真实间隔中位 160s 对线 150s 是踩线，且这个数
  是在维护任务抢走 7~10 个采集槽的前提下拿到的；现在送拍等于把踩线当有余量。

**同步改的计划文件**：`test/2026-11-04-next-steps-plan/` 的 §5.3（标记放哪改为已拍板 A）、
§7（范围边界）、§12（拆成 12.1 已拍板 / 12.2 仍需拍板）、§16（自检补拍板落点）、`NOTES.md`
（「是否已回写 V7」由「没有」改为「部分回写」，并写明哪部分是设计决定、哪部分仍等读数）。

**范围**：只改 V7 与 `test/2026-11-04-next-steps-plan/` 的文档；**未动代码、未建表、未连设备、
未改运行参数、未跑单测**。V7 改后已跑 `test/2026-11-03-v7-dedup/dedup_check.py --max-diff-blocks 9`
（默认预算 8 是上一次单点回写的口径）：**9 个差异块逐块确认为本次有意改动**、7 条「HEAD 有而
工作区没有」的行全部是被替换的旧版原文，其余判据全过，退出码 0。

### 2026-11-04 17:16:46 — 制定下一步开发计划 `test/2026-11-04-next-steps-plan/`（纯计划；未改代码、未连设备、未回写 V7）

**起因**：用户要求根据 2026-11-04 17:05 复核后的「下一步建议」制定开发计划。
计划把顺序固化为 **P1 止血 `-6403` → P2 维护任务隔离 + 增量滚动 → P3 批量写**，
P4 告警通道、P5 看板尾巴并行，P6 人工/现场不占工程日，P7 二期只做一台金丝雀。

**计划里三条有代码依据的判断**：

- `-6403` 根因是 `collect_worker._fill_arp_ips()` 按 ARP 行序**逐条无锁更新** `device_ledger`；
  全仓只有它写 `ip_observed_at`，报错 SQL 与它一致。修法是「一次取、按 `mac_address` 排序
  `FOR UPDATE`、内存批改」+ `poll_switch_task` 对 `-6403` 最多重试一次；两次都失败要写一条
  `task_runs`（现在整台回滚且不留行，界面与「没采到」无法区分）。
- 维护耗时在库里读不出来是**故意的**：`status_rollup.run_maintenance()` 把 `now` 同时当
  `started_at` / `finished_at`，注释还写「耗时没有意义」；`alert_digest._record()` 同。
  P2 第一步是加真实起止并观察一个周期，**先量后改**——否则可能优化了 1h 而大头是 cleanup。
- V7 §27.2 原文写摘要「不新增队列、不新增 worker」，P2 要给维护任务单开 `maintenance` 队列
  与 unit，这一句必须同步改；§11.1 的 systemd 从三 unit 变四 unit。
  `status_service.SCHEDULE_STALL_GRACE_SEC=180` 的注释依据（「维护 103.8 秒」）也已过期，
  P2 要改，但**不要把阈值调大**——它是用来抓「派发器没投轮」的。

**待拍板项**（计划 §12）：回填标记用新表 `status_rollup_state`（推荐）还是 `switches` 加列；
告警通道前端页是否提前；`P` 逐台化等 P2 读数；二期金丝雀范围；A4/A5 分批方式。

**范围**：只新增 `test/2026-11-04-next-steps-plan/` 下的计划与 NOTES；**未动代码、未动 V7、
未连设备、未改运行参数、未跑单测**。

### 2026-11-04 17:05:56 — 复核进度评估的「下一步建议」：更正一处口径错误并重排优先级（纯评估；未改代码、未回写 V7）

**起因**：用户要求复核 `test/2026-11-04-progress-review/` 的下一步建议是否恰当、正确、完善。
复核中**发现本文件 16:46:42 那条自己写错了一处**，按「不静默改结论」的约定在此显式更正。

**★ 更正：把「年龄」当成了「间隔」。** 16:46:42 条目写的「采样间隔中位 **94.5 秒** < `P=150`」
取的是 `switch_status.observed_at` 的**年龄**；年龄是锯齿（上一轮时刻到现在），天然比间隔小。
按 `task_runs` 逐台相邻两次 `collect_switch` 重算（近 3 小时、77 台、3,948 个样本）：
**中位 160.0 秒、p90 335.3 秒、max 1,618.9 秒**。因此容量结论从「达标」改为
**「踩线，没有余量」**（160 = `P` 150 + 10 秒派发粒度）。**判容量一律用间隔，不用年龄**；
年龄只能回答「页面上的心跳有多旧」。原条目已就地标注，不删原文。

**复核新拿到的一手读数**（只读）：

- **`-6403` 死锁近 12 小时 32 次**（最新 16:42:42），对照 8,026 条成功 `poll_switch` 约 0.4%；
  每次**整台回滚且 `task_runs` 不留行**，界面与「这台没采到」无法区分。代码无重试、无排序加锁。
- **10 个 prefork 进程 `MemoryCurrent` 合计 3.4 GB**（每进程约 300 MB，`MemoryMax=infinity`），
  为改造方案预估（150 MB/进程、1.5 GB）的两倍。
- **`netpulse-enforce-worker.service` 实测 `inactive`**，`ENFORCE_DISPATCH` 默认 `inline`
  （`collect_worker.py:1032`）——切 `celery` 前必须先起该 unit，否则决策进无人消费的队列。
- **达梦 `:5236` 已建立连接 17 条**（`ss`）；连接池上限 10×14=140 属推算，**未验证**。

**建议顺序改了**：① 先止血 `-6403`（小改动、防静默丢台，且必须先于改写入路径）→
② 容量第 2 步（维护任务独立队列 + 增量滚动 + 维护耗时进 `task_runs`）→ ③ 容量第 3 步（批量写，
**须保留写放大三条判据**）→ ④ 告警通道（**投产端点归业务方**，不是纯工程）→ ⑤ A4/A5 人工复核
（是**扩面**门槛，不是「二期唯一门槛」；与 §28 合并须 D7 先拍）→ ⑥ 现场窗口（**A1 前先把「一轮内」
改成「该台自己的 `due`」**，逐设备排程下已无「轮」）→ ⑦ 判据 6 旧后端分支 + 新容量下重做 24h 收口 →
⑧ `P` 逐台化送拍板（**不再写「容量前提已满足」**）→ ⑨ 二期投产前置 → ⑩ B1/B2/B3 不动代码。

**新增缺口条目**：C9 进程数 vs `W` 的启动一致性自检；C10 §26.9 判据 6 旧后端分支；
C11 新容量下重做判据 2/3 的 24h 收口；E1 `enforce` 队列消费者、E2 §23.5 缺口 3、
E3 固件覆盖 71/77 是**能力边界不是待办**。

**范围**：只改 `test/2026-11-04-progress-review/` 下的评估与 NOTES；**未动代码、未动 V7、
未连设备、未改运行参数、未跑单测**。落点仍定在容量第 2 步实施时回写 V7 §2.5.2。

### 2026-11-04 16:46:42 — 新增进度评估 `test/2026-11-04-progress-review/`（纯评估；未连设备、未改代码、未跑单测、未回写 V7）

**起因**：用户要求评估开发进度。距上一轮（`test/2026-11-02-progress-review/`）只隔两天，
但那两天有 8 个提交、其中 `1616676`（prefork + 引擎复用）与 `ddf493e`（写放大三项）
改了采集的运行形态，所以按整轮口径重做一遍实盘。**全程只读**：只读 SQL + `systemctl`/`journalctl`
+ 复用 `test/2026-11-04-capacity-plan/probe_after_deploy.py`；**没有在同一库上跑批量写**（§4.3.8）。

**完成度结论**：P0 约 90%、一期约 99%、**二期 80% → 85%（+5）**、三期约 45%。
**这 5 分是「恢复」不是新增**：11-02 撤它的原话是「常驻采集补齐稳定轮次」被实测推翻
（1463 轮里 1405 轮 77 台全失败），而今天这条重新成立——近 20 分钟 569 条轮询、562 条 `ok`，
采样间隔中位 **94.5 秒 < `P=150`**（**口径错误，2026-11-04 17:05 更正：94.5 秒是 `observed_at` 年龄，
真实间隔中位 160.0 秒、属踩线；见上一条**），`due` 积压从上午的 74/77 逾期降到 1~8 台。
**投产侧一格没动**：`ENFORCE_MODE=off`、逐台投产 0 台、生产 `apply` 0 次、§23.5 缺口 3 未做。

**本轮新增两条一手事实，都没写进 V7**（没有改前/改后对照，写进规格等于把一次读数当永久结论；
**落点定在容量第 2 步实施时回写 §2.5.2**）：

1. **`status_maintenance` 在 prefork 下从「次要」变成「主线」**：`journalctl` 近 6 小时实测单次
   **4,020 / 5,372 / 5,909 秒**，beat 每 600 秒投一次，而 `celery_app.py:35` 仍把它路由到
   `collect` 队列 → 按工时常驻约 **7~10 个槽**，等于 `--concurrency=10` 的全部并发。
   所以「采样间隔达标」是在维护任务持续抢槽的前提下做到的；不做第 2 步，加设备、降 `P`、
   `P` 逐台化都会先撞这堵墙。**这就是评估给出的第一优先工程项。**
2. **维护类任务的耗时在库里读不出来**：`task_runs` 里 `status_rollup_1h` / `_1d` / `status_cleanup` /
   `alert_digest` 的 `started_at == finished_at`（逐条核过），库里算出的耗时**恒为 0**；
   `message` 的 `"hours": 169` 说明 1h 滚动**仍在全量重算 7 天 × 77 台**。
   「静默 0」与「真的很快」返回值一样——第 2 步要把这条一并修掉。

**一个正向读数**（写放大三项生效的验证）：`detection_events` 近 30 分钟 5,219 行里
**`mac_flap` 为 0 行**，而改造前 24 小时是 **289,845 行、占全部事件 73.3%**（`settlement.py:330`
附近注释与 11-03 留档）。这条同时是**准入正确性**证据——干道 MAC 不再把接入机上的终端冻结成
`mac_flap`。**口径提醒**：近 24 小时的总数 227,424 不能当写量基线，窗口里混着改造前的洪峰
（11-04 00 时段单小时 76,323 行），当前速率要用近 30/60 分钟口径。

**人工侧完全停滞**（负面，须与 +5 一起读）：近 5 天 `audit_logs.action='port.role'` **新增 0 条**，
`user 口 + 有终端 + 未确认` 停在 **643**（10-30 为 641）；`topology_node_layout` **仍 0 行**
（§24.7 闭环从未真走）；`alert_channels` **仍 0**、`alert_digest` 近 12 小时**全部 `skipped/no_channel`**
（其中 11 次 `events≥1`，最多 15 条）——11-02 那条「有判据、没出口」原样未动。
三条人工门禁（断电判据 / Visio 签收 / UDP-162）**一条都没排**。

**顺带记一笔待查**（不是结论）：告警页取最新 200 条，而当前写量约 6.3k 行/小时 →
**窗口只覆盖最近约 2 分钟**，`detection_events` 的保留策略与信息密度要单独评估。

**未回写 V7、未改任何代码或运行参数。** 详见 `test/2026-11-04-progress-review/`（正文 + `NOTES.md`）。

### 2026-11-04 16:00:58 — 修好四个死了三周的校验脚本；一个聚合口脚本的断言是假的；并发单测不再按绝对秒数判

**起因**：全量回归时发现四个前端脚本一直红着。逐个查下去，问题不在断言，
**在于没人跑**：单跑一条时那行 `ENOENT` / `exit=2` 很容易被当成"环境没准备好"划过去。

**(1) 三个脚本的仓库根写死成 `D:/test/NetPulse`（Windows 时代）**——迁到 Linux 后一跑就
`ENOENT`，而报错看起来像"某个功能没了"：

| 脚本 | 死的后果 |
|---|---|
| `test/2026-10-14-comma-ip-list/check_split.js` | 「批量登记不能把点列表合成区间」这条规则 16 条断言，从迁机起没人守 |
| `test/2026-10-26-location-aggregate/check_port_guard.js` | 聚合口护栏 3 条 |
| `test/2026-10-26-port-shutdown/check_port_status.js` | 端口状态列 13 条 |

改成按脚本位置反推仓库根（ESM 那个用 `fileURLToPath(import.meta.url)`）。修完立刻
16 / 3 / 13 全过。

**(2) `check_port_guard.js` 修好路径后"全绿"，但绿是假的**——反向验证才看出来：

- 第 [1] [2] 条只查源码文本里有没有 `Eth-Trunk`，而那段代码里正好有一句注释
  「MAC（2895 的 **Eth-Trunk1** 上是 248 个）」——**注释把断言喂饱了**；
- 第 [3] 条**在测试里又抄了一份正则**再做断言，`app.js` 那份删掉也不会红。

实测：把候选排除分支改成 `if (false) return false;`，脚本**依然 3/3 全绿**。
已重写成把 `app.js` 里的真函数抠出来跑（`new Function` + 真行数据），7 条；
夹具**特意反着设**（聚合口那条给 `link_type: "access"`，即给它"成为用户口的一切条件"，
只留名字这一个差别），否则它会因 `link_type === "trunk"` 被排除、断言照样通过。
三条反向验证：排除分支失效 → 红 3；`suggestionText` 分支失效 → 红 2；正则漏 `Vbdif` → 红 2。

**(3) 两个 UI 脚本改为环境不具备时报 SKIP**。`2026-10-12-device-verify` 的
`check_stale_probe.js` / `check_switches_page.js` 要 `:8080` + `:9222` CDP + token，
缺一样就 `ERROR: fetch failed` + `exit 2`——与"断言失败"长得一样。加 `preflight()`：
缺 token 或 `:9222` 不通 → `SKIP` + `exit 0`；断言失败仍 `exit 1`。
`2026-10-28-port-viz-eval/pp_contract_check.js` 同理：原来 `if (!token) exit(2)` 写在
离线段之前，把"模板编译 + 5 条合成判据"一起跳过了；现在离线段无条件先跑，
没 token 只 SKIP 联机段。

**(4) 后端 `test_collect_concurrency` 的墙钟断言在负载下必红**。原来是
`assertLess(elapsed, 0.5)`（40 台 W=8）。回归时它报 `0.60s`——而那一刻机器上正跑着
10 个 prefork 采集进程：**红的不是"并发没生效"，是机器在忙**。绝对阈值把环境噪声与
真退化混成同一个信号。改成**同一进程内先量一遍同负载的串行耗时，再比比值**
（`elapsed < serial * 0.75`；真并行约 1/W，退化成串行约 1.0，两边随忙闲一起缩放）。
两处（`WorkerPoolTests`、`SideBlobTests`）都改了，连跑三次稳定。
反向验证：让峰值照旧是 8、但活被锁串起来 → `0.85s vs 串行基准 0.83s` 红，
报错自己说清了"比值没降下来"。

**(5) 新增 `scripts/run-regression.sh`**：`[all|fe|be]`，一条命令跑完前端静态校验 +
后端 `unittest discover`，三态收口 **OK / SKIP / FAIL**，SKIP 单独计数并在结尾提示
"SKIP 不算通过"。约定写进 `AGENTS.md`：脚本不许写死仓库根；环境依赖脚本要 preflight；
断言要真跑代码而不是查源码文本；墙钟断言不许写死绝对秒数。

**回归结果**（`scripts/run-regression.sh`）：

- 前端 9 个文件 **OK**、3 个 **SKIP**、**0 FAIL**，合计 174 条断言；
- 后端 `unittest discover -s tests -t tests` → **957 项全过**；
- 反向验证另做了 6 处变异（详见各 `NOTES.md`），都真会红。

**顺带修**：`test/2026-11-02-alert-box` ⑥c 早在 15:33 那次已修（夹具缺 `reach_state`）。
**遗留**：`test/2026-10-12-device-verify/probe_*.js` 里还有一批 `D:/test/NetPulse`，
但那些是**一次性的真机探针**（写死设备 IP、要 SSH/SNMP 现场），不参与回归，未动。


### 2026-11-04 15:33:00 — 设备状态页加 30 秒自动刷新（原先只有手动刷新，且时间冻结）

**问题**：`frontend/static/app.js` 全文没有任何 `setInterval` / `setTimeout`，状态列表只在
「进页面 / 点刷新列表 / 重登」时拉一次。更麻烦的是 `heartbeatText()` 用 `Date.now()`
在渲染那一刻算、`age_sec` / `freshness` 是服务端请求时算好下发的快照——页面开着不动，
那一行一直写「40 秒前 · 新鲜」，实际早已过期。**数字看着是活的、标签还断言「新鲜」**，
比单纯显示旧数据更容易误导；用户 2026-11-04 上午看到的「大量设备采样过期」里，
有一部分就是这样读出来的旧快照。

**改动**：

- `loadStatus({silent:true})`：静默刷新**不置 `statusLoading`**（否则整张表每 30 秒
  被 loading 遮罩闪一下）；成功时记 `statusAutoAt`、失败计数归零。
- `shouldAutoRefresh()`：判据抽成纯函数——在状态页 **且** 前台 **且** 上一次已返回。
  后台标签页不拉，切回前台立刻补一次（`visibilitychange`）。
- `statusAutoTick()` 同时刷新全局停摆横幅（`loadFreshness`）：列表新、横幅还挂着
  「停摆 30 分钟」会让人以为列表也不可信。
- **失败必须可见**：`statusAutoFailed` 连续计数 + 标题栏「自动刷新连续失败 N 次 ·
  数据停在 14:32:10」。静默吞掉的话，「停在 14:32」与「此刻就是这样」长得一样。
- `syncOpenDetail()`：抽屉开着时只搬实时字段（状态 / 新鲜度 / `age_sec` / 可用性 /
  负载），**不覆盖**已加载的时间线、最近事件、不可达时段。
- `setInterval` 在 `onMounted` 注册、`onUnmounted` 清掉——这个 setup 会一直活着，
  漏掉注销就会在别的页面上继续偷偷拉接口。

`V7 §26.3` 补「读取侧的 30 秒自动刷新」一节，明确它与两种手动刷新的区别
（纯读、不打设备、不过轮次锁）。

**测试**：`test/2026-10-30-status-list/test_status_list.js` 21 → **31 项**。新增一节
「30 秒自动刷新」，含两条**夹具 / 测法上的自我修正**：

1. 第一版把 `async` 函数塞进同步的 `check()`，断言全在 `await` 之后跑，`check` 早就
   记成 PASS 了——改成 `checkAsync` 并等完再出结论；
2. 只看 `await` 之后的 `statusLoading` 抓不到「静默刷新也开过遮罩」（`finally` 已复位），
   改成**在 fetch 发出的那一刻采样**；抽屉那条第一版拿 `rows[0]`（恰好 online），
   「不合并」也能通过，改成挑非 online 的行并先断言夹具前提。

三条反向验证都做过：放开判据 → 2 条红；静默也置 loading → 1 条红；断开
`syncOpenDetail` → 1 条红。静态文件即时生效，**不需要重启后端**（已用 `curl /app.js`
确认线上已是新版）。

---

### 2026-11-04 15:04:44 — prefork 上线跑通：单台中位 66.4s → 9.4s，采样间隔 87.6s

`scripts/deploy-worker-prefork.sh` 已由运维执行（unit 换 `--pool=prefork --concurrency=10
--max-tasks-per-child=100`、`W` 19 → 10 走 `confirm_replicas` 带审计），随后重启了
`netpulse-api`（前后台同一进程）与 `netpulse-beat`。**worker 没再重启**——它 14:54:36
已经带着新代码起来，再重启一次等于白丢一次温关机。

实测（`test/2026-11-04-capacity-plan/NOTES.md` §8.8）：进程 11 个；`fetch+side` 中位
**8.2s**（改前 58s）；8 分钟 199 条轮询 `timeout` **0 条**；`observed_at` 年龄中位
**87.6s**（改前 632s）；`lldp_neighbors.collected_at` 最新一条距取样 46 秒，旁路列在写。
同档位组合前后对比 T0 20.7s → 2.6s（8.0×），**档位分布形状不变**，说明降频节奏没被改动。

#### 两条要带走的经验

**① 定量脚本必须显式统一时区。** `task_runs.started_at` 与 `switch_status.observed_at`
存的是 UTC，DM 的 `sysdate` 是本地时间（东八区）。第一版探针用 `sysdate - observed_at`
算年龄、用本地时间取窗口，得出「近 20 分钟 0 条任务、采样已停 8 小时」——**全是时区**。
新增 `test/2026-11-04-capacity-plan/probe_after_deploy.py`（只读），两边统一走
`datetime.now(timezone.utc)`，并把这条写进脚本注释。

**② 换并发模型带出一个新的 DM 死锁，属第 3 步。** `[CODE:-6403] 死锁` on
`UPDATE device_ledger SET ip_observed_at=?`：threads 模式共用一个进程、Session 串行时
看不到，10 个真进程并发才出现。10 分钟 2 次（约 1%），后果是整轮回滚、`task_runs`
一条不留——看板上与「没采到」长得一样。第 3 步一并处理（按 `switch_id` 排序加锁或
对 `-6403` 重试）。

---

### 2026-11-04 13:11:31 — 容量第 1 步：采集引擎复用 + worker 换 prefork

**根因**（见 `test/2026-11-04-capacity-plan/NOTES.md`）：SNMP 走表是纯 Python CPU
（ASN.1 编解码 + `SnmpEngine()` 构造 635 ms/个），`--pool=threads` 下全被 GIL 锁在单核。
6 台并发走 T0 三列的加速比只有 **1.28×**，外推 19 并发单台约 62 秒，
正好撞 `COLLECT_TIMEOUT_SEC=60` → 旁路列整块被丢、MAC 段大面积 `terminal=timeout`。

改动两半，缺一不可：

**① 引擎复用**：`walk_column(engine=None)` 新增引擎参数；`snmp_walk.open_engine()`
在**同一个 `asyncio.run`** 内共用一个 `SnmpEngine`（跨 loop 复用是未定义行为，
所以复用范围正好是「一台设备一轮」）。`collect_columns._walk_side` 与
`snmp_source.MacSource._walk` 各自持有。**默认 `engine=None` 时行为与此前完全一致**。
`supports_engine()` 按签名决定「要不要传」——注入式假 walk 不接受 `engine=`，硬塞会 TypeError。

真机实测（848）：19 列 **24.84s → 7.11s（3.49×）**，T0 三列 3.18s → 1.36s（2.34×），
逐列行数与 `completed` 全部一致。

**② `--pool=threads --concurrency=19` → `--pool=prefork --concurrency=10`**
（`scripts/systemd/netpulse-worker.service`）。prefork 子进程各自独立解释器与 GIL，
实测 10 台并发 **7.16×**（串行 45.3s → 墙钟 6.32s），同一台并行/串行结果一致、零残表。
`--max-tasks-per-child=100` 每 3~4 小时回收一次子进程（在任务之间回收，不影响在跑的那台）。

**`W` 必须与进程数对齐**（`configured_workers` 19 → 10，走 `confirm_replicas`、带审计）：
派发器按 `room = W − inflight` 认领，`W` 大于实际进程数会让多出的任务在 broker 里排队、
`inflight` 租约到点被 `reap` → 重复派发。

**`worker_process_init` 清 Redis 客户端**（新增 `host_lock.reset_clients()`）：
`redis_client()` 是模块级缓存，fork 后 10 个子进程继承同一批 socket，往同一连接上写
就是 Redis 协议错乱（偶发 `ResponseError`/半条响应，**只在并发起来后才出现**）。
线程池模式没有这个问题，**这是换并发模型引入的新前置条件，不是修旧 bug**。

**不做 transport 复用**：只多 12% 收益（7.11 → 6.26 秒/19 列），却要引入
「transport 必须与 credentials 的 IP 匹配」这条隐含约束。留到第 3 步。

#### 顺带修掉：桥端口映射永远对不上（`snmp_source._bridge_map`）

返回 `{tail: int(value)}`，但 `walk_column` 给的 oid 是**完整 OID**，而
`_decode_rows` 拿 `dot1dTpFdbPort` 的**值**（桥端口号）来查 → 永远对不上 → 每一行都落
`bridge_port_unmapped`、整台按采集失败记，报错文案还像是设备问题。

**没被踩到的原因**：库里 77 台全是 `snmp_l2mam`，不走 ③BRIDGE 阶梯。
**测试没抓到的原因**：`tests/test_mac_source.py` 对 FDB 列用 `full()` 拼完整 OID、
对映射列却给了裸尾段——假 walk 与真 walk 契约不一致，正好遮住。
真机实测确认 `walk_column` 返回 `1.3.6.1.2.1.17.1.4.1.2.1` 这类完整 OID 后，
按正确契约修夹具并改 `_bridge_map` 剥前缀。

#### 测试

新增 `backend/tests/test_engine_reuse.py`（6 条），钉**接线**不钉收益。核心一条：
**复用进来的引擎不许被 `walk_column` 关掉**——关了同一轮后面几列全废，
症状只是「后面几列 0 行」，会被当成设备问题查很久。
三条反向验证做过（去传参 / 无条件关引擎 / 改回旧 bridge map），各自 1~2 条变红。
回归 132 条全绿。

**部署尚未执行**：`/etc/systemd/system/netpulse-worker.service` 的覆盖需要 root
（本机无免密 sudo）。已写 `scripts/deploy-worker-prefork.sh` 把「换 unit + 改 `W` + 重启」
绑成一条命令（`sudo bash scripts/deploy-worker-prefork.sh`），因为 `--concurrency` 与 `W`
只改一处会落进「重复派发」或「进程空转」两种坏状态。
**在此之前线上仍是 threads 19，只拿到引擎复用的那部分收益**；`W` 已临时恢复为 19 与之对齐。

### 2026-11-04 11:55:00 — 采集加阶段计时（容量整改第 0 步）

`poll_switch` 新增七段计时：`pre / fetch / settle / persist / side / status / events`，
随 `task_runs.message.phase_sec` 落库；`record_poll` 同步透传。

**为什么非加不可**：`task_seconds` 只给总数，容量问题定位全靠猜，而且已经猜错两轮
（先怀疑数据库往返、再怀疑连接池，实测并发下 `select 1` 仍是 6~7 ms，都不是）。
加上之后第一次读数就推翻了两者——**fetch 70 秒 + side 60 秒 = 85%** 全在 SNMP 走表。

**键名是契约**：`test/2026-11-04-capacity-plan/` 下的容量脚本按这些键聚合，改名等于历史断档。
成本是一次轮询多几个 `time.monotonic()` 差值，无 I/O、无分配。

同批实测结论见 `test/2026-11-04-capacity-plan/NOTES.md`（含 GIL 并行度、写放大、
维护任务抢槽三组基准）：**`--pool=threads --concurrency=19` 下 SNMP 走表的并行加速比只有
1.28×**，19 并发时每台旁路走表正好撞 `COLLECT_TIMEOUT_SEC=60`，列被整块丢弃。
**改代码前请先读那份方案**，只调并发数会让情况更差。

- **2026-11-04 11:08:33** **设备状态页把「设备在线」与「采样过期」拆成两个维度：采样过期不再盖掉在线状态**
  - **现象与起因**：用户报「大量设备最后心跳在 5~10 分钟前，整屏显示采样过期」。核对运行期：`netpulse:collect:due` 77 台里 **74 台逾期**（最老 611 秒），这是采集侧容量问题（写放大改造 08:36 才全网生效，`P`/`W` 尚未重定）。但界面把它表达错了——`status_service._row` 的派生链是**互斥**的（停摆 > 停采 > 未配置 > 采样过期 > 状态本身），优先级 4 的 `stale` 把 `state` 整个盖掉，于是**运维读不到「这台到底在不在线」**，而这两件事的成因与处置完全不同：采样过期查采集侧（`P`/`W`/写放大/派发积压），不在线查网络侧（关机/断网/ACL/community）。
  - **后端**（`status_service.py`）：新增两个正交字段——`reach_state`（`online`/`snmp_down`/`unreachable`/`unconfigured`/`paused`/`never`，即最后一次采样的结论，**不因陈旧而改变**）、`freshness`（`fresh`/`stale`/`never`，判据仍是 `now - observed_at > 停摆阈值`），外加 `age_sec`（距上次采样秒数，`null`=从未采样）。`display_state` / `state_label` **保留**（旧前端、既有筛选与 `counts` 仍在用），但**新界面不再用它画状态列**。`summary` 增加 `reach_counts` / `fresh_counts` / `fresh_labels`（计数仍由服务端算，前端不做算术，同 D15）。`note` 的两条判据从 `display` 改为 `reach`——采样过期时「ICMP 未启用」「本轮采集失败」这两条线索以前会被 stale 吞掉，现在照常出现。`switch_detail` 增加 `stalled`，供抽屉与列表用同一条规则去饱和。
  - **前端**（`index.html` / `app.js` / `app.css`）：状态列按 `reach_state`、**新增「采样」列**（`width=150`，`stale` 时写「采样过期 N 分钟」）；过期时状态列并排显示「数据 N 分钟前」（`age_sec`，服务端下发）；汇总条拆成「设备状态」「采样」两行；状态下拉只列设备侧六态，新增独立的「只看采样过期」开关；「只看异常」改为两维任一异常（**允许出现 `online`/`paused`，只要它采样过期**）。
  - **D16 那条判据不变，只换实现**：原来靠「把行改成采样过期」阻止红色误导排障方向；现在改为**停摆时状态列去饱和**（`st-muted`）——文字照实写，颜色只表达「此刻要不要动手」。**列表行、汇总条、详情抽屉三处同一规则**，都用服务端下发的 `stalled`（`summary.stalled` / `row.stalled`）判，不各判一套。采样列用中性琥珀，不借「网络不可达」的红（与「抖动」用紫同一条颜色预算）。
  - **契约自检**（D17）：`reach_state` / `freshness` 加入必检项，缺了就整块不画并点名——**不许静默退回 `display_state` 画状态列**，那等于让这次要修的形状悄悄回来。
  - **测试**：新增 `backend/tests/test_status_split.py`（9 条，纯函数喂假对象，不连设备/达梦），其中 `test_a_stale_but_online_switch_stays_online` 与 `test_a_stalled_whole_network_does_not_flip_reach` 是核心；`test/2026-10-30-status-list/test_status_list.js` 夹具改为两维形状（47 台，采样每 5 台一台过期，保证存在「在线但过期」行），从 21 条扩到 **24 条**，新增「采样列排序」「只看采样过期」「同一行两个字段并存」三条。**两条反向验证都做过**：把 `reach` 在 stale 时改回 `stale` → 后端 4 条红；把 `statusIsAbnormal` 去掉 freshness 条件 → 前端 1 条红。恢复后后端 15 条（含 `test_app` 6 条）与前端 24 条全绿。
  - **文档**：V7 **§26.3**（新增 2026-11-04 修订段：两个正交维度、D16 换实现、回归用例）、**§26.7**（状态列序、筛选来源、「只看异常」的两维口径）。AGENTS 无需改——它记的「停摆时不许出现 77 台同时离线」仍然成立。
  - **未做（明确遗留）**：① 本次只改展示口径，**没有解决积压本身**（74/77 逾期是容量问题，见 11-04 上午的周期评估）；② 新登记设备不进排程的补种缺口仍未修；③ 后端进程需重启才生效（静态文件立刻生效）。

- **2026-11-04 09:47:36** **修掉「worker 重启即永久掉台」：`Scheduler.reap()` 把 Redis 的 bytes 当字面量用，过期 inflight 永远回收不掉**
  - **现象**：`switches` 2819 / 2822 / 2824 从 **2026-11-03 16:39** 起再没被采集过，`collect_paused=0`、`is_active=1`、`vendor=huawei`，配置上没任何理由停。三台在 `netpulse:collect:inflight` 里挂着已过期十几小时的租约，`due` 分数停在 16:35，每 10 秒的派发跳都把它们过滤掉（在途），`claim` 永远返回 `CLAIM_INFLIGHT`。
  - **根因**：`reap()` 里 `sid = str(raw)`。`redis_client()` **没开 `decode_responses`**，`zrangebyscore` 返回 bytes，`str(b'2822')` 得到字面量 `"b'2822'"`——`hget` 查不到（走「token 已不在」分支），`zrem(INFLIGHT_EXP_KEY, "b'2822'")` 也删不掉（成员名是 `"2822"`）。这一跳既不报错也不改状态，每跳重复一次，**静默空转**。同样的写法在 `float(str(value)...)` 上还会把租约解析成 0.0（靠「只遍历已过期条目」侥幸不出事），一并改掉。
  - **触发条件**：worker 重启/任务丢失时正在跑的那批台。2026-11-03 16:39:39 一次 restart 正好有三台在途（claim 16:39:19~16:39:59），任务被杀后没人 `finish` → 三台永久掉出轮询。**这是系统性缺陷，不是三台的偶发**：此后每次重启都会丢失当时在途的那一批。`seed_if_empty` 兜不住——它只在 `due_total()==0` 时补种，而 `due` 里 77 个成员一直都在。
  - **修复**：新增 `_text()` 统一解码 bytes/str，`reap()` 的 `sid` 与租约解析都走它。**不要改成给 `redis_client()` 开 `decode_responses`**：锁与旁路列还有别的调用方按 bytes 写（`host_lock` 的 Lua 比对、`inflight_ids` 的 `int(item)`），全局改编码是把一个局部 bug 换成一片兼容性风险。
  - **测试为什么没抓住**：`test_collect_schedule.py` 的 `FakeRedis` 返回 str，真 Redis 返回 bytes。新增 `BytesRedis`（读接口返回 bytes）+ `test_expired_inflight_is_recovered_with_bytes_client`，**旧代码在这条用例上必红**。
  - **运维动作**：三台残留键已按「租约已过期 + token 仍是旧值」原子归位（`HDEL inflight` / `ZREM inflight_exp` / `ZADD due now`），worker 09:42:06 重启加载修复；重启后 `reaped` 恢复工作、无新增过期条目。**判据**：`zrangebyscore netpulse:collect:inflight_exp -inf now` 恒为空。
  - **测试**：`tests/test_collect_schedule.py` 新增 1 条（bytes 形状），15 条全 OK；`tests/test_collect_beat.py` 20 条全 OK。

- **2026-11-04 08:52:32** **执行「降低逐设备轮询写放大」修订版计划：任务 0~3 落地并全网生效（08:36 起），任务 4 依测量决定不做；顺带修掉一条准入正确性缺陷**
  - **任务 0 先归因，结果推翻了两条计划假设**（脚本 `test/2026-11-03-per-device-write-amplification/measure_write_amplification.py`，只读；留档见同目录 `NOTES.md`）：
    - **放大的主体不是 `unauthorized`，而是 `mac_flap`**——近 24 小时 `mac_flap` **289845 行（占全部事件 73.3%）**，`unauthorized` 只有 51853 行（13.1%）、`uplink_only` 29334 行（7.4%）；`switch_ports.mac_count` 口径下**终端口 700 个 MAC / 非终端口 20160 个，非终端承载 96.6%**。所以原计划当成"另一半"的任务 3 对写入率贡献很小，**真正的大头是审核时以 P0-4 加进去的窗口那条**——它同时是性能项与准入正确性项。
    - **「持锁窗口 = poll − mac」量不出来**：`record_poll` 的 `message` 里**没有 `mac_seconds` 这一列**，只有 `poll_length_sec` 与 `side_seconds`；只能用 `poll − side` 当上界（中位 60.9s / p90 269.8s）。
    - 另记一条**成立且可复用的代理关系**：`ledger_updated` ≈ 真实 UPDATE 数，因为 `persist_switch` 每行都写 `last_seen = now`（值必变 → SQLAlchemy 必发 UPDATE）。
  - **任务 1（台账只写终端位置）**：`settlement.settle_switch` 新增 `terminal_only` 形参与跳过支——本轮在本台**一个终端位置都没有**且**该行不归属本台**时不建行、不改行、不写 `appear` 历史，改为累加 `SettleOutcome.ignored_non_terminal`（进 `task_runs.message.settle`）。**`unauthorized` 事件一条不少**（AGENTS「告警照常产生」），`switch_ports.mac_count` / `suspect_cascade` 仍按全部 sighting 数。**P0-1 硬判据落地**：位置在本台的行即使这一轮只在干道/上联被看到，仍照旧复位 `miss_rounds=0` 并刷 `last_seen`（`P=150` 阈值 3 轮，收错就是把在线终端写成离线）。`persist_switch` 的锁集合改成「终端 sighting ∪ 结算要写的行」的并集——**用并集而不是各自的谓词**，否则一侧宽一侧窄会走进「行在库里却当新行插入」→ 撞 `mac_address UNIQUE` → `LedgerRace` 把整台这一轮白跑掉。settle 侧事件现在把 `reason` 写进 `detection_events.detail`（以前只能靠 `switch_id IS NULL` 反推）。
  - **任务 2（2×P 抖动窗口只记终端位置）**：`collect_worker.remember_sightings` 加 `terminal_only`，判据**只复用 `terminal_places` 这一处**。**这条修的是准入缺陷不是性能**：改造前核心机 `Eth-Trunk1` 上看到的每个 MAC 都会让接入机把它判成 `mac_flap`——不改位置、不出 `unauthorized`、不投递阻断，而汇聚机每 150 秒续窗口、300 秒内永不失效。这是 W3-4（2026-10-26）在整轮里修掉的形状被 2026-11-03 逐设备化重新引入，**对照用例 `test_dm.py::test_a_trunk_port_does_not_take_the_location` 只走整轮 `settle()`，所以 741 条单测全绿也看不见**。实测生效证据：flap 窗口单键成员 **中位 8 / p90 19 / 最大 19 → 中位 1 / p90 1 / 最大 1**，`mac_flap` 写入率 **1127 行/分钟 → 20 行/分钟（近 8 分钟为 0）**。
    **撤销的旧动机**（显式写明）：2026-11-03「窗口记全部 sighting」的写法被本条取代；随之而来的一条**有意行为变化**是「搬到全网都只在干道可见」的终端恢复推进 `miss_rounds`（3 轮后 `offline`）——它已经不是任何接入口上的终端，这一条写进 V7 §4.5。
  - **任务 3（`unauthorized` 按小时去重）**：新增 `netpulse/event_dedupe.py`。settle 侧与决策侧**各一把键**（合成一把会把判定侧整行吃掉，运维就看不见「为什么这条没发下去」）；**非终端那类事件的 `switch_id`/`port_ifindex` 是 `NULL`**，键里改用「本轮轮询的 switch_id + reason」当槽位，否则所有台塌成同一把键、跨台互相吞。TTL 3600 秒（与 `alert_digest.DEDUPE_TTL_SEC` 同值，两处不共享常量、改一处必须两处一起改）。**两条时序判据**：占键在 `persist_switch` 的幂等栅栏之后（`event_filter` 作为回调传入，调用点在栅栏判定之后）；占键与写库同生死——`poll_switch` 新增 `dedupe_claims` 入参（**做成入参而不是返回值，因为 `LedgerRace` 是从函数中间抛出去的，返回值那条路走不到调用方**），`celery_app.poll_switch_task` 在 `LedgerRace` 与一般异常两条回滚路径上都 `event_dedupe.release()`。`offline`/`move`/`appear`/`disappear`/`mac_flap` 一律不去重；Redis 不可用照写。**去重只决定要不要再写这行，不决定判定**：喂给 `plan_round` 的仍是全量事件。
  - **灰度形态是名单不是布尔**：新增 `netpulse/runtime_flags.py`，`COLLECT_TERMINAL_ONLY_LEDGER` / `COLLECT_EVENT_DEDUPE`，取值 `空=关 / all=全网 / 逗号分隔的 switches.id`，**代码默认关**、名单里混进坏值时跳过那一个而不是丢掉整份（丢掉就是「以为开了其实没开」的静默失效）。**不进 `collect_replicas.json`、不新增表**：那份文件是容量决策（`P`/建议 `W`），与运维开关共用一个文件等于共担一次误写。生效状态随 `task_runs.message.write_amp` 下发——「台账行少了」与「判定坏了」必须在读数上分得开。**部署实况**：`/etc/netpulse.env` 追加这两行，08:25:08 起 `=320,406`（试点），08:36:10 起 `=all`。
  - **实测结果（改造前 → 改造后，同机同口径）**：单次 `ledger_updated` **中位 275 → 8**（p90 392 → 17；最重的两台 320/406 从 446/426 → 8/0）；单次 `settle.events` **275 → 20**；`detection_events` **1140 行/分钟 → 133.5 行/分钟且仍在衰减**（首轮每小时成本摊薄中，`< 100` 需下一个整点周期才算达到）；单次 `poll_length_sec` 中位 70.7 → 85.3s（**没有降**，见下），但 **p90 274 → 108s**、最差的两台 525/332s → 19/8.5s；吞吐 **4.9 → 9.6 次/分钟**，每台实际间隔 **约 940s → 约 451s**。**不回退的三条都过**：有终端位置的台账行 **816 行**（基线 815，一条没少）、新代码窗口内 `offline` 只有 **1 条**（无离线风暴）、`collect_stale` 近 20 分钟 **0 条**。**计划完成 ≠ 问题全解决**：`W=45 / 单次 < 40s / 心跳 ≤ 180s` 那两条**没达成**，而且现在有了新证据说明中位轮询时长由 **SNMP 取数**决定而非写入（写入已只剩 8 行），下一轮容量决策要按这条重估，不是继续加 `W`。
  - **测试**：`tests/test_write_amp.py`（新增 29 条，去重键形状/时序/窗口收窄/名单解析）、`tests/test_settle_switch.py`（+7 条，含 P0-1 的「本台行只在干道被看到仍复位」、P0-4 的「干道不判 flap」及其**反向用例**）、`tests/test_dm.py::WriteAmplificationDmTests`（+8 条，落库形状 + 源码级接线判据，手法沿用 `CollectTickWiringTests`）。**全量 941 条 OK**（跑前把 beat/worker 停到位：本地 08:18:56 → 08:25:08 无实时轮询，避开「采集在跑时同一库批量写」那条事故）。
  - **文档**：V7 **§2.5.2**（写放大三项 + 基线数字 + 两条时序判据 + 灰度形态）、**§4.5**（「只写终端位置之后三条一条都没松」+ 逐设备路径那条回归）、**§27.4**（采集侧同一条 TTL、键形态、`detection_events` 语义从「每轮快照」改为「每小时首次」）；AGENTS「不可回退的约束」新增一条完整判据；`scripts/systemd/netpulse.env` 模板加两项并写清「改完必须重启 worker」。**`dedup_check.py` 全判据通过**（差异块实际 3 处、`HEAD − 工作区` 缺失行 0、行数 8062 → 8141）。
  - **执行中发现、但**没有动手**的一条（超范围，待拍板）**：**已经离线的台账行每轮仍把 `miss_rounds` 往上加并写库**——全库现有 **55 行 `miss_rounds > 100`（最大 514）、119 行 4~100**，而阈值只有 3。封顶（到阈值后不再加、不再写）能省下这部分常驻写入，但会改变 `miss_rounds` 的语义（现在它还回答「离开多久」，`CHANGELOG` 2026-11-02 那次 58.8 小时停摆的归因就用过这个读数），**属于判据变更，不在本次写入优化的授权范围内**。
  - 另记一条**取样口径的教训**（写进 `NOTES.md`）：第一版对比脚本把窗口从重启前 25 分钟开始算，得到「试点 `ledger_updated` 还是 278」的假结论——**是窗口把旧代码的轮询混进来了，不是改动没生效**。改用「`message.write_amp` 这一列只有新代码会写」当版本判据（窗口内 452 行里排除旧代码 306 行）之后数字才对。**按时间窗取样都不算版本判据，读数里带版本自身的形状才算。**

- **2026-11-03 17:27:44** **审核并改写「降低逐设备轮询写放大」的后续计划：四条 P0 级修正，其中两条是正确性缺陷而非优化项**
  - **为什么改**：把 `17:11:17` 那份计划逐条对着源码走了一遍，按原文动工会造成两类后果——**把在线终端判成离线/把告警砍掉**，以及**目标根本达不到**。代码坐标均已核实（行号会漂，锚文本不会）。
  - **P0-1（会造成假离线）**：原写「`places` 为空 → 不创建台账行、**不更新已有行**」。但 `settle_switch` 里复位 `miss_rounds` 的正是「本轮出现」那一段（`settlement.py` 约 304 行），一个原本定位在本台、这一轮只在干道/上联被看到的 MAC，若整行不再更新，`P=150` 时阈值 `ceil(300/150)+1 = 3` → **三轮约 7.5 分钟就写 `offline` 并补一条假 `disappear`**。修订：跳过只适用于「行不归属本台」的新行，属于本台的行照旧复位 `miss_rounds=0`/`status=online`/`last_seen`；钉住它的现成用例是 `backend/tests/test_settle_switch.py:58-65`（那条正是「行在本台 + 本轮只在 uplink」）。
  - **P0-2（会破 AGENTS 硬约束）**：原写非终端 MAC「不发逐 MAC 事件」。AGENTS 明写「**标 `downlink` 不等于不做准入：`unauthorized` 只看白名单，与 `port.role` 无关，告警照常产生**」，且 `test_enforce_plan.py:470-515` 钉住 `uplink_only`/`multi_port_same_switch` 必须存在并进入判定层（`enforce_plan.py` 约 205 行只吃 `unauthorized`）。砍事件 = 护栏少一层且不报错。修订：**任务 1 只收窄台账写入范围，事件一律保留**，降量交给 TTL 去重；要真砍必须先拍板并写「撤销 XXX 的理由」。
  - **P0-3（目标达不到）**：每个未授权 MAC 现在写**两行** `detection_events`——settle 侧（`collect_store.py` 约 504~512 行）+ 决策侧（`collect_worker.py` 约 1565 行 → `persist_decision_events`，`no_policy` 与 `uplink_only` 都会落库）。原计划只去重 settle 侧，`< 100 行/分钟` 达不到；且 `message.settle.events` 与 `message.events` 是两个口径，不能拿前者当总量。修订：去重提到事件产生处、两侧同覆盖；验收一律按 `event_type` 分组给数。
  - **P0-4（准入被冻结，新发现的独立缺陷）**：2P flap 窗口 `remember_sightings` 记的是**全部** sighting（`collect_worker.py` 约 1486 行），而 `settle_switch` 在看 `places` **之前**先判 `others`（约 303~311 行）→ **核心机 `Eth-Trunk1` 上看到的 MAC 会把接入机上同一 MAC 的结算冻结成 `mac_flap`：不改位置、不出 `unauthorized`、不投递阻断**，且汇聚机每 150 秒续窗口、`2P=300` 秒内永不解除。这是 W3-4（2026-10-26）用「按接口名排除聚合口」修过的形状，但对照用例 `test_dm.py:2622` 只走整轮 `settle()`，**逐设备路径没有覆盖**。修订：新增任务 2「窗口只记终端位置」，判据复用 `terminal_places` 同一份实现，并配正反向用例；同时显式列出它带来的一个待拍板变化（「搬到全网只在干道可见」的 MAC 会恢复推进 `miss_rounds`）。
  - **P1 三条**：① 去重键必须在幂等栅栏（`collect_store.py` 约 465~473 行）判 `applied=True` **之后**占、并在**事务提交成功之后**才算数——`poll_switch_task` 整任务一次 commit（`celery_app.py` 约 207 行）、`LedgerRace` 与任何异常回滚整笔，先占键后回滚等于该小时的这条告警永久丢失，与 §27「重复的代价小于漏推」相反；② 行锁的真正代价可能是**持锁时长**（`collect_worker.py` 约 1440 行取 `FOR UPDATE` 后还要跑完旁路列 walk 才提交），故把「缩短持锁事务」列为等任务 0 出数后再定的可选项，不在归因前动；③ W=45 那批绝对值出自 CPU 饱和的开发机（AGENTS 记墙钟为生产 4~5 倍），只能做同机臂间比较，验收须标明机器。
  - **另加任务 0（先归因再动工）**：`SELECT event_type, COUNT(*) … GROUP BY event_type` + settle 侧 `unauthorized` 里 `switch_id IS NULL` 的占比（该路径不存 `reason`，只能这样反推），并量一次锁的持有间隔。同时记下一条**成立的代理关系**免得后人误读：`ledger_updated` ≈ 真实 UPDATE 数，因为每行必然执行 `target.last_seen = now`（`collect_store.py` 约 501 行），值必变 → SQLAlchemy 必发 UPDATE。
  - **引用纠偏**：逐设备轮询在 V7 **§2.5.2**（303 行起）、终端口判据与台账错值自愈在 **§4.5**（2164~2172 行）、角色表在 **§5.1**；原计划写的 **§4.3.8 是「请求立即采集/催采」、§4.3.9 是旁路列降频**，照它回写会把结论落到别的章节。
  - **落盘**：`test/2026-11-03-per-device-write-amplification/PLAN.md` 整篇改写为修订版（任务 0→1→2→3，任务 4 可选；新增「审核修正了什么」对照表、灰度与回退判据、验收里的假离线专项）；同目录新增 `NOTES.md`（`test/` 约定要求，写明本轮未连设备、**未回写 V7 且不应当回写**）。
  - **本轮只改计划文档**：未动代码、未动运行参数、未连设备；当前仍 W=19、`P=150`、`ENFORCE_MODE=off`。

- **2026-11-03 17:11:17** **写下后续计划：降低逐设备轮询的写放大（非终端 sighting 不落台账 + `unauthorized` 按 (mac,switch,port) 做 1 小时去重），交接给另一个 agent**
  - **背景**：W=45 实测更差（心跳中位 475 秒），根因是每次轮询重写 200~380 行台账并写同量事件（近 10 分钟 7156 条事件），45 并发时在共享 MAC 行上互相等锁。**在写放大修掉之前，加并发是负优化**。
  - **落盘**：`test/2026-11-03-per-device-write-amplification/PLAN.md`，自包含当前状态（`main` @ `606a3a9`、W=19、四个 unit）、实测证据、两项任务的具体设计边界、测试清单、验收指标（单次 `ledger_updated` < 100、`events` < 5、事件写入 < 100 行/分钟、W=45 单次 < 40 秒/心跳 ≤ 180 秒）、以及「不要做什么」（不得省终端 miss_rounds、不得去重 offline/mac_flap、不得把改 P/W 当修复）。
  - **本轮只新增计划文档**，未改代码与运行参数；当前仍 W=19、`P=150`。

- **2026-11-03 17:06:19** **W 19→45 实测：心跳更差（中位 475 秒），已回退 19；确认瓶颈是写放大与行锁，不是并发不够**
  - **目的**：用户要求「加并发到 45 观察心跳」。同时核实顺路发现的两个缺陷是否已修。
  - **两个缺陷已确认修复（提交 `89e8545`）**：① **派发额度被在途设备吃光**——修复前 19 槽最多只跑 11~12 台；W=45 时 `inflight` 实际打满 45，证明公平性修复生效。② **`poll_length_sec` 只算 MAC 段**——现在记录整次任务墙钟（实测 86~135 秒，与 worker 日志一致，不再显示「10 多秒」）。
  - **W=45 的结果（观察 5 分钟）**：`inflight` 45 打满、`overdue` 71；**心跳中位 475 秒 / p90 608 / max 850**（W=19 时中位 271~354）；**单次任务墙钟从 83 秒涨到 163 秒（p90 232）**，吞吐几乎没变（5 分钟 55 次成功）。**加并发反而更慢。**
  - **根因（有数据）**：每次轮询都要锁/更新 **200~380 行 `device_ledger`** 并写**同样数量的事件**（`settle.ledger_updated` 与 `events` 一一对应）；最近 10 分钟 `detection_events` 写了 **7156 行（约 12 行/秒）**。45 个事务并发时在共享 MAC 行（上联/干道 MAC 会被多台同时看到）上互相等锁，单轮耗时翻倍，吞吐被数据库锁住——**瓶颈在写放大，不在 SNMP 并发**。
  - **处置**：`COLLECT_REPLICAS` 与 worker `--concurrency` **已回退 19**（恢复已知基线），并记下下一步：先做「非终端口 sighting 不落台账 / 不写 unauthorized 事件或按 (mac,switch,port) TTL 去重」，再重试 W=30~45；否则单纯加线程只会把锁等待放大。
  - 本轮只改运行参数（`backend/.runtime/collect_replicas.json` 不在版本库）与 unit 的临时尝试（已还原）；**无代码改动**。

- **2026-11-03 16:35:00** **修逐设备派发的两处测量/公平性缺陷：在途设备吃光派发额度；`poll_length_sec` 只算 MAC 段**
  - **用户观察**：设备状态页很多台「最后心跳」是 8~9 分钟前，而单台耗时才 10 多秒——与逐设备排程（`P=150`）矛盾。
  - **查出来的第一件事：上报的耗时是假的**。`poll_length_sec` 取的是 `mac_seconds`（只算 MAC 段），而一次完整轮询还包括旁路列（T1~T4）、结算、落库。worker 日志实测任务墙钟 **中位 60.6 秒 / P90 143.5 秒 / 最大 265.5 秒**——「10 多秒」只是 T0-only 的那几次。已改成记录 `task_seconds`（整次任务墙钟），`mac_seconds` 保留在字段里备查。
  - **第二件事：在途设备吃光派发额度**。`claim` 刻意不改 `due`（崩溃后真值要留着），所以**在跑的台一直排在 due 集合最前面**；派发器按 `room = W - inflight` 只取前 `room` 条时，每次取到的都是同一批在跑的台，其余到期设备永远轮不到——实测 19 并发只跑出 11~12 台。现在改成「多取 `inflight` 条、过滤掉在途、再取 `room`」，并加回归用例（`test_dispatch_due.py`）。
  - **但心跳 8~9 分钟不是这两个 bug 单独造成的**：修完后容量账仍然对不上——77 台 × 中位 60~90 秒 ÷ W=19 ≈ 4~5 分钟一轮，P90 更差。**逐设备只解决了「一台慢设备挡住别的台排序」，没有增加总工时容量**。要回到 `P=150` 需要把 `COLLECT_REPLICAS`（W）提到约 45~75，或把 `P` 调到 300~600，或降低旁路列频率——待拍板，没有擅自改运行参数。
  - 测试 45 条相关用例全过；改动未提交前已上线验证（新记录 `poll_length_sec` 86~135 秒，符合日志墙钟）。

- **2026-11-03 15:46:31** **前端文案从「轮次」改为「设备轮询」；最近设备轮询表加设备列与单次耗时**
  - **触发**：用户「把前端轮次文案改为设备轮询」。逐设备后「一轮」已不存在，界面继续写「最近轮次 / 本轮成功 / 本轮采集中」会把排程模型说错。
  - **改的可见文案**：状态页横幅「本页内容均为各设备最近一次轮询的结果」；详情「本次轮询成功/失败」「记的是本次轮询起始时刻」；采集卡片「请求立即采集（催采）」+ 说明改为「逐设备排程、催采让所有设备立即到期一次」；表格标题「最近设备轮询」；空态「还没有轮询记录」；停摆框「排程未派发」「没有在跑的轮询」「实测单次轮询最长 / 近 N 次轮询」；负载提示「每 N 次轮询读一次」；进度文案「还有设备在轮询；下一轮在各自结束后自动排定」。
  - **顺带修一处「文案对了、数据没跟上」**：最近设备轮询表原来按整轮渲染（`message.duration_sec` / `counts`），`collect_switch` 行会全是 `-`。新增 `rowSeconds()`（优先 `poll_length_sec`）、`runCountsText()` 增加 `collect_switch` 分支（显示 `terminal` 与侧列跳过数），并加「设备」列（`switch_id`）。
  - 纯前端 + 日志改动；`node --check` 通过，未动后端与库。

- **2026-11-03 15:07:29** **采集排程第二次大改：整轮取消，改为逐设备独立轮询（SolarWinds NPM 形态）；一台慢设备不再拖慢全网**
  - **触发**：用户「将排程改成 SolarWinds NPM 那种每个设备独立跑，放弃轮次；一个设备延迟就拖累所有采集密度」。四项拍板：一次性替换（无开关）、每设备一行 `task_runs` 保留 **180 天**、跨设备移动/flap 用 **2×P 窗口**、v1 不做逐台周期（全局 `P` 为下限）。
  - **调度**：`collect_schedule.py` 重写为 `due` **ZSET**（score=epoch，member=switch_id）+ `inflight` HASH + `inflight_exp`（回收）+ 全局 `urge` epoch（`min(due, urge)`，不重写各台锚点）；派发器 `collect_dispatch` 每 10 秒取到期设备、逐台 claim 后投 `poll_switch`。`--pool=threads --concurrency=19`（prefork 19 个解释器约 2GB），**enforce 拆成独立 unit**；`make_engine` 连接池按 W 放大（缺省 5+10 会让 19 并发排队）。
  - **单设备轮询**：`collect_worker.poll_switch` 复用 `fetch_switch`/`collect_side_blobs`/`apply_side_columns`/`assemble_round`（barrier 只剩一个成员）/`_write_status`/`plan_round`/`_dispatch_enforce`，**不另造第二套判定**。`settle_switch` 新增：2P 窗口内另一台也看到 → `mac_flap`（不改位置、不下发阻断）；窗口内缺席**不推进 miss_rounds**（消除"先结算 A 后结算 B"的顺序依赖）。`switches.poll_seq` 驱动 T1~T4 与负载降频（不再用 `round_no`）。
  - **落库**：`persist_switch` 单事务 + `switches.last_poll_token` 幂等栅栏（同 token 重试不重复推进 miss_rounds）；只锁"本台当前行 + 本次 sighting 的 MAC 行"（按 mac 排序防死锁），**不再重写全表台账**；并发插入同一 MAC 用 SAVEPOINT/重试。DDL `sql/dm8/018_per_device_polling.sql`（加两列 + `task_runs(switch_id, started_at)` 索引，**只增不改**，已在开发库执行）。
  - **观测**：`task_runs` 一行/台/次（`collect_switch`，180 天），体量约 4.4 万行/天、800 万行/180 天；`record_poll` 带 `terminal/poll_length_sec/side_tiers/settle`。`interval_state` 学会了读 `collect_switch` 行（逐设备没有"覆盖一半台"判据），停摆阈值/覆盖率仍能按实测间隔走。`GET /collect/round` 改机群快照（due_total/overdue/inflight/heartbeat）；催采改全局 epoch。
  - **删除**：`collect_shell.tick`、`collect_worker.run_collect_round` 已删；`barrier/collect_round` 仅保留给 `assemble_round` 的单设备收口。
  - **测试**：新增 `test_settle_switch.py`（9 条窗口/flap/离线/多口/uplink）、重写 `test_collect_schedule.py`（14 条：ZSET 抢跑、独立 due、慢设备不拖累、urge、回收、状态）、`test_collect_beat` 改派发接线；**899 条全过**。
  - **未完成（明确遗留）**：① 前端仍写「轮次」「最近轮次」，待改「设备轮询」；② `RoundLock`/`RoundRenewer`/`dispatch_order`/`round_lease_sec` 已退出运行期但类还在（下一步删）；③ 逐设备覆盖率分母（按台中位间隔）尚未落到 `status_service`，当前仍用全局期望值；④ 连达梦 161 条 / 停 beat 故障注入 / 上线观察未做。
  - **上线实测（15:18–15:35，本机）**：首次启动遇到三条只有真机才暴露的问题并已修——① 旧版三个 STRING 排程键与本版 ZSET/HASH 同名不同型 → `WRONGTYPE`（现在派发器检测到类型不符会清掉三条排程键重建）；② `fixture_mode` 在被赋值前使用（`UnboundLocalError`）；③ `terminal_of` 未导入。修完后 77 台补种成功（due ZSET 77 条、抖动 0~P），逐台任务正常（`collect_switch` 行：6 台成功、单台 21~31 秒、`poll_seq=2`），派发器每 10 秒一跳、在途上限 = W。
  - **容量观察**：W=19、单台约 30 秒时，一轮巡完全部约 77×30/19 ≈ 122 秒 < P=150，**间隔能回到 P**；若单台变慢到 100 秒，则巡检周期 ≈ 405 秒，`overdue` 会持续为正——这是 W 的物理上限，不是排程 bug（验收要看 `overdue`，不要把它读成停摆）。
  - **改动未提交、未推送**。

- **2026-11-03 13:54:42** **补登：上一条的「遗留 ①」已消除（13:09 按安全顺序重启三 unit）；8 轮上线实测读数；并记一条我反推出来的阈值边界（待拍板，未动代码）**
  - **为什么补**：上一条把「服务未重启、新后端未生效」记成遗留，而用户随后要求重启并让它跑一段时间。**遗留 ① 现在已不成立**，按「每条记录要能被后人照抄」的要求补这一条；重启留档在 `test/2026-11-03-schedule-stale-copy/restart_after_round.sh` 与 `restart.log`。
  - **重启序列（13:08:55–13:09:32）**：`stop beat` → 轮询 `netpulse:collect:inflight` 与 `netpulse:collect:round` 直到两个都为 0（**13:09:26 释放，等 15 秒**）→ `stop worker api` → 依次 `start worker beat api`。**不直接 `restart netpulse-worker`**：那会 SIGTERM 正在跑轮的进程，半轮回滚、残锁要等租约到期（最长 30 分钟）。三 unit `active`，`ExecMainStartTimestamp` 全为 13:09:32。
  - **首跳行为**：beat 起来即投 `collect_tick`，13:09:33 当场抢到（`due` 已过 = 立即），之后每 10 秒一跳都返回 `{'dispatched': False, 'reason': 'in_flight'}`、单次 0.3 秒不开数据库 ✓ 与 §2.5.2 的设计一致。
  - **上线实测（`task_runs` 5380~5401，10 轮）**：轮长 **186.5~211.3 秒**、间隔 190~220 秒、`scheduling.gap_sec` 全 0.0、`period_sec=150`、成功 60/77（17 台午间不可达）。重启后 8 轮（5387 起）形态相同——**跑完即投、无重叠**。
  - **新阈值的线上读数**（`verify_new_threshold.py`，只读）：有效轮样本 40 轮、最长 629.2 秒、中位 203.3 秒 → `interval_sec=630`（measured）→ **阈值 1260 秒**；`cadence_sec=204` → 24h 应有轮次 424、样例台覆盖率 **60.9% ≥ 50% → `displayable=True`**（改之前这里是 43.6%、三列不显示）；`age=339s → stale=False`，逐行 `online 61 / unreachable 16`，**没有整表降为采样过期**。
  - **假事件归零的证据**：`collect_stale` 按小时从 CST 10/11 时的 **77 条**降到 CST 12/13 时的 **17 条**，而 17 恰好等于当时真不可达的台数——**剩下的那批是真过期，不是判据错**。
  - **★ 一条把本次结论范围收窄的事实**（不补上就会被后人当成「上午那样的常红已永久修好」）：**中午轮长 ~200 秒，本来就低于旧阈值 300 秒**，所以「横幅不常红」这一条**在午间窗口没有被真正检验**。常红发生在轮长 > 300 秒的时段（上午、晚间设备全开，实测 435~630 秒）。**判据要等长轮时段复跑 `probe_live.py` 才算验完**，不许拿午间读数当验收。
  - **★ 新发现的阈值边界（待拍板，代码未动）**：健康的峰值 `age ≈ 间隔 + 本轮长度`（因为时间戳是轮次起始），而阈值是 `2 × 间隔`。当本轮长度**顶到历史最长值**时峰值会贴到甚至短暂越过阈值 → 那一轮尾部红几十秒、下一轮自愈（历史最长是回看 40 轮算的，未来一轮更长是常态）。当前 630 vs 200 差得远，不会触发；轮长回到 600 秒档就可能。**候选**：阈值改 `2 × 间隔 + 180 秒`，180 复用排程侧 `SCHEDULE_STALL_GRACE_SEC`（含义是「一轮晚投了宽限内还不算停摆」那段余量），代价是时间判据的真停摆检出 21 → 24 分钟（C 那条仍 3 分钟）。**没拍板前不改。**
  - **仍未做**：连达梦那批 161 条（同库批量写会互相拖慢，`DmFixture` 已钉桩）；停 beat 故障注入；结论四的两件另立排查。**已提交 `627ec54`，未推送。**

- **2026-11-03 12:51:20** **停摆阈值与覆盖率分母改按「实测间隔」（判据口径变更，人工拍板 A+C）；界面新增「排程未投轮」一条；V7 §2.5.2 / §26.3 / §26.5 / §26.8.1 / §27.2 / §26.1 补查**
  - **触发**：用户「今天改了排程，但设备状态还显示『采集已停摆：距上次成功采集 N 分钟，阈值 300 秒』，现在是不是像 SolarWinds 那样每台独立排程？如果是，文案与列表数据是不是也要改」。**核实结论是两点，都不在提问的预设里**：① **不是逐台独立排程**，仍是整轮 + barrier（Redis 只有一个 `due`、一个 `urge`，`barrier` 在同一次 `tick` 里收齐），逐台的只有旁路列档位、负载错峰、per-host 锁与 LPT 派发顺序，**都不改变整轮节奏**——所以「文案改成逐台」这个方向本身不成立；② 横幅常红与「逐台」无关，是**判据的分母还停在 `P`**。
  - **实测读数（只读探针 `test/2026-11-03-schedule-stale-copy/probe_live.py` + `live.out`，CST 11:52~11:54）**：`P=150` → 阈值 `2×P=300` 秒，而 14 个有效轮的轮长 **234.7~629.2 秒**、间隔 279~861 秒（锚定后 `gap_sec=0`、间隔 = 轮长）；`last_collect_time` 写的是**轮次起始**时刻（`collect_worker.py` `moment` → `persist_round(now=moment)` → `collect_store.py:372`），所以 `age` 谷底是一个间隔而不是 0 → **77/77 台同时超阈值、且 77 台的 `last_collect_time` 是同一个值**（age min=max=551 秒）；`collect_stale` **77 条/小时、24 小时 1848 条**假事件；Webhook 每小时推一条假停摆；**第二条 casualty 是覆盖率**：24h `5m` 桶合计 251 轮 ÷ `window/P=576` = **43.6% < `MIN_COVERAGE=50%`** → 三列可用性百分比在正常运行时**整块不显示**（D15 的显示门槛被误关）。
  - **撤销的记录**：上一条（11:00:50）与 V7 §2.5.2 写的「间隔恒 ≥ `P`，所以 `age > 2×P`、`expected=window/P` 全部零改动」**不成立**——`≥ P` 只是下界，而这两条判据要的是「大约每 `P` 一轮」这个近似。**同时推翻** V7 §26.3 前一天写下的「不要因为它在长轮机器上常亮就调阈值」：那句只有理论推导、手上没有读数。已按 AGENTS 要求在当次条目里显式写明撤销理由，V7 两处改成补正框。
  - **口径改成什么（A）**：`collect_health.interval_state()` 现读 `task_runs`，**两个统计量两种用途，不许互填**——`interval_sec = max(P, 最长有效轮)` 供阈值（保守上界，别因一轮偶发地长就误报），`cadence_sec = max(P, 中位有效轮)` 供覆盖率分母（取上界会把应有轮次算少、把覆盖率抬成恒 100%，正是判据 ② 防的那一侧）；都夹 `STALL_INTERVAL_CAP_SEC=1800`（拍板项，与轮次租约同一个数），**夹的是实测那一段、不夹 `P`**。有效轮三条判据与 `round_lease_sec()` **合并成一段取数**（新增 `_valid_round_lengths()`，两处不再各写一份）。读不到实测一律退回 `2×P` / `window/P` 且 `interval_source=fallback` 显式下发。判据 ②「按请求窗口算」不受影响：分母仍来自窗口，只是除以实测节奏，应用停着不动时 `samples=0` → 覆盖率照样 0%。
  - **新增 C（更早、与轮长无关的一条）**：`status_service.schedule_stall_decision()` —— `due` 过期超过 `SCHEDULE_STALL_GRACE_SEC=180` 秒**且 `inflight` 不在** → 界面单列「排程未投轮」（宽限必须 > 一次 `status_maintenance` 占住 worker 槽的 103.8 秒）。**与「轮子在跑但一台都没采到」是两条不同的事，界面上分两行**，不许合成一条「采集有问题」；Redis 读不到时 `available=false` + 单列一条「判据降级」，**「不知道」不画成停摆也不画成正常**。抽成纯函数的理由同 `enforce_dispatch_decision()`（只有连着 Redis 才走到就测不到）。
  - **消费方一次改齐（同一条判据散在六处）**：`freshness()`（台账横幅 + 设备状态横幅 + 摘要阈值）、`is_collect_stale()`（新增 `threshold_sec=` 显式入口）、`status_service._row()`（**逐行过期**——原来自己写 `2×P`，会出现「横幅没红、77 行全灰」）、`stale_collect_events()`（`detail` 现在印**真正用过的阈值与来源**，文案是线上跑哪份判据的唯一硬证据）、`alert_digest`（事件载荷并带 `interval_sec/interval_source/period_sec`）、`port_panel_service`（端口面板 `stale`）。前端两处文案同改：`app.js` 新增 `stallBasisText()`（阈值后面带「2 × 间隔 X 秒（实测一轮最长 Y 秒，P = Z 秒）」，字段缺失时明说「口径来自旧后端」）、台账与设备状态两条停摆句都拼上它 + 「相对本轮起始」那句；`index.html` 的「最后心跳」tooltip 说明写的是本轮起始、不是这台刚被读到的时刻。
  - **两个写代码时抓到的坑（都补了反向用例）**：① **间隔缓存一开始存的是算好的 dict，`P=3000` 的调用拿到了 `P=150` 那次算的 1800** —— 缓存串了调用方的入参。改成**只缓存读到的轮长**，`P` 与上界由调用方现算（`test_cache_hit_does_not_leak_another_caller_s_period`）。② **写路径不许吃缓存**：`round_lease_sec()` 与 `stale_collect_events()` 显式 `use_cache=False`——租约必须在拿锁那一刻现算，事件落库后文案改不了。
  - **测试**：新增 `backend/tests/test_stale_threshold.py` 20 条（含「正常运行时不报停摆」与「读不到实测时同一 464 秒仍报」的正反两条、两个统计量不许互填、探针轮不顶高阈值、上界只夹历史、`interval_source` 三态、事件文案含真实阈值、`schedule_stall_decision` 四条、以及 AST 接线检查「`is_collect_stale` 的生产调用点必须传 `threshold_sec`」）。夹具复用 `test_round_lease.py` 的 `make_session/seed_switches/add_round`，**没另写一份**。**34 个不连达梦的文件全过（含新增 20 条）**；`test_dm.py` 的 `DmFixture.setUp` 加了 `_valid_round_lengths → []` 的钉桩 + `reset_interval_cache()`（共享库里有真机轮次，不钉住则同一句断言在「刚跑过一轮」与「刚重启 worker」两种时刻阈值不同），**这批连达梦的用例本次没跑**（周期采集在跑时不在同库做批量写）。
  - **遗留（明确没做）**：① 新代码**未重启服务**，界面仍是旧口径（静态文件立刻生效、后端要重启才换代码，所以现在会是「新前端 + 旧后端」→ `stallBasisText` 走「口径来自旧后端」那一支）；② 停 beat 的故障注入与 20 轮窗口未做；③ 附带抓到的两件另立排查（CST 11:25:29 那轮跑了 312.78 秒、Celery 报 `dispatched=True` 但 `task_runs` 无行；11:39:49 一次 `StaleDataError`（`switches` 批量 UPDATE 0 行匹配，抛出点在 `task_runs.py:139 flush`）把整轮结算回滚）；④ `alert_digest` 未接「排程未投轮」（摘要 600 秒一班，收益不足，已在 §27.2 记理由）。
  - **拍板三项**：阈值口径 **A + C 叠加**；有效间隔上界 **1800 秒**；附带缺陷 **另立排查任务**。方案与读数落盘在 `test/2026-11-03-schedule-stale-copy/`（`PLAN.md` / `NOTES.md` / `probe_live.py` / `live.out`）。

- **2026-11-03 11:39:48** **补登：排程重构上线部署与首轮实测、提交前复核（含两处客户 IP 脱敏与前端文案）、提交 1c7e3c1**
  - **为什么补这一条**：上一条（11:00:50）只记到「代码与文档改完、仍未提交」。此后实际做了三件事没进日志：**上线部署并实测**、**提交前复核**、**提交**。按「每次修改项目文件后必须同步更新本文件」补登。
  - **上线部署（11:11–11:24，本机）**：按安全顺序 `stop beat` → 等当前轮在跑的锁释放（`netpulse:collect:round` 存在→等 **390 秒**后消失、`PTTL=-2`）→ `stop worker/api` → 依次 `start worker/beat/api`。三 unit `active`；`collect_tick` 被投递后**当场抢到**（`due` 缺键 = 立即，bootstrap 按设计）。
  - **首轮实测（`task_runs` #5300）**：`duration_sec=435.071`、`scheduling.round_length_sec=435.107 / period_sec=150 / **gap_sec=0.0** / urged=False / inflight_matched=True`。**旧实现同一台机器会被钉在 `2×P=300` 秒**；新实现跑完即投，间隔 = 轮长 435 秒。第二轮在 11:19:17 起跑，任一时刻只有一把轮次锁、一个 inflight。
  - **看门狗行为**：10 秒一跳、每次 0.4~0.5 秒返回 `{'dispatched': False, 'reason': 'in_flight'}`（**不开数据库**）；12 分钟窗口内 `claimed=2`、`in_flight` 计数 74、无 `busy`/`not_due`（慢机上 due 始终在过去，属预期）、worker 无 ERROR。
  - **提交前复核（全部通过）**：全量 **875 条单测**复跑 OK（166 秒）；`dedup_check.py --max-diff-blocks 20` 全过（20 差异块、+72 行、42 条被替换行逐条核对）；**端点全局名扫描**（AGENTS 强制项）90 个全局名、**0 个解析不出**；`node --check frontend/static/app.js` 通过；改动文件 **CRLF=0**。
  - **★ 复核抓到并修掉的两处敏感信息**：`NOTES.md` 与 `CHANGELOG.md` 的 09:07 条目里曾把逆向留档中的**客户真实 IP / 主机名**直接写进正文（与 AGENTS「敏感信息一律用占位符」冲突，`.gitignore` 只挡住了原文件、挡不住转述）——两处均改为「**具体值不复制**」。`test/2026-11-03-v7-dedup/` 的 1.8 MB 事故备份与 `.gz` 按原记录一并入库。
  - **前端补两条文案**：`messages` 增加 `collect_disabled`（开关没开、催采不生效）与 `redis_unavailable`（标志写不进去），避免界面直接露出英文错误码。
  - **提交**：`1c7e3c1`（原 `60e6c74`，因提交身份修正重写；24 files，+17633/−417，含 V7 调研回写、NOTES 审计修正与事故留档）；**未推送**。提交身份是环境默认 `Super User <root@localhost.localdomain>`（git 自动生成），要用真实身份需先配 `user.name/user.email`。

- **2026-11-03 11:00:50** **采集排程重构：锚定 + P 下限（B16 落地），手动轮降级为催采，采集收归单入口；beat 改 10 秒看门狗**
  - **触发**：用户「能否这次重构排程改为 SolarWinds 这种锚在上轮结束的形式，然后去掉手动轮，采集全靠自动排程」。拍板两项（已问过）：间隔取**锚定 + P 下限**（`max(P, 轮长)`，判据零重算）；手动轮**降级为「催一轮」**而非彻底删除（保住「点一下立即采」的语义与单入口）。
  - **为什么这么选**：纯锚定（间隔=轮长）会让间隔可 < P，`miss_rounds`/`ceil(MAC_AGING_SEC/P)+1`/`window/P` 全部要改成时间基准；加 P 下限后**间隔恒 ≥ P**，三套判据一个字都不用改，同时拿到「轮长 > P 时跑完即投」的密度收益（11-03 验收的 2×P=300 秒空档、利用率 75% 消失）。
  - **新模块 `backend/netpulse/collect_schedule.py`**：`due`（下一轮绝对时刻，缺键=立即）/ `urge`（催采，TTL=租约）/ `inflight`（在跑 token）；`claim` 四键 Lua（返回 0 在跑 / −1 锁忙 / −2 未到点 / 1 / 2），`finish` 写 `next = 起始 + max(P, 轮长)`；`precheck` 无锁快读，让看门狗空跳不开数据库。**★ 复核时抓到并修掉的两个坑**：① `inflight` TTL 若用 60 秒，长轮（实测上界 517.9 秒）的 `finish` token 比对会失效、`due` 不更新，锁一放开就立刻重跑——改为**与轮次租约同口径**；② `claim` 若放任务里，`claim` 成功后建 session 失败就没有 `finish` 路径（urge 白消费、due 不推进）——**移进 `tick()`，与 `finish` 成对**。
  - **`tick()`** 加 `schedule` 参数（`None` 保留离线直调语义）；`enabled`/`session` 检查后 claim，锁忙时 `abort` 还回 inflight 并恢复 urge；`finally` **先 finish 再 release**（`finish` 自身吞异常不遮原始错误）；轮次记录 `task_runs.message.scheduling`（轮长/P/间隔/是否催采）由 `annotate_round` 事后合并。
  - **beat**：`collect-huawei` 间隔从 `P` 改为常量 `COLLECT_WATCHDOG_SEC=10`（**改 P 不再重启 beat**；`SNMP_COLLECT_ENABLED` 仍是 import 时读，开关切换仍要重启）；worker unit 加 `--prefetch-multiplier=1`（否则跑长轮的进程囤住看门狗消息，投递延迟被拉到轮长）。
  - **手动轮删除**：`manual_collect.py` 删除；`POST /api/v1/collect/round` 与 `/status/refresh` 改 **202**，只置催采标志（审计 `collect.urge`；开关关着 409 `collect_disabled`、Redis 不可用 503）；`GET /collect/round` 改为排程快照（due/inflight/urge/heartbeat）。前端两个按钮改「请求立即采集」，删 `pollManual`/`manualTimer`，处理 409。
  - **测试**：新增 `tests/test_collect_schedule.py`（13 条：并发 20 claim 只成交 1、长轮过期仍写 due、轮中途 urge 生效、abort 还 urge、TTL=租约、不变量 `interval ≥ P`）；`test_collect_beat.py` 改「看门狗常量 + 改 P schedule 不变 + 必须传 schedule」；`test_dm.py` 两条 ManualCollector 用例换成 4 条催采用例（202/409/503/审计/合并）。**全量 875 条通过**（153 秒）。
  - **文档**：V7 §2.5.2（单入口 + 锚定）、§3.1、§4.3.8（改写为催采）、§11.1（改 P 不用重启、unit 表）、§23.3（beat 挂掉=采集完全停止）、§26（`max(P,轮长)` 下 2×P 语义不变）、§27.2；`NOTES.md` B16 闭合；AGENTS 单入口/看门狗两条。`dedup_check.py` 加 `--max-diff-blocks`（默认仍 8）：本次跨 7 处、20 个差异块，**逐块核对无重复**（行数 +72、被替换行 42 条全是旧版原文）后以 20 跑过。
  - **仍未提交、未推送**；上线顺序与首 30 分钟观察项见本次重构方案（stop beat → stop worker → stop api → 部署 → worker → beat → api）。

- **2026-11-03 09:49:40** **对 `test/2026-11-03-solarwinds-npm-polling/NOTES.md` 做全文审计并修复 3 处错误（B10 超时值、`side_walk` 名称、bulk→next 悬空引用）；V7 同句一并更正。审计之外零改动、未拍板任何 B 项**
  - **触发**：用户「审计 NOTES.md」。四层核对：V7 / AGENTS / backend 代码 / `solarwinds-npm-doc/` Q1~Q6 逐条比对，另抽查一条官方外部原文（scalability guidelines 页，*"the polling intervals are automatically increased…"* 等逐字命中；「48k 是 per server (stacked NPM)、~12k 才是每引擎」的口径区分也与附一一致）。**绝大多数引用属实**：P=150/W=19（`.runtime/collect_replicas.json` 实值）、T0~T4 档位、`ceil(MAC_AGING_SEC/P)+1`（settlement.py）、DEDUPE_TTL_SEC=3600、`/collect/freshness`、row_cap 20000 ÷ repetitions 64 ≈ 312 包、全库无 `ifInOctets`、`switches.collect_paused`、`if_change.py` 只做 ifLastChange 换算（B14 前提成立）、Q1~Q6 全部行号级引用、材料含真实 IP 的脱敏警告——均逐条核实。
  - **修复 ①（B10 超时值过期）**：NOTES B10 写「实际先被 `COLLECT_TIMEOUT_SEC=30` 杀掉」，代码实为 **60**（collect_worker.py，2026-10-16 A4′ 拍板 30→60）。论证方向不受影响（60 秒照样先于 ~312 包到顶），已改为 60 并注明上调日期。
  - **修复 ②（标识符名不符）**：NOTES §二.13 写的 `side_skipped` 在代码里不存在，实为 **`side_walk`**（collect_worker.py「拿不到锁按 side_walk 跳过」），已改并注明出处。
  - **修复 ③（悬空引用，两处）**：NOTES §三B.5① 与 V7 §1.6 SolarWinds 行都把 NPM `GetSubTree` 的「首包失败自动降级 GetNext 重跑整棵子树」写成「= 我们 §4.3.3 的 bulk→next 兜底，机制级印证」——**该机制在我们的设计与代码里都不存在**（V7 §4.3.3 写的是截断判据 + 按表选 `method`；`snmp_walk.py` 的 method 选定后不切换，bulk 表首包失败即整列 `error`，全库无降级逻辑）。两处均改为「**我们暂无对应物**」，并注明 §4.3.3 真正与它同构的只有 ③ 的截断判据。
  - **顺带一处精度修正**：NOTES §二 的 `round_no % 10 == switch_id % 10` 改回代码原形 `round_no % LOAD_POLL_EVERY == switch_id % LOAD_POLL_EVERY`（默认 10、可调，status_probe.py）。
  - **V7 自检**：`dedup_check.py` 全过（退出码 0，差异块仍 8、被替换行多重集仍 18 条——本次修改落在既有差异行内）。产品代码零改动；B1~B16 仍全部只是待拍板。**改动仍未提交、未推送。**

- **2026-11-03 09:22:26** **`solarwinds-npm-doc/` 按用户拍板加入 `.gitignore` 不入库；补上漏登记的 B16（排程形态 tick vs 锚在上轮结束）并在 V7 §2.5.2 的轮次锁段落加互指句；如实记一次我自己用 Edit 误删整行又补回的失误**
  - **起因是用户的一句质询**：「\"最有价值的一条：它没有「轮次」这个单位\"——这一条在 B10~B15 哪里得到了引入？」**答案是哪里都没有，这是一个缺口**。上一条我把这条事实称为"最有价值"，却在借鉴清单里没给它任何落点：B10~B15 全是"能落成动作"的项，而我只把它当解释性事实写进了 §1.6。**这条批评成立**——"最有价值"的说法如果不落到一个可拍板的决定上，就只是读起来漂亮。
  - **补 B16**（`test/2026-11-03-solarwinds-npm-polling/NOTES.md` 的 B 表，现共 **B1~B16** 十六条，逐条计数已核）：固定节拍 tick vs NPM 那种 **`LastRunTime + Interval` 锚在上一次结束**。**推荐不取 anchored**——`miss_rounds`、离线阈值 `ceil(MAC_AGING_SEC/P)+1`、可用性分母（= 实际尝试的轮次）全建立在"每 `P` 一轮"的可预测节奏上，anchored 会让"应有轮次"漂移；**但登记了重开条件**：生产轮长接近 `P` 时 tick 的空档消失、anchored 的"跑完即投"能提高有效采样密度，届时先重算分母口径再议。**这才是"它没有轮次"那条事实的工程落点**：事实本身不改代码，它改的是"要不要继续用固定节拍"这个决定。
  - **同时把话说到约束所在的地方**：V7 **§2.5.2 的轮次锁段落**（「所以手工轮与 beat 轮共用一把跨进程的全局轮次锁」那段之后）新增一段互指，写清**这把锁不是业界都漏了，而是我们选了轮次模型才有的这道题**，并把固定 tick 的实测代价与收益一并挂在那里（本机轮长 214~239 秒、间隔被钉在 `2×P=300` 秒、利用率约 75%，数据来自 11-03 验收）；§1.6 的 SolarWinds 行把"借鉴项 B10~B15"改成 **B10~B16** 并注明"① 这条已在 §2.5.2 那边补了互指，不只在参照表里留痕"。**参照表里说到的事，约束段落里必须看得见**，否则下一个 Agent 读 §2.5.2 时不知道这层来历。
  - **用户拍板：`solarwinds-npm-doc/` 不入库**。`.gitignore` 加了 `/solarwinds-npm-doc/`，注释写了两条理由（含客户网络真实 IP/主机名/绝对路径；外部产品的反编译材料，本项目只引用结论）。`git status` 已不再列出该目录。**没有动那六个文件本身**（不脱敏、不复制进仓库）。
  - **★ 我自己的一个失误，按纪律留痕**：给 B 表补 B16 时用 Edit 以**整行 B15 为 `old_string`**、把 B16 整行写成 `new_string`——**这是替换而不是追加，B15 被静默删掉了**。发现后立即用脚本把 B15 补回并 `grep -c '^| \*\*B'` 逐条计数确认十六条齐全。**教训**：改表格加行时 `old_string` 要取"锚点行的行尾片段"这类**不会被整体替换掉的位置**，或者直接用脚本 `insert`；**加行之后必须数一遍条目数**——这次全靠"补完再数条目"这一步抓到，不是靠肉眼。与上一条的 V7 整文件重复是同一类问题：**改大文档后没有立刻做结构自检**。

- **2026-11-03 09:07:33** **读用户提供的 SolarWinds NPM 现场逆向留档（`solarwinds-npm-doc/` 六份，NPM v2020.2.6），机制层回写 V7 §1.6 SolarWinds 行；借鉴清单补 B10~B15；三处材料内部口径问题就地标注。产品代码零改动、没有拍板任何一项**
  - **触发**：用户「我在项目下 `solarwinds-npm-doc/` 放了一些通过逆向获得的技术细节，看看他的轮询器是如何工作的，有参考价值吗」。六份材料 = Q1 接口事件来源 / Q2 告警来源 / **Q3 轮询器** / Q4 Summary Home 与采集管线 / **Q5 自研 SNMP 栈** / Q6 Alerts&Activity，方法是 dnSpy+ilspy 反编译 + 注册表与配置文件读取 + SQL Server/SQLite 取证 + 运行时日志比对，逐条带反编译文件与行号。
  - **★ 一条改变 §1.6 说法的事实：NPM 没有「轮次」这个单位。** 作业是 `Pollers` 表里「实体 × PollerType × 周期」的行（本机 `I.*.SNMP.IfTable` 四类各 **3707 行**、`N.Status.ICMP.Native` 83 行），排程靠逐实体 `Interfaces.NextPoll`，`ScheduledTask.GetNextRunTime() = LastRunTime + Interval` **锚在上一次结束**、不是固定节拍。**所以它不需要轮次锁**——不存在「同一轮数据被算两次、`miss_rounds` 推进两次」这个问题；我们的轮次锁不是"业界都漏了"，而是**我们的结算模型自己造出来的问题**。这条把昨晚 §2.5.2 那把锁的来历讲到了根上，也把「为什么它能为每类数据各设独立定时器而我们不行」一并解释清楚（它各类数据各进各的表，不参与同轮跨列比对）。**同时给出一条量化对照**：我们用固定 tick 换来节奏可预测（离线阈值 `ceil(MAC_AGING_SEC/P)+1` 才成立），代价已在 11-03 验收里量出来（间隔被钉在 `2×P`、本机利用率 75%）。
  - **四条对得上我们既有判据的机制级印证**（不改设计，但把「为什么这么写」有了第二份证据）：① 同 PollerType + 同凭据（SettingID）的多个实体**合并成一次整表 GET**（`ComposeUniqueID` / `SupportGroupedPoller`）——§4.3「一轮一列一次 walk，不按实体发请求」；② `GetSubTree` **Bulk 首包失败自动降级 GetNext 重跑整棵子树**、**`HashSet` 记已见 OID 重复即停**、**截断判据同时看首响应前缀与末 OID**——§4.3.3 的 bulk→next 兜底与 AGENTS「用最后一个落在目标列的 varbind 当游标」；③ `RequestDuration.NO_RESPONSE=-1 / NOT_MEASURED=-2` 两个哨兵——§26「未采到 / 这轮没读 / 未启用」三种形状不许混（**第三个**这么分的参照）；④ `missingJobResultsEvaluationInterval=30s` + `Tolerance=1min` 把「作业到期但结果缺失」独立评估、错误抑制窗口 `1h`——§23.4「最危险的失效是陈旧」，且 **1h 与我们 §27 去重键 TTL 是同一个数**。
  - **明确不取的一条，理由写成可比的形式**：它的超时是 `2500ms × 2 次、每轮 Timeout×1.5`（栈内缺省 2000ms），**与我们 `8 秒 × 1 次` 取向相反**。它「单次快、多试」适合几千作业快 turnover，我们「单次给足、少试」是为「响应慢但能答」的设备——**我们有现场数据（4/1 作废 7.0% → 8/1 降到 1.6%，§4.3.3 第九条 A4′），它那份材料里没有对应的实测**，所以不改。
  - **借鉴清单补 6 项（B10~B15，全部只待拍板、未动代码）**：**B10 walk 防「游标不前进」**（我们现在绕圈设备要发满 ~312 包 / 每包上限 15 秒才被 `row_cap=20000` 判掉，实际先被 `COLLECT_TIMEOUT_SEC=30` 杀掉，**症状记成「这台超时」而不是「这台在绕圈」**；两行 + 一条离线夹具，推荐做）；**B11 接口计数器的两种「变小」要分开**（`current<prev` → 丢弃本样本 + 触发快速补采 `Tag="NPM.ROLLOVER"`，只有 rollover 模式才按 `current+(MAX−prev)` 计；`LastBoot` 要过 **60 秒容差** 防时钟漂移误报重启）——**我们今天一个接口计数器都不采**（`collect_columns.py` 里没有 `ifInOctets`），所以它是 **§28.4 前置 2 的设计前置**：加列那天不照这两条写，「流量增量≈0」会把一次设备重启读成「这个口断了」；**B12 采集读数按「病型」分桶**（七个计数器里 **Missing OID 与超时分开计**，我们只有 `per_switch_sec` 与 success/failure，`walk_column` 的 `requests`/`stop_reason`/`error` 原文其实都有了，缺的只是分桶落库，推荐做，约一天）；**B13 人工置定值的列级守卫**（`Status → CASE WHEN CustomStatus=0 THEN @ ELSE 原值 END`，比我们「整台停采」更细，暂不做）；**B14 本轮价值最高的一条（安全侧）**——接口生命周期有**四类独立事件**：Added/Deleted(16/17)、**Remapped(18，ifIndex 变了)**、Disappeared/Reappeared(23/24)，**而我们以 `port_ifindex` 做绑定与阻断的定位键（AGENTS 明令），却没有「这行的 ifIndex 变了」的任何记录**——ifIndex 漂移正是把 `shutdown` 错落到另一个口上的那条路径；**B15 不取单 socket + requestID 多路复用的协议栈重构**（我们每列建拆一个 PySNMP `SnmpEngine`，`finally` 里有 `close_dispatcher()`，**不泄漏 fd**；一轮约 77 台 × 4~6 列 ≈ 300+ 次建拆，但轮长由设备 agent 每包响应决定，**没有证据说建拆是瓶颈**，AGENTS 也明令不许按表大小外推耗时）。
  - **★ 复核这份材料时抓到三处「不能照原样引」**（按「探针报的数字先查探针」的规矩，先讲材料自己内部对不上的地方）：① 超时数字 **2000（栈内缺省）vs 2500（NPM 全局设置实际下发）不是矛盾而是层级不同**，引用必须写「生效 2500×2」，否则会被读成两个互相打脸的数；② **Q3 摘要「交换机、节点不会向 NPM 推送数据」与它自己的 Q6 冲突**——Q6 明确有 TrapService 在 UDP/162 监听并把 trap 落进 OLM / `dbo.Traps`；准确说法是**状态与事件模型不接受推送**（通道存在、入库、可展示，不参与判定），**我们 §1.6 原写法「Trap 不进状态模型」比它更准，不改**；③ Q3「轮询作业按插件注册分配到两套引擎」是**推断**（材料只给了「两套都在线 + 各自挂哪些 worker」的观察），标未证实。
  - **证据等级与版本口径（新增一条纪律，已写进 AGENTS）**：这是**逆向留档**，不是官方文档——它比官方有用的地方是给了**机制**（官方只给参数与形态），风险是它描述的是 **2020.2.6 的 Orion 线**，而前两轮核的是现行 **Observability Self-Hosted（NPM 2026.x）**，**分版本引、不混引**（尤其 "Job Engine v2.19" 与现行 "Job Engine v2/v3 + Cortex" 是同一线的不同版本）。另**这批文件含客户网络真实 IP 与主机名**（具体值不复制）与 Windows 绝对路径，**与 AGENTS「真机 IP 一律占位符」冲突——`solarwinds-npm-doc/` 目前未跟踪、也未加 ignore，入库前须脱敏或明确不入库**（本轮没有替用户决定）。
  - **落盘**：V7 §1.6 SolarWinds 行末尾追加「2026-11-03 第二轮补核（逆向留档）」一块（该行 8182 → 11430 字符，仍是一行）；`test/2026-11-03-solarwinds-npm-polling/NOTES.md` 新增 **§三B**（机制事实 1~14 + 三处口径复核 + 「没有推翻任何既有结论」的判断）与 B 表 **B10~B15**，§五 补第三轮回写状态。**没有复制原文进本目录**（只引用其结论）。改完跑 `test/2026-11-03-v7-dedup/dedup_check.py`：7 条判据全过、与 HEAD 差异块仍为 **8**、未闭合表行 0、CRLF 0。**代码零改动、无设备命令、无库写入；`7bf8330` 之后的这些文档改动仍未提交。**

- **2026-11-03 07:57:55** **V7 整文件重复事故定位并无损修回（工作区 15905 行 → 7944 行）；顺带修掉 `B9'` 悬空编号与 LibreNMS 表内硬换行；自检脚本入库**
  - **触发不是「查文件」，是修一个编号**：要把 V7 §1.6 SolarWinds 行里那句草稿残留的 `（B3/B9'，` 改成 `（B3，`，替换脚本的 `assert count == 1` 实际命中 **2** 而中止未写入。顺藤摸下去才发现**不是 §1.6 重复，是整份文档被拼了两遍半**——事故现场工作区 **15905 行 / 1,839,651 字节**，而 HEAD 只有 7915 行 / 919,889 字节（**一个减法就能看出来，当时只盯住 §1.6 没做这一步**）。
  - **现场结构（逐段核过，不是猜）**：1–77 与 HEAD 逐字相同 → 78–125 = §1.6 前半，**止于被从中间截断的 SolarWinds 行，该行末尾粘着整份文档的标题行 `# NetPulse …V7`**（全文标题出现 2 次即此故）→ 126–201 = HEAD 2–77 的纯重复 → 202–301 = **§1.6 完整副本**（= HEAD 的 78–177 加今天两处新增）→ 302–8076 = §二…§二十八（今天 6 处修订都在）→ 8077–8129 = **§1.6 后半碎片落在 §二十八 之后**（含被截断那行剩下的那段）→ 8130–15905 = §二…§二十八 第二份。
  - **判据是四条机械比对**（`test/2026-11-03-v7-dedup/dedup_check.py`）：① `work[1:77] == head[1:77]`；② `work[126:201] == head[2:77]`（纯重复、无独有编辑）；③ 后两份正文序列比对**只有两个 delete 块、没有 replace / insert** ⇒ C 是 B 的**严格子序列**，删 C 零损失；④ 两份 §1.6 分别与 `head[78:177]` 比对，第二份 = HEAD + **恰好两处 replace**（86 Celery / 125 SolarWinds），第一份 = 前半 + 同一个 Celery 行 + **截断的 SolarWinds 行**（`assert a + frag == b` 不成立，且 `a` 尾部出现标题文本）⇒ **有损的是第一份**。**「两份内容不一样多」不能当「哪份是新」的判据**——按初报「删掉多余那份」会把完整的那份删掉、留下残缺的那行加一段落在文末的碎片。
  - **修复**：重建 = 第 1–77 行 + 第 202–301 行（完整 §1.6，含今天两处新增）+ 第 302–8076 行（正文，含今天 6 处修订）+ 末尾一个换行 ⇒ 7953 个 split 元素；随后把 §1.6 里 **HEAD 就存在的 LibreNMS 表内硬换行**合并回单行（10 行 → 1 行）⇒ **7944 个元素（`wc -l` 7943）**。全程 Python 写盘（`newline="\n"`），只动 V7 一个文件，**代码零改动、库零写入、服务没停**。
  - **两条顺带修掉的东西分开记**：① `（B3/B9'，` → `（B3，`——B9' 是给「重发现与轮询正交」临时编的号，而 `test/2026-11-03-solarwinds-npm-polling/NOTES.md` 的待拍板表里 **B9 已经是「agent-based 采集卸载（不取）」**，同号不同义；那句正文自己已写明「只记为语义参照，不新立待拍板项」，所以不另立编号。② **LibreNMS 行是 HEAD 既有缺陷、不是本次事故造成**：V7 全文 7944 行里**只有这一行**在表格内硬换行，GFM 到换行就结束行 ⇒ **§1.6 的表在 LibreNMS 处断成两张**，SolarWinds/华为/CIS/Zabbix/vis-network/vsdx 各行实际不在同一张表里。合并只在**两处 ASCII 词边界**补空格（`close`+`and`、`the`+`optimal`），其余中文边界直接相接。
  - **校验（7 条判据 + 两个行多重集差，全过，退出码 0）**：标题行 / `### 1.6` / SolarWinds 行各 1 次，LibreNMS 2 次（另一处是 §28.1 的正当行），章节行 28 个去重后仍 28，未闭合表行 0，**与 HEAD 差异块 = 8**（§1.6 两处 + §2.4/§2.5 + §2.5.2 + §5.6 + §11.1 两处），CRLF 0；`HEAD − 工作区` 的行多重集 = **18 行，逐条都是这 8 处编辑替换掉的旧版原文**；`备份 − 工作区` = 7963（其中空行 1457，余为重复副本本身 + 3 行有意差异）。`git diff --stat` 从事故现场的 8000 行级回到 **47 insertions / 18 deletions**。
  - **纪律新增（已写进 AGENTS.md「写作规范」）**：**改 V7 这类几千行的单文件文档，改完必须跑 `test/2026-11-03-v7-dedup/dedup_check.py`**——结构唯一性 + 行数/字节变化 + 与 HEAD 差异块数上限，判据不过就当次回写不成立。根因是**用「整体写」（截断 + 拼接）改单文件**且改后只做了肉眼抽查；能给出「差异块 ≤ 预期数」的自检才允许整体重写，否则用定点替换。
  - 事故现场原样备份留 `test/2026-11-03-v7-dedup/V7-mangled-backup.md`（另有 `.gz`）；诊断与校验方法、行号地图、判据表写在同目录 `NOTES.md`。**改动仍未提交、未推送。**


- **2026-11-03 07:42:45** **SolarWinds NPM 采集编排调研回写 V7 §1.6 两行（SolarWinds / Celery+Redis）；`test/2026-11-03-solarwinds-npm-polling/NOTES.md` 建目录留一手出处与 B1~B9 待拍板表。产品代码零改动、没有拍板任何一项**
  - **触发**：用户「去调研 solarwinds 的 NPM 产品，他的采集是如何编排的，我们的产品可从他那借鉴什么」。**按 AGENTS「方案计划前先查开源参照」走**：查完必须落 §1.6 的三选一列（`直接依赖` / `只借用语义` / `不采用`），并写清它**具体怎么做**——取哪条、不取哪条各自成句，查不到的留痕。
  - **方法与抽查**：两个 Explore 子代理分头读官方文档（引擎/调度层、设备与采集层），一手页面 20+，逐字原文与 URL 落 `test/2026-11-03-solarwinds-npm-polling/NOTES.md`（设备层 1–10、引擎层 11–22、对照 1–13、**未核实 1–15**）。**方案自身也复核**：我另开四页逐字核对（`core-database-settings-sw1817` / `Optimization / polling engines` / `scalability guidelines` 整表 / `hco_2025-4`），**纠正一处口径**——`Up to 48,000 elements` 是 **per server (stacked NPM)**，默认频率下每个引擎的量纲是 *~12k elements*，两个数不能混着引用。
  - **★ 改变本轮判断的一条负向事实**：**NPM 全站没有「全局轮次锁 / 同设备互斥 / 租约续期」的公开机制**——拿官方 `sitemap.xml` 的 **4243 个去重页面名**按 `lock|lease|mutex|overlap|dedup` 与 `poll|engine|schedul|queue|utilization|timeout|retry` 两轮过滤，**无 polling lock / round lock / lease 类页面**。因此 §2.5.2 那把跨进程轮次锁与今晚刚验收完的续租**是自写**，没有业界现成物可参照；**不推测它内部怎么实现**，这条已按「查不到也要留痕」写进 §1.6。**版本线**：现行页面是 **SolarWinds Observability Self-Hosted（原 Orion Platform 线，NPM 2026.x）**，不是老 NPM 12.x，引用时不说成「NPM 一直是这样」。
  - **三选一落列（SolarWinds 行新增「2026-11-03 补核『采集是怎么编排的』」块）**：**取** ⑩ `Reapply`（改存量）vs `Submit`（只改新对象默认值）+ `Lock Custom Values` 这对动作的语义（正治我们「改 `P` 必须重启 beat、且看不出影响面」那个坑，B1）、⑤ 采集侧容量做成**常驻读数**（`Polling completion ≈ 100`、`Polling rate` 85% 预警、`Jobs Queued` 应为 0、`Average Execution Delay`、`Worker Processes ≥100 即作业挂住`，B2）、⑬「不同数据类型两张保留曲线」与 ⑭「重发现与轮询正交」两条**思路**（B3；**不动 180 天硬上限**）。**只借语义** ⑥ 元素数当**沟通量纲**（判据仍是 `Load(P)=ΣT_p95/P` 工时比，**不许反客为主**）、②⑦ 容量不足先加资源 / 先自恢复再切换（`*"If the same service fails within the default self-recovery period, a failover occurs"*` 与我们 §11.1 的 `Restart=always` + 8 秒自恢复同向）。**不采用** ④ **过载自动拉长轮询间隔**（`*"the polling intervals are automatically increased to handle the higher load"*`——准入的轮次**参与判定**：被跳过的轮不进可用性分母、漏一轮把在线终端推向离线阈值 `ceil(MAC_AGING_SEC/P)+1`，§10.1 撤销跨轮熔断的理由在此同样成立）、⑨⑪ 每类数据各自独立定时器（我们一轮内所有列**取样时刻同源**，跨列比对才成立）、⑫ UnDP 那种单 OID 自定义 poller（我们的旁路列是一轮内多列）、⑮ agent 化（现场全是交换机，且官方原话 *"Agents use the same methods for collecting data as agentless polling"* **否证了「上 agent 能省 poller」这个误解**）。
  - **另一行同时补齐**：**Celery + Redis 行**加了轮次锁这条线的三选一——`redis.lock.Lock` **不引入**（它的语义是「拿到就 block 等」，我们要的是「拿不到就跳过这一轮并把原因写进轮次记录」），只借 redis-py 的两条语义（Lua 比对 owner、续租独立定时任务），**Celery 本身不提供轮次互斥**（§2.5 的 autoscale / 预取量都不管这件事），已留痕。
  - **另记三条它的缺口，避免后人误当现成能力**：`Add Pollers` 屏的标准 poller 复选清单在现行文档里找不到一手页面；**agents 每引擎上限官方两页自相矛盾（1000 vs 500）**；**未发现任何「降频列 + 旧值保留」的现成对应物**——§4.3.9「整轮没采的列不许清掉已有值」仍是自写。
  - **B1~B9 全部只是待拍板、未动一行代码**（表在 `NOTES.md`，含每条的出处、作用面、我的建议）。其中**推荐先做 B1、B2**（都不碰判定路径，B2 正好补上今晚修重叠前缺的那类早期信号）；B6（过载自动退避）与 B7（独立定时器）明确不取。**本轮唯一未落的悬空编号 `B9'` 已在上条目里修掉。**

- **2026-11-03 01:04:03** **上线验收窗口跑完：A（重叠归零）/ B（TTL 不跌破租约）/ D（三个新信号全 0）全部通过；161 条连达梦的用例在同一窗口补齐（全过）。服务现已运行在新代码上**
  - **触发**：用户「今晚按你推荐的顺序把这本计划全部做完」，并预先定下两条处置原则——**失败只记录并按 §8.6 分诊**、**必须等满 20 轮**（不接受降到 15 轮）。C2 机制反向按推荐**未做**。
  - **时序（`PLAN.md` §9.1，全程 UTC naive）**：15:16:06 `stop netpulse-beat` → 等到在跑的 #4834 在 15:16:45 正常结算并**自己 `release()`**（TTL 变 `-2`）→ 15:17:05 `stop netpulse-worker` → **停完无残锁**（这条停法已回写 V7 §11.1：先 stop beat、等新轮出现且 TTL=-2、再 stop worker；反过来会把轮次砍在半途）→ 161 条达梦用例 **36.5 秒全过**（`record_round` 五条与 `ManualCollector` 两条都在其中、未跳过，上一轮标注的缺口就此补齐）→ 15:19:07/09 起 worker+beat（`NRestarts=0`）。
  - **A 通过**：重启后 **20 个有效轮（id #4861..#4916）三种配对口径重叠全部 0 次，峰值同时在跑 = 1**；改前对照用同一脚本、同一口径对 CST 18:30 之后 27 轮报 **2 次 / 最大 16.8 秒**（诊断窗口是 40 轮 19 次 / 190.6 秒）。**B 通过**：75 次采样 TTL 最小/最大 **375 / 385 秒**，当时现算租约 385 秒、判据下界 365 秒；重启后头 4 分钟连采 21 次 TTL 稳在 **398→399**（租约 403）——**旧写法这里会一路跌到 0**，这就是续租在线上的形态。**D**：`round_lock_degraded` / `round_lock_renew_failed` / `enforce_held_round_lock` 20 轮里全 0，且「只在为真时写入」的形状被线上验证（轮次记录里只有 `lock_mode`）。
  - **★ 三条计划里没预料到的新事实**：① **轮间隔不是「散成一串台阶」，而是被 tick 钉死在 300 秒 = `2×P`**（min 299 / 中位 300 / max 300，轮长 214 / 224 / 239 秒）——每轮跑完空等 60~86 秒才赶上下一个 tick，**本机利用率约 75%**；这是开发机墙钟 4~5 倍的产物，**生产上轮长 < `P` 时间隔就是 `P`，没有这个空档**，所以这条代价不外推。② **`collect_stale` 条数没降**（仍 77 条/小时），原因不是两把尺子还在，而是**间隔正好压在 `age > 2×P` 的线上**（7/19 个间隔略超 300）——**语义已对（用的是 300 秒不是 120 秒），但这让诊断 P2「把『轮长已超 2×P』与『真停摆』分开显示」的价值升格**：修完互斥后「间隔 = 2×P」在慢机器上是常态，横幅分不清这两种红就没有信息量。③ **C1 的线上生效判据必须是事件文案而不是条数**：`detail` 从 UTC 10~15 时的「超过 2×P（**P=60s**）」变成 UTC 16 时的「**P=150s**」——这是新代码真在跑的唯一硬证据。
  - **我自己的两个预测错在这里（按纪律先查自己）**：① 预测「生效后只剩 17 台不可达设备各一条/小时」的前提是间隔 ≈ 250 秒，实测 300 秒；② 看到 UTC 17:00 小时桶 **0 条**几乎读成「降下来了」，其实那一桶只覆盖到 17:02——**是不完整桶**。教训写成一条：**按小时计数当证据前先确认桶完整**，与 AGENTS「探针报的数字先查探针」同源。
  - **回写落点**：V7 §5.6 ①（验收读数挂在「上界取数口径」那条下）、§5.6 ②（文案判据 + 两个读错的坑）、**§11.1 两处**（「间隔 = 轮长向上取整到 `P` 的整数倍」从**推断改为实测**，并把安全停法写进残锁那段）、`test/2026-11-02-roundlock-fix/PLAN.md` 新增第九节（时序表 + 读数 + 三条新事实 + 剩余未做）、同目录 `NOTES.md` 状态改「已落地并验收通过」、`test/2026-11-02-collect-stall-diagnosis/NOTES.md` 的 P1 行去掉「待跑」并把 P2 的价值上调。**代码本轮零改动**（窗口前已完成），只新增只读脚本 `wait_and_verify.sh` 与日志 `verify-window.log`。
  - **服务现状（01:04 核对）**：api/worker/beat 三个 unit active，worker 日志 17:00 之后无 warning 及以上级别条目，轮次照常结算（#4921 dur 234.2s，60 成功 / 17 不可达），现算租约回落到 300 秒（40 轮窗口内最长轮长已低于 `2×P`）。**改动仍未提交、未推送。**


- **2026-11-02 22:45:42** **把「需要点头的两件事」排成一个上线验收窗口（`test/2026-11-02-roundlock-fix/PLAN.md` 第八节）；顺带更正上一条执行记录里两处说错的话。产品代码零改动**
  - **为什么现在做**：用户「把需要我点头的两件事按你推荐的方式加入刚才复核的计划中并落盘」。要点头的两件是**停/起 worker+beat（= 暂停周期采集约 15 分钟）**与**在这段窗口里跑那三条连达梦的用例**——它们互相挡路（批量写会把在跑的轮次拖慢，而验收 A/B 要的正是没被拖慢的干净轮次），所以**排进同一个窗口**，时序与每步判据写在 §8.1，停采期间界面会怎样写在 §8.2（横幅会红是真的停采、可用性分母按实际尝试轮次不会失真、不会推 `miss_rounds`，别读成新故障）。
  - **★ 复核 C 时查出一条会让反向用例白跑的问题**：**只把 `cap_sec` 压到 300 不会变红**——续租器每 10 秒把租约拉回去，且现状轮长 212.5/226.5/296.4 秒（最近 12 轮 min/中位/max）**都没超过 `2×P=300`**。所以 C 拆成两条：**C1（检测器能不能抓到重叠）已用修复前的数据完成、代价 0**（CST 18:30 之后 27 轮报 2 次 / 16.8 秒，B 也正确报 TTL 269/294 < 383）；**C2（线上真的靠续租才不重叠）必须同时停掉 `_start_renewer()` 并把租约临时压到 150 秒（一个 `P`），而且不能从 `cap_sec` 走**——`round_lease_sec()` 的形状是 `max(max(180,2×P), min(观测, cap))`，`cap=180` 会被外层 `max` 抬回 **300**（这是有意的：上限只夹历史段、不夹运维拍的 `2×P`，单测 `test_cap_only_clamps_the_history_not_two_p` 钉的就是它）；而**只停续租、租约仍 300 秒也不够**——最近 12 轮轮长 212.5/226.5/296.4 秒都没越过 300（今天下午 400~517 秒那批才越过），**A 可能整段不变红，那会是「反向用例白跑 45 分钟」**。**「反向用例要能真的失败」这条纪律，这次是以「我自己在写验收步骤时算错了一次钳位方向」的形式学到的。****「反向用例要能真的失败」这条纪律在这里是以「差点排了一个恒绿的验证步骤」的形式学到的。** 推荐**砍掉 C2**（它的判据在单测层已有反向 + 真 Redis 已核四条语义 + 检测器已被 C1 反向验过），若要「线上演示过一次」则窗口从 ≈2 小时 20 分延到 ≈3 小时，两者都不违反红线。
  - **更正上一条（21:51:02）里的两处措辞**：① 「这三条覆盖 `run_collect_round` 的整轮路径，是本修复唯一没被跑到的那段」——**不准确**：全仓没有任何单测端到端跑过 `run_collect_round`（`test_dm` 跑的是 `run_round(...)` + 离线 `fetch`）。真实缺口只有 **`record_round` 的达梦往返（新增三个键）**与 **`ManualCollector` 那两条现在会经过 `round_lease_sec(engine=…)` / `round_lock=lock` 的用例**，且已用**只读**探针补了一部分（`round_lease_sec(150, engine=真库)` 返回 512/600；`stale_collect_events(真库 77 台, period_sec=60/150)` 不抛方言错）。② 「未验证」那条里对 `verify_live.py` 退出码的记法——**上一步我误把 `| tail` 的退出码当成脚本的**，重跑不带管道后确认失败时返回 1 ✓（脚本本身没 bug）。
  - **顺带抓到一个「修复尚未上线」的活证据**：拿「最新采集时刻 +250/+400 秒」去问 `stale_collect_events` 三种周期都回 0 条，查下去是因为**本小时库里已写满 77 条 / 77 台 `collect_stale`**（全表 9117 条），把「每台每小时最多一条」的去重键占满——**这正是 C1 那把 120 秒尺子的 footprint，worker 一重启就该停止增长**，已列为窗口步 4 的第二判据并要回写 V7 §26/§27 相关处（§8.4 列了四处回写点）。
  - **未做的事**：没停过任何服务、没跑那三条连达梦的用例、没写业务库一行（本轮全部是只读查询）、**没改 `backend/` 一行代码**、没提交。改动的文件只有 `PLAN.md`（第八节 + 7.3 更正）、`NOTES.md`（状态与更正版）、本文件。


- **2026-11-02 21:51:02** **轮次锁修复落地（C1+C2+C3）：租约现算 + 轮次锁上续租 + 续租失败挡住本轮 `enforce`；改六个产品文件、新增 45 条回归用例。真机验收 A/B 仍待服务重启**
  - **触发**：用户「按你推荐的方法改，还是先制定修改计划并落盘」→ 上一条把方案落盘并自审；本轮「复核这份方案，做好修复与回归，然后再次落盘」= **复核 + 按推荐值实现 + 回归 + 回写四处文档**。待拍板四项按上一方案的推荐值执行：D1 **不做**「结算前比对 owner」、D2 `cap_sec=1800`、D3 窗口 **40 轮**、D4 函数放 **`collect_health.py`**。
  - **C1（bug）**：`collect_worker.py` 的 `stale_collect_events(session, switch_ids, moment)` 补 **`period_sec=period_sec`**——**复用同函数 `period_sec = configured_period()` 那个局部变量，没有再调一次**（一轮四百多秒，中途改 `P` 会让本轮的滚动与事件各用一个数）。修复前事件侧一直吃 `DEFAULT_PERIOD_SEC=60`（阈值 120 秒）而横幅吃 `2×P=300`：**同一件事两把尺子**，轮长 400 秒时几乎每台每小时白记一条「采集过期」（实测 6 小时 385 条）。
  - **C2**：新增 `collect_health.round_lease_sec(period_sec, *, session=None, engine=None, window=40, cap_sec=1800)` = `max(180, 2×P, 近 40 个有效轮最长轮长)`，**上界现算不写死 518**；有效轮三条判据（`settled` + `duration_sec>0`、**覆盖在册目标一半以上**、非全失败），覆盖判据**与 `dispatch_order` 逐字同口径**；**读不到一律退回 `max(180, 2×P)`，绝不因算不出上界而挡住这一轮**；`cap` 只夹历史段、不夹 `2×P`。两个入口（`collect_shell.tick()` / `manual_collect._run()`）都改成调这个函数——**手工侧只有 `engine`（它先拿锁再开 Session）**，所以函数自己临时开会话。真库现算：`P=150` 时 window=40 → **512 秒**、window=400 → **518 秒**（与诊断上界一致）。
  - **C3**：`RoundLock` 加 `renew()` / `renew_ex()` / `renew_failed()` / `degraded` / `renewal_running()`，`try_acquire` 记住 `self._owner` 与 `self._ttl_sec`，**只有真拿到 Redis 那把 key 才启动** `RoundRenewer`（独立线程、沿用 `RENEW_INTERVAL_SEC=10.0`）；`run_collect_round(round_lock=...)` 在投递 `enforce` 前查粘性失败位。**不做**「结算前比对 owner」（D1）：C3 之后锁整轮都续着，「结算时已易手」只在续租连续失败时出现，而那恰好被 `renew_failed()` 覆盖，再叠一道比对会逼出「比对失败这轮数据算不算」的两难。
  - **★ 复核与实现中查出七处「方案与代码不符 / 方案自身会落地即坏」，都已就地改掉**：① 方案要「新写一条 `PEXPIRE` 的 Lua」——**`_RENEW_LUA` 早就存在**（`host_lock.py:64`，`get` 比对 owner 后 `expire`），复用即可，**两条脚本意味着两个真相**；② `RoundLock` 原来**没有记住租约**（`try_acquire(ttl_sec)` 用完就丢），续租无处取值 → 新增 `self._ttl_sec`；③ 方案假设 `run_collect_round` 能看到轮次锁——**它根本看不到**（`tick()` 与 `manual_collect._run()` 都没往下传）→ 新增 `round_lock=None` 形参并由两个入口显式传；④ `enforce` 那道闸原来只是整轮里的一个 `if`，**只有连达梦跑完整轮才走到**（与 2026-10-29「`load_inputs` 漏搬 trunk 列、护栏静默失效而单测全绿」同形）→ 抽成模块级 `enforce_dispatch_decision()` 四种组合直接测；⑤ **初版续租把「锁丢了」和「Redis 断了」当成一件事**（都停掉续租线程）——一次抖动就会**亲手把 518 秒租约变成本轮余下时间没有互斥**，正是本次要修的重叠 → 拆成 `ok` / `lost` / `error`：`lost` 停手，`error` **继续试**（两者都置粘性位、都挡下发，保守一致）；⑥ `release()` 与在途那一跳有竞态：先清状态后停线程会让**空 owner 的续租失败位留给下一个用同一对象的轮次** → 改成「捕获 → 停线程 → 再清粘性位」；⑦ 我在往 V7 §11.1 回写时先写了「双峰 300/450 会**收敛成 `P` 一档**」——**这是过度推断**：锁不再中途失效后，下一轮只能在本轮结束后的第一个 tick 起跑，间隔应变成「**轮长向上取整到 `P` 的整数倍**」，**平均比修复前更长**，已就地改成「这是推断、重启后实测再回写」。这条与 AGENTS「探针报的数字先查探针」同源，**错的是我的推断不是数据**。
  - **回归**：新增 `backend/tests/test_round_lease.py`（24 条，SQLite 夹具，**不连达梦不连设备**）+ `tests/test_collect_beat.py` 补 `RoundLeaseTests` / `RoundLockWiringTests`（21 条），**每个正向都配反向用例**：单台探针轮不许把租约顶上去、`250 秒不传 period 必须产出事件`、`set()` 抛异常时**续租器没启动**、错 owner 的续租不许清零、显式 `False` 不许写进 `task_runs`、`ENFORCE_MODE=off` 不许报成「被锁挡的」；两个入口的接线**分别**断言（只测一边挡不住「漏改另一处」——旧写法正是两份复制粘贴）。**全量非 DB 单测 699 条全绿**、`compileall` 通过、`scan_endpoint_names.py` 91 个闭包全局名**零缺名**（本轮无新端点）。
  - **真 Redis 语义核验**（只读写后立刻删除的自检键 `netpulse:selftest:roundlock-*`，**不碰线上锁**）：自己的 owner 能把 TTL 从 20 拉回 300；**错 owner 返回 0 且 TTL 不变**（不给别人的锁续命）；易手后 stale owner 的 release 删不掉别人的 key；真 owner release 删除成功。同刻读到线上锁 `ttl=219`（旧代码），与「300 秒租约撑不住 400+ 秒的轮」互相印证。
  - **未验证与边界（要如实说）**：① **验收 A（重叠归零）/ B（TTL 不跌破租约−20）尚未跑**——新代码要 `systemctl restart netpulse-worker netpulse-beat` 才生效，且要攒 ≥20 个有效轮（本机 ≈2 小时）；脚本已备好 `test/2026-11-02-roundlock-fix/verify_live.py --since "<重启时刻 UTC>" --watch 90`，**改前基线已实测**：CST 18:30 之后 27 轮仍有 **2 次重叠、最大 16.8 秒**。② **`test_dm.py` / `test_offline_rest.py` / `test_running_config.py` 三条没跑**——周期采集正在同一库上跑，AGENTS 明令此时不做批量写（§4.3.8 记过 7.2→435.9 秒）；这三条覆盖 `run_collect_round` 的整轮路径，**是本修复唯一没被跑到的那段**。③ 验收 **C（反向用例：把租约压回 300 秒后 A/B 必须变红）** 需要重启两次，交给人执行。④ 本机墙钟是生产 4~5 倍，**这套参数不能拿去定生产的 `P`**；`round_lease_sec` 现算在生产由生产数据决定。
  - **回写落点（按锚文本，V7 行号会漂）**：**V7 §1.6** Celery+Redis 行补「只借 redis-py 两条语义、不引入 `redis.lock.Lock`、Celery 不提供轮次互斥（查不到也留痕）」；**V7 §2.4**（`LOCK_TTL_SEC` 那条之后）写轮次锁与 per-host 同构、以及「续租把时钟跳变的伤害从整轮压到 10 秒内」；**V7 §2.5.2** 新增租约与续租一整段 + 「两个入口各钉一遍」；**V7 §5.6 ①②** 就地标出「已落地」，并更正 ② 里「其余调用点都传了 `configured_period()`」——`stale_collect_events` 全仓**只有一个调用点**，别处走的是 `freshness()`/`is_collect_stale()`；**V7 §11.1** 两处（300 秒租约量化那句、`TimeoutStopSec=420` 那句补残锁最长 30 分钟与「不许启动清 key」）；**`AGENTS.md`** beat 那条补轮次锁租约/续租/挡下发/残锁四件硬事实；`test/2026-11-02-roundlock-fix/` 的 `PLAN.md` 加第七节执行记录、`NOTES.md` 状态改为「已落地，验收 A/B/C 待跑」。


- **2026-11-02 20:18:51** **轮次锁修复方案落盘 `test/2026-11-02-roundlock-fix/PLAN.md`（+ `NOTES.md`）；§1.6 已查一手源码；自审查出方案自身四处缺陷。产品代码零改动，等 D1~D4 拍板**
  - **为什么先出方案而不是直接改**：触发点是用户的「按你推荐的方法改，还是先制定修改计划并落盘」。C2/C3 改的是**采集互斥语义**（租约口径 + 新增续租），属 AGENTS 定义的「对既有设计做改动」——必须先查 §1.6、方案落盘、拍板后才写代码；只有 C1 是纯 bug。上一条明确写了「轮次锁那三条候选修法继续待拍板」，所以本轮**不动 `backend/` 一行代码**。
  - **要修的三条（按依赖顺序）**：**C1** `collect_worker.py:1430` 的 `stale_collect_events(...)` 没传 `period_sec`，事件侧吃 `DEFAULT_PERIOD_SEC=60`（阈值 120 秒）而横幅吃 2×P=300——**同一件事两把尺子**；**C2** 轮次锁租约 `max(180, 2×P)=300` 秒 **短于实测轮长上界 517.9 秒**（40 轮 19 次重叠、最大 190.6 秒、并行轮丢 39 台，出处是上一条更正后的 NOTES 结论四）；**C3** 轮次锁**没有续租**（per-host 锁有 `Renewer`，`RoundLock` 只有 `try_acquire`/`release`），17:02:33 那次 TTL 剩 23 秒→17:03:04 变 293 秒且 owner 变更就是它。**不做**候选 4「结算前比对 owner」，理由与代价写在 C3 末尾并列为待拍板 D1。
  - **§1.6 核查（读的是仓库锁定版本的一手源码，不是记忆）**：`backend/.venv/lib64/python3.11/site-packages/redis/lock.py:287 extend()` / `:319 reacquire()`、`redis/exceptions.py:80 LockError` / `:91 LockNotOwnedError`（已确认后者是前者的子类）。**三选一落在「只借用语义，不拷贝源码」**：取①续租必须比对「自己拿到锁时那一个 token」、不现读 Redis，②要能区分「不是我的锁」与「Redis 断了」。不作直接依赖的理由：本仓库的锁已是自研两层结构，换成 redis-py 的 `Lock` 会丢掉 §2.4 第 4 条的 `renew_failed()`「续租失败就停止写设备」语义，并出现「两套 owner 真相」。**另避开一个陷阱**：redis-py 丢锁时**抛异常**，本仓库 `Renewer` 是**记状态由调用方查**——轮次锁跟后者，不跟 redis-py。Celery 不提供轮次互斥，**「查不到也留痕」已写进方案第二节**，并需在落地时把 §1.6 的 Celery+Redis 行补成具体做法（该行现在只写队列与 beat，没覆盖锁）。
  - **★ 自审查出方案自身四处缺陷（都已在 PLAN/NOTES 里就地更正，不是事后补）**：① 上界取 `max` 而非中位 → **会被 `task_runs` 里的单台探针轮污染**，补「`counts.success ≥` 在册目标的一半」过滤 + 反向用例（纪律出处 `collect_worker.py:1169 dispatch_order` 的 docstring，同一件事它已经写过）；② `manual_collect.py:112-115` 是**先 `try_acquire` 再开 `Session`**，按原设计「从库里读上界」在手工入口拿不到会话 → 函数改为同时接受 `session`/`engine`，且 **DB 读失败必须退回 `max(180, 2×P)` 不阻塞整轮**（否则新增故障面）；顺带纠正一处口径错——诊断里的 1793 秒是**轮次间隔**不是 `duration_sec`；③ 我写的「其余三个调用点本来就传了」**不存在**：`stale_collect_events` 全仓**只有一个调用点**，别处调的是 `freshness()`/`is_collect_stale()`（`status_service.py:231`/`:359`、`alert_digest.py:116`、`httpapi.py:1123`/`:929`、`port_panel_service.py:474` 逐个核过都传了 `P`）——**把「判据的消费者」当成「函数的调用点」，属 AGENTS「拿没核实过的接口去问」那一族错误**；核完还发现 `collect_worker.py:1297` 的 `period_sec` 与 1430 同作用域，**所以 C1 应复用它而不是再调一次 `configured_period()`**（一轮四百多秒，中途改 `P` 会让本轮的滚动与事件各用一个数）；④ C3 原写「`client is None` 时不启动续租器」**只堵了半条降级路**：读 `host_lock.py:382-385` 见 `set()` **抛异常**时也会 `_fallback_acquire()` 返回 `True` 而 `self.client` 非空，此时 Redis 里的 key 不是本轮拿的 → 续租的 owner 比对必然失败 → `renew_failed()` 恒真 → **本轮 enforce 被静默取消**（另一方向还可能给别人的锁续期）。已改为 `RoundLock` 自己记 `_degraded`、续租器只在非降级时启动，并核实**per-host 那半有 `DegradableHostLock.degraded`（`collect_worker.py:279/294/311`→`:1529 lock_degraded`）而轮次锁这半没有对应物**——这是补缺的那一半，不是新加设计。
  - **待拍板四项（推荐值已给，未拍不动代码）**：**D1** 是否同时做「结算前比对 owner」→ 推荐**不做**（做了会逼出「比对失败这轮数据算不算」的两难，算则这道闸是装饰，不算则违反 `miss_rounds` 只在成功轮结算）；**D2** `cap_sec` → **1800**（900/不设也可选；租约变大后 worker 被 SIGKILL 会留**最长 30 分钟残锁**，是 C2 的直接副作用，须写进 V7 §11.1 且**禁止**用「启动时清理锁 key」去绕）；**D3** 窗口 → **40 轮**（与诊断口径一致）；**D4** `round_lease_sec` 放哪 → **`collect_health.py`**（`host_lock.py` 不该知道 `task_runs`）。
  - **验收方案里已写成可证伪**：A 用 `overlap_scan.py` 复跑要求重叠归零；B `redis-cli ttl netpulse:collect:round` 轮中不跌破 ~250 秒；**C 反向用例——把租约手工压回 300 秒，A/B 必须变红**（只验正向等于没验，AGENTS 明令）；D `CollectTickWiringTests`/`ClientReuseTests` 全绿、`miss_rounds` 与 barrier 分母不变，且**周期采集在跑时不在同一库跑批量写测试**（§4.3.8 记过 7.2→435.9 秒）。C2 要求**两个入口分别**有接线断言——2026-10-30 修的正是「beat 侧漏传锁」，一条只测单边的用例挡不住漏一处。
  - **未验证与边界**：本轮无任何真机验收数据（方案未落地）；本机墙钟是生产口径 4~5 倍，**这套参数不能拿去定生产的 `P`**；**未回写 V7**（回写落点写在 PLAN 第五节，按纪律用锚文本而不是行号——上一条刚踩过行号漂移）。
  - **改动的文件**：新增 `test/2026-11-02-roundlock-fix/PLAN.md`、`test/2026-11-02-roundlock-fix/NOTES.md`，本文件新增本条。**`backend/` 与 V7 / AGENTS.md 本轮未动**（V7/AGENTS 的改动仍属上一条已登记的文档更正，尚未提交）。


- **2026-11-02 19:40:33** **执行 `REMEDIATION-PLAN.md` 的五个阶段：P0/P1/P2 更正全部回写到 NOTES / V7 / CHANGELOG / AGENTS.md 四处，并把 8 个只读诊断脚本收进仓库**
  - **为什么现在做**：上一条把问题查清并排成了计划，用户指示「按顺序执行这个计划」。全程**仍然只读产品与库**：没动 `backend/` 一行代码、没下发命令、没改 `P`、没写业务库；轮次锁那三条候选修法**继续待拍板**。
  - **拍板三项按计划的推荐值落**（用户未单独特批，改判成本低，落点集中在 `REMEDIATION-PLAN.md` 第六节那张表）：① 试点窗口「5 轮/最大 111 秒」**已就地更正**为「只配连续 id 的严格下界」，主口径同一窗口是 **8 轮 / 115.1 秒**；② `CHANGELOG` 11:29:51 的历史原文**不回改**，更正记在 18:38:39 与 17:30:21 条目的子条目里；③ V7「一轮多久」条目**就地改数值、保留结论**，写法是仓库既有的 `~~原文~~（19:1x 更正：…）`。
  - **★ 阶段 0（证据先行）**：`/tmp/opencode/` 的 8 个源脚本**按映射逐个重写入库**（不是原样拷贝——两处合并、两处死代码段作废），加上统一口径与三个原诊断没有的能力，`test/2026-11-02-collect-stall-diagnosis/` 里共 10 个文件（`rounds_lib.py` 统一口径 + `overlap_scan.py` / `slopes.py` / `ranges.py` / `intervals.py` / `lock_signal.py` / `fd_window.py` / `redis_gap_windows.py` / `freshness_probe.py` / `health_snapshot.sh`），映射表与作废说明写在 NOTES 的「只读脚本出处」小节。**把证据先固化这一步放在最前是有意的**：之后每次改文档引用的都是能重跑的数，而不是记忆。顺带在代码层面堵掉 NOTES 教训 1 的坑——**所有取数改按 `--cutoff` 时间窗，不再有 `limit N`**；`side_cost.py` 读不存在的 `message["side"]` 那段与 `slow_trend.py` 按 `round_no` 分档那段**没有搬进来**（就是教训 2/3 本身）。
  - **P0 回写（三处一次改齐）**：NOTES 结论四 + 改善方案表、V7 §5.6 line 2702/2703/新增 2704~2708/2710、`CHANGELOG` 17:30:21 条目的标题与结论二。核心是把「观测到一次真实重叠（161 秒）」改成**同一批 40 个有效轮里 19 次重叠、最大 190.6 秒**（三种配对口径 19/19/10，**最大值都是 190.6 秒**，所以「一次 161 秒」在任何口径下都不成立），并补：并行轮当场丢设备（id 4605 `drop:27`、id 4553 `drop:39`+`timeout:14`，`reason=not_ready`）、重叠随截点递增（CST 11:29→0 / 12:30→3 / 13:55→8 / 16:42→19 次，**是系统性现象**）、轮长上界 **517.9 秒**（V7 原记 377~511），租约判据因此取 **518 秒**而不是 300。
  - **P1 回写（四处扩散同步，`age` 那条把根因写反了所以要连带改 V7 与 AGENTS）**：① `last_collect_time` 写的是轮次**开始**时刻（`collect_worker.py:1251` → `:1438` → `collect_store.py:372` / `collect_shell.py:103-108`），`age` 是锯齿形——**谷底 = 上一轮间隔（300/450 秒）不是 0，峰值 = 间隔 + 轮长**，横幅占空比 **89.7%~100%**，不是「每轮后段亮一下」；② 轮间隔**中位 344.5 秒、众数才是 300 秒**（初稿把众数当 median），300/450 双峰由 `collect_shell.py:82` 的 300 秒租约量化，**与 P0 是同一个缺陷的两面**，V7「每三轮里只有第一轮真跑」已标注取代；③ 波动成因补第四候选「重叠/锁竞争」并写清**内生性**（轮长>300 秒才重叠，只能证「不能排除」，不能定因果）；④ 「Redis 空档 95 分钟」归因更正为「**零轮次 97 分 16 秒，其中整机停机 73 分 58 秒，Redis 真不可用只有开机两段的约 14 分钟**」，落点包括 **V7 §11.1 line 4511** 与 **`AGENTS.md` line 215**——**后者是审计时才发现的扩散面，AGENTS 每次会话都被读，不一起改就等于让下一个 Agent 照抄错归因**。
  - **★ 执行中查出的四条新事实（初版计划里没有，已一并写入）**：① **初稿「已排除旁路列档位」方向是反的**——它按「本轮有没有 `T4`」分组（77 台错峰下几乎每轮都含 `T4`，那是时间点代理不是负载）；按**本轮旁路列总工时**四分位重分箱是**单调**的：低 10 轮 320.2 / 中 20 轮 394.0 / 高 10 轮 468.3 秒（`r=0.712`，只看全成功的 9 轮 `r=0.923`；MAC 段 `r=0.724`/`0.882`）。所以档位是最强的可测解释，**但这几乎是个恒等式**（并发稳定时轮长≈总工时÷并发），它只把问题改成「每台的工作量为什么摆」，并没解释后者；`T4` 台数本身 `r=−0.278`，不是驱动量。② 横幅**不是永远红**：结算那一瞬 `age` 掉回轮长，19:37:46 单次采样只有 4/77 台超阈值 → 新纪律「**拿横幅截图当证据必须带采样时刻**」。③ 全量有效轮的峰值同时在跑是 **3**，但发生在 **2026-10-30 14:22 那次停摆演练**（id 1284/1285 同秒起跑 + 1290 插入，V7 另有留档），**本次窗口峰值是 2**——两者必须分开写，否则「三轮并行」会被当成今天的新现象。④ **`ss` 的行数是连接数的两倍**：到 6379 的 ESTAB 行数 54 = 27 条 × 2（客户端侧 + 容器侧各一行），Redis 侧 `connected_clients=28`；初稿「稳定 78 个」大概率是某个时刻的行数，「fd 132/24」则没有对应实测（当次是 api 8 / worker 33 / beat 9）。
  - **P2 回写**：每张数字表补窗口截点与 id 区间（斜率表在 CST 16:42:56 精确复现；档位/锁表在 16:53；「最新序列 16:50~17:20」在两者**之后**，初稿把三个批次混在一页）；区间一律**原始值与过滤值双给并写明规则**（每台中位原始 `0.998~100.663`、并发原始 `12.944~15.840`、轮长原始 `216.1~517.9`；**初稿的 `14.1` 下限用任何自然规则都复现不出来**）；补敏感性（剔 drop/timeout 后 40 轮斜率 −0.453 → **+0.209**，「不单调」仍成立但**精确斜率不能当定值**）；`「本目录上一份 NOTES」`改为同级 `test/2026-11-02-collect-autostart/NOTES.md`；`lock_degraded` 补「`task_runs.py:116` 只在为真时写入，缺省即 false」；交叉引用 V7 §5.6 ②（事件侧阈值 120 秒 ≠ 横幅 300 秒）；NOTES 的「只读脚本出处」小节从 `/tmp` 改指本目录；`duration_sec` 与 `finished_at-started_at` 两种算法统一取前者（`511.4/320.8/428.4`，初稿的 `511.5/320.9/428.5` 是混用）。
  - **新增一条探针教训（NOTES 由三条变四条）**：**「人工挑对看」不是扫描**——它与其他三条的不同在于**偏轻不偏重**：不会让结论自相矛盾，只会把缺陷报小，所以最不容易被发现。结论四正是把「一次 161 秒」当成上界写进了权威文档。
  - **验收**：`overlap_scan.py` / `slopes.py` 重跑，四处文档同一组数字逐字对齐（19 / 190.6 / 517.9 / 518 / 344.5 / 0.998~100.663 / 12.944~15.840 / 73 分 58 秒 / 约 14 分钟 / 42 条 / 89.7%~100%）；残留旧数扫描显示 `161 秒`/`111 秒`/`每三轮`/`46.86` 等命中全部处于「更正 / 初稿 / `~~`」语境；**行号漂移已实测发生**（V7 §5.6 与 §11.1 插行后 4506→4511、4514→4521、4515→4522），所以收口改成**按锚文本重查**，编辑后行号表写进 `REMEDIATION-PLAN.md` 第六节；五个文件 `grep -c $'\r'` 全为 0（LF）。
  - **改动的文件**：`test/2026-11-02-collect-stall-diagnosis/`（`NOTES.md` 就地更正 + `REMEDIATION-PLAN.md` 执行记录 + 10 个只读脚本）、`V7.md`（§5.6 与 §11.1 多处）、`AGENTS.md`（`断点就在 broker` 那句）、本文件（17:30:21 条目就地标注 + 新增本条）。**产品代码零改动。**

- **2026-11-02 18:38:39** **上一条（17:30:21）的审计复核：查出 1 处 P0 事实错误 + 4 处 P1 机制/归因错误，更正计划落盘 `test/2026-11-02-collect-stall-diagnosis/REMEDIATION-PLAN.md`（本条只登记计划，未改任何结论正文）**
  - **为什么现在做**：用户要求「审计 NOTES 的正确性与完整性」，随后要求按推荐顺序制定修改计划。审计是对 `task_runs` 现算 + 代码引用逐条核实做的，全程只读（不写业务库、不下发命令、不改 `P`、不动 `backend/`）。
  - **★ P0（尚未回写，等拍板）**：上一条的「轮次锁 161 秒真实重叠、上界由 111 秒更新为 161 秒」**少算**。按统一口径（有效轮 = `settled=true` 且 `counts.failure!=77` 且 `duration_sec` 存在；重叠 = 相邻有效轮 `next.started_at < prev.started_at + prev.duration_sec`）重算，**上一条自己用的那个 40 轮窗口（CST 12:24:59~16:42:56，id 4474~4605）里就有 19 次重叠、最大 190.6 秒**（4604→4605），连续 id 严格口径也是 10 次、最大仍是 190.6 秒；161 秒那对（16:57:56 起 460.9s 与 17:02:56 起 320.9s，重叠 160.9s）**只排第 4**。后轮 4605 记 `counts={'drop':27,...}`、`reason=not_ready`，是并发的直接实证；重叠随截点递增（CST 11:29 窗口 0 次 / 12:30 3 次 / 13:55 8 次 / 16:42 19 次），**是系统性现象不是偶发**。牵连 V7 §5.6 line 2703 与本条正文，须一起改。
  - **★ 另外三处同一形状的少算/误读**：① **`age` 不是从 0 涨到轮长**——`last_collect_time` 写的是**轮次开始**时刻（`collect_worker.py:1251 moment` → `:1438 persist_round(now=moment)` → `collect_store.py:372` / `collect_shell.py:104-108`），所以一轮刚开始 `age` 已等于上一轮间隔（300/450 秒），横幅**几乎一直红**，比上一条写的「每轮后段越线」更严重；上一条「16:50:26 那轮仍在跑」也不成立（它 16:58:57 已结束，17:04 在跑的是 16:57:56 那轮），「630 秒未返回是观测窗口截断」的真实成因是**探针读了 start 口径的 `last_collect_time` 而不是 `finished_at`**。② **「轮间隔中位 300 秒」把众数当中位数**——实测中位 **344.5 秒**（40 轮）/ 350 秒（43 轮），300 是众数；300/450 的量化点是 `collect_shell.py:82` 的 `ttl=max(180,2×P)=300`，**与 P0 是同一个缺陷**，所以「实际节奏由轮长决定」只说了一半，「每投三次只有一次真跑」也不普遍成立。③ **「Redis 空档 95 分钟」归因错**——`journalctl --list-boots` 显示 boot -3 止 09:52:34、boot -2 10:58:35~11:03:52、boot -1 11:11:49~15:38:41：零轮次窗口里**整机停机 73 分 58 秒**，Redis 真不可用只有开机两段的约 14 分钟；「已修」只对 `restart` 策略成立。该误归因还同时写在 **V7 §11.1 line 4506** 与 **`AGENTS.md` line 215**（「断点就在 broker 没随开机回来」），AGENTS 每次会话都被读，是必须一起改的落点。
  - **上一条里证据强度不足的两处（也进计划）**：「每台中位 46.86~100.66 / 并发 14.1~15.8」是**未写明规则**的过滤值，原始值分别是 0.998~100.663 与 12.94~15.84，被剔掉的恰是重叠最重的轮（4553 有 39 个 `drop`、每台中位 1.00 秒）；而 `sum(per_switch_sec) ÷ 轮长` 结构上就≈`W`，**不能单独当「池子没卡住」的证据**。剔掉带 `drop`/`timeout` 的轮后，40 轮斜率由 −0.453 变 **+0.209**，最新 8 轮干净轮 **+30.371**——「不单调」的结论仍然成立，但精确斜率不稳健，不能当定值。四个斜率本身在 **CST 16:42:56** 截点可逐字复现，档位/锁两张表在 **16:53** 截点可复现，「最新序列 16:50~17:20」在两者之后：**三个窗口不是一个批次，正文未标注截点**。
  - **确认仍然成立的部分**：环境口径（77 台 / `P=150` / `W=19` / 三个开关）、横幅阈值 `age>2×P=300 秒`、轮次锁 `TTL=max(180,2×P)=300 秒` 且无续租、fd 那 208 轮 × 77 = 16016 次 `Errno 24` 是 V7 §4.5 line 2141 那起 58.8 小时事件的尾部子集、42 次 `Connection refused` 的时间范围、`task_runs` 里确实没有 `side` 与 `round_no`（三条探针教训全部成立）。
  - **本次改动的文件**：只新增 `test/2026-11-02-collect-stall-diagnosis/REMEDIATION-PLAN.md`（五个阶段 + 落点矩阵 + 待拍板三项 + 验收判据），并登记本条。**`NOTES.md` / V7 / `AGENTS.md` 的正文一行未改**——P0/P1 的回写要先拍板三件事（试点窗口的「5 轮/111 秒」是否一并更正、已定稿的 11:29:51 历史条目是否只加更正注、V7 line 4514 是就地改还是另起更正段），拍板前不动权威文档。
  - **计划自身的复核记录**：任务初稿有 8 处引用错误（行号 2702/2704/2705/4506 记成 2711/2703/4507、漏掉 `AGENTS.md` 这个扩散面、把 `/tmp` 的 8 个源脚本映射成 7 个而静默丢了轮间隔分布与 fd 归因两个证据来源、`side_cost.py`/`slow_trend.py` 里的死代码是整段而不是两处、三个脚本仍按 `limit N` 取数正是 NOTES 教训 1 的坑、Redis 不可用时长口算差 1 分钟），全部已核实并改正——**错的都是引用，不是数据**。

- **2026-11-02 17:30:21** **只读诊断「采集是不是每轮更慢 / 横幅为什么红」：证伪单调递增（是波动），并实测到轮次锁重叠【40 轮里 19 次、最大 190.6 秒】（本行原写「161 秒真实重叠」，2026-11-02 19:1x 全量扫描更正，见上一条与本条结论二）**
  - **为什么做**：用户在设备状态页看到红色横幅「采集已停摆」，且主观感受是「每执行一轮就要更慢一点」，要求检查这个规律是否真实并给改善方案。用户拍板「**先不动，只出诊断报告**」，所以本轮**未改任何产品代码、未写业务库、未下发命令、未动 `P`**，只做只读诊断 + 留档 + 回写事实。留档 `test/2026-11-02-collect-stall-diagnosis/NOTES.md`。
  - **结论一（证伪）【数字与成因两处经 19:1x 复核更正】**：「每轮更慢」**不成立**，是波动不是单调递增。同批有效轮的线性斜率随窗口翻转——全 40 轮 `−0.453`、最近 20 轮 `−2.222`、最近 15 轮 `+2.078`、最近 8 轮 `+24.018` 秒/轮。**但这四个数只在 CST `16:42:56` 往前数的 40 个有效轮（id 4474..4605）里成立，本条初稿没写截点**，而同一条里引用的「最新一段 16:50~17:20」在截点**之后**，不是同一批次；按最新数据（截至 `18:52:56`）重算是 `−2.879 / −7.442 / −7.717 / +0.638`，**仍然正负翻转，所以结论不依赖截点、精确值依赖**。CST `16:50→17:20` 实测 `511.5 → 460.9 → 320.9 → 264.0 → 290.1 → 428.5` 秒来回摆（`duration_sec` 口径实为 `511.4 / 460.9 / 320.8 / 264.0 / 290.1 / 428.4`，初稿混用过两种算法）。三条硬证据：**每台中位在 46.86~100.66 秒间摆、有效并发稳定 14.1~15.8 两个区间是筛过的，原始值是 `0.998~100.663` 与 `12.944~15.840`，且规则没写出来；`14.1` 这个下限用任何自然规则都复现不出来**。**更要紧的是并发这条证据本身证明不了「池子没卡」**：并发 = 每台合计 ÷ 轮长，两者同涨同落，比值结构上就≈`W=19`，区分不了「每台本身慢」与「重叠把它拖慢」。**「已排除三个成因」里有一条是量错的、还漏了一条**：① 旁路列档位是按「本轮**有没有** `T4`」分组的（26 轮 390.6 秒 vs 17 轮 417.3 秒，方向反）——77 台错峰下几乎每轮都含 `T4`，那是时间点代理不是负载；**按本轮旁路列总工时四分位重分箱是单调的：低 10 轮 320.2 / 中 20 轮 394.0 / 高 10 轮 468.3 秒（`r=0.712`，只看全成功的 9 轮 `r=0.923`；MAC 段 `r=0.724`/`0.882`）**，即档位**不但没被排除、它是最强的可测解释**，但这几乎是个恒等式（并发稳定时轮长≈总工时÷并发），它只把问题改成「**每台的工作量为什么摆**」。② 初稿**漏列第四候选：重叠/锁竞争**（同窗口 19/40 轮重叠，重叠轮轮长中位 418.7 vs 未重叠 377.4 秒）；⚠ 该分箱与轮长**内生**（轮长>300 秒租约才重叠），只能证「不能排除」，要定因果得加长租约做对照实验。③ 锁降级这条仍成立（43 轮全 `lock=redis`；`task_runs.py:116` 只在为真时写 `lock_degraded`，缺省即 false）。
  - **★ 结论二（新增事实，已回写 V7 §5.6；数字在 19:1x 全量扫描更正）**：轮次锁租约短于轮长**已经大面积真实发生重叠**——本诊断用的那个 40 轮窗口（CST 12:24:56~16:42:56）里 **19 次重叠、最大 190.6 秒**（id 4604 起 16:37:56 跑 490.6 秒，与 id 4605 起 16:42:56 重叠）；三种配对口径（相邻有效轮 19 / 任一对 19 / 只在 id 连续时 10）**最大值都是 190.6 秒**，峰值同时在跑 = 2 轮。**本条初稿写「一次真实重叠，161 秒」「上界由 111 秒更新为 161 秒」是少算**——原因是**人工挑对看**，只核对了 `16:50` 之后几轮；161 秒那对（`16:57:56` 起 460.9 秒 与 `17:02:56` 起 320.8 秒，重叠 160.9 秒）在同批数据里**只排第 4**（前三 182.6 / 170.5 / 161.9 秒）。V7 本节初记的「5 轮 / 最大 111 秒」同样是「只配连续 id」的严格下界，按主口径重算那个窗口是 **8 轮 / 115.1 秒**。同刻在 Redis 上观测到轮次锁 `netpulse:collect:round` 的 **TTL 从 23 秒跳成 293 秒且 owner 变更**——旧锁到期、新持有者抢到，旧轮次还要 2 分钟才结束，**这一条是机制证据，不是上界**。**新增的严重性证据**：并行轮当场就丢设备——与 4604 并行的 4605 记 `counts={'drop':27,'success':45,...}`、`reason=not_ready`，最严重的 id 4553 丢 **39 台** 另有 14 台 `timeout`；重叠随截点递增（CST 11:29 窗口 0 次 / 12:30 3 次 / 13:55 8 次 / 16:42 19 次），到 18:57 截点因轮长降到 265~286 秒而回落到 15 次。**「租约 300 秒 < 轮长、且轮次锁无续租」不是理论风险**（NOTES 结论四、V7 §5.6 line 2702 的待拍板项），三条候选修法**仍待拍板，本轮不动代码**；若按「实测轮长上界」定租约，本机当前取值应是 **518 秒**（517.9 上取整），不是 511 也不是 300。
  - **结论三（横幅根因，非新缺陷）【机制层写反了，19:1x 更正】**：`collect_health.py:63` 判据 `age > 2×P = 300 秒`，而实测轮长 216~517 秒——**阈值比一轮本身还短**，这半句没错。**错的是第二层：初稿写「`age` 从轮次开始时刻算、一轮内从 0 涨到轮长，故每轮后段必然越线」**。实际 `last_collect_time` 写的就是**轮次的开始**时刻（`collect_worker.py:1251 moment` → `:1438 persist_round(now=moment)` → `collect_store.py:372` / `collect_shell.py:103-108`），所以 `age` 是锯齿形：**谷底 = 上一轮 start-to-start 间隔（300/450 秒）不是 0，峰值 = 间隔 + 轮长（实测约 565~586 秒）**；按最新 7 轮（轮长 269~317 秒、间隔全 300 秒，19:37 复核）算 **`age>300` 占一个周期 89.7%~100%**，**横幅几乎常红，不是「后段亮一下」；但也不是永远红——结算那一瞬 `age` 掉回轮长，19:37:46 单次采样只有 4/77 台超阈值，所以拿横幅截图当证据必须带采样时刻**（复现 `test/2026-11-02-collect-stall-diagnosis/freshness_probe.py`）。连带两处归因也错：「诊断时点 `age=824 秒`，因为 `16:50:26` 那轮仍在跑」——那轮 511.4 秒、CST `16:58:57` 已结束，17:04 在跑的是 `16:57:56` 那轮；`age=824` = `16:50:26→17:04:10`，成因是 `last_collect_time` 还停在**那一轮的开始时刻**（本轮未结算）。「630 秒未返回是观测窗口截断」也不是窗口问题，是**探针读了 start 口径的 `last_collect_time` 而没读 `task_runs.finished_at`**。**77/77 台超阈值现已复核并留可复现出处**（CST 19:05:26 采样 `select id,name,last_collect_time from switches where vendor='huawei' and is_active=1`，77 台 age 全为 450 秒；初稿只存了结论没存查询）。「轮间隔中位 **300 秒**」是**把众数当中位数**（实测中位 344.5 秒 / 43 轮窗口 350 秒，众数 300 秒出现 14 次），「beat 每 3 投 1 跑」也不普遍成立：分布是 **300 秒 19 个 + 450 秒 9 个**的双峰，定量点除 `轮长 > P` 外还有 **`collect_shell.py:82` 的轮次锁租约 `max(180,2×P)=300` 秒**——**与结论二那条重叠是同一个缺陷的两面**，V7 §11.1「一轮多久」那条的「每三轮里只有第一轮真跑」「周期性显示采样过期」两句已按此标注取代。另分清两条尺子：横幅用 `configured_period()`=150 → 阈值 300 秒，而事件侧 `collect_worker.py:1430` 未传 `period_sec`、落到默认 60 → 阈值 **120 秒**（V7 §5.6 ② 已记，属待拍板）。改善推荐项仍是 **P2a「不改产品、接受开发机口径」**（成本 0，V7 已明写「别为此调大 `P`」），**但理由要改**：横幅既然约 90% 时间常红，等于这块横幅在开发机上几乎没有信息量，**P2b「把『轮长已超 2×P』与『真停摆』分开显示」的价值比初估的高**，拍板时别按「只是后段红」来权衡。
  - **顺带复核的两个历史故障（① 仍确认是既有事件的尾部；② 的归因经 19:1x 复核写错了，已连带更正 V7 §11.1 line 4511 与 `AGENTS.md`）**：① fd 耗尽——本次 208 轮 × 77 台 = **16016 次 `Errno 24`**（CST 00:01~08:39；`fd_window.py` 复算：该窗口 id 3971..4386，全库全失败轮 1407 行，与 V7 §4.5 line 2141 的「10-30 21:51 → 11-02 08:39、1405/1528 轮、58.8 小时」同源），窗口完全落在其内、归因一致，**是同一事件的尾部子集**；修复见 `CHANGELOG` 08:51:52。**但初稿那句「三个 unit `LimitNOFILE=65535`，fd 132/24，到 6379 的连接稳定 78 个」三项都不可复现，已换成带命令/PID/时刻的复测**（`health_snapshot.sh`，CST 19:07:12 / 19:07:33 / 19:08:04 三次采样）：`LimitNOFILE=65535` 三个 unit 都是；fd 是 api `PID 3353`=8 / worker `PID 3387`=33 / beat `PID 3417`=9；到 6379 的 ESTAB **行数 54**（三次不变），**按进程聚合的条数是 27**（worker 主 10 + 两个 Celery 子进程 8/7 + beat 2），Redis 侧 `connected_clients=28`。**「78 个」既不是条数也不是行数——容器网络下同一条连接在 `ss` 里出现两行，行数 = 条数 × 2**，初稿那个数没写口径。`LimitNOFILE` 是兜底不是修复这条**不因数字变好而撤销**。② **初稿写「Redis 空档 95 分钟」把整段空档记在 Redis 头上，归因错**：按 `journalctl --list-boots` 与库内前后两轮（id 4436 / 4441）重排时间线（`redis_gap_windows.py`），零轮次 CST `09:44:09→11:21:26` = **97 分 16 秒**（按末轮结束 09:46:01 起算是 95 分 24 秒；初稿 95 与 V7「1 小时 37 分」两个都对、差在基准，正文必须写明用哪个），**其中整机停机 73 分 58 秒**（09:52:34→10:58:35、11:03:52→11:11:49），机器只开着约 23 分钟，**Redis 真连不上是开机那两段共约 14 分钟**，42 条 `Connection refused` 也只覆盖这两段（10:58:53~11:20:51）——初稿「worker **同时**报 42 次」让人以为整段都在拒连。**准确说法：「零轮次 97 分钟，主因是机器没开着；开机的 23 分钟里 Redis 有约 14 分钟连不上」**。`restart: unless-stopped` 那一半确实已修（11:29:51 / 12:12:52 留痕仍有效），但「已修」不等于「这段空档已解释」。另 `StartedAt=07:40:22Z`（=CST 15:40:22）是 boot 0 之后容器重启的时间，**只能证明当前策略对，不能当上午那次处置的证据**；`CHANGELOG` 11:29:51 写的「机器 11:12 重启」也只记了 boot -1 那一次，当天实际是 **09:52 关机 / 10:58 开机 / 11:03 关机 / 11:11 开机**四个事件（历史条目按纪律不回改）。
  - **四条探针教训（都实际踩到，已写进 NOTES；第 4 条由 19:1x 复核补上，即本条被更正的那件事）**：⓪ **「人工挑对看」不是扫描**——只核对 `16:50` 之后几轮就写下「观测到**一次**重叠（161 秒）」，据此把 V7 上界从 111 秒「更新」为 161 秒；全量扫描同一批数据是 **19 次 / 190.6 秒**，161 秒只排第 4。**这种探针错的特殊性在于它偏轻不偏重**：不会让结论自相矛盾，只会把缺陷报小，所以最不容易被发现。① `limit 60` 截断导致误判「0.3 秒轮次未落库」——按 `id desc limit 60` 恰好落在故障恢复后，改按**时间窗**查询才发现它们躺在 `#4052~#4067`；② 读了 `record_round` **从不写**的 `message["side"]`，把「字段不存在」当成「侧列 0 台」；③ `round_no` 不在 `message` 里（真实字段是 `side_round_no` / `side_tiers`），按它分档的分析全打 `None`。**四条同源：错的是探针不是数据**，与 AGENTS「探针报的数字在归因到设备之前先查探针」一致。
  - **回写**：V7 两处——§5.6 line 2702 ①（轮次锁租约）补锁易手的现场观测并记上界，**上界后经 19:1x 全量扫描由 161 秒更正为 190.6 秒，本条与 V7 都已同步更正**；§11.1 line **4514/4515**（原写 4513，行号已核）补「轮长是波动不是单调递增」的证伪结论（含已排除的三个成因与「成因未查实挂 §十五」，其中「三个成因」后经复核**漏了重叠/锁竞争这一个**，见 18:38:39 那条）。**未回写**：fd / 横幅阈值机制两条仍确认与既有条目重复；**「Redis 空档 95 分钟」那条经 boot 时间线复核，归因有误（主因是整机停机，不是 Redis 没随开机回来），V7 §11.1 line 4506 与 `AGENTS.md` line 215 里的同一说法一并更正（更正内容见 18:38:39 那条与其后的 P1 回写）**。

- **2026-11-02 12:20:56** **核查「日常巡检 / 闲置端口 shutdown」：方案里没有 → 两轮调研 → 新增 V7 §二十八（**未拍板**）与 §1.6 三处补核 + 一行新增**
  - **为什么做**：用户问「方案里有没有日常巡检相关功能，比如把长期没有设备连接的交换机端口下发 shutdown；如果没有，调研成熟产品怎么做，再给推荐」。**核查结论是没有**，且四处独立核实：V7 全文 `巡检` / `闲置` / `未使用` / `unused` / `idle` / `compliance` **各 0 次**（5 次「合规」全在等保/个人信息/vsdx 校验那几个别处）；13 个页面没有巡检或报表页；`celery_app.beat_schedule()` 只有 `collect_tick` 与 600 秒 `status_maintenance`，**没有任何按天/按周的核对任务**；`switch_ports.admin_status` 全仓唯一写入方是 `collect_worker.py:777`（采集轮回写），**除准入判定链外不存在任何下发 shutdown 的路径**。
  - **且这是设计使然不是遗漏**：AGENTS 第一条 must 是「默认动作 `alert`，`shutdown` 只在**有策略命中**时才发」，§2.5 另有同族先例「**禁止任何自动停采**——自动动作在恢复后更难发现」。**「长期空闲 → 自动关」一进来就撞这两条**，所以本节把它写成「报表 + 人工批量整改」而不是「又一个自动阻断器」。
  - **★ 但现场已经在手工做这件事**（只读 SQL 现查，全程 `ENFORCE_MODE=off`）：`admin_status='down'` **78 个口，其中 `role=user` 73 个**——**有人在手工关闲置口，但没有判据、没有清单、没有回滚凭据**；`oper_status='down'` 且从未出现在台账与位置历史的 **1480 个**（user 1269 / trusted 176 / downlink 21 / management 8 / unknown 4 / uplink 2），扣掉已关的 → **1402 个**候选；`oper_status='up'` 但 `mac_count=0` 的 **124 个**——**这就是「拿 MAC 数当闲置判据」会误判的现场活证据**；固件在 `SHUTDOWN_TESTED_FIRMWARES` 内 **71/77 台**（白名单 9 条 / 13 种固件，逐条读 `checks.py` 的实际 frozenset，**不凭印象**）；`user` 口**宽口径 1874 个从未被 `port.role` 审计触达**（2041 个 user 口里；审计 607 行、去重 592 个口，最近一次人工改角色停在 2026-10-28），A4 的靶子是**窄口径 594 个**（未触达**且此刻口上有终端**）；**在册端口总数 2485**（不是 §二十五 早期引用的 2469）。所以真问题不是「要不要发明功能」，而是**把已经在做、但没有凭据的事做成有判据、有审批、有回滚**。
  - **★ 数字全部补了可复现脚本，并当场更正正文三条**：第一版这批数是手打的查询、**没留脚本**，按「并排表里的每一个数都要有一手出处的脚本背书」补 `test/2026-11-02-idle-port-patrol/verify_idle_scale.py`（**纯 SELECT，一行都不写**）。重跑结果更正了 **1458 → 1480**、**152 → 124**、**1888 → 1874**，并查出一条**性质**错误：`poe_enabled` **不是「全库恒空」（NULL），而是「全库恒 `False`」**——2485 行没有一行 NULL，`False` 是 `Boolean, default=False` 的默认值，**没有任何解析器写过真实 PoE 状态**。这个差别不是措辞：**恒 `False` 承载不了「这个口没供电」这条信息**，拿它当判据等于「所有口都判成不供电」，与恒 `'online'` 的 `switches.status`（§2.5）是同一类**永假/永真值**，只是方向相反。同时把「时点值」写进正文（`up 且 mac_count=0` 那一格在 20 分钟内就从 128 变到 124）。
  - **另一处按纪律撤回的写法**：§28.4 前置 ③ 原先写了 `display poe ifindex` 这个**没核过的命令名**——按「厂商命令必须对着真机核」改成「读设备配置原文里的 PoE 行，**具体命令本轮未核，落地前必须按 §十五 上真机核一次并留回显**」。

  - **两轮调研的两条硬结论**（一手 URL 逐条留档在 `test/2026-11-02-idle-port-patrol/`）：① **判据不许建立在 `mac_count` 上**——Netdisco 的 `node_freshness` 原文把「终端从 FDB 消失」与「端口空了」当**两件事**并为此留宽限期，它的 `portctl_uplinks`（默认 false）用「口上有多个 MAC」判上联并**默认拒绝关它**（MAC 只在否决侧），而**华为设备侧官方对「闲置」的唯一定义是物理层**（「没有连接电缆或光纤」）——连厂商文案都不给 MAC 阈值；一致形态是「**链路状态 + 流量**」。② **业界没有「闲置端口自动 shutdown」的现成参照物**：SolarWinds NCM 的合规引擎**只搜配置文本**（*"Each rule defines a search string that either must or must not be present in a configuration."*），**引用不了接口 oper/admin 状态与 MAC 数**（那些在 Inventory/SWIS，两个引擎不通），"unused ports" 在 174 页官方文档 **0 命中**，只有一个**人工发起的一次性** Quick Job "Close Unused Ports on Switches"；NetBox 官方明写 *"automated import of live network state is strongly discouraged"*；华为 eSight / NCE-Campus **未找到**该功能。**→ 判据只能自采自建**，§28.4 的四个前置因此是硬门槛。
  - **可照抄的三条形态**（都不需要动红线，反而印证既有设计）：**保存是 per-operation 显式勾选**（NCM `Write config to NVRAM after execute`，与 §21.6 同）；**判定与下发是两个解耦 job 类型** + 规则级 `Test Rule Against Selected Config` 干跑 + 渲染命令预览 + **独立、默认关闭、可开关的审批系统**（对应我们的 `dry_run` 档与 `enforce_draft` 补偿草稿）；**华为 NCE-Campus「终端防私接」的端口阻断（`端口阻断：将接入设备的端口 Shutdown`）也是管理员勾选式**，其护栏是「自动排除上行/堆叠/mlag peer-link/三层口 + **新增要手动加入** + **排除丢失只发 `ALM-299979` 告警、不自动修**」——**这条链在成熟产品里也会漏**，所以 §28.2 新增第 4 条要求清单**逐口显示「因哪条护栏被排除」**，不能只报一个「可整改口数」。
  - **推荐形态 A**（§28.3，**待拍板 D7–D10**）：`GET /api/v1/port-audit` 只读清单 → 人工勾选 → `POST /api/v1/port-audit/apply`（**只接受 `port_ids[]` + 幂等票据，不接受请求体自报端口状态**，同 §5.6.2）；下发**完整复用 §5.6 链**（快照 → 下发 → 回显 + 读回 → **不 save** → 固件白名单 → trunk/voice 按**设备原文**再判一遍）；记录落**新建第 30 张表 `port_remediation`，不复用 `block_records`**（闲置整改不是准入事件，混进去会污染「同端口只保留一条未释放成功记录」那条约束）。**B（自动 shutdown）否决**；**C（只出报表）是不补前置 ① 时的下限**。四个前置按依赖顺序：端口链路历史（**变更日志式** `port_state_changes`，只在变化时写一行；**不做每轮快照**——2485 口 × 576 轮（`P=150`）= 每天约 143 万行，违反 §26.6 同一条纪律）、`ifInOctets`（**现在一个接口计数器都不采**，按 T4 档 60 轮一次加，守 §4.3.9「整轮不涨 + 旧值保留」）、PoE 真相（取不到就整台不进清单，同 §5.1 voice VLAN 的处理）、角色复核（宽口径 1874 个未触达的 `user` 口默认不进可提交集；副产品：闲置清单同时是 A4 的靶子清单）。
  - **口径血缘（防止后人把这四组数当成互相矛盾）**：宽口径 **1888 → 1874** 的差 **不是回归**，是 2026-10-28 那次「`+16` 个聚合口 `Eth-Trunk*` 建成 `switch_ports` 行、端口总数 2469 → 2485」的必然结果（该条已在 CHANGELOG 显式标过「口径变化，不是缺陷」）；窄口径就是**既有指标 `P1`**（定义「`user` + 有终端 + 未确认」，见 `test/2026-10-27-progress-review/`），它的时间序列是 **634**（10-27 计划）→ **627**（10-27 实盘）→ **616**（11-02 早的进度评估）→ **594**（本轮脚本现查）——**判据含「此刻 `mac_count>0`」，所以它必然随时点漂，不是回归**。**本轮脚本的「窄口径」与 `P1` 是同一个东西，不要另起第五个名字**。**结论：只有带日期与口径的数才有意义**，`verify_idle_scale.py` 的输出快照已贴在评估正文 §二。
  - **★ 撤回一条自己上午写下的结论**：第一版评估里写的 CIS 条目号（IOS **2.2.1** / NX-OS **2.1.1、2.1.2** / v6.1 **2.2.1、2.2.2**）、「CIS 明确区分管理口」、「CIS 全文没有闲置时长判据」、以及「NX-OS `shutdown` 的 delay 参数默认 100ms」**全部撤回为未核实**。成因是**把「检索命中的原文片段」当成「核实过原文」**：CIS 的 PDF 下载实际指向 `workbench.cisecurity.org/cis/api/v1/file/<id>/download`，**需 Workbench 登录**，本次返回 Not Found，**正文一行都没读到**——这是 AGENTS「拿没核实过的标识符去问设备」那条错误形状在**文档侧**的同款：**片段能引证一句话，不能引证一个编号**。顺带查出一条**已核实的负向事实**：CIS 全部基准目录页（1.8 MB 全文检索）对 "Huawei" **0 次命中，没有华为交换机基准**，所以它即便核到原文可迁移性也很低——§1.6 新增的 CIS 行因此标 **不采用 / 只作方向性佐证**，§28.3 的判据出处落在 Netdisco 与华为设备侧文案上，**不落在 CIS 上**。
  - **落点**：V7 新增 **§二十八**（§28.0 现场规模 / §28.1 产品口径表 / §28.2 **四条**硬约束 / §28.3 推荐形态 / §28.4 前置缺口 / §28.5 备选 / §28.6 待拍板 D7–D10，整节标 **未拍板**）；§1.6 的 SolarWinds 行补第二轮四条事实、Netdisco 行补 `portctl_*` 与 `node_freshness`、NetBox 行补官方那条 discouraged 原文、**新增「华为 eSight / iMaster NCE-Campus」行与「CIS Benchmark」行**；留档 `test/2026-11-02-idle-port-patrol/`（评估正文 + NOTES，含四条坑）。
  - **本轮没做的事**：**没连任何设备、没下发任何命令、没写业务库一行、没跑单测**（周期采集在跑，§4.3.8）、**没写任何实现代码**——D7–D10 未拍板前不动代码。`hwIfInterfaceUpDownTime` 的 OID 原文与真机取值**本轮未核**，落地前须按 §十五 补一次真机 GET。

- **2026-11-02 12:12:52** **把「启动项目 = 采集自动开始」落成代码与部署参数：启动入口收归 systemd、三个 unit 补 TCP 就绪门、`netpulse.env` 模板改 1、Redis 重启策略写进 compose**
  - **为什么现在改**：上一条（11:29:51）实测回答了「不会自动开始」，但**只做了运行时处置**（`docker update`、手工拉起容器），仓库文件一行没动——那正是它自己写下的纪律「重启策略要写进 compose 文件，`docker update` 会在重建容器时丢掉」。这一条把那三处纪律落地，并修掉同一批评估里查出的**更根本的一半**：`scripts/netpulse.sh` 只 `nohup` Web 进程，worker/beat 从来不在它管辖内，所以「启动服务」与「采集在跑」之间**没有因果关系**。
  - **★ 启动入口收归 systemd**（`scripts/netpulse.sh`、`scripts/netpulse_manager.sh`）：`start/stop/restart/status/enable/logs` 改为 `sudo systemctl` 三个 unit 的包装。**旧写法的后果不是「少起了两个进程」，而是「以为重启了、跑的却还是旧采集」**——`restart` 只换 Web 进程，worker 仍跑旧代码、beat 仍按导入时求值的旧 `P` 投（§11.1 那条「改 `P` 必须重启 beat」在这个菜单里根本没有出口）。`foreground` 与 `--port` 保留为**临时实例**（只 Web），脚本会打印「不启 worker/beat，周期采集不会跑」，避免它被当成部署路径。端口与开关**一律从 `/etc/netpulse.env` 读**，脚本不再自带一份默认值——否则「脚本里看到的」和「服务实际跑出来的」会分叉，这是本仓库反复踩过的那类「两份真相」。
  - **★ 三个 unit 补依赖 + TCP 就绪门**（新增 `scripts/netpulse-wait-tcp.sh`，`Wants=/After=docker.service`，`ExecStartPre=… 90 <host:port>`，`TimeoutStartSec=180`）：**api 只等达梦 5236、不等 Redis**——Redis 不可用时读可降级、写必须拒绝（§2.4），这种时候**界面更要开着**才能让人看见「采样过期 / 停摆」，把可降级的依赖做成启动前置条件等于自己把它升级成致命的；**worker 与 beat 等 6379**——broker 断了它们无事可做，而 Celery 自带重连会让 `systemctl status` 永远显示 `active`、日志里只剩退避重试，「进程活着但零轮次」正是上一条空档读不出来的形态，就绪门退 1（交给 `RestartSec` 重来）反而可见。判据用 bash `/dev/tcp`，不依赖 python/redis-cli/nc——`ExecStartPre` 的 PATH 很干净，少一个依赖就少一种「只有开机的服务看到、人工在终端看不到」的差异。
  - **★ `netpulse-worker` 的 `TimeoutStopSec` 180 → 420**：本机实测一轮 **406.80 / 510.83 秒**（生产口径的 4~5 倍，§2.5 记过），而 Celery 收到 SIGTERM 是温关机——按 180 秒到点就 SIGKILL，**可能正好落在写库中途**。这次重启当场撞上在跑的轮次：那轮跑完（510.83 秒，`round_id=20261102T034352975678` 正常结算）进程才退，**新值救回了这一轮**。
  - **★ 运行参数模板改 1**：`scripts/systemd/netpulse.env` 的 `SNMP_COLLECT_ENABLED` 0 → 1，装机即自动采集。**代码默认值不动**（`collect_shell.snmp_enabled()` 仍只认显式 `=1`，离线夹具与单测不受影响），`ENFORCE_MODE=off` 不动——所以「打开采集」仍然只是每轮真发只读 SNMP，不连 SSH、不下发命令（AGENTS 那条硬约束原样保持）。**为什么模板要从 0 改**：0 的历史理由是「阶段 B/C 别把半成品跑进观察窗口」，那个阶段已结束；而留在 0 的代价是「覆盖装机把运行参数打回关闭」，其症状只是页面上「采样过期」，**没有任何报错**，很容易被读成「设备全挂了」。
  - **★ Redis 的 `restart: unless-stopped` 写进 `docker-compose.redis.yml`**：上一条只做在容器上，重建即丢。选 `unless-stopped` 而非 `always`：人工 `docker stop` 之后不要在下次开机被自愈推翻——**停采是决定，不是故障**，与 §27「`SNMP_COLLECT_ENABLED=0` 时不发采集停摆」同一条口径。
  - **实测（本机，非模拟）**：`sudo cp` 三个 unit → `daemon-reload` → `systemd-analyze verify` 通过（只报一条无关的 dbus 警告）→ `./scripts/netpulse.sh restart`（**4 分 15 秒**，温关机让在跑的轮次先落地）。就绪门三行 `TCP 就绪：127.0.0.1:5236 / 6379 / 6379` 落 journald；beat 11:52:29 投 `collect-huawei`；worker 11:59:17 回 `succeeded in 406.797s: dispatched=True, round_id=20261102T035232187708`；库内 `task_runs` 该轮 `settled: true`、成功 62 / 不可达 15，`switches.last_collect_time` 与 `switch_status.observed_at` 同步前进。**全程没有调用 `POST /api/v1/collect/round`**——轮次只由 beat 产生。
  - **顺带核实的一次真实故障（不是本次改动造成）**：重启后两轮里不可达从 1 台涨到 **15 台**（`192.127.241.45/46/50~61/63/64`，`last_error` 两通道都写了：`icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应`，正是 A6 那条「两通道都失败要同时写两条」）。**按「先查探针」纪律另行核实**：用 `/usr/bin/ping` 在 shell 里逐台打（不走产品路径），**15 台全部不通**，而对照组 `.26 / .21` 通（RTT 3~5 ms）→ 判读为**设备侧/网络侧真实事件**，不是门控误判，也不是本次重启的副作用。产品把状态如实降为 `unreachable` 是对的行为。**这一批 IP 集中在 241.45~64 一段，值得现场看一眼那台上联或那段供电。**
  - **未做（不要当成已完成）**：① **轮次锁租约小于慢轮耗时这条仍未修**（上一条记的 `max(180, 2×P)=300` 秒 vs 实测 406 秒轮次，且轮次锁没有续租）——**本次改动让采集连续跑，撞上它的概率上升**，三条候选修法仍待拍板；② 判据 1（真机断电 → 一轮内 `unreachable`）本轮**意外获得了一条近似证据**（15 台同时两通道失败且外部 ping 不通），但**它不等于那条判据已完成**——没有人工断电的起止时刻；③ 生产口径的轮长与 `P` 是否该从 150 上调，仍按 §2.5 要人工确认，**本次没动 `P`**；④ 没有做 `git commit`（用户未要求）。
  - **回写**：V7 §11.1 补三条（启动入口收归 systemd、就绪门的取舍与「api 不等 Redis」的理由、轮长以实测为准 + `TimeoutStopSec=420`），并把「三个 unit 目前没有任何一条把 Redis/达梦列进依赖」和「重启策略要写进 compose」两条纪律标成**已落地**；AGENTS.md 的 systemd 那条同步；留档在 `test/2026-11-02-collect-autostart/`（含只读核对脚本 `verify_autostart.py`）。

- **2026-11-02 11:29:51** **实测回答「开机后采集会不会自己跑起来」：不会，断点在 Redis；顺带查出轮次锁租约小于慢轮耗时（待拍板）**
  - **背景**：用户问「项目启动后数据采集会自动开始吗」。答案是**应用侧会、整链不会**，而且这次是**当场抓到的活例子**——机器 11:12 重启后，三个 unit 都 `enabled`（11:12:13 全部 `active`）、`SNMP_COLLECT_ENABLED=1`、beat 一起来就投轮，但 **Redis 容器是 `restart: no`**，开机没回来 → broker 断 → **beat 与 worker 每 32 秒打一次 `Connection refused`，进程状态仍是 `active`、界面仍能打开（达梦容器是 `restart=always`，库通着，把问题盖住了），而采集零轮次**。空档 **09:44 → 11:21 = 1 小时 37 分**，最后一轮停在 `task_runs` 4436。
  - **已做的处置**：`docker compose -f docker-compose.redis.yml up -d` 拉起 Redis（`PONG`、6379 有监听），并对**运行中的容器**执行 `docker update --restart=unless-stopped`（与 dm8 同策略）。恢复后 beat 11:21:23 重连、worker 11:21:25 `ready`，首轮 4441 = **76 成功 / 1 不可达**。**这是运行时改动，仓库文件一行没动。**
  - **★ 顺带查出的真实缺陷（未修，待拍板）**：`collect_shell.tick()` 的轮次锁租约是 `max(180, 2 × P) = 300` 秒，而重启后这一轮实测**跑了 398.99 秒**（正常 95–115 秒）——**锁在轮次结束前就过期了**，且**轮次锁没有续租**（per-host 锁有 `Renewer`，轮次锁没有）。这次没出重叠纯属**beat 的 150 秒节奏正好落在过期点之前**（11:23:52 与 11:26:22 两次 tick 都还拿得到锁、老实返回 `round_busy`）。后果正是 §2.5.2 要防的那件事：**两轮重叠 → 同一轮 MAC 被算两次 → `miss_rounds` 推进两次 → 在线终端被误判离线**。候选修法三条（加大租约 / 给轮次锁也上续租 / 结算前比对 owner 不一致就不写），**拍板前不动代码**。
  - **另记一条 §27.8 的第 2 次实证**：这段空档 `alert_digest` 又算出了 `events: 1`，依旧 `reason: no_channel` 丢弃。**页面提示框（§26.8.1）不会主动找人**这条判断，被同一天的第二次故障再验了一遍 → D5 待拍板。
  - **回写**：V7 §11.1 新增「开机后采集会不会自己跑起来——断点在 Redis」一条，含三条纪律（**重启策略要写进 compose 文件**，`docker update` 会在重建容器时丢掉；**三个 unit 目前没有任何一条把 Redis / 达梦列进依赖**；**Redis 不可用时 per-host 锁静默降级成进程内锁，多副本即「两台同时采一台」**）。
  - **对 24h 观察窗口的影响**：窗口**第三次被打断**（前两次是 fd 泄漏 58.8 小时与本次 1 小时 37 分），自 11:21 重新起算。

- **2026-11-02 09:41:30** **执行计划补 §九：三个人工门禁写成可照做的执行卡（G-1 Visio 签收 / G-2 断电判据 / G-3 端口 162），并新增 D5 / D6 两个待拍板项**
  - **为什么现在写**：`test/2026-11-02-progress-review/` 的结论是「瓶颈不在代码，在三件要人/要真机的事」，但这三件此前只有一行标题（A1 / A2 / A3），**没有选对象判据、没有验收、没有失败分支**——排不到窗口，也没法交给别人做。本轮把它们拆成卡。
  - **每张卡都含**：谁能做 / 选对象判据 / 前置 / 步骤 / 验收 / 失败分支 / 留档位置。三条共用红线写在上头：全程 `ENFORCE_MODE=off`、**不下发 `save`**、**按 `switches.id` 定位而不是 `ssh_profile_id`**、连上先比 sysname、写类前后比 running-config 哈希、**先查探针再查设备**。
  - **几处是本轮新定的硬判据**：① G-1 除签收五项外**必须顺带走一次版面校准闭环**（`topology_node_layout` 现在 0 行，只验导出不验回写等于验了一半）；② G-2 的验收加两条——`last_error` 必须**同时含 `icmp_failed` 与 `snmp_get_failed`**、恢复后 `uptime_seconds` 必须**显著变小**（否则分不清「真重启」与「SNMP 侧恢复」），且明确**不要选 2612**（它已不可达，给不出恢复样本）、**必须避开 24h 窗口收口时刻**；③ G-3 明确**必须另找干净设备**（`.27`/`id=3172` 已带不可再撤的 `undo … trap enable feature-name IFNET` 残留行）、**裸 `snmp-agent trap enable` 绝不能发**、**必须配反向用例**（「可改」与「不可改」是两个方向，跑通一个推不出另一个）。
  - **排期**：G-1 先做（不占机器）；**G-2 + G-3 合并成一次现场窗口**（30 + 15 分钟，省一次协调），排在 24h 窗口收口之后。三条完成后二期只剩 A4（616 口）+ A5（213 条白名单）两件业务方的活。
  - **D5 / D6 新增待拍板**：D5「静默失效的出口做到哪一层」——§26.8.1 的页面提示框已落，但**页面不会主动找人**（10-30 那次故障期间横幅本来就亮着），建议补 §27 通道；D6「断电实验选哪台」——**工程侧不自行选台**，要业务方点头。
  - **落点**：`test/2026-10-20-plan/NetPulse 后续工作计划 2026-10-20.md` §九（该文档是执行计划，不是规格；与 V7 冲突以 V7 为准）。

- **2026-11-02 09:36:23** **设备状态页新增「告警提示框」（V7 §26.8.1）；人工拍板：静默失效的出口先做在页面上，不接外部 webhook**
  - **改了什么**：`status_service.list_status` 的 `summary` 加两个服务端算好的字段——`last_round`（最近一轮 `collect_snmp` 的 `counts` / `settled` / `attempted` / `success` / **第一条失败原因原文**）与 `open_block_records`（`released == False` 的阻断记录数）；前端 `app.js` 新增 `statusAlerts()`，`index.html` 把原来那条**独立的停摆横幅并进一个提示框**（四条判据按严重度排：全量失败轮 → 停摆 → 未释放阻断 → 不在线台数）。样式加 `.st-alerts` 两行。
  - **为什么加「最近一轮一台都没采到」这一条**：就是本轮 `08:51:52` 那次故障的复盘结论——fd 泄漏期间**轮子在跑、每轮 0.3 秒、77 台全失败、静默约 58.8 小时**，而原横幅只会说「距上次成功采集 X」，**分不清「beat 没投轮」与「投了但一台都没采到」**；后者库里 `task_runs.message.counts` 明明有答案。有了这一行，当时界面会直接写出 `[Errno 24] Too many open files`，不用人再去翻库。
  - **三条不许回退的写法**：① 计数一律服务端算，**前端不做计数**（D15 同一条）；② `last_round` 缺失（新前端 + 旧后端会真实出现）要显式报「后端版本过旧」，**不许静默当成没有故障**（D11 / D17 契约自检同族）；③ **没有 `counts` 的轮次不算「0 台成功」**——`round_busy` / 开关关闭 返回 `None`，报成故障就是一次假告警。停摆那条的**文案原样保留**（D16「不许画成 77 台同时离线」），且与全量失败同时成立时**合并成一条**，同一判据不画两遍；停摆时**不列逐台异常计数**。
  - **口径变更（显式写明）**：本轮把「静默失效的出口」从 §27 的 webhook **改成页面提示框**。**代价记在 V7 里**：页面不会主动找人——10-30 那次故障期间横幅本来就是亮着的，只是没人打开这一页。所以 §23.5「静默失效要有主动出口」**只算部分兑现**，真兑现仍需 §27 那条通道（5 分钟 + 一个接收端点），保持**待拍板**、`alert_channels` 仍 0 行。
  - **验证**：`test/2026-11-02-alert-box/test_alert_box.js` 12 条判据全过（加载真实 `app.js`，覆盖六条分支 + 模板接线）；`verify_alert_box_api.py` **真发了一次请求**（AGENTS「新改端点必须真发一次」——本轮改的是 `status_switches` 的返回体，`_last_round` / `_open_block_records` 是新加的全局名，`import` 过得去不代表请求打得通），实测返回 `last_round={"started_at":"2026-11-02T01:26:39Z","success":76,"attempted":77,"first_error":"unreachable: icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应"}`、`open_block_records=0`；浏览器（临时账号 `alert-box-verify`，用后已 `is_active=0`、`sessionStorage` 已清）真实渲染确认：健康态只画「1 台不在线」不误报，注入故障态画出红色「最近一轮（4 分钟前）77 台全部采集失败，一台都没采到 ｜ 第一条失败原因：OSError: [Errno 24] Too many open files ｜ 距上次成功采集 64 分钟，阈值 300 秒」，控制台无报错。**只重启了 `netpulse-api`**（worker/beat 不动，采集全程继续，期间无中断）。
  - **未做**：没给提示框加「已读/忽略」状态（会引入新表与新口径，用户口径是「放一个告警提示框即可」）；没动 §27 的投递链路。

- **2026-11-02 09:15:35** **进度评估（`test/2026-11-02-progress-review/`）：撤销上轮给二期的 +5，并回写两条实测留痕到 V7 §4.5 / §27.8**
  - **先撤销一条动机（按 AGENTS 的纪律显式写）**：10-30 评估给二期 **+5** 的理由是「常驻采集把『稳定轮次』这个前置条件补齐了」——**本轮实测推翻，撤回，二期回到约 80%**。事实是 10-30 07:30 UTC 之后的 **1528 轮里有 1405 轮 77 台全失败**（92%），只有 **58 轮**做到 77/77。**常驻 ≠ 稳定**，而判定链要的是后者。
  - **三天零代码产出**：`git log` 显示最后一条提交是 10-30 15:13 的 `664ab17`；这三天唯一的新产出是 syslog 评估（未拍板、未提交）与本轮的 fd 修复。规模基线不变（73 路由 / 13 页面 / 29 表 / 33 文件 825 条静态用例）。
  - **★ 顺带查出的事实：一次静默约 58.8 小时的全量停摆**（本地 10-30 21:51 → 11-02 08:39，即上一条的 1405 轮）。它的成因就是 `08:51:52` 那条修的 fd 泄漏，但**本轮的收获是它顺带成为 §4.5 判据的第一次真实长故障实测**：期间 `offline` 只有 **1 条**（还在起点 21:54，那轮仍有个别台成功）、台账停在 online 897 / offline 81 与故障前同量级、`miss_rounds` 最高的 146–211 都出自成功轮次。**「采集失败期间不增不减 `miss_rounds`」与「`offline` 与『采样过期』不得互相推导」两条成立**，此前只在分钟级演练里验过 → 回写 V7 §4.5 末尾的实测框。
  - **★ 另一条是负面**：`alert_digest` 近 400 次里 **356 次记的是 `reason=no_channel` 且 `events=1`**，那一条正是 `collect_stalled`。**判据/去重/载荷/签名全对，缺的是通道**（`alert_channels` 自 10-30 演练后一直 0 行）。所以 §27 现阶段唯一有意义的验收动作是**建一条真实通道**，不是再补判据 → 回写 V7 §27.8。**本轮没有替用户建通道**：需要一个接收端点，属人工决定。
  - **人工侧完全停滞（本轮新证据）**：10-30 15:30 之后 `audit_logs` **0 条**；最近一次端口角色改动停在 **10-28 07:14 UTC**；`topology_node_layout` **0 行**说明 §24.7「导出 → 人工整理 → 上传回写」的闭环**一次都没真走过**（A2 门禁不只是没签收，是连路径都没试）。616 个「user 口 + 有终端 + 从未改过角色」（与上轮 641 同口径不同时刻，**不是趋势**）、213 条白名单从未在台账出现。
  - **时长算错又被自己纠正的一次（记下来免得重犯）**：第一版把跨天时长算成 **34.75 小时**，是「1405 轮 × 150 秒 = 58.5 小时」与「59 个整点 `collect_stale` 桶 × 77 = 4543 条」两路交叉核对把它纠正成 58.8 小时的。**任何跨天时长都要用轮数 × P 再核一遍**（AGENTS「统计量与判据不可互串」的同族错误）。另核实 `collect_stale` 的去重没坏：`max(count group by switch_id, hour) = 1`。
  - **口径**：全程只读 SQL + `git` + `/proc` 采样；**没跑全量单测**（只跑 `ClientReuseTests` 1 条与 `test_collect_beat` 14 条），没连设备，业务库一行未写。
  - **回写**：V7 §4.5（实测框）、§27.8（有判据没出口的留痕）；评估正文与 `NOTES.md` 在 `test/2026-11-02-progress-review/`。

- **2026-11-02 08:51:52** **修掉「每轮 77 台全 EMFILE」：`redis_client()` 改为按 URL 复用客户端；三个 unit 加 `LimitNOFILE=65535` 止血**
  - **症状**：重启电脑后 beat 仍在投轮，但 `task_runs` 4379 / 4380 / 4381 连续三轮都是 `partial` + `counts={"failure": 77}`，每轮 **0.3 秒**结束，失败原因全部是 `OSError: [Errno 24] Too many open files`。当时 worker 子进程握着 **1022 个 ESTAB → 127.0.0.1:6379** 的 socket，而 systemd 缺省给 `LimitNOFILE` 的软上限是 **1024**。
  - **根因**：`host_lock.redis_client()` 每次调用都 `redis.Redis.from_url()` 新建客户端，**全仓没有任何调用方关闭它**。redis-py 的连接池与连接互相引用成环，只能靠循环 GC 回收；进程越闲回收越稀，连接便持续累积——上一个 worker 跑了 **1616 轮**攒到 1022 个。
  - **止血**：`scripts/systemd/netpulse-{api,worker,beat}.service` 各加 `LimitNOFILE=65535`（同步到 `/etc/systemd/system/`，`daemon-reload` 后重启）。**这是把天花板抬高，不是修复**，所以下一步必须跟。
  - **修复**：`redis_client()` 按解析后的 URL 复用客户端（模块级缓存 + 锁），同一 URL 只造一个连接池。新增 `tests/test_host_lock.py::ClientReuseTests`，钉住「同一 URL 返回同一个对象、不同 URL 不同对象」——**判据是对象同一性，不是「能拿到客户端」**，后者在泄漏版本里也成立。
  - **验证**：修复后连续三轮 `74 成功 / 3 不可达` → `75 / 2` → `76 / 1`（2612 仍是设备侧不可达：`icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应`）；worker 子进程 fd 采样显示**轮内峰值约 139、空闲回落到 45**，不再逐轮累积。此前把「轮内峰值」误读成「每轮 +96」，已更正。
  - **为什么记这么细**：这类泄漏的症状是「**设备全都不可达**」而不是「Redis 挂了」，先查设备会全部白查。判据只有两条：`task_runs` 的失败原因是不是 `Errno 24`，以及 `/proc/<pid>/fd` 的 socket 对端是不是 6379。
  - **待办**：`redis_client()` 的复用已在三个服务重启后生效，但**旧进程留下的 1022 个连接随进程退出自然消失**；24h 观察窗口从本轮重启（08:51）重新起算。
