# NetPulse 变更日志

本文件记录对项目内容的实质性变更，用于后续追溯"某段结论/某个约束是什么时候、因为什么被改动的"。

维护规则见 `AGENTS.md` 的「变更日志维护」章节。**每次修改项目文件后必须同步更新本文件。**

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

## [未发布]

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
   `ALTER`，**已在开发库执行完毕**）与 `020_utc_defaults_partition.sql`（4 条，维护窗口）。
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
   verify_utc）。**未执行**——需停服务，留维护窗口。脚本自己踩过一个坑：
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

- **2026-10-30 16:07:59** **新增 syslog 事件源可行性评估（V7 §22.7 未拍板 + §15.12 必测项；未写代码、未连设备）**
  - **结论**：能做，但**增量只在「接入」一侧**——未授权终端从插上到开始处置可从最坏 150 秒压到约 10–30 秒；「离开」受 MAC 老化 300 秒限制只能快约 140 秒（450 → 300 秒），且对准入没有处置价值。**不能替代轮询**：UDP 无确认、无重传、Listener 重启窗口丢事件，「离开」本质是缺席证明——与 §22.2 同一条判据。
  - **成本差决定取舍**：端口 up/down 日志（`IFNET/4/IF_STATE` 一族）是**每台一条全局命令**（`info-center loghost`，77 条）；MAC 学习/老化通知是**逐接口**开启（全库 2469 个口），还会带来"每 MAC 一条"的日志洪峰。**推荐只做前者，且只当唤醒器**（与 §3.2 Trap 同一角色，不参与判定），唤醒的单台采集**替代该台下一轮名额**，不叠加。
  - **关键事实（均为文档/论坛结论，未真机核实）**：MAC 通知命令**有两支**——`mac-address trap notification { aging | learn | all }` 与 `mac-address notification { aging | learning | all }`，两支的文档适用系列**都不覆盖本现场主力 S5735S / S5720S**；日志名 `L2IFPPI/5/MACCHANGE_TRAPINFO` 带 `TRAPINFO`，"本地有日志"≠"发到 loghost"，必须抓包区分；`[OCTET]` 字段布局无公开定义。三类高风险固件（`V100R006C05` / `V200R008C00SPC500` / `V600R023C00SPC500`）默认按不支持对待。
  - **新增 §15.12 九条前置必测**（逐台读 `info-center`、一台实验机采样、接口名短/全名、命令形态、syslog vs Trap、报文格式、老固件、日志量、写类哈希比对），**全程 `ENFORCE_MODE=off`**。
  - **§1.6 留痕**：本轮只核了表内唯一有 syslog 能力的 LibreNMS（外部 syslog-ng/rsyslog + 固定分隔模板，GPL-3.0 只读文档），**没有逐项核其余项目**——拍板落地前须补核并写进 §1.6 表。
  - **待拍板四项**：做不做（推荐先只做只读核实 + 单台采样）/ 信号范围 / 77 台的 `info-center loghost` 谁来配（**最大的非技术问题**）/ 接收形态。留档 `test/2026-10-30-syslog-eval/`。

- **2026-10-30 15:29:36** **新增进度评估 `test/2026-10-30-progress-review/`（纯评估；未连设备、未写业务库、未回写 V7）**
  - **结论**：写代码已不是瓶颈。四天里拓扑 §24、端口面板 §25、设备状态 §26、告警外发 §27 四块落地，采集也真正常驻化；但二期 `apply` 仍未在生产开过，三期大件（Trap 接收、§21.6 下发、§21 trunk 追加）仍零代码，**卡住它们的三条人工/真机门禁（§26 判据 1 断电、§24 G2 Visio 签收、§15.10 第 4 条写操作）一条都没动**。
  - **完成度**（判断值，非承诺）：P0 约 90% / 一期约 99% / 二期约 85% / 三期约 45%。
  - **规模基线**：73 条路由、13 个页面、29 张表、33 个测试文件 824 条用例（**静态统计，本轮未运行**——采集在跑，跑单测等于批量写库，§4.3.8）；**有实现无产品调用方的模块 4 个**（`trunk_path` / `inform_engine` / `if_change` / `load_inject`）+ 2 个死函数。
  - **口径提醒（已写进文档 §八）**：「人工确认」库里无字段，本轮用 `audit_logs.action='port.role'` 的不同 `target_id` 推算（592 个口被改过、641 个 user+有终端+没改过），**与 10-28 评估的「166/2040」不是同一口径、不可直接比**；`P=150`/`W=19` 是开发机口径；06:15–06:35 的 42 条 `offline` 事件不可当基线（演练补跑窗口）。
  - **回写**：只新增 `test/` 下的评估与 NOTES，**V7 未改**——本轮没有新事实推翻规格判断。

- **2026-10-30 15:08:52** **设备状态列表：设备名点开详情、端口点开端口面板（复用台账那一份，不另造）**
  - **改了什么**：「端口 up」列改名「端口」，`up / total` 两个数本身就是入口——点开的是**台账那一份**端口可视化弹层（`openPortPanel` + `port-panel-body`，V7 §二十五），全页仍然**只有一处 `portPanelVisible` 弹层**。设备名仍是链接、点开详情抽屉（这条原本就是，本轮只是钉住不许回退）。
  - **为什么必须 `@click.stop`**：这张表整行绑了 `@row-click="openStatusDetail"`，两个格子不加 stop 的话点「端口」会先被行点击抢去开抽屉——用户看到的是「弹错了窗口」，而不是「没反应」。
  - **★ 置灰判据没有跟着台账抄 `port_count`**：`/api/v1/status/switches` 每行只给 `ports_up` / `ports_total`，**没有 `port_count`**（那是台账 `services.py:2475` 现算的列）。两边数的都是 `switch_ports` 的行数，判据等价，所以用 `!scope.row.ports_total` 置灰——**不为了一个判据去给状态接口加字段**（加了就是两份真相）。
  - **验证**：`test/2026-10-30-status-list/test_status_list.js` 17 → 21 条并全过；新增 4 条钉点击入口——`openPortPanel` 用状态行的 `id` 请求 `/api/v1/switches/42/port-panel`、弹层全站只有一处、状态段模板不引用 `scope.row.port_count`、设备名仍 `@click.stop`。浏览器点测（临时账号 `status-verify`，用后已 `off`、`sessionStorage` 已清）：点 `51 / 55` → 弹出「端口面板 · 6.62|10-1#APP」且正文有真实舱位数据、**详情抽屉保持关闭**（overlay 为 `display:none`，证明 stop 生效）；再点设备名 → 抽屉正常打开并显示状态 / 可用性。控制台无报错。当前 77 台**没有一台 0 口**，置灰态在真机上观察不到，由断言钉住。
  - **回写**：V7 §26.7 新增「两个点击入口都复用现成的东西」一条（含 `@click.stop` 与 `port_count` / `ports_total` 的理由），断言条数改为 21；`test/2026-10-30-status-list/NOTES.md` 补一节。

- **2026-10-30 14:53:30** **设备状态页：设备名 / 管理 IP 拆两列；列表加筛选、逐列排序、分页（默认 15 行）**
  - **拆列**：原来第一列把 sysname 与 IP 挤在一格里（IP 是小字 `hint`），按 IP 找人时看不出哪一列可排。现在「设备名」（`min-width` 180）与「管理 IP」（`min-width` 150）各自成列、都**不给固定宽度**——剩余水平空间按比例分给它们，窄屏各自可读、宽屏不浪费。设备名仍是链接（`@click.stop`），行点击照旧开详情抽屉。
  - **筛选**：关键字搜设备名 / 管理 IP；状态下拉 +「只看异常」。状态项**从数据里取**（只列出现过的 `display_state`，文案用服务端的 `state_label`），不在前端另抄一份枚举——与汇总条「只列真正出现过的态」同一口径。「只看异常」排除 `online` 与 `paused`，**保留 `stale` / `never`**：后两者是「不知道」，正是这张页要找的东西。
  - **排序**：12 列全部 `sortable="custom"`（箭头由 el-table 画），比较在 app.js 的 `statusRowsSorted` 里、对**过滤后的全集**做。**顺序必须是「过滤 → 排完整批 → 切出当前页」**——先切页再排序只会排当前 15 行，翻页又重排一次，表现就是「点表头没反应」（台账 2026-10-27 同一个坑）。
  - **★ 两类「不知道」两个方向都沉底**：CPU / 内存的「未采到 / 未启用」、可用性的「样本不足」不参与正 / 倒序翻转，永远排在最后。**乘上排序方向就会在倒序时翻到第一屏**，等于按「最差」展示那几台没数据的设备；折成 0 更糟，那是把「没读到」画成 0%（§26.7 文案纪律在排序上的同一条）。「最后心跳」例外：未采样给 0、正序聚在最前——它本来就是「最久没消息」的极端。可用性的 `displayable` 由**服务端**判（样本 ≥5 且覆盖率 ≥50%），前端不重算门槛。
  - **状态列的语义**：正序 = 该看的在前（`snmp_down` → `unreachable` → `unconfigured` → `stale` → `never` → `paused` → `online`）。**不是按字母序**：这张页不是资产清单，把在线排第一屏对「要处理什么」没有帮助。
  - **分页**：默认 **15 行**（用户指定），备选 15 / 30 / 50；条件一变回第 1 页，页码越界夹回最后一页（停采一台或改小页长后 `page` 可能超过总页数，越界那页渲染成空表）。
  - **D17 契约自检未动**：缺 `state` / `observed_at` / `availability.samples|coverage|collect_rate` / `paused_info.paused_at` 仍然整块不画并点名。新增的排序 / 分页只吃已下发的字段，不引入新的接口依赖。
  - **验证**：`test/2026-10-30-status-list/test_status_list.js` 加载**真实** `frontend/static/app.js`（最小 Vue 桩）跑 17 条并全过，覆盖默认页长、跨页全序、IP 数值序、两类沉底（正 / 倒序）、状态序、「只看异常」、筛选回首页、页码夹紧；**反向验证**：把沉底比较乘上排序方向 → 立即 2 条变红。浏览器点测（临时账号 `status-verify`，用后 `off`）：12 列表头全部可排、降序第 1 页首行 `192.128.241.254`、翻到第 2 页首行 `192.128.241.182`（全序接续）、搜 `192.128` → 共 24 条且回第 1 页、状态下拉只有「在线」（当天 77 台全在线）、「只看异常」→ 共 0 条、行点击抽屉正常、控制台无报错。
  - **回写**：V7 §26.7 的列表列改为「设备名 / 管理 IP」并新增「列表的筛选 / 排序 / 分页」六条；`AGENTS.md` 的设备状态条补一句。

- **2026-10-30 14:35:43** **D 阶段：beat 轮漏传跨进程轮次锁已修；停摆演练真收到 `collect_stalled` 摘要**
  - **★ 缺陷**：`celery_app.collect_tick()` 调 `tick()` 时**没传 `round_lock`**，于是落到 `process_round_lock()`——那把锁的 `client` 是 `None`，**只在同一个进程里互斥**。而 worker 是 `concurrency=2`，两个 tick 落在两个子进程里各拿一把，**两轮真重叠**。手工轮一直是显式传 `RoundLock(_redis)` 的（`httpapi.py`），漏的是 beat 这一侧。
  - **怎么发现的**：停 worker 8.5 分钟后重启，beat 排队的 4 个 `collect_tick` 一起补跑；`task_runs` 里出现 06:22:41–06:24:14 与 06:23:48–06:25:03 两轮**时间区间相交**，前一轮 15 台、后一轮 37 台记 `drop: not_ready / per-host lock busy`。per-host 锁挡住了数据串写（没有把 `miss_rounds` 推两次），但那一轮是残轮。**只看「有没有失败」看不出这条**——两轮的 `status` 都是 `partial`，与平时那 2 台真不可达的表现一样。
  - **修法**：`collect_tick()` 里加 `round_lock=RoundLock(redis_client())`。新增 `tests/test_collect_beat.py::CollectTickWiringTests` 钉住接线，**并做了反向验证**（撤掉那行传参 → 用例红，`'round_lock' not found in {...}`）。**为什么以前没测出来**：`TickMutexTests` 全都自己构 `RoundLock(fake_redis)` 传进去，测的是「锁给对了会挡住」，测不到「`collect_tick` 到底传没传」——与 §4.3「`load_inputs` 漏搬 trunk 列」是同一类静默失效。
  - **停摆演练（本机 `ThreadingHTTPServer` 接收端，见 `test/2026-10-30-soak/sink.py`）**：第一次只停 worker（06:14:00–06:22:40）**没打到停摆**——补跑的轮次先刷新了 `observed_at`，维护任务读到 `stale=false`，摘要照发但那两条是 `recovered`（2802 / 2809）。第二次**先停 beat 再停 worker**（06:26:07–06:31:07，`age_sec=383`），06:31:26 那班维护任务发出 **`collect_stalled`**（`threshold_sec=300`），且 `summary.online=77` 与停摆**同时成立**（没有出现「77 台同时离线」）。两条载荷的签名都对**原始 body 字节**验过；恢复后 06:32:05 那班摘要记 `skipped/duplicate`（同一 `stalled:<last_collect_at>` 指纹在 TTL 内不重发），06:32:05 那一轮 **77/77 成功、114.5 秒、零丢弃**，`freshness.stale` 回 `false`。
  - **演练收尾**：通道行按 `name` 直删（`alert_channels` 没有 DELETE 端点，§27.7 只给了建/改/试发），接收端进程停掉，`/tmp/sink.jsonl` 作为证据留档。
  - **★ 补跑窗口的 `offline` 事件不可当基线**：06:15–06:35 共 42 条，其中 06:20–06:29 占 36 条（今天其余时段 0 条）。成因是重叠轮次在 3 分钟内结算了 5 轮，`miss_rounds` 按轮次推进、阈值 `ceil(300/150)+1=3` 两三轮就跨过 → 在线终端被判离线（**AGENTS.md 那条「推进两次」警告的实证**）。`ENFORCE_MODE=off`，只出事件、没有下发。**24h 基线从 06:32 之后的轮次起算**；被误判的台账行在随后两轮 77/77 成功里自然回 0。
  - **回写**：V7 §2.5.2 增「这把锁必须由两个入口各自显式传进去」+ 实测重叠记录；§27.6 增真机验证表与「第一次为什么没打到停摆」的复现要点；§27.7 更正列表键集合（**不回 `last_delivery`**，原文写成会返它是错的——上次投递成败是 `task_runs` 的事实，复制一份只会过期）。`AGENTS.md` 的周期采集条补同一句 must。

- **2026-10-30 14:05:40** **C 阶段：告警外发（10 分钟摘要 + 通用 Webhook，API-only）；V7 新增 §二十七**
  - **先查 §1.6 再动笔**（`AGENTS.md` 的硬要求）：LibreNMS `LibreNMS/Alert/Transport/Api.php`（GPL-3.0，只读源码）、SolarWinds `core-using-get-or-post-url-functions-sw1058.htm`、Zabbix 媒介类型文档各核一遍，事实与「取哪一部分 / 不取哪一部分」写进 §1.6 三行（LibreNMS ⑦ / SolarWinds ⑧ / Zabbix ④）与 §27.1。**不取自写的地方也留了痕**：HMAC 签名与「只发事件、不发心跳」三家都没有，理由在 §27.1 末两条。
  - **表不用新建**：第 24 张 `alert_channels` 早在 §7.4 / `001_schema.sql` 里（`id / name / channel_type / config_json CLOB / enabled / created_at`），此前**没有模型、没有服务、没有端点**。本次补 `models.AlertChannel` + `netpulse/alert_channels.py` + `netpulse/alert_digest.py`，**不写迁移脚本**。
  - **`config_json` 整块 Fernet 加密**（主密钥同凭证那份 `master.key`）：载荷里有 URL（可能带 token）、Basic 口令、HMAC 密钥三处敏感项。逐字段加密的代价是「将来多一个敏感键就要改表」，整块加密的代价只是列表接口不可能给出 config。**列表/建通道的响应永不回显** url、path、口令、密钥，`url_host` 只到 `scheme://host:port`——path 与查询串常带 token。
  - **端点四个**（会话登录 + 审计）：`GET /api/v1/alert-channels`、`POST`（建）、`PUT /{id}`（**只改 `name`/`enabled`**，改 url 一律 `400 immutable_field`）、`POST /{id}/test`（**用库里那份配置**试发，`sample=true` 且不含真实设备名，不写 `task_runs`）。校验拒三样：`ftp/file` 方案与带 userinfo 的 URL（`url_userinfo`——`u:p@host` 会被 urlopen 当 Basic 发出去）、保留头（`header_reserved`，盖掉 `X-NetPulse-Signature` 等于签名静默失效）、未知字段（静默忽略等于让调用方以为改成功了）。
  - **摘要挂在 `status_maintenance` 的 10 分钟班车上**，不新增 beat 条目 / 队列 / worker（§27.2）。窗口恒 600 秒；**没有事件就不发、没有心跳包**；三类事件：`entered_bad`（`state_since` 落在窗口内的 `snmp_down` / `unreachable` / `unconfigured`）、`recovered`（窗口内进入 `online`，**不写因果**）、`collect_stalled`。
  - **★ `SNMP_COLLECT_ENABLED=0` 时不发「采集停摆」**：关掉不等于坏了，而一期默认就关——不加这道门，试运行形态会每小时收到一条假故障。载荷带 `summary.collect_enabled` 让接收方分得清「没开」与「停了」。与「人工停采不进异常事件」同一条口径：**决定 ≠ 故障**。
  - **投递**：标准库 `urllib`（不进依赖树），单次 3 秒、最多 3 次、间隔 5 秒（取自 Zabbix 的 Attempts 语义，数值收小）；**3xx 不跟随**（跟随会把带签名的 body 发到没配置过的主机）；通道串行；每通道一条 `task_runs`（`alert_digest`）；**失败不影响采集与滚动**（滚动先提交，摘要另起一个事务）。去重键 `netpulse:alert:<channel_id>:<blake2b16>` 带 3600 秒 TTL，**Redis 不可用时照发**并记 `dedupe=degraded`（重复推送的代价小于漏推）。
  - **签名 `X-NetPulse-Signature: sha256=<hex>`，对原始 body 字节**。★ 冒烟时踩到：`urllib.Request` 把该头发成 `X-netpulse-signature`（`add_header` 内部 `capitalize()`），发送侧是对的、**接收端硬比字符串会读成 None**——V7 §27.5 已写明「头名按大小写不敏感取」。
  - **单测 822 条 OK**（788 → 822）：`tests/test_alert_digest.py` 29 条纯函数/替身（校验、密文不回显、坏密钥不炸列表、签名、重试与 302、指纹、四种「没发」分得开），`tests/test_dm.py::AlertChannelDmTests` 6 条真库往返（CLOB 密文、错钥标 `config_error`、改 config 被拒、试发不改配置、真库摘要去重、停摆门控）。`scan_endpoint_names.py` 91 个全局名全部可解析。
  - **真请求验收**：`test/2026-10-30-alert-digest/smoke_alert_channels.py` 打真服务 + 本机临时接收端，**21/21 通过**（含签名字节级验证、审计无明文、负例四连、收尾删行）。另 `celery call netpulse.status_maintenance` 真投一次，`task_runs` 出现 `alert_digest skipped {"reason":"no_channel","events":1}`——摘要确实跑在滚动之后。NOTES 记了本次踩到的两个假失败（拿通道名当敏感项、头名大小写）。
  - **回写**：V7 新增 **§二十七**（决策表、§1.6 取舍、窗口口径、去重、表与载荷、投递语义、接口、失效矩阵、接口清单），§1.6 三行补告警外发事实；`AGENTS.md` 新增一条不可回退约束。

- **2026-10-30 11:45:22** **B 阶段：服务常驻改 systemd 系统级三 unit（api / worker / beat），kill -9 与整组重启都验过**
  - **落点**：`scripts/systemd/netpulse-{api,worker,beat}.service` + `scripts/systemd/netpulse.env`；装到 `/etc/systemd/system/` 与 `/etc/netpulse.env`，`enable` 已开（`multi-user.target.wants` 三个符号链接）。
  - **为什么单元文件入库**：`scripts/netpulse.sh` 只管「前台拉一个进程」，**没有 supervision**——进程崩了就是崩了，20 小时的观察窗口里没人盯着终端。unit 进仓库是为了让「怎么起的」可审计、可复现，而不是记在某个人的 shell 历史里。
  - **环境变量只有一份 `/etc/netpulse.env`，三个 unit 共用**：**不散在 unit 文件里**。理由有两层——改运行参数（`P`、开关）不该需要改 unit；`/etc` 里那份也不会被 `git checkout` 覆盖掉现场配置。仓库里那份是**模板**，安装时 `cp` 过去。
  - **日志改走 journald**（本机 `Storage=persistent`，已有 `/var/log/journal`）：`.runtime/server.*.log` 是 `nohup` 重定向，**没有轮转**，一个 24h 观察窗口能到几百 MB；journald 自带轮转与限容。
  - **`--concurrency=2` 不是 `W`**：一轮之内的并发是工人池（`W=19`，V7 §2.5），Celery 进程数只决定「同时能跑几个任务」。把 concurrency 调大只会让两轮采集叠着进同一个库。
  - **`TimeoutStopSec=180`**（api / worker）：Celery 收到 SIGTERM 是**温关机**（跑完手上任务再退），而一轮约 110 秒；默认 90 秒会在写库中途 SIGKILL。手工轮跑在 API 进程的工作线程里，同理。
  - **★ `SNMP_COLLECT_ENABLED` 在 env 文件里先写 0，阶段 D 再改 1**：原计划是 B 就置 1，实际按「C 还在改告警代码」调整——**开着周期采集改代码，会把半成品跑进 24 小时观察窗口**，那个窗口的数据就不能当基线了。B 的验收目标是「异常能自愈」，与采集开不开无关。
  - **★ 改 `P` 必须重启 beat**：`celery_app.beat_schedule()` 在**模块导入时**求值一次。已实测：`SNMP_COLLECT_ENABLED=1` 时导入得到 `collect-huawei → 150.0`（即文件里的 150），而**正在跑的 beat 只在启动那刻读一次**。只改 JSON 会得到「页面上 P 变了、实际节奏没变」。
  - **验收（四项都实跑）**：① 三个 unit `active (running)`，API `curl` **200**；② `kill -9` API 主进程 → **8 秒内新 PID 起来、`NRestarts=1`、API 200**；③ `systemctl restart` 整组 → 三个都在 8 秒内起来、API 200；④ worker 日志 `netpulse@localhost ready.`、beat `beat: Starting...`、broker 指向 `redis://127.0.0.1:6379/0`。
  - **接管前先停了手工进程**：原 API（`scripts/netpulse.sh` 起的）+ 一个 beat + 一组 Celery worker 都是 `nohup`/后台形态，不先停会与 unit 抢 8080 与队列。
  - **回写**：V7 §十一 新增 §11.1（单机 systemd 形态、三条纪律）；`AGENTS.md` 不可回退约束新增一条（unit 落点、`/etc/netpulse.env` 单一来源、journald、concurrency 不是 `W`、改 P 要重启 beat）。

- **2026-10-30 11:41:37** **A6 观测性补丁：运行参数回落可见（`W` / `P` 的 `source`）+ 门控两通道错误都落 `last_error`**
  - **起因**：11:33 定完 `P=150` 才发现界面上根本看不出 `P` 是「人工确认过的 150」还是「没人配过、回落 90」——回落到 8 / 90 时，页面上「没人配过」与「人工确认过 8」长得一模一样，而横幅上的「阈值 = 2 × P」会被读成实测结论。
  - **`stores.py`**：新增 `workers_state()` / `period_state()`，返回 `{"value"|"period_sec", "source", "default"}`，`source ∈ {stored, default_fallback}`；`configured_workers()` / `configured_period()` 改成它们的薄包装（采集调度仍只要 int，不为了一个数去解字典）。越界 `P` 按脏值处理、同样落 `default_fallback`——**不能因为 `configured_period()` 吐出 90 就把它标成 stored**。
  - **接口**：`GET /api/v1/wizard/replicas/current`、`GET /api/v1/wizard/period` 原样透出 `source` / `default`；`GET /api/v1/collect/freshness` 增 `params_source`（`collect_health.freshness()` 加同名关键字参数）。
  - **前端**：`paramsFallback` 计算属性 + 一条独立信息横幅「采集周期 P 用的是默认值」（`.stale-banner.info` 用信息色，**不用警示色**——把它画黄会和采集停摆抢注意力）；停摆横幅的阈值后面也在回落时补「，默认值未确认」。两条横幅**分开的理由**：停摆是「采集没在跑」，回落是「周期没人确认」，处理办法完全不同（查 worker/beat vs 去向导确认）。
  - **门控文案**：`status_probe.gate()` 两通道都失败时 `last_error` 改成 `icmp_failed: …; snmp_get_failed: sysUpTime.0 无响应`。**只影响文案，`state` / `reason` 不变**（SNMP 仍是主判据）。起因是 11:33 分诊 13 台时，错误串只有 `icmp_failed: exit=1`，只能靠事后补查 `sysUpTime` 才分辨出「设备真关机」。
  - **单测**：**788 条 OK**（785 → 788，新增 3 条：`test_source_distinguishes_confirmed_from_fallback`、`test_dirty_period_reports_fallback_not_stored`、`test_both_down_records_both_channel_errors`；另修掉一条**环境依赖断言**，见下）。
  - **★ 修掉一条会随现场配置变红的断言**：`test_collect_beat` 原本 `assertEqual(entry["schedule"], float(DEFAULT_COLLECT_PERIOD_SEC))`，`P` 一旦被确认成 150 这条就红——它测的其实是「beat 用 `configured_period()`」，改成比后者；常量本身另有 `test_default_period_is_ninety` 钉住。**这类断言在「默认值=运行值」期间全绿，正是它一直没被发现的原因。**
  - **浏览器实测两条分支**（`:8080`，一次性账号）：`P=150` stored → 只出停摆横幅；临时把 `.runtime/collect_replicas.json` 的 `period_sec` 抽掉 → 停摆横幅补「，默认值未确认」+ 信息横幅「当前 90 秒、阈值 180 秒」，随后**原样复原**（`{"value": 19, "period_sec": 150}`）。页面无 console 报错。
  - **回写**：V7 §2.5.2（`P` 的存储改为「文件是单机真相、Redis 只在多实例时才是真相」+ 新增「回落必须可见」一段）、§10.1（门控 `last_error` 两通道）、§26.8 失效矩阵（新增「运行参数回落」一行）；`AGENTS.md` 更正「`COLLECT_REPLICAS` 写在 Redis 键」这句与门控条。

- **2026-10-30 11:33:14** **分诊 13 台 `unreachable`（结论：设备真关机，不是假阴性）；恢复 `W=19`、按实测定 `P=150`**
  - **起因**：人工整网轮 `success 64 / unreachable 13`，13 台的 `last_error` 统一是 `icmp_failed: exit=1`。**「探针报的数字在归因到设备之前先查探针」**——所以先做只读复测再下结论。
  - **A1 只读复测**（`test/2026-10-30-soak/diagnose_unreachable.py`）：13 台 + 控制组（3172 `test` 机、111）各 3 个 `/usr/bin/ping` + SNMP GET `sysUpTime.0`（4 秒 × 重试 1 次）+ `sysDescr.0`，8 并发；用本地 `_get_with_error()` 带错误回传（生产 `_get_scalars` 吞异常，这正是「看不到 SNMP 侧为什么失败」的根源）。
  - **A2 / A3 结论：真不可达，成因在 NetPulse 之外。** 10-30 07:43–09:30 之间现场有 **19 台成对滚动重启**：成对两台的 `uptime` 精确到秒相同、LLDP 互为邻居（2815↔2816、2817↔2818、2803↔2804、2800↔2801），是同一批作业在配对设备上先后执行。13 台在 08:24:25 那一轮正处于关机/开机窗口（2803/2804 刚起 70 秒、2815/2816 刚起 2 分钟，**VRP 的 SNMP agent 在启动早期不应答**）；2805/2813 提前约 5 分钟起好所以那轮成功；控制组 3172（10-27 开机）、111（10-17 开机）未重启，全绿。**没有设备日志可证，成因不自造**。
  - **★ 本次自己踩的坑（记在这里防复发）**：初版把 `sysUpTime` 的 **TimeTicks 原始值当成秒**，得出「13 台 8–12.8 天没重启、所以是假阴性」——**方向完全反了**。`sysUpTime` 是百分之一秒（`status_probe._ticks_to_seconds()` 除以 100），÷100 后开机时刻落在 **10-30 08:22:25–09:30:52**，与「刚重启」的结论一致。**「先查探针」这一条本身就是防止这种事的，而这次错的正是探针口径（单位）**。`NOTES.md` 已按修正后的口径重写并留下这条教训。
  - **A4 恢复 `W=19`**：审计 `replica.confirm`（记录号 83760）落库，值写回 `backend/.runtime/collect_replicas.json`（单机真相来源，P3 拍板）。**19 不是「已达成 SLA」的标志**，理由同 §2.5 原口径。
  - **A5 实测定 `P`**（`run_round_and_time.py`，手工轮）：**77/77 成功、墙钟 111.578 秒**；逐台 `mac+side` 中位 **20.42s** / p95 **34.72s** / max **58.92s**。按 §2.5.2 的公式 `ceil(p95 × 1.2 / 30) × 30` 得 **`P=150`**，审计 `collect_period.confirm`（记录号 83762），写入同一文件。**`P=60` 与 `P=90` 都不成立**：本轮墙钟 111.6 秒已超 90。
  - **★ `W` 在这台机器上已经到顶**：`W` 8→19 只把整轮墙钟从 **114.0 压到 111.6 秒**，而逐台耗时涨约 3 倍（`Σ` 上涨）——开发机 `nproc=8`、load 2.7–2.9，**CPU 已饱和**。所以 **150 是「本机口径」**：换生产机（更多核 / 更空闲）必须**重新测一轮再定 `P`**，不能把 150 当通用值。
  - **旁证一条**：这轮 `P` 的定法用的是 p95 而不是中位，因为 p95 才代表「慢的那几台会不会把整轮拖爆」；用中位会得到 `ceil(20.42×1.2/30)×30 = 90`，而 90 秒在实测墙钟 111.6 秒面前直接不成立。
  - **观测性缺口（已由 A6 补）**：`gate()` 在 ICMP 失败时 `last_error` 只写 `icmp_failed: exit=N`，**SNMP 侧的错误被丢掉**，所以本次归因只能靠事后查 `uptime`。

- **2026-10-30 10:58:54** **★ 重启时抓到 `scripts/netpulse.sh` 的三处静默失败（restart 假成功 / 非 root 看不到 pid / 不说谁占着端口）；017 建表 + 真服务 E2E 14/14 通过**
  - **起因**：拓扑改动要重启服务才生效，按老脚本 `restart` 之后**进程还是 08:16 那个旧进程**，而脚本退出码是 0。
  - **三处缺陷（逐条修）**：
    1. `restart) stop_svc >/dev/null; start_svc ;;` —— **停失败的输出被丢弃、返回值被忽略**，`start` 接着打印「已经在跑了」并返回 0。这是「以为重启了、跑的还是旧代码」的直接成因。改成 `if ! stop_svc; then … exit 1; fi`。
    2. **非 root 看不到 root 进程的 pid**：`ss -lptn` 不给出别人进程的 pid，于是 `stop_svc` 认为「没有可停的进程」返回 0 → 直接 start → 新进程 `Errno 98` 绑定失败。新增 `port_listening()`，**端口有监听但看不到 pid 时明确报错并给属主/提权提示**，`stop` 与 `start` 都拒绝继续。
    3. `stop` 的失败分支只说「端口没有在预期时间内释放」，不说**谁**占着。现在打印 `PID + 属主`，属主是 root 且当前非 root 时直接给 `sudo kill <PID>`。
  - **三个反向用例都实跑过**：非 root 下 `restart` / `start` 均退出码 1 并打印可执行提示。**这补上了 08:11:57 那条记的「脚本本身没改，留给下一个动 scripts/ 的人」**。
  - **建表**：`sql/dm8/017_topology_node_layout.sql` 在开发库执行通过，`user_tab_columns` 6 列与模型一致。顺带修掉 `test/apply_sql.py` 里写死的 Windows 口令路径 `D:/test/NetPulse/dm8/netpulse.pwd`（迁 Linux 后一跑就 FileNotFoundError）。
  - **重启核实**（按 08:11:57 那条纪律，三样都看）：PID 448198 / 10:57:12 / 属主 xumai；`Started server process` 计数 **19 → 20**；端口属主与进程一致。
  - **真服务 E2E**（`test/2026-10-30-topology-mold/smoke_layout_http.py`，**14/14**）：登录 → 取图（root=111，22 节点/21 边）→ 导出 89,134 B → 解析 22 台 → 把三台真实交换机摆成一行（间距 6 英寸）后上传 → `saved=20`、**2 个孤儿显式进 `unmatched` 而不是静默丢** → 契约带 `layout` 且坐标等于上传值 → 再导出间距 **6.0/6.0**、同一水平线、孤儿仍在图上（走校准区下方兜底区）→ `DELETE` 清 20 行 → 契约不再带 `layout` 块。
  - **E2E 脚本自己的两个坑（已留档）**：① **形状 ID ≠ `switch_id`**（形状 ID 由库复制时重映射），按 `Shape ID='<switch_id>'` 找一个都命中不了，结果「没改动」看起来像「改过了」；② 导出件带 `ns0:` 前缀，且 `ET.register_namespace("ns0", …)` 会抛 `ValueError`（保留前缀）。另外**选断言目标必须排除孤儿**——拿负数合成 id 的节点做间距断言必然失败，而失败指向的像是产品缺陷。
  - **仍挂账**：**G2 人工门禁**（Visio 2016 打开导出件与参考文件并排比对、拖动节点看连线跟随）。

- **2026-10-30 10:54:58** **拓扑 Visio 导出模具化 + 版面人工校准闭环（V7 §24.2/§24.4/§24.5/§24.6 修订 + 新增 §24.7；§7.2/§7.4 第 29 张表）**
  - **用户指令**：让导出物在 Visio 里与客户提供的 `工控网拓扑.vsdx` 效果基本一致，并给版面一个人工校准入口。范围拍板：**只画交换机层**（非纳管节点本期不做）、**基线存达梦新表**、**前端只跟随校准坐标**（图标/连线样式不动）。
  - **观感问题的真因不是布局算法，是模具**：原实现用 `vsdx` 库自带的 `Media().rectangle` + `straight_connector`，画出的是「矩形 + 直线」。参考文件用的是 Visio 内置「基本网络图」模板——16 个 master（交换机 62 实例、服务器 15、防火墙 5、路由器 3…）、92 根动态连接线、胶接公式 `_XFTRIGGER(Sheet.N!EventXFMod)` + `_WALKGLUE`、`ConLineRouteExt=2` 直角路由、配色全主题继承。
  - **T0 PoC（`test/2026-10-30-topology-mold/poc_mold_export.py`，PASS）**：`Shape.copy()` 复制 Switch 组实例到清空页成立（master 引用保留、子形状 ID 自动重映射）；**手写胶接成立**——复制连接线实例 + 正则改写两条 trigger 公式 + 写两条 `<Connect>`；OPC 自检 0 问题、胶点 4/4、零泄漏。**不走库的 `Connect.create()`**：它写死从自带模板复制直线连接线，对已有模具的文件会落进 `connectors.py` 里带 `todo` 的「not yet fully implemented」分支（源码实读确认）。
  - **T1 模板**：新增 `backend/netpulse/templates/topology-template.vsdx`（86.6 KB）+ 生成脚本 `build_template.py`。单页、只留 1 个交换机母本 + 1 根连接线母本（文本清空）、16 个模具全保留；`docProps/thumbnail.emf`（**原始图样缩略图**）与 `custom.xml` 整部件删除、`core.xml` 作者字段改写。**泄漏检查必须扫解压后的部件内容**——第一版用 `"IP" in zip_bytes` 得到假阴性（压缩流里没有明文），当场修掉。
  - **T2 导出改造**（`topology_export.py` 重写）：母本取自模板页、渲染前 `_clear_template_page()`；**连线 XForm/XForm1D/LocPin 必须全套写自洽**——参考文件实测约定 `Width = EndX − BeginX`（**可为负**，92 条里 32 条为负）、`Pin = 中点`、`LocPin = Width/2`，只改 Begin/End 会带着母本旧边的偏移量错位；几何段替换为 `MoveTo(0,0) → LineTo(W,H)`（旧段是母本那条边的 NURBS 折线缓存，留着会把第一条边画到所有节点上）。**每个节点写不可见 `User.switchId`**（导入匹配的机器可读标记，IP 正则只做兜底）。**边文本保留**：参考文件的连接线本就带 `IP@端口--IP@端口`，说明「边上写字」不破坏模具观感，§24.1 第 4 条不退让。
  - **T3 基线存储**：`sql/dm8/017_topology_node_layout.sql` + `models.TopologyNodeLayout` + 新模块 `topology_layout.py`。**为什么进表**：仓库口径「运行参数不进表、业务事实进表」，校准是人工确认过的业务事实（同 `switches.is_top`），要跨副本一致与审计追溯。**为什么不按 (root,hops) 存**：坐标是每台在画布上的位置，与从哪台推无关。
  - **★ 单测抓到一个真缺陷**：整份替换（清旧写新）时 SQLAlchemy 把 INSERT 排在 DELETE 前面，同一台重校撞 `switch_id` 唯一约束——加 `session.flush()` 让删除先落（达梦同样会踩）。这是先写测试后跑出来的，不是事后补的。
  - **T4 端点 + 解析**：`topology_layout_io.py`（扫描**所有** `page*.xml`、递归下钻、`User.switchId` 优先/IP 兜底、缺 `PinX/PinY` 记 `ignored` 而**不用 0 补**——0,0 是合法坐标，混进去看不出源）+ 三个端点 `GET/POST/DELETE /api/v1/topology/layout`。**解析不出节点回 400 且不动既有基线**（「读不出」与「想清空」必须分开）；**一台都对不上也不写库**（空基线等于清空）。上传收原始字节 + `PK` 魔数 + 10 MB 上限（仓库无 multipart 先例）。
  - **T5 契约**：`build()` 保持纯函数，基线在 HTTP 层叠加——有基线才出现 `layout` 块（`source="calibrated"`、`positions` 键为字符串、值 `[x_in, y_in]` **英寸**）；无基线契约**不出现该键**。`schema.problems()` 增 `layout` 校验，`schema_doc()` 增该段。
  - **T6 前端**：工具条加「导入校准版面」（原生 `input[type=file]`，不引入 `el-upload`）、有基线时出现「清除校准」、图例显示「版面：人工校准 / 自动布局」。**校准坐标走独立系数**（`PX_PER_INCH`，且 y 取负——Visio 朝上、页面朝下），**不与格点系数混用**；漏掉取负会把整张图上下翻过来。上传不能走 `api()`（它见到 body 就强设 JSON Content-Type）。
  - **验证**：全量 **785 项 OK**（新增 24 项）；页面结构校验 `check_topology_page.js` **25/25**（新增 5 项，并修掉它自己写死的 Windows 路径 `D:/test/NetPulse`——迁 Linux 后一跑就 ENOENT，报的错与页面无关）；`scan_endpoint_names.py` 85 个全局名全部可解析。
  - **仍挂账**：**G2 人工门禁**（Visio 2016 打开导出件与参考文件并排比对、拖动节点看连线跟随）未做；`sql/dm8/017` 建表脚本尚未在开发库执行。
  - **风险留痕**：参考文件 `工控网拓扑.vsdx` 含现场真实 IP 与设备名，加 `.gitignore`，不提交、不外发。

- **2026-10-30 08:33:12** **★ 起 Redis / worker / beat 后当场抓到第四个缺陷：滚动任务在 beat 真跑的第一分钟里就全挂（aware / naive 时区）；补 1h·1d 桶并验证 beat→worker 生产路径**
  - **部署补齐**：`docker compose -f docker-compose.redis.yml up -d` 起 `netpulse-redis-1`（6379），Celery worker 订阅 `collect` + `enforce`，beat 只登记 `status-maintenance`——**`SNMP_COLLECT_ENABLED` 保持默认关，beat 不会自动全网轮**，采集仍由人工轮触发。
  - **★ 第一次手工触发 `netpulse.status_maintenance` 就报错**：`rollup_1h` → `TypeError: can't compare offset-naive and offset-aware datetimes`；`rollup_1d` 只回 `written=0`（它依赖 1h 的行，1h 没有产物时它「静默 0 行」，与「真的没数据」在返回值上一样）。**按 beat 的排期，一天 144 次全失败，而 758+ 条单测全绿**——因为 `test_dm.py` 的滚动用例一律传 naive 常量 `NOW`，**生产入口传的是 `datetime.now(timezone.utc)`**。这已经是同一形状的第三次：测试里的形状与生产入口的形状不是同一个（前两次：`probe_switch_status` 缺 import、停摆判据只在「跑采集时」执行）。
  - **修法**：`status_rollup._naive()` 在 `rollup_hours` / `rollup_days` / `cleanup` 三个入口把 `now` 归一到 **naive UTC**（与 `status_service._naive` 同口径——那里早就记过「DM8 绑定 aware 参数做范围比较会被静默比丢」，所以这不只是比较抛错，范围查询也会静默少行）。顺带删掉 `rollup_hours` 里被复制粘贴了两遍的同一段 `data_rows` 查询。
  - **反向用例**：`test_dm.py::StatusStoreTests.test_rollup_accepts_aware_now_from_beat` 专门喂 **aware `now`**（既有用例全用 naive，加一条同形状的没有意义）。修复前生产上的 TypeError 就是这条用例的反向证据。全量 **762 条 OK / 20.7 秒**。
  - **修复后实测**：`rollup_1h` 写 **1386 行**（77 台 × 18 小时，昨天 15:45 那个 5m 样本之后的小时按 `samples=0` 显式补齐）、`rollup_1d` 写 **154 行**（77 × 2 天）、`cleanup` 删 0。再跑一遍 `written=0`——**幂等在生产路径上也成立**（内容没变就不写）。
  - **beat→worker 生产路径两次核到**：`celery call` 投递 → worker 3.36 秒 `ok: true`；08:31:21 beat 自动 `Sending due task status-maintenance` → worker 2.42 秒执行、`written=0`。**这条路径在本次之前从没跑过**（beat 从没起过）。
  - **人工整网基线轮**（判据 1 前置）：77 台 **114 秒**跑完（MAC 段 49 秒 + 旁路列段），`success 64 / unreachable 13`（13 台全部是 `icmp_failed: exit=1` **且 SNMP `sysUpTime.0` 也无响应**——门控顺序核过：ICMP 通了还会继续试 SNMP，只有两者都不通才 `unreachable`，没有违反「ICMP 不许单独判离线」）。3172（`test` 机）`online`、ICMP 2ms、uptime 237056s。
  - **★ 三列的百分比今天仍不会出现，而且这是对的**：整网轮后每台在 24h 窗口里只有 **2 个样本**、覆盖率 0.21%，接口如实回 `displayable=false` + `availability=null`（判据 4）。要出百分比必须让周期采集**连续跑满窗口**（24h 需 ≥480 个样本）——这不是代码没写完，是**时间还没到**。`summary.stalled` 也仍为 `true`：周期采集关着，手工轮间隔远超 `2P=180 秒`，按判据 3 全部行显示「采样过期」是设计内行为。
  - **回写**：V7 §26.9 增「P6 进行中」与第 4 条实点发现；§26.9 第 2 条（缺 beat）补上「2026-10-30 已补」及三列门槛说明；`AGENTS.md` 不可回退约束新增一条「滚动入口必须把 `now` 归一到 naive UTC，`test_rollup_accepts_aware_now_from_beat` 不许删」。

- **2026-10-30 08:11:57** **重启后复测：单台手动刷新 200、CPU / 内存两列出真读数；★ `netpulse.sh` 停不掉别人的进程时不报错**
  - **复测结果**（新进程 pid 2500134，10-30 08:06:58 起）：`POST /api/v1/status/switches/111/probe` → **200 / 1.4 秒**，`{"state":"online","changed":false,"bucket_at":null}`（`bucket_at=null` 就是 §26.2「手动探测不写历史桶」的正面证据）。同一台随后 `switch_status` 里 **CPU 13% / 内存 21%**——与 §15.11.1 真机对拍时那台的 14 / 21 同量级，P4 的读路径在真机上通了。
  - **界面两条文案分支都核到**：被探测那行显示 `13%` / `21%`，其余 76 行显示「**未采到**」（开关开着但没读到），**没有一行是 0%**；表头 tooltip 走的是「开着」那一支：「负载每 10 轮读一次（周期 90 秒 ≈ 15 分钟）…读到了就写数，没读到写「未采到」，不写 0%」。
  - **★ 判据 3 在这里第二次现形**：刚探测过的那一行 `observed_at` 是 33 秒前，界面仍写「采样过期」——**这是对的**，停摆是全局覆盖（D16），单台新鲜采样不许把那一行抬出「过期」。写在这里是为了下一个 Agent 不把它当 bug 修掉。
  - **★ `scripts/netpulse.sh` 的一处静默失败**（本次撞到）：服务进程属主是 `root`，用普通用户跑 `restart` 时 **stop 那一步杀不掉别人的进程，但脚本不报错**，直接进 start，新进程 `[Errno 98] address already in use` 退出——**旧进程继续跑旧代码，而输出里只看得到 uvicorn 的启动/关闭行**。所以「我重启过了」必须用 `ps -eo pid,lstart` + `server.err.log` 里有没有第二条 `Started server process` 来核（本次就是这样发现 07:59 那次「已重启」其实没发生）。**脚本本身没改**：要么让 stop 失败即中止并打印「旧进程 pid=… 属主=…，需要 sudo」，要么在 start 前查端口占用；这条留给下一个动 `scripts/` 的人。
  - 本轮未改代码，只复测与记录。全量单测仍是 **761 条 OK**（上一条 08:00:39 那次跑的）。

- **2026-10-30 08:00:39** **★ 实点抓到的第三个缺陷：`redis_client()` 是惰性的，于是「读可降级」在手动刷新这条路上从不成立（没起 Redis 的机器一律 503）**
  - **现象**：重启后再点「刷新这台」仍是 `503 {"code":503,"message":"nonce store"}`，19 毫秒返回——**不是门控慢，是根本没走到门控**。
  - **真因**：`services.probe_switch_status()` 里那段「Redis 不可用时读侧可降级到进程内锁」写的是 `try: redis = redis_client() except: redis = None`。而 **`redis_client()` 自己的 docstring 就写着「连不上不抛」——它只造客户端，不连接**（`redis.Redis.from_url(...)` 是惰性的）。所以 `redis` **永远非 None**，`except` 那条分支在这台机器上从不触发，`RedisHostLock.try_acquire()` 才在第一次真连接时抛 `StoreDown` → 被 `on_store` 统一映射成 503。**注释里的判据与代码里的判据不是同一件事**：注释说「Redis 不可用就降级」，代码问的是「造客户端有没有抛异常」。
  - **修法**：拿锁之前 `redis.ping()` 一次（`socket_connect_timeout=2`，最多多等 2 秒），连不上就 `redis = None` → 回落 `MemoryHostLock`。与 §2.4「**读可降级、写必须拒绝**」一致——探测只读设备，写的只是本库的 `switch_status`。
  - **为什么 503 的文案也误导**：`on_store` 把**所有** `StoreDown` 都回成 `"nonce store"`（那个 handler 是为登录 nonce 写的），per-host 锁挂了的运维看到的是「nonce」，不会去查 Redis。**这次不改它**（改错误字符串要有 HTTP 层测试兜着，而本仓库没有），只把成因记在这里。
  - **测试**：`test_dm.py::StatusStoreTests.test_probe_falls_back_to_memory_lock_when_redis_is_down`——喂一个 **`ping()` 会抛 `ConnectionError` 的客户端**，并显式把 `NETPULSE_HOST_LOCK` 压成 `redis`。判据不是「不抛」：**不降级就会 `StoreDown`，降级了才拿得到门控结果并落库**（反向可判定）。`StatusStoreTests` 18 → **19 条**，全量 **761 条 OK**。
  - **★ 顺带记一条流程判据**：用户说「我已重启」之后，`ps -eo pid,lstart` 仍是昨天 17:57:42 那个进程、`backend/.runtime/netpulse.pid` 的 mtime 也是 17:57、`server.err.log` 里没有第二条 `Started server process`——**重启并没有发生**。以后确认「新代码是否生效」看这三样，别看对话里的说法：`services.py` 的 mtime（18:01:45）**晚于**进程启动时刻，就说明跑的还是旧那份。

- **2026-10-29 17:53:58** **P6 实点抓到「单测全绿也带着走」的 500、`LOAD_POLL_ENABLED` 默认拍板改成 1、看板出数还差 beat 这件事落到纸面**（用户指令：已重启 :8080、给 `admin` 账号、把开关改成 1）。
  - **★ 上一条（17:32:29）对「点一次刷新就是一个 500」的归因是错的，这里更正**：真因是 **`httpapi.py` 引用了 `probe_switch_status` 却没有 import 它**，每次请求都是 `NameError: name 'probe_switch_status' is not defined`（`server.err.log` 的 traceback 落在 `httpapi.py:652`）——**P3 提交 `dc92d7f` 里这个端点就是坏的**。`asyncio.run` 那个问题是修好 import 之后**紧接着会撞上的第二个**缺陷，两条都真、都已修，但**症状归因不能混**：一个是「名字不存在」，一个是「名字存在却在事件循环里跑协程」。
  - **为什么 758 条单测全绿也带着它走**：本仓库**没有 HTTP 层测试**（无 TestClient / httpx），单测调的是 service 函数，端点函数体里的全局名只有请求到达那一刻才解析，`import netpulse.httpapi` 对此完全无感。补了一次性扫描 `test/2026-10-29-p6-verify/scan_endpoint_names.py`（`dis` 取每个端点闭包的 `LOAD_GLOBAL`，逐个查模块命名空间 + `builtins`），**并按「验证必须配反向用例」那条纪律核了脚本本身**：对 HEAD 版 `httpapi.py` 跑它恰好报出 `['probe_switch_status']`，对工作区版本报「无」——**否则「扫出来是空」既可能是干净也可能是脚本坏了**。判据已写进 `AGENTS.md` 的不可回退约束：**新增或改动 HTTP 端点，落地前必须真发一次请求或跑这个脚本**。
  - **`LOAD_POLL_ENABLED` 默认 0 → 1**（用户拍板，V7 §26.8 / §15.11.1 同步）。依据是 §15.11.1 三关全过（补 MIB 原文 → `resolve_oids.py` 核两个叶 → 三台两种固件与 `display cpu-usage` 对拍）。**节奏不变**：仍 `LOAD_POLL_EVERY=10` 轮读一次、逐台错开，不是每轮。**代价是测试侧必须显式压住**：`tests/test_dm.py::DmFixture.setUp/tearDown` 新增把 `LOAD_POLL_ENABLED` 钉成 0 并还原——夹具的交换机是 10.255.8.x（不可路由），让它开着 `probe_switch_status` 就会真发两趟 bulk walk，**测试耗时取决于开发机到那个网段有没有路由**（与 `SNMP_PROBE_ENABLED` 同一类危险，同一个位置一起压）。`test_status_probe.LoadTests` 原 `test_disabled_by_default_and_sends_no_packet` 拆成 `test_off_wins_and_sends_no_packet`（显式 0 时一个包都不发）+ `test_enabled_by_default`（钉住默认值本身是拍板结果，防回退）。
  - **P6 详情抽屉实点通过（判据 6 的新后端分支）**：登录后 `#status` 列表 77 行全「采样过期」、**没有一行红色**、停摆横幅「距上次成功采集 32 小时，阈值 180 秒」（判据 3 第二次用真实数据核到）；抽屉五段全渲染——可用性双条六格「未采样」、状态时间线 7天·5m / 30天·1h / 180天·1d 三档 + 灰色「无样本（不知道，不是第四种状态）」图例、不可达时段分布标题「按本机钟点」且空窗口文案如实说「这个窗口里没有…1 小时的桶只留 30 天」、最近事件读 `detection_events`。接口侧核对：`unreachable_hours` 已是 `{counts,from_at,to_at,days,buckets,offset_min}` 且 `offset_min=480` 原样回显、`summary.load_enabled` / `load_every_rounds` 到位、无 D17 报错条。
  - **★ 顺带查明的部署缺口（不是代码缺陷）**：实点时 5m 桶有行、**1h / 1d 桶 0 行**——`netpulse.status_maintenance`（beat 每 10 分钟）没有进程在跑。后果是 24h / 7d / 180d 三列永远「未采样」、时段分布永远空图。**读侧算法是对的**（窗口里没有桶就说「不知道」，正好是判据 2 与文案纪律要的形态），缺的是 worker/beat 进程。已写进 V7 §26.9 落地状态，避免下一个 Agent 把「三列没数」当成看板 bug 再查一遍。
  - 全量单测 **760 条 OK / 12.8 秒**（+1：`test_enabled_by_default`）；改动文件 CR=0。**仍需用户再做一次**：① **重启 :8080**——当前进程还是 17:35 那份代码，缺 import 的 500 与开关默认值都要重启才生效；② 判据 1 需要真断一台设备的电；③ 判据 6 的**旧后端分支**仍未演（要另起一个旧版进程）。

- **2026-10-29 17:32:29** **P4 落地：CPU / 内存两列接进采集轮与单台手动刷新（负载读降频）、★ 修掉「点一次刷新就是一个 500」**（V7 §26.6 / §15.11.1，用户指令：服务已重启，处理未闭环内容）。
  - **接线的形状**：`collect_worker.collect_loads()` 把 `status_probe.read_load()` 放进**旁路列那同一段取数**（`collect_side_blobs`），因此自动带上工人池、per-host 锁、续租检查与单台超时（D18：读列的取数段必须在锁里），不新写第二套调度。**只读本轮门控通过且 MAC 采成功的台**——连基础列都答不上的台再补两列只会把单包超时加进整轮，读回来的还是 0 行。`services.probe_switch_status()`（单台手动刷新）在门控通过时读一次。
  - **★ 不是每轮读，默认 10 轮一次、逐台错开**（`round_no % LOAD_POLL_EVERY == switch_id % LOAD_POLL_EVERY`，与 §4.3.9 的档位同一个式子）。理由：`read_load()` 两列各一次 bulk walk，实体表按端口规模有 83~132 行（§15.11.1 实测），W2-1 刚把整轮从 176.7 秒压到 60.7~69.7 秒，每轮加回 77 台就是往回走；CPU / 内存是慢变量。**`10` 是待拍板项**（V7 §26.6 / §26.8 都标了），改 1 要重测 `T_round`；`LOAD_POLL_EVERY` 非法值回落默认、`0` 与负数夹到 1，**不抛**——采集轮不能因为一个环境变量写错就崩；`round_no` 取不到时**一台都不读**（宁可不采，也不退化成每轮全读）。
  - **★ 两种 NULL 做成两种形状**（这条是降频唯一的新风险）：`record_sample(load=None)` = **这轮没试** → `switch_status.cpu_percent/mem_percent` 与桶的 `cpu_samples` **都不动**（「这轮没采的列，旧值保留」）；`load={"cpu": None}` = **试过没读到** → 如实写 NULL，界面「未采到」。原实现两者都会写 NULL，那样页面上的 CPU 每十分钟闪一次空白；反过来把「没读到」兜成 0 就是「一台满负载的交换机看起来闲着」（§26.8 文案纪律）。桶只累计非 NULL 的读数，所以可用性分母照涨、负载样本不灌水。
  - **★ 修掉 P3 遗留：`POST /api/v1/status/switches/{id}/probe` 在事件循环里调 `asyncio.run`**。`status_probe` 的两个入口都是同步函数、内部用 `asyncio.run` 驱动 PySNMP，而端点是 `async def` 直接调用 → **每次点「刷新」必抛 `RuntimeError: asyncio.run() cannot be called from a running event loop`**（界面就是一个 500）。改 `run_in_threadpool` + 失败 `session.rollback()`，与 `probe_mac_source` 同一处理。**P3 的浏览器实测没有暴露这一发，因为它只在点「单台刷新」那一条路径上才走到。**（**归因已被 17:53:58 那条更正**：实点抓到首发症状其实是 `NameError`——`probe_switch_status` 压根没被 import；`asyncio.run` 是修好 import 之后紧接着会撞上的第二个缺陷。两条都修了。）
  - **测试 746 → 759 条全过（12.0 秒），`LOAD_POLL_ENABLED` 仍默认 0 所以生产行为零变化、`fixture_mode` 跳过这一段**：`test_status_probe.LoadCadenceTests` 6 条（默认 10、环境变量覆盖与非法值、错开式与 §4.3.9 同式、77 台 × 10 轮到点总数恰好 77 且每轮都有台到点、`round_no=None` 在最激进档位也不读）；`test_collect_concurrency.LoadPollTests` 6 条（只把到点的台放进取数段、没到点的台**不在返回值里**而不是值为 `None`、读失败写 `cpu=None` + `reason=load_walk_failed` 且同轮另一台写成 0 也不混淆、凭证解析不出来不连坐、**在同一把 per-host 锁里且抢锁失败的一台不许释放持有者的锁**、`load_read_targets` 只放行门控通过且 MAC 采成功的台）；`test_dm.py::StatusStoreTests.test_load_absent_keeps_value_and_failed_read_writes_null` 一条达梦往返（三种轮次的落库形状）。`StatusStoreTests` 17 → **18 条**。**★ 「开关开着才跑的那条分支」原先住在 `run_collect_round` 内部，测试永远走不到**（开关默认 0），所以把那层过滤抽成 `load_read_targets(targets, outcome)` 才有地方钉住——新增读列段时都要按这个形状写。
  - **V7 回写**：§26.6 新增「负载两列的写入节奏（P4）」段（错开式、复用取数段、两种 NULL 的写入形状、开关与 fixture 的跳过）；§26.7 的 CPU / 内存列补「这是降频列，表头 tooltip 必须写明节奏，不能让运维把 32% 读成此刻 32%」；§26.8 开关表补 `LOAD_POLL_EVERY` 一行；§15.11.1 的「P4 才接采集」改成「P4 接线已完成，本节通过的是这两个数字能用、不是在跑」；§26.9 落地状态 P0–P4 并列出 P4 的测试名。前端 `loadTitle()` 按 `summary.load_enabled` / `load_every_rounds` 给 tooltip，**库里没有「最后一次读数时间」这一列，所以只说节奏不说时点**。
  - **仍未做**（不掩饰）：**`LOAD_POLL_EVERY=10` 待人工拍板**；§15.11.1 三关虽全过，**开关默认仍是 0**，改成 1 之前这个开关在真机上一次都没开过（那 54 台走 56813 树的设备里，框式机会按 `pick_entity_row` 返回「未采到」——这是设计而不是缺陷，但界面表现要有人看过才算数）；判据 1（真机断电 → 一轮内 `unreachable`、恢复 → 一轮内回 `online`）与判据 6 的旧后端分支**尚未做过**；P6 的详情抽屉实点与生产重启待用户执行。

- **2026-10-29 17:08:38** **P3 收口：判据 2 的单测、时段分布的时区与窗口两处真实缺陷修掉、V7 / `AGENTS.md` 回写**（用户指令：服务已重启，处理未闭环内容）。
  - **★ 时段分布的钟点轴原先按 UTC 归格**：`unreachable_hour_histogram` 直接取 `bucket_at.hour`，而 `bucket_at` 存的是 UTC。东八区「夜里 0 点关机」的那台会画在「下午 16 点」那一格——**这张图唯一的用途就是区分排班关机与随机掉线，轴一错整张图就是一个看起来合理的错结论**。改成 `offset_min` 参数（详情接口透传，钳到 ±840），前端按 `-new Date().getTimezoneOffset()` 传本机偏移。**缺省 0 只给脚本与旧调用方，页面必须显式传**。
  - **★ 窗口原先在界面写死「180 天」，实际只有 30 天**：小时粒度的桶保留 30 天（§26.6 的 `RETENTION`），1d 桶聚不出钟点，所以这张直方图最多只能看 30 天。接口现在返回 `{counts, from_at, to_at, days, buckets, offset_min}`，标题用 `days` 由数据算出来；无样本时 `days=0 / from_at=None`，界面说「这个窗口里没有」而**不说「180 天里没有」**。V7 §26.5 / §26.7 那两处「180 天」同步更正。
  - **★ 详情接口的「最近 20 条 `last_error` 变化」没有存储来源**（§26.7 原文这么写，P3 实现时改用 `detection_events`，`switch_status.last_error` 只有当前值、错误史不落任何表）。把这条差异回写 V7，避免后来人以为漏实现了一个字段。
  - **旧后端形态显式拒绝**：`unreachable_hours` 是裸数组时前端**不画，并写「详情接口还是旧版形态，重启服务后刷新本页」**——兼容它等于画一张 UTC 轴的图，比不画更糟。这是 D17 那条纪律在同一段落里的第二次应用。
  - **判据 2 的两条 DM 往返单测**：`test_shift_pattern_reads_33_percent_in_all_three_windows` 喂入「每天 8 小时在线、16 小时网络不可达」的 1h/1d 桶序列，三个窗口都必须算出 **33.3% ± 0.5 且覆盖率 100%**（D13 撤销自动熔断的直接算术验收——旧闩锁会把同一台报成 90% 以上）；`test_icmp_reachable_switch_has_low_collect_rate` 钉住「**可用性 100% 与采集成功率 50% 同时成立**」，防的是后来人按列名把 `up_samples` 当可用性分子。**一次踩坑**：日桶必须落在日界（`hour=0`）上——`bucket_at >= since` 是闭区间，挂在 08:00 会让 7d 窗口多算一天（168 → 192），判据就变成在测边界写法而不是测算术。另补 `test_unreachable_hour_histogram_uses_the_callers_clock`（偏移归格 + 跨度 + 空窗口）。`StatusStoreTests` 14 → **17 条全过**。
  - **V7 回写**：§26.9 加「落地状态」段（P0–P3 已落地、P4 未做、七条判据各自状态，**判据 1 与判据 6 的旧后端分支明确写「尚未做过」**）；§26.7 接口表两行按实现更正；D17 键名单补 `availability.collect_rate` 并写清理由。
  - **`AGENTS.md` 两处旧表述更正**：第 20 行「「设备状态」页尚未实现」与 §不可回退约束里「2026-10-29 定案，**代码未写**」——P0–P3 已落地，改成现状并保留 P4/判据 1 的未做项。**43bbc86 那次提交的信息说「AGENTS.md 更新：设备状态页已落地」，实际只改了别的行，这两处漏了。**

- **2026-10-29 16:06:03** **P3 落地：设备状态看板的六个接口 + 前端页 + 详情抽屉 + D17 契约自检（V7 §26.9 阶段 P3；§26.7、§26.8）**（用户指令：开始按方案执行开发任务）。时间戳取该批文件入库时刻（`dc92d7f`）；条目本身在 17:01 补写，同批的文档回写与两处缺陷修正见上面那条。
  - **接口（`httpapi.py`）**：`GET /api/v1/status/switches`（列表 + 顶部 `summary`）、`GET /api/v1/status/switches/{id}`（详情 + 24 小时不可达分布）、`GET /api/v1/status/switches/{id}/series?granularity=5m|1h|1d`、`POST /api/v1/status/switches/{id}/probe`（单台，只门控只更新最新态）、`POST /api/v1/status/refresh`（整网，**同一个 `ManualCollector`**，已有轮在跑返回 **202「本轮进行中」**，不叠加第二轮），加上 P1 已落地的 `POST /api/v1/switches/{id}/collect-pause` 共六个。**`STATUS_DASHBOARD_ENABLED=0` 时五个 status 接口一律 `404` 而不是空数组**——空数组会被前端读成「全网没有交换机」，那是一个比 404 更糟的假结论（§26.8）。
  - **★ 读侧补了两个键，界面才算得出来（§26.5 / §26.7）**：`_availability_bucket` 原先把 `up_samples + snmp_down_samples` 合成一个「可达」分子，抽屉里那条**采集成功率**进度条没有分子可用。现在每个窗口同时下发 `snmp_up`（纯在线样本）与 `collect_rate`（`snmp_up / samples`），**前端不做可用性算术**的纪律因此守住。这一条是 P3 实施中发现的**规格缺口**，不是新增设计：§26.7 要求「可用性与采集成功率两条条」，而 §26.5 定义的两个分母在 payload 里只有一个。`collect_rate` 同时进了 D17 键名单。
  - **前端（`index.html` / `app.js` / `app.css`）**：导航加「设备状态」，`page === 'status'` 一整段。列表列 = 交换机 / 状态（含「已持续」「抖动 n 次」、停采备注、`last_error`）/ 最后心跳 / 运行时长 / 端口 up / CPU / 内存 / 24h / 7d / 180d / 操作；**CPU 与内存在 `LOAD_POLL_ENABLED=0` 时显示「未启用」，不显示 0%**。详情抽屉给可用性双条（可达 / 采集成功率）、5m·1h·1d 三档时间线、24 小时不可达时段分布、最近事件。**时间线按 epoch 补空格子**（`step` 由粒度决定，`last = floor(now/step)`），缺桶画成灰格——「这两天没数据」必须看得出来，不能把断点连成线。
  - **D17 契约自检**（沿用 D11 的纪律）：缺 `state` / `observed_at` / `availability.samples` / `coverage` / `collect_rate`，或有 `paused` 时缺 `paused_info.paused_at` → **报错条 + 整块不画**，文案点名缺哪些键并写「重启服务（`scripts/netpulse_manager.sh`）后刷新本页」。「新前端 + 旧后端」是会真实出现的状态，空白会被读成「这台没有数据」。
  - **文案与颜色纪律落地**：页面不出现「离线」（写「SNMP 不可达」/「网络不可达」）、不出现「正常」（写「在线」）、百分比必带覆盖率；整屏红色预算两处（停摆横幅 + 真不可达的行），**停摆时全部行降为「采样过期」且没有一行是红的**。
  - **浏览器实测**（本地 8081 dev 服务 + 一次性只读账号，验完立即停用）：77 行全部「采样过期」+ 停摆横幅、无红色行（判据 3 的真实数据核对）；汇总芯片、端口数、心跳、三个窗口列渲染正常。
  - **落地当时的未做项**：判据 2 的单测（上面那条 17:08:38 已补）、负载两列接线（P4，`read_load()` 还没有生产调用点）、`AGENTS.md` 两处旧表述（17:08:38 已更正）、判据 1（真机断电 → 一轮内 `unreachable` / 恢复 → 一轮内回 `online`）仍需人工配合。

- **2026-10-29 14:48:57** **P2 落地：历史桶滚动与清理（V7 §26.9 阶段 P2；§26.6）**（用户指令：开始按方案执行开发任务）。
  - **新模块 `status_rollup.py`**：`rollup_hours`（把窗口内每小时的 6 个 5m 桶**重算求和**覆盖 1h 桶）、`rollup_days`（同构，1h → 1d）、`cleanup`（5m 7 天 / 1h 30 天 / 1d **180 天硬上限**，分批 ≤5000 行 `DELETE`，**不用 `DROP PARTITION`**——三种粒度同表，整月 DROP 会带走还没到期的 1d 行）。**重算整桶不做增量加法**：重跑一遍结果必须一样（`test_rollup_hours_recomputes_whole_buckets_idempotently` 钉住「内容没变就不写」）。
  - **两个实现定案（已回写 V7 §26.6）**：① **零桶只对「有过至少一个 5m 样本」的设备补**——从未采样的设备写 `samples=0` 行等于把「从未启用」伪装成「采了 0 次」；停采期间的 0 桶是事实，不回填不抹平。② **滚动与清理合在 `netpulse.status_maintenance` 一个 celery 任务、beat 每 10 分钟一班**（1d 滚动与清理搭车，不单列条目）；`task_runs` 仍按三个 task_name 分记。回填窗口小时 7 天、天 31 天，早于回填窗口的缺口没有数据、补 0 没有信息量。
  - **beat 注册不再受采集开关约束**（§26.2）：`status-maintenance` 开关关着也登记；`SNMP_COLLECT_ENABLED=1` 才追加 `collect-huawei`。`task_routes` 增加 `netpulse.status_maintenance → collect` 队列（低频轻任务，不值得单开 worker）。`test_collect_queue_only` 与 `test_beat_registers_nothing_when_the_switch_is_off`（更名 `..._only_maintenance_...`）同步改为守新口径。
  - **测试**：全套 728 个通过（`StatusStoreTests` 新增 4 条：整桶重算幂等、不补零桶、三种粒度保留期、task_runs 记录）。
  - **未做**：六个 `/api/v1/status/...` 接口与前端页（P3）；负载两列接线（P4）；生产 :8080 重启（P6）。- **2026-10-29 14:35:54** **P1 落地：状态看板两张表 + 门控接线替换跨轮熔断（V7 §26.9 阶段 P1；§10.1、§二十六、§7.4/§7.5）**（用户指令：开始按方案执行开发任务）。
  - **`sql/dm8/016_switch_status.sql`（新）**：第 27/28 张表（`switch_status` 一行一台最新快照、`switch_status_history` 5m/1h/1d 桶聚合，月分区）+ `switches` 三列（`collect_paused` / `collect_paused_at` / `collect_paused_note`，**加列不回填**）。空库脚本 `001_schema.sql` 同步补齐两张表与三列（现在共 28 张表）。**已在开发库 dm8-NetPulse 上执行通过**（tables=2、columns=3；执行器留档 `test/2026-10-29-status-board/apply_016.py`——注意 SQLAlchemy `text()` 会把注释里的 `:00` 当绑定参数，须用 `exec_driver_sql`）。
  - **★ `up_samples` 口径修正（V7 §26.5、§7.4 注释同步）**：最早一版公式写「`up_samples / samples`，up = snmp_ok 或 icmp_ok」，但 §7.4 的 `ck_ssh_samples` 要求**三列互斥、求和等于 samples**——两处打架。按更硬的一方（约束）修公式：`up_samples` 只计 `state='online'`（SNMP 通），**「可达」= `up_samples + snmp_down_samples` 在读时相加**；`采集成功率 = up_samples / samples`。`status_store.py` 模块头与两份 SQL 注释都写了这条警示，防止后来人按列名把 `up_samples` 当可用性分子。
  - **★ 门控接线替换跨轮熔断（§10.1）**：删除 `circuit.py` 与 `assemble_round` 的 `open_ids`（`CollectRound` 不再有 `already_open` 预置终态——**每一台都要真的走一次门控**）；barrier 终态集合 `circuit` → `unreachable` / `unreachable_snmp`（两种不可达分开记，`FAILURE_TO_TERMINAL` 同步）；`fetch_switch` 在 per-host 锁之后、任何 walk 之前做门控，不通抛 `CollectionFailed` 终态、不 walk；`CollectRuntime.fail_counts` 保留为**只读指标**（`_next_fail_count` 移入 `collect_worker`，无阈值判定）。**测试反着写**：`test_five_failures_still_get_a_sixth_attempt` 钉住「连败多少轮下一轮照样试探」。
  - **每轮采样（`status_store.py` 新模块）**：`run_collect_round` 收齐终态后在**独立 Session** 写状态（采集轮会话里挂着未提交的 MAC 结算，同一个会话 rollback 会把整轮丢掉；写不进去只把原因记进轮次结果 `status.error`，**看板是辅助面，MAC 结算才是主线**）。`state_since` 只在状态变化时刷新；5m 桶查 + 写（无 `ON CONFLICT`/`MERGE`）；`collect_ok` 结算后补写；`state='unconfigured'` 只写状态**不产生历史样本**。离线回放模式（注入 `walk_fn` 且无主密钥）不发包也不写看板。
  - **无凭证分流**：`status_probe.snmp_credential_gap()` 按**采集真正会用的解析快照**判（v2c 查 community 密文、v3 查 user/auth/priv 配对），缺的台不进本轮分母、由编排写 `unconfigured`；判「缺什么」不判「密文解不解得开」（解密失败是故障，不是未配置）。
  - **停采接线**：`collect_targets` 过滤 `collect_paused`（用 `== False OR IS NULL`，**不用 `!= True`**——SQL 三值逻辑会把 NULL 行整个漏掉，表现为「开关一加存量设备全不采」）；`switch_public()` 按 §26.3/D12 **移除恒真的 `status` 字段**，改回 `collect_paused` / `collect_paused_at` / `collect_paused_note`；新接口 `POST /api/v1/switches/{id}/collect-pause`（`paused` 必须是布尔，`"true"`/`1`/缺省一律 400；审计 `switch.collect_pause`）。
  - **`collect_stale` 事件每台每小时最多一条**（§26.4）：去重键 `(switch_id, hour)`，查本小时已有行，不另存状态。
  - **测试**：全套 724 个通过（新增 `StatusStoreTests` 6 条 DM 往返 + `SnmpCredentialGapTests` 3 条 + 门控/不可达改写的 8 条）。**一次踩坑记录**：`test_dm` 里 `from netpulse.status_store import record_round` 与 `task_runs.record_round` 重名，前者要 alias——两个「一轮」的概念在两个模块里各有一份，起名时要注意。
  - **未做**：1h/1d 滚动与清理任务（P2）；六个 `/api/v1/status/...` 接口与前端页（P3）；负载两列接线（P4，`LOAD_POLL_ENABLED` 仍默认 0）；生产 :8080 重启（P6）。- **2026-10-29 11:05:02** **P0 落地：补 `HUAWEI-ENTITY-EXTENT-MIB` 原文、修解析器回溯窗口、`icmp_probe` / `status_probe` 两个模块，负载 OID 与 ICMP 自检真机三项全过（V7 §15.11.1、§15.11.2；§26.9 阶段 P0）**（用户指令：按方案开始执行开发任务）。
  - **补原文**：`vendor/mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB`（华为原文 V3.84 / 2022-11-24，291,707 字节 / 8069 行，sha256 `ebadc333…9ef270e`），`MANIFEST.sha256` 重算到 **25** 条并通过核对，`vendor/mibs/README.md` 的来源表与闭包段同步。
  - **★ 解析器缺陷（不是绕过，是修好）**：`resolve_oids.py` 对这份 MIB **解不出任何 `hwEntity*`**——它的 `MODULE-IDENTITY` 在第 35 行、`::= { hwDatacomm 31 }` 在第 522 行，中间 487 行全是 REVISION/DESCRIPTION，**超过了原先 400 行的回溯窗口**。新增常量 `LOOKBACK_LINES = 4000`（实测只多解出 2 个定义、`WANT` 里既有结果一条都没变）。**没有**为此往 `ROOTS` 常量里塞一个无法复核的根——那等于把「不可核」伪装成「可核」。解出 `hwEntityCpuUsage` = `1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5`、`hwEntityMemUsage` = `…1.1.7`，均 `Integer32 (0..100)`、`read-only`。
  - **新增 `icmp_probe` / `status_probe` 两个模块**：`icmp_probe.py` 只走 `/usr/bin/ping` 子进程（argv 传参、退出码判据、rtt 取不到写 `None` 不写 0、超时按未通过），四项自检**只有第 4 项（对在册交换机 ping 通）能否定通道**；`status_probe.py` 给每轮门控（`ping` + `sysUpTime.0`，ICMP **不许短路 SNMP**）与负载读取（`LOAD_POLL_ENABLED` 默认 0 时不发任何包）。两个入口都是同步函数、从工作线程调用，异步取数用 `_settle()` 驱动。
  - **★ 真机推翻四个预设，代码与文档都改了**：① 负载**不在 chassis 行**上——`entPhysicalClass=3` 回 `0/0`，真读数在 `entPhysicalClass=9` 的板卡行（S5735S 上是 `MPU Board 0`，实体号 `67108873`）；② **0 的含义是「这一行不适用」**（MIB 原文只说「该实体的 CPU 使用率」，电源/风扇/端口没有 CPU），所以 `pick_entity_row` 把全 0 行排除在候选外；③ **框式机没有「整机」这一行**（S12700E-4 上 LPU/MPU/SFU 六块板各回各的），返回 `None` 显示「未采到」而不是挑一块冒充整机；④ **54/77 台的负载不在 2011 树下**——全网 77 台逐台按两棵树各探一次：**23 台在 2011、54 台在 56813、0 台两棵都没有**。FutureMatrix（华为智选）上报自有企业号 56813、无公开 MIB，两条叶子按 FDB 先例登记进 `KNOWN_UNDOCUMENTED`（理由写清依据），`test_oid_sources.py` 反向钉住「必须留在例外表里」。
  - **★ 一个 locale 坑**：本机 `LANG=zh_CN.utf8`，iputils 的 ping 输出 `时间=1.47 毫秒`，`time=…ms` 正则匹配不上而**退出码仍是 0**——表现为「ping 通但 rtt 永远为空」，与「设备不回 rtt」分不开。子进程环境固定 `LC_ALL=C` / `LANG=C`，**不**把正则改成兼容多语言（每换一种 locale 就多一种漏匹配）。
  - **实测结果**：三台三种固件与 CLI 对拍——3172（V200R024C00SPC500，56813）SNMP 7/13 vs `display` `7%`/`13%`；2612（V200R021C10SPC600，56813）6/49 vs `6%`/`50%`；111（V200R010C00SPC600，2011）14/21 vs `14%`/`21%`。ICMP 自检四项全过（`cap_net_raw`、回环通、对在册设备 `192.127.241.50` ping 通）。SSH 侧只对 `switches.id` 精确指定的设备、先比 `sysname`、只跑两条 `display`、全程不 save。
  - **未做**：`LOAD_POLL_ENABLED` 仍默认 **0**（接采集在 P4）；P1 之后的表、门控接线、接口、页面未动；生产 :8080 仍是旧代码，P6 统一重启。留档 `test/2026-10-29-status-board/`（`NOTES.md` + `p0_verify.py` + `cli_load_check.py`）。

- **2026-10-29 10:25:57** **新增「全网设备状态看板」设计（V7 §二十六），并撤销跨轮自动熔断、改每轮可达性门控（§10.1）；`switches.status` 停止写入与暴露（§2.5）；两张新表（第 27、28 张）与 `switches` 三列进 DDL**（用户需求：列出全部在册交换机，显示在线状态、最后心跳、负载等；要可用性百分比与历史曲线，只保留半年；ICMP 若净收益为正则引入。**本轮只落文档，未写任何产品代码**）。
  - **为什么撤销自动熔断（这条是整节的前提）**：原定「连续 5 次失败 → 熔断，`min(P×2^k, 15 分钟)` 退避试探」（§10.1 旧条款）在**按班次开关机的设备**上是错误的。现场有一批交换机每天只开 8 小时、关机时刻不固定（用户 2026-10-29 明确：**倒班制，不定时断电，无法预计在线时段，只能按采集到的事实判断**）。跨轮闩锁有两个后果：① 关机 16 小时后仍被跳过，**恢复后第一轮采不到**（用户原话：自动熔断后它下次恢复了你就采集不到了）；② 被跳过的轮次不进可用性分母，8 小时在线的设备会显示成 **90% 以上甚至接近 100%**，而事实是 **33.3%**——一个**看起来完全合理的错误结论**，正是 §23.4 说的「最危险的失效是陈旧」的另一半。
  - **改法**：每台的任务在取 per-host 锁后、走任何一列之前做**一次**门控（ICMP 1 秒 → SNMP GET `sysUpTime.0` 4 秒 × 2 次）：两者都通 → 正常采集；ICMP 通 SNMP 不通 → 终态 `unreachable_snmp`；两者都不通 → `unreachable`；两种不可达都**不 walk**（关机设备从每轮吃 60 秒超时降到约 9 秒）。**没有闩锁、没有退避、没有跨轮记忆**，恢复上界是一轮 `P`（默认 90 秒）而不是 15 分钟。`CIRCUIT_FAILS` / `circuit_open()` / `backoff_seconds()` 删除；`CollectRuntime.fail_counts` 保留为只读指标。轮次终态从「熔断」改名「不可达」，§3.1 / §2.5 / §4.5 等处措辞同步（含 `task_runs.message`、LLDP 新鲜度、`miss_rounds` 段）。
  - **唯一的跨轮开关改成人工停采**：`switches.collect_paused`（+ `collect_paused_at` / `collect_paused_note`），新接口 `POST /api/v1/switches/{id}/collect-pause`，走审计 `switch.collect_pause`。**不走 `deactivate`**——那会写 `switches_deleted_log`、设 `is_active=0` 且没有恢复入口，语义是「设备已退役」。停采设备不进轮次分母、不投递任务、`miss_rounds` 不增不减、看板显示「人工停采」且不出百分比。
  - **`switches.status` 停止使用**：全仓只有建表默认值 `'online'` 与 `switch_public()` 的读出，**恒真的假值**。不再赋 `stale`、不再由 API 暴露（`switch_public()` 的 `status` 字段移除，列本身保留不删）。§2.5 的采集健康度改为**读时派生**的「采样过期」。**顺带更正一处标识符错**：§7.3 与 §20 里把采集过期事件写成 `stale_collection`，代码里实际是 `collect_stale`（`collect_health.py:85`），已统一。`collect_stale` 事件改为**每台每小时最多一条**（旧写法每轮每台一条，20 台一夜可造上万行，把真正的检测事件埋掉）。
  - **新状态模型（§26.3）**：库里存四个观测事实 `online` / `snmp_down`（文案「SNMP 不可达」，**不写「离线」**）/ `unreachable`（「网络不可达」）/ `unconfigured`（「未配置采集凭证」）；读时派生四个覆盖层「轮询停摆 / 人工停采 / 未配置 / 采样过期」，**优先级链保证红色只表示设备确实答不上来**——采集停摆时全部行降为「采样过期」，横幅单独报停摆，**不允许出现「77 台同时离线」**。
  - **ICMP 的引入与边界（D14 + §15.11.2）**：主判据仍是 SNMP（准入产品每轮本来就要拿表；现场有禁 ICMP 的交换机，把 ping 当主判据会把一整类健康设备画成红）。ICMP 只作第二通道，用来区分「关机/断网」与「SNMP 不可达/凭证错」，**只允许把状态往保守方向修，不许单独判离线**。本机实测 `net.ipv4.ping_group_range = 1 0` → 非特权 ICMP socket 被禁（DGRAM `EACCES`、RAW `EPERM`），`/usr/bin/ping` 带 `cap_net_raw` 且普通用户可用，**所以只走子进程**。明确禁止：改 sysctl、给 Python 解释器 `setcap`、自写 raw socket。启动自检四项，**第 4 项（对一台在册交换机 ping 通）才是真判据**——前三项只证明二进制能跑（回环不需要 cap），拿它当结论正是本仓库「验证了一个方向就下结论」的老毛病。
  - **可用性口径（§26.5）**：分母 = **实际尝试的轮次**（不是成功轮次，也不是应有轮次）；`up = snmp_ok 或 icmp_ok`（设备可达即算可用，ping 通而 SNMP 挂的台仍在转发流量）；另出**采集成功率**（`snmp_ok` 占比），两者差得多就是监控这一路的问题。**覆盖率按请求窗口算、不按已有行算**——把「应有样本数」存进桶里会在应用整段没跑时把缺口抹掉，覆盖率永远 100%。覆盖率 < 50% 或样本 < 5 **不显示百分比**（3 个样本画 100% 是假结论）。算例：`P=90` 时 24 小时 960 轮、8 小时在线 320 轮 → **33.3%**、覆盖率 100%；夜间 16 小时的「网络不可达」是事实，不标异常。**不设「预期在线时段」**（用户拍板：只按采集到的事实判断）。
  - **存储（§7.2 / §7.4 / §7.5）**：第 27 张 `switch_status`（一行一台、最新快照）、第 28 张 `switch_status_history`（5m / 1h / 1d 三级桶同表，按月分区）。桶里存 `samples` / `period_sec` / `up` / `snmp_down` / `unreachable` / `state_changes` / rtt·cpu·mem 的 sum+count，并用 `CHECK (up + snmp_down + unreachable = samples)` 钉住分母。保留 5m 7 天、1h 30 天、1d 180 天（**180 是硬上限**）；滚动任务**重算整桶**（幂等），清理每天一次按批删，**`DROP PARTITION` 只在整月都过期时可用**（同表还有 1d 行）。容量约 22 万行。迁移脚本 `sql/dm8/016_switch_status.sql`（两张表 + `switches` 三列，**加列不回填**）。
  - **§1.6 参照落点**：SolarWinds 行补 ⑥⑦（**NPM 节点状态的主信号是 ICMP** → 本方案方向相反；Node Details 四件套形态）、LibreNMS 行补 ⑥（Status + Up/Down Time 列、Disabled 灰掉留在列表）、Netdisco 行补一条（**新鲜度按数据源各自算**，本方案因此保留 `observed_at` / `last_collect_time` 两个时间戳）。**新增 Zabbix 行**——它是「主机可用性 + 无数据判定」这个需求下 §1.6 原本的缺口，只借三态里的 `Unknown`（还没采过）与 `nodata()` 语义；官方华为模板的 `hwEntityCpuUsage` / `hwEntityMemUsage` **只取叶名作线索，数字 OID 一律按 `vendor/mibs` 原文核**。**已查过 §1.6 全表：没有可整段搬的现成实现**，页面与接口自写。
  - **负载列（D 表外的一条纪律）**：仓库 `vendor/mibs` **没有** `HUAWEI-ENTITY-EXTENT-MIB` 原文，所以两个负载叶在本仓库**没有可核来源**。新增 §15.11.1：补原文 → `resolve_oids.py` 核 → 真机 GET（0<x≤100、**两台不同固件**、与 `display cpu-usage` 同量级），三步缺一不可；**在此之前 `LOAD_POLL_ENABLED` 默认 0，列显示「未启用」而不是 0%**（0 是「闲着」，不是「不知道」）。本仓库已因跳过这一步踩过三次（`hwL2IfPortIfIndex`、`dot1dTpPort`、`dot1dBasePortTable`）。
  - **前端（§26.7）**：新增「设备状态」页，列表列照 NPM 节点详情 + LibreNMS 列形裁剪；详情抽屉给状态时间线、可用性双条、**不可达时段分布（180 天按一天的 24 小时聚合，区分排班关机与随机掉线）**、负载曲线。曲线**自绘 SVG**，不引新库。文案纪律：不写「离线 / 正常 / 0% / 100%」。**D17 契约自检**沿用 D11 的纪律（缺 `state` / `observed_at` / `availability.samples` / `coverage` 就整块不画并显式报错）——「新前端 + 旧后端」是必然出现的状态，空白会被读成「全网没有交换机」。
  - **工时与验收（§26.9）**：P0~P6 合计 **6.5 人日**；验收判据七条可执行（断电→一轮内 unreachable、恢复→**一轮内**回 online；8h/16h 的桶序列单测算出 33.3%±0.5；停 worker→全部「采样过期」且**没有一行红**；覆盖率不足不出百分比；`switch_public()` 契约里没有 `status`；旧后端 payload 触发报错条；停采后轮次分母减一并可在恢复后一轮内回表）。
  - **未做**：本轮只改 V7 / `CHANGELOG.md` / `AGENTS.md`。代码（门控接线、两张表、接口、页面、负载）全部待做，按 §26.9 的 P0 起。**生产 :8080 仍需重启**（历史遗留，见 2026-10-28 16:33 条目）。
- **2026-10-29 14:00:39** **D19 文档收口补完（`AGENTS.md` / `NOTES.md`）+ 全量单测基线 692 项。**
  - **`AGENTS.md` 新增一条不变量**「per-host 锁必须覆盖两段取数，且『派发顺序』与『归并顺序』是两件事」：`collect_side_blobs` 的 `lock` 是必填关键字（锁忙按 `side_walk` 跳过、不影响 MAC 结算与 `miss_rounds`）；LPT 只改入池顺序，**归并仍按 `switch_id`**（`mac_flap` 判定依赖输入顺序）；`dispatch_order` 必须过滤「覆盖不到本轮目标一半」的探针轮**否则 LPT 静默退化成按 id 排**；并记 A/B 数字与「不足以改 `P`」。
  - **`NOTES.md`**：结论新增第 9 条（A/B 口径、数字、为什么不能据此改 `P`、「LPT 保留」与「`P` 不动」要分开读）、文件表补结果、回写清单补 D16–D19、「仍待办」改为四条全部闭合、单测基线 684 → 692。
  - **全量单测**：`SNMP_PROBE_ENABLED=0 .venv/bin/python -m unittest discover -s tests -t tests` → **692 项 / 0 skip / 37.081 秒 OK**（684 + D18 的 2 条旁路列锁用例 + D19 的 6 条派发顺序用例）。行尾符已核，改过的 8 个文件 CR 计数全为 0。
  - **时间线留痕**：上一条（11:42:21）的「落点」里提到的 `NOTES.md` / `AGENTS.md` **实际是在本条时间点才写完的**——V7 的三处正文（§2.5.3 两处、§十五 15.2、§十三）确实在 11:42 前后落盘。这样写是为了不让后人把两批改动当成同一时刻完成。

- **2026-10-29 11:42:21** **D19 真机 A/B 定案：LPT 派发顺序快 18.66 秒（6.2%），保留；`P` 维持 90，不据此改 60。**
  - **怎么测的**：`test/2026-10-28-p0-plan/lpt_ab_probe.py`，同一窗口、固定种子随机分配（不是 ABAB——旁路列档位按 `round_no` 轮转，ABAB 会让某一支系统性地多采某些档），**1 轮预热 + 每臂 8 轮**，`W=19`、`ENFORCE_MODE=off`、每轮先拿全局轮次锁 `process_round_lock`。基线臂用 `patch.object` 把 `collect_worker.dispatch_order` 打成返回空列表（= 原 `switch_id` 升序），**产品代码里没有 baseline 分支**。判定只看墙钟中位数（n=8，nearest-rank 的 p95 就是 max，不报 p95）。
  - **结果**：基线中位 **301.38 秒**（280.30–337.06）/ LPT 中位 **282.72 秒**（258.40–309.86），**快 18.66 秒 = 6.2%**；两臂成功台数中位 **76.5 / 76.0**，无一臂掉覆盖（17 轮全部满足「成功 ≥60 台」的入选用例；零星失败是本轮设备侧超时，两臂都有）。落盘 `lpt_ab_probe.json`。
  - **为什么不能顺手把 `P` 压到 60**：这轮跑在**被 IDE 压到约 80% CPU 的 4 核开发机**上（`W=19` 个工人 + GIL 争用），墙钟 280–337 秒是生产口径 62–69 秒的 **4–5 倍**。**绝对值不可与生产口径混用，只有臂间相对差可用**；收益若按轮长等比例缩放，生产口径下只对应 **约 4 秒**（6.2% × 62.4），`62.4 − 4 ≈ 58 秒`，**贴 `P=60` 仍无余量**，而 §2.5.3 原先「LPT 值 12.2 秒 → `P=60` 重新变成候选」这个推定**已被这次实测削弱**。要压 `P`，得在空载机器上重跑同款 A/B，或先按拆事务把固定开销压下来。
  - **判决**：LPT 保留（已落地、无开关、`dispatch_order` 缺历史时退回原序），`P` 不动。**「LPT 保留」与「`P` 不动」是两个独立结论**——把前者当成后者的依据是误读，反过来把后者当成「LPT 没用」也是误读。
  - **落点**：V7 §2.5.3 A/B 框（原「待办」句整段替换为结果 + 判据 + 为什么不能改 `P`）、§2.5.3「`P` 取 90」结论补一条 2026-10-29 复核、§十五 15.2 第 2 项、§十三 P0 完成度下面那段「仍卡人工的只剩 D16–D19」（四条全部闭合，逐条写结论）。`NOTES.md` 与实施计划同步。
  - **口径纪律**：这一条**只撤销**「LPT 值 12.2 秒」的可迁移性，**不撤销**「拆事务值 3.36 秒」「`W` 加不救墙钟」两条——它们各自有单独的量测口径，别被本次结果顺手带走。

- **2026-10-29 09:58:57** **D16 / D17 / D18 拍板落地：维持 `LOCK_TTL_SEC=300`、锁语义按实现改文档、旁路列段补 per-host 锁（V7 §2.4 / §十五 15.2 + 代码 + 回归用例）。**
  - **D16 维持 300**：前提（Windows/Docker 时钟跳变 116.7 秒）确实消失，但下调只换「崩溃后少占一会儿锁」，代价是把环境事实写死进常量；按判据 `TTL > 60 + 跳变 + 15`，300 满足且无副作用。**不改值**，V7 §2.4 只把结论写成「已拍板」。
  - **D17 取「承认现状、改文档」**：§2.4 原正文「等待到持有者释放」在产品里没有对应路径（`try_acquire` 是一次 `SET NX`，拿不到立即 False）。改成「立即记 `host_lock_busy`、本轮不判、下轮重判，**最坏晚一个周期 `P`（90 秒）而不是 60 秒**」；§十 对外口径里「设备正在采集时要等锁，最坏一次 `COLLECT_TIMEOUT_SEC`」整句作废并写明原因。**代码零改动**——不补 `wait_for_acquire`：那会把「采集进行中」变成「下发挂起」，enforce 线程被慢设备占住。
  - **D18 旁路列段补锁**：`collect_side_blobs` 新增**必填关键字** `lock`（显式 `None` = 不要锁，仅离线调度夹具），段内按台 `try_acquire → 续租登记 → 取数 → 查 renew_failed → finally 释放`，拿不到锁按 `side_walk` 跳过、不影响 MAC 结算。**为什么必须补**：W2-1 降频后旁路列是 `T_round` 的大头；只读 14 个 redis 整轮量化（`test/2026-10-28-p0-plan/lock_coverage.py`）：`mac` 中位 4.74s、`side` 中位 5.31s，**锁覆盖占比 46.5% → 100%**（Σmac 349.2s / Σside 435.5s）。`lock` 做成必填而非常默认 `None`，是为了让新增调用方必须做一次有意识的选择——可选默认会让「漏传」表现为护栏静默失效。
  - **回归用例**：`test_side_walk_takes_the_host_lock`（锁被占用时不去读设备、其余照常、事后锁已释放）、`test_side_walk_fails_when_the_lease_was_lost`（续租失败不落这一台）。
  - **文档**：V7 §2.4 两条更正框（D17 分歧 → 已拍板、D18 覆盖范围 → 已补齐）与 §十五 15.2 的「随附两条待拍板」；实施计划 §10.5 三行标「已拍板/已落地」；`NOTES.md` 顶部与文件表。

- **2026-10-29 09:58:57** **D19 LPT 派发顺序落地（代码）：`dispatch_order` + `run_round(order=...)` + 旁路列同序派发；结算归并顺序不变。**
  - **改了什么**：`collect_worker.dispatch_order(session, switch_ids, rounds=5)` 读最近若干轮 `task_runs.message.per_switch_sec`，逐台取 `mac+side` 的**中位**降序；缺历史的台按已知台的中位耗时处理（不排最后、也不假设它快）；`run_collect_round` 把它传给 `assemble_round(order=...)` → `run_round(order=...)`，后者只改**入池顺序**，**归并仍按 `switch_id` 排序**（同一 MAC 出现在两台时要判 `mac_flap`，输入顺序变了结果会变）；旁路列用同一份顺序派发。
  - **一个必须有的过滤**：`task_runs` 里混着单台探针轮（P0-3 对账、手工复核），只取「最近 5 条」会让除那一台外全都没历史，**LPT 静默退化成按 id 排**。判据改成「这一轮覆盖了本轮目标的一半以上」（比例而非绝对台数，小规模部署同样适用）。用例 `test_single_switch_probe_rounds_are_not_used_as_history` 钉住。
  - **不新增产品开关**：A/B 的基线组在探针里用 `patch.object` 把 `dispatch_order` 打成返回空列表，产品代码没有 `baseline` 分支。
  - **未改 `P`**：真机 A/B 的结论没出来之前不动周期，见下一条。
  - **用例**：`DispatchOrderTests` 5 条（慢的在前 / 缺历史落在中位 / 单轮离群不拉偏 / 无历史或 `rounds=0` 退回原序 / 投递顺序变但归并顺序不变）。

- **2026-10-29 09:25:05** **P0-3 / P0-4 文档回写：V7 §4.3 / §5.1 / §十三 / §15.1 / §15.4 / §15.9 的状态框与正文同步真机结论（纯文档，无代码改动）。**
  - **为什么必须回写**：两次真机留档各自查出一个**真 bug**，而这两个 bug 的共同点是「单测全绿、文档看起来也对」——`load_inputs` 丢列让 trunk 护栏在真实轮次里**从未生效过**；`_sightings_from_names` 只做精确匹配让 CLI 62 行**全丢仍记 success**。只把结论留在 `test/` 或 CHANGELOG 里，下一个 Agent 会以为护栏是好的、CLI 匹配是好的。所以按 AGENTS.md 的规矩，设备事实与规则变更都落回 V7 对应章节。
  - **落点**：§4.3 新增「端口名必须长短名互认 + 全落空按失败」条目；§5.1 端口类型护栏第 1 条补「★ 2026-10-29 真机复核：这道闸 10-21 起一直失效（已修复）」与真机 `dry_run` 证据；§十三 的 P0 完成度表三行（§15.1 / §15.3 / §15.4）改 ✅ 并更新「需人工授权才能闭合」那段；§15.1 状态框头改为「门槛达成，无显式未验证分支」、原「唯一开口」段换成 P0-3 的闭合结果、表里新增「CLI 回退产品路径」一行；§15.4 状态框改为「四项全部闭合」并加 P0-4 留档条目、正文那个 ❌ 改 ✅；§15.9「尚未解决」里 trunk 护栏那条就地划掉并写明闭合。**`AGENTS.md` 同步两条**：端口名约束补「CLI 回退也必须长短名互认、别改回精确匹配」，两道闸条目补「`load_inputs` 必须搬 `link_type`/`allowed_vlans`，漏搬会让护栏静默失效」。
  - **口径纪律**：`isolate_vlan` 的历史证据（§5.5 / §5.6 / §15.9.2）**一条没删**；原文写「未验证」的地方一律**划掉 + 写闭合原因**，不静默改成「已验证」——这样后人能分辨「当时没验」与「后来验了」。
  - **同步更新**：`test/2026-10-28-p0-plan/NOTES.md` 与实施计划 §三 / §十（P0-3、P0-4 的执行结果、产物清单、新发现）。
  - **验收**：`backend` 全量单测 **684 项 OK、0 skip、44.718 秒**（682 + 2 条 CLI 匹配用例；`load_inputs` 回归用例在 P0-4 之前已计入 682）。

- **2026-10-29 09:19:47** **P0-3 PASS：CLI 回退的「产品路径」首次在真机走通（2825 / V200R022C00SPC500），同刻对账 61/61 全等；途中修复 CLI 短名/全名匹配缺陷（未改进库档案、SSH 只读）。**
  - **做了两段**：① **同刻对账（只读）**——`read_mac_text` 抓一次 `display mac-address` → `parse_cli_mac` → 紧接着（相隔 0.36 秒）走产品 `MacSource.walk('snmp_l2mam')`。结果：CLI 61 行（`Total items displayed = 61`）、SNMP 61 行，MAC 集合 **Jaccard 1.0（61/61）**，端口名长短名互认后**逐条一致 61/61**；CLI 侧 16.66 秒（含建链，与 §4.3 的 `T` 中位 15.4 秒同量级）、SNMP 1.60 秒。② **产品路径单台一轮**——`mac_source='cli'` **只在脚本层注入到一台脱离 session 的 `Switch` 副本上**，库里 `switches.mac_source` 自始至终是 `snmp_l2mam`；`collect_worker` 走自己的 `cli_text_for` → `read_cli_mac_text` → `cli_fallback`：`cli_fallback` 恰好 1 次、`MacSource.walk` 对本台 0 次、`terminals={2825:'success'}`、`task_runs` id=798 `ok`、sightings 61 条与这一轮自己的解析 61 行**逐 MAC 相等**、`last_collect_time` 推进到 `2026-10-29 01:19:27`（UTC）。
  - **★ 探针在跑通前抓到的真 bug（这才是本轮的主要产出）**：`collect_worker._sightings_from_names` 只做**精确匹配**，而 CLI 的 `destination_port` 是**短名**（`GE0/0/25`）、`switch_ports.port_name` 是 SNMP `ifName` 的**全名**（`GigabitEthernet0/0/25`，全库 2469/2469 逐字相等）。实测 2825 上 **62 行一条都匹配不上，而本轮仍记 `success`、留下 0 条 sightings**——等于把 62 条在线终端凭空判成离线，**而且失败得无声无息**（与「设备上真的没有 MAC」返回值完全一样）。修法：按 `running_config.name_keys` 的别名规则（`GigabitEthernet`/`GE`、`XGigabitEthernet`/`XGE`、`TenGigabitEthernet`/`10GE`；`GE` 不配 `XGE`）在**唯一命中**时才认（多条命中说明别名有歧义，不猜）；**整份解析有行、却一条都对不上本台 `switch_ports` 时抛 `CollectionFailed('cli_port_names')`**，不用残表结算。补两条单测：`test_cli_short_names_match_full_ifname_ports`（8 个短名 → 8 个全名口，ifindex 集合相等）、`test_cli_names_that_match_nothing_fail_the_round`（口径是 `GigabitEthernet0/0/99`——首版写成 `GigabitEthernet0/0/1` 反而匹配成功，**是夹具里真有这个口**）。
  - **一次口径自纠**：首轮探针把 B4 判 FAIL——因为拿 **A 段**（01:15 那次读取，61 行）的解析去比 **B 段**（01:17 那次读取，62 行）的入库结果。两次 SSH 之间设备 FDB 多了一条，属正常变化；**判据必须各比各的**（B 段比 B 段自己的解析）。同时修掉 `sorted(dict)` 在两条以上不一致时会抛 `TypeError` 的探针缺陷（只有 0/1 条时不报，属「样本小时看不出来」）。
  - **产物**：`test/2026-10-28-p0-plan/cli_fallback_probe.py` / `cli_fallback_probe.json`（verdict PASS，A1–A4 / B1–B7 全 true）。
  - **安全口径**：SSH 只发 `display mac-address`；全程无 `save` / `save_config()`；未改进库档案；ENFORCE_MODE=off，`enforce_called=false`。

- **2026-10-29 09:12:02** **修复 `_sightings_from_names` 的端口名长短名匹配（上一条记录里同一次修复的代码侧条目）**。
  - 位置 `backend/netpulse/collect_worker.py`；同一条 bug 的**设备侧证据**与**为什么这么修**见上面 09:19:47 条目，这里只记代码事实，避免两处各写一半。
  - 单测在 `backend/tests/test_collect_wave.py::FetchTests`（2 条），用的是 `tests/fixtures/cli_mac/362-192.127.8.10.txt` 真实夹具的端口集合。
  - **为什么单独立一条**：这条 bug 的后果是「62 条在线终端被静默判成离线」，而触发条件是**长短名同时存在**——如果只在 P0-3 那条里顺带提一句，后人回查「哪次改了匹配规则」时容易漏掉。

- **2026-10-29 09:08:53** **P0-4 PASS：trunk 拒绝护栏的真机 `dry_run` 留档（111 `GE0/0/8`），并查出这道护栏自 2026-10-21 起在真实轮次里**从未生效**（`load_inputs` 丢列，已修复）。**
  - **做法**：库里 111 的 `GE0/0/8`（if=12）是 `role='downlink'` + `link_type='trunk'`；脚本**只在内存里**把该口 `PortState.role` 改成 `'user'`（不改库），`collect_targets` 返回 111 一台，`ENFORCE_MODE=dry_run`，`channel_for` 做成计数器并**一被调用就抛断言**。本轮采集正常（sightings 415、`task_runs` id=796 `ok`）：该口 3 条非白名单 MAC 全部 `reason=skipped_not_access`（`detail="link_type='trunk'"`）、`_dispatch_enforce` 未被调用、通道工厂 **0 次**、`block_records` **6→6**。
  - **★ 但第一次跑真机时失败了，而失败的原因不在设备**：`terminals {111:'failure'}`、`partial_walk: ② 私有 L2MAM … stop_reason=timeout`。按「先查探针，再查设备」排查：7 台候选的 L2MAM 全部 8 秒超时、sysDescr 也超时、ping 100% 丢包 → 根因是**本机 `work3` 隧道（POINTOPOINT, inet 10.0.0.18/32）连同策略路由把 192.127/192.128 送进了黑洞**，`ip route get` 一查就现形。用户关闭 work3 后重跑即 PASS（task_run **795 失败 / 796 成功**，两次都留在 JSON 里）。**这条要留着**：以后同一台设备集体超时时，先 `ip route get <设备IP>` 看路由，别先怀疑设备。
  - **★ 修复的 bug**：`collect_store.load_inputs` 从 `PortView` 搬 `PortState` 时**漏搬 `link_type` / `allowed_vlans`**，于是 `enforce_plan.is_access_port` 拿到的两列都是 `None`，**真 trunk 口被判成 access**。单测一直绿是因为用例直接构造 `PortState`，**测的是判定，不是数据到判定之间的那段路**。补回归用例 `test_dm.py::test_load_inputs_carries_trunk_columns_into_port_state`（默认 access / `trunk` / 只有 `allowed_vlans` 三种口分别判 True/False/False）。**同时删掉探针里一个会失效的对照**：原脚本 import 了 `enforce_service.load_open_blocks` 等一串，最终只保留离线重放 `plan_round` 所需的最小集合。
  - **离线对照（证明修复前后果）**：同一份 111 数据但**抹掉那两列**，再加一条**内存 ghost** `shutdown` 策略（不写库）→ 同一轮出现 **5 条 enqueue**（该口 2 条 queued + 1 条 `skipped_quota`）。**修复前会真的建通道下发**，不是「理论上会出错」。
  - **产物**：`test/2026-10-28-p0-plan/p0_4_trunk_guard_probe.py` / `p0_4_trunk_guard.json`（checks ①–⑦ 全 true，verdict PASS）。

- **2026-10-29 08:03:05** **修复 `load_inputs` 漏搬 `link_type` / `allowed_vlans`（trunk 护栏失效的代码侧条目）+ 回归用例**。
  - 位置 `backend/netpulse/collect_store.py:203-227`（`PortState(...)` 构造处）；单测 `backend/tests/test_dm.py::CollectPersistDmTests::test_load_inputs_carries_trunk_columns_into_port_state`。
  - **为什么要单独记**：这不是「少传两个字段」的普通疏漏——它让 §5.1 那条 **2026-10-21 新增的端口类型护栏在真实轮次里整整失效 8 天**，而期间所有单测都是绿的。**回归用例必须走 `load_inputs` 这条搬运链**，直接构造 `PortState` 测不出它。

- **2026-10-28 17:57:40** **固件白名单口径收口：文档写「8 条」、代码是 9 条 —— 顺带查出「两清单固件串完全相同」这句话已经失效（未连设备、未下发命令、未写业务库；改动只有文档 + `checks.py` 注释）。**
  - **起因**：P0-5 收口时核对 AGENTS.md 那句「共 **8 条**」，`Read` 数 `checks.py:66-76` 得 **9 条**，再用只读 SQL 分组统计坐实：**入册 9 条 / 在册 `is_active` 77 台 / 13 种固件 / 已覆盖 71 台 / 入册但库里没有 0 条**。第 9 条是 **2026-10-27 入册的 `V200R024C00SPC500`**（.27 换机后的固件，`test/2026-10-27-progress-review/` 留档），所以「8 条」是 2026-10-21 ~ 10-26 之间的旧口径，**不是写错**。覆盖台数没变（那台本来就在 71 里，只是从 `V200R022C00SPC500` 换到 `V200R024C00SPC500`）。
  - **★ 真正有价值的发现不是数字，是分叉**：`shutdown` 侧加了第 9 条，而隔离清单随 2026-10-21 退场**冻结在 8 条**，于是 V7 §5.6 第 2 条、§5.2 恢复条件 ③、`checks.py` 头部注释里那三处「与 `isolate_vlan` 的清单**固件串完全相同**」**整句作废**。这句话是要被执行的——它是「将来恢复隔离动作时白名单从哪取」的唯一落点，照它抄现在 9 条就等于**把「隔离能力已在该固件实测过」这句没有证据的话写进白名单**（`V200R024C00SPC500` 上只实测过 `shutdown`，隔离预检一次都没跑）。三处都已改成「按 `test/2026-10-21-firmware-whitelist/results.json` 的那 8 条取，别抄 9 条」。
  - **改动清单**：`AGENTS.md` 不可回退约束 ② 条（8 → 9 条 + 写清 8 是哪段区间的旧口径）；V7 **§5.6 第 2 条**白名单句（标题补「2026-10-27 再 +1 → 现 9 条」、附实测五数、并声明分叉）；V7 **§5.2 退场段**执行顺序补「→ 现 9 条，覆盖台数不变」与**恢复条件 ③**（上面那条）；V7 **§5.2 清单怎么维护**的 8 串枚举后加警示「这一份是隔离当年的 8 条，不是 `SHUTDOWN_TESTED_FIRMWARES` 现在的条数」；V7 **§5.1 附近**「已在 `SHUTDOWN_TESTED_FIRMWARES` 8 条内」改成「在白名单内（入册时 8 条，现 9 条）」——原文讲的是 2894 固件的**归属**，条数只是顺带，留着会诱导再次数。**历史叙述不动**：§15.9.2 里「目标：从 2 条扩到 8 条」、§5.2 第 1 条「退场前覆盖 8 种」是当时的事实，照 §十八 的先例保留原文。
  - **`checks.py` 只改注释，且是必须改的注释**：头部「它们与 `SHUTDOWN_TESTED_FIRMWARES` **固件串完全相同**」、「所以两个清单现在有同样的 8 条」、`BLOCK_ACTIONS` 上方「已覆盖 8 种固件（71/77 台）」——三处都与常量自身（9 条）和同文件另一段注释（「入册 9 条覆盖 71 台」）**自相矛盾**，同一段代码里两种说法并存，读者无法判断哪个是新的。已按实测统一，并写明分叉的日期与原因。
  - **★ 顺带修掉两处「制表符 + `est/`」**：`checks.py:41/43` 的路径 `test/` 前面是**制表符 + `est/`**（`t` 被 `\t` 吞了），照这行去找目录会找不到。`grep -nP "\t" backend/netpulse/*.py` 复查全仓已无残留。成因与「GBK 通道写坏名称」同类，属写入端转义，不是有人手打错。**本条初稿把带 TAB 的原文直接粘进了 CHANGELOG 自己**，`grep -nP "\t" CHANGELOG.md` 查出来才改成文字描述——**「复制粘贴坏值当证据」就是这个缺陷一直留着的原因**。
  - **验收**：`backend` 全量单测 **681 项 OK、0 skip、37.916 秒**（跑前确认无 celery worker/beat 在同库写入）。`test_enforce_draft.py:52` 那条断言**本来就写的是 9 条**（`assertEqual(set(...))` 逐个列全）——**所以这是文档落后于代码，不是代码漂移**，也是为什么改注释不需要动逻辑。本轮无 CRLF（`fix_checks_comments.py` 内建 `assert "\r\n" not in src`）。
  - **为什么这次能定案**：两个独立来源互证——**代码里数出来的集合**与**只读 SQL 按 `firmware_version` 分组的台数**，且单测里有一条把整个集合逐字钉死的断言。不需要真机，因为改的不是「能不能下发」而是「文档写的条数」。
- **2026-10-28 18:01:31** 上一条的**扫尾**：全仓再 grep 一遍「8 条 / 8 种 / 完全相同」，把漏掉的两处补上（只动文档，代码未再改）。**本条时间戳取这两处落盘文件的 `LastWriteTime`**（V7 18:00:02、`AGENTS.md` 18:01:31），不是估算。
  - `AGENTS.md` 那条警告本身写的是「别把「清单有 **8 条**」当成「全网 77 台都能阻断**」」——**警告里的数字也会过时**，已跟正文改成 9 条；它举的仍是同样那 6 台（821 / 2876 / 851 / 853 / 881 / 407），判据不变。
  - V7 **§15.9.2 末尾**「扩完之后：`shutdown` 与 `isolate_vlan` 两份清单**完全相同**（8 条）」**加时间限定并指向 §5.2 恢复条件 ③**。这与「历史叙述不动」**不冲突**：「目标从 2 条扩到 8 条」是当时的事实（保留原文），而「两份清单完全相同」是一句**会被拿去执行的取数指令**——留着它，复活隔离动作的人就会照抄 9 条。**判据是「这句话会不会被执行」，不是「它写在哪一节」。**
  - **口径复核**：前端与 V3–V6 无此数字（已 grep），V7 §十三 P0 完成度表不含条数（它只指状态框），无需改。

- **2026-10-28 17:47:11** **P0-5 文档收口完成：V7 §十五 十个小节全部挂上状态框、§十三 补 P0 完成度表，并顺带闭合 AGENTS.md 那条 `is_(True)` 待确认——闭合过程中发现它的成因是错的（未连设备、未写业务库、未改产品代码；达梦只读）。**
  - **为什么现在做这一步**：计划 §九 完成判据第 2 条要「§十五 全表每项都有状态标注」。P0-2 之前只补了 §15.2 和 A3 行，**整节其余 9 个小节读不出哪些还开着**——这不是排版问题：V7 是权威规格，状态散在正文里，下一个 Agent 会把已作废的待办当活再做一遍（本轮确实抓到四条，见下）。
  - **落点**：V7 **§15.1 / 15.2 / 15.3 / 15.4 / 15.5 / 15.6 / 15.7 / 15.8 / 15.9 / 15.10** 各插入「状态（2026-10-28 收口，P0-5）」框；**§十三** 在门槛说明后插入 P0 完成度表（两项门槛 ✅ 达成、200 台外推标 ⛔「判不了」并注明这不是没做、P0-3/P0-4 需真机授权）；`test/2026-10-28-p0-plan/` 的 `NOTES.md` 与计划 §十 同步。
  - **★ 四条「看起来还开着、其实已经不该再开」的表述，全部就地划掉并写明作废原因（不静默删结论）**：
    ① §十五 分类表「**A 类 9 项至此：4 项做完、4 项永久接受、1 项（A3）留作离线**」→ A3 已于本日 16:41:25 那条做完，改为 **5 做完 / 4 永久接受**；那张表的**分层依据本身仍有效**，所以划掉原句而不是删行。
    ② §15.4 与 §15.9「`isolate_vlan` **降级分支待实测**」→ **整条作废**。**作废原因不是「测过了」，而是「没有对象了」**：`isolate_vlan` 2026-10-21 退场后**不降级成 `shutdown`**（库里历史行按 `action_disabled` 跳过、一条命令不发），「降级」这条路本身不存在了。**留着就是给下个 Agent 派活。**
    ③ §15.9「`ifAdminStatus` 的 SNMP SET **未测**」「trunk 拒绝护栏**没有 enforce 代码可测**」→ 前者 A9 已测并判**不可用**（VACM 只配 `read-view`，非凭证问题）；后者 `enforce_plan.py:288` 的 `skipped_not_access` + 单测 + `enforce_exec.live_refusal_reason` 都在，**只剩真机 `dry_run` 一次留档**（P0-4）。
    ④ §15.3「`port access vlan` 的实际下发未单独验证」→ **整条作废**：该命令是**思科那一族的语法**，VRP 上是 `port default vlan`（§15.3 状态框第 4 条已把语法定死），而**产品路径只发 `interface X` + `shutdown` / `undo shutdown`**（`enforce_draft.py:86-89`、`block_records.py:63-67`）——既不存在也不在路径里，**没有可补的记录**。
  - **§15.5 那条「sysName 解码**待定**」按代码现状定案**：`collect_columns.py:76-92` 的 `_text()` 与 `:379-393` 已按 **`utf-8` → `gbk` → `latin-1` 兜底**依次尝试并把命中编码写进 `text_encoding`；那条乱码样本 `å\xad\x9dæ\x84\x9fè¾¹ç\x95\x8cNSG` 按 UTF-8 重解 = **`孝感边界NSG`**，成因确认是「UTF-8 字节被按 latin-1 读出」。**与 §十二 的列 7 坏值显式区分**：`lldpRemPortId` 那三条**不是编码问题**（六种候选编码 0/3 解得出，`test_lldp_columns.py:210` 钉着），只能靠形态校验——**同一件事有两种乱码、两种处理，混起来就会去改本来正确的解码链**。
  - **★ 新发现（读代码，不是实测）**：`vlan_egress` 随隔离预检退场被删，导致 **`trunk_path.py` 目前没有任何生产调用方**，`edge_verdicts` 只能由外部注入、默认 `unknown / egress_unsampled`。**这个默认值不要改成 `pass`**（默认放行等于「没采到就允许改 trunk」）。已写进 §15.8 状态框，属三期 §二十一 复活前必须解决的接线缺口。
  - **AGENTS.md 那条「待确认生产代码里有没有 `is_(True)` 的用法——若有则是潜伏缺陷」已闭合，且闭合过程推翻了自己的成因**：全仓（除 `.venv`）布尔 `is_()` **零调用点**，唯一命中是 `port_panel_service.py:224` 的 **docstring 警示语本身** → **不是潜伏缺陷，是已防住的写法约定**。但真库只读探针 `test/2026-10-28-p0-plan/dm_boolean_literal.py` 实测出**旧记录的成因是错的**：`.is_(True)` / `.is_(False)` 编译成 **`IS 1` / `IS 0`**（不是「`= true`」），达梦回 `[CODE:-2007] 语法分析出错`；`== True` / `== False` → `= 1` / `= 0` **通过**；`.is_(None)` → `IS NULL` **通过**（`collect_store.py:171/185/197` 那三处安全）。**真源是 `DMDialect.supports_native_boolean = False`**——SQLAlchemy 先把布尔字面量渲染成 `1`/`0`，再套上 `.is_()` 的 `IS`。**后果很实际**：按旧成因去补 `DMBoolean.literal_processor` 只会把 `IS 1` 变成 `IS true`，**而 `IS` 后接值这件事本身就不合法**，白改一遍。**结论对、成因错，也是错**——成因已回写 **V7 新增 §17.1.1** 与 AGENTS.md，§15.6 状态框那条引用同步改指 §17.1.1。
  - **★ 本轮自己又踩一次「先怀疑设备、后查探针」**：`dm_boolean_literal.py` 第一版把 `.is_(False)` / `== False` 写进了 `select(...)` 列表而不是 `.where(...)`，于是编译出 `SELECT switches.admission_exempt IS 0 AS anon_1`、**报错打在 `AS` 上**。**差点把这条记成「达梦连 `== False` 也不认」**——而它和布尔字面量无关，纯粹是探针写错了。**修法是自查**：先看报错落在哪一列，再对回自己拼的 SQL。**「同一个表达式在两个写法里一个过一个不过」要先怀疑两个写法是不是同一件事。**
  - **一条推理链的口径更正（环境事实）**：早先记「`connected_clients=1` 说明 celery worker/beat 未运行」——**这个依据不成立**：应用按操作建连，不保证常驻连接，**连接数单独证明不了进程状态**。17:37 用 `ps` 与 `ss` 直接复查：**API 服务在跑**（`netpulse.main` 监听 `127.0.0.1:8080`），**`ps` 里没有任何 celery worker / beat**，db0 的 `netpulse:round_seq` 仍为 `2`（beat 停跑后没再投轮）→ **周期采集未常驻**这个结论不变，但**证据换成进程表**。已同步改 V7 §十三 与 `NOTES.md`，并在那两处显式写上「别拿连接数当依据」。
  - **§十五 里仍剩一个「待定」**，本轮**不替它编数字**：§15.10.3 第 10 条的读回残表阈值——那是 §21.6.5 的**三期设计参数**，不是 PoC 状态。
  - **未闭合项（需人工授权，不是遗漏）**：P0-3 CLI 回退产品路径走通一次（候选 2825 / 822；3172 换机后的 `V200R024C00SPC500` 不在 11 种通过列表，**不可用**）、P0-4 trunk 护栏一次真机 `dry_run`；D16–D19 四条拍板（见 17:24:22 那条）。
  - **顺带记一条文档缺陷（本轮没动，先量过再登记）**：V7 §15.6 的旧库升级段有重复——
    [V7:4764](file:///opt/test/NetPulse/NetPulse%20轻量级网络准入产品设计与技术方案%20V7.md#L4764) 那段 1110 字里
    **709 字（64%）与 [V7:4756](file:///opt/test/NetPulse/NetPulse%20轻量级网络准入产品设计与技术方案%20V7.md#L4756) 逐字重合**，
    含一整段 **661 字连续重复**（`-2751 增加列时不允许同时建立引用约束` 到 `四条静态断言` 那整块）。
    两段**不是纯复制**：4764 段多出「验证脚本 `run_legacy_002_007.py` / `run_d1_legacy_alter.py` 的出处」和 `test/2026-10-12-credential-rebuild/` 不受 GBK 预扫描影响那两句。
    **属排版重复、不改变任何结论**；合并时会丢掉那两句差异，所以**本轮只登记数字、不动刀**——
    清理前必须先把两段的**差集**逐句确认归属（这是「不要为了省事静默改结论」的同一条纪律）。
  - **安全口径**：全程未连设备、未下发命令；达梦只执行只读 `SELECT … LIMIT 1`；未改任何产品代码；`backend/tests` 未跑新用例（本轮无代码改动）。

- **2026-10-28 17:24:22** **P0 文档一致性收口：把自己上一条记录里的锁成本数字按脚本口径重写，并登记 D16–D19（未连设备、未写业务库、未改产品代码）。**
  - **为什么要动已经写过的数字**：复核 `lock_tail_result.json` 时发现上一条记的「一轮 77 台合计 **0.42 秒**」
    **与脚本自己输出的数对不上**（脚本记 0.593 / 1.194 / 0.585 / 0.300）。按仓库纪律
    「自己的数与被测脚本输出的数对不上，先怀疑自己用错统计量，别急着怀疑数据」查下去，
    根因是 **`n=77` 时 nearest-rank 的 p99 就是第 77 位 = max** —— 一个离群往返就能把这个量顶高数倍，
    而我当时报的是 p99、脚本报的也是 p99，两边都不是期望成本。**这是 AGENTS.md
    「统计量与判据不可互串」那条的第 4 次实例，只不过这次踩的是自己的探针脚本。**
  - **改法**：脚本 `build_criteria()` 现在**同时按 mean / p95 / max 三种统计量各算一遍**并同时输出
    `E1_样本量坑` 说明；文档统一改成**报均值口径 + max 上界，不报 p99**。
    最后一次干净重放（17:04:12）：**每台内联往返均值 1.3ms → 一轮 77 台 0.10 秒**
    （p95 0.25 秒、max 0.30 秒；含平均 0.44 次续租 0.12 秒），占每轮固定开销 14.6–18.8 秒的
    **0.6%–1.8%**。**结论方向没变**（锁远不是瓶颈、那 42 秒仍不能归因给锁），
    变的是「这个数字该用哪个统计量」。**同日几次重放的 max 口径跨 0.3–1.2 秒，
    引用前必须先确认那不是并发进程污染。**
  - **★ 顺带抓到一条实验纪律（本条最容易重犯）**：其中有两次 `lock_tail.py` **并发跑**，
    Redis 往返出现 11.7ms 离群值、`verdict` 的 `< 1.0 秒` 判定随之翻转，**还有一次以退出码 1 结束**。
    **单实例串行跑；离群先查探针自己的运行方式，再查被测对象。**
  - **复跑与可复现性**：`lock_tail.py` 重跑 4 次，**判据结论全部一致**
    （busy 0 / 29% / 10%、续租单遍 ≤ 0.037 秒、安全性质 8 条全过、MAC 段最长持锁 29.47 秒、
    E5 纯计算三项中位数 15.26 / 12.18 / 3.36 秒逐字复现），**只有毫秒级往返抖动不同**。
    db9 每次开跑前断言为空、结束自行清理；db0 的 `netpulse:round_seq` 四次核对均为 `2`。
  - **Redis 状态复核（17:10 左右，用户拉起的实例仍在跑）**：7.4.11 / 原生 Linux / 无配置文件 /
    `maxmemory=0` + `noeviction` / `evicted_keys=0`。**`connected_clients=1`（只有探针）
    → celery worker/beat 仍未运行**，周期采集没常驻；属投产运营项（D14），**不阻塞 P0 门槛**。
    `noeviction` 且 `evicted_keys=0` 是「锁键凭空消失」在本机不成立的直接依据，
    也是 §2.4 那条「锁必须两层」在**本环境**只剩跨进程一层原因的原因。
  - **登记 D16–D19**（写在 `test/2026-10-28-p0-plan/NetPulse P0 收尾实施计划 2026-10-28.md` §10.5，沿用 10-28 进度评估 §八 的编号，不新造体系）：
    **D16** `LOCK_TTL_SEC` 300 是否下调 → 建议**维持**（前提消失但收益小，下调反而把环境事实写进常量）；
    **D17** §2.4「等待」vs 实现「立即 busy、下轮重判」取哪一边 → 建议**承认现状改文档**
    （真实语义是**最坏晚一个周期 `P`=90 秒**，补等待会把下发挂起、占用 enforce 线程）；
    **D18** 旁路列段（`collect_side_blobs` 签名里**没有 lock 参数**）是否补 per-host 锁 → 建议**要补**，
    先量化（它是 `T_round` 大头，双副本重叠 busy 29% 就是缺口形态）；
    **D19** 派发顺序改 LPT 是否立项 + 真机 A/B → 建议**立项**（约 12 秒、几乎零成本，排序键已在库里），
    但**先 A/B 再动 `P`**。
  - **同步的两份 test/ 文档**：计划正文新增 **§十 执行结果**（逐项状态、P0-2 四组量、P0-1 两界、
    交叉发现、D16–D19、§九 完成判据逐条对账、复跑方式），并把两处已被实测推翻的计划口径就地划掉标注
    （P0-2 的「前置：6379 无监听」已解除；P0-2 的 `p99(锁等待)+max(持锁) ≤ 60` 判据恒真、携带零信息）；
    `NOTES.md` 从「**结论：无。计划未执行。是否已回写 V7：否**」改写为已执行三项 + 六条结论 +
    实验环境口径（Redis 版本、db9 隔离、时钟差 ≤ 0.0015 秒、输入是库里真实 `per_switch_sec`、
    未连设备）+ 五条自踩口径的留档。**这是 AGENTS.md「test/ 的结论必须回写」这条的收口动作**——
    留档说「未执行」而实际已执行，等于把证据变成不可信的历史。


- **2026-10-28 16:41:25** **P0-2 与 P0-1 执行完毕：per-host 锁实测 + 200 台外推，两处规格事实被更正（未连设备、未写业务库、未改产品代码）。** 产物 `test/2026-10-28-p0-plan/{lock_tail.py, lock_tail_result.json, scale_extrapolate.py, scale_extrapolate_result.json}`；回写 V7 §2.4、§2.5.3、§15.2 第 2/3 项、§十五 A3 行、对外口径那条。
  - **★ 最要紧的一条是发现「规格与实现不一致」，不是测出一个数**。§2.4 正文写「阻断到达时若锁被占用，则**等待到持有者释放**」，对外口径又写「要等锁，最坏一次 `COLLECT_TIMEOUT_SEC`」；实现里**没有任何等待**——`RedisHostLock.try_acquire()` 就是一次 `SET NX`，拿不到立即 False，读侧 `FetchNotReady("per-host lock busy")` 放弃这台（`collect_worker.py:388`），写侧记 `skipped`/`host_lock_busy` 本轮不下发（`:924-936`），`host_lock.py` 全文无等待辅助。**照 §15.2 第 3 项的字面「测锁等待尾延迟」，只能测出一个我自己造的阻塞路径，再把它的数字回填 V7**——这正是 AGENTS.md「先查探针」那一族的错。所以本项改成测四个真实存在的量，并把分歧登记为拍板项（承认现状 / 补 `wait_for_acquire`，两条都动运维语义：真实语义是「下一轮重判，最坏晚一个周期 `P`=90 秒」，**不是「等 60 秒」**）。
  - **实测的锁成本：一台一次内联往返（`acquire + release`）均值 1.3 毫秒，一轮 77 台合计 0.10 秒**（p95 0.25 秒、max 上界 0.30 秒；含平均 0.44 次续租 0.12 秒），占每轮固定开销 14.6–18.8 秒的 **0.6%–1.8%**。由此**推翻一条既有归因**：「memory 锁轮次中位 62.65 秒 vs redis 锁 104.85 秒」那 42 秒**不能归因给锁**——最坏上界也没到 1.2 秒，且 10-26 08:31 的 redis 轮只要 63–64 秒、与 memory 批同量级。差异属时段/设备状态。
  - **★ 另一条推翻：W2-5 记的「每轮固定开销 14.6–18.8 秒 = 结算、落库、事务提交与 barrier 等待」，大头记错了对象。** E2 重放（**只有 sleep 和本地锁，没有任何 DB / SNMP**）实测单副本 mac 段墙钟 32.78 秒 vs `ΣT/W` 21.94 秒，差 10.8 秒纯粹是**派发负载不均**（list scheduling 尾巴：最后一台慢设备决定整轮墙钟）。E5 用纯计算在 memory 批 29 轮上重算：`墙钟 − ΣT/W = 不均 15.26s + 真固定开销 3.36s = 18.62s`，**正好落在 W2-5 的区间里**。**后果是杠杆排序变了**：拆事务（W2-3）只值 **3.36 秒**而不是 16 秒；**把派发顺序从按 `switches.id` 改成按该台历史耗时降序（LPT）值约 12.2 秒且几乎免费**（历史耗时已在 `task_runs.message.per_switch_sec` 里）。据此 77 台 @W=19 的墙钟 ≈ **50.2 秒 → `P=60` 重新变成候选**。**W2-5 的「加 `W` 不救墙钟」不受影响**（LPT 改的是同一 `W` 内部的顺序，两个动作别混）。**未经真机 A/B 复测前不改 `P`**，模拟器可信度只到「mac 段预测 31.50 vs 重放 32.78，误差 +4%」。
  - **★ per-host 锁的覆盖范围只到 MAC 段**（读代码确认，此前 V7 未写明）：`fetch_switch` 在 `_walk_mac` 前 acquire、finally release（`:388/:422`），而旁路列整段 `collect_side_blobs`（`:1148`）**签名里没有 `lock` 参数**。§2.4 的立论是「两副本各采一遍会把设备侧打慢」，而降频之后旁路列恰是 `T_round` 的大头（redis 批 14 轮实测 `mac` 中位 4.4s、`T_round` 中位 10.2s）——**保护没盖住大头**。是否补锁列拍板项，本轮不改代码。**连带一条口径更正**：`COLLECT_TIMEOUT_SEC` 分段各包一次（`:374` mac、`:463` side），所以 `T_round` 最大 63.03 秒 > 60 **不是超时被击穿**；锁真实覆盖的 mac 段最大 29.47 秒 < 60，**判据按 MAC 段读**。
  - **锁的安全性质 8 条全过**，其中「错 owner 的 release/renew 被 Lua 挡下且不延长租约」这一条**第一版测不到**：`RedisHostLock.release()` 先查本地 `_owners`，实例没拿过时**根本不发 EVAL**，于是测到的只是本地 bookkeeping。改成白盒注入一个假 owner（模拟真实场景「锁已被接管、我手上还留着旧标识」）才真正走到 `_RELEASE_LUA` / `_RENEW_LUA` 的比对分支。**「测过了」和「测到了同一段代码」不是一回事。**
  - **续租节拍比原设想有利**：`Renewer._loop` 串行扫的是**在飞的台数 = `W`**，不是台数 `N`，单遍最大 0.05 秒 ≪ 10 秒、失败 0 次 → **这条节拍与网络规模无关**，200 台也顶不动。
  - **争抢漏采率**（三种形态，重放真实 `per_switch_sec`）：单副本 busy **0**（对照组干净）；两副本整轮重叠 **29%**、每副本各漏采 22–23 台——**这一形态本应由全局轮次锁挡住，per-host 是第二道**；采集轮进行中下发抢 20 台 → 下发侧 **10%**、采集侧 0（下发只短暂持锁）。10% 是投产后会真实看到的 `host_lock_busy`。
  - **`LOCK_TTL_SEC=300` 的前提消失了**：300 的唯一理由是 2026-10-26 实测 Docker/WSL2 Redis 时钟跳变 116.7 秒；2026-10-28 在原生 Linux + Redis 7.4.11 重测**时钟差 ≤ 0.001 秒**、6 次采样极差 0.0006 秒、`evicted_keys=0`。按判据只需 > 75 秒。**300 属过度保守但无害**（代价：持锁进程崩溃后该台最长 5 分钟采不到），**列 D16 拍板**，本轮不改值；但把「116.7 秒跳变」标注为 Windows 时代的环境事实，否则后人会继续以为 300 是硬要求。
  - **P0-1 的结论保持「判不了」**：复现闸先行（run 530–549 标定 60.45s vs 实测 62.36s，误差 3.1% ≤ 10% 才允许外推），200 台乐观界 43.7–77.7 秒 / 保守界 130.7–144.4 秒，**差全在 `C ∝ N` 这一条只有单一规模样本、无法验证的假设上**。第 7 节把 P0-2 的拆解交叉引回去：fixed 换成 3.36 秒后两个界各下移约 13 秒，但**保守界仍由标度卡着，不是由 fixed 卡着**。
  - **两处我自己先写错、后改对的口径，留档以免重犯**：① 第一版按 `mac + side` 重放持锁时长，把锁的覆盖范围测大了（真实只包 mac 段）；② 第一版把「按耗时**升序**派发」当现状基线，而升序是 list scheduling 的**最差**排列，导致残差算出 **−7.38 秒**（比实测墙钟还大）——改成 200 次蒙特卡洛取随机顺序中位才对上。**「现状」不能用最坏排列来代表，否则改进量会被高估。**
  - **环境与安全**：Redis 7.4.11 由用户拉起；实验全程用**独立 db9**（开跑前断言为空、结束只删自己建的键），db0 的 `netpulse:round_seq` 是生产进程在用的键，**前后核对仍为 `2`**。达梦只读。不连设备、不下发命令、不改产品代码。**遗留**：周期采集（celery worker/beat）仍未运行，不阻塞 P0，属投产运营项。



- **2026-10-28 16:33:01** **端口面板「四台空白」定位为「新前端 + 旧后端」的契约错位；补渲染前契约自检，把空白换成显式报错（V7 §25.10，D11）**（现场报 10.51.6.62 / 192.127.8.2 / 192.127.8.10 / 192.127.8.26 打开面板是空白的）。
  - **不是数据缺口**：只读查库四台全为 `vendor=huawei` + `is_active=1`，`switch_ports` 有 **55 / 52 / 101 / 58 行**，直接调 `build_port_panel` 也拿到完整布局（52~97 格 + 3~4 个逻辑口）。**数据一份不缺**，所以问题在渲染侧。
  - **真因**：静态文件改了立刻生效，Python 进程要重启才换代码。生产 :8080 的进程起于 **14:04:39**，而 §25.9 的聚合改动在 **14:19** 之后落地，于是浏览器跑**新模板**、接口回**旧契约**（`logical[]` 无 `members` 键、顶层无 `config_backup_at`）；模板里 `v-else-if="!item.members.length"` 读 `undefined.length` 抛 `TypeError: Cannot read properties of undefined (reading 'length')`，Vue 把**整个组件**渲染成 `<!---->`——标题正常、正文全空、**界面上没有任何报错**（控制台有，运维看不到）。
  - **受影响是六台不是四台**：判据是「有没有 `Eth-Trunk` 逻辑口」，全库扫为 **406 / 818 / 819 / 2894 / 2895 / 3173**。现场报的 `192.127.8.10`（id 362）**不在其中**，实测在 :8080 上正常画出 52 格（弹层与折叠区都是），属误报。空白与「是不是路由器/安全设备/服务器区」**无关**——这条差异本身是定位线索。
  - **为什么补自检而不只写「重启一下」**：版本错位是本仓库已经第二次遇到的常态运维状态（生产进程跑旧代码），而它的表现是**「这台交换机没有端口」——一个看起来合理的假结论**。`frontend/static/app.js` 新增 `portPanelContractIssue(panel)`，只查模板真会读、读不到会出错或给假结论的三项：`bays[].groups`、有聚合口时的 `logical[].members`、有聚合口时的 `config_backup_at`（缺它会把「后端没告诉它」显示成「这台没有可用的配置备份」）；命中则 `#pp-body` 渲染一条 `el-alert` **整块不画**，文案点名缺哪些字段并指向「重启服务后刷新」。**没有聚合口的台缺 `config_backup_at` 不报**——那样会把一张本来正常的面板藏掉，比空白更糟。
  - **验证**：新增 `test/2026-10-28-port-viz-eval/pp_contract_check.js`（不启浏览器：沙箱内 `Vue.compile` 模板 + 真接口对照）——模板编译通过；5 个合成用例（字段齐全 / 缺 `members` / 缺 `config_backup_at` / 无聚合口两键都缺 / 舱没有 `groups`）判据逐一符合；**:8080 旧后端**六台全部报出 `config_backup_at、logical[].members`，**:8090 新后端**六台全部空串，362 / 3172 两边都不误报。浏览器实点：:8080 的 3173、818 现为红色报错条（正文不再空白），:8080 的 362 仍正常 52 格，:8090 的 3173 为 52 格 + 3 个聚合块 + 7 成员标签 + 7 个 `T1` 角标。后端全量 **681 全绿**（未改后端代码）。
  - **待人工执行**：`sudo scripts/netpulse_manager.sh` → 选项 3 重启生产 :8080，再 Ctrl+F5 刷新——重启后六台恢复显示，这条报错分支退回成只在真错位时出现的兜底。

- **2026-10-28 15:42:08** **新增 P0 收尾实施计划 `test/2026-10-28-p0-plan/`（纯计划，未执行；未连设备、未写库、未改代码）。** 对账 V7 §十三 的 P0 验证阶段，把门槛项 §15.1 / §15.2 的缺口收敛为 4 项真缺口 + 1 项文档收口。
  - **为什么要写**：10-28 评估记 P0「约 90%，仍缺 CLI 回退真机样本、§15.2 尾延迟」，但**这两个说法的颗粒度不够**——CLI 缺的是「产品路径」不是模板（模板已 11 种固件通过、全网 `source=cli` 计数为 0），§15.2 缺的是「规模外推」与「Redis 锁尾延迟」两项，而非整项未做。
  - **最重要的一条判断：§15.2 第 2 项不许重做。** W2-5（2026-10-22）已用**真机 77 台 × 20 轮 + W 扫描 19/13/8** 做完当前规模的调度验证（墙钟 62–69 秒、固定开销 14.6–18.8 秒、`P` 取 90 / `W` 维持 19），结论已回写 §2.5。仍缺的是 **§十四 规划的 200 台 / 5000 端口外推**——把 77 台的结论当 200 台的答案，与「不得按 FDB 行数外推采集耗时」是同一类错。
  - **A3 的脚手架其实已在仓库里**：`capacity.schedule_gap` / `within_period` 就是 `S = ΣT/W ≤ P` 的判据，`load_inject.classify_durations` / `host_lock_wait` 是超时与锁等待的现成实现（此前只被 `test_offline_rest.py` 用）。所以 P0-1 是「喂真实分布 + 加固定开销 + 复现 77 台后才外推」，不是从零写仿真。
  - **P0-2 是唯一还需要新环境的项**：`backend/tests/test_host_lock.py` 全文无锁等待/尾延迟用例，且 W2-5 用 `memory` 锁明确排除了 Redis。**Redis 当前不可用**（6379 无监听、本机无 `redis-server`、无 docker 权限），已列为待拍板第 1 条与关键路径瓶颈。§2.4 那句「最坏一次 `COLLECT_TIMEOUT_SEC`」目前是**推算**，本项把它改成实测。**〔2026-10-28 17:47 标注：这条环境事实已被同日 16:41:25 那条取代——用户拉起原生 `redis-server` 7.4.11，P0-2 已执行完毕。留原文不删是为了记「当时确实卡在环境上」，不要让后人以为 Redis 至今不可用。〕**
  - **P0-3 的固件前置被漏过，已写进计划表**：3172 换机后是 `V200R024C00SPC500`，**不在** 10-15 的 11 种通过列表里，按 §4.3 它现在不得走 CLI 回退；可用的是 2825（`V200R022C00SPC500`）与 822（`V100R006C05`）。
  - **P0-4 把 §15.4 的两个 ❌ 收口**：`isolate_vlan` 半项按 2026-10-21 退场**关闭**（不是待测）；trunk 拒绝护栏已有 `enforce_plan.py:288` 的 `skipped_not_access` + 单测，只补一条真机 `dry_run` 证据。
  - **顺带记一条环境事实**：`backend/.venv` 缺 `vsdx`，复跑全量是 **681 项 / 7 skip**，与 15:02:35 那条例子的「681 全过 0 skip」**不是同一环境**（后者在生产进程自己的 venv 里补了包）。计划把「补 `vsdx`、让基线只有一份口径」并入 P0-0。
- **2026-10-28 15:02:35** **补齐 Linux 离线轮子集：`vendor/wheels-linux` 原来装不出 `vsdx`（拓扑导出在 Linux 上装不上）**。
  - **为什么**：`vendor/wheels`（Windows）里有 `vsdx-0.6.1` 与三个传递依赖，但 `vendor/wheels-linux` 只按 `requirements.txt` 的直接依赖抓了轮子，**漏了拓扑导出的四个**。其中 `MarkupSafe` 是**平台轮子**——`vendor/wheels` 里只有 `cp314-win_amd64`，Linux 上 `--find-links=../vendor/wheels-linux` 离线装会直接断在 `vsdx`；`requirements.txt` 原注释却写着「传递依赖已在 ../vendor/wheels」，对 Linux 是错的。
  - **改法**：补 `vsdx-0.6.1`（py3-none-any）、`jinja2-3.1.6`（py3-none-any）、`deprecation-2.1.0`（py2.py3-none-any）、`markupsafe-3.0.4`（**cp311-manylinux**）到 `vendor/wheels-linux`（46 → **54** 个轮子）。`requirements.txt` 注释改写为「两份目录都有」，并写明 `MarkupSafe` 两边不能互相顶替。
  - **顺带把开发虚拟环境补齐**（原来 `backend/.venv` 里没有 `vsdx` / `Jinja2` / `MarkupSafe` / `deprecation`）：此前全量测试的 **7 个 skip** 正是拓扑导出那几项，用 `skipTest("no vsdx")` 静默跳过——**跳过不等于通过**，`vsdx` 是 `requirements.txt` 的直接依赖，环境本该有它。补齐后全量 **681 项全过、0 skip**（`Ran 681 tests … OK`，此前是 `OK (skipped=7)`）。
  - **验证**：离线可解析性用 `pip install --no-index --find-links=../vendor/wheels-linux --dry-run --ignore-installed --report` 跑过一遍，**54 个发行版全部来自本地文件**（0 个外部源）。生产 :8080 进程持有的 venv 里只新增了这四个包，未动任何既有版本。
- **2026-10-28 14:19:32** **端口面板补上聚合口：物理口挂 `T1` 角标、逻辑口列出成员与 trunk VLAN（数据读自配置备份）**（现场反馈：241.253（2894）上 `Eth-Trunk1` 只有一个胶囊，既看不出谁是它的成员，也没有 trunk VLAN；`XGE0/0/3` / `XGE0/0/4` 上也看不出它们是聚合成员）。
  - **为什么原来是空的**：`switch_ports` **没有「成员属于哪个聚合口」这一列**——采集只写 `ifIndex` / `ifName`，`apply_link_fields` 只回写 `link_type` / `access_vlan` / `allowed_vlans`。成员关系只存在于设备配置原文（成员口的接口视图里一行 `eth-trunk N`）。而 16 个聚合口行的链路列全是 `NULL`，原因是**时序**：现存 77 份配置备份是 2026-10-19 应用的那一批，那时聚合口还不是 `switch_ports` 的行（2026-10-26 W3-4 才入表），`apply_link_fields` 无处可写。**不是设备没配，是那一轮没有行可写。**
  - **改法（只读，不加列、不迁移、不连设备）**：`backend/netpulse/cli_feedback.py` 的 `parse_port_config` 新增 `aggregate: int | None`（认 `^\s*eth-trunk\s+(\d+)\s*$`，`undo` 行与 `port trunk` 一族都不会误命中，故不进 `extras`）；`port_panel_service` 新增 `_config_facts()`，取该台**最新一份** `config_backups`（`order by id desc`），从成员块攒 `members`、从 `Eth-TrunkN` 块取 `link_type` / `access_vlan` / `allowed_vlans`，并给出成员口 `port_ifindex → 聚合口名` 的映射。块名与端口行按 `running_config.name_keys()` 对齐（`GE` / `GigabitEthernet` 两种写法），**`port_name` 一个字都不改**（§5.6 名字纪律）。
  - **三条口径（都是「少说一句假话」）**：① **库里有值就整组用库里的三列，备份只在 `link_type IS NULL` 时整组补**——不逐字段各取一边，否则会拼出「access」配着备份里 trunk 放行列表这种设备上不存在的状态；② **`members` 是三态**：`null` = 读不到（没备份 / 备份里没这个聚合口的块）、`[]` = 配置里确实没有成员、数组 = 成员清单，成员里 `port_ifindex=null` 表示「配置里有、端口表里没有」；③ **`config_backup_at` 随面板返回**，界面写「读自 N 天前」并把精确 UTC 时间放 `title`——一份九天前的备份和此刻的设备是两件事。
  - **契约**：物理格增 `aggregate`（`{name, badge}` 或 `null`）；逻辑口由 9 键变 14 键，增 `link_type` / `vlan` / `vlan_known` / `allowed_vlans` / `members`；顶层增 `config_backup_at`。**§25.8 第 1 条「`logical[]` 不发 `members`」由本次取代**——那时它是恒空的空列，现在它有了推导来源，再不发就是把事实藏起来；`native_vlan` / `voice_vlan` / `poe_enabled` **仍然不发**（依旧无来源）。
  - **视觉上只用第四个通道**：`T1` 角标（取聚合口名尾号，认不出编号给「聚合」二字，不猜）画在格子右上角，**不占填充色（状态）、不占顶部色条（角色）、不占红描边（阻断）**。逻辑口区把聚合口从胶囊里拆出来，一个聚合口一块 `.pp-agg`：标题行是聚合口自己（可点开详情）+ `trunk 放行 …`，下面是只读的成员小标签（带 `down` / `up` / `不在端口表` / `未采集`）。成员口的详情区把 VLAN 行换成「聚合 Eth-Trunk1 的成员（VLAN 由聚合口决定）」——**成员口上写「VLAN 未采到」会把人引到错误方向**（那口本来就没有自己的 VLAN）。
  - **验证**：真库 2894 全链路对上——`Eth-Trunk1` 读回 `trunk 放行 10 177 to 180 182 241 251`、成员 `XGE0/0/3`(down) / `XGE0/0/4`(up)、`config_backup_at=2026-10-19T02:28:27Z`（9 天前），全库 34 个成员口都在 `switch_ports` 里、16 个聚合口块都找得到行；818 的 access 模式聚合口（VLAN 102/101）与 406 的无成员 `Eth-Trunk0`（`members=[]`）也逐个看过。后端全量 **681 全绿**（671 + 10：`test_port_panel.py` 新增 `AggregateTests` 9 项、`test_cli_feedback.py` 新增 1 项；契约键集合那条是就地改写，不增计数）；模板 `Vue.compile` 0 错误；临时实例 :8090 浏览器实点弹层与端口角色页折叠区（`T1` 角标、聚合块、成员标签、备份来源提示、成员详情四件都对）。用完即停，**8080 生产实例未动**。
- **2026-10-28 14:01:32** **端口面板改为「舱内按端口家族分组」，契约 `bays[].cells[]` → `bays[].groups[].cells[]`**（现场反馈：241.12 上 `GE0/0/1` 后面紧跟 `XGE0/0/1`，混在一起看不出哪块是哪块）。
  - **为什么**：面板原来按「名字里的序号」在一个舱内线性排。24 个 `GigabitEthernet0/0/1..24` + 4 个 `XGigabitEthernet0/0/1..4` 都在 `unit 0 / slot 0`，序号从 1 开始各来一遍，于是排成 `GE1, XGE1, GE2, XGE2…`——**两格都叫「1 号」，人只能读前缀分辨**，二十几格就眼花。行业惯例（交换机前面板、`display interface brief`）都是同族连续排列。
  - **改法**：`port_panel_service` 新增 `family_of()`，家族键**直接复用 `media_of()`**（`fe/ge/multige/10ge/xge/40ge/100ge/mgmt`），**不另建第二张前缀表**——分组与介质推断必须是同一个口径，否则一台带新前缀的设备会出现「按 GE 画、按万兆分组」这种自相矛盾。组序：**低速在前、高速在后、管理口（`MEth`）单列最后**；`10GE` 与 `XGE` 同为 10G 给同一 rank，再用家族键定次序（`10ge` 在前）。认不出介质的落 `other`（标签「其他」）排最后，**不按名字猜速率**。组内仍按「序号 + ifIndex」排。`stats` 改为从摊平的格子算一次，避免按组、按舱两套循环各算一遍而漏掉一族。
  - **契约**：`bays[]{unit, slot, label, groups[]{family, label, cells[]}}`。**舱不再带一份 `cells`**——同一批格子只出现一次，不做「扁平数组 + 分组索引」的双份表示（当前只有一个消费方，留兼容字段等于留两套真相）。`bays[]` 与分组的键集合在单测里逐个比对。
  - **前端**：`#pp-body` 改成组内一网格，组标签 `.pp-group-head` 常显（单组时省掉口数，避免与舱标题的「N 口」重复）；`bayCount()` 取代原来的 `bay.cells.length`。样式 `.pp-group + .pp-group` 留 10px，比格间距 4px 明显一级。
  - **验证**：真库逐台核对——320（241.12）`GE 24 / XGE 4`、407 `GE 24 / 10GE 4`、406 与 819 `XGE 48 / 40GE 6 / MEth 管理口 1`、851/853/881 `GE 28 / MEth 1`、3172 `GE 48 / XGE 4 / MEth 1`、818 五舱各一族（`Eth` / `XGE` / `GE` / `GE` / `MultiGE`）；后端全量 **671 全绿**（666 + 5 项分组用例）；临时实例 :8090 浏览器实点，弹层与端口角色页折叠区都是 `GE 24 口` 一整块 + `XGE 4 口` 一整块。用完即停，**8080 生产实例未动**。
  - **顺带修的是校验脚本自身的错**：模板编译桩里 `getAttribute` 用了箭头函数读 `this._html`（`this` 不是元素），属性值一律解成 `null`，于是含 `&&` 的 `:class` 被误报成「编译失败」。改用闭包变量后 `Vue.compile` **0 错误**——**这是探针的错，不是模板的错**（AGENTS.md「先查探针」第 N 次）。
- **2026-10-28 11:40:08** **交换机端口面板落地（V7 §二十五 实现完成）**：后端布局契约 + 路由 + 前端图标列 + 面板组件（两个容器）+ 31 项单测。**只读**：不新增设备轮询、不写库、不改库结构、不下发配置。
  - **新增 `backend/netpulse/port_panel_service.py`**：`build_port_panel(session, switch_id, *, now, period_sec)`。**类型判断直接调 `collect_columns.port_kind()`**（§25.2 约束 1），只做它没做的事——把物理口名拆成 `(unit, slot, 序号)` 并按舱分组。解析用**通用尾段正则**（`_TAIL` / `_TAIL_SINGLE`）而不是前缀白名单：`10GE` / `40GE` 这类**数字开头**的前缀按白名单写就会漏，而漏了就是一台画成空白。`XGigabitEthernet` 必须排在 `GigabitEthernet` 前面做短名替换。**解析不出来的物理口不丢**，落到 `(0,0)` 舱末尾——丢掉等于静默少一个口。
  - **新增路由 `GET /api/v1/switches/{switch_id}/port-panel`**：`Session` + `_session_user` 会话鉴权（不进 §8.3 对外清单），`period_sec` 与 `/collect/freshness` 取同一个 `configured_period(replicas)`——否则同一条横幅与面板的 `stale` 会说两种话。`now=clock()` 走注入时钟，单测可固定时间。
  - **契约按 §25.5 落地，一处减法**：`logical[]` **不发 `members`**。聚合口成员列全库从未采集（`Eth-Trunk` 16 行没有一行有成员数据），发一个恒为 `[]` 的字段等于「这台没有成员」——与 `native_vlan`/`voice_vlan`/`poe_enabled` 是同一条空列陷阱（§25.2）。`bays[].cells[]` 15 个键、`logical[]` 9 个键，单测逐个比对**键集合**，多发一个或少发一个都会红。
  - **一处加法：`list_switches` 带 `port_count`**（一条 `group_by` 聚合，不是 N+1）。列表按钮要按端口数为 0 置灰并给空态（§25.5），没有这个字段前端只能先点开再发现是空的。
  - **前端：一个组件、两个容器（评估 P-2 / 设计决定 D9 同批做完）**。渲染体放 `<script type="text/x-template" id="pp-body">`（**在 `#app` 外面**，不进根模板），用 `app.component("port-panel-body", …{template:"#pp-body"})` 注册；台账弹层与端口角色页折叠区都写 `<port-panel-body :panel :loading :error>`。**没有两份标记**——结构校验里 `pp-grid`/`pp-legend`/`pp-detail-rows` 各只出现 1 次，两处容器数 = 2。选中态归组件，两个容器各选各的；换台时 `watch panel` 清旧选中。为此把 `roleNames`/`roleText`/`ageText` 与 6 个面板纯函数从 `setup()` 闭包提到模块作用域，`setup` 仍照旧导出（模板继续可用）。
  - **端口角色页的入口是按钮不是整页替换**：原表格带勾选与角色写入，把表格换成面板会把编辑能力藏起来。面板折叠在「端口」表格上方，`loadPorts()` 在面板展开时顺带刷新面板——角色一改，色条要跟着变，否则会出现「表里已标上联、图上还是未知」。
  - **文案修正（浏览器实测发现）**：详情区 `<b>VLAN</b>` 后面拼的是 `portPanelVlan()` 的返回值，原先返回 `"VLAN 未采到"`，渲染成 **「VLANVLAN 未采到」**。改为只返回值（`未采到` / `access 300` / `trunk 放行 …`），`title` 行显式加 `"VLAN "` 前缀。**这类重复只有真渲染才看得见，单测盯契约盯不出来。**
  - **验证**：
    - 后端全量 **666 全绿**（635 基线 + **31** 新增，`test_port_panel.py`：名称解析 9 例、28 口常规台、101 口 5 舱异形、逻辑口、真值性（未采集为 null / `vlan_known` / `allowed_vlans` / 未释放阻断 / 键集合）、新鲜度 5 例、404）。
    - **真库路由冒烟**：818 → 5 舱 / 物理 97 / 逻辑 4 / **28 448 B**（评估预估上限 50 KB）、822 → 2 979 B、406 → 55+4、3172 → 53 口，不存在 id → `404 switch`。
    - **真机渲染验证（临时实例，未碰生产进程）**：用 `.runtime/master.key` 签一个 `admin` 会话，在 **:8090** 起第二实例（**只读**，`SNMP_COLLECT_ENABLED` 默认关），浏览器实打实点开：818 弹层 **97 格 / 4 胶囊 / 5 个舱**、`title` 多行（含全名 `XGigabitEthernet1/0/0`、角色中文、VLAN）、`up` 绿底 / `down` 灰底、角色顶部色条（管理口橙、可信紫）、点格子出详情与复制用全名、陈旧横幅与图例齐全；端口角色页选 818 后展开是**同一份渲染**（97 格 / 5 舱）。用完即停，**8080 上的生产实例（root，PID 55595，旧代码）没动过**。
    - 前端纯函数用真数据跑 **213 个端口 × 5 台**（字段集合、状态类唯一、角色类、阻断描边、未采集不回落 up、`title` 无 `undefined`）+ 4 个合成用例（阻断 / shutdown / 未采集 / 级联），0 失败。
    - 模板：根模板与面板模板 **`Vue.compile` 各 0 错误**（此前那次「编译失败」是 Node 里没有 `document`，`decodeEntities` 走 `document.createElement` → 补桩后 0 错误）。
    - 页面结构 `check_page_structure.js` **16/16**、白名单 `test_whitelist_list.js` **38/38**、分页 `test_switch_paging.js` **10/10**。
  - **顺带修的测试脚手架**：`test_whitelist_list.js` 里 `D:/test/NetPulse/...` 硬编码（Linux 迁移漏改，与 `check_page_structure.js` 同款）改为 `__dirname` 相对；两个脚本的 `createApp` 桩补 `component()`（组件注册是新调用链，桩不支持就整脚本崩）。
  - **未做/待人工**：§25.7 的 P-3（导出面板图）本期不做（布局已是数据契约）。**8080 上的生产进程要先重启**（`scripts/netpulse_manager.sh`，需 sudo，因为该进程是 root 起的）才会加载新代码——我在 8090 验证的是同一份代码，不是生产进程。
- **2026-10-28 11:14:22** **复核端口面板评估：库恢复后全量重查，更正 1 处数据、收口 5 处设计约束**（只读查库，未改代码、未连设备、未改库结构）。
  - **为什么**：10:24 的评估未复核库内数字，它自己列的九类前缀相加 **2479 ≠ 总数 2485**（差 6 行）；并且提议新建 `port_panel_service` 却没查仓库**已有**的端口名判据，存在两套口径漂移的风险。
  - **数据更正（唯一一处）**：`40GE` 原记 **6** 行，实为 **12** 行（`10GE` 4 不变），九类相加 → **2485** 闭合。其余全部复现一致：2485 端口 / 77 台、每台分布（28×57 / 52×7 / 29×3 / 18×2 / 9·30·37·53·55·58·59·101）、`link_type` 62.3% / `access_vlan` 55.0% / `description` 14.8% / `allowed_vlans` 7.1%（177 行）、`native_vlan`·`voice_vlan` 0、`poe_enabled=1` 0 条、`role` 分布（user 2040 / trusted 261 / downlink 83 / uplink 73 / unknown 20 / management 8）、`Eth-Trunk` 16 行 / 6 台、`MEth` 7 行 / 7 台、818 五舱 101 口、未释放阻断 0。
  - **约束 1：类型判断复用 `port_kind()`，不自建前缀表。** `collect_columns.port_kind()` 返回 `port`/`aggregate`/`svi`/`skip`，与采集建行同一判据（实测 `port` 2469 / `aggregate` 16 / `skip` 0），其正则还认当前库未出现但采集支持的 `XGE`/`100GE`/`Bridge-Aggregation`/`Ip-Trunk`/`Vbdif`。自建表会让「采集认为它是物理口、面板认为不是」，将来一台带 `Bridge-Aggregation` 的设备接进来就画错。**这是本仓库第 9 次同类教训（仓库里已有对的写法，没先去看）**，与 AGENTS「探针报的数字先查探针」同源。
  - **约束 2：`MEth` 是物理管理口，不是逻辑口。** 实测 7 行 `role` 全为 `management`、`oper` 全为 `down`，`port_kind()` 判 `port`。按物理格画；塞进「逻辑口」清单会把「管理口 down」这条信息藏起来。逻辑口只剩 `Eth-Trunk` 16 行。
  - **约束 3：契约补齐四个字段**——`kind`（取自 `port_kind`）、`blocked`（`block_records` 未释放，对应 D1 红色描边）、`allowed_vlans`（trunk 放行列表，不能与 `access_vlan` 压成一个 `vlan`）、`neighbors[]`（`list_ports` 返回的就是列表，压成单值会静默丢邻居）。
  - **约束 4：`admin`/`oper` 未采集时为 `null`。** 当前快照 100% 非空只是「这轮都采过了」，`list_ports` 显式处理 `last_poll_time=None`，代码注释写明建行可能先于采集、此时两列取默认值（`up`/`down`）。**判据只能是 `last_poll_time IS NULL`，不新增 `stats.not_polled` 之外的猜测逻辑**。
  - **约束 5：`short` 只用于展示。** 不参与下发/比对/快照——短名与全名取决于设备配置原文（2815 要全名、407 要短名，方向相反，§5.6），归一化会改坏设备上的名字。已是短名的（`GE`/`40GE`/`10GE`）与带 `-` 的（`Eth-Trunk1`）原样返回。
  - **文档同步**：方案 §三「三个」→「五个」（表里本就 5 行）、§4.1「8 种前缀」→9 种、§2.2 `type="selection"` 行号 435→**439**、单测基线 632→**635**、§七 与 NOTES 复现命令改 Linux 口径（`cd /d/test/NetPulse` 与 `.venv/Scripts/python.exe` 已不可用）；V7 §1.6 「**省代**的正面证据」→「**现代替代品**的正面证据」；V7 §十三 二期补端口面板（§二十五，2.25–3 人日）；AGENTS 前端清单去掉过时的「仍不做拓扑」（拓扑与 Visio 导出已于 10-28 落地，§二十四）。
- **2026-10-28 10:52:31** **修复 Visio 打不开导出文件（G2 首次人工验收失败 → 根因定位）**：用户用 **Visio 2016 打开 `smoke-export.vsdx` 报「文件已损坏」**。**不是 Visio 版本问题，是导出的包本身不合 OPC 规范。**
  - **实测证据**：旧包 `[Content_Types].xml` 71 条 `<Override>` 只有 **9** 个唯一 PartName（`/visio/masters/masters.xml` ×32、`/visio/masters/master1.xml` ×32）；`visio/_rels/document.xml.rels` 34 条里 `masters → masters/masters.xml` **重复 ×32**。对照组：本机 Visio 自己存的 **4 份 .vsdx 重复项均为 0**（24/24、16/16）。OPC（ISO/IEC 29500-2）要求 PartName 在 Override 里唯一。
  - **根因在库**：`vsdx/connectors.py::Connect.create()` 里 `_add_content_types_override()` 只按 ContentType 定位插入点、**不判 PartName 是否已存在**，`_add_document_rel()` 同样不判已有关系；且 `os.path.exists(page.vis._masters_folder)` 恒为假（库把包留在内存，`save_vsdx` 才落盘），于是**每画一根线就重跑一次这条分支**，重复项随边数线性增长。
  - **顺带修掉两处会跟着交付物交出去的内容问题**：① `vsdx/media/media.vsdx` 模板页上 6 个演示形状（`RECTANGLE`/`CONNECTED_SHAPE`/`STRAIGHT_CONNECTOR`/`CURVED_CONNECTOR`/`CIRCLE`/`LINE`）与 2 对指向它们的 `Connect` 被原样带进导出图；② 矩形母版两行示例形状数据（`my_property_label: property value`）复制到每个节点。
  - **修复（`backend/netpulse/topology_export.py`，三处 + 一道自检）**：`_clear_template_page()` 清模板页形状与胶点；`_strip_shape_data()` 删形状数据占位行；`_sanitize_package()` 落盘后按 PartName 去重 Override、按 `(Type, Target)` 去重关系；`package_problems()` 做 OPC 自检并在 `render()` 末尾强制执行——**不合规直接抛错不发文件**（发一个 Visio 打不开的文件，用户只能得到「文件已损坏」五个字，比 500 更难查）。另把字号从 `8 pt` 改写成 Visio 内部单位数值（原生文件 `V` 一律纯数值）。
  - **验证**：旧包自检 3 条（各 ×32），去重后 0 条；按最大连通分量（`root=320`，hops=5）真机重导出 **58 节点 / 57 边 / 115 形状 / 114 胶点 / 9 个 Override**，自检 0 问题。单测 25 → **28**（新增「包是合法 OPC」「页面上只有我们画的形状」「自检能报出重复并修干净」），后端全量 **635 全绿**。
  - **产物**：`smoke-export-fixed.vsdx`（可交付样例）、`probe-dedup-only.vsdx`（**只去重、其余与旧包一模一样**，用于二分定位：若修复版仍打不开，用它区分「重复项」还是「别的原因」）、`smoke-export.vsdx` 保留作失败证据。G2 复测仍待人工。
  - V7 §24.5 已回写本节全部数据与根因。

- **2026-10-28 10:24:06** **交换机端口面板可视化技术评估（V7 §二十五 新增）**：需求为「交换机登记页 id 列前加一列可点击图标按钮 → 打开该台端口面板」，产出技术栈推荐。**纯评估**：未写代码、未加依赖、未连设备、未改库结构。
  - **结论：这一层零新增依赖**。解析与布局放后端（`port_panel_service`，9 种端口名前缀 + 缩写并存 + 数字开头 + 逻辑口混入 + 1 台 5 舱异形，属领域逻辑须单测）；渲染用 **Vue 模板 + CSS Grid + DOM**；图标用**内联 SVG**（实测 vendored `element-plus.full.min.js` 内 `Connection`/`Monitor`/`el-icon-connection` 各 0 命中，图标在独立包 `@element-plus/icons-vue`）；容器用 `el-dialog`，不引 `el-drawer` 新范式。
  - **库内实测（只读）**：2485 端口 / 77 台（全在册、零端口台 0）；每台 28 口 × 57 台，最大 818 台 101 口；端口名 9 种前缀（`GigabitEthernet` 2221 / `XGigabitEthernet` 136 / `Ethernet` 41 / `GE` 24 / `MultiGE` 24 / `40GE` 6 / `10GE` 4 / `Eth-Trunk` 16 / `MEth` 7）；逻辑口 23 行分布 10 台；多舱台 1 台（818：`0/0 1/0 1/1 2/0 2/1`）。字段非空率：`admin/oper/last_poll_time` 100%、`link_type` 62%、`access_vlan` 55%、`description` 14%、`allowed_vlans` 7%、**`native_vlan`/`voice_vlan` 0%、`poe_enabled=1` 记录 0 条**。**库里没有 `speed` 列**。
  - **三条写进规格的硬约束**：① 空列不得渲染成「无」（`native_vlan`/`voice_vlan`/`poe` 一律不画，画了就是凭空结论）；② 逻辑口不占物理格；③ 验收顺序先 818（异形）再 28 口常规台。
  - **正面回应反向证据**：NetBox 自 v2.7 起把机柜立面从 HTML+CSS 改为服务端 SVG（官方说明原文称旧法 *cumbersome and had several shortcomings*，动机含「让用户拿去做自己的工具」）。本文逐条对比（非均匀几何 vs 均匀网格、首版无导出需求、无图片元素）后仍选 DOM，但把**布局做成数据契约**，将来加 SVG 渲染器不重算几何——与 §二十四「页面与 Visio 共用坐标」同一模式。
  - **参照核查（§1.6）**：新增 `Switchmap / PortGrid` 一行（PortGrid MIT、Next.js 15 + React 19 + **TanStack Table**，即「现代替代品」本身用 DOM 表格 → 正面证据；Switchmap 2016 停更 + 静态 HTML + 冗余轮询 → 反面参照；README 明示无导出）；**NetBox 行补**机柜立面 SVG 与 `FrontPortTemplate`/`RearPortTemplate` 语义。**查不到并留痕**：无「Python + Vue/无构建」可直接搬的面板实现，无面板图片导出件。
  - **列表落点**：`frontend/static/index.html` 交换机表格插在 `type="selection"`(≈439) 之后、`prop="id"`(≈440) 之前；宽 56、`align="center"`、**不加 `fixed`**（右侧已有 `fixed="right"`）、点击必须 `@click.stop`；加列后复跑 `check_page_structure.js`(16) 与 `test_switch_paging.js`(10)。
  - 评估正文与 NOTES：`test/2026-10-28-port-viz-eval/`。工作量粗估 **2.25–3 人日**，属二期新增项，不改变 §二十四 拓扑工期。
- **2026-10-28 10:08:48** **拓扑功能实现（V7 §二十四 全部落地）**：推导服务 + 拓扑页 + Visio 导出 + 依赖落盘。**只读功能**：不连设备、不写库、不改库结构。实现说明与测试记录 `test/2026-10-28-topology-impl/`。
  - **新增 3 个模块**：`topology_schema.py`（三方共用契约常量 + `problems()` 自检 + 共用文本函数）、`topology_service.py`（`build()` 纯函数 + `layout()` 共用坐标 + `load()` 薄 DB 层）、`topology_export.py`（vsdx 渲染）。路由 56 → **59**：`GET /api/v1/topology`、`/topology/schema`、`/topology/export.vsdx`。**不进 §8.3 对外清单**，走会话鉴权。
  - **★ 本仓库第一条文件流路由**：`export.vsdx` 用 `Response` 直出字节 + `application/vnd.ms-visio.drawing` + `Content-Disposition: attachment` + `Cache-Control: no-store`（换根走同一 URL 形态，缓存住就会拿到别人那张图）；渲染放线程池。`api()` 那套 JSON 假定在这儿不适用，前端改用 `fetch` + Bearer 取 blob。
  - **依赖落盘**：`vendor/npm/vis-network-10.1.4.tgz` + `frontend/static/vendor/vis-network.min.js`（653,617 B，直接引 `.js`，**不需改名**）；`vendor/wheels` 补 **4 个**轮子（`vsdx-0.6.1` / `jinja2-3.1.6` / `markupsafe-3.0.4` / `deprecation-2.1.0`，`packaging-26.3` 原有），`requirements.txt` 加 `vsdx==0.6.1`。**离线装通**（`pip install --no-index --find-links=../vendor/wheels`）。
  - **契约在 §24.4 上加字段**（都是加法，已回写 V7）：`nodes[].x/y`（**共用坐标**格点）、`nodes[].label` / `edges[].label`（**共用文本**）、`edges[].confidence`、`stats.*`。孤儿节点用**负数合成 id**，身份一律看 `confidence:"orphan"`。
  - **★ 偏离计划一处并说明理由**：页面**关掉 vis-network 的 `layout.hierarchical`**，改用后端下发的坐标。原计划写 `sortMethod:'directed'`，但 hierarchical 会在初始化时按自己的算法重排 y 与层内 x，把后端坐标覆盖掉 → 「页面与 Visio 共用坐标」（§24.2 定案）只剩字面意义，且**两边都不报错**。§1.6 / §24.2 已订正。
  - **★ 树边判据按 BFS 父边，不是「深度差 1」**：三台接成环（1-2-3-1）时 `3-1` 深度差也是 1，按深度差判会把两条都标成树边，双上联全被藏掉（§24.3 不许藏）。单测 `test_cycle_non_tree_edge_kept` 钉住。
  - **stdout 压制已做**：整段渲染包 `contextlib.redirect_stdout`；`test_render_does_not_leak_library_stdout` 与 HTTP 冒烟双重确认（门禁 G4 通过）。
  - **测试**：后端 **632 全绿**（607 基线 + 25 新增，枚举口径）；页面 **20/20**（`check_topology_page.js`，属性容错写法）；既有页面回归 38 / 16 / 10 全绿；**HTTP 冒烟 13/13**（真服务 + 真会话，含响应头/Cache-Control/vendor 静态伺服）。
  - **真机数据实测**（`root=2894, hops=3`）：22 节点 / 21 边 / 2 孤儿，契约自检 0 问题；导出 230,466 字节，回读 **31/31 连接线胶点**。采集已过期 → 节点全为 `confidence=low`（如实反映，不伪装成 fresh）。
  - **两个门禁仍待人工**：**G2 用 Visio 打开确认形状可编辑、连线跟着动**（程序侧已到胶点齐全）；页面「图看起来对不对」需在浏览器看一眼（本机无浏览器自动化）。**G1 部分**：新代码已生效并跑通，但进程仍随会话回收——前置-1 / D14 未解决，仍是上线前置。
  - **约定**：HTTP 冒烟临时账号 `topology-smoke` 已停用（`is_active=false` + 口令置无效值）。本机 `HTTP_PROXY=127.0.0.1:62626` 会拦截 localhost 请求并回 502（看着像服务挂了），冒烟脚本已改成直连。

- **2026-10-28 09:58:19** **对 241.51（switch 2797）与 241.27（switch 3172）各做一次人工配置备份，全部端口链路列与设备实况对齐（SSH 全程只读，未下发任何写命令，未改 role）。**
  - **为什么**：SNMP 采集列不覆盖链路特征列（`link_type` / `access_vlan` / `allowed_vlans`），此前唯一的对齐手段是人工配置备份；.51 的唯一一份备份停在 10-19（id=21），期间端口配置已改，界面「未写明」无法区分默认 access 与显式 trunk。
  - **对齐结果**：两台均 `ports_unmatched=0`。
    - **2797（241.51，28 口，backup 203）**：**trunk 从 `GE0/0/24` 移到了 `GE0/0/23`**（`port trunk allow-pass vlan 189 to 191 241 300 to 301` 随移）；`access 190` 10 口 / `access 191` 1 口不变；ifindex 11~20、22、24~27（GE0/0/12~15、17~19 等）确认为**设备原文无特征的默认 access**，NULL 口径维持。10-27 复算爆炸半径时把 2797 `GE0/0/23` 当「标 uplink」的那批 MAC 位置，本对齐后该口是 trunk（非终端口），`terminal_places` 滤掉——不受影响。
    - **3172（241.27，53 口，backup 204）**：接口层零变化（GE0/0/1~4 access 321、GE0/0/48 trunk 177/241/321 不动）；配置 diff 只有新增认证模板 `authentication-profile hlnaca`（`dot1x-access-profile` + `access-domain hlnac force`），与 10-26 802.1X 评估方向一致，属设备侧独立改动，平台侧未动。
  - **任务清单口径**：D10-3172「配置任务」§13/§14 记录的 checksum `d24e9073…`（配置哈希基线）随之变化，下次解除/比对请以 backup 204 为准。

- **2026-10-28 09:37:56** **恢复 Windows 时代的 `master.key`，全网重采一轮并更新既有数据。**
  - **为什么**：上一轮采集（round `manual-20261028T012410439579`，task_run=769）77/77 台全部 `InvalidToken` 失败——Linux 首启 08:28 自动生成了新 `master.key`，而库内凭证（v3 的 auth/priv 密钥、SSH 口令）是 Windows 时代密钥加密的，旧 key 文件在 Windows → Linux 迁移中没有被带上（不受版本控制，全盘无备份）。已由人工把旧 key 回写到 `backend/.runtime/master.key`，凭证明文未经过聊天通道，库内密文一列未动。
  - **重采结果**：round `manual-20261028T013545305001`（task_run=770，仅读，`ENFORCE_MODE=off`，未下发任何命令），**76 成功 / 1 失败**；失败仅 switch 2877 的 `partial_walk`（私有 L2MAM 单包超 15s，10-27 起已知，与本次改动无关）。`last_collect_time` / `last_poll_time` 推进到本地 09:35；台账 955 → 957（located 787 → 789）。目标两台已逐台核对：3172（192.127.241.27，53 口）、2797（192.127.241.51，28 口）均采集成功并落库。
  - **顺带**：`test/2026-10-27-progress-review/run_collect_once.py` 平台耦合修正：Windows 用法注释改 Linux；`sys.path.insert(r"D:\test\NetPulse\backend")` 改为按 `__file__` 反推仓库根（与 `main.ROOT` 同口径）。
  - **教训（需要记进 AGENTS 或 V7 的待办）**：`master.key` 目前**单点**在旧开发机上——`crypto.load_keys` 已支持逗号分隔多 key（`APP_MASTER_KEY="new,old"`，加密用第一个、解密按序尝试），下次换机前应把现有 key 追加进列表再迁移，避免再来一次全网断采。
- **2026-10-28 09:41:08** **拓扑功能二次复核 + 最终开发计划落盘**（实跑 vsdx PoC、实拉 vis-network tgz；未连设备、未改库结构、未写生产代码）。计划 `test/2026-10-28-topology-eval/NetPulse 拓扑功能最终开发计划 2026-10-28.md`，二次复核修正见同目录 `VERIFICATION.md` §七。
  - **★ vsdx 连接线 PoC 程序侧通过**：真装 vsdx 0.6.1（Python 3.14.5），10 节点 9 边导出 → 回读 **9/9 连接线带 Connect 胶点**（`<ns0:Connect FromSheet=… FromCell="EndX" ToSheet=… ToCell="PinX">`），节点两行文本（名称/IP）与边文本齐全，masters 自动补入。产物 `test/2026-10-28-topology-eval/poc_topology_10n9e.vsdx`。→ **P-1 降级**，路径定死为 `Connect.create(page, from_shape, to_shape)`；仍留人工 Visio 打开确认（门禁 G2）。
  - **★ P-2 消解**：库自带 `vsdx/media/media.vsdx` 与 `Media().rectangle` / `Media().straight_connector`，`Connect.create()` 自动把 master 补进目标文件——**原定「人工做 .vsdx 模板 / 手写 OPC zip」两条路都省掉**。§24.5 相应改写。
  - **★ 撤回一次核验的 F4-2**：实拉 `vis-network-10.1.4.tgz`，`package/standalone/umd/` 下 **`vis-network.min.js`（653,617 B）实体存在**，头注 `@version 10.1.4`、UMD 收尾完整。**「须把 .cjs 改名成 .js」取消**，`exports` 把 `.js` 名映射到 `.cjs` 只是给打包器用的。F4-1（必须走 `./standalone`、主入口有 6 个 peerDeps）**仍然成立**。
  - **修正一次核验的 F5**：离线轮子是 **5 个不是 4 个**——`deprecation==2.1.0 requires=['packaging']` 传递依赖上轮漏计。实测：`vsdx==0.6.1` / `Jinja2==3.1.6` / `MarkupSafe==3.0.4` / `deprecation==2.1.0` / `packaging==26.3`。`requirements.txt` 仍只加 `vsdx==0.6.1`。
  - **vis-network 版本号定为 10.1.4**（`dist-tags.latest`，构建日 2026-10-27）——一次核验「未核清单」第 5 项划掉。
  - **新增三个已知问题**：① vsdx 库活跃路径约 **20 处裸 `print()`**（`geometry.py` 的 `set_move_to`/`set_line_to`/`x_cell`/`y_cell`、`connectors.py:124`、`shapes.py:339/362`），导出会刷 stdout → **必须 `redirect_stdout` 压制**（门禁 G4）；② **`vsdx.Media()` 在「包与 cwd 不同盘」时抛 `relpath` `ValueError`**（`media.py:12`），生产同盘不受影响，记为已知限制；③ **`httpapi.py` 56 条路由里无任何文件流/下载路由**（`Content-Disposition`/`StreamingResponse`/`FileResponse` 零命中），导出接口是本仓库首例该模式，按新首例做并补接口测试。
  - **工作量 3.5–5.5 → 3.0–4.0 人日**（上限下修 1 天）：不是工作变少，是 PoC 与包内文件已当场验掉，开发阶段不必再留试错缓冲。阶段 A 依赖落盘+B 契约 0.5 / C 推导服务 1–1.25 / D 页面 1–1.25 / E 导出 0.75–1.0 / F 回归 0.25–0.5。
  - **门禁四条**：G1 服务常驻+代码刷新（D14，不在本功能工作量内但在关键路径）；G2 人工 Visio 打开验证；G3 测试全绿（后端 607 枚举口径 + 页面 38/16/10）；G4 stdout 无库调试输出。
  - **最大风险仍是预期管理（P-3）**：图是 **5 个连通分量（49+24+2+1+1）**、47 台叶子——「选哪台从哪台推」的真实产出是「最大 49 台子图」，空图/单点图/长链是采集覆盖率的真实投影而非 bug。列为开工前置-3，页面文案必须写清。
  - V7 回写：§24.5 重写（PoC 结论 + 已知库问题）、§24.6 工作量下修、§24.2 Visio 行更新、§1.6 vsdx 与 vis-network 两行订正（补版本号、5 轮子、standalone 用法）。
- **2026-10-28 09:12:25** **核验 §二十四 拓扑方案：修正 3 处事实、收口 2 处结论、补 2 条 vis-network 落地约束**（纯核验，未连设备、未改库、未写实现代码）。核验记录 `test/2026-10-28-topology-eval/VERIFICATION.md`。
  - **技术栈结论维持不变**：vis-network（`package.json` 原文 `(Apache-2.0 OR MIT)`）与 vsdx（BSD、0.6.1、2026-01-04；`requires_dist` 原文 `["Jinja2","deprecation"]`；changelog 0.5.4 原文 *better (but still incomplete) support for adding connectors*）逐项对上一手；Netdisco wiki 的 parent / `Neighbor Hops` / `Neighbor Cloud` / 位置保存 / >1000 台隐藏选项五条全部逐字可查。
  - **★ 结论收口**：原「**数据层基本齐**」说过头。实查 77 台 / 136 条已匹配 / **去重仅 72 条边 → 5 个连通分量（49+24+2+1+1）**、度数分布 `1→47`（47 台是叶子）；`362`、`818` 零度孤立（自身上报 1 条 LLDP 但**对端一台都没匹配上台账**），`851`/`853`/`2876` 只靠邻居反指入图、**永远不能作为根展开**。R1 的真实产出是「最大 49 台子图」，从叶子起根的层级树会拉成长链——**不先讲清这层，第一版上线必被当成功能故障**。已新增评估 §2.1「图形态实测」表。
  - **R4 边标签完整率 83%**：136 条已匹配行只有 114 条能 join 到 `switch_ports` 口名（`local_port_ifindex` 非空仅 146/170）。已在 §5.2 补硬约定——**标签缺了边照画（退化为 `— ↔ b_port` + 悬停标注），不许因标签缺丢边或丢节点**，否则把「采不到」伪装成「没有链路」。
  - **vis-network 两条落地约束**（核 `package.json`）：① `main` 指向 `./peer/umd/vis-network.cjs`，**peerDependencies 有 6 个**（`@egjs/hammerjs`/`component-emitter`/`keycharm`/`uuid`/`vis-data`/`vis-util`）——无构建前端**必须取 `exports["./standalone"]`**，否则报 `hammerjs is not defined`；② standalone 物理文件名是 **`.cjs`**，本机 `mimetypes.guess_type('a.cjs')` → `(None, None)`（`a.js` 也只给 `text/plain`），`StaticFiles` 以 `text/plain` 发送，**靠「无 nosniff + 浏览器嗅探」侥幸能跑**——落地时须重命名成 `.js` 放进 `frontend/static/vendor/`。
  - **vsdx 要补 4 个轮子**：`vendor/wheels` 里 vsdx / Jinja2 / MarkupSafe / deprecation **一个都没有**；只写「vsdx 的 wheel」会漏装。P-1 风险已可定位——0.5.17 修的是「模板**无** connector master 时加多个连接线」，故「**模板必须预置连接线 master**」升为硬约束（PoC 仍不可省：0.6.1 自身只改内存解压，模块仍在活跃修补）。
  - **V7 §8.x（4019 行）补限定**：原文「Vis-network 不在这一期」与 §二十四 选型并排读会误判为否定，改为明确「只用于 §二十四 三期拓扑页；二期页面仍只用 Vue + Element Plus，不要提前引入」。
  - 修正：LLDP 行数 171→**170**；`V7:845`→实际 **848**（§1.6 补三行致位移，已改为带位移说明）。
- **2026-10-28 08:55:00** **新增 V7 §二十四「拓扑图生成与 Visio 导出」定案 + §1.6 补三行（vis-network / vsdx / netbox-topology-views）**（纯设计与查证，未写实现代码、未连设备、未改库）。评估全文 `test/2026-10-28-topology-eval/`。
  - **需求四条**：① 选中交换机从该交换机推导（BFS 有根子图）；② 页面展示；③ 导出 Visio **`.vsdx`**；④ 节点带交换机 IP、连线带上下联接口名。
  - **技术栈定案**：推导 = 后端 `topology_service`（复用 `trunk_path` 的 BFS/新鲜度语义，`matched_switch_id` 边）；页面 = **vis-network**（Apache-2.0 OR MIT，UMD 进 `vendor/npm`，`sortMethod='directed'` + `edges.label`，与 §三 既有行一致、本次核实维持）；导出 = **Python `vsdx` 库（BSD 0.6.1）+ 自带 .vsdx 模板**，后端出树坐标，页面与 Visio 共用同一份坐标/文本函数。**不采用**：X6（编辑器过重 + 供应链污点版本）、cytoscape（备选）、手写 VDX（新版 Visio 支持度未核不猜）、Aspose（商业）；dagre/elkjs 暂不引入（>200 节点再议）。
  - **§1.6 口径**：Netdisco 官方 wiki「parent device + Neighbor Hops/Cloud」语义**正好是 R1**（只借语义）；netbox-topology-views 导出 drawio XML/PNG + 坐标持久化（借「导出可编辑格式」语义，目标格式换 Visio）；**「拓扑 → .vsdx」全表与开源生态无可整段搬的实现，生成管线自写**（查不到也要留痕条款）。SolarWinds NTM 的 Visio 导出**未获一手文档，不作依据**。
  - **PoC 挂账**：vsdx 连接线 API 官方自述 *incomplete*——开工先做「10 节点 9 边导出 Visio 打开验证」PoC 并补进 §十五；不过则降级复制连接线 master，再不过走 drawio XML 兜底。
  - 粗估 3.5–5.5 人日（三期「LLDP 拓扑展示」主体）；只读功能，不进 §8.3 对外清单。

- **2026-10-28 08:30:59** **新增进度评估 `test/2026-10-28-progress-review/`（纯评估 + 修 1 处测试提取；未连设备、未写业务库、未回写 V7）。** 对账 10-27 计划 N1/N2/N3，并复跑全部测试。
  - **完成度**：P0 约 90% / 一期约 98% / **二期约 80%**（10-27 为 78%，+2 因 10-27 下午真机 apply 闭环与高危缺陷修复已计入）/ 三期约 5%。**质量基线：单测 607 全绿（逐模块枚举口径）**；`discover -s tests` 口径 584+3 跳过属发现机制差异非回归。
  - **N1 5/5**（N1-3 当时阻塞，后由 D10 的 D 阶段在 3172 范围补上，「全网一轮清单」仍未出）；**N2 约 1/6**（N2-4 由 D10 E+F 在 3172 换台达成，822/2825 单台多口未验）；**N3 0/5**。
  - **★ 服务进程跑旧代码**：PID 47064 起于 10-27 11:33，**不含 14:21 的 `_enforce_with_host_lock` 修补**——页面触发 enforce 仍是「关了口、没记录」。投产前必须先重启服务再开 `ENFORCE_MODE`，顺序不能反。列为 D14（常驻方式）。
  - **采集又停 16.3 小时**（最后一轮 10-27 16:09 = apply 那轮）；且摸底时达梦容器 `dm8-NetPulse` 处于 Exited（摸底前 9 分钟刚退，137），已拉起。基础设施层无看护。
  - **`mac_flap` 清零拿到证据**：近 3 天按天分布 1465 条全落 10-26，10-27/10-28 新增 0——2797 `GE0/0/23` 标 uplink 的修正生效，N1-1 验收闭环。
  - **库内基线**：白名单 912（未定位 236）、P1 待确认 632、策略 3 条（454 启用，`scope_key` 仅新策略有值 → D12 只做一半）、block_records 6 条全 released、固件入册 9 条。
  - **修 `test/2026-10-26-w3-3-whitelist-seed/check_page_structure.js` 的页头提取**：原按字面串 `<header class="page-head">` 定位，10-27 页头加 `v-if` 后提取为空串，「页头标题」「按钮在页头内」两条断言**假失败**（页面本身没坏）。改为属性容错正则，16/16 恢复。**教训：结构性断言定位元素别用整标签字面串。**
  - **未回写 V7（有意）**：纯评估不产生设计结论。新增待拍板 D14（服务常驻方式）、D15（端口配置态陈旧补法，沿用 10-27 盘点的 656 口误关面）。

- **2026-10-28 08:30:57** **仓库自 Windows 迁移到 Linux（开发/运行环境）**，版本锁、数据模型、接口与规则全部不动，只拆平台耦合：
  - **依赖**：`vendor/wheels` 全是 `win_amd64` / `cp314` 轮子，Linux 不可安装。新增 `vendor/wheels-linux`（manylinux × cp311，53 个，含 `dmpython-2.5.38` manylinux 包），**requirements.txt 的锁版本一版没动**；`vendor/wheels` 保留不删，Windows 口径仍可用。`backend/.venv` 在 Linux 重建（CPython 3.11.6，离线自 `--find-links=../vendor/wheels-linux` 安装）。`requirements.txt` 注释补 Linux 安装命令。
  - **`netpulse/dm_client.py`**：`os.add_dll_directory` 是 Windows 专属 API，Linux 上直接 `AttributeError`；改为 `sys.platform == "win32"` 才走 dll 目录登记 + `vendor/native/win_amd64` 补库路径。Linux 的 manylinux 轮子自带 `.so` 靠 rpath 加载，不做任何登记。**为什么留 Windows 分支**：Windows 轮子缺 `libcrypto-3-x64.dll` 的补法是实测教训，不能删。
  - **绝对路径清零**：`backend/tests/test_dm.py`、`test_offline_rest.py`、`test_running_config.py`（读 `dm8/netpulse.pwd`）、`test_rules.py` 四处（读 `frontend/static/app.js`）原写死 `D:\test\NetPulse`，改为按 `__file__` 反推仓库根（与 `main.py` 的 `ROOT` 同源）；`test/2026-10-13-measure-plan/resolve_oids.py` 的 `ROOT` 同改（该脚本被 `test_engine_id_oid` 引用，改完单测才过，路径正确从测试即见）。是否走 `NETPULSE_PASSWORD` 环境变量的原优先级不变。
  - **启动脚本**：新增 `scripts/netpulse.sh` 与 `scripts/netpulse_manager.sh`（行为对齐 ps1：按监听端口找 PID 杀、`/proc` 命令行验 `netpulse`、TCP 现连达梦 5236（沿用 1.5 秒判据）、日志落 `backend/.runtime/`、大写 `NETPULSE_PORT` 覆盖）；**Windows 的 ps1 / bat 保留不删**。
  - **一个单测红点**：`test_oid_sources` 里 `builder.SOURCE_SUFFIXES == ['.py', '.pyw']` 的硬编码断言在 Linux 上红了——同一 `pysnmp==7.1.30`，`importlib.machinery.SOURCE_SUFFIXES` 的 `.pyw` 只在 Windows 侧出现。**语义事实「PySNMP 7 只认 Python 模块、不认 `.mib` / `.txt`」两个平台都成立且仍被断言**，具体后缀集合改为平台加宽断言，README 一并写明两平台的值。`vendor/mibs/README.md` 里 5 处 Windows 示例命令/路径补 Linux 口径。
  - **文档**：`AGENTS.md` 平台表述更新（Linux 为主、Windows 资产两处保留不删）；`docker-compose.redis.yml` 与 `backend/tests/fixtures/README.md` 过时的「Windows 开发机」口径更新。
  - **验证**：达梦 `SELECT 1` 连通（容器 `dm8-NetPulse`，5236）；`./scripts/netpulse.sh` 启动→状态→停止全通过（8080，master.key 首启自生成）；全量单测 **607 通过 0 失败**（含 3 个碰库模块；应用进程未起、无周期采集，符合「不在采集运行中跑批量写」边界）。

- **2026-10-27 16:52:10** **端口角色页与实际情况的对齐现状盘点：运行态 90 秒级对齐，配置态无上限（76/77 台的 `link_type` 来自 7 天前的备份），角色永不自动变。** 详见 `test/2026-10-27-progress-review/端口配置漂移-现状与缺口.md`，盘点脚本 `test/2026-10-27-progress-review/config_freshness_probe.py`（只读）。**本次未改代码、未写库、未连设备。**
  - **三个来源三种节奏**：`端口名/状态/MAC 数/级联` 来自 SNMP T0 档（每轮）、`注释` 来自 T1（每 5 轮）、**`链路/access VLAN/native VLAN/allowed VLAN` 只在 `apply_link_fields()` 被 `backup_switch_config()` 触发时更新**，而 `beat_schedule()` 只注册 `collect_tick`、**没有任何周期备份任务**、角色列只由人工确认。
  - **实测**：在册 77 台、有备份 77 台 / 80 份，最新备份年龄 **<1 天 = 1 台（3172）**、**>7 天 = 76 台**。
  - **危险方向**：备份未重读时 `link_type` 仍是 `NULL`/`access` → `is_access_port()` 放行 → 实际已是 trunk 的口可能被关。兜底只有 `suspect_cascade`（`mac>5`）；`role=user` + `link 空/access` + `mac 1–5` 的口 **656 个**，`mac>5` 仅 2 个。
  - **已对上的部分**：`if_admin`/`if_oper` 每轮采（T0），人手工 `undo shutdown` 会触发 `block_drift` 后重投；反向（人手工 shutdown 一个被拦的口）不做检测，记录会一直挂 `already_blocked`。
  - **三个缺口**：配置态无周期来源；无 `port_config_changed` 事件（`apply_link_fields` 静默改字段）；`is_access_port()` 只看 `link_type` 的值、不看年龄。
  - **补法**：P0 字段 diff + `port_config_changed` 事件 + 页面冲突提示与「链路字段来自哪份备份」；P1 beat 加错峰周期备份 + 判定层 `config_stale` 降级为 alert；P2 用 SNMP `dot1qVlanStaticEgressPorts` 推断 trunk（不进 SSH 关键路径）。

- **2026-10-27 16:45:20** **3172 准入试点就绪度评估：判定与执行链路具备（逐端口覆盖率 50/53），但「自动」这一层为零。** 详见 `test/2026-10-27-progress-review/准入试点就绪度-3172.md`，复核脚本 `test/2026-10-27-progress-review/pilot_readiness_3172.py`（纯只读，不连设备、不写库）。**本次未改任何代码、未连设备、未写库。**
  - **逐端口矩阵**（真实 `enforce_plan.plan_round()` 逐口喂假 `unauthorized` 事件）：**50 个口 `enqueue/queued`（会关）**、3 个口 `skipped_protected`（`MEth0/0/1` + 上联 `GE0/0/47`/`GE0/0/48`）。`role=user` 50 口 = 可关 50 口，无第三个拦截原因；端口名自检（`config_backups.id=198` 的 56 个接口块名）0 不匹配。
  - **自动化三项缺失**：服务进程 `ENFORCE_MODE=off`；`SNMP_COLLECT_ENABLED` 未设（`beat_schedule()` 返回空 → beat 不注册任务）；**celery worker 与 beat 进程都不存在**，`scripts/netpulse.ps1` 不启动 celery。
  - **服务跑的是旧代码**：PID 47064 于 **11:33** 启动，早于 14:21 §11 的 `results.extend` 修补 → 现在直接开 `apply` 会「端口关了、`block_records` 不落库」。
  - **「任意端口」四条边界**：一口 `mac_count>5` → `skipped_cascade`（当前 0 个此类口）；端口表里没有的新 ifIndex → `role=unknown` 不关；设备不发包则不进 FDB（今天 `GE0/0/3` 出现过链路 up 但 `mac_count=0`）；本轮 MAC 抖动 → 推迟一轮。
  - **时间预算**：`P=90s`，最近 6 轮实测 112.3–142.8 秒 → 每轮必有一轮 `round_busy`，端到端 **约 2–5 分钟**；`ENFORCE_DISPATCH=inline` 下 SSH 还在采集线程里（+15~40 秒/台）。
  - **当前为「已装弹」状态**：`GE0/0/2`、`GE0/0/3` 上两台非白名单终端均 up，策略 454 已启用 → 打开 `apply` 首轮即关这两口。

- **2026-10-27 16:13:41** **E + F 阶段通过：本项目第一次真机 `apply`，两个端口被真的关掉、记录完整落库，随后按两步解除回到基线字节一致。** 详见 `test/2026-10-27-progress-review/D10-3172-配置任务清单.md` §14，证据 `test/2026-10-27-progress-review/evidence/apply_e_3172.txt`、`apply_test_3172.json`。**`ENFORCE_MODE=apply` 只在脚本进程内生效，服务进程仍为 `off`；设备离线窗口约 1 分钟。**
  - **执行**：`task_run=750`（76 成功 / 1 失败，141.74 秒）→ `block_records` **294**（`GE0/0/3` / `24:97:ed:1b:d3:29`）、**295**（`GE0/0/2` / `a8:4a:63:0f:d5:1a`），`result=success`、`cmd_sent` 为 `interface X` + `shutdown`、`snapshot_id` 348/349、`operator=system:collect`；`port_config_snapshots` 348/349（`link=access vlan=321 admin=up role=user reason=tested_shutdown`）；事件为 **`enforce_sent`**（含 `snapshot_id` 与 `block_record_id`）。设备侧两口 `ifAdmin/ifOper=2`、PHY `*down`、配置哈希 `310fe78f…` → `d24e9073…`。**白名单口 `GE0/0/1` 仍零事件。**
  - **§11 缺陷在 `apply` 下确认已修**：`block_records` 4→6、`port_config_snapshots` 4→6、`detection_events` 69761→70304 三列同时增长；缺陷在时这三列会一起不动（端口关了、库里空白）。**全库只多 3172 的 2 条，未牵连其它 76 台。**
  - **解除是两步**：第一次 `run_release` → `released=False / reason=config_differs` + 草稿 `['interface X','undo shutdown']`；按草稿 SSH 下发后哈希逐字节回基线 `310fe78f…`；第二次 → `released=True / reason=config_match`，`released_by=admin`、`released_at` 落库。**`run_release` 一条配置命令都不发**，这是设计而非缺陷。
  - **一个假阴性（已改进脚本）**：`undo shutdown` 后 `ifOper` 不会立刻回 1（还要等对端重新协商链路），脚本原只等 5 秒，`GE0/0/2` 当时 `if_admin=1/if_oper=2` 被判失败；再查已是 `1/1`、MAC 也已回。改为**最多等 60 秒**。**「管理态恢复」与「链路恢复」是两个时刻，用后者判前者会误报。**
  - **顺带确认恢复卡片可用**：`list_block_records()` 返回 `switch_ip=192.127.241.27` 与 `recovery.text="system-view / interface X / undo shutdown / quit / quit"`，断网时可照页面直接敲。
  - **两个观察（未改，属产品决策）**：① `block_records.operator` 恒为 `system:collect`（`collect_worker.py:868` 写死），「谁按的按钮导致断网」只在 `task_runs.operator` 里；② `run_release` 没有「执行草稿」的入口，下发得靠人或脚本，直接决定试点期间止血要多久。
  - **缺口仍在**：服务进程 `off` → 页面触发的轮次仍不执行；beat 未运行；**告警外发为零（D7）—— 这次关了 2 个真实端口，没有任何一条告警出去。**

- **2026-10-27 15:27:58** **`V200R024C00SPC500` 的 `shutdown` 真机实测通过，`checks.SHUTDOWN_TESTED_FIRMWARES` 从 8 条扩到 9 条；3172 的 D10 重新回到 7/7。** 详见 `test/2026-10-27-progress-review/D10-3172-配置任务清单.md` §13，证据 `test/2026-10-27-progress-review/evidence/sd_3172_GigabitEthernet0_0_3.txt`。
  - **为什么必须重测**：闸门键是**精确固件串、不做前缀/通配**，换机后 `V200R022C00SPC500` → `V200R024C00SPC500` 对闸门而言是一份没测过的固件。**先确认 `V200R024C00SPC500` 全网只有 1 台**（.27 自己），入册不会扩大任何生产设备的可阻断面。
  - **实测序列**（`probe_shutdown_3172.py`，与 10-21 那版判据一致，唯一区别是**允许口上有终端**）：
    `sysname` 对齐 → 下发 `shutdown`（回显无 `Error`）→ 读回独立 ` shutdown` 行 →
    `ifAdmin/ifOper=2` → PHY `*down` → 配置哈希变 → 该口 MAC 表清空 →
    `undo shutdown` → 读回无 `shutdown` 行 → **哈希逐字节回基线** → `ifAdmin/ifOper=1`、PHY 回 up、终端重新出现在 MAC 表。**全程不下发 `save`。**
  - **两条独立通道互证基线**：脚本自算的基线 sha256 与 `config_backups.id=198` 的 `checksum` 是**同一个值**（`a2af2d5a…097c`），一个来自当场 SSH 读配置，一个来自服务层 `checksum_of()`。
  - **本次踩到的两个测量坑（已修在脚本里）**：① 这台固件 `display mac-address interface <端口>` 不存在（`Error: Wrong parameter found at '^' position.`，`^` 指在 `interface`），正确写法是无 `interface` 的 `display mac-address <端口>`；② CLI 把 MAC 打成 `2497-ed1b-d329`、库里是 `24:97:ed:1b:d3:29`，第一版直接做子串比较**恒为假**，导致「终端已从 MAC 表消失」报出**假阳性 OK**——改为按 MAC 形态取词、只比十六进制数字后才算真测到。
  - **R6 恢复**：`sysname test` 之后 `backup_switch_config` 一次成功，`backup_id=198`、5502 字节、端口字段更新 53/未匹配 0。旧的 `196` 属于旧机且早于接线改动，作废。
  - **代码改动**：`checks.py` 加 1 条固件串并同步注释统计（13 种固件 / 入册 9 条 / 覆盖 71-77 台 / 未入册仍 4 种 6 台）；`tests/test_enforce_draft.py` 那条**断言固件集合确切内容**的测试同步加一条。**后端单测 607 全绿。**
  - **库内无残留**：手工实测不走平台执行器，`block_records`/`port_config_snapshots` 3172 仍 0 行；策略 `454` 仍 `enabled=1`、`scope_key` 未动；白名单 `3093` 仍 `active`；三只口全部 `admin/oper=up`。
  - **没证明的**：平台 `apply` 链路。§11 修的缺陷只经 `dry_run` 验证，**`apply` 路径至今零真机执行**（`block_records` 写入、`snapshot_id`、解除流程均未验证）。

- **2026-10-27 15:15:30** **192.127.241.27 换了物理机（序列号 `3G2490033536` → `3G25B0056358`），登记信息重新采集完成；D10 结论随之作废（5 PASS / 2 FAIL）。** 详见 `test/2026-10-27-progress-review/D10-3172-配置任务清单.md` §12。**未下发任何配置命令；一次身份探测（SNMP 只读）+ 一轮采集（`task_run=742`）+ 一次失败的配置备份尝试。**
  - **登记信息**：`firmware_version` `V200R022C00SPC500` → **`V200R024C00SPC500`**、`serial_number` → **`3G25B0056358`**、`model`/`name`/`mac_source` 不变。设备自报 `FutureMatrix S5735S-S48T4X-A`、uptime 40 分钟。审计 `switch.probe_mac_source`。
  - **R1 失效**：新固件不在 `SHUTDOWN_TESTED_FIRMWARES`，`draft_shutdown().sendable=False` → 即便切 `apply` 执行器也**一条命令都不发**。恢复必须在新固件上重做一次真机 `shutdown` 实测并补进清单。
  - **R6 判定口径收紧**（`d10_check_3172.py`）：原判据「24 小时内有备份」在换机后会**假 PASS**（旧备份属于上一台机器）。新增「基线必须晚于最近一次 `switch.probe_mac_source` 审计」，换机/换固件后旧基线一律不算。
  - **新障碍：配置基线读不回来**。`backup_switch_config` 报 `ConfigReadError('sysname')` —— 库里 `name='test'`，设备 `sysname=-=test=-`（提示符 `<-=test=->`），`fetch_running_config` 的两道身份校验按设计拦住。**只影响配置备份/链路字段刷新**，采集与阻断/解除通道（`enforce_service.connect`）不校验提示符、不受影响。打通办法：设备上 `sysname test`（推荐）或改库里的 name。
  - **端口实况**：53 行沿用旧机（同型号同 ifindex 正好对上）；三个 access 口现在**全是 vlan 321**（换机前 `0/0/2`、`0/0/3` 是 13）；白名单 `3093` 仍生效（`GE0/0/1` 继续零事件）。
  - **策略 454 保持 `enabled=True` 不动**：固件闸门会拒发，留着比停用更划算（停用会清 `scope_key`，而接口没有「重新启用」）。

- **2026-10-27 14:21:00** **★ 修高危缺陷：per-host 锁路径把执行结果拼坏，`apply` 下会造成「端口关了、库里没有 block_records」（`collect_worker._enforce_with_host_lock`）。同时跑通 3172 的 D 阶段 `dry_run`。** 详见 `test/2026-10-27-progress-review/D10-3172-配置任务清单.md` §11。
  - **缺陷**：`results.extend(enforce_service.run_enforce(...))` —— `run_enforce` 返回 **dict** 而非列表，`extend` 展开的是**键名**，`results` 里被塞进 `"mode"`、`"results"` 等字符串；随后 `outcome_events()` 读 `item.get("commands")` 抛 `AttributeError: 'str' object has no attribute 'get'`。异常发生在「命令已发、事件未落」之后，**整轮落库事务回滚** → 设备上端口 DOWN，库里 `block_records` / `port_config_snapshots` 一条都没有，阻断记录页看不到、也没有记录号去解除。**这正是止血链路唯一的兜底**。
  - **为什么没被发现**：需同时满足「有 `enqueue` 决策」+「`runtime.lock` 非空」+「`ENFORCE_MODE != off`」；10-24 之后无启用策略且服务一直 `off`，这条路径从未进入；且 `_enforce_with_host_lock` 当时**零测试**（`test_host_lock.py` 只测锁本身）。
  - **修复**：改为 `results.extend(outcome["results"])`；新增 `_tally()` 计算 `sent / dry_run / failed / skipped`（**这四个字段以前恒为 0**，`apply` 真发成功也显示 0）。
  - **回归测试**：`tests/test_host_lock.py` 新增 `EnforceWithHostLockShapeTest` 两条（结果必须是 dict、计数正确、锁释放、`outcome_events()` 不抛；锁占用时必须 `skipped/host_lock_busy`）。后端单测 **607 全绿**（原 605，+2）。
  - **D 阶段 `dry_run` 通过**（`ENFORCE_MODE=dry_run` **只在脚本进程内**设，服务仍 `off`）：采集轮 `manual-20261027T061846232993`（`task_run=741`，73 成功 / 4 失败，142.8 秒），3172 只对 `GE0/0/2`、`GE0/0/3` 产出 `enforce_dry_run`，命令 `interface X` + `shutdown`（**不含 `save`**）、`reason=tested_shutdown`、`GE0/0/1`（白名单）零事件；`block_records` 4→4、`port_config_snapshots` 3172 仍 0、三个口 `admin_status=up`。
  - **遗留观察（未改）**：`task_runs.message` 不含 `enforce` 字段，轮次详情里看不到「这轮 dry_run 了哪几个口」，只能翻 `detection_events`；`GE0/0/48` 上联 MAC 数 13→23→7 跳动，与 3172 自身采集成功无关，值得单独盯。

- **2026-10-27 14:07:00** **3172（192.127.241.27）达成 D10 试点台 7/7：白名单加 1 条（912）、3172 配置基线入库（backup 196）、新建并启用 `试点-3172-shutdown`（policy 454，唯一启用）。`ENFORCE_MODE` 仍 `off`，全程未向设备下发任何命令。** 详见 `test/2026-10-27-progress-review/D10-3172-配置任务清单.md` §10。
  - **白名单 `00:2b:67:cf:24:52`（`GE0/0/1` 那台）**：`id=3093`，`global/manual/active`，911 → 912，审计 `whitelist.create`。⚠ **创建接口不接受 `valid_to`，条目不会自动过期**，试点收尾必须手工 `PUT /whitelists/<mac>/status {"status":"inactive"}`。
  - **配置基线**：`config_backups` 新增 `196`（checksum `6797a695…`，5628 字节，`apply_link_fields` 更新 53 个端口、未匹配 0 个）。旧的一份是 10-19 的 `dc87191d…`，早于 10-27 的全部接线改动，已作废。
  - **★ 白名单生效已被实测验证，不是只写了一行**：采集轮 `manual-20261027T060522989559`（`task_run=734`，63 成功 / 14 失败，115 秒）后，3172 只产出 `GE0/0/2`、`GE0/0/3` 两条 `unauthorized` + 两条 `enforce_held`，**`GE0/0/1`（白名单）一条事件都没有**；`block_records` 仍 0 行 —— `off` 下「判定完成、不投递、不连设备」这句承诺与实测一致。
  - **新建启用策略 `454 试点-3172-shutdown`**（`scope_type=switch` / `switch_id=3172` / `scope_key='switch:3172'` / `action=shutdown` / `enabled=True`）。**这是「已装弹」状态**：一旦有人把 `ENFORCE_MODE` 设成 `apply` 并跑一轮采集，该台 2 个非白名单口会被真关；退回用 `POST /api/v1/policies/454/disable`。`ENFORCE_MODE` 已在 `User`/`Machine`/进程环境变量三处确认未设置，`netpulse.ps1` 也不设置它。
  - 采集失败面扩大：本轮 14 台失败（2797 等，同一 `L2MAM` 单包 >15s），11:37 那轮只有 1 台 —— **R2「30 分钟内有采集」随时会滑掉，跑 `dry_run` 前必须现采一轮**。

- **2026-10-27 10:56:38** **交换机页去掉粗体标题「交换机」，并把「＋ 登记交换机 / 批量登记」并进台账工具条右端右对齐**（`frontend/static/app.js`、`index.html`、`app.css`；纯前端，无接口与数据改动）。
  - **页头**：`pageCopy.switches` 新增 `heading: false`，模板的 `<header v-if>` 与 `<h2 v-if>` 都以它为准。**只藏 `<h2>` 不够**——空 `<header>` 自带的 `margin-bottom` 会留出一条缝，所以整块 `<header>` 不渲染。**`title` 没删**：面包屑写的是 `{{ group }} / {{ title }}`，删了会变成「资产 / 」。
  - **按钮**：删掉卡片外那行 `.sw-actions`（连同它的 CSS），两个按钮放进工具条 `.table-tools` 末尾，用 `.tool-actions { margin-left: auto }` 推到最右——左边是「看和改」（筛选 + 批处理），右边是「往里加设备」。
  - **工具条从 `v-else` 里挑了出来**（放在两个空状态之前），这一条不是排版偏好：登记入口现在住在工具条里，若还留在 `v-else`，台账 0 行时「还没有交换机」会把唯一的登记入口一起藏掉。**顺带修了一个既有问题**：以前筛选到 0 行时工具条（含搜索框与筛选框）也会消失，条件改不回来。
  - **验证**：`test/2026-10-27-switch-paging/test_switch_paging.js` 新增 2 条（交换机页 `heading=false` 但 `title` 仍为「交换机」、其他页不受影响），从 8 → **10/10 通过**；浏览器加载页面 **console 无报错**（整页模板在挂载时一次性编译）。
  - **未做**：登入后的实际版面 **没有目视核对**（需要账号）；右侧对齐靠 flex + `margin-left: auto`，若观感不对（比如窄屏换行后位置不理想）再调。

- **2026-10-27 10:46:48** **执行 N1（5 项：完成 4、阻塞 1）。含代码改动、一次真机采集（只读 SNMP，未下发任何命令）、一次库内清理（有备份）。`ENFORCE_MODE` 全程 `off`，未启用任何策略。** 详见 `test/2026-10-27-progress-review/N1-EXECUTION-NOTES.md`。
  - **新增离线解除卡片（N1-4）**：`block_records.py` 补 `switch_ip`（`outerjoin Switch.ip_address`，恢复第一步是 SSH 到那台设备，原来只给名称）+ 新增 `_recovery()` 纯静态生成恢复命令（`system-view` / `interface X` / `undo shutdown` / `quit` / `quit`），前端改为表格展开行 + 复制按钮。**命令里刻意不带 `save`**，依据 `enforce_exec.py:38`「不 save，设备重启后端口必须自动恢复」——卡片若让人顺手 save，就把唯一兜底固化成故障了。复制用 `execCommand` 兜底，因为 `navigator.clipboard` 在 `http://内网IP` 下不可用，而那正是最需要这张卡的场景。
  - **新增采集静默失效横幅（N1-5）**：新接口 `GET /api/v1/collect/freshness` → `collect_health.freshness()`；前端页头横幅显示「已停 X · 最后成功采集 · 阈值 · N/M 台过期」。**不能用 `collect_stale` 事件代替**——那个判断只在「跑采集时」执行，采集真停了它自己永远不触发（实测停了 18 小时，库内一条未新增）。实测周期 **P=90 秒**（非默认 60），阈值 180 秒。
  - **★ 真机采集一轮（N1-1）**：`manual-20261027T023515203327`，77 台，97 秒，`task_run=725`，**74 成功 / 3 失败**。失败三台 `2797`/`2813`/`2878` 均为 `partial_walk`：私有 L2MAM 表 `1.3.6.1.4.1.2011.5.25.42.2.1.3.1.4` 单包超 15 秒未返回（2878 走 `56813` 空间）。
  - **★ 验收口径修正：「flap 下降」这个指标本身是错的。** `detection_events` 是追加表，历史事件永不减少——实测 `flap_total` 35130 → 35130 一条没动，但这不代表没修好。正确口径是**本轮新增 `mac_flap` = 0**（其余：`unauthorized` 230 / `uplink_only` 138 / `collect_stale` 77 / `skipped_protected` 56 / `no_policy` 26 / `skipped_cascade` 10 / `offline` 6）。⚠ 但这条证据是弱的：2797 本轮采集失败，FDB 仍是 18 小时前的旧数据，**它采成功之后必须再确认一次**。
  - **白名单定位率 658 → 671（72.2% → 73.6%）**，未定位 253 → 240。方向对但幅度很小，说明「定位不到」主要不是靠多跑一轮能解决的。
  - **`ledger_located` 817 → 780（-37）是预期行为，不是回归。** 来自 `settlement.py` 的自愈段（221–253 行）：位置指向非终端口时抹掉 `current_switch_id`。2797 的 `GigabitEthernet0/0/23` 在 02:44 标成 `uplink`，压在它上的 MAC 本轮被清空，正好 37 条——**这反而证明修正生效了**，只是体现在 `ledger_located` 而不是 `mac_flap`。
  - **★ 138 条 `uplink_only` 事件连是哪台都查不到**：实测 `switch_id` 全 `NULL`、`port_role` 全 `NULL`、`detail` 全空。运维看到「某设备在上联口、无法定位」却不知道该去查哪台设备——这条告警本身没有可操作性。`sightings` 里本来有 `switch_id`，`terminal_places` 滤掉后没往外传。
  - **★ 复算影响面：新鲜数据下风险翻倍。** 情景 A（现有策略全启用）下发 **0** 个；情景 B（再加每台一条 `switch` 级 shutdown）下发 **25 个口 / 15 台**，而评估时旧口径是 **11 口 / 8 台**。这印证了评估里「该值必须在新鲜采集之后重算」——用旧快照会低估一半。
  - **★ 候选里有 `3172`（名为 `test`）**：`192.127.241.27 / S5735S-S48T4X-A / snmp_l2mam`，`admission_exempt=0`，命中 `GigabitEthernet0/0/1`。**它正是评估里点名「不要拿它试点」的写实验机**，未排除就开 `apply`，第一轮会关一台实验机。
  - **清理策略表（N1-2）**：5 条 → 2 条（保留 `197`「演练-319-5」；`229` 改名 `演练-111-13`，原名是字面 `??????-111-13`，它关联真实 MAC `24:97:ed:1b:d3:29` 的阻断记录 81）；删 `198/199/220`。依据：198/199 与 197 同指 `319:5`、`created_at` 只差 2 分钟，三者对应的 `block_records` 64/65/66 打的是**同一个伪造 MAC `02:00:00:00:00:01`**（同一场演练连点三下）。验收：乱码名称 0、同端口重复 0 组。**有损之处**：`block_records.policy_id` 外键为 `SET NULL`，65/66 的 `policy_id` 变空（记录本身与命令仍在）；备份在 `block_policies_backup.json` / `block_records_backup.json`，ID 可直接 INSERT 回滚。审计已写 `policy.cleanup` / `policy.rename`。
  - **★ 发现：策略名称在设计上不可改**。`policies.UPDATABLE_FIELDS = ("action", "max_consecutive_false")` **没有 `name`**，所以「名称被 GBK 通道写坏」在现有接口下无解，只能一次性写库。待拍板：接受「建错名 = 删了重建」，还是把 `name` 加进可改字段。`scope_key` 5 条仍全 `NULL`，唯一约束依然形同虚设（D12）。
  - **★ 修 `scripts/netpulse.ps1` 的 `restart` 只停不起**（本次实测把自己搞挂了）：`Start-Process` 抛「已添加项。字典中的关键字:"HTTPS_PROXY"所添加的关键字:"https_proxy"」——Windows 环境变量名不区分大小写，而 PS 5.1 组装子进程环境块用区分大小写的字典，本机代理工具同时写了大小写两套。**异常发生在旧进程已停之后**，于是 `restart` = 服务中断。修法：启动前删掉小写版 `http_proxy/https_proxy/no_proxy/all_proxy`（大写版保留，Python 侧行为不变），并给 `Start-Process` 包 `try/catch` 明确报「旧进程已经停了，服务当前不可用」。
  - **★ 顺带发现 `P=90s` 但一轮采集要 97 秒**：若 beat 按时触发，每轮会被 `round_busy` 挡掉一半，实际周期变成 97 秒+，而 `offline_miss_rounds = ceil(aging/P)+1` 仍按 90 秒推算，离线判定与实际轮次脱节（当前方向偏晚、安全，beat 真跑起来需复核）。
  - **N1-3 真机 dry_run 阻塞**：现有 2 条策略均 `enabled=0`，指向的 `319:5`（mac_count=0）与 `111:13`（admin up / oper down）当前都无未授权事件，开 dry_run 只会得到空清单。已交付前置产出 `dry_run_candidate_list.json` / `.csv`（25 个候选口，含 IP / 固件 / 命令 / sendable）作为选试点的输入，真机演练待 **D10** 定范围。
  - 单测 **605 项全绿**（改动后实跑 11.6 秒）。前端 `node --check` 通过。

- **2026-10-27 10:42:36** **交换机台账加客户端分页（默认每页 20 行），去掉卡片左上角「已登记 77 / 77」**（`frontend/static/index.html`、`app.js`；纯前端改动，无接口与数据模型改动，`ENFORCE_MODE` 不受影响）。留档 `test/2026-10-27-switch-paging/`。
  - **排序必须从 el-table 移到 app.js，否则分页会把排序弄坏。** 列的 `sortable` 全改 `"custom"`，`@sort-change` 把 `{prop, order}` 交给新增的 `switchRowsSorted`，顺序是 **筛选 → 对全集排序 → 切页**（与白名单页 2026-10-26 同一套）。原因：el-table 的本地排序排的是传给它的 `data`，分页后 `data` 只剩当前页 20 行，排出来的只是「页内顺序」，翻页重排一次——看着像「点表头没反应」。本地排序用的 `:sort-by` / `:sort-method` 在 `custom` 下不生效，已删（比较规则统一进 `compareSwitchField`）；顶层 / 状态 / 探测时间 / 上次采集四列本来没有 `prop`，为此补了 `is_top` / `is_active` / `mac_source_checked_at` / `last_collect_time`。
  - **分页参数**：`switchPageSize=20`，页长选项 20 / 50 / 100 / 200（与白名单页一致）；筛选条件或页长一变回第 1 页；页码用可写 computed 夹回最后一页（停用一台或改大页长后，越界页会渲染成空表，看着像「数据没了」）。
  - **选择列加了 `reserve-selection`**：不加这个属性，翻页会把已勾选的行清空，「批量探测 / 标为顶层 / 不做准入」就变成只能对当前页生效。它靠 `row-key="id"` 记住跨页选中。
  - **去掉「已登记 77 / 77」**：卡片标题那个 `<template #header>` 整段删掉（里面只有这一句），计数改由分页条的「共 N 条」承担，一屏只留一处总数。
  - **验算过的细节**：`measureLedgerHeight` 把表格撑到视口下沿，新加的分页条在表格下方，不预留它就会被顶出视口——已把 `.table-pager` 的高度与上间距算进 `reserved`。
  - **验证**：新增 `test/2026-10-27-switch-paging/test_switch_paging.js`（加载真实 `app.js` + Vue 桩，不复制逻辑）**8/8 通过**，含「降序第 1 页首行是全表最大 IP」「筛选后回第 1 页」「页长改 50 后夹回第 1 页」；同期把 `test/2026-10-26-w3-3-whitelist-seed` 的 38 项重跑一遍仍全过。
  - **一个反面记录**：首次跑验证时挂在「正序首行应为 .2」，实际是 `.1`——**错在测试的期望值，不是代码**（造数据 `i=1..45` 对应尾段 `45..1`）。与仓库那条「数对不上先怀疑自己的口径」同型，已记进 NOTES。

- **2026-10-27 10:26:49** **交换机登记页去掉整段导语与「在册 N 台 · 筛选后 N 台」计数**（`frontend/static/app.js`、`frontend/static/index.html`、`frontend/static/app.css`；纯界面文案改动，无接口与数据模型改动，`ENFORCE_MODE` 不受影响，未连设备）。
  - **去掉导语**：`pageCopy.switches.lead` 置空，沿用 2026-10-26 白名单页的做法——模板是 `<p v-if="pageMeta.lead">`，空串就不渲染，不会留一条看不见的缝。原导语「只登记华为……采集和 LLDP 仍保留」是登记流程说明，而页面上「登记交换机 / 批量登记」两个按钮、台账各列与对话框里的提示已经把同一批规则分别说过一遍；标题下再放一整段，只会把天天用的台账往下推一屏。
  - **去掉计数**：删掉 `sw-actions` 里那个 `<span class="sw-tally">`，并连同 `.sw-tally` 的两条 CSS（含窄屏那条）一起清掉。**不留重复计数**：台账卡片标题本来就是「已登记 筛选后 / 全部」，没筛选时「在册 77 · 筛选后 77」是同义反复——与 2026-10-26 白名单页删「共 293 条 · 筛选后 293 条」同一条理由。
  - **刻意保留**：页头 `<h2>` 的「交换机」标题没删——它是页面标题，不是导语的一部分；若一并去掉，页头就只剩两个按钮。窄屏页头注释里原先指向 `.sw-tally`（写成「与 .sw-actions 的处理保持一致」）的半句已同步删除，避免注释指向已不存在的规则。
  - **验证**：`node --check frontend/static/app.js` 通过；从在跑的服务取 `/` 与 `/app.js`，`sw-tally` 已 **0 处**，旧导语只剩 app.js 里那条「为什么删」的注释（不渲染到页面）。

- **2026-10-27 10:16:53** **修 `scripts/netpulse.ps1` 的达梦前置检查：不再用 `Get-NetTCPConnection -State Listen` 判监听，改成真连一次 TCP**（纯脚本改动，无后端/前端代码改动；`ENFORCE_MODE` 不受影响，未连设备）。
  - **现象**：容器 `dm8-NetPulse` 明明在跑、`docker ps` 显示 `0.0.0.0:5236->5236/tcp`，但 `scripts/netpulse_manager.bat` 选「1 启动」被挡，报「达梦没有在监听 5236」。
  - **根因不在达梦，在判据**：本机 5236 的监听 socket 由 Docker Desktop(WSL2) 的 `wslrelay.exe` 代持，socket 集合持续在 `Listen` / `FinWait1` 之间变化（不过滤查得到 `::1`、`::`、`127.0.0.1` 三条，其中一条 Listen、一条空状态）。同一条 `Get-NetTCPConnection -LocalPort 5236 -State Listen` **连查 6 次得到 `0,1,0,1,1,1`**；用 Redis 6379 对照同样是 `0,1,0`。所以是「查 socket 表」这种判据自己在抖，不是端口真的没开。
  - **实际连通性没问题**：同一时刻 dmPython 走 `dm+dmPython://NETPULSE:***@127.0.0.1:5236` 连上并 `SELECT 1 FROM DUAL` 返回 1；`127.0.0.1:5236` 与 `[::1]:5236` 都能建 TCP 连接。`Test-NetConnection` 也回 True——**它做的是真连接，所以它判对了，`Get-NetTCPConnection` 判错了**。
  - **改法**：新增 `Test-TcpPort`（`TcpClient` + `BeginConnect` + 超时），`Test-Prereqs` 改用它探 `127.0.0.1:5236`；判据从「socket 表里有 Listen 行」变成「真的能连上」。错误提示同步改写，并补一句「容器在跑却报这条，先查端口映射与 IPv4 可达性，别急着重建容器」。
  - **验证（含反例）**：改后 `netpulse.ps1 start` 前置检查通过、应用起在 `127.0.0.1:8080`（HTTP 200）；对函数单独取用例：`5236=True`、`6379=True`、`9=False`、`8080=True`——**端口 9 判 False，说明没有把判据改成恒真**。
  - **边界（刻意没改）**：`Get-Listener`（应用自己的 8080）仍用 `Get-NetTCPConnection -State Listen`，因为它需要 `OwningProcess` 才能按端口找 PID 做 stop；应用是本机直绑、不经过 docker relay，实测稳定。以后若应用端口也走转发，这里要一并改成连接探测 + 进程查找。

- **2026-10-27 10:12:28** **新增进度评估与后续计划 `test/2026-10-27-progress-review/`（纯评估，无代码/库改动，未连设备）**。上一版计划 `test/2026-10-22-phase12-plan/` 的 W1–W5 对账后重排为 N1/N2/N3。`ENFORCE_MODE` 仍 `off`、5 条策略仍全 `enabled=0`。
  - **完成度实盘**：P0 约 90% / 一期约 98% / 二期约 78% / 三期约 5%；单测 **605 全绿**（本次实跑 12.9 秒）。
  - **★ 本次最重要的一条：上一版计划「白名单为 0 时直接 `apply` 等于大规模断网（65 台 × 5/轮 = 325 口）」这条红线的前提已经不成立，且理论值严重高估了实际风险。** 白名单已 0 → **911**（10-26 两批导入）；拿最后一轮的 210 条未授权事件过全部闸门（角色 `user` / 非豁免 / 固件入册 / 非 `suspect_cascade`）后，**可进入阻断的只有 11 个 (台, 口)、涉及 8 台交换机，按每台每轮上限 5 计第一轮最多关 11 个口**。拦截分布：无归属 113 / 整台豁免 56 / 非 `user` 17（uplink 16 + trusted 1）/ 级联疑点 10 / 固件未入册 3。**用理论上限做决策会得出「必须等数据完美才敢试」的错误结论。** 但该值**必须在新鲜采集之后重算**——那 113 条「无归属」很可能正是 flap 那批，修正生效后会落地，口数会上升。
  - **★ 所有 flap 相关数字都是旧的**：`2797 GigabitEthernet0/0/23` 标 `uplink` 的审计时间是**本地 2026-10-27 02:44**，而最后一次采集是**本地 10-26 16:33**（库内 `task_runs` 存 UTC `08:33:19`，换算后）。所以 `mac_flap` 1465 事件 / 581 MAC、113 条无归属、白名单定位率 72% **全部是修正前快照**，「标完 flap 预期清零」这个验收**至今没有证据**。跑一轮采集（约 1 分钟）即可结掉，已列为 N1-1。
  - **★ 策略表脏数据 + 唯一约束实际不生效**：5 条策略全 `enabled=0`、全 `scope=port`/`shutdown`，但 **4 条挂在同一个端口 319:5**（197/198/199 同名 `演练-319-5`，220 的名称在库里就是字面 `??-319-5`），另 1 条 229 名称为 `??????-111-13`——**字面问号说明创建时走了 GBK 丢失的通道（大概率 `.bat` / PowerShell 直传）**。更关键的是 `block_policies.scope_key` **5 条全为 NULL**，而 `enforce_plan.resolve_policy()` 的注释写的是「`scope_key` 唯一约束保证同一范围只有一条启用策略」——**SQL 里 NULL 互不相等，这条约束形同虚设，注释与数据现实不符**。功能上暂无害（取第一条），但列为待拍板 D11（清重建）/ D12（`scope_key` 是否补值），**定了再回写 V7 §5.2**。
  - **口径变化（不是缺陷，要记住，否则后人会当回归）**：端口总数 **2469 → 2485**，`+16` 是聚合口 `Eth-Trunk*` 建成行（10-26 修复的必然结果）；`unknown` **63 → 20**（59 口已标，剩余 20 个里 15 个是聚合口、5 个是物理 trunk 口，**本就该是 unknown**）。因此 `user` 口人工确认为 **166 / 2040**（待确认 1874，旧口径 1888）、**P1 = 627**（旧口径 634）。
  - **白名单缺口的方向与直觉相反**：911 条里 **253 条从未被定位**（台账无 `current_switch_id`），但白名单是**授权**——这 253 条的后果是**「放行了但看不见」（过宽），不是「会被误关」**。真正会关口的是另一批：近一轮 **210 个未授权 MAC 全部不在白名单**。两类不能混着谈，混着谈会把「过宽」当成「断网风险」去处理。
  - **采集已停 17.5 小时，且静默失效没有任何出口**：beat 未注册（`SNMP_COLLECT_ENABLED` 未设）、celery 未运行，只有 8080 的 web 进程在；`collect_stale` 累计 249 条，但**页面上没有任何地方会主动告诉人「数据过期了」**。本次复核 `webhook` / `smtp` / `notify` 仍**全仓零命中**，与 10-26 可靠性评估 §23 的缺口一致。
  - **接口总数与旧口径有出入**：现查 **55 个路由**（21 GET / 27 POST / 6 PUT / 1 PATCH），旧计划写 49 个。W5-3「与 V7 §8 逐条对照」仍未做，所以这 55 个里有多少该对外、有没有写接口误暴露，**目前没人核过**。
  - **计划重排为 N1/N2/N3，不是重新发明**：N1（0.5–1 人日，不碰设备）= 跑一轮新鲜采集 / 清策略脏数据 / `dry_run` 全网 1 轮 / 离线解除卡片 / 静默失效横幅；N2（4–6 人日）= P1 627 口逐台确认（**按 §六 真会阻断的台优先，不按口数排序**）/ 白名单 253 条三分法收口 / W2-3 事务拆分 / 单台 `apply` 试点（**建议 822，3 个口；仍排除 3172**）/ W5-1 / W5-3；N3（6–9 人日）= 分批扩量 5→15→30→65、误判与回滚演练、Webhook 外发、运维手册、三期立项。合计 **10.5–16 人日**，比旧计划的 16–25 天短，因为白名单与角色复核已完成大半。
  - **未回写 V7（有意）**：本次是评估，不产生新的设计结论。`scope_key` 与策略名问题待 D11（清重建）/ D12（是否补值）拍板后回写 V7 §5.2；`2797` 的 flap 验证要等 N1-1 跑完才有结论，届时回写 V7 §4.5。留档：`test/2026-10-27-progress-review/`（计划正文 + `status_snapshot.py` 只读盘点脚本 + `NOTES.md` 记了 5 个取数坑）。

- **2026-10-27 03:01:36** **新增 `scripts/netpulse_manager.ps1` + `netpulse_manager.bat` 服务管理交互菜单，移除被取代的排障备忘 `scripts/有用的脚本.txt`**（纯脚本变动，无后端/前端代码改动，未连设备）。`ENFORCE_MODE` 不受影响。
  - **起因**：原来 `scripts/有用的脚本.txt` 里的三条排障备忘（`netpulse.ps1 status/restart`、`server.err.log` 路径）散在一个文本文件里，没有一键入口。新脚本把它收敛成一个 PowerShell 交互菜单（启动/状态/重启/停止/前台/日志查看六选一），`.bat` 作为双击入口，菜单用 PowerShell 实现避开 .bat 中文编码坑。
  - **删除旧备忘是有意的**：新脚本菜单选项 6「查看最近日志」已经覆盖了「错误日志在 `server.err.log`」这条信息；旧文件内容（含 `server.out.log` 是访问日志的区别）实际已冗余。提交前未把这条区分合进新脚本日志说明里——后续若有人需要该区别，应在 `Show-Log` 输出处补一行注释。
  - **未做**：未替旧文件里那条信息做冗余保留；未改 `netpulse.ps1` 本体。

- **2026-10-26 17:05:18** **端口角色页新增「状态」列（shutdown / up / 无链路 / 未采集）；`suggest_role` 补第四条提示 `noconfig`**（`services.list_ports`、`running_config.suggest_role`、`app.js`、`index.html` 改动；留档 `test/2026-10-26-port-shutdown/`）。`ENFORCE_MODE=off`，只读库、未连设备改配置。
  - **起因**：上一轮剩下的 329 条 `mac_flap` 全指向 `2797 GigabitEthernet0/0/23`。用户判断「这个口没配置参数，应是误插了一根网线，或曾用作 trunk 后弃用去掉了配置但没拔线」，要求给处理办法，并在端口角色页加一列 shutdown 状态。
  - **查出来的结论要改方向：这个口不是废弃口，是 2797 现在唯一的上联，不能关。** 证据链：① 2797 `GE0/0/24`（if29）有完整 trunk 配置、`allowed_vlans = 189 to 191 241 300 to 301`，但 **`oper=down`、`mac_count=0`**；② 23 口 `link_type` / `access_vlan` / `allowed_vlans` **全 NULL**、`admin=up/oper=up`、**345 个 MAC**；③ LLDP 对端是 853 `241.37|17-2#_ZL` 的 `GE0/0/1`，它的 `allowed_vlans` 与 2797 的 24 口**逐字相同**、`role=downlink`、853 又从自己的 `GE0/0/24` 上行。⇒ **线从 24 口挪到了 23 口，trunk 配置留在 24 口**。23 口是出厂默认 hybrid（PVID 1），所以进来的 345 个 MAC 全是 VLAN 1 的，而那 10 个 VLAN 190/191 的 access 终端很可能现在出不去——这不是白名单定位问题，是一台接入交换机上的业务断点。
  - **处理办法（写在 NOTES，未代做）**：A 把线插回 24 口（配置现成，风险最低），确认业务恢复后**再**关 23 口并写 `description` 防呆；B 不能去现场就把 24 口的 `port link-type trunk` + `allow-pass vlan 189 to 191 241 300 to 301` 搬到 23 口，**放行列表照抄、不许凭印象写**，搬完再关 24 口。**任何情况下都不能先关 23 口**：管理面（VLAN 1 untagged）很可能也在上面，关掉只能上 console。改完配置把 23 口标 `uplink`，剩下的 329 条 `mac_flap` 预期清零。
  - **「状态」列一格给两个状态，不给两列**：`shutdown`（管理态 down）/ `up`（管理 up + 运行 up）/ `无链路`（管理 up 但物理不通）/ `未采集`（`last_poll_time` 空）。只显示 `admin_status` 会漏掉「线还插着、口也没关、只是没人配过」这一类——2797 这个口正是这一类。`last_poll_time` 必须一起给：`set_port_role` 能在采集之前建行，那种行的 `admin_status` 是模型默认值 `up`，不区分就把「没采过」画成「up」。
  - **`suggest_role` 第四条分支 `noconfig`**：原来三条分支都要求 `link_type` 有值，于是「没配置但活着」的口在建议列上完全隐形（角色列只写「未确认」、链路列只写「未写明」，都不刺眼）。新增 `if not link_type and (suspect or mac_count > 5)` ⇒ `reason='noconfig'`，**`role=None`，只给提示不选边**（朝上朝下要看拓扑）。前端文案带上 MAC 数与对端，并给一个动作（「这根线该不该在」）。这类口同时不进「标为用户」候选——不是怕被阻断（下一轮 `suspect_cascade` 会挡），是别把级联疑点刷成噪音。
  - **没动的两处，都是刻意的**：没有替用户改设备配置、也没改这台交换机的 `role`（换线还是搬配置是现场决定，改错方向是把唯一出口关掉）；`enforce_plan.is_access_port()` 没加新判据（`guard.chosen_action` 已经用 `suspect_cascade` 拦截，`role != "user"` 本来也不可阻断，再加是重复）。
  - **测试**：后端全量 **605 通过**（改前 602，新增 3：`PortStatusViewDmTests` 2 条、`test_blank_link_type_with_many_macs_is_flagged` 1 条）；新增 `check_port_status.js` **13** 条（真跑 `portStatus` / `suggestionText` 两个函数，不是文本匹配）；页面结构 **16**、页面逻辑 **38**、`check_port_guard.js` **3** 全部不变。
  - **已知缺口（写在 NOTES，未做）**：「一对 trunk 两端放行列表一致、但一端 down 一端 up」这个模式系统里没有任何提示，本次是人肉比对 `allowed_vlans` 看出来的。库里有全部输入，可在端口角色页顶部加一条提示条，不影响判定。

- **2026-10-26 16:41:57** **修「白名单里很多设备的『所在交换机 IP』写成汇聚/网关交换机」——根因是聚合口（`Eth-Trunk<N>`）从来没进过端口表**（`netpulse/portname.py` 新增、`collect_columns` / `collect_worker` / `settlement` / `collect_store` / `enforce_plan` / `app.js` 改动、V7 §4.5 补写；留档 `test/2026-10-26-location-aggregate/`）。`ENFORCE_MODE=off`，两轮真机采集只读设备 + 写库，77/77 成功。
  - **根因（不是角色标错，是这一类口连行都没有）**：`port_kind()` 只认物理口名，`Eth-Trunk1` 被判 `skip` ⇒ `switch_ports` 里没有这一行 ⇒ `settle` 读到 `role='unknown'` ⇒ 它的「非上行口」判据（当时只看 `role in ('uplink','downlink')`）把它当成**终端接入口**。活体 walk 取证：2895（`241.254|XH-HX|KeBao`，`is_top=1`）`ifIndex 42 = Eth-Trunk1`，FDB 里 **218 条 MAC** 落在它上面；全网点 6 台交换机、**290 条 MAC** 落在未登记的聚合口上（406/818/819/2894/2895/3173）。
  - **为什么错值能停一周**：`mac_flap` 分支刻意「不改 `current_port_*`」（不知道在哪时不能瞎写），而「接入口 + 干道两处都看到」恰好每轮都判 `mac_flap` ⇒ **写过一次的错值不会被任何后续轮次覆盖**。修复前白名单 **102 条**落在汇聚机（其中 98 条在干道上），`mac_flap` 累计 34227 条 / 838 个 MAC。
  - **三件事缺一不可**：① **聚合口进端口表**（`port_kind` 新增 `aggregate`，`_update_ports` 建行），`role` 仍是 `unknown`——**「采集可以给出建议，但不能写 `role`」没有松动**，建行只为让名字存在；② **判定层按名字排除**（新增 `netpulse/portname.py::is_aggregate_port`，`settlement.is_terminal_place(role, port_name)`），**不新增 `role` 取值**；③ **错值自愈**（当前位置指向非终端口 ⇒ 清空 + `device_location_history(change_type='unlocated')`，`persist_round` 加 `location_cleared` 分支——清空不能用 `None` 表达，那在那边是 `mac_flap` 的「别动旧值」）。
  - **顺手补的两处**：`management` 也纳入「不是终端位置」（`MEth0/0/1` 上的 MAC 原先会被写成终端位置）；`enforce_plan.is_access_port()` 对聚合口一律 `False`（`Eth-Trunk` 的 `link_type` 我们从来没采过，原来的 trunk 判据对它完全失效；这是第二道保险，不是唯一一道）。前端聚合口不进「标为用户」候选，建议列显示「聚合口：N 个 MAC，不做准入，也不作终端位置」。
  - **实测（16:31 与 16:33 连跑两轮）**：白名单落在汇聚机 **102 → 5 条**（剩下 5 条逐条核对都是 2895 自己 `GE0/0/1~16` 上真实接入的终端），落 `uplink`/`downlink`/`management` **2 → 0**，落未登记端口 **100 → 0**，`mac_flap` **574 → 329** 条/轮；位置历史 `move` 105 / `unlocated` 86。抽样：`bc:5e:33:c3:be:78` 2895→**407 `GE1/0/8`**、`24:97:ed:1b:d8:02`→**2890 `GE0/0/11`**、`24:32:ae:e4:6a:7b`→**2889 `GE0/0/2`**。
  - **剩余 329 条 `mac_flap` 已定位到另一个成因，且不是代码问题**：`2797 241.51|17-2#_BZJ3` 的 `GigabitEthernet0/0/23`，`role=unknown` / `link_type=NULL` / **`mac_count=345`**，LLDP 对端是 853 `GE0/0/1`（在册）——一个没标角色的上联口。**本次没有替用户改这个 `role`**（哪个口朝上朝下是现场事实，判错的方向是把该阻断的口放过）；端口角色页标 `uplink`/`downlink`，或点一次「按 LLDP 梳理上联和下联」即可，标完预期 `mac_flap` 降到接近 0。
  - **测试**：后端全量 **602 通过**（改前 592，新增 10：`TerminalPlaceTests` 6 条、`port_kind` 聚合口 1 条、`enforce_plan` 聚合口 1 条、达梦往返 2 条）。顺带修了达梦夹具一个真缺陷：`_wipe` **从来不清理 `device_location_history`**，同一个 MAC 连跑两遍会攒出双倍历史行。页面 16 / 38 不变，新增 `check_port_guard.js` 3 条。
  - **已知影响**：端口表会多出 16 行 `Eth-Trunk`（`role=unknown`、`mac_count` 是干道上的真实 MAC 数，端口页会显示，这是有意的可见性）；`unlocated` 是 `device_location_history.change_type` 的新取值，没有代码按它分支。

- **2026-10-26 16:08:33** **白名单列表两个列名去掉「最近」**（`frontend/static/index.html`，纯文案改动，无逻辑变化）。`ENFORCE_MODE=off`，未连设备。
  - `最近交换机 IP` → **`所在交换机 IP`**，`最近端口` → **`所在端口`**。
  - **改的理由不是措辞偏好，是它和数据的语义对不上。** 这两列取的是 `device_ledger.current_switch_id` / `current_port_name`，即**当前**定位结果、每轮采集覆盖写；系统里**没有历史位置表**。写「最近」会让人以为旁边还留着一条轨迹，进而去问「上一台交换机是哪台」——这个问题现在答不了。空值也因此是「从没定位成功」，不是「最后一次没采到」。
  - **列宽不用动**：`所在交换机 IP` 与 `最近交换机 IP` 同为 5 字 + 空格 + `IP`，`所在端口` 与 `最近端口` 同为 4 字，`min-width` 130 / 170 保持不变，不会新出现截断。
  - 同步改了三处会误导后来人的旧提法：`index.html` 里两处解释「终端 IP 与交换机 IP 是两件事」的注释、`app.js` 里 `compareIpText` 的注释与表单字段说明。
  - 结构校验新增 1 条（15 → **16**）：断言两个 `label` 精确等于新列名，并断言 `label="最近交换机 IP"` / `label="最近端口"` 不再出现——**改回去就会红**。页面逻辑仍 **38**。

- **2026-10-26 16:03:41** **新增 V7 §二十三「可靠性与失效影响面」**（纯代码/文档核对，无改动、未连设备）。评估留档 `test/2026-10-26-reliability-evaluation/`。
  - **要留下的是这条结论，不是那张表**：**本方案所有失败路径都单向收敛到"不动手"**——采集失败/丢弃/超时/熔断 ⇒ `miss_rounds` 不增不减；Redis 不可用 ⇒ 读可降级、**写必须拒绝**；锁续租失败 ⇒ 停止写设备；角色不是 `user` / `unknown` / cascade / trunk / 端口名不匹配 / 固件不在白名单 ⇒ 一律只写 `detection_events` 不下发。所以**NetPulse 挂了不会误伤网络**，副作用是"少做"。
  - **爆炸半径有硬上限**：`checks.MAX_BLOCKS_PER_SWITCH_PER_ROUND = 5`，单台单轮最多 5 个阻断决策，超出只写 `skipped_quota`。另外两道自动停火：误判连续 3 次（可被策略 `max_consecutive_false` 覆盖）自动把端口标 `enforce_suppressed`（**只改端口不改策略动作**），以及人工的 `enforce_suppressed`。
  - **组件挂掉矩阵八行里"对网络数据面"全是 0**。唯一真实影响面是**挂之前已 `shutdown` 且未解除的端口**（解除入口不可用），恢复两条路：**SSH 手工 `undo shutdown`**（必须用 §5.6 第 ⑥ 条的设备视图端口名，407 要短名 / 2815 要全名）或**重启该交换机**——§15.4 已动态验证「不保存配置 ⇒ reboot 后端口精确回到基线」，这是最强兜底，也是阻断任务一律不许 `save` 的理由。
  - **本次找到的最大缺口：静默失效没有主动出口。** 超 `2 × P` 会写 `collect_stale`，前端也有「采集过期」文案，但**全代码库 grep `webhook` / `smtp` / `notify` / `notification` 零命中**——只有人主动打开告警页才看得到。与 §4.3「成功的空表静默把在线终端打成离线」同族：**错在没人看见，不是没记录**。
  - **三个缺口（按性价比）**：① `block_records` 每行给「离线解除卡片」（恢复命令原文 + 交换机 IP + 设备视图端口名 + 「未保存配置，重启可复原」），只在展示层改动，把"NetPulse 挂了但端口还关着"从事故降级成手册操作；② 静默失效加主动出口（至少页头横幅，任一设备超 `2 × P` 即显示）；③ 二期投产前用 `dry_run` 复核 `enforce_suppressed` 与 8 条固件白名单在 `apply` 下真的生效。
  - **与 §二十二 互相印证**：旁路架构下"NetPulse 挂了"对网络面影响恒为 0；改成 RADIUS 判决型后同一个"挂了"变成全网新接入被拒。**这条要留在文档里，否则后人会把"轮询慢、要等 P 秒"当成纯缺点，进而换一个把故障面放大到全网的方案。**

- **2026-10-26 15:52:25** **新增 V7 §二十二「为什么不引入 802.1X / RADIUS 判决型改造」+ §1.6 补 FreeRADIUS 行**（纯文档定案，无代码改动、未连设备）。评估全文留档 `test/2026-10-26-8021x-evaluation/`。
  - **起因与定案**：用户问「现在全靠轮询，能不能引入 802.1X 让交换机主动上报」。定案是**可以接，但不按"用主动上报替掉轮询"做，更不按"让 RADIUS 判决能否接入"做**。不做 L2（MAB+动态 VLAN）/ L3（完整 802.1X）；若要动只做 L1（MAB-as-event-source），且必须过 §22.5 三条闸门。
  - **§22.1 概念纠正（这条不记，后人一定再问一遍）**：**802.1X 不上报任何东西，RADIUS 才上报**。交换机在 802.1X 里只做中继与强制执行；真正送事件的是 `Accounting-Request`（RFC 2866）。所以「让交换机主动上报」= **NetPulse 自己变成 RADIUS 服务器** = 从旁路观测改成串联在接入路径上，撞 §二十 第 4 条「不引入第二套协议栈或代理」。
  - **§22.2 是最要紧的一条，也是"轮询不是技术欠债"的根据**：本方案判定核心是**缺席证明**不是出现检测——`miss_rounds` 证明的是**完备性**（某 MAC 连续 N 轮不在任何表上），完备性只能由全网成功快照给出。Trap 走 UDP 会丢、RADIUS Accounting（UDP 1813）的 Stop 也会丢，拔网线/断电时 Stop 根本不发。**故引入任何上报机制后轮询都不能停**，能加速的只有"出现"这一半。另外「想要精确变化时刻」已有答案：§4.3 的 `ifLastChange` 给 0.01 秒精度且不依赖 Trap。
  - **§22.3 收益边界写死**：**MAB 不会让识别更可信。** MAB 的键是 MAC，本方案的键也是 MAC——同一份不可信的证据。L1 唯一增量是"更快知道"。不许把 L1 包装成安全能力增强。
  - **§22.4 不做 L2/L3 的六条判据**：① 违反不可回退约束第 ① 条（未认证＝默认阻断，且比 `shutdown` 更彻底：连告警都产生不了）；② 会把采集链路自己废掉（未通过者不进 MAC 表，§4.3 主通道失去输入）；③ **本现场实测反例**——2894 `GE0/0/30` 下挂非网管 PoE 交换机 `DS-3E0510P-110W-E` + 6 个摄像头，华为文档要求中间二层交换机做 EAPOL 二层透传，**非网管交换机配不了 ⇒ 6 个摄像头直接掉线**，而它正是 §5.1 拍板保护的对象；④ 可用性——RADIUS 挂＝全网新接入被拒，逃生＝放行＝NAC 失效，且华为 V600R022C00 文档明写"某些客户端新上线时无法拥有逃生权限"，而本方案 §2.4 连 Redis 抖动都要停下发；⑤ 白名单当天才 293→910、1888 个 `user` 口待确认，L2/L3 误判代价是"这栋楼上不了网"且无恢复入口；⑥ **NAC 统一/传统模式切换在 V200R007C00 及之后会自动保存配置并重启**，本现场 12 种固件里 11 种在此范围，另 407 是 YunShan OS 不是 VRP 且无 access 口。
  - **§1.6 补 FreeRADIUS 行**（按 AGENTS.md「发现该表没有但功能相关的成熟项目要按同一口径补进」）：服务器 **GPL-2.0-or-later**、客户端库 BSD、`libradius` LGPL-2.1（freeradius.org 组件说明 / OIN Linux System Definition / Wikipedia 三处一致）⇒ 按 GPL 边界**不作依赖、不拷源码**，只借 Accounting 状态机与 `Calling-Station-Id`(31) / `NAS-Port-Id`(87) / `Framed-IP-Address`(8) / `Acct-Terminate-Cause`(49) 四个属性语义（RFC 2866 / RFC 3580）。§1.6 自写范围那段后追加了 RADIUS 三选一落点：PacketFence 不采用（判决型、方向相反）、FreeRADIUS 只借语义、Cisco ISE / FortiNAC / ClearPass 只作完整形态对照不作依赖。
  - **§22.6 前置必测项（实测前不得写成确定值）**：12 种固件各自的 NAC 模式与 MAB 支持度、Accounting 是否带 `Framed-IP-Address`、`NAS-Port-Id` 端口名格式是否符合 §5.6 第 ⑥ 条（407 要短名 / 2815 要全名）、`authen-server-down` 逃生的实际生效范围。**潜在收益也标为待实测**：若带 `Framed-IP-Address`，可补 §5.3.1 里 286/293 条 IP 靠 `l3_reverse` 反查的短板；主机名 0/930 也可能从 DHCP snooping 绑定表补上——两条都不得先写进设计。

- **2026-10-26 15:44:12** **按 `mac.csv` 把白名单从 293 条扩充到 910 条，并给已有记录补全资产字段**（纯数据操作，无代码改动）。`ENFORCE_MODE=off`，未连设备。
  - **输入**：`mac.csv`（GBK 编码，917 数据行，9 列恰好覆盖白名单全部人工属性：`MAC地址 / 主机名 / 设备名 / 类型 / 设备型号 / 部门 / 位置 / 备注 / 资产编码`）。
  - **清洗结果**：1 行 MAC 非法（行 385 `30of-0e00-2230`，`o` 疑为 `0`，与上一轮同一行）→ 跳过待确认；6 组同 MAC 重复行按「逐字段取第一个非空」合并 → **910 个唯一 MAC**。
  - **比对**：910 中 **293 条已存在**（正是上一轮 W3-3 导入的那批，`source=manual` / `status=active`），**617 条新增**；库内有而 CSV 没有的 **0 条**，即上一批是这次名单的真子集。
  - **已有 293 条：只填空，不覆盖非空。** 共补入 **951 个字段值**（`device_name` 269 / `device_type` 273 / `device_model` 169 / `location` 93 / `remark` 57 / `department` 34 / `hostname` 28 / `asset_code` 28）。**冲突 0 条**——没有任何已有值会被 CSV 改掉，所以「不覆盖」这条规则本次没有造成数据丢失，属于纯增益。
  - **新增 617 条**：`source=manual`、`status=active`、`bind_type=global`，与既有记录同一口径；`owner` 不填（CSV 无此列，293 条旧记录上的 `owner='W3-3 用户名单 2026-10-26'` 保持不动，那是上一批的批次标记而非真实使用人）。
  - **实现走 service 层**（`create_manual_whitelist` / `update_manual_whitelist`），单事务、失败整体回滚；审计操作者 `asset-import-20261026`，写入 **`whitelist.create` 617 条 + `whitelist.update` 293 条**，0 失败。
  - **安全含义要写清楚**：白名单是**准入授权**，不是资产台账。这次操作等于把放行范围从 293 台扩大到 910 台；名单里 617 台是新面孔，其中一部分在台账里尚未定位（上一轮统计的 D 档「台账未定位」与 C 档「台账查无」就落在这一批里）。
  - 复核：库内 **910** 条（`manual`/`active`/`global` 三项全数一致），字段填充率 `device_name 85% / device_type 78% / device_model 69% / location 25% / remark 19% / hostname 15% / department 5% / asset_code 5%`，与 CSV 去重后的统计逐项吻合。回归后端 **592**、页面逻辑 **38**、结构校验 **15** 全绿（无代码改动，用于确认既有测试不依赖库内条数）。
  - **2026-10-26 16:01:51 补正**：行 385 的 `30of-0e00-2230` 经用户确认应为 `300f-0e00-2230`（`o` → `0`），已按 `30:0f:0e:00:22:30` 补入，主机名 `MES035`（该行除主机名外其余 8 列皆空）。白名单 **910 → 911**，审计 `whitelist.create` **617 → 618**，带主机名的记录 **142 → 143**。同一 MAC 的变体先前已核对不在库中，未产生重复。6 组同 MAC 重复行的「逐字段取第一个非空」处理经用户确认保留。

- **2026-10-26 14:56:52** **白名单列表加「主机名」列**（`sql/dm8/015_whitelist_hostname.sql` + `models.py` + `checks.py` + `services.py` + 前端三件）。`ENFORCE_MODE=off`，未连设备。
  - **是人工字段，不是台账字段。** `device_ledger.hostname` 虽然存在，但建库至今 **930 行全为 NULL**，且 `collect_store.py` 明确声明不写它（那里写的是「由 IP 采集通道与人工维护」——而终端主机名的采集通道至今没接）。交换机 ARP 表只给 MAC↔IP，要拿终端主机名必须接 DHCP lease / DNS PTR / NetBIOS 其中一条，三条都不在当前范围。
  - **因此不做「台账回落」**（不像 `ip_address` / `last_switch_ip` 那样从 `device_ledger` 现查）。关键不是少一次 JOIN，而是：一旦回落，编辑弹窗里是空框、列表上却有值，用户会以为「保存没生效」。等终端主机名采集真正落地时，按 IP 那套（`hostname` + `hostname_source` 两个字段）重构，不先埋半截。
  - **与 `device_name` 是两个字段，不合并不互相覆盖**：主机名是机器自报的名字（`FIN-PC-003`），设备名是运维起的名字（「三楼财务打印机」）。新增单测 `test_hostname_and_device_name_do_not_overwrite_each_other` 守这条；`CHAR_CAP` 加 `hostname: 100`（→ `VARCHAR(300)`，本实例按字节计），超长 `400`。
  - **空值不加 `—`**：`—` 是给采集观测列（IP / 交换机 IP / 端口）用的，那里空白会被误读成「没采到」；人工字段和设备名 / 型号 / 位置一样留白。
  - 列序插在「IP 地址」与「设备名」之间；搜索框提示「设备名 / 型号」改为「主机名 / 设备名」，输入框 400 → **440px**（加一个词后「资产编码」的「码」被截掉——**提示被裁只能靠截图发现**，第二次踩同一个坑）。

- **2026-10-26 14:41:08** **首页给 `app.js` / `app.css` 的引用加文件时间戳**（`backend/netpulse/httpapi.py` + `backend/tests/test_app.py`）。`ENFORCE_MODE=off`，未连设备。
  - **起因是一个「改了但看不到」的报告**：白名单加「IP 地址」列后用户刷新仍然看不到该列。核对结果是服务端全对（`curl` 拿到的 `index.html` 里有这一列、`app.js` 导出了 `ipHint`、接口 15/15 条都带 `ip_address`），问题在浏览器侧。
  - **`no-cache` 管不了「根本不发请求」**：它只保证「请求了就必须回源校验」，而已打开的标签页、前进/后退、恢复会话都不发请求，页面上跑的仍是几小时前的 `app.js`。这类「新旧两代文件配在一起」的故障还不是空白报错——模板引用的属性不存在，整块 section 可能直接渲染失败。
  - 做法：`GET /` 与 `/index.html` 改为读盘后把 `"/app.css"` `"/app.js"` 改写成 `?v=<文件 mtime>` 再返回。文件一改 URL 就变，浏览器没有新 URL 的副本，绕不过去。
  - **`/vendor/` 下的引用不动**：第三方库是锁定版本，跟着时间戳走等于每次都全量重下，把长缓存的意义抹掉。单测守这条边界。

- **2026-10-26 14:35:22** **白名单列表加「IP 地址」列**（`backend/netpulse/services.py` + 前端三件）。`ENFORCE_MODE=off`，未连设备。
  - **数据来源是台账，不新建列**：`device_ledger.ip_address`，随 `list_whitelists` 的现有 `LEFT JOIN` 一并取回。IP 与「最近交换机 IP / 端口」同属采集观测事实，白名单上存副本必然与台账分叉——沿用 §2.4 的单一真相原则。
  - **附带 `ip_source` / `ip_observed_at`，前端做成悬浮提示**：IP 的可信度不是均质的。`snmp` = ARP 采自终端所在的那台交换机（最硬）；`l3_reverse` = 从别的三层交换机 ARP 反查来的，地址可能已经漂给别人。看到对不上的 IP 时，这是判断该不该信的第一条线索。**放悬浮而不是单开一列**：绝大多数行不需要看它。
  - **列序 `MAC → IP 地址 → 设备名`**：终端 IP 与「最近交换机 IP」同一行并排最容易看错，所以一个叫「IP 地址」、一个叫「最近交换机 IP」，且终端 IP 紧贴 MAC——「这台是谁」和「它叫什么地址」是同一个问题的一半。
  - **排序按每段数值比**（复用 `compareIpText`，与交换机 IP 同一条规则）：字符串序会把 `.10` 排到 `.9` 前面，那样「按 IP 找邻居」就不成立。空 IP 当空串比、正序时聚在最前，显示 `—`。
  - **关键词搜索覆盖终端 IP**：输一段地址，终端 IP 与最近交换机 IP 两列都会命中。搜索框 340 → 400px——提示里加了 IP 之后 340 会把「/ 资产编码」截掉半截。
  - **`PATCH /whitelists/{mac}` 拒绝 `ip_address` / `ip_source` / `ip_observed_at`**（`WHITELIST_IMMUTABLE_FIELDS`）：观测事实人改不了，收进来就会出现与台账分叉的副本。
  - **真实数据**：293 条白名单里 **289 条有 IP**（`l3_reverse` 286 / `snmp` 3 / 无 4）。也就是说这列不是装饰——现场 98.6% 的行能直接看到地址。
  - **回归**：页面逻辑 **32 → 37 通过**（新增 IP 数值排序、空值聚前、`ipHint` 文案与空值、`.100` 只由终端 IP 命中）；结构校验 **8 → 11 通过**（列存在与列序、`sortable`/`ipHint`/`—` 绑定、提示文案）；后端 **588 → 590 全绿**（新增 `test_list_derives_terminal_ip_from_ledger`、`test_patch_rejects_ip_keys`）。

- **2026-10-26 14:22:03** **白名单页去掉重复标题：删掉卡片标题栏，「加入白名单」回到页头右侧**。纯前端（`index.html` / `app.css`），`ENFORCE_MODE=off`，未连设备。
  - **问题**：页头 `h2` 已经是「白名单」，卡片标题栏又写一遍「白名单」，两个同名标题直接上下叠着。这页只有一张卡，所以卡头既不区分区块、也不提供计数（计数在分页条），**它唯一实际作用就是给按钮找个位置**。
  - **为什么当初会这么放**：上一轮把按钮从独立动作条挪进卡头时，理由是「挂在页头会被读成整页开关」。这条顾虑在只有一张卡的页面上不成立——这个按钮事实上就是全页唯一的写入口。另外 `.page-head` 一直是 `justify-content: space-between` 两栏布局，右侧槽从来没被用过，本来就是留给页面级动作的。
  - **做法**：按钮移到页头右侧，加类 `.page-action`，`v-if="page === 'whitelists'"` 收窄到本页；整条 `<template #header>` 与 `.card-head` 样式一并删除，卡片直接从查询条件开始。**空表时按钮仍可用**（按钮在页头，不受 `v-else` 影响），空表文案补上入口指引。
  - **其余页面不动**：`告警 12`、`审计 89`、`终端 46` 这些卡头带计数，还在提供信息，删掉是丢东西。
  - **窄屏**：页头竖排时按钮用 `align-self: stretch` 铺满一行（`width: 100%` 也可行——`el-button` 自带 `border-box`，实测两者同宽；选 stretch 是因为它不经过盒模型，将来改 padding 不会横向溢出）。实测：`btn 456.0px [24.0..480.0] | head 456.0px | viewport 504 | box border-box | alignSelf stretch`。
  - **净收益**：少一条 52px 横栏，标题与查询条之间不再隔一层；一屏只剩一个「白名单」。
  - **回归**：页面逻辑 **32/32 通过**；新增 `test/2026-10-26-w3-3-whitelist-seed/check_page_structure.js` **8/8 通过**（标签闭合、白名单区块无 `#header`/`.card-head` 残留、`openWhiteAdd` 全模板只绑定一次且落在 `.page-head` 内、空表入口仍在）；后端无改动（仍 588）；无头 Edge 1440 / 430 两档截图目视确认。

- **2026-10-26 14:10:26** **白名单页体验调整（5 项）：去页头阶段文案、默认页长 50→20、「加入白名单」移入卡片标题栏、删掉标题栏重复计数、筛选条数挪到「重置」后并改为按需显示**。纯前端，`ENFORCE_MODE=off`，未连设备。
  - **去掉的两句都是阶段说明，不是操作提示**：「状态只有启用和停用」界面上筛选下拉和状态标签已经在说；「一期只做全局绑定」是路线图用词，对操作者没有可执行信息。**但「全局生效」这条是真实的安全提示，不能一起删**——所以把它挪进「加入白名单」对话框顶部：页头是对**浏览**的人说的，而浏览没有风险，真正有风险的是按下「加入」那一刻。措辞落到后果上（「在任意一台交换机的任意端口都放行，不只是这一台」）。
  - **`一期 · 只登记` 是全站公用标签（在 `page-head` 里，不在白名单区块内），本次一并去掉**，因此所有页面的页头都不再有这个标签。如果只想在别的页面保留，需要改成按页开关——当前判断是没有保留价值（它是阶段标记，不是运行态信息）。
  - **默认页长 50 → 20**：判据是「一屏一页」。50 行 × 约 40px ≈ 2000px 必然要滚，分页的意义本来就是「一屏一批」，要滚就白分了。页长选项仍是 20/50/100/200。
  - **「加入白名单」从独立动作条移进卡片标题栏右侧**。原来那行 `sw-actions` 只有这一个按钮、独占一行；移进来省约 44px 首屏，同时把「这是这张表的写入口」这层意思表达出来——挂在页头会被读成整页动作。
  - **删掉标题栏「白名单 293 / 293」**：与分页条「共 293 条」重复，而且两处一旦不一致（截断或筛选）会让人以为是两个不同的总数。
  - **「共 293 条 · 筛选后 293 条」改为「筛选出 47 / 293 条」并挪到「重置」后，且只在有筛选时出现**。没筛选时它就是分页条那句的复制品——刚删掉一处重复，不能在工具条里加回来。给的是**比例**而非两个并列数字，避免读成「47 加 293」。
  - **顺带修一个空段问题**：`pageMeta.lead` 为空时 `<p>` 会留下带下边距的空元素，标题与卡片之间多一条看不见的缝，已加 `v-if`。
  - **回归**：页面逻辑 **32/32 通过**（新增默认页长 20、末页余数 17 行、筛选条数按需显示三项断言；页长变更后页数/序号断言同步改为 7 页 / 第 3 页从 41 起）；后端单测 **588 全绿**（本轮无后端改动）；JS 语法、Vue 模板编译、HTML 标签闭合、区块结构断言全过。

- **2026-10-26 13:58:27** **白名单页改造成常规查询列表：表格上方查询条件、表头正/反排序（作用全集）、跨页连续序号、分页；后端补 `GET /api/v1/whitelists?limit=N`**。`ENFORCE_MODE=off`，未连设备。
  - **为什么**：293 条一屏排下来，现场要做「按状态筛出停用的」「按资产编码找某一台」「按交换机 IP 看这一台接了哪些终端」，全靠肉眼滚。原来的页面连序号和分页都没有。
  - **筛选 / 排序 / 分页全在前端做，不新增查询接口**：几百条规模下一次全量取回，本地切页和搜索是零延迟；服务端分页会变成「每敲一个字回后端一次」。代价是「筛选只作用于已载入部分」，所以撞到上限必须显式告警——**静默的筛选比没有筛选更危险**（看上去筛的是全集）。
  - **三步顺序不可换：先筛 → 再对全集排序 → 最后切页**。列上写 `sortable="custom"`，**不能交给 el-table 自己排**：它只排当前页那几十行，翻页后重排，表现就是「点表头没反应」。`sort-orders` 只给正 / 反两态，取消排序的唯一入口是「重置」（第三态回到入库顺序，与「取消 = 重置」语义冲突）。
  - **`limit` 参数夹到 `1..5000`，非整数 `422`**（不静默回落默认值）。服务层默认上限 1000 → 5000 并抽成常量。真实数据实测：默认 293、`limit=20` 严格等于全量前 20、`limit=0` 夹到 1、`limit=999999` 夹到 5000、`limit=abc` → `422`、未登录 → `401`。
  - **分页做成可写 `computed` + 夹子**：停用一条或把页长改大后 `page` 会越过总页数，越界页渲染成空表，看上去像「数据没了」。条件一变、排序一变、页长一变都回第 1 页。序号**跨页连续**（第 2 页从 51 开始）。重置要同时清四个条件、`clearSort()` 清表头箭头、回第 1 页。
  - **新增页面级验证手段**：`test/2026-10-26-w3-3-whitelist-seed/test_whitelist_list.js` 用最小 Vue 桩**直接加载线上 `app.js`** 跑 30 项断言（默认序、跨页序号、越界夹取、关键词跨字段、四类筛选、排序作用的范围、IP 按数值段比、并列按 id 兜底、重置、空数据与边界），**测的是生产那份代码而不是影子副本**，避免「复制一份逻辑单独测」那种自欺。**30/30 通过**。
  - **后端单测 587 → 588 全绿**（新增 `limit` 截尾语义：列表按 `id DESC`，`limit` 只截尾不截头——否则「刚加完的白名单看不见」）。

- **2026-10-26 11:42:18** **白名单页补 6 个字段：设备型号 / 位置 / 最近一次所在交换机 IP / 最近一次所在交换机端口 / 资产编码 / 备注，并新增 `PATCH /api/v1/whitelists/{mac}` 编辑入口**。`ENFORCE_MODE=off`，未连设备。
  - **为什么**：白名单原来只到「设备名 / 类型 / 部门 / 使用人」，现场按资产台账核对时这四项对不上 CMDB。**型号与类型必须分列**——类型是 PC / 打印机这类**分类**，型号是 `S5735S-S48T4X-A` 这类**规格**，合成一列后按类型统计必然被型号值污染；**位置与部门正交**——「属于研发部」和「放在 3F 东区 305」是两个独立事实。
  - **落表还是现算，这里做了区分**：`device_model` / `location` / `asset_code` / `remark` **落表**（`sql/dm8/014_whitelist_attrs.sql`，`VARCHAR(300/300/150/600)`，字符容量按 `CHAR_CAP × 3`）；「最近一次所在交换机 IP / 端口」**不落表**，由 `list_whitelists` 现查现拼 `whitelists LEFT JOIN device_ledger LEFT JOIN switches`。理由：位置是采集观测事实，真相在 `device_ledger`（每轮刷新），存副本会立刻与台账分叉（同 §5.1「下发不回写 `switch_ports`」的单一真相思路）；`asset_code` **不加 UNIQUE**——换机沿用编码是常态，本地加约束会挡住正常运维。
  - **接口**：新增 `PATCH /api/v1/whitelists/{mac}`，**PATCH 语义只改请求里出现的键**。`mac_address` / `bind_type` / `bindings` / `status` / `source` / `approval_ticket_id` / `last_switch_ip` / `last_switch_port` 出现一律 `400`，**不静默忽略**（静默忽略会让调用方以为改成功了）。**值没变不写审计**，避免反复保存堆出空改动。空白值在服务层归一成 `NULL`（空串是「确认了没有」，`NULL` 是「没录」）。
  - **顺带修一个静默截断**：`list_whitelists` 的 `limit` 由 200 改 **1000**。白名单涨到 293 条后，页面只显示 200 条**且没有任何提示**——现场会以为剩下 93 条没导入成功。
  - **界面**：表格 14 列（MAC 与操作列固定两端），新增「编辑」按钮 + 编辑弹窗（只装 8 个资产字段，MAC 以标题展示不给输入框）；位置为空显示 `—` **不显示「未知」**（空白本身就是答案）。前端**不把整行 spread 进请求体**——行里带 `status` / `last_switch_ip`，整行发过去后端必 `400`，保存会永远失败。
  - **验证**：单测 **587 项全绿**（581 → 587，新增 `WhitelistAttrDmTests` 6 项：字段往返、空白转 NULL、PATCH 只改提交键、无变化不写审计、拒绝身份/状态键、超长 400、位置来自台账且未定位时为 `null`）。**达梦实库**：`ALTER` 四列后 293 行完好；HTTP 实测 `GET` 返回 293 条含全部新字段（293 条都有台账位置）、`PATCH` 写中文读回一致、改 `status` 返回 `400`、不存在 MAC 返回 `404`，验证后已把联调值清回 `NULL`。
  - **V7 回写**：新增 §5.3.1（资产属性与「最近位置」的来源、三条规则）、§7.4 建表语句补四列、§8.3 接口表补 `PATCH` 行、§8.7 补「白名单页的列与编辑」三条约定与「白名单列表 1000 行」的例外说明。

- **2026-10-26 10:46:55** **★ per-host 锁 `LOCK_TTL_SEC` 由 75 上调为 300，修掉「redis 锁模式每轮成片丢设备」；补单测 + 修一条被 293 条真实白名单打红的达梦测试**。`ENFORCE_MODE=off`，采集只读 SNMP、零下发。
  - **改动**：`backend/netpulse/host_lock.py` 的 `LOCK_TTL_SEC = 75` → **300**，并改正 docstring/注释（原写「= COLLECT_TIMEOUT_SEC + 15」，这个公式在时钟跳变面前是错的）。**判据不是「等于某个数」，是 `TTL > 采集超时 + 一次时钟跳变窗口`**。
  - **依据（2026-10-26 复测）**：这台开发机的 Redis（Docker Desktop/WSL2）时钟比宿主慢 **116.7 秒**、周期性回跳（`PTTL` 看得到 `116.5s` 的跳变）；**`TTL=75` 的键 3 秒后就变成 `-2`（已过期）**，而 **`TTL=300` 的键 8 秒内正常递减（`299999 → 291981`）**。75 < 116.7 会被整片打穿，300 > 116.7 + 60（采集超时），前跳后仍余 183 秒。
  - **代价**：持锁进程崩溃后锁最多占 5 分钟才自动释放（单副本无感；多副本故障恢复变慢）——换来不再每轮丢十几台。**若将来调大 `COLLECT_TIMEOUT_SEC`，必须复核 `TTL > 超时 + 跳变窗口`**（单测会拦）。轮次锁 `RoundLock` 的 TTL 是 180（>116.7），不动。
  - **真机验证（默认 redis 锁，未设 memory）**：改后一轮 **72/77 成功、`per-host lock renew failed` 0 台**（改前同一模式下一轮 **15 台**被丢）；另 5 台是设备侧 `partial_walk` SNMP 超时，与锁无关。366 条待定位 MAC 本轮定位 **250**（改前 187）。
  - **单测**：新增 `test_ttl_covers_the_observed_clock_jump`（断言 `TTL > COLLECT_TIMEOUT_SEC + 117` 且 `>= RENEW_INTERVAL_SEC*10`），原 `test_renew_interval_and_ttl_match_the_spec` 的硬编码 75 改为 300。**单测 581 项全绿**。
  - **顺带修一条被真实数据打红的测试**：`test_dm.py::test_expired_or_disabled_whitelist_is_not_authorized` 原断言 `authorized == {MAC}`，假设库里白名单为空——2026-10-26 导入 293 条真实白名单后必红。改成「有效的在、过期/停用/非 global 的不在」+ `count_non_global_bindings >= 1`。**这是测试依赖生产数据的老毛病**（同 2026-10-20 A1 的「事件表为空」）。
  - **V7 回写**：§2.4 落地形态表「拿锁」行改为 `EX 300`，并在「时钟跳变」段后新增 2026-10-26 定案。

- **2026-10-26 10:28:36** **★ 验证「标上联口角色」对 366 条定位的效果：0 → 241/366（66%）定位成功；剩余 125 条仍 `mac_flap` 但已排除「上联口误标」**。`ENFORCE_MODE=off`，两轮采集均只读 SNMP、未下发命令。V7 §4.5 已回写。
  - **前提**：用户已把 59 个 `role=unknown` 的 trunk 口重新标注——核对结果 **56 个已改（24 uplink + 32 downlink）、3 个仍 unknown（`mac_count=0`，影响很小）**。采集前 366 条仍全部未定位（ledger 是上轮的旧值，需重采才生效）。
  - **两轮实测对比**（同一批 366 条）：
    - 第 1 轮（默认 Redis 锁）：只 **59/77 成功**，**15 台 `per-host lock renew failed` 被丢**（`not_ready`）→ 定位 **187/366**。
    - 第 2 轮（`NETPULSE_HOST_LOCK=memory`，单副本安全）：**76/77 成功**（仅 2797 `partial_walk`）→ 定位 **241/366（66%）**，涉及 21 台。
    - **所以「定位率」受采集完整率直接影响**——15 台一丢，定位率从 66% 掉到 51%。
  - **★ 剩余 125 条的成因已排除「上联口误标」**：`role=user/trusted` 且 `mac_count>=20` 的口为 **0 个**（59 口标注后接入口都是真实的）。这 125 条仍 `mac_flap`（最近事件即本轮 `02:26:05`），`status=online`、`miss_rounds=0`、位置历史全 `appear`、无 `switch_id`。OUI 高度集中：`bc:5e:33` 60 条 / `e0:ca:3c` 24 条 / `24:32:ae` 16 条 / `24:97:ed` 9 条——指向**真环路 / 非网管交换机一拖多 / 无线漫游**（同厂商设备跨台可见），非角色标注问题。
  - **★ 再次暴露 Redis 锁的运维问题**：默认 `redis` 锁模式下 15 台成片 `per-host lock renew failed`（2026-10-22 已查明是这台开发机 Redis 时钟跳变）。**单副本生产环境建议 `NETPULSE_HOST_LOCK=memory`，或修 Redis 宿主机 NTP**——否则每轮丢十几台，定位率与 `miss_rounds` 都受影响（丢的那轮不推进 `miss_rounds`，是保守的）。
  - **结论**：用户「access 口优先」的直觉方向对，但**排序不用改**——`settle` 本就用「非上行口」合并；真正缺的是**上联口的 `role` 标注完整率**。V7 §4.5 第 2 条已补这条实测注记。
  - **留档**：`test/2026-10-26-w3-3-whitelist-seed/`（`relocate_redis_mode.csv` / `relocate_after.csv` / `analyze_unlocated.py` / `q_mislabel.py`）。

- **2026-10-26 09:55:11** **★ W3-3 第一批落地：用户直接提供 917 条名单，A 类 293 条写入全局白名单（白名单 0 → 293）；并查实「366 条未定位」的根因是 59 个 `role=unknown` 的 trunk 上联口漏网，不是 access/uplink 排序问题**。`ENFORCE_MODE` 仍为默认 `off`，未对任何设备下发命令。
  - **改走「用户名单优先」路径**：用户直接给整理好的 MAC 名单，不再走「机器导出候选 → 人工逐行勾选」。处理链路 `917 → 1 条格式非法 → 916 → 去重 6 条 → 910 唯一 MAC`。**格式非法**：`30of-0e00-2230`（`30of` 含字母 o，疑似应为 `300f`），未入库。**重复 6 条**已合并。
  - **分类（910 条）**：A 可直接建 293（台账在 + 绑 user 口） / D 台账未定位 366 / C 台账查无 242 / D 非 user 口 9（含 1 条全零 MAC `00:00:00:00:b5:04`，819 DataCenter，待核实）；B 已存在 0（白名单原为 0 行）。
  - **已建 293 条**：走服务层 `create_manual_whitelist`（不直插库），`source=manual`、`owner=W3-3 用户名单 2026-10-26`、`operator=W3-3-import-20261026`；逐条 commit，成功 293 / 跳过 0 / 失败 0；审计 `whitelist.create` 293 条；白名单行数 **0 → 293**（`whitelists` 按 source 分组仅 `manual: 293`）。**导入脚本支持 `--dry-run`**（先校验后写）。
  - **★ 366 条「未定位」根因（推翻了「上联口数据应让位给 access 口」的排序假设）**：`detection_events` 里这 366 条**全是 `mac_flap`、unauthorized 0 条**，`device_location_history` 全是 `appear` 且带 switch_id 的 0 条。真因是 **59 个 `role=unknown` 且 `link_type=trunk` 的口**，`mac_count` 达 193–338（上联/级联口，学会了整栋楼 MAC），而 `settlement._non_uplink` 只排除 `role in ('uplink','downlink')`，**这 59 个口没被排除** → 同一 MAC 同时出现在终端 access 口与未标上联口 → 跨台 → 判 `mac_flap` → 不定位。**所以「access 口优先」改不了这 366 条，把 59 个口标成 `uplink` 才能**（清单 `test/2026-10-26-w3-3-whitelist-seed/unknown_trunk_ports.csv`，59 口 / 32 台）。**这条尚未回写 V7**——待 59 口角色确认或实测 A/B 后再写进 §2.4 / §4.5 并复核。
  - **待确认 251 条**（C 242 + 非 user 口 9）：C 类 39 个 OUI 里多数在台账有同厂商设备（`24:97:ed` 台账 32 条、`bc:5e:33` 263 条、`e0:ca:3c` 85 条），说明是同厂商的另一批、从没被采到（很可能在未登记交换机上或已撤走），非外来厂商。
  - **留档**：`test/2026-10-26-w3-3-whitelist-seed/`（`compare_detail.csv` / `buildable.csv` / `to_confirm.csv` / `c_oui_group.csv` / `unknown_trunk_ports.csv` / `import_whitelist.py` 等），NOTES.md 已记本次处理。

- **2026-10-26 09:33:01** **W3-3 白名单种子详细工作计划落盘（`test/2026-10-26-w3-3-whitelist-seed/`）**。**只读代码核对 + 落计划文档，零代码改动、不改库、不连设备**（`ENFORCE_MODE` 仍默认 `off`）。
  - **查清三处代码事实（计划据实写，不凭印象）**：① 白名单判定只认 `whitelists` 表 `status=active + bind_type=global + 未过期`（`collect_store.py:167-173`），`settlement.settle` 里 `mac not in allowed` 才写 `unauthorized`；② `whitelist_bindings` 表在但**两个创建入口（`services.py:2101 create_whitelist` / `:2381 create_manual_whitelist`）都写死 `bind_type != 'global' or bindings → 400 bindings`**，故本期只做全局种子、不做 switch/port 级绑定；③ `device_name/device_type/department/owner` 四字段**可选**（`checks.py:262 require_chars` 对 `None` 放行），台账大量 NULL 不会挡批量建。
  - **两条既有事实补进计划作为判据边界**：`device_ledger.is_authorized` 是**死字段**（白名单判定不读它，导出仅展示不筛）；候选**绝不能从 `unauthorized` 事件取**（方向相反）。
  - **一个数据窗口约束**：真机首采约 10-19、今天 10-26，`first_seen`/`disappear`/`mac_flap` 最早记录不足 7 天，候选判据的「连续 N 天在线」`N` 默认取 3、先出直方图再定，不能想当然写 30 天。
  - **计划要点**：候选判据 S1–S5（绑 user 口 / 存在够久 / 当前在线 / 无 flap / 中间没断过）AND 关系，各带严格版与放宽版；Step 0 摸底直方图 → Step 1 人工定参 → Step 2 只读导出 CSV → Step 3 人工逐行勾选（**机器给证据、人做最终判断，不代签**）→ Step 4 走服务层 `create_manual_whitelist` 批量导入（不直插库，保 409 保护与审计）→ Step 5 真机只读验证「加白后 unauthorized 消失」。回退用 `PUT /api/v1/whitelists/{mac}/status` 置 `inactive`，不物理删行。

- **2026-10-26 08:33:21** **★ A/B 两口定案 + `downlink` 判据放宽为「朝向下游交换机、不看 `link_type`」——PoE 下挂非网管交换机的口怎么做准入**。**本次只改文档**（V7 §5.1、AGENTS.md、NOTES.md），**角色库改动由人工在界面提交，尚未落库**；`ENFORCE_MODE` 仍为默认 `off`、零代码改动。
  - **现场事实（2894 `241.253|XH-HJ|301#` `GE0/0/30`，ifIndex 35）**：`link_type=access` / `access_vlan=179`、描述 `to_202#JK`、口上 6 个 MAC、`mac_count=6 > 阈值 5` → `suspect_cascade=1`；LLDP 对端是**未登记的非网管 PoE 交换机** `DS-3E0510P-110W-E`（`Ge9`），后面接 6 个 PoE 摄像头。业务要求**这串也要准入**，但端口级 `shutdown` = 非网管交换机与 6 个摄像头**一起掉电**，粒度不可接受。
  - **拍板结果**：2894:35 → **`downlink`**；2797 `GE0/0/23`（**ifIndex 28**，LLDP 对上已登记 853 `Gi0/0/1`、口上 335 MAC）→ **`uplink`**；顺带跑一次 `orient-links`（预演确认**只动 2 口**：2612 `Gi0/0/24` unknown→`uplink`、853 `Gi0/0/1` unknown→`downlink`，顶层已配 406/2895 不会报 `no_top`）。**2797:28 的方向是拓扑算的不是拍的**：把该口临时喂进观察集合跑多源最短路，得 `(2797,28)=uplink`、`(853,7)=downlink`。
  - **★ 更正一条无效建议（`p1_decision.csv` 的 `suggested_action` 与 NOTES 第七节）**：A 档那句「或跑 `orient-links`」**对 2797 `GE0/0/23` 无效**——`services.mark_clear_link_roles` **只收 `link_type in ('trunk','hybrid')`**，而该口 `link_type` 为 NULL（VRP 默认 access 不打印 `port link-type`），**进不了观察集合**，只能人工单独改。这同时解释了「为什么此前 47 个 `downlink` 全是 trunk」：机器推导产不出 access 下联口。
  - **`downlink` ≠ 不做准入（防误读，本次写进 V7 §5.1 与 AGENTS.md）**：`unauthorized` 在结算层只看白名单（`settlement.settle` 的 `mac not in allowed`），**与 `port.role`、与 `switches.admission_exempt` 都无关**——标 `downlink` 只让 `enforce_plan._decide` 走 `KIND_SKIP` 不投递阻断，**告警与台账位置照常产生**。过去容易被读成「标了非 user 就不管了」，这次显式写死。
  - **为什么不能留 `user` 靠 `suspect_cascade` 兜底**：它每轮按当前 MAC 数重算，摄像头掉到 5 个就自动解除，是边缘保护不是护栏；而 **2894 的固件 `V200R021C00SPC100` 已在 `checks.SHUTDOWN_TESTED_FIRMWARES` 8 条内**（2026-10-21 实测 2873 那台），**这台具备真关断能力**——护栏只剩角色 / 豁免 / cascade / 策略 / `ENFORCE_MODE`。
  - **6 个 MAC 先不加白（用户拍板，白名单后置）**，两条原因：① **一期只有全局白名单**——`whitelists` 无 switch/port 列，两个创建入口（`services.py:2101` / `:2381`）都写死 `bind_type != "global" or bindings` → `400 bindings`，模型层 `WhitelistBinding` + `binding_violation_events`（`collect_worker.py:1067` 每轮调用）**在但无任何入口可建**，所以「只有这 6 个 MAC 可在这台用」做不到，只能做到「这 6 个全局合法、别的 MAC 在这口出现就告警」；② **该口当前 0 条带位置的 `unauthorized`、台账 0 行指向 2894:35**（最近一轮 10-22 09:46），而 `mac_count=6` 是本轮 FDB 按口计数——**说明这口的告警链本身可能没在产出带位置事件**，成因三候选（`mac_flap` 全库 33665 条、`multi_port_same_switch`/`uplink_only` 落进 1876 条无 `switch_id` 的 `unauthorized`、该台 `collect_stale` 25 条）**都没排除**，不查清就加白等于对一个从不告警的口做优化。**6 个 MAC 取到后一条只读 SQL 即可定死**。
  - **2894 的 `admission_exempt=1` 保留（用户拍板）**：豁免只挡阻断投递、不挡告警（该台已正常产生 23 条 `unauthorized` + 23 条 `skipped_protected(detail=admission_exempt=1)`）；取消前该台 36 口尚未复核，至少 3 处待看——`XGE0/0/4` 是 `user` 但描述 `-->KeBaoZhongXing` 像上联、`GE0/0/26` / `GE0/0/28` 描述 `!!!TEST!!!`、`Gi0/0/3` 每轮 unauthorized（现为 `unknown`）。
  - **回写位置**：V7 §5.1 表行改为「朝下游交换机的口（**不看 `link_type`**，access 下联也算）」并新增一整段现场定案与理由；AGENTS.md 护栏条同步改写（含「标 downlink 不等于不做准入」）；`test/2026-10-22-w3-2-role-confirm/NOTES.md` 更正第七节那句无效的 `orient-links` 建议、补 853 侧预演结果与 `47/47 → 47/48` 注记、回写表加一行。

- **2026-10-23 11:08:13** **端口名列禁止换行（端口角色 / 终端 / 告警 / 阻断记录四页）——「每台交换机端口几乎都是乱的」排查定案：数据没坏，是显示断词误读**。**零后端改动、不改库、不连设备**。
  - **用户报障**：端口角色页看到每台交换机的端口「几乎都是乱的」，怀疑采集把数据写坏，提出必要时清空重新采。**排查结论：数据不用修，更不能清**——三方对账全干净：库 ↔ 配置原文（77 台最新备份、2428 个接口块）端口名缺 0 / `link_type` 不符 0 / `access_vlan` 不符 0，反向「库有配置无」0；库 ↔ 台账 509 行 `ifIndex` ↔ 端口名 0 不符；319 / 820 逐口对照与配置一致（trunk 正确停在 `unknown` / `uplink`，没混进 `user`）；同台端口名重复 0、空名 0、无 Vlanif 混入；`last_poll_time` 全冻结 2026-10-22 09:46，审计之后零写操作。
  - **真正的成因是前端显示**：Element Plus `.el-table .cell` 默认 `white-space:normal; overflow-wrap:break-word`，端口名超出列宽就**在任意字符处断词**——`GigabitEthernet0/0/10` 的尾数 `0` 断到下一行，界面读起来成了 `GigabitEthernet0/0/1`，与相邻的真 `0/0/1` 混在一起，逐台看就是「端口名乱了」。
  - **修法**：四页「端口」列统一加 `class-name="col-port-name"` + `show-overflow-tooltip`（组件库对带 tooltip 的列自带 `white-space:nowrap`），`app.css` 加 `.el-table td.col-port-name .cell { white-space: nowrap; overflow-wrap: normal }` 兜底并写明成因注释。**宁可省略号 + hover 出全名，也不许断词**——断词造成的是「相邻两个端口名」的误读，比省略号危险。列宽顺带调整：端口角色 160→190、终端/告警 120→160（`XGigabitEthernet0/0/1` 全长 21 字符 + padding ≈ 182px）。
  - **为什么没清库重采**：`switch_ports.role` 里有 **518 个人工逐口确认**（254 trusted / 47 uplink / 47 downlink / 4 management / 166 user），清空全部回 `unknown`；且 `link_type` / `access_vlan` 来自配置备份、**不由采集回写**，清空后回 NULL 直到下次备份，期间 `skipped_not_access` trunk 闸与 voice VLAN 闸**失去判据**——比现状危险得多。重采拿到的是同样的 ifTable 数据，角色只会回到原点还倒退。
  - **排查中附带发现（未处理，待定）**：319 / 820 各 15 个口的「注释」是设备出厂 ifDescr 默认串 `HUAWEI, Quidway Series, Ethernet0/0/X Interface`——`port_comment()` 只拦「与端口名相同」，没拦这个形态；另 111 有 1 个 `to_Weixiujian` 是真注释、只是配置备份过期。这批不属于本次报障，是否清理待拍板。

- **2026-10-23 10:16:18** **★ W3-2 第二步：P1 634 口按证据分四档，人工要盯的行从 634 压到 2（`p1_decision.csv`）**。**只读取证 + 导出，不改库、不连设备**（`ENFORCE_MODE` 仍为默认 `off`，零代码改动）。
  - **为什么先做证据分类**：逐台确认是**人工判断**，但 634 个 P1 行里绝大多数**没有任何可区分的证据**（描述仅 59/634 有值、`device_ledger.device_type` / `vendor_oui` **321 条全 null**）——对这些行做「人工判断」只能是走过场。先按证据分档，把人工要盯的行压缩到**证据与 `user` 相互矛盾**的少数口，剩下的确认才可能是有意义的判断而不是盖章。
  - **证据面实测**：`lldp_neighbors.matched_switch_id` 是**唯一强证据**（对端是不是已登记交换机）；邻居 `remote_sys_name` / `remote_port_desc` 能认出「对端是交换机型号」或「西门子 PLC」；描述是弱证据；台账两列不可用。
  - **四档结果**：`A_role_wrong`（LLDP 对上已登记交换机）**1** / `B_interconnect_unregistered`（对端像未登记交换机）**1** / `C_terminal_evidence`（对端明显是终端）**9** / `D_no_evidence`（无 LLDP）**623**（分布 63 台，只能按现场知识逐台看）。
  - **A 档 = 全库唯一「LLDP 对上已登记交换机却标 `user`」的口**：2797 `GE0/0/23` → 已登记 853（对端 `Gi0/0/1`），口上 **335 个 MAC**。**B 档 = 通往下挂未登记交换机**：2894 `GE0/0/30` → 对端 `DS-3E0510P-110W-E`（型号串、未匹配登记）、描述 `to_202#JK`、6 个 MAC——**关它会切掉那台交换机后面所有设备**。**两口当前都有 `suspect_cascade=1`，但那是边缘保护**（每轮按当前 MAC 数重算，掉到阈值即解除）——**角色必须改，不能靠护栏兜底**。对端侧 853 的 `Gi0/0/1` 是 unknown+trunk，本来就不可阻断。
  - **C 档 9 个证据支持 `user`**：2825×4 与 2873×2 对端是西门子 S7 PLC、2893 对端 `DT-WMS-GW-Client`、2895×2 描述为 MiniPC——真终端，标对了。
  - **附带实测发现**：按 `port_ifindex=23` 查 2797 回来的是 `Gi0/0/18`——**ifIndex 与端口编号不对应**，再次印证「绑定/阻断以 `port_ifindex` 为准」。
  - **分工边界（有意为之）**：A/B/C/D 分档与建议由脚本给（证据推导），**每个口最终定什么角色仍由人工判断，不代签、不批量替人提交**——否则等于又一次机器标记，绕过 W3-2 这道闸要防的事。
  - **产出与回写**：`test/2026-10-22-w3-2-role-confirm/` 新增 `p1_decision.csv`（634 行，含 `evidence_class` / `suggested_action` / `evidence_detail`）与 `w3_2_p1_classify.py`；`NOTES.md` 新增第六节（四档结论）并改写第七节（后续用法与分工边界）；V7 §18 W3-2 条目补第二步分类；计划文件 W3-2 行更新。**零代码改动，单测不受影响**。

- **2026-10-23 08:58:26** **★ W3-2 第一步：那 161 个测试误标定案为「无法定位」，改产出可开工的逐台复核底稿（P1 = 634 个口上有终端的 `user` 口）**。**纯取证 + 导出，不改库、不连设备**（`ENFORCE_MODE` 仍为默认 `off`，零代码改动）。
  - **为什么不是「清掉 161 个」**：上一条 17:52:42 记的「161 个要单独清」，今日起先当成第一步来做，**五条取证路径全部走完，结论是无法定位**——**这不是撤销那条记录，而是给出它的最终答案**：
    - ① **逐口 `port.role` 审计 530 条全在 10-19 03:01~08:10、事故后零条**（覆盖 519 个端口，且这些端口全部已确认）；
    - ② **事故那条汇总审计（`updated=163`）不存在**——现存唯一一条汇总审计是 `id=31711`、`updated=1957`、10-19 07:25:01，属**正常的全网标记**，不是事故（搜 `detail` 含 `163` 零命中）；
    - ③ **`switch_ports` 没有 `created_at` / `updated_at`**（只有 `precheck_time` / `last_poll_time` 这类业务时间），无法给端口行定时间锚点；
    - ④ **07:25 之后没有新增端口**——`switches.created_at` 全在 10-19 之前；仅有的两次 `batch_register` 都是 `registered: 0, failed: 4`；
    - ⑤ **「`link_type` 从 trunk 变 access」被否定**——用 10-19 02:02~03:41 采的配置原文（早于 07:25 标记）解析，2054 个 `user` 口配置侧全为 access(1283)/NULL(771)，**trunk 0 个**；
    - **外加一条时间窗证据**：07:25 ~ 事故之间审计里只有 `port.role`(260 条，即 08:10 的 trusted 批次) 与 `admission_exempt`(4 条)，**没有任何采集轮、没有任何 `link_type` 写入**。
  - **10-20 CHANGELOG 记的「不做猜测性回滚」经复核确认正确**：猜错会把 1893 个已确认口一起降级，而没有任何证据能划出那 161 个的边界。**猜测性回滚 = 用一个已知的错换一个未知的错。**
  - **★ 取证挖出的更大事实**：事故那次（161）与 10-19 07:25 那次（1957）**用的是同一个函数 `mark_access_ports_user`，同样只写一条汇总审计、不写逐口审计**。所以真正的问题不是「161 个错口」，而是 **2054 个 `user` 口里 1888 个从未被人工逐口确认**（只有 166 个有逐口 `port.role` 审计）。交叉表：`trusted` 254 / `uplink` 47 / `downlink` 47 / `management` 4 **全部已人工确认**；63 个机器设置的 `unknown` 是**正确的**（59 trunk + 4 管理口）。**除 `user` 与 `unknown` 外所有角色都已确认过**；161 只是这 1888 里的一小部分，且与其余**在数据上无法彼此区分**。
  - **★ 结构性验证：事故最坏场景的载体在当前数据里不存在**。`user` 口里 `link_type` 为 trunk/hybrid 的 **0 个**、带 trunk 特征（`allowed_vlans` 非空）的 **0 个**；47 个 `uplink` + 47 个 `downlink` **全是 trunk 且一个都没混进 `user`**。**所以那 161 个即使全是误标也不可能是下联 trunk**——§5.1 那道 `skipped_not_access` 闸拦的是「将来可能混进 trunk」，不是「现在已有 trunk」，**闸不能因此删掉**（判据靠的是数据现状，不是结构保证）。
  - **产出（`test/2026-10-22-w3-2-role-confirm/`）**：`confirm_all.csv` **2469 行** + 77 个按台文件，相对 W3-1 新增三列——`human_confirmed`（有无逐口 `port.role` 审计，**「人工确认过」的唯一可机检凭据**）、`last_role_audit_at`、`review_priority`。**P1 = 634 个「机器设置且口上有终端」的 `user` 口**（`oper_status=up` 的 733 个大部分在其中）——**阻断一旦误发就是真实断网**，最该先看；P1 口数最多的台：2820(29)、2822(28)、2819(24)、2874(23)、2821(22)。**当前不构成上线阻塞**（`ENFORCE_MODE=off`、5 条策略全 `enabled=0`），但 `apply` 打开前必须逐台过完这一关。另有 1851 个 `user` 口没有端口描述（§4.3.9），人工判断缺依据。
  - **V7 回写**：§4.3.9 补「161 定案无法定位 + 真正待办是 1888 个」；§5.1 的 `skipped_not_access` 闸补两条复核结论（无法定位 / 结构性验证载体不存在）；§5.2.1 补「人工确认过」的可机检凭据与交叉表；§18 新增「端口角色数据未复核」条目。**零代码改动，单测不受影响**。

- **2026-10-22 15:57:10** **★ W2-1：旁路列按档位降频，整轮墙钟 176.7 → 60.7~69.7 秒，进 P=60~90 秒区间**。`ENFORCE_MODE` 仍为默认 `off`，本轮**没有对任何设备下过一条命令**（只读 SNMP）。
  - **问题**：§4.3.8 记的 3-1 并发改造把整轮从 9 分 51 秒压到 **176.7 秒**（77 台、`W=19`），**仍进不了 P=60~90 秒**。分解那一轮：`Σmac=330.7s` / **`Σside=2537.6s`**——**旁路列是 MAC 的 7.7 倍**，整轮墙钟由它主导。而 10-20 已证伪「加 W 能救 SLA」（`W=8` 232.1 秒 → `W=19` 192.5 秒，只快 1.21 倍而 `ΣT` 反涨），**要进 SLA 只能减少每轮的工作量**。
  - **逐列实测（8 台，`test/2026-10-22-w2-1-side-timing/`）**：单列 **0.12–3.3 秒**，19 列累加就是 2–30 秒——**列数直接线性决定旁路段耗时**。两个关键样本：① **822（S2700 / V100R006C05）的 `if_alias` 恒定超时 15.06 秒**（`completed=False`），**它就是每轮撞满 60 秒整台上限、19 列全白采的元凶**，而 `if_alias` **只用于端口描述、不参与任何判定**；② **821（S5700S）每列 1.0–2.0 秒**（26.22 秒）——**agent 本身慢**，不是某列坏。
  - **分档（按「用途 + 变化速度」，不按耗时分；耗时只用来验证档位划得对不对）**：**T0 每轮**采 `if_name`/`if_admin`/`if_oper`（**判定链路的地基**：`admin_status` 是 `block_effect` 的判据、`oper_status` 是端口健康与 `suspect_cascade` 的输入、`if_name` 是 `port_name` 真相来源）；**T1 每 5 轮**采 `if_descr`/`if_alias`（展示用）；**T2 每 10 轮**采 ARP 三列（IP 归属，绑定以天计）；**T3 每 20 轮**采 LLDP 六列（拓扑，**既有 LLDP 新鲜度口径是 60 分钟**，§5.5 的 `PRECHECK_TTL`）；**T4 每 60 轮**采 PVID/桥端口映射/整机序列号（慢变量，**序列号「一次写入、不每轮重算」**是 NetBox / LibreNMS 的同款做法）。**间隔单位是「轮」不是「秒」**——换算要乘实际周期 `P`，而 `P` 现在还没定，**在 `P` 定下来前不要把它当秒数承诺**。
  - **错开靠 `switch_id` 取模**（`round_no % N == switch_id % N`）：同一档里每台相差 `switch_id % N`，每轮只有约 `总台数 / N` 台要采那一档，**不会出现「所有设备同时到点」的一轮**（那一轮墙钟和降频前一样，降频就白做了）。实测每轮到点台数：T1 14–16（理论 15）、T2 7–9（理论 7.7）、T3 4–6（理论 3.85）、T4 0–1（理论 1.28），**T0 每一台都有**。
  - **「从没试过的档位」这轮必采**（新登记的设备要有完整数据）。**这一条不能靠现有数据判断**（实测 77 台）：`switch_ports` 有行 = 采过接口表 ✓、`serial_number` 非空 = 采过序列号 ✓，但 **ARP 那档只有 6 台有回填**（回填要求「该 MAC 在台账里且当前就在这台上」）、**LLDP 那档有 3 台本来就没有邻居**（851/853/2876）。**所以新增 `switches.side_tiers_done` 一列**（逗号分隔的档位名，迁移 `sql/dm8/013_side_tiers.sql`，已在达梦执行）——**记的是「试过」不是「成功」**，试过但没走完的档位仍按自己的 N 轮重试，不会每轮都试。**不新增表。**
  - **降频前必须先修的两处正确性问题（否则降频会静默毁数据）**：① **`parse_if_table` 的 `if_descr` 改成可选**（与 `if_alias` 同款）——描述列缺席时接口表**不能整张丢掉**，丢掉 `if_admin`/`if_oper` 等于 `admin_status`/`oper_status` 变旧值，而 `block_effect` 正是读 `admin_status` 判「端口是否还关着」；② **两个描述列都没采到时 `switch_ports.description` 原样保留**——原来的逻辑是「别名没走完就清掉已有注释」，降频后**每一轮都会清**，运维会每隔几轮就丢一次端口注释。
  - **真机结果（连跑 8 轮）**：**176.7 → 60.7 / 63.1 / 64.1 / 64.1 / 67.6 / 69.3 / 69.7 秒**，`Σside` **降 78–81%**（2537.6 → 470~590），`Σmac` **不变**（330–406，降频只动旁路列），**`side_skipped` 从 1 变成 0**（822 不再每轮撞满 60 秒），**8 轮全部 77/77 成功、零失败**。**首轮仍然 176 秒**（一档都没试过 → 全采）——**那是冷启动的一轮，不是常态**。
  - **数据完整性（逐口对比 2469 口，不是看总数）**：跑一轮前后**描述 0 丢失 / 0 变化 / 0 新增**，`admin_status`/`oper_status` **全部 2469 口非空**，唯一变化的是 2820 的 `GE0/0/40`（`up → down`，**设备真的 down 了**）；`lldp_neighbors` 171（降频前 168，没丢）、`switch_svis` 166（不变）、`serial_number` 77/77（不变）。**「逐口对比」是必须的**——降频的错误表现是「这轮没问就当成没有」，那会让每隔几轮悄悄清掉一批端口注释，**总数可能不变**。
  - **留痕**：`task_runs.message` 新增 `side_round_no` 与 `side_tiers`（每台本轮采了哪几档）。**只看墙钟看不出「是没采」还是「采得快」**，档位分配才是降频按设计发生的凭据。
  - **★ 顺带修掉一个既有地雷**：`backend/tests/test_rules.py` 的 `_fake_pysnmp_asyncio()` 把 `sys.modules["pysnmp.hlapi.v3arch.asyncio"]` 换成假模块**且永不还原**，于是**排在 `test_rules` 之后跑的测试模块**只要碰到 `mac_probe._userdata` 就报 `ImportError: cannot import name 'CommunityData' ... (unknown location)`。这颗雷一直埋着，因为此前 `test_rules` 之后没有测试碰 `_userdata`；W2-1 新增的 `test_side_tiers`（按字母序在其后）踩上了。**已修**：替身装上时用 `addCleanup` 还原。
  - **已知边界三条**：① **轮次号是进程内计数**（基线从 `task_runs` 的 `collect_snmp` 行数取，重启不重排）——多副本下「每 N 轮恰好一次」不再精确，**要精确保证必须与 §2.4 的 Redis per-host 锁一起做，本轮明确不做**；② **T3（LLDP 20 轮）与 §二十一 的 trunk 追加有耦合**（那条链要判「本轮 LLDP 尚未终态」），§二十一 尚未实现，届时一并复核；③ **`pvid_qbridge` 与 `bridge_ifindex` 采了但不落库**（`parse_pvid` 从未被产品代码调用，只在单测里；`bridge_ifindex` 在 blob 里没有消费者），**是纯浪费**，但删列就等于删掉 `parse_pvid` 唯一的输入，所以放 T4 保留、**待接线**。
  - **参照核查（AGENTS §1.6 前置，已回写三行）**：**Netdisco** 官方 wiki `Configuration` 页的 `schedule` 默认值——`discoverall: '5 7 * * *'`（发现/拓扑**每天一次**）、`arpwalk: min 20`、**`macwalk: min 50`**、`nbtwalk: '0 8,13,21 * * *'`、`expire: '30 23 * * *'`——**可借的是「同一台设备、不同类别、不同周期」这个结构，不借绝对数值**（Netdisco 是发现/资产工具，MAC 50 分钟一轮；本方案是准入产品，MAC 必须分钟级，**照抄 50 分钟会让准入失效**）；另 `discover_min_age`/`macsuck_min_age`/`arpnip_min_age` 三个设置都是「每台设备的最小采集间隔」，与本方案 `side_tiers_done` 同思路。**Oxidized** `docs/Configuration.md`：`interval: 3600`（**配置备份每小时一次**）、`timeout: 20`、`timelimit: 300`、`use_max_threads: false`（线程数按 interval 自动选），另有 `output_store_mode: on_significant`（**内容没变就不落一份**）——**可借「配置类数据低频 + 没变不存」这个结构**。**ntopng 查了没有可借的**：它的 SNMP 设备采集由**外部 `snmp_collector` 进程**承担（ntopng 仓库 5673 个文件里 `poll` 只命中两个无关文件、无 Poller 源码），ntopng 自己的 pollers 是 **host/flow 层面**的，与设备侧 SNMP 表无关，**故不借**。
  - **V7 回写**：§4.3.9 新增（分档表、间隔单位、错开、两个必改的解析层问题、八轮真机结果、三条已知边界）；§1.6 补 Netdisco / Oxidized / ntopng 三行的轮询口径；§2.5.2 末记「**降频后 `ΣT` 变了，`Load` 与建议副本数要按新口径重算**——已写入的 `COLLECT_REPLICAS=19` 是旧口径的值，重采 3 批 A4′ 样本前不要当成新口径的建议值（W5-2）**」；§7.3 模型与 §7.4 建表补 `side_tiers_done` 列。**单测 548 全绿**（新增 `test_side_tiers.py` 12 项 + 达梦 1 项）。

- **2026-10-22 18:05:00** **★ `.gitattributes` 补一条：抓包与 ETL 显式标 `-text`**（2026-10-22 顺手核出的隐患）。**这是本轮唯一改动，零代码。**
  - **起因**：W3-1 的 CSV 生成后做全仓行尾抽检，发现 4 个入库文件含 CRLF——其中 3 个是**二进制抓包**（`p162.pcapng` / `ports.pcapng` / `ports.etl`）。逐个核实的结果是**它们没有被损坏**：入库 blob 与工作区**字节完全相同**、都含 NUL 字节（git 的 `text=auto` 因此判定为二进制、跳过了归一化）、pcapng 魔数 `0a0d0d0a` 与 ETL 魔数 `00 04 00 00` 都正确。
  - **但「靠恰好有 NUL 来保命」是隐患**：`text=auto` 的二进制判定看的是文件里有没有 NUL 字节，**换一个没有 NUL 的抓包就会被当文本处理**，CRLF 被替换成 LF → **证据文件当场损坏且无人察觉**（MIB 那条 `-text` 就是同一个理由，见 `.gitattributes` 里已有的注释）。
  - **处置**：给 `*.pcapng` / `*.pcap` / `*.etl` 显式加 `-text`，**与 `vendor/mibs/**` 同理**。**现有文件一个字节都没动**。
  - **另一处不动**：历史文件 `test/2026-10-14-a-class-test-plan/a6_verify_stdout.txt`（stdout 抓取）入库时含 CRLF。**不转**——它是**历史证据**，转 LF 只会制造一次「全文件都变了」的无意义 diff，而它没有人会 diff。**记在这里备查。**
  - **W3-1 的 CSV 顺带转成 LF**：Python 的 `csv` 模块在 Windows 上默认写 CRLF，工作区与入库不一致（`git diff` 无差异但 `git status` 报 M）。已统一成 LF，**入库 blob 未变、无新 commit**。

- **2026-10-22 17:52:42** **★ W2-4：周期采集接上 beat（`P=90`），修掉两个「只有真开 beat 才暴露」的既有缺陷；W3-1 角色复核报表产出（2469 口）**。`ENFORCE_MODE` 仍为默认 `off`，本轮**没有对任何设备下过一条命令**。
  - **★ 缺陷一：`beat_schedule()` 函数存在但从来没有被调用过**。`celery_app.py` 原来写的是 `app.conf.beat_schedule = {}`，那个返回任务的函数是**死代码**——**即使 `SNMP_COLLECT_ENABLED=1`，beat 也从不注册任何任务**，周期采集根本不会自动跑。**「函数存在」不等于「函数被用上」。** 现改为 `app.conf.beat_schedule = beat_schedule()`，并加单测盯住这一条。
  - **★ 缺陷二：`collect_tick` 没把主密钥传下去**。手工轮由 Web 进程带着 `keys` 启动，而 beat 轮是**另一个进程、另一套初始化** → worker 解不出凭证 → **77 台全部失败**（`TypeError: 'NoneType' object is not iterable`，`wall=0.361` 秒）。**「手工轮跑得通」不等于「beat 轮跑得通」**——这条路径此前从没跑过。修法：`collect_tick` 自己 `load_master()` + `load_keys()`（按 `__file__` 算绝对路径，不依赖工作目录）。
  - **`P` 的存储**：与 `COLLECT_REPLICAS` 同一个文件 / 同一族 Redis 键（`{"value": 19, "period_sec": 90}` / `netpulse:COLLECT_PERIOD_SEC`）——都是运行参数，**都不进表**。默认 `P=90`（W5-2 实测口径），范围 `[30, 3600]`，**与副本数同一条纪律**（不确认不写、写前写审计 `collect_period.confirm`）。新增 `GET/POST /api/v1/wizard/period`。
  - **beat 的间隔改为读 `P`**（原来写死 60）。**`P=60` 达不到**——每轮 14.6~18.8 秒固定开销不随副本数变，墙钟下限约 65~67 秒。
  - **★ 新增跨进程的一轮互斥**：beat 轮在 Celery worker 进程、手工轮在 Web 进程，**两者不共享任何进程内状态**（`runtime.gate` 每次新建），**手工轮的 barrier 挡不住 beat 轮**。两轮同时跑的后果**不是「多采一遍」**——**同一轮数据被算两次**，`miss_rounds` 推进两次 → **在线终端被误判离线**（§4.5）。所以两者**共用一把跨进程的全局轮次锁**（Redis 键 `netpulse:collect:round`，释放用 Lua 比对持有者），拿不到就是 `round_busy`，不排队不叠加；Redis 不可用时回落进程内锁（**只在单副本部署下安全**）。
  - **真机验证**：worker + beat 实跑，`P=90` 准时触发，一轮 **61.35 秒、77/77 成功、零失败**，第二次触发同样准时。**开发机 worker 必须 `--pool=solo`**（Windows 的 spawn 池报 `PermissionError: [WinError 5]`，平台问题）。
  - **运维提醒**：`ENFORCE_MODE=off` 时**开着周期采集不会下发任何命令**；**但采集轮一直跑时不要在同一库上跑批量写**（含单测）——§4.3.8 记过「7.2 秒拖到 435.9 秒」，**周期采集把这个副作用变成常态**。
  - **W3-1 角色复核报表**（`test/2026-10-22-w3-1-role-review/`）：**全部 2469 口**一行一口 + 按台切分 77 个文件，**纯导出、不改库、不连设备**。21 列里三列是人工判断的关键依据且**库里拿不到、必须现算**：`mac_count_now`（现算，比库里上轮值新鲜）、`lldp_peer`（**user 口上有 LLDP 邻居的 17 个很可能是互联口被误标**）、`voice_vlan_in_config`（**只能从 `config_backups` 原文解析**）。
    - **★ voice VLAN：这批设备一台都没有**。78 份配置原文里含 `voice-vlan` 的行 **0 条**、含 `voice` 任意子串的行也是 **0 条**——**不是解析漏了，是设备真没有**。所以那道护栏（`reason=voice_vlan_present`）**在当前设备上不会触发**，「PC + 话机共口」的风险不存在（前提是配置没变）。**但闸不能因此删掉**，判据也仍要读设备原文。
    - **复核工作量排序**（口数最多的台）：818（97 口）、406（55）、819（55）、3172（53）、111（52）。
    - **一条缺口**：**1851 个 `user` 口没有端口描述**——人工判断缺依据；而 **10-20 被测试误标的 161 个 `unknown → user` 混在这 2054 个里，报表分不出来**，要单独清（W3-2 的第一件事）。
  - **V7 回写**：§2.5.2 补「周期采集已接线」小节；§5.1 的 voice VLAN 护栏补「这批设备一台都没有」与「闸不能因此删掉」；§4.3.9 补 W3-1 报表的产出位置与复核工作量。**单测 580 全绿**（新增 `test_collect_beat.py` 11 项）。

- **2026-10-22 17:29:01** **★ W5-2：降频后的容量重算落地——实测墙钟 62.4 秒（`P=90` 成立），W 扫描推翻了两个隐含假设，并纠正我上一轮的说法**。`ENFORCE_MODE` 仍为默认 `off`，本轮**没有对任何设备下过一条命令**。
  - **样本**：产品自己的手工轮，**20 轮连续、77/77 成功、零失败**（run 530–549）。**锁用 `NETPULSE_HOST_LOCK=memory`**——**排除 Redis 时钟跳变的干扰**（那个现象会让锁键成片过期、一轮丢 19/77 台），**混口径的数不能互算**，所以早期的 redis 模式轮次不并进同一批。口径：`T_round,i = mac + side`（§2.1），逐台 P95 取自 `task_runs.message.per_switch_sec`（§2.5.3 的运行时路径）。
  - **重算结果**：整轮墙钟 **中位 62.4 s**（min 59.7 / max 79.4）；`Σ(逐台 P95)` = **1425.5 s**（n=20，P95 有效）；逐台 P95 中位 18.42 s / max 36.63 s；**慢台 0 台**；`Load(60/90/180)` = **23.76 / 15.84 / 7.92**；按 `W_rec = ceil(Load/0.7)` = 34 / 23 / 12。**注意 §2.5.3 的警告**：窗口切 3 批后每批只有 6/6/8 轮，**批内逐台 P95 样本不足**（n=2~8 时 nearest-rank P95 退化成「批内最大值」），三批的 Load（14.17/14.97/19.04）**只能当参考**。
  - **★ W 扫描（W=19/13/8 各 2 轮）推翻两个隐含假设**：
    - **① `W` 已经不是墙钟的瓶颈**——W 从 19 降到 8，**墙钟几乎不变**（67 → 67 秒），而 `ΣT` **减了一半多**（920 → 407）。**且 W 小的时候每台反而更快**（11.3 → 4.6 秒）——**并发是把自己和设备一起压慢**。这与 10-16 / 10-20 两次实验同向（吞吐被打平），降频后更极端（原来 W 8→19 还能快 1.21×，现在基本不快）。
    - **② `ΣT` 随 `W` 近似线性变化**（407 : 663 : 920 ≈ 8 : 13 : 19），所以 **`Load = ΣT/W` 是个不变量**（实测 48.4~54.0）。**§2.5.2 第 1 条的 `W_rec = ceil(Load/0.7)` 隐含「`ΣT` 不随 `W` 变」，实测证明它变**——**算出来的 22–23 不是「墙钟需要几个工人」。要定 `W`，只能用实测墙钟。**
    - **③ 每轮 14.6–18.8 秒的固定开销**（墙钟 − `ΣT/W`：结算、落库、事务提交、barrier 等待）**不随 `W` 变化**——采集部分可被 `W` 吸收，**这部分不能**。**它是 `P=60` 达不到的真正原因**（墙钟下限约 65–67 秒 > 60 秒）。**要压到 `P=60` 得先拆事务（W2-3），而不是继续调 `W`。**
  - **★ 纠正上一轮的说法**：我上一轮说「19 偏大、多跑 12 个副本是浪费」——**这个说法是错的**。错在两处：① 那是用「均摊 `ΣT`」估的，而 V7 的口径是**逐台 P95**（尾部主导：逐台 P95 中位 18.42 秒 vs 逐台中位 10 秒）；② **方向也反了**——**`W` 大反而让每台更慢**（11.3 秒 vs W=8 的 4.6 秒），`W` 大不是浪费，是**把设备压慢**。
  - **拍板建议**：`P` 取 **90**（实测余量 21–28 秒；**`P=60` 在现架构下达不到**）；`COLLECT_REPLICAS` **维持 19 不动**——下调门槛按字面不满足（三批 Load 都高于 `19×0.7=13.3`），**但这条门槛在本场景的适用性有问题**：它的立意是「坏时段不许减副本」，而**现在的 `Load` 高恰恰是因为 `W=19` 把设备压慢了，不是环境差**。**这是拍板项，本轮不擅自改规矩**，已在 V7 标出。
  - **给 `P=60` 留的杠杆已量出**：`W=8` 墙钟与 `W=19` 相同而 `ΣT` 减半 → **设备侧压力小一半**。将来拆完事务后，**`W` 往下降是安全的方向**（与「加并发救 SLA」相反）。
  - **V7 回写**：§2.5.2 补「降频后的重算结果」小节（重算表 + W 扫描表 + 三条新事实 + 拍板建议 + 批内样本不足的警告 + 上一轮说法的纠正）。**单测 569 全绿**（本轮无代码改动）。**留档 `test/2026-10-22-w5-2-capacity/`**。

- **2026-10-22 16:55:00** **W2-2 续：实测到 Redis 时钟跳变会让锁键成片失效（一轮丢 19/77 台），据此加退路开关 `NETPULSE_HOST_LOCK=memory` 并把锁模式记进轮次结果**。
  - **现象**：接着跑 12 轮时出现**一轮丢 19/77 台**，全部是 `per-host lock renew failed`，且是**连续的设备号**。原因就是 16:27 那条里的时钟跳变——**一次跳变（116.7 秒 > 75 秒 TTL）把当时所有带 TTL 的锁键同时变成已过期**并被 `activeExpireCycle` 批量删除，于是**那一刻正在采集的设备成片续租失败**。
  - **行为仍然是对的，而且代价是数据缺口不是误判**：被丢的设备这一轮**没有数据** → `miss_rounds` **不推进**（§4.5）→ 终端**不会被判成离线**。**反过来若不停**：另一进程可能已拿到同一台并在采，**同一轮数据被算两次** → `miss_rounds` 推进两次 → **在线终端被误判离线**。**取保守的一边。**
  - **新增退路开关 `NETPULSE_HOST_LOCK`**：`redis`（默认，进程内 + Redis 两层）/ `memory`（只用进程内锁，**只在单副本部署下安全**）。**没有 `off`**——没有锁就是「两台设备同时被写」的可能，不给这条路。**认不出的值按 `redis` 处理**（更安全的一边）。
  - **轮次结果新增 `lock_mode` 与 `lock_degraded`**：运维看到「这轮丢了一半设备」时能一眼看出是锁的问题还是设备的问题，不必逐台查 `detail`。
  - **V7 回写**：§2.4 的落地形态表补「退路开关」一行；新增「时钟跳变会让锁成片失效」一段（现象、为什么仍然正确、三条运维要求：**修 Redis 的时钟** / **生产不要把 Redis 放在 Docker Desktop / WSL2 里** / **留退路**）。

- **2026-10-22 16:27:37** **★ W2-2：跨进程 per-host 锁落地（进程内 + Redis 两层、Lua 比对 owner、续租独立任务、续租失败就停止写设备），并查实「Redis 的键会凭空消失」的根因是这台开发机的 Redis 时钟跳变**。`ENFORCE_MODE` 仍为默认 `off`，本轮**没有对任何设备下过一条命令**（只读 SNMP）。
  - **落地形态（V7 §2.4）**：新增 `backend/netpulse/host_lock.py`。键 `netpulse:hostlock:{switch_id}`，值是**持有者标识**（进程号 + 随机后缀）；拿锁 `SET key owner NX EX 75`（`LOCK_TTL = COLLECT_TIMEOUT_SEC + 15`）；**释放与续租都用 Lua 脚本比对 owner**；续租是**独立定时任务**每 10 秒一次（执行 SNMP / Netmiko 的线程正卡在 socket 上，醒不过来）。
  - **★ owner 必须用「自己拿到锁时那一个」，不能现读 Redis**（实现时踩到并改掉）：现读会出这个错——续租失败之后锁已被别人拿走，现读拿到的是**别人的 owner**，拿它去 `DEL` 就是**删掉别人的锁**，于是两台设备同时被采集。已改成本地记住。
  - **★ 锁必须两层（进程内 + Redis），这是实测改出来的**：原设计里走 Redis 就**绕过了进程内锁**，同一进程里的两条路径（采集轮与阻断下发）**可以同时动一台设备**。已改成**两层都要拿到**。
  - **Redis 不可用时读可降级、写必须拒绝**：采集（只读）回落进程内锁；**阻断下发直接拒绝**——没有跨进程锁就不能下发，否则两个副本会同时对同一台设备下发两条 `shutdown`。
  - **★ 本轮最重要的发现：「锁键存在」不等于「锁有效」**。实测到 `SET key val EX 75 NX` 之后键在 0.3～1.0 秒不等的时间点**凭空消失**，而 TTL 是 75 秒。排除过程逐步做完：① **Redis 端没有收到任何删除命令**（MONITOR 记录里只有 SET 与 GET）；② **不是重启**（`uptime_in_days=5`）、**不是淘汰**（`evicted_keys=0`、`maxmemory_policy=noeviction` 且 `maxmemory=0`）；③ **绕开本实现的锁代码**，直接用 redis-py 的 `set(nx=True, ex=75)` **照样消失**；④ **★ 决定性证据**：连续读 `PTTL` 看到**周期性跳变**——`298996ms → 182314ms → 298024ms`，幅度约 **116.7 秒**，每几秒一次。**根因是这台开发机的 Redis（Docker Desktop on Windows / WSL2）时钟在两个值之间来回跳**；Redis 的过期按**绝对时间**算，**时钟前跳超过 75 秒时，TTL=75 秒的键立刻变成已过期**并被 `activeExpireCycle` 删除。
  - **这条推翻了一个想当然的假设**：「Redis 有 TTL 所以键会自己过期，锁自然安全」——**TTL 靠的是时钟，时钟跳变就失效**。由此得出三条已落地的要求：① **锁必须两层**（Redis 键消失那一刻，进程内那层是唯一的兜底）；② **每次写设备前必须确认自己仍持有**（比对 owner），续租失败就停；③ **运维上真正要做的是修 Redis 的时钟**（宿主机 NTP），**不是放松锁的保护**。
  - **真机上的表现**：端到端那一轮 `821` 被记成 `not_ready` / `per-host lock renew failed` 丢弃。**这是正确行为**——锁可能已失效，拿它的数据去推进 `miss_rounds` 会把在线终端打成离线（§4.5）。**代价是一轮丢一台；误判不可接受。**
  - **「没下发」必须留痕**：拿不到锁或续租失败的设备这轮**不下发**，记 `result='skipped'` + `reason='host_lock_busy'` / `'host_lock_renew_failed'`，并写成一条**新的 `enforce_skipped` 事件行**（`event_type` 无 CHECK 约束，V7 §5.6.1 的事件类型表已补这一行）。**否则运维看到「这轮没拦」时没有地方能查。**
  - **跨进程轮次号**：改走 Redis `INCR netpulse:round_seq`，**多副本下每个进程拿到同一个序列**，降频的错开不会被两套序列打乱——**V7 §4.3.9 的边界一由此解除**。**注意它与进程内的 `task_runs` 基线不是同一个数**（前者从 1 起、后者从已跑轮数起），**切换那一刻错开会重排一次**（多采几台，不漏）。
  - **端到端（真 Redis + 真设备 + 真服务）**：采集过程中 Redis 里**见过 hostlock 键、同时最多 15 个**（W=19 并发）；**轮次结束后残留 0 个**；轮次号来自 Redis 全局序列；**墙钟 63.868 秒**（降频后是 60–90 秒，**加锁没把它拖回去**）；77 台 76 成功 / 1 丢（`821`，见上）。
  - **测试**：新增 `backend/tests/test_host_lock.py` 21 项（owner 比对、续租失败粘滞、读降级写拒绝、两层锁、Redis 不可用时进程内的锁不被占死、跨进程序列）；**全套 569 项全绿**。
  - **V7 回写**：§2.4 新增「跨进程 per-host 锁的落地形态」小节（两层锁 / 键与 TTL / Lua 比对 / 续租 / 降级 / 轮次号六条表 + 「锁键存在 ≠ 锁有效」的实测与三条要求 + `enforce_skipped`）；§5.6.1 事件类型表补 `enforce_skipped`；§4.3.9 边界一划掉并注明两个序列切换时会重排一次；`AGENTS.md` 的 backend 索引补锁与降频。**留档 `test/2026-10-22-w2-2-host-lock/`**（NOTES + 锁验证脚本 + **Redis 时钟取证脚本** + 端到端结果）。

- **2026-10-22 14:52:14** **更正 `AGENTS.md` 的两条索引描述**（W1-1 的直接后果，原文已不准确）：① `backend/` 那条补上 `GET /api/v1/block-records` 的存在与它的**语义边界**（`released` 是库里的释放标记，**不是「端口此刻还关着」**——端口当前态由执行端按 `admin_status` 判）；② `frontend/static/` 那条原文写「不做拓扑和阻断」，现在**界面已有阻断记录页**（列表、筛选、解除、标误判），改为「**仍不做拓扑，也仍不提供手动阻断**」——阻断只能由采集轮判定产生，界面只给「看」与「解除」。**这两句是索引，必须与实际能力一致**，否则后来的人会以为界面上根本没有解除入口。

- **2026-10-22 14:48:22** **W1-4 归因：`3172` 的连续 `partial_walk` 跑一轮真机采集后不复现——判为窗口性降级，不是稳定缺陷**。走产品自己的路径 `POST /api/v1/collect/round`（手工轮，只读 SNMP；`ENFORCE_MODE` 未设置= `off`，**一条设备命令都没下发**），轮次 `manual-20261022T064457284850` / `task_runs.id=458`：**`ok`、77/77 成功、176.677 秒、零失败**，3172 `per_switch_sec = {"mac": 2.318, "side": 12.205}` 完全正常。
  - **10-21 那 5 轮的真实分布**：失败集中在 03:33 与 07:35–07:54（**约 20 分钟的窗口**），而 02:23 那轮它是正常的 `{"mac": 2.354, "side": 9.909}`。窗口内的 `mac` 约 16.3 秒、`side: null`（旁路列没跑到）——**是 MAC 分支慢并残表**，不是旁路列的问题。
  - **三条都不许外推**：① **没修任何东西**，只是这一次没复现，**不能说「已修」**；② 也**不能反过来说「设备稳定」**——一个 20 分钟窗口本身就说明它会降级，只是原因未定；③ 复现不了的差异默认先怀疑探针与本机路径（本次连探针都没换，只换了时间），与 `test/2026-10-22-entity-timeout/` 对同一台的结论同向（ENTITY 超时也是瞬时态）。
  - **真正的产出是「下次能归因」**：`message.failed[].detail` 已保留，下次失败会直接写出「哪一列 + `stop_reason` + `error` 原文」，不用再开探针猜。
  - **顺带确认 SLA 量级没变**：176.7 秒仍远高于 60–90 秒目标，W2 的旁路列降频仍是唯一出路。留档补在 `test/2026-10-22-w1-verify/NOTES.md`。

- **2026-10-22 14:42:42** **★ W1「入口与可观测」落地：阻断记录列表与页面、解除结果三布尔分开显示、解除链路七个错误码中文、策略作用域改为从台账选；顺带补上 `task_runs.message.failed[].detail`**。`ENFORCE_MODE` 仍为默认 `off`，本轮**没有对任何设备下过一条命令**。
  - **W1-1 新增 `GET /api/v1/block-records`（`backend/netpulse/block_records.py`）**：按 `released` / `switch_id` / `limit` / `offset` 过滤，新的在前。`limit` 越界夹到 `[1, 1000]` **不报 400**（它是翻页参数，不是业务字段）。`switch_name` 走 `outerjoin`，**交换机停用后记录仍要读得出来**。`cmd_sent` 原样回显——它是事后核对「设备上应该是什么样」的唯一依据。**为什么必须做**：在这之前 `block-records` 只有 `release` 与 `false-positive` 两个 POST，`apply` 之后运维既核对不了「当时发了什么命令」，也拿不到记录号去解除，只能查库；二期实测闭环那 4 条记录就是这么看的。
  - **界面新增「准入 → 阻断记录」页**：筛选（全部/未释放/已释放 + 按交换机）、9 列表格、解除结果对话框。**解除的三个布尔分开显示**（`mark_released` 配置已一致 / `released` 库里真改了 / `sendable` 草稿能否照抄）——合成一句「已解除」会把 `dry_run` 下「配置已一致但库没动」说成成功。补偿草稿**只显示不给发送按钮**（`undo shutdown` 在实测清单内可照抄，PVID / trunk 放行没有实测，草稿不可发送）；对话框写明「点一次解除不等于端口复原，按草稿改完再点一次」。页面上明确写「**未释放 ≠ 端口还关着**」：列表读的是库里 `released`，端口当前态由执行端按 `admin_status` 判。
  - **解除链路的错误码全部翻中文（七个）**：`enforce_off` / `block_record` / `block_record_result` / `block_released` / `snapshot` / `switch_not_writable` / `port_name`。**这是实测发现的**：验证时点「解除」直接露出了原始码 `block_released`——行为是对的（那条记录早已释放），但界面上露出一句英文就等于没文案。`reason`（`config_match` / `config_match_dry_run` / `config_differs` / `device_unreachable` / `device_read_empty`）与 `untested`（链路类型 / access VLAN / PVID / voice VLAN）同样翻人话，它们是**判定结论不是网络故障**，透英文会把运维引去查交换机。
  - **W1-3 策略表单的交换机与端口改为从台账里选**（原来手打 `switch_id` / `ifIndex`）：**手打编号会把策略挂到另一台设备的另一个口上，而那种错建完之后从界面上完全看不出来**。换交换机会清空已选端口（否则上一个台的 `ifIndex` 静默指向新台同号端口）。策略表「范围」列显示成「全局 / 交换机 <名称> / 端口 <名称> / <ifIndex>」，并补「连续误判」列。
  - **W1-2 动手前发现已经存在**：`POST /api/v1/switches/mark-admission-exempt` 与台账上的「标为不做准入 / 取消不做准入」按钮都在，7 台豁免就是用它标的，因此**没有重复实现**，只补了文档。
  - **★ 顺带修掉一个「归因线索被丢掉」的缺陷（W1-4 的前置）**：`collect_round._one` 早就把异常原文截 300 字符收进 `skipped[...]["detail"]`，但 `task_runs.record_round` 组装 `failed[]` 时只留 `reason` 就把它丢了。后果是同一个 `partial_walk` 在库里长得一模一样——它可能是「哪一列、`stop_reason` 是超时还是设备报错、`error` 原文」的任意一种（§4.3.3 的三种失败本来就同形）。**2026-10-21 连续 5 轮 `3172` 都是 `partial_walk`，`per_switch_sec` 只有 `{"mac": 16.3, "side": null}`，事后完全查不出是哪一列残的**，只能再开探针去猜——而 AGENTS 要求的顺序恰恰是先看已有证据。已补 `detail`（不新增列、不新增表），`test_dm.py` 钉住「有 detail 的原样带出、没有的保持 `None`」。**3172 本身仍未归因**：`side: null` 说明旁路列根本没跑到、MAC 分支就残了，而 10-21 02:23 那轮它是正常的 `{"mac": 2.354, "side": 9.909}`。
  - **验证**：单测 **535 项全绿**（534 + 1 项达梦 `block_record_list_orders_filters_and_joins`，覆盖 `outerjoin` / 布尔过滤 / 两列排序 / 分页 / 越界 limit / 停用交换机）；接口层 12 项（全参数、`limit=0`、未登录 401、解除两处拒绝）；界面层用无头 Chrome + CDP 真实登录跑通（4 行、筛选切到 0 行再切回、解除文案、标误判、策略选交换机后端口下拉 52 项）。留档 `test/2026-10-22-w1-verify/`（`NOTES.md` + 两个脚本）。**验证时点过一次「标误判」，那条记录是 10-21 真机演练的证据，已还原 `is_false_positive=0`**；`fp_suppress` 事件 0 条、`enforce_suppressed` 端口 0 个；临时登录用户用完即删。
  - **V7 回写**：§8.3 新增内部接口表（阻断记录三条 + 三条约定）；§8.7 新增「阻断记录页」五条约定，并更正「页面不提供阻断」的适用范围（触发不提供，解除与记录提供）；§2.5.3 记 `message.failed[].detail`。

- **2026-10-22 14:05:06** **落盘一期/二期收尾工作计划：`test/2026-10-22-phase12-plan/`（计划 + `NOTES.md`）。V7 与代码本轮均未改动**，`ENFORCE_MODE` 仍为默认 `off`。
  - **范围口径**：按 V7 §13 逐项对完，一期剩「端口角色数据复核（`user` 2054 个口，含 161 个 10-20 测试误标）、白名单 0 行、CLI 回退真机样本、副本数建议值现算、对外只读接口核对」；二期剩「采集 SLA、跨进程锁、事务拆分、周期采集调度、生产开关与策略启用（5 条全 `enabled=0`）、解除阻断的界面入口、整台豁免接口、告警外发、`3172` 连续 5 轮 `partial_walk`」。固件白名单 8 条属**已定案**（4 种固件测不了），不再排工期。
  - **为什么排成 W1→W4 这个顺序**：现在 `GET /block-records` 与 `admission_exempt` 接口都不存在，`apply` 之后既核对不了也解除不了；而白名单为 0、未授权独立 MAC 有 479 个，65 台可阻断面上限 × 单台每轮 5 个 = 单轮最多关 325 个口——**先开 apply 就是大规模断网**。所以必须「入口 → 数据 → dry_run → 单台 → 分批」。
  - **顺带核出的三个此前未记的事实**：① `block_policies` 5 条**全部 `enabled=0`** 且都是 `port` 级（319:5、111:13），二期的「一条启用中的策略都没有」；② `block-records` 只有两个 POST（`release` / `false-positive`），**没有列表接口、界面也没有入口**；③ `alert_channels` / webhook / smtp 在全仓 **0 处引用**，告警外发完全未实现。
  - **待拍板 D5–D10** 写在计划 §六（旁路列降频、周期采集与 `P`、告警外发、白名单批量口径、角色复核粒度、试点台）。拍板结果按 AGENTS 回写 V7 对应章节后再记本文件。

- **2026-10-22 11:27:44** **★ 台账列表支持表头点击正/反排序，页面加载默认按 IP 正序**。纯前端改动，不新增接口、不改 `GET /api/v1/switches` 的返回顺序，也不影响批量选择（选择按 `row-key="id"` 存对象引用，排序只是重排行）：
  - **默认列**：`default-sort` 定 `ip_address` / `ascending`——`id` 是入库顺序，运维在台账里找设备的第一句通常是「这台 IP 在哪一行」，按 IP 排更有意义。
  - **只留升降两态**：`sort-orders` 在 **`el-table-column` 列级**才生效。**这是实测修正**：先按文档感觉写在 `el-table` 上，headless Chrome 端到端验证发现第三次点击仍会取消排序（`sorted` 标记清空、行序回到入库顺序）——Element Plus 的列组件自带默认 `['ascending','descending',null]`，表格级同名属性被列默认值盖掉。改为每列绑同一个常量 `switchSortOrders` 后，点击才是 asc → desc → asc。
  - **IP 必须按每段数值比较**（`sort-method="sortByIp"`）：字符串序里 `192.127.241.11` 排在 `192.127.241.5` 前面，「按 IP 找邻居」就不成立。真机 77 行实测：默认序 `10.51.6.62 → 192.127.8.2 → 192.127.8.10 → 192.127.8.26 → 192.127.241.12 …`，反序从 `192.128.241.254` 起，均为数值序。
  - **空值与合成列的排序键**：型号 / 固件 / 序列号 / 档案名 / MAC 来源用 `sort-by` 把 `null` 归一成空串；探测时间与上次采集归一成时间戳 0（未探测 / 未采集的行正序时聚在最前，比散在中间好认）；「顶层」按 `顶层 > 不做准入 > 普通`、「状态」按 `在册 > 已停用` 给确定键——**避免 `null` 与字符串混比产生的不可预期顺序**。
  - **`default-sort` 必须绑常量，不能内联字面量**：模板里写 `{ prop: 'ip_address', order: 'ascending' }` 每次重渲染都是新对象，而 Element Plus 会 `watch(defaultSort)`——引用一变就把排序重置回 IP 正序，表现是「点表头排序后被悄悄弹回去」。已改为 app.js 里的 `switchDefaultSort` 常量。
  - **窄列放宽** `width 80 → 96`（厂商 / 顶层 / 状态）：表头多了排序图标，80px 会让文字和图标挤在一起。
  - **验证**：headless Chrome + CDP 真实登录后跑 5 项判定（默认 IP 正序 / 点一次变反序 / 再点回正序 / 名称列可排序 / 排序标记只落在一列）全部 PASS；另用同一份源码切出的 `sortByIp` 做了数值序与脏数据（`null`、段数不同）用例，正序 = `…2 / 5 / 11 / 21 / 100`，字符串序对照组则为 `…100 / 11 / 2 / 21 / 5`。
  - **V7 回写**：§8.7 人机界面补「台账列表默认 IP 正序、表头两态排序」的三条约定与「排序是纯前端行为」的边界。

- **2026-10-22 10:55:44** **★ 序列号判据增设「唯一非空 module 回退」：S2700 三台（.21 / .22 / .25，V100R006C05）当场落库；`_read_serial` 重试参数一并修复**。用户问「三台为何没读到序列号，应该也有」——分层复测证明**不是取不到，是判据按老固件形态选不中**：
  - **归因（三步证据）**：① `probe_s2700_serial.py` 分层 + 产品同参数 walk——三列 `completed=True`（26/26/17 行），**不是瞬时态、不是视图裁剪、不是不实现**；② `dump_s2700_rows.py`（留档 `dump_s2700_rows.txt`）——三台形态一致：chassis 行（`class=3`、`contained_in=0`）**serial 恒为空串**，19 位华为 ESN 在**唯一 module 行**，port 行是光模块条码（.21 `EC142100250030` / .22 `S9185078956`）——主判据第三条不过，按 NetBox「chassis 空不选部件」策略返回 `None`（该策略真机第一次命中）；③ **SSH `display elabel` 硬证据**——`[Main_Board] BarCode=210235233210J9000367` 与 module 行 serial **逐字相同**，`[Port_2] BarCode=EC142100250030` 与 port 行对应（1G SFP，WTD）。CLI 侧另核：`display esn` 在 V100R006 上 `Unrecognized`（老固件没这条命令，**又一条「命令必须对真机核」**）、`display ?` 无 esn/serial/entity、`display device`/`display version` 无 SN——elabel 是该固件唯一条码口径。
  - **判据改动（`collect_columns.parse_entity_serial`，判据唯一实现）**：主判据三条件交集**不变**；chassis 缺号时回退取 **`class=module(9)` 且 serial 非空、恰好 1 行**——0 或 ≥2 行仍 `None`（框式/堆叠多板卡不选），port / fan 等永不进，**主判据优先**（111 / 2815 / 407 / 3172 行为不变）。新增 2 个用例（S2700 真实形态回退选中、双 module 留空），原「部件不选」用例改 port 侧（module 侧由回退接管）——全套 **534 绿**。
  - **参照核查（AGENTS §1.6 前置，已回写两行）**：NetBox 只认 chassis、取不到留空——**这三台会放弃真实 ESN**；`SNMP::Info::entity_derived_serial` 并集命中 chassis 行但 serial 空，descr 正则的数据源 `entPhysicalDescr` 在 V100R006 上 walk **三轮全超时**（同表另三列全通），连正则的源都拿不到。**两家参照都取不到——module 回退为自写**，理由即 elabel 证据；剩余风险「chassis 空 + 唯一非空 module 恰是子卡」已记 V7 §4.3.1（当前证据下该组合不成立，不加猜测性过滤）。
  - **参数修复（`mac_probe._read_serial`）**：外层 `walk_column(timeout=…)` 原与传输层 `snmp_timeout` 同值（1.34==1.34），**外层先掐 → `retries=1` 的重试一次都发不出去**——本轮 .21 的 `ent_contained_in` 首包丢一次即整列残（产品第一轮返回 `None`），诊断探针 4.0==4.0 时 `requests=0` 同款实测。改为 `snmp_timeout×(retries+1) + 1.0`：单包时长不变、批量（retries=0）实际等待不变，`stop_reason` 回归「传输层超时记 `error`」的既有语义（与 V7「两个超时层级」一节一致）。修复后 .21 一轮过。
  - **落库（产品服务层 `probe_mac_source`）**：.21 `210235233210J9000367`、.22 `210235233210J9000147`、.25 `2102352337DMK9000373` 三台全落。
  - **探针第 10 次同款（留痕）**：`probe_s2700_serial.py` 首版自写 `{"value": str()}` 喂 blob，而产品用 `encode_varbind` 产 `{"hex","text"}`/`{"int"}`——`_text/_int` 解析不到值，**三台恒 `parse=None`，差点把探针 bug 当成判据 bug**（与 AGENTS 第 ⑤⑥⑦⑧ 次同族：拿没核实过的形态喂同一段解析）。已照产品抄 `encode_varbind`。另：`entPhysicalClass` 枚举当日对落盘 RFC 4133 原文 L1387-1399 核过——**RFC 4133 枚举与 RFC 2737 旧版不同**（4/5/9/10 是 `backplane/container/powerSupply/fan`），草稿按旧枚举写的标签在核对时当场纠正（`chassis(3)` / `module(9)` 不受影响）。
  - **V7 回写**：§4.3.1 判据段（回退规则、证据链、保守边界三条、剩余风险、「四种取不到」第 ③ 条改写、接入点补参数修复）；§1.6 NetBox / SNMP::Info 两行；§7.3 模型镜像注释、§7.4 建表注释；`test/2026-10-22-entity-timeout/NOTES.md` 补 S2700 章节。

- **2026-10-22 10:09:11** **★ 3172「ENTITY 子树取不到序列号」归因被复测推翻：定性从「设备侧不响应」更正为「瞬时无响应，下一轮自愈」，序列号已落库 `3G2490033536`**。用户问「192.127.241.27（id=3172，S5735S-S48T4X-A / V200R022C00SPC500）型号比较新，为何还取不到序列号」——起因是 2026-10-21 实测留档里该台 ENTITY 四列 walk 全 `timeout`（单包 15s 无响应），当时据此把它写成了「取不到序列号的典型形态」。**按「先查探针、再归因设备」纪律做分层复测，三支实验全部指向同一结论：设备完全正常**：
  - **`test/2026-10-22-entity-timeout/probe_3172_entity.py`（分层探针）**：标量 GET / GETNEXT / GETBULK 三层 × 正常子树（ifDescr）与 ENTITY 对照，共 8 步——**3172 全部毫秒级返回**（`GET entPhysicalClass.0` 快速回 `No Such Instance`，`GETNEXT` / `GETBULK rep=1` 立刻回行）。「视图裁剪 47 子树」「固件 GETBULK 实现问题」「walk 层全局坏掉」三个假设**逐一证伪**（三层各有对照，判读矩阵三格都没落中——错的是前提，不是探针设计）。
  - **`probe_3172_reps.py`（maxRepetitions 扫描，决定性实验）**：按 `walk_column` 的真实请求形态（cursor = 列 base 不带 `.0`、`lexicographicMode=False`、`repetitions=64`——`_read_serial` 不传该参数用默认值）扫 64/32/16/8/4/2/1：**全通**，`GETBULK entPhysicalClass rep=64` **0.06s 返回 64 varbinds**，111 对照台同。「3172 不支持 rep=64」（该假设若成立还能顺带解释它的 `mac_source=unknown`）**同样证伪**。
  - **落库复核**：走产品服务层 `probe_mac_source`，`serial_number` 从 `NULL` → **`3G2490033536`**（`serial_changed=True`），`_read_serial` 直调同值。**「取不到」当场变成「取到了」。**
  - **归因**：同一台、同参数、同一台机器——10-21 那几秒设备没答话，与 AGENTS 已记的「407 一次 GETNEXT 只取到 47 行（整表 205）」同属**瞬时态**。**教训（第 9 次同款错误的变体）**：一次抓取的 `timeout` 只反映那几秒的设备状态；当时「系统组 GET 正常」**不足以**排除瞬时态（标量与 walk 是两次独立发包），把它写成「设备侧不响应 / 这台取不到」就是**把瞬时态定性成了稳定缺陷**。复现不了、隔天就变了的差异，定论前必须再测一次。
  - **回写**：V7 §4.3.1「四种取不到」第 ① 条更正（3172 改定性 + 复测证据 + 教训）；`mac_probe._read_serial` docstring 删去「3172 实测四列全超时」措辞、补瞬时态说明；`test/2026-10-21-serial/NOTES.md` 结论 3 与表格更正；新目录 `test/2026-10-22-entity-timeout/`（两支探针 + NOTES）。**chassis 三条件判据本身不变**，单轮「列残 → 不写、不覆盖原值」纪律也不变——3172 恰好证明该路径（不猜、不覆盖、重试自愈）是通的。

- **2026-10-22 09:09:31** **★ 新增整机序列号：`switches.serial_number` + 探测/旁路列采集双路回写 + 台账「序列号」列**。起因是用户要「交换机登记页面的已登记列表加序列号一列，没落库则追加采集与落库代码」。库里此前只有型号与固件版本，**两者都不唯一**——同型号同固件的 77 台无法互认，报修 / 资产盘点 / 换机比对没有按件核对的键。
  - **取值判据（三条件交集，缺一不可）：`entPhysicalClass == chassis(3)` 且 `entPhysicalContainedIn == 0` 且 serial 非空**。部件行（module / port / fan）的号**一律不选**——真机实测两台反证：407（eKitEngine S310，V600R023）光模块行带自己的部件号 `A4FBLBM`，「取任意非空行」在这台上就会把光模块的号写成整机号；111 / 2815 的 MPU module 行还复制了整机号，「这行有号」不代表「这行是整机」。真机验证留档 `test/2026-10-21-serial/probe_serial.json`（111 / 2815 / 3172 / 407 四台，纯 SNMP 只读），NOTES 同目录。
  - **§1.6 参照核查（AGENTS 前置步骤，已留痕）**：NetBox snmp-discovery 的 Device serial 章节（chassis 行判据、部件 SN 绝不选、取不到留空不猜——**正面参照**，「留空」在本方案细化为「保持原值不覆盖」）；`SNMP::Info::Entity::entity_derived_serial` 一手源码（「无父或 chassis」并集 + descr 正则 `serial#: xxx` 回退——**取判据语义、不取 descr 回退**，现场华为 descr 是 `HUAWEI S5720 Routing Switch` 形态，回退永远不命中）。**判据实现（三条件交集 + 四种取不到不写库）为自写**。**OID 对 RFC 4133 原文逐级核过并落盘 `vendor/mibs/huawei/ENTITY-MIB`**（与 IF-MIB 同一条抽取路径：`test/2026-10-15-oid-closure/fetch_entity_mib.py`，剔 59 行分页产物；MANIFEST 重生成为 24 条），`test_oid_sources` 新增断言钉住四个列号——**没有走 KNOWN_UNDOCUMENTED 例外表**，例外表是给 56813 那种真没有公开 MIB 的子树用的。
  - **四种「取不到」都不写库、不覆盖原值**（与 model / firmware 同一条纪律）：列残（3172 实测 ENTITY 子树四列全 `timeout`——单包 15s 无响应，设备侧不响应）、成功空表（不实现 `entPhysicalTable`）、chassis 行 serial 为空（**此时部件有号也不选**，不替设备猜身份）、blob 不带这三列（离线夹具静默跳过，**不记 `skipped`**——「夹具不带」与「列残了」在报告里要能区分）。
  - **代码**：`checks.py` 四个 OID 常量；`collect_columns.py` `SIDE_COLUMNS` 加 `ent_class`/`ent_serial`/`ent_contained_in` 三列 + `parse_entity_serial()`（判据唯一实现，探测与采集共用）；`collect_worker.apply_side_columns` 解析后写 `switches.serial_number`（同值不重写，报告带 `serial`）；`mac_probe._read_serial()` + `_read_identity` 顺带 walk 三列（每列 `snmp_timeout=max(1, timeout/3)` 切预算，读不到不影响 MAC 来源判定）；`services` 登记 / `_apply_identity` / 批量重探（`serial_filled` 计数与审计）/ `switch_public` 加字段；前端台账列表「序列号」列（空值「未回填」tooltip）+ 批量探测摘要「补上序列号 N 台」+ 单台探测结果三态提示。
  - **建表 `sql/dm8/012_switch_serial.sql`（照 006 模板，已在本机达梦执行，77 台全 NULL）**：`VARCHAR(64)`（RFC 上限 32，华为 ESN 实测最长 19，留余量）；**加列不回填**，也不在 `.sql` 里对全网发 SNMP——存量行靠批量重探（§4.3.7）逐台补。
  - **V7 回写**：§4.3.1 新增「整机序列号」段（判据、四种取不到、参照核查、接入点）；§1.6 Netdisco/SNMP::Info 行与 NetBox 行各追加序列号参照；§4.3 旁路列行、§4.3.7 落库表、§7.3 模型镜像、§7.4 建表语句同步。
  - **单测 532 项全绿**（新增 `EntitySerialTests` 7 项解析用例 + `apply_side_columns` 报告用例 + `_apply_identity` 序列号用例 + `test_oid_sources` ENTITY 断言）。

- **2026-10-21 17:05:43** **★ 端口名短名问题核查定案：更正「设备只认全名」的错误表述，落地两道闸（判定层 `skipped_port_name_mismatch` + 登记端口不改名）**。起因是问「`switch_ports.port_name` 存在短名怎么办」，核查结果**把问题的前提推翻了一半**：
  - **407（`V600R023C00SPC500`）不是问题设备，是反例**：只发 `display` 命令的只读探针实测——`display current-configuration interface GE1/0/1`（短名）读回 9 行配置，**`interface GigabitEthernet1/0/1`（全名）才报 `Error: Wrong parameter found at '^' position.`**；`display interface brief` 里那口就叫 `GE1/0/1`，库里 `port_name='GE1/0/1'` 与设备一致。脚本 `test/2026-10-21-shutdown-first/probe_407_portname.py`，留档 `probe_407_names.json`。**2815 要全名、407 要短名，两台方向正好相反**——原表述「设备接口视图只认全名」是拿 2815 的经验外推的，**照它把 407 那 24 个 `GE*` 口归一化成全名，会把本来能用的名字改坏、一条命令都发不出去**。
  - **全库体检（零设备开销）：2469 个端口与 `config_backups` 块名逐字相等、0 个不一致**。判据取「配置原文块名」是因为两台相反的实测都指向同一条规律——设备只认 `display current-configuration` 下那行 `interface X` 的写法。所以**当前没有活跃缺陷**，2815 那次是暂态（人工登记填的短名，采集 `ifName` 刷新后自愈），两道闸**防的是窗口期**（人工登记、设备改名、备份过期）。
  - **更正的三处错误表述**：`AGENTS.md` ⑥、V7 §5.6 第 2 条（扩写为「端口名自检」段，含实测、体检、两道闸与不做 SNMP 换名的理由）、V7 §15.9.2 ⑤（保留 2815 历史事实，标注泛化结论已作废 + 407 反例）；V7 §5.6.1 第 3 条同步标注「那是 319 这一台的事实」。
  - **两道闸**：① **判定层**（`enforce_plan._decide`，新参数 `plan_round(config_names=…)`）——`port_name` 与该台块名**都不互认**（`running_config.name_keys` 长短互认）才拦，`reason=skipped_port_name_mismatch`，**不投递、不连设备**；**缺备份 = 不校验**（`services.latest_config_block_names` 对没有备份的台不进返回值），因为**漏拦截比多一次失败更糟**（名字真错时执行器会响亮失败、回显解析记 `result=failed`）。取数在 `collect_worker`（`assemble_round` 声明「不碰数据库」，块名由有 session 的这层算好传进去）。② **登记端口不改名**（`services.set_port_role` 只改 `role`）：`port_name` 的真相是 SNMP `ifName`、由采集回写，与「端口下发的变更不回写 `switch_ports`」同一条单一真相原则；**人工覆盖它正是 2815 那次报错的成因**；响应返回**库里的名字**与 `port_name_changed`。
  - **为什么不做「下发前统一换成全名」/方案 B 重试 /方案 D SNMP SET**：`ifName` 与块名本就一致，**没有通用的「正确名字」可换**；方案 D 是 V7 §5.6 第 2 条已设计、§5.6.1 已记搁置理由的路（无写 community 列，不为走 SNMP 新增明文写凭证），且只改运行态会让 §5.6.2 的「配置与快照比对」直接判 `config_match` 而端口其实还关着——**解除判据要先重写**，故不做。
  - **§1.6 参照核查（留痕）**：已查全表——Netdisco README 明写 *"It does not use CLI access"*（不碰 CLI）；PacketFence 写操作只有 SNMP SET（`ifAdminStatus`、`ifLinkUpDownTrapEnable`）与 RADIUS、**没有 SSH CLI**（2026-10-14 逐行核 `lib/pf/Switch.pm`，143,589 字符）；Oxidized 只读、ntopng 只轮询、NetBox 不存设备凭证、ntc-templates 只解析。**没有任何一个 §1.6 项目处理「CLI 接口视图参数名」（要么不写设备、要么不用 CLI 写）——已查过，无现成做法，本节自写。**
  - **顺带修掉一处引用失效**：代码与文档里 10 处「§5.6 第 2 条 ②b / ②c」引用**指向 V7 中不存在的编号**（②b/②c 只是 `enforce_plan._decide` 的内部步骤序号），已改为 §5.1（判定层护栏清单，新增「端口名自检」段）与 §5.6 第 2 条「端口名自检」；V7 §5.1 的「新增两种跳过」改为三种、改动清单补一条。
  - **单测 522 项全绿**（512 + 9 项 `PortNameGuardTests` + 1 项 `set_port_role` 不覆盖名字）。**用户选定方案：C（治本）+ A（计划期拦截），B/D 不做**。

- **2026-10-21 15:50:52** **★ 采集驱动的阻断闭环在真机上验通了**（用真机上真实存在、白名单里没有的未授权 MAC）。目标：111（`192.127.241.26` / S5720-52P-LI-AC / V200R010C00SPC600）的 `GigabitEthernet0/0/9`（ifIndex 13），MAC `24:97:ed:1b:d3:29`（台账 `is_authorized=False`、不在白名单、`mac_count=1`）。脚本 `test/2026-10-21-shutdown-first/trial_collect_driven.py`，留档 `trial_collect_results.json`；V7 §5.6.1 末新增「第二次：采集驱动的闭环」。
  **为什么做这一轮**：上一次真机闭环（11 步）里「发现了一个未授权 MAC」是**合成事件**（演练口是空的，采集不产事件），**差的就是「发现」那一步**。这一次那个口上有真实设备，`unauthorized` 事件**由采集自己算出**。
  **★ 同一轮采集在四种模式下各走一遍，事件类型一级一级变**（这是判定层与执行器的分界线）：
  | 模式 | 事件 | 含义 |
  |---|---|---|
  | 无策略 | `no_policy` | 没有规则，只告警 |
  | `off` | `enforce_held` | 判定完成、**未投递**（**一条 SSH 都没开**） |
  | `dry_run` | `enforce_dry_run` | 读设备配置、返回「将下发什么」，**不写库、不发命令**（detail 明写 `interface GigabitEthernet0/0/9 | shutdown`） |
  | `apply` | **`enforce_sent`** | 真下发、设备确认、落库（detail 写 `action=shutdown snapshot_id=119 block_record_id=81`） |
  **`apply` 这一轮的完整证据**：设备侧配置里出现独立一行 ` shutdown`、**running-config 哈希已变**、SNMP `ifAdmin=2`/`ifOper=2`（**那台设备真的断了约 3 分 40 秒**）；库内 `block_records` 一行（`result=success`、`action=shutdown`、`cmd='interface GigabitEthernet0/0/9\nshutdown'`、`released=false`）+ `port_config_snapshots` 一行（`link_type=access`、`access_vlan=321`、`admin_status=up`）；解除走**两次**接口（第一次 `mark_released=false` / `sendable=true` / 给草稿 `undo shutdown`，照草稿下发后第二次 `mark_released=true` / `released=true` / `reason=config_match`）；复原后配置里没有 ` shutdown` 行、**哈希逐字节回基线**、SNMP 回到 `ifAdmin=1`/`ifOper=1`、台账仍 `online` 且 `miss_rounds=0`（**没被误判成离线**）。
  **审计链完整**：`policy.create` → `collect.manual` → `block.release`（`config_differs`）→ `block.release`（`config_match`、`applied=true`）→ `policy.disable`。
  **收尾**：策略 229 已停用（`scope_key` 置 NULL）、应用已切回 `ENFORCE_MODE=off`、端口 `oper=up` / `admin=up` / `mac_count=1`。
  **★ 脚本自身的一个 bug（留痕）**：第一版把事件查询的时间下界写成「采集启动响应里的 `started_at`」——**那个字段在**状态**响应里，启动响应只有 `round_id` 与 `started`**，于是下界成了空串，事件查询恒为空，把「事件确实有」报成了 FAIL（第 2、2b 步）。**事件本身由直接查库确认无误**（`unauthorized` + `enforce_sent` 同在 07:45:06 那一轮）。已改为取本地 UTC 时刻减 1 分钟；**没有为这个脚本 bug 再跑一次设备**——再断一次设备换一份「脚本日志全绿」的留档不值当。

- **2026-10-21 11:32:16** **`isolate_vlan` 代码退场（退场计划第 5 步落地）：阻断只剩 `alert` / `shutdown` 两条动作**。删除 `backend/netpulse/precheck_service.py`、`backend/netpulse/vlan_egress.py` 与 3 个测试文件（`test_precheck_service` / `test_precheck_dm` / `test_vlan_egress`），执行器与判定层去掉 isolate 分支，预检端点删除。单测 **512 项全绿**（净减 72 项：删掉的预检/位图用例 26 项 + 改造的 isolate 用例）。V7 §5.2 / §5.5 / §5.5.1 / §5.6 第 2 条 / §7.2 / §7.3 / §8.3 / §十八、`AGENTS.md`、`sql/dm8/001_schema.sql` 已同步。
  **★ 口径改了一处，从「降级」改成「跳过」**：退场前 `isolate_vlan` 的固件未确认 / 预检不过，一律**降级成 `shutdown` 并显式留痕**；现在**一条命令都不发**（判定层 `action_disabled` 跳过，执行器 `action_disabled` 拒绝）。
  **为什么改**：降级规则是为「这个动作**可用**但这台设备**不支持**」设计的；退场后它是「这个动作**停用**」。**停用的动作顶替成断链路的动作，正是 §5.2 第 6 条当年禁止的「静默替换」——只是方向反过来了。** 留痕照旧（`detection_events` 记 `action_disabled`，`block_records` 只留一条 `result='failed'` 且 `released=true` 的失败审计行，**不是**「已阻断未释放」的记录）。
  **删掉的是代码，不是证据**：V7 §5.5、§5.6 第 2 条、§15.9.2 的**设计与实测留档全部保留**，并在三处标了「已退场 / 恢复落点」。恢复落点写进 V7 §5.2：固件白名单的 8 个串从 `test/2026-10-21-firmware-whitelist/results.json` 取（**与 `SHUTDOWN_TESTED_FIRMWARES` 固件串完全相同**）。
  **数据库列保留不删**：`switch_ports.isolate_vlan_id` / `precheck_status` / `precheck_time` 与 `block_policies.isolate_vlan_id` **保留但不再写入**（库内仍有 2469 行 `precheck_status='unknown'`）——**不做带数据的 `DROP` 迁移**。
  **连带改掉的接口语义**：预检端点 `POST /api/v1/switches/{id}/ports/{ifindex}/precheck` **已删除**（原先 410，现为 404/405）；策略接口收到 `isolate_vlan` / `isolate_vlan_id` 仍 `400 isolate_vlan_disabled`。
  **历史记录怎么办**：`action_taken='isolate_vlan'` 的旧 `block_records`（当前 0 条）在 `load_block_effect` 里**按「仍在阻断」处理**——看不懂阻断效果时宁可多等一轮，也不要重复下发。
  **★ `trunk_path.py` 变成「没有生产调用方」的模块**：它原来唯一的生产调用方就是预检服务（`precheck_service`），而它**属于 §二十一（上联 trunk 追加 VLAN，三期）**——那条路径要用同一套「等长最短路 + 每一跳查放行」的判据，所以**留着**。但放行判据模块 `vlan_egress` 已删，`uplink_plan` 的 `edge_verdicts` 现在只能由外部注入，不给时一律 `unknown / egress_unsampled`（**这个默认值不许改成 `pass`**）。已在模块头写明。
  **★ 顺带修掉一个设计缺陷**：`enforce_draft.draft_block()` 原来把 `isolate_vlan` 降级成 `shutdown` 草稿，而**执行器只认 `shutdown`**——于是「固件在隔离清单但不在 shutdown 清单」这组组合根本走不通（3-5 扩充后 6 种固件都落在这组里）。降级路径本身就是错的，现在 `isolate_vlan` 与其它未知动作一样：`sendable=False`、**没有命令**。
  **应用已重启加载新代码**（PID 41968），并做过接口冒烟：建 `isolate_vlan` 策略 → `400 isolate_vlan_disabled`；预检端点 → 404；建 `shutdown` 策略 → 200、`scope_key=port:319:5`，停用后 `scope_key` 置 NULL。

- **2026-10-21 11:01:41** **真机闭环演练跑通一次：一条 `port` 级 `shutdown` 策略从建策略到解除走完 11 步，全过**（退场计划 `test/2026-10-21-shutdown-first/`；脚本 `trial_block_chain.py`，留档 `trial_results.json`）。V7 §5.6.1 末新增「真机闭环演练」小节，§十八同步。
  **演练对象**：319 / `Ethernet0/0/1`（ifIndex 5）——3-5 与 shutdown 白名单扩充都在这个**空的 up access 口**上跑过。
  **11 步**：建策略（`POST /api/v1/policies`，`scope_key=port:319:5`）→ 判定层入队 → **`dry_run` 投递（`('interface Ethernet0/0/1', 'shutdown')`，`block_records` 行数 2 → 2 不变）** → **`apply` 投递（`result=success reason=tested_shutdown`，设备已确认）** → 落库（`block_records` 1 行 `success/shutdown/released=false` + `port_config_snapshots` 1 行）→ 设备侧复核（配置里有独立一行 ` shutdown`、哈希已变）→ **解除接口第一次**（`mark_released=false`、`released=false`、**`sendable=true`**、`reason=config_differs`，**给草稿** `interface Ethernet0/0/1` + `undo shutdown`）→ 照草稿下发 → **解除接口第二次**（**`mark_released=true`、`released=true`**、`reason=config_match`）→ 端口复原（配置里没有 ` shutdown` 行、**哈希逐字节回基线**、SNMP `ifAdmin=1`/`ifOper=1`）→ 策略停用。
  **★ 这次演练确认的三件事**：① **`dry_run` 真的只读**——读设备配置、返回「将下发什么」，不写库不发命令；② **解除接口不会替人下发恢复命令**（§5.6.2 的设计）：第一次点它给的是**草稿**（`sendable=true` 表示这条命令在已实测固件上可以照抄），人执行后再点一次、配置一致才 `released=true`——**「`released=true`」的前提是「设备配置已与快照一致」，不是「点一下就复原了」**；③ 端口名必须能进接口视图（全名一次通过，短名会报 `Wrong parameter`）。
  **★ 演练的边界，不要夸大**：**判定层之前那一步——「采集发现了一个未授权 MAC」——是合成的**。演练用的口是空的（`mac_count=0`），采集不会产生 `unauthorized` 事件，**没有事件就没有阻断可投**。**采集驱动的闭环仍未验证**，差的就是发现那一步；而且现在 `ENFORCE_MODE=off` 下采集轮只判定不投递，**要靠采集真的触发阻断，前提是有一台口上真的有未授权 MAC 的设备**。
  **收尾**：策略已停用（`scope_key` 置 NULL）——**留着 enabled 的 `shutdown` 策略，下一轮就可能再关这个口**；应用已切回 `ENFORCE_MODE=off`；库内留下 3 条 `released=true` 的 `block_records` 与 3 份快照作为演练留痕。

- **2026-10-21 10:49:05** **`shutdown` 固件白名单从 2 条扩到 8 条，真实可阻断面 10 台 → 71 台**（退场计划 `test/2026-10-21-shutdown-first/` 第 1、2 步）。新增测试目录 `test/2026-10-21-shutdown-whitelist/`（`probe_shutdown.py` + `evidence/` + `results.json`）；`checks.SHUTDOWN_TESTED_FIRMWARES` 扩到 8 条；单测 **584 项全绿**（新增 1 项清单断言）。V7 §5.6 第 2 条、§15.9.2 ⑤、§十八 与 `AGENTS.md` 已回写。
  **为什么先扩它**：`shutdown` 原来只有 2 种固件实测过（**10 台**），而 `isolate_vlan` 的固件清单有 8 条（71 台）——**删掉 `isolate_vlan` 本身不扩大可阻断面**，得先把 `shutdown` 扩到同样 8 种固件，减法才成立。
  **实测做法**：每种固件只解一台，在**没有终端的 up access 口**上走「下发 `shutdown` → 读回 → `undo shutdown` → 读回 → **running-config 哈希逐字节回基线**」。**全程不下发 `save`。** **7/8 通过**（319 / 848 / 882 / 2873 / 2820 / 2815 / 2892）；**111 按硬条件跳过**——它的候选口 `mac_count=1`（口上有终端，动了就是真的踢人），而该固件 2026-10-17 已实测入册，**不影响覆盖**。
  **四段判据全过才算通过**：① 回显无 `Error:`；② 读回配置里出现**独立一行 ` shutdown`**、SNMP `ifAdminStatus=2` 且 `ifOperStatus=2`、CLI PHY 列是 `*down`；③ `undo shutdown` 后配置里**没有** `shutdown` 行、`ifOperStatus` 回到 1、PHY 回到 up；④ **哈希逐字节回基线**。
  **选口的硬前置写进了脚本**：`mac_count` 必须是 0，且 `switches.last_collect_time` **在 30 分钟内**——`mac_count` 用的是执行前**当场重跑的一轮采集**（2026-10-21 02:23 UTC，`task_runs#272`，**77/77 成功**），不是库里 2 小时前的旧值。**上一轮（00:06 UTC）那 17 台 `partial_walk` 失败本轮全部成功，是瞬时问题，不是设备缺陷。**
  **★ 顺带发现一处产品问题（待处理）**：`switch_ports.port_name` **有时是 MAC 表 `Learned-From` 列的短名**（2815 那时是 `GE0/0/18`），而设备接口视图**只认全名**（`GigabitEthernet0/0/18`）——`interface GE0/0/18` 报 `Error: Wrong parameter found at '^' position.`，**进接口视图就失败、命令一条都没发出去**。采集刷新成全名后那台才通过。**阻断下发用的端口名必须能进接口视图**；407 那台 CE 的 24 个 `GE*` 口是短名，这条路上要单独处理。已记进 V7 §5.6 第 2 条与 §15.9.2 ⑤，**修复方案未定**。
  **剩余 6 台（821 / 2876 / 851 / 853 / 881 / 407）仍然不可阻断**：up 的口全挂着真实终端，或不是 VRP。**「清单 8 条」不等于「全网 77 台都能阻断」。**

- **2026-10-21 10:17:23** **`isolate_vlan` 暂停启用（退场计划第 3、4 步落地）**：`shutdown` 路径补上**端口类型**与 **voice VLAN** 两道闸 + **单台单轮上限**；策略接口与界面只开放 `alert` / `shutdown`；预检端点返回 `410`。单测 **583 项全绿**（新增 13 项）。V7 §5.1 / §5.2 / §5.5 / §5.6.1 / §8.3 / §十三 / §十八 与 `AGENTS.md` 已同步。
  **为什么先补闸再收动作**：`shutdown` 路径原先只认 `role='user'`，而 `link_type` 与 voice VLAN 的检查**只存在于隔离 VLAN 的预检里**——隔离退场后这两道闸会跟着消失。先补闸，再收动作，顺序不能反。
  **★ 三道新闸**：① **trunk / hybrid 不自动阻断**（`reason=skipped_not_access`），带 `port trunk allow-pass vlan` 的口同样排除。**判据是「没有 trunk 特征」而不是「`link_type == 'access'`」**——VRP 上 access 是默认值，`display current-configuration` 常常不打印 `port link-type access`，全库 917 个 `link_type IS NULL` 的口绝大多数就是这种默认 access 口；按「不是 access 就拒绝」会把它们全误伤。② **带 voice VLAN 的口不自动阻断**（`reason=voice_vlan_present`）：**库里的 `switch_ports.voice_vlan` 恒为空**（没有任何解析器写它，`parse_port_config` 也没有该字段），所以判据只能读**设备原文**——`undo voice-vlan` 这类撤销行不算。③ **单台单轮最多 5 个**（`checks.MAX_BLOCKS_PER_SWITCH_PER_ROUND`），超出的记 `skipped_quota`，只写 `detection_events`、不写 `block_records`、不下发命令，下一轮重新判定。**`isolate_vlan` 时代靠预检天然限流，`shutdown` 没有这道闸。**
  **执行器要再判一遍**（`enforce_exec.live_refusal_reason`）：判定层读的是库里的 `link_type`（**人工配置备份**刷的，可能过期），执行层读的是**当前设备原文**——`display current-configuration interface <port>` 本来就在下发前读过一次，直接复用。两者不一致时**以设备为准**。**拒绝发生在写快照之前**：拒绝了就不该留下「已经准备阻断」的快照痕迹。
  **动作收敛不静默**：策略接口收到 `action='isolate_vlan'` 或 `isolate_vlan_id` 一律 **`400 isolate_vlan_disabled`**——静默忽略会让调用方以为隔离策略建成了。`checks.BLOCK_ACTIONS` 收敛为 `("alert", "shutdown")`。界面动作下拉只剩「告警」「关闭端口」。**引擎仍能处理历史 `isolate_vlan` 策略**（当前 0 条），代码删除排在退场计划第 5 步。
  **预检端点返回 `410 precheck_disabled`**（**鉴权保留**，未登录仍是 401）：让还在调用的脚本拿到明确原因，而不是 404 或「预检成功但永远没有 pass」。预检三列与 `precheck_service` / `vlan_egress` 代码**保留但停用**。
  **这是暂停不是删除**：V7 §5.5 全文与 §5.6 第 2 条的实测留档**保留**——它们是这条路线的唯一依据，删干净就再也拼不回来。恢复条件写在 V7 §5.2。

- **2026-10-21 09:58:48** **`isolate_vlan` 退场路线拍板：先扩 `shutdown` 实测，再删 `isolate_vlan`**；执行计划落盘 `test/2026-10-21-shutdown-first/`（计划 + `NOTES.md`）。**V7 与代码本轮均未改动**，`ENFORCE_MODE=off`，`block_policies` / `block_records` / `port_config_snapshots` 仍为 0 行。
  **为什么不是立刻删**：`isolate_vlan` 当前**一台都执行不了**（`precheck_status` 2469/2469 全 `unknown`），而 `shutdown` 实测只有 **2 种固件 / 10 台**。立刻删不会扩大可阻断面，只是把「将来可能到 71 台」的路径砍掉；先把 `shutdown` 实测扩到同样 8 种固件（71 台），再做减法才成立。**6 台（821 / 2876 / 851 / 853 / 881 / 407）无论删不删都不可阻断**，因为没有空的 up access 口，或不是 VRP。
  **★ 本轮核对出一个既有缺陷**：`enforce_draft.draft_block()` 把 `isolate_vlan` **无条件**降级成 `shutdown` 草稿并按 `SHUTDOWN_TESTED_FIRMWARES` 判 `sendable`，而 `enforce_exec.execute()` 在进入 `port default vlan` 分支之前就先看它。实测 `V200R021C10SPC600` / `V200R019C10SPC500` 的 isolate `sendable=False`——**3-5 新入册的 6 种固件即使预检 `pass` 也发不出隔离命令**，预检不过时也不会按 §5.5 降级下发 `shutdown`，而是直接 `failed / firmware_not_confirmed`。扩白名单后会变成「可降级下发 `shutdown`」；**第 5 步随 isolate 一起消失，若推迟则必须单独修判据**。
  **★ 第二个洞**：`switch_ports.voice_vlan` **0 行非空**——`apply_link_fields` 从不写它、`parse_port_config` 没有该字段，所以「`voice_vlan` 非空才拒绝」这条护栏**当前恒不触发**。而 `shutdown` 路径现在只认 `role='user'`，比 `isolate_vlan` 少 `link_type='access'` 与 voice VLAN 两道闸（`role='user'` 2054 个，含 10-20 测试事故误标的 161 个；`link_type` 917 个 `NULL`）。计划要求第 3 步先补护栏：决策层判 `link_type`、执行层读设备原文判 `voice-vlan`、并加单台单轮阻断上限。
  **顺序硬约束**：第 4 步「隐藏 isolate」必须早于第一条真实策略创建——否则扩完白名单后，一条 `isolate_vlan` 策略会按降级规则直接下发 `shutdown`。
  **待拍板**：D1 单台上限（建议 5）、D2 voice VLAN 判法（建议执行层读原文）、D3 是否立即 `DROP` 列（建议不删）、D4 预检端点停用方式（建议先 `410`）。

- **2026-10-21 09:13:25** **「预检不过降到哪」定案：降级 `shutdown`，不退回 `alert`**（2026-10-21 人工拍板），并补上降级留痕的缺口。V7 §5.5 执行规则、§6.2 时序图已改成与实现一致，并新增一张「降级去向一览」表。
  **背景**：§5.5 的字面写的是「任一不满足就拒绝并降级 `alert`」，而执行端（`enforce_exec.check_precheck_columns`）做的是**降级 `shutdown`**。上一轮接线时按「不满足就降级 shutdown」统一处理，**与规格字面不一致**。本轮由人拍板**保持 `shutdown`**，并把规格改成这样——**规格必须跟上**，否则下一个照字面改的人会把实现改回 `alert`。
  **为什么不退回 `alert`（写进 V7 的三条理由）**：① 动作是**策略给的**（人明确配了 `isolate_vlan`），预检只是「能不能用 isolate_vlan」的判据；退回 `alert` 等于**静默撤销人的策略意图**，而 §5.2 第 6 条明写**禁止静默替换**；② 预检不过时 `shutdown` 的破坏性**并不比 `isolate_vlan` 小**（一个断链路、一个把终端挪进不通的 VLAN），既然隔离不可用就退成更弱的 `alert`＝**放跑**，代价高于断链路（断链路有明确恢复路径、有 `block_records` 记录、有解除接口）；③ `isolate_vlan` 的前提是「把终端挪进一个**通的** VLAN」，预检不过说明这个前提不成立，此时任何端口动作都不该被解释成「做了隔离」。
  **★ 顺带修掉一个留痕缺口**：`enforce_service.outcome_events` 对 `degraded` 的结果只写 `action=shutdown snapshot_id=… block_record_id=…`，**没有写降级原因**——而 §5.2 第 6 条要求 `detection_events.detail` 写明 `requested=… executed=… reason=…`。后果是事后只看告警行分不出「按策略就该 shutdown」和「本来要隔离、预检没过才降级」。已补上，并加 1 项单测钉住。
  **降级去向现在统一了**：固件不在实测清单、库内预检三列不过、设备侧两条预检（目标 VLAN 有网关 / 被 trunk 承载）、端口类型不对——**四种都降级 `shutdown`，没有一处降级 `alert`**。而 `alert` 仍是「没有策略」与「上不了阻断队列」时的默认动作（§5.2 第 3、4 条）。
  **另加一条说明**：§6.2 时序图里「shutdown 优先 SNMP set。isolate_vlan 走 CLI」的「优先」指的是**传输通道**（`shutdown` 能走 SNMP SET，`isolate_vlan` 只能走 CLI），**不是动作优先级**——这一句被误读过的可能性不低，V7 里已写明。

- **2026-10-21 08:40:08** **3-5 固件白名单扩充：8 条实测入册，4 种固件入不了册**。新增测试目录 `test/2026-10-21-firmware-whitelist/`；`checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` 从 1 条扩到 **8 条**；修掉产品代码 `NetmikoChannel.read_port_oper_line` 的**子串匹配缺陷**；`enforce_exec.execute` 新增判据注入口 `confirmed_firmwares`。**569 项单测全绿**；V7 §5.6 第 2 条与 §15.9.2 ④ 已回写。
  **实测做法**：每种固件**只解一台**，在**没有终端的 access 口**上走 §15.9.2 ② 的 C3-1 ~ C3-10（下发 → 读回 → **链路保持 up** → 改回 → **running-config 哈希逐字节回基线**）。**全程不下发 `save`**。8/8 全过：`V100R006C05`/319、`V200R010C00SPC600`/111（回归）、`V200R019C10SPC500`/848、`V200R020C10SPC500`/882、`V200R021C00SPC100`/2873、`V200R021C01SPC200`/2820、`V200R021C10SPC600`/2815、`V200R022C00SPC500`/2892。
  **选口口径的硬条件**：`oper_status='up'` 且 **`mac_count=0`**——**口上有终端就等于真的踢人**。`mac_count` 用的是执行前**当场重跑的一轮采集**（125 秒），不是库里 13 小时前的旧值；重跑后 821 / 851 / 853 / 881 / 2876 的候选口全部变成「有终端」，直接改变了可测范围。
  **★ 四种固件仍然入不了册（是「测不了」，不是「没测」）**：`V200R008C00SPC500`（**全网只有 821 一台**，7 个 up 的 access 口全挂真实终端）、`V200R011C10SPC600`（**全网只有 2876 一台**，2 个 up 的口各挂 1 个终端，异地无法插线）、`V200R019C00SPC500`（851/853/881 同上）、`V600R023C00SPC500`（**YunShan OS / CE，不是 VRP**，且一个 access 口都没有，超出「第一版只适配华为 VRP」范围）。**down 的口测不出「链路保持 up」**，而 §5.6 第 2 条要求三段全过，缺一段就不入册。**要补这三种，需要的是「一个 up 的、没有终端的 access 口」——插根线即可，不用动任何有终端的口。**
  **★ 修掉一个产品缺陷**：`read_port_oper_line` 原来写 `display interface brief | include <端口名>`，**那是子串匹配**——`Ethernet0/0/1` 会把 `Ethernet0/0/10`~`Ethernet0/0/18` 一起捞出来，下游取「最后一行」判链路状态就**判到了别的口**：在 319 上把 `Ethernet0/0/1` 判成 `*down`，而**同一时刻 SNMP 的 `ifOper` 明确是 1**。改成**读全量再按整列相等挑行**，并补 2 项单测钉住。**端口名是另一个端口名的前缀时，设备端过滤与本地 `include` 一样会错。**
  **执行器加注入口 `confirmed_firmwares`**（与 `enforce_plan.plan_round` 同款）：白名单扩充后，两份清单（`isolate_vlan` 与 `shutdown`）**出现交集**，「在 shutdown 清单里但不在 isolate 清单里」的固件串已经不存在了，判据造不出这组组合。**生产代码不许传**。
  **★ 白名单扩充 ≠ 隔离会被启用**：这 8 条只过了「固件能力」这一关。真正下发 `isolate_vlan` 还要 §5.5 的**预检三列 `pass` 且未过期且 VLAN 一致**——而 2026-10-20 的真机预检**几乎拿不到 `pass`**（远端有设备读不到、或 LLDP 路径缺失，见 §5.5.1）——加上端口是 access、无 voice VLAN、目标 VLAN 无网关且不被 trunk 承载。**所以这 8 种固件目前仍不会真的走隔离。**
  **环境事实（不是代码问题）**：`2798` / `2802` 的 **SSH 22 端口连不上**（SNMP 通、22 不通），同固件换 `2815`；`848` 上 **VLAN 190 根本不存在**（库里的 `access_vlan` 只反映「哪些 VLAN 有 access 口在用」，不是全部 VLAN），目标改为 189。
  **仍未做**：上述四种固件的补测（需要 up 的空口）；**`shutdown` 的实测清单仍只有 2 种固件**（`V200R022C00SPC500` / `V200R010C00SPC600`）——**其余 10 种固件的 `shutdown` 仍不可发送**，这一项不在 3-5 范围内（测 `shutdown` 会真的断链路，需另行授权）。

- **2026-10-20 16:37:56** **预检服务接线完成**（3-4 的后半段）：新增 `backend/netpulse/precheck_service.py` 与端点 `POST /api/v1/switches/{id}/ports/{ifindex}/precheck`；执行端（`enforce_exec`）现在**认端口的预检三列**，不满足即降级 `shutdown`。新增 32 项单测（18 项离线 + 7 项达梦 + 7 项执行端闸门），**564 项全绿**；V7 新增 §5.5.1，§8 接口表补一行。
  **为什么这次是「接线」而不是「再加一个函数」**：V7 §5.5 从 V5 起就写着「执行端认时间，不认过期的 `pass`」，但 `switch_ports.precheck_status` / `precheck_time` / `isolate_vlan_id` 三列**从来没有被写过**，执行端也从来不看它们——写下来的是规则，没落地的是路径。今天补上的是这条路径。
  **三层结构，异步层不碰 ORM**：`load_context()`（同步，装载库内事实）→ `evaluate()`（异步，设备读取 + 路径 + 三态）→ `persist()`（同步，写三列 + 审计行）。**异步层碰 Session 是错的**：`Session.commit()` 会把实例 expire 掉，之后读列会发同步 SELECT，在事件循环里就是阻塞。凭证在 `load_context()` 阶段解好放内存，**不进返回值**。
  **入口护栏 `400`（不写库）**：端口必须 `role='user'`、`link_type='access'`、`voice_vlan` 为空；交换机在用且是华为；VLAN 在 1–4094。给 trunk 口做隔离预检没有意义，写进去只会让后来人误读成「这个口可以隔离」。
  **★ 远端终点扫「全部在用华为」，不扫「拓扑上连通的」**：远端终点是「其他已纳管华为上含该 VLAN 的交换机」，所以每台各做一次 `dot1qVlanStaticName.<vid>` 定点 GET（并发 8）。缩小范围的理由不成立——**LLDP 缺失的交换机本来就不在连通集合里，把它算进「没有远端终点」就会得出假的 `pass`**。
  **★ 远端有任何一台没读到，本条就是 `unknown / remote_unread`**：§5.5 明写「不把未读当成没有」——漏读一台就可能漏掉一个持有该 VLAN 的远端终点，「只在本机隔离」这个 `pass` 就是假的。凭证不全（v3 却没填 auth/priv）的设备按「没读到」算，不带崩整轮。
  **★ 每一跳查两端**：路径 `A → B → C` 要过 A 朝 B 的口、B 朝 A 的口、B 朝 C 的口。**只查路径方向的本端口会漏掉「对端口不放行」这一半，而漏掉的后果是假通过**——终端被挪进一个上联其实不通的 VLAN，既没有三层也没有二层。任一端读不到就是 `unknown`。
  **LLDP 邻接按无向处理**（补反向边）：LLDP 双向可见，但我们只在采集到的那台留了记录；不对称化会系统性缺边，把「其实有路」判成 `fail`。补出来的反向边没有本端口 → `unknown`，宁可 unknown 不假通过。
  **执行端新增闸门**（`enforce_exec.check_precheck_columns`）：`precheck_status = pass`、**未过期**、**预检 VLAN 与策略 VLAN 一致**，任一不满足就降级 `shutdown` 并留痕。**缺三列也降级**——从没预检过就是没有依据，不能当默认通过。既有 isolate 用例因此全部改写，并补了 6 个闸门用例（缺三列 / fail / unknown / 过期 / VLAN 不一致 / 无时间戳）。
  **`PRECHECK_TTL` 的唯一定义挪到 `checks.PRECHECK_TTL`**：预检服务写 `precheck_time`、执行端判过期，两边用同一个数；两处各写一个就会漂移成「写的时候算 1 小时、读的时候算 30 分钟」。
  **`vlan_egress` 重构成设备层 + 单口层**：`read_vlan_egress()` 返回「放行该 VLAN 的桥端口集合」，`check_uplink_egress()` 变成薄封装。**egress 位图按 VLAN 索引、与端口无关**，所以同一台设备判多个上联口时只读一次（既有 29 项单测全绿，行为未变）。
  **仍未做**：跨进程 per-host 锁（§2.4）没有，预检与采集轮可能同时访问同一台设备；`isolate_vlan` 仍因固件白名单只有 `V200R010C00SPC600` 一台而全网降级 `shutdown`；**真机未跑**（预检要读 77 台，得排设备窗口）。
- **2026-10-20 16:55:40** **预检真机跑通，并当场否掉两处实现**（上一条的续）：`live_precheck.py` 走产品服务在 111 / `GE0/0/1` / VLAN 321 上跑通一遍（只读设备，写三列 + 审计行），**567 项单测全绿**。
  **真机结果**：扫 77 台在用华为的 `dot1qVlanStaticName.321` 用时 **6.0–19.8 秒**（并发 8，慢台拖尾）。库里的 LLDP 是 03:47 的（超 60 分钟新鲜度门槛）→ 判 `fail / no_path_or_too_long`，**这是规则在起作用，不是缺陷**；刷新 111 / 3172 / 406 的 LLDP 后路径出来：`[[111,3172],[111,406]]`，逐跳判据 `111→406` pass、`111→3172` pass、`3172→111` pass、`406→111` **unknown**（对端没记录这条 LLDP 邻居，反向边没有本端口 → **宁可 unknown 不假通过**）。前三条 pass 与 CLI 一致。
  **★ 被真机否掉的第一处：「远端终点按 VLAN 名字匹配」。** 我先按「`dot1qVlanStaticName` 是身份标识、同名才是同一个业务 VLAN」写进了代码，**真机第一跑就卡死**：111 的 VLAN 93 / 195 / 321 三个的 `dot1qVlanStaticName` **全是空串**——现场绝大多数 VLAN 根本没名字，按名字匹配等于把预检永远卡在 `unknown`。**802.1Q 的 VLAN 号是全局的**，同号即同一广播域，所以判据回到**按 VLAN 号**，名字只记在结果里供人看。这条已回写 V7 §5.5.1。
  **★ 被真机否掉的第二处：沿用 `get_instance` 的默认外层 15 秒。** 2887 / 2888 报「单包超过 15.0s 未返回」——**外层 15 秒比传输层的 8 秒 × 2 次还短，第二次尝试根本没发生**。预检改为显式 `timeout=30`（传输层仍是产品默认 8 秒 / 1 次重试），改完这两台就读到了。**「一个包等多久」有两个地方管着，只调一个等于没调。**
  **另外补了逐边明细**：`_check_hops` 现在返回每条边的 `status` 与 `reason`（`in_egress` / `not_in_egress:bridge_port=N` / `port_not_trunk` / `edge_port_unknown` / `egress_*`），并写进接口结果。**`unknown` 不带原因就是让人自己猜**——运维看到「某一跳没放行」却不知道是「那个口不是 trunk」还是「位序没实测」，就只能去翻代码。
  **仍未做**：跨进程 per-host 锁；`isolate_vlan` 全网降级 `shutdown`；**406 侧那条 LLDP 邻居没被匹配上台账**（采集侧的匹配率问题，不在本轮范围）。

- **2026-10-20 16:08:26** **3-4 隔离预检补远端 VLAN 表落地，并把「位序」这个坑实测清楚**（缺口 B5）。新增 `backend/netpulse/vlan_egress.py`（`check_uplink_egress()` 三态、`parse_port_list()`、`EGRESS_OFFSET_BY_FIRMWARE`）与 `trunk_path.verdict_of_paths()`；`uplink_plan()` 新增可选 `edge_verdicts`，不传时仍是 `unknown / egress_unsampled`（**默认值不许改成 pass**：「没去读」与「读到了都放行」在库里是同一个 `precheck_status` 值）。新增 29 项离线单测，**532 项全绿**；V7 §5.5、§15.1 已回写。`method` 这类只有 `walk_column` 认的参数不再转发给 `get_instance`（否则是运行期 `TypeError`，启动时发现不了）。
  **为什么要做**：§5.5 第 2 条一直停在「样本未通过前不能判 `pass`」，等于存在远端 VLAN 时 `isolate_vlan` 永远进不去。本轮把它做成可落地的定点 GET，真机验收 3 种固件 **7/7** 与 CLI `allowed_vlans` 一致。
  **★ 结论一：两个叶的位序不一样，不能互相推断。** `dot1qVlanStaticEgressPorts` 在 `V100R006C05` 上是偏移 **0**（位 k = 桥端口 k），其余 11 种固件是偏移 **1**（RFC，位 k = 桥端口 k+1）；而 `dot1qVlanStaticUntaggedPorts` 的分界在 `V200R011` 与 `V200R019` 之间（R006–R011 = 0，R019+ = 1）。**先用 untagged 定位序、再把同一偏移套给 egress，是这次真正踩到的错**：`111 / VLAN 195` 因此被判成 `fail`，而它实际放行。由此立一条规矩：**凡是同一条 entry 的多个 `PortList` 叶，各自实测，不许假设一致。**
  **结论二的边界**：只认精确固件串（照 `ISOLATE_VLAN_CONFIRMED_FIRMWARES` 的形态），未登记固件一律 `unknown`，**不做前缀/通配**——`V200R011` 与 `V200R019` 就差这一位，按版本号大小外推必错（`V600R023` 是 VRP8，与 VRP5 不构成同一序列）。
  **★ 结论三：没配过 VLAN 的口会出现在每一个 VLAN 的 egress 里。** `display vlan 93` 在 111 上是 `UT:{13..16} TG:{8,52}`，egress 位图还多出 `17..47,49..51`，逐台比对后**恰好等于该机 `link_type` 为空（出厂默认）的端口集合**（362 多 `49..52`、340 多 `21,22,24..27`）。所以拿 egress 去问一个没配过 VLAN 的口会得到假 `pass`——`check_uplink_egress` 因此要求 `link_type='trunk'`，否则 `unknown / port_not_trunk`。
  **结论四：`noSuchInstance` 要分两种。** egress `absent` 时再 GET 一次 `dot1qVlanStaticName.<vid>`：name 也 `absent` → `fail / vlan_absent`（实测 2825 的 `allowed_vlans` 里写着 178，设备上根本没建这个 VLAN）；name 有值（含空串）→ `unknown / egress_absent`（是这一叶没实现）。**空位图是确定的 `fail`**，不是 `unknown`。
  **订正一处既有写法**：§5.5 原写「端口号优先用 `hwL2IfPortIfIndex`，没有该叶再用 `dot1dBasePortIfIndex`」。实测 `hwL2IfPortIfIndex` 在 2820 / 2825 / 3173 / 362 四台上**返回 0 行**，当首选会让这 4 种固件全部走不到；而有行的 7 台上两张表的映射**逐条相同**。且位图的索引本来就是 `dot1dBasePort`。**改为只用 `dot1dBasePortIfIndex`**，walk 没走完（`completed=false`）时直接 `unknown`，不拿残表反查。
  **工具**：`snmp_walk.get_instance()`（定点 GET，`state` 分 `value` / `absent` / `timeout` / `error`，`value` 保留 pyasn1 原对象不 `str()`——取 `.asOctets()` 才拿得到位图）。探针 `test/2026-10-20-vlan-egress/`：`probe_egress_bits.py`（定位序）、`verify_egress_offsets.py`（`display vlan` 逐口对）、`check_live.py`（验收产品函数）、`read_vlan_cli.py`、`probe_static_vs_current.py`（只读）。
  **仍未做**：预检服务本身（LLDP 边 → `uplink_plan` → 记录 `precheck_status` / `precheck_time` / `PRECHECK_TTL`）没有接线，`trunk_path` 目前只有单测在用；`isolate_vlan` 仍因 `ISOLATE_VLAN_CONFIRMED_FIRMWARES` 只有 `V200R010C00SPC600` 一台而全网降级 `shutdown`。

- **2026-10-20 14:24:43** **3-3 解除阻断改为「服务端读设备」**（缺口 B2）。新增 `backend/netpulse/release_service.py`：`POST /api/v1/block-records/{id}/release` 不再接受请求体里的 `current_config`（带了直接 `400`），原文只来自设备的 `display current-configuration interface <port>`——与阻断前拍快照读的是同一条命令。**为什么必须改**：以前调用方传什么就比对什么，等于让调用方自己宣布「端口已恢复」，结果是 `released=true` 进库、设备上的 `shutdown` 还在，运维看库那一行以为人已经放回来了。读设备放线程池（`run_in_threadpool`），与 `probe-mac-source` 同一条理由。
  **模式沿用 `ENFORCE_MODE` 三态**：`off`（默认）返回 `409 enforce_off`、**一条 SSH 都不开**；`dry_run` 读设备但**不改记录**；`apply` 才在「配置与快照一致」时标 `released=true`。响应里 `mark_released`（配置已一致）、`released`（这次真改了库）、`sendable`（补偿命令能否照抄）**三个布尔不许混用**。
  **修掉两处判据偏差**（都是实现里真出过的）：① `decide_release` 原来拿 `admin_status` 的字符串比，而两个写快照的地方对「未 shutdown」给的值不同（`snapshot_from_cli` 给 `None`、`build_snapshot` 给 `'up'`），于是**阻断路径写出的快照永远判不相等、一致也释放不了**——改成按布尔比；② 原来只要快照里有 `native_vlan` 就一律 `untested`，于是配了 PVID 的端口永远解除不了——改成两边都有值时比对，相同即放行，不同才 `untested`（`port trunk pvid vlan` 的下发仍无实测）。
  **设备读不到不抛 5xx**：返回 `released=false` + `reason`，并写 `audit_logs.action='block.release'`（§5.6 第 5 条要求失败留原因）。抛异常会回滚事务、把审计行一起丢掉。**空原文按读失败**，不当成「配置全是默认值」。非华为 / 已停用的交换机仍 `409`，不折成 `device_unreachable`。
  **`release_record()` 已删**（它的入参就是调用方给的原文）。**仍未做**：不一致时只给草稿、**不发恢复命令**——`port default vlan` 的补偿只有 `V200R010C00SPC600` 有实测，其余固件发出去是拿生产端口试命令；因此 `isolate_vlan` 阻断的解除必然先返回「不一致」，要人工按草稿改回再点一次。无界面入口；外部 `unblock` 接口仍未开；跨进程锁仍是缺口。
  **验收**：503 项全绿（新增 14 项离线 `test_release_service.py` + 5 项 `decide_release` 判据 + 1 项达梦真跑「先不一致、后一致」两段，写回 `released_by/at` 与审计行）。**真机未跑**：要读设备得显式设 `dry_run` 或 `apply`。

- **2026-10-20 14:00:56** **3-2 之后做了一轮真机回归（`ENFORCE_MODE` 未设 = `off`）**：新增的阻断上下文查询（`load_open_blocks` / `load_block_effect` / `drift_announced` / `enabled_policies`）在 77 台上跑通，**没有开 SSH、没有写 `block_records`、没有触发 `enforce`**，轮次 `partial` / 76 成功 / 1 失败（`2797`），与 3-2 落地前一致。
  **同一 `W=19` 的第二轮 208.0 秒**（上一轮 192.5 秒，`side_skipped` 3 → 4）：**±8% 的轮次方差**。这条不是新结论，是给 §2.5「单样本不能当 P95」补一个同 `W` 的对照——**换成 P=90 还是 P=60 的讨论之前，先承认这个量级的方差**。
  **跳过 `block_drift` / `already_blocked` 的事件写入没有造成告警缺口**：本轮没有未释放阻断记录，两类事件本来就是 0；改动只在有记录时才生效，留待 3-3 用真机阻断验证。

- **2026-10-20 11:44:27** **3-2 阻断执行接线落地**：判定层的 `enqueue` 决策现在能走到 `enforce_exec`，并按 §5.2 第 5 条维护 `block_records`。**默认 `ENFORCE_MODE=off`，不连设备**；`dry_run` / `apply` 都要显式打开。单测 **483 项全绿**（新增 16 项离线 + 1 项达梦）。V7 新增 §5.6.1，§5.2 第 5 条补实现口径。
  **新增 `backend/netpulse/enforce_service.py`**：`load_open_blocks` / `load_block_effect` / `drift_announced` / `drift_events` / `persist_for` / `merge_block_record` / `failed_record` / `ChannelPool` / `run_enforce` / `outcome_events` / `decision_payload`。三种模式 `off` / `dry_run` / `apply`，**认不出的值按 `off`**。
  **为什么模式必须与策略分开**：建一条 `shutdown` 策略只改判定，默认不该顺带开 SSH。「有策略」和「会写设备」绑在一起，运维改配置时就少了一层确认。所以 `off` 下 `enqueue` 仍只记 `enforce_held`。
  **`block_effect` 的实现口径**（§5.2 第 5 条原先只写规则、没写数据从哪来）：`shutdown` 看 `switch_ports.admin_status`（旁路列 `ifAdminStatus` 回写）；`isolate_vlan` 看 `access_vlan` 是否仍是记录里的隔离 VLAN，**目标 VLAN 从 `block_records.cmd_sent` 的 `port default vlan N` 取，不用 `original_vlan` 反推**（两端都为 NULL 会误判）；端口行缺失或列为空一律按「仍在阻断」，与判定层缺省口径一致。读的是本轮取数**之前**的端口快照，最多差一轮——`shutdown` 无害，`isolate_vlan` 的 `access_vlan` 只在人工配置备份时刷新，漂移会慢，这是数据模型限制。
  **漂移去重与重投必须成对**：`block_drift` 的 `detail` 以 `snapshot_id=<id> ` 开头，同一快照只公告一次；`plan_round` 新增 `drift_announced`，已公告的端口**下一轮重新入队**。**只做去重会让端口永远不重投，只做重投会让同一漂移每轮刷一条告警。** 单测同时钉住「首次是 drift」「第二次是 enqueue」。
  **同端口只留一条未释放成功记录**：`merge_block_record` 先查 `result='success' AND released=false`，有就原地更新（`snapshot_id` 指向新快照、**`created_at` 不动**），没有才插入；旧快照保留。`block_records.snapshot_id` 有外键，所以**快照必须先落库**——达梦实测确认，测试里漏建快照行会报 `[CODE:-6607]`。
  **失败留痕**：连接失败 / 回显报错 / 读回不一致 / 隔离把链路弄 down 都写 `result='failed'` 且 `released=true`，不进「待解除」列表。`run_enforce` 不抛设备异常，一台失败不抹掉本轮 MAC 结算。
  **队列**：`celery_app` 新增 `enforce` 队列与 `netpulse.enforce_round` 任务；决策序列化里**不含凭证**，任务按 `switch_id` 解密。`ENFORCE_DISPATCH=inline`（默认）在采集轮内执行，`celery` 才排队。**默认 inline 是因为开发环境没有 Redis**；大批量阻断前应切 `celery`，否则 SSH 的几十秒会挂在采集轮里（§2.5 的 `ΣT` 不含这一项）。`dry_run` 永远 inline。
  **`decision_events` 三处收口**：`block_drift` 改由 `enforce_service.drift_events` 生成（带快照轮次，可去重）；`already_blocked` **不再每轮写事件**（阻断仍在生效、本轮什么都没发生，写进去会把 `detection_events` 灌满）；投递模式下 `enqueue` 不写 `enforce_held`，改由执行结果写 `enforce_sent` / `enforce_dry_run` / `enforce_failed`。
  **诊断口径**：`load_ports` 的 `PortView` 新增 `admin_status` / `access_vlan`（只用于阻断效果判定）；`policies.enabled_policies()` 是判定层唯一的策略入口，`enabled` 用 `== True` 而非 `is_(True)`（达梦坑）。
  **仍未做**：① 跨进程 per-host 锁（同端口并发下发挡不住，`block_records` 无唯一约束）；② **只有 Netmiko，没有 SNMP SET**——`credential_profiles` 没有「写 community」列，不为走 SNMP 新增明文写凭证；③ **真机 `dry_run` 还没跑**，离线判据只证明不写库、不发命令、顺序对；④ 3-3 解除阻断未做。

- **2026-10-20 11:16:58** **`COLLECT_REPLICAS` 首次由人确认写入 = 19，W=19 真机复测把「加并发能救 SLA」这条路证伪**。单测 **466 项全绿**；V7 §2.5、§2.5.3、§4.3.8 已回写。
  **写入**：`POST /api/v1/wizard/replicas`（`value=19`、`confirm=true`、`n=77`、`period_sec=90`），审计 `replica.confirm` 记 `old=null → new=19`。**写的是 `COLLECT_REPLICAS`，不是建议值**；19 只是「先试一档」，不代表 90 秒已达成。
  **复测（同一批 77 台，避开 `.27`/`id=3172`）**：`W=19` 整轮 **192.5 秒**（`duration_sec=192.485`），76 成功 / 1 失败（`2797`，`partial_walk`），`side_skipped=3`。对照 `W=8` 的 **232.1 秒**，**并发 2.4 倍只快 1.21 倍**。
  **为什么只快这么点：单台耗时随并发上升，`ΣT` 不守恒。** MAC `Σ` **307.1 → 404.5（+32%）**、旁路列 `Σ` **1215.4 → 2245.3（+85%）**。这与 2026-10-16 的「并发 3→12 只快 1.58 倍」方向一致，是**第二份独立证据**。**结论：再加 `W` 到不了 `P=90`，瓶颈在设备侧；要进 60~90 秒只能减少每轮工作量（旁路列降频），不是加副本数。** 在改工作量之前，真实轮次量级是 3 分钟，**不得对外承诺 90 秒**。
  **顺带补的观测字段**：`task_runs.message` 新增 `side_skipped_ids`（被 60 秒整台超时截断的 `switch_id` 清单）。只记台数看不出「同一台每轮都被截断」——`W=19` 那轮正是 3 台，其中至少一台是每轮都慢的固定台。**不含凭证、不含配置，只记定位用的 id**。
  **为什么不立刻回落到 8**：19 确实比 8 快一点（1.21×），且没出现作废轮次；**保留 19，但设一条判据——下一轮若 `ΣT` 继续上涨而墙钟不再改善，回落到 8–12，而不是继续加**（已写进 V7 §2.5）。**旁路列是否降频本轮未定**（用户选择「暂不改，保持每轮」），需先按 AGENTS.md 查 §1.6 参照再动，**当前语义不变**。

- **2026-10-20 11:04:18** **3-1 真机复测把「并发只做了一半」暴露出来**：MAC 段已经够快，整轮被**旁路列**拖住；同时发现 `task_runs.duration_sec` **一直写 0.0**。两项都已修，单测 **466 项全绿**；V7 §2.5、§2.5.3、§4.3.8 已回写。
  **真机三次对比（77 台，`W=8`，手工轮）**：串行 **9 分 51 秒** → 只并发 MAC **19 分 26 秒** → 旁路列也并发 **3 分 52 秒**（`duration_sec=232.064`，75 成功 / 2 失败，`2797` 与 `2892` 均 `partial_walk`）。分段：MAC `Σ=307.1s` / 最长 19.76s / 墙钟约 51 秒；旁路列 `Σ=1215.4s` / 最长 60.0s / 墙钟约 185 秒。
  **为什么「只并发 MAC」反而更慢**：旁路列（`if_name` / `if_descr` / `if_*` / ARP / LLDP / PVID / 桥端口共 16 列）原来是**串行**的，一台读不回的设备在 16 列上各等一次单包超时，真机实测单台约 **4 分钟**；MAC 并发把墙钟压到 36 秒后，这条尾巴就从「被 MAC 掩盖」变成「整轮主项」。**只看 MAC 段变快就宣布 3-1 达成，会漏掉这个。**
  **改法**：新增 `collect_worker.collect_side_blobs()`——旁路列取数也进同一只 `W` 工人池，**只走网络、不碰 Session**，落库仍回主线程按 `switch_id` 顺序 `apply_side_columns`。每台旁路取数包一层**整台超时**（`COLLECT_TIMEOUT_SEC`，默认 60 秒）：超时只把这一台记为 `side_walk` 跳过，**MAC 结算与 `miss_rounds` 不受影响**（旁路列不是结算输入）。
  **`duration_sec` 恒为 0.0 的成因**：HTTP 入口的 `clock()` 是 **naive UTC**（`db.utcnow()` 去掉了 tzinfo），轮次收尾用的是 **aware UTC**，相减抛 `TypeError`，被 `_duration` 的兜底吞成 `0.0`。**`started_at` / `finished_at` 两列一直是对的**，所以「两列对、时长 0」看不出毛病——那台 19 分 26 秒的轮次在库里就是 `0.0`。修法是先归一化时区再相减；单测钉住真实轮次（02:18:31 → 02:37:57 = **1166 秒**），并保留「反向相减取 0」的既有语义（**不要写成对称的 1166**）。
  **逐台墙钟落库**：每台的 `mac` / `side` 秒数写进该轮 `task_runs.message.per_switch_sec`，`side_skipped` 记被整台超时截断的旁路台数。**不新增表、不新增列**（77 台约 4 KB）。§2.5 的按台 P95 从此有数据可用；**整轮 `duration_sec` 除以台数是均摊值，不是单台 P95**（同 §15.1 那类统计量混用）。
  **测试**：新增 `collect_side_blobs` 三项（40 台 × 20ms、W=8 并发且顺序按 `switch_id`；一台抛异常只跳过它；一台挂起被 50ms 超时截断）；`_duration` 的 naive/aware 混用与 `per_switch_sec` / `side_skipped` 各一项。既有 `task_runs` 测试原先假设表是空的，被真机轮次的行（id 57）打破，已改为**按 `round_id` 找自己那条**——与 2-3 的「水位线误删别的进程的行」同属「测试打真开发库必须先收窄作用域」。
  **仍未做**：① 跨进程 per-host 锁（§2.4 的 Redis 锁 + 续租）；② 事务未拆，长事务副作用仍在；③ `COLLECT_REPLICAS` 仍为空（回落 8），**没有写任何值**，要进 `P=60~90` 秒量级必须由人工确认后写；④ 旁路列尾部（40–60 秒的台）会让 60 秒整台超时**每轮都截断同一台**，是否改成「旁路列降频」还没定，**当前不改语义**。

- **2026-10-20 10:15:27** 计划 **3-1 采集并发改造落地**：`run_round` 的串行循环换成**有界工人池**，`W` 读 `COLLECT_REPLICAS`；单测 **461 项全绿**（新增 12 项）；V7 §2.5 增「实现口径」一段、§4.3.8 补两条。
  **改了什么**：`collect_round.run_round(..., workers=W)` 用 `ThreadPoolExecutor` 同时取 `W` 台（`W<=1` 仍是原来的串行分支，离线夹具与单测走它）；`assemble_round` / `run_collect_round` / `tick` 逐层透传。**并发度恒等于设备数**：一台走 CLI 的回退仍合并进它自己那次取数，**不乘 `K_ssh` / `K_cli`，也不碰 §2.3 的 CLI 包络**（AGENTS.md「并发度分两项」）。
  **`W` 从哪来**：新增 `stores.configured_workers()`，读 `COLLECT_REPLICAS`；**只读不写**（建议值仍要人工确认才写键，§2.5.2 第 5 条）。键为空 / 值 ≤0 / `StoreDown` 一律回落 **8**——那是向导 20 台档的初值，**是死值，不是建议 `W`，也不是 13/19 那两档实测建议**。为什么回落不取 1：取 1 等于 3-1 白做；为什么读不到不报错：这个数只决定一轮跑多快，**采集正确性不依赖它**，把「没配好」升级成「整轮失败」是错的方向。
  **四条不能因并发而变的不变量（都写进了 V7 §2.5）**：① **结算只做一次、且在全部终态之后**——池子 `join` 完才 `settle`，半轮仍不落库；② **`sightings` 归并顺序只由 `switch_id` 决定**，不由完成先后决定——`settle` 对「同一 MAC 同时出现在两台」判 `mac_flap`，按完成顺序追加会让判定随调度漂移，这条**在真机上通常看不出来**（只少一条归属、不报错），所以单测专门用「大号先完成」把顺序钉死；③ **熔断设备不占工人位**（`circuit` 是投递前的预置终态）；④ **`fetch` 必须线程安全**——池子里只读已加载的设备列与解密后的凭证，**一个 `session.xxx` 都不许有**，`load_inputs` / `persist_round` 仍在主线程同一个 Session 里。以后往 `fetch` 里加查询就是跨线程用 Session，属数据损坏级错误。
  **并发安全的底层**：`CollectRound.mark` 加锁，并把顺序改成**先写 `outcomes` 再移出 `waiting`**——反过来的话 `ready()` 可能先看到空集，结算随即读到缺一台的 `success_ids`；`RoundGate.start` 与 `MemoryHostLock` 也各加一把锁（后者原来的「查-加」两步会撞）。`mark` 同一台标两次仍然抛 `KeyError`，加锁没有顺手把这个判据放过。
  **手工轮进度**改为按**完成**计数（`mac_done` 时 `done+1`）：并发下按「开始」计会在取数还早着的时候就报满 `77/77`。
  **测试**：`tests/test_collect_concurrency.py`（12 项）——40 台 × 20ms、W=8 的最大在飞数 ≤8 且墙钟 <0.5s（串行 0.8s）、`workers=0` 回落串行且顺序稳定、结算只调一次且拿到的 `success_ids` 完整、让大号先完成仍按 `switch_id` 归并、超时/`not_ready`/`partial_walk` 并发下归类不变且不连坐、熔断不进池子、200 台从 12 线程 `mark` 不丢终态、`W` 的正常/空/0/`StoreDown` 四种取值。
  **未做（不要当成已完成）**：① **跨进程 per-host 锁仍未落地**——§2.4 的 Redis 锁 + 10 秒续租不在本版，当前互斥只覆盖同一进程，且 beat 默认不注册（`SNMP_COLLECT_ENABLED` 默认关）；**多副本部署前必须先补这层**，否则同一台设备会被两个 worker 会话同时采集。② **事务没有拆**——3-1 只缩短墙钟，`run_collect_round` 仍从头到尾持有一个 Session，09:32:31 记的长事务副作用（并发单测从 7.2s 拖到 435.9s）**仍然存在**，机制也仍未定位。③ **真机 77 台复测没做**——离线判据只证明「不是串行」，SLA 达成要等真机墙钟留档；在那之前不要写「P=60~90 秒已达成」。

- **2026-10-20 09:46:18** 计划 **2-4 落地**：外部 Token 的录入路径 + scope 校验，外部 HMAC 通道从「实现但发不出凭据」变成可用。单测 **449 项全绿**；V7 §8.1 补两段；缺口 C2 关闭。
  **新增接口（会话鉴权，均写审计）**：`POST /api/v1/api-clients`（`client_name` 唯一，重名 `409`——幂等归属是 `client_id`，同名会让「谁写的」永远分不清）、`POST /api/v1/api-clients/{id}/tokens`（`scopes` 必填、`expires_days` 默认 30、范围 1–365）、`GET /api/v1/api-clients`（只回 `token_count`）。**明文 `token`（`npt_` 前缀）与 `hmac_secret` 只在签发响应出现一次**：库里 `token_hash` 存 SHA-256、`hmac_secret_encrypted` 走与凭证档案同一套 Fernet；审计只记 `client_id` / `scopes` / `expires_at`——**审计表不是密钥仓库**。
  **为什么空 scope 直接 `400`**：发一个什么都干不了的 Token，调用方只会把它当「权限没生效」来查，比不发更糟；清单外的值也不静默丢弃。**为什么不设永不过期**：外部系统没有人会回来续期，永不过期等于把泄露变成永久。`API_TOKEN_MAX_DAYS = 365` 是硬上限。
  **scope 生效**：`auth.ALLOWED_SCOPES` = `whitelist:write` / `device:read` / `block:write` / `ops:trunk-vlan` / `policy:write` / `credential:write`；`principal_from_token` 改为返回 `(client, secret, scopes)`，外部两处入口在**验签之后、业务之前**判 scope，缺权限 `403 scope`——先确认「你是谁」，再说「你能干什么」。`block:write` 暂无路由（解除阻断未实现），列出来是为了签发时名字固定。
  **测试**：`ApiTokenDmTests` 5 项——建调用方 / 重名 `409`、签发后库里只有哈希与密文且列表不泄密、六种非法参数（空 scope、未知 scope、`expires_days` 0 / 366 / 非数字、不存在的 client）、principal 的 scope 与过期、以及**「签发 → 用签发出的 secret 验签 → 建白名单 → 同票据重放只执行一次 → 同 nonce 被拒 → 篡改 body 签名不符」**闭环。`_wipe` 按 `test-api-` 前缀清 Token/幂等/审计；路由清单测试补两个新路径。
  **未做（明确写成缺口）**：Token 轮换与撤销没有接口（只能改库）、界面不提供签发入口、会话用户的 `roles` / `permissions` 仍未灌（C6 只剩这一半）。测试跑完 `api_clients` / `api_tokens` / `api_idempotency` 仍为 0 行。

- **2026-10-20 09:32:31** 手工轮**真机跑通一轮**（计划 2-2 / 2-3 验收），并记下一个必须知道的并发副作用。
  **结果**：77 台里 **76 success / 1 failure**（`switch_id=2797`，`partial_walk`），`settled=true`，墙钟 **9 分 51 秒**（`01:20:06` → `01:29:57` UTC），`task_run` 记为 `status='partial'`、`counts` 与失败台 `reason` 都对。审计 `collect.manual`（id 33843）与 `task_runs` 在**同一次 `commit`** 里落库——审计行还在，可证提交成功（`task_runs` 那一行为何现在查不到见下一条）。**这一轮也再次确认 §2.1 的 P=60~90 秒不成立**（串行 77 台约 10 分钟），3-1 并发改造的必要性不是估算出来的。
  **⚠ 长事务副作用（2026-10-20 实测，未定位到确切机制）**：手工轮运行的 9 分 51 秒里，同时在另一进程跑完整单测，**444 项从 7.2 秒拖到 435.9 秒**；轮次一结束、同一条命令立刻回到 7.2 秒。差别只有「有没有一轮在跑」，所以**不是 CPU 或网络**。`run_collect_round` 从读目标到落库**全程持有一个 Session**，中途不提交（回写端口侧列也是攒到最后）；长事务在达梦上会拖慢别人的写，但**锁等待与版本链两种解释都还没做对照实验**，不要把它写成结论。**这一版不改**：拆「读 → 取数 → 落库」三段要连 `settle` 的输入一起重做，属于 3-1 的范围；在那之前**手工轮运行期间不要在同一库上跑大批量写操作**。
  **⚠ 顺带暴露测试清理的一个反例**：`task_runs` 的水位线在 `setUp` 取、`tearDown` 删「水位线之后」的行。那一轮单测在手工轮**开始之后、插入之前**取的线，于是它在轮次提交后把**别人刚写的那一行**一起删了（现在 `task_runs` 为 0 行）。单用户开发库上可接受，但**不要在真机轮次运行时跑测试**；`DmFixture.setUp` 的注释已补这句。

- **2026-10-20 09:17:51** 计划第 2 批 **2-1 / 2-2 / 2-3 落地**（CLI 回退接线、手工轮入口、轮次落库），单测 **444 项全绿**；V7 补 §4.3.1 一条、§2.5.3 一段、新增 §4.3.8。**2-1 / 2-2 的真机验收仍未完成**（缺 `cli` 设备、整轮未真跑），已写进计划备注。
  **2-1 CLI 回退接线**：`collect_worker.cli_text_for` 规定**只有 `mac_source='cli'` 才取原文**——对 SNMP 设备也调一下 `cli_text_fn` 就等于全网点亮 VTY，`K_ssh` 立刻失控。`mac_probe.read_mac_text` 抽成唯一 Netmiko 实现（探测的 `_cli_has_rows` 改走它），只发 `display mac-address`、读完即断、**不发配置命令**。**固件门槛在连 SSH 之前判**（`CLI_GATE_FIRMWARES`，`V600R023C00SPC500` 与空固件一律不在内），不在清单内直接 `FetchNotReady`（终态 `drop`）——先连再拒等于白占 VTY、白等一次超时。新增失败原因 `cli_connect`（连不上/读不回）与既有 `cli_parse`（空输出）分开，两者都归 `failure`：把通道问题和设备/模板问题记成同一个，排查时没有方向。单测注入 `cli_text_fn` 或 `walk_fn` 时默认读取器不启用，离线回放绝不真连设备。
  **2-2 手工轮**：`POST /api/v1/collect/round`（会话鉴权 + 审计 `collect.manual`）异步起一个工作线程跑 `run_collect_round`，立刻返回 `round_id`；`GET /api/v1/collect/round` 给进度（`phase` / `done` / `total` / `result` / `error`），界面「采集容量」页有按钮与进度轮询。**同一进程内只允许一轮**，第二次 `409 round_busy`，**不排队**——排队会让操作者以为点两下跑两轮；多副本下这层锁不够，要换 Redis 锁，当前明确不做（beat 默认不注册）。**刻意不受 `SNMP_COLLECT_ENABLED` 约束**：那个开关管周期采集，手工轮是人在界面上点一次的单向只读动作；但也不能拿它替代周期采集（没有间隔保证，连点两次会按两轮推进 `miss_rounds`）。**不写 `COLLECT_REPLICAS`、不注册 beat、不下发阻断**。
  **2-3 轮次落库**：新增 `models.TaskRun`（对齐 §7.4 第 25 张表，`ON DELETE RESTRICT` 不变）与 `task_runs.record_round / recent_runs`。一轮一行、`switch_id` 为空，`status` 取 `ok` / `partial` / `incomplete`：**barrier 没收齐必须记 `incomplete` 而不是 `ok`**，否则「轮次成功率」失真；`partial` 的逐台原因在 `message.failed`（`switch_id` / `terminal` / `reason`）；`round_busy` / `no_switches` 这类**没投递的请求不写行**。`duration_sec` 对负数取 0（测试里 `now` 是固定时刻、`finished_at` 是真实时钟，负时长比没有时长更容易误导）。新增 `GET /api/v1/task-runs?limit=`（1–200）与界面「最近轮次」表。**逐台耗时没记**——§2.5.3 的按台 P95 要每台 `started_at/finished_at`，等 3-1 并发改造补，在那之前不得用整轮耗时冒充单台 P95。
  **测试**：`tests/test_cli_reader.py`（13 项，假 Netmiko）覆盖去横幅、命令只读、空输出 `cli_parse`、连不上 `cli_connect`、V600 不开 SSH、`cli_text_for` 只对 `cli` 设备生效；`test_dm.py::TaskRunAndManualDmTests`（6 项）覆盖 `ok/partial/incomplete`、不写未投递轮、`limit` 上下界、手工轮互斥 409、runner 抛错不卡在 running、审计。为防再碰真库，`DmFixture.setUp` 记 `task_runs` 水位线，`_wipe` 只删水位线之后的行。
  **未验**：真机没有 `cli` 设备可试（77 台全是 `snmp_l2mam`），V600 那台只验了「不开 SSH」这一半；整轮真跑 77 台约 10 分钟，尚未执行。

- **2026-10-20 08:52:11** 计划第 2 批 **2-5 / 2-6 落地**（`PUT /api/v1/policies/{id}`、`mark-access-users` 支持按交换机），单测 **425 项全绿**；V7 §5.2.1 补了两处接口说明。**同时记一次测试事故**：一条用例对着开发库跑了全网标记，把 161 个 `unknown` 端口标成了 `user`。
  **2-5 策略动作原地更新**：新增 `policies.update_policy` 与 `PUT /api/v1/policies/{id}`。**只接受** `action` / `isolate_vlan_id` / `max_consecutive_false`，其余字段一律 `400`（`scope_type` / `switch_id` / `port_ifindex` / `enabled` 都在此列）；先全量校验再落值，避免一半改了一半报错；审计写 `before` / `after` 与 `sends: False`，**没有变化时不写审计**（审计回答"什么时候变的"，不是记每一次点击）。**为什么不许改作用域**：改了就是另一条策略，而 `scope_key` 唯一约束是用来保证"同一作用域只有一条"的；原地改会让"这台何时从告警转阻断"在审计上变成"同一条被改过"。**为什么不许改 `enabled`**：停用会把 `scope_key` 置空，重新启用必须重新占位，同样属于新建，停用继续走 `POST /policies/{id}/disable`。
  **2-6 按交换机标角色**：`mark_access_ports_user` 新增 `switch_id` / `switch_ids`。**不传保持原全网行为**；传了只动点名的交换机，且点名的不存在 / `is_active=0` / 非华为时**整单 `404`**——静默跳过会让操作者以为"这台标过了"。`switch_ids` 只接受列表：传字符串会被逐字符迭代成单字符 id、查不到任何交换机却不报错。审计 `target_id` 带上点名的 id，`detail.switch_ids` 记 `"all"` 或 id 列表。**没有改 `admission_exempt` 与 `MEth` 的跳过逻辑**——逐台放开仍要人工确认角色（V7 §5.2.1 第 2 条）。
  **⚠ 测试事故（必须留痕）**：`test_mark_access_users_without_target_keeps_old_behaviour` 第一版直接对**共享开发库**调用全网分支，**把 161 个 `unknown` 端口标成了 `user`**（`updated` 返回 163，其中 2 个是本用例自建端口，随后被 `_wipe` 清掉）。核对结果：`trusted` 254 → **254**、`uplink` 47、`downlink` 47、`management` 4 全部未变；现存 63 个 `unknown` 是 59 个 trunk + 4 个管理口，**都不在标记目标集合里**。因此**没有被升级成可阻断的 `trusted` / 上联口**，但 161 个 `unknown`→`user` 是真实的语义变化：`unknown` 本来不可阻断，`user` 可以。这 161 个口无法逐一定位（标记接口只写一条汇总审计，没有逐口列表），**所以不做猜测性回滚**——回滚只能靠"把某些 user 改回 unknown"，而猜错会把 10-19 已确认的 1893 个口一起降级。**已采取的补偿**：用例改为「本事务内把其他交换机临时 `is_active=False` → 跑全网分支 → `rollback`」，不再提交；计划文件与本文记明基线由 user 1893 改为 **2054**、`unknown` 224 → **63**，并要求逐台启用准入前逐口确认这 161 个口。
  **教训**：这个仓库的"单元测试"打的是**真开发库**（`DmFixture`），凡调用"全网 / 全表 / 全交换机"语义的接口，测试里必须先把它收窄到自建数据（事务内停用其余对象 + `rollback`），否则一次 `discover` 就会改掉真数据。**只对自建 ID 断言不够——函数的作用域才是危险源**。
  应用已重启（PID 21016），`GET /api/v1/policies` 未登录仍 `401`。**界面同步改了**：策略表的「动作」列改成下拉（`alert` / `isolate_vlan` / `shutdown`），选中即 `PUT`，停用的策略置灰不可改——升级动作不再需要停用再新建；「一键设置用户角色」对话框加了「只对这一台（留空 = 全部）」的编号输入，留空时请求体为空 `{}`，行为与改前一致。`node --check` 通过。

- **2026-10-20 08:35:41** 执行计划**第 1 批 1-1、1-2 完成**：单测恢复全绿（**415 项**）；`native_vlan` 解析补齐并重跑全网端口链路列；V7 §18 已更新。**1-3 按 D1 的建议暂缓**（串行 `run_round` 下写 `COLLECT_REPLICAS` 没有基线意义）。
  **1-1 修红测**：`backend/tests/test_dm.py` 的 `test_ui_lists_hide_secrets` 原断言 `list_events(session) == []`，改成「停用白名单**前后**事件数不变」。**为什么改**：绝对为空把「跑这条用例时库恰好是空的」当成了规则——开发库已被 10-19 真机轮写入 2737 条，这条用例于是必红；反过来，它本来要防的回归（停用白名单时多写一条事件）在非空库上也看不出来，**两头都失效**。现在断言的是本次动作的增量。
  **1-2 端口数据校核**：
  - **新增 `native_vlan` 解析**：`cli_feedback._TRUNK_PVID` 认 `port trunk|hybrid pvid vlan N`，`PortConfig.native_vlan` 参与 `known` 集合（不落进 `extras`），由 `apply_link_fields` 写 `switch_ports.native_vlan`；`snapshots.snapshot_from_cli` 与 `enforce_exec.build_snapshot` 同步改为取**同一份原文**（原先恒 `None`，注释还写着「解析结果里没有对应字段」——**那句话在实现之后就是错的，不能留**）。未配置 PVID 时仍落 `NULL`，不填 1。`enforce_draft` 本来就把 `native_vlan` 记为 `untested` 恢复项，行为不变。
  - **重跑 `apply_link_fields`（77 台，用各自最新 `config_backups`）**：`access` 1273 → **1374**、`trunk` 171 → **178**、未写明 1025 → **917**；`access_vlan` 1369、`allowed_vlans` 178。**108 个空值补成实值**（101 access + 7 trunk），成因是这批口在 10-19 那次修正后才入库、之后没再跑过 `apply_link_fields`，**不是解析漏**——`ports_unmatched` 全 0，1025 个空值每一口都能对上配置段。
  - **剩下 917 个为什么还是空**：逐台比对原文，这些段的**配置里确实没有 `port link-type` 行**（多数段为空，少数只有 `description` / `ip address`）。VRP 对默认 access 不打印这一行，按「不填默认值」保持 `NULL`，**没有写回 `access`**。按名字前缀分布：GigabitEthernet 746 / XGigabitEthernet 106 / MultiGE 24 / GE 17 / MEth 7 / Ethernet 2 / 其余 15。
  - **`native_vlan` 仍是 0 个非空**：全网 78 份备份里 **0 条 PVID 行**（77 台 trunk 都用默认 PVID，默认值不写进配置）。所以 0% 有值率是**可解释的**，不是漏解析。**注意这条行文（`port trunk pvid vlan N`）目前没有真机回显留档**，取不到就落 `NULL`，不猜默认值；等遇到真配了 PVID 的设备再把回显补进 §15。
  - 应用已重启加载新代码（PID 37004，`GET /` 200）。计划文件里第 1 批与缺口 A1/A2 已标完成，实时快照补了复核后的计数。

- **2026-10-20 08:30:02** 执行计划再归入日期子目录：`test/2026-10-20-plan/NetPulse 后续工作计划 2026-10-20.md`，同目录新增 `NOTES.md`；`AGENTS.md` 索引行与计划文件头的「位置」行同步改路径。
  **为什么再挪一层**：`test/` 的约定是「命名带日期、每个子目录放 `NOTES.md`」。直接铺在 `test/` 根上，等于绕开了这两条，日后清理时既看不出是哪一轮的产物、也没有「结论回写到哪了」的记录。
  **`NOTES.md` 写的是**：本目录不是设备验证、无固件样本；**逐台开启准入的规则已回写 V7 §5.2.1**；B7 / B8 与四批任务**只在计划里**，属进度与待修缺陷、不是设计结论；并给了三条清理条件（批次完成或计划被取代 / B7、B8 修完 / 已有更新版本），**要求清理前先确认未收敛的缺口（尤其 B1 执行器零接线、B3 采集串行）已留痕**。仍只移动与改路径，计划正文的判断未改。

- **2026-10-20 08:28:01** 执行计划文件从仓库根移到 `test/NetPulse 后续工作计划 2026-10-20.md`（内容未改，仅位置），`AGENTS.md` 的文件清单与计划文件头同步改路径。
  **为什么按要求挪**：执行计划是随进度不断改写的过程性记录，不是规格。放进 `test/` 后它就明确适用该目录的清理约定——**随时可删**，判据与结论一律以 V7 和本文件为准。**这一点必须写在两处**（AGENTS 清单行 + 计划文件头的「位置」行），否则后人看到 `test/` 里有份写得像规格的计划，容易把它当权威、清理时也不敢删。挪动用 `Move-Item`，未重写内容，行尾仍为 LF。

- **2026-10-20 08:26:39** 计划文件 `NetPulse 后续工作计划 2026-10-20.md` 把上一条里的两项任务**同时登记进缺口清单**：新增 `B7`（策略动作无法原地更新，路由只有 `GET` / `POST` / `POST /policies/{id}/disable`，`policies.py` 无 update 函数）与 `B8`（一键标角色是全网动作，`services.py:1536-1548` 只按 `is_active + vendor=huawei` 过滤，接口无 `switch_id`），并把第 2 批的 `2-5` / `2-6` 标注为 `（B7）` / `（B8）`。
  **为什么**：任务只列在批次表里、缺口清单里找不到对应项，后续 Agent 读「缺什么」那一节时会以为这两处不缺；10-19 一次把 1893 个口标成 `user` 这类后果也只写在任务行里，容易被当成可选优化。缺口与任务一一对应后，改代码的人能直接看到「为什么非改不可」。**内容与 08:23:00 那条一致，未新增规则、未改 V7、未改代码。**

- **2026-10-20 08:23:00** V7 §5.2 新增 **§5.2.1「逐台开启准入」**，并把两处需要为此改代码的缺口登记到 `NetPulse 后续工作计划 2026-10-20.md` 第 2 批。
  **为什么补这一节**：§5.2 第 1、2 条只写了「能选到哪一条策略」（`port` > `switch` > `global`、`scope_key` 唯一），**没写上线时应该怎么选**。缺这一段的后果有两个具体方向：① 有人为了"先跑起来"建一条非 `alert` 的 `global` 策略——它的作用范围是"所有没有自己 `switch` 策略的交换机"，**一条就等于全网放开**，逐台节奏当场失效；② 有人把 `switches.admission_exempt` 当准入开关用——它是整台排除（服务器区那类），语义是"明确不做"，与"正在观察"含义相反，混用会让运维读错状态。
  **新增内容**：准入没有全局开关，逐台开启就是给那一台建 `scope_type='switch'` 的策略；未建策略的台天然只告警（判定层给 `alert`）；**升级动作必须改同一条策略的 `action`，不能"停用再新建"**（停用会把 `scope_key` 置空，重建后审计上是两条无关记录，"这台何时从告警转阻断"就查不出来），且更新时不得改 `scope_type` / `switch_id` / `port_ifindex`；给了每台各自的 5 条放开判据（可采 → 角色确认 → `alert` 观察 → 看 `skipped_protected`/`mac_flap` → 固件决定 `isolate_vlan` 还是降级 `shutdown`）；写明**退回是"停策略"，不等于"端口复原"**，已下发的阻断仍按 §5.6 从快照回滚。
  **登记的两项任务**（都在计划第 2 批，且都只改库、不碰设备）：
  ① **2-5 `PUT /api/v1/policies/{id}`**：只允许改 `action` / `isolate_vlan_id` / `max_consecutive_false`，请求体带作用域字段即 `400`，审计带新旧动作。**现在只有 `GET` / `POST` / `disable`，动作升级无处可改**，只能停用重建。
  ② **2-6 `mark-access-users` 加 `switch_id`**：该接口现在**是全网动作**（`services.py:1536-1548` 只过滤 `is_active + vendor=huawei`），10-19 一次把 **1893 个口**标成 `user`；逐台启用场景下必须能只标一台，不传参时保持现有行为。
  **没有改代码、没有改数据模型、没有新增接口实现**——本节是规则与操作口径，落地在计划第 2 批。

- **2026-10-20 08:16:39** 新增执行计划 `NetPulse 后续工作计划 2026-10-20.md`，并在 `AGENTS.md` 的文件清单里加一行指向它（写明**它只是执行计划，不是规格**，冲突时以 V7 为准）。用途是给后续 Agent 一个"当前做到哪、下一步做什么"的入口——此前这类信息分散在 V7 §13/§15/§18 与几十份 `test/*/NOTES.md` 里，没有单一落点。它不是规范性文档，**不改变任何设计、约束、数据模型或接口**，因此没有 V7 改动。
  **落盘时顺带固化的三条状态事实**（后续不要重新推导）：
  ① **单测不再全绿**：`backend/tests/test_dm.py::test_ui_lists_hide_secrets`（`test_dm.py:693`）断言 `list_events(session) == []`，而 2026-10-19 的真机轮次已写入 2737 条 `detection_events`，于是抛 `AssertionError`。`unittest discover -s tests` 现为 **412 项 / 1 失败**。**这是测试把"当时库是空的"当成了规则，不是产品缺陷**，修法是把断言改成"本次写入的事件可查到且响应不含敏感字段"。该测试打的是开发库真身，不是隔离 schema。
  ② **`COLLECT_REPLICAS` 从未写入**：`backend/.runtime/collect_replicas.json` 不存在。向导三批已齐（`Load(60)` 中位 12.810，`W_rec` = 19 / 13 / 7 对应 P=60/90/180），但按 §2.5.2 第 5 条要人工拍板，尚未拍板。
  ③ **`enforce_exec` 仍是零接线**：全仓只有它自己引用自己；`celery_app.py` 只注册 `collect_tick`；`collect_worker` 把 `KIND_ENQUEUE` 决策记成 `enforce_held` 事件。`block_records` 与 `port_config_snapshots` 都为 0，与"一期不投递 enforce"一致。另记：`release_record` 由 `httpapi.py:726-740` 从请求体取 `current_config`，**服务端不读设备**。
  **同时记下一条与设计有张力的实测**：`collect_round.py::run_round` 是 `for switch_id in sorted(...)` 的**串行**取数，77 台一轮约 10 分钟（`test/2026-10-19-side-round/NOTES.md`），与 §2.1 的 P=60~90 秒不在同一量级。`test/2026-10-17-reconnect/NOTES.md` 里"并发保持 3"说的是**测量脚本**的并发，不是产品采集轮的并发，两者不要混读。**修改 `run_round` 前先回写 V7 §2.1/§2.5**，因为并发改造会改变 `T_round` 与工时的口径。

- **2026-10-19 16:29:13** 只读采集在已有端口的交换机上整台失败。结算用的 `PortState` 没有 `port_name`，绑定 MAC 时读这个字段抛 `AttributeError`。第一次全网采集时端口表还是空的，所以当时没暴露。71 台因此失败，6 台没有旧端口的成功。角色计数除新增的 `unknown` 外没有变。`PortState` 补上端口名后再跑一轮。

- **2026-10-19 16:15:19** 补两处方案缺口。`lldp_neighbors.remote_port_id` 写进 §7.4，否则后来的人看不到对端端口名是补 GE/XGE 边的依据。§十六原来写 `ifDescr` 也进 `description`，和「没注释就留空、不要填端口名」冲突，改成只收 `ifAlias`，与端口名相同的 `ifDescr` 不是注释。

- **2026-10-19 16:12:54** 把整台不做准入写成后续开发必须看到的约束。V7 §5.1 单独列出四条：阻断不能只看 `port.role`，一键设用户和以后的批量改角色都要跳过，采集与 LLDP 仍包括这些交换机，它和 `management` 端口不是一回事。§7.3 模型与 §7.4 建表补上 `admission_exempt`。原先只有 AGENTS.md 一句话和 §5.1 长段里的半句，建表节没有这一列。

- **2026-10-19 16:08:09** 交换机页可以多选并标记「不做准入」（`switches.admission_exempt`，默认否）。服务器区整台排除，不按名称推断。这些交换机仍采集、仍备份、仍参与 LLDP。一键设置用户角色会跳过它们。阻断判定里，即使端口角色已是 `user` 也不投递，记 `skipped_protected` / `admission_exempt=1`。

- **2026-10-19 15:24:04** 端口角色页增加「一键设置用户角色」。在册华为的物理口里，`link_type` 为 `access` 或空的标成 `user`。`trunk`、`hybrid` 和 `MEth` 不动。人点按钮才写入；采集仍然不会把 access 自动标成用户。标成用户以后，策略放开时可以被阻断。

- **2026-10-19 14:56:09** 梳理上联和下联时补上对端 `lldpRemPortId`。本机端口号末段同时落在 GE 和 XGE 上时，邻居的 `local_port_ifindex` 是空的，对端报出的端口名恰好对上一个口才把这条边补进图。`241.38` 指向 `241.12` 的端口号是 `XGigabitEthernet0/0/1`。名字入库列是 `lldp_neighbors.remote_port_id`，旧行要重读 LLDP 才有值。

- **2026-10-19 14:33:00** 交换机页可以多选并标记顶层（`switches.is_top`，默认否）。这些顶层靠路由互联，LLDP 图里不必相连，距离都是 0。端口角色页的梳理改为从全部顶层做多源最短路：更远的一端是上联，更近的一端是下联。距离相同或走不到的不改。没有顶层时拒绝，不再用叶子规则猜。

- **2026-10-19 14:19:07** 端口角色页增加「按 LLDP 梳理上联和下联」。只改全网图里能分清的口：只有一条互联的交换机，那一口标 `uplink`；对端还有别的互联时，对端那口标 `downlink`。两边都多条、或两边都只有一条，不改。`user` / `phone` / `ap` / `trusted` / `management` 不动。LLDP 本身没有上下游，这条叶子规则是人点按钮后才写入。

- **2026-10-19 11:38:21** 端口角色页的「注释」列重复了一列。没有 `ifAlias` 时采集把 `ifDescr` 里的端口名写进 `description`，格子里就出现端口名。现在跟端口名相同的文本（含 `GE` / `GigabitEthernet`）不当注释，单元格留空。真注释仍按原值显示。

- **2026-10-19 11:33:04** 端口角色页增加「注释」列，内容是 `switch_ports.description`。端口列表接口一并返回该字段。注释里的姓名按原值显示，不脱敏。

- **2026-10-19 11:29:31** 上联只指朝上游的那一端。新增 `downlink`（下联）：朝下游交换机的 trunk，永不阻断，也不作为终端位置，更不是 §二十一 追加 VLAN 的起点。LLDP 只能看出两边相连，建议不再把两端都写成 `uplink`，页面提示自行标上联或下联。PacketFence 的 uplink 名单和 Netdisco 的 is_uplink 都是「交换机之间的口别当接入口」，不是「两端都朝核心」。

- **2026-10-19 11:15:59** 端口角色增加 `management`（管理端口）。它永不阻断，也不当上联，结算仍保留这个口上的 MAC。只有接口名以 `MEth` 开头才给出建议，描述里的「管理」不算。建议要在端口页确认后才写入，采集不覆盖已有角色。PacketFence 用 uplink 排除名单、Netdisco 按接口名排除，这里不把管理口并进 `uplink`。

- **2026-10-19 11:02:01** 端口角色页「标为上联」和配置备份页打到了错误接口。`POST /switches/{id}/config-backup` 注册了两次，后一条把空请求判成 `json`；`port-roles` 当时没在正在跑的进程里，静态文件回了 405。现只留读配置的那一条，并重启了 8080。`有邻居` 原先只看「建议上联」，而这批设备的 `lldpLocPortId` 大多是 0 行，邻居的 `local_port_ifindex` 是空的。索引里的 localPortNum 在接口名末段唯一时才对上 ifIndex，已重读 LLDP。`id=111` 的 `GigabitEthernet0/0/8` 对上 `test`，`GigabitEthernet0/0/52` 对上 `241.254|10-1#HJ`。接口回归：改上联再改回 unknown、列出并打开备份、再读一次配置，都是 200。

- **2026-10-19 10:36:23** 全网 77 台读完 `display current-configuration`。74 台一次成功；`319`、`820`、`822` 是 V100R006，配置正文缩进一格，第一次被判成没有 `sysname`，放宽前导空格后补读成功。77 份备份都在 `config_backups`。已有端口改成 `access` 1273、`trunk` 171、未写明 857。`id=111` 的 `GigabitEthernet0/0/8` 与 `GigabitEthernet0/0/52` 现为 trunk，`access_vlan` 为空。`2612`、`2797`、`2877`、`2882`、`2885`、`2891` 当时没有端口行，只存了备份。没有改 `role`。

- **2026-10-19 10:01:54** 人工触发的配置备份与链路修正。每台在用户视图读一次 `display current-configuration`，Netmiko 负责分页，不进 `system-view`，不保存。SHA-256 与上一份相同就不再插入 `config_backups`，这个「变了才留版本」取自 Oxidized 的提交方式，不嵌它的进程。同一份原文按 `interface` 回写已有端口的 `link_type`、`access_vlan`、`allowed_vlans`；配置里没有的行写成空，不把默认 access 填回去。对不上的端口不改。`role` 仍不由采集写入。建议上联只在 trunk 或 hybrid 且 LLDP 对上唯一一台在册交换机时出现，确认后才写入。端口页改为勾选和「确认建议上联」，不再手填 ifIndex。`port trunk allow-pass vlan` 接受 `189 to 193` 这种写法，否则现场放行列表会被当成没配。

- **2026-10-19 09:41:55** 没读到的端口配置不再填默认值。界面「链路」是 `switch_ports.link_type`，对应华为 `port link-type`。2026-10-19 那一轮没有读这条命令，列默认值 `access` 却让新建的 2301 个端口全部变成 access，PVID 再写入 `access_vlan`。`id=111` 的 `GigabitEthernet0/0/8` 与 `GigabitEthernet0/0/52` 在 2026-10-17 的 running-config 里是 trunk，库里仍显示 access。模型和 `001_schema.sql` 去掉这个默认值；采集新建端口时这三列显式留空，已有行不覆盖、不清空。`sql/dm8/008_link_type_no_default.sql` 只去掉开发库上的列默认值，不改那 2301 行。修正数据留到后面单独做。

- **2026-10-19 09:16:18** 旁路列接上之后跑了一轮只读采集，77 台成功 71、失败 6，约 10 分钟。成功台写入台账 837 行、新建端口 2301 个且角色都是 `unknown`，`block_records` 仍为 0。失败的 `2877` / `2882` / `2885` / `2891` 是 `mac_source=snmp` 走到标准桥表后桥端口映射不上，整台失败，没有当成空表；随后重探，四台都改为 `snmp_l2mam`，没有开 SSH。`2612` 与 `2797` 本轮失败，事后按原 `snmp_l2mam` 能读到 354 与 279 行，这两台本轮没有进台账。另对 `319` 的 VLAN 1 做了一次 `dot1qVlanCurrentEgressPorts` GET（hex `000060000000000000`），同台 PVID 与 `dot1dBasePortIfIndex` 各 18 行。V7 §5.5 的预检叶是 `dot1qVlanStaticEgressPorts`，这份样本不改变预检仍为 `unknown` 的结论。

- **2026-10-19 09:00:56** 周期采集在 MAC 成功之后自己 walk 旁路列，不再只靠测试注入的 `column_fn`。
  列是接口名、描述、管理态、运行态、别名、ARP 三列、LLDP 远端五列加本机端口名、PVID、桥端口到 ifIndex。某一列没走完只跳过该列，不把已经成功的 MAC 轮改成失败。静态 VLAN 名和 egress PortList 不在这一轮里：前者不入库，后者留给定点 GET。
  只给 MAC 注入 `walk_fn`、又没有密钥时，视为夹具，不向设备要旁路列。`SNMP_COLLECT_ENABLED` 仍默认关，没有数据库会话时仍然不发包。
  向导文案改成三批已齐：按 P=60，建议副本数是中位数 19，三批对应 15 / 19 / 28。预览仍不写 `COLLECT_REPLICAS`。
  单测 395 → **399** 全绿。

- **2026-10-17 17:00:20** **★ 档 E1：第三批 `Load` 跑完，`K=3` 齐了 —— 中位数 12.810 定案，`W_rec` = 19 / 13 / 7，并抓到本轮第 9 次「先查探针」。**
  **测量**：77 台 × 20 轮 / **48.4 分钟**（16:06–16:54），`8/1`、并发 **3**、8 列含 `ifLastChange`，与前两批同参数。
  **汇总脚本**：`test/2026-10-17-port-ge09/e1_summarize.py`，**每个数都由原始 `samples` 现算**，
  并与采集脚本自己写的 `p95` 字段**逐台对拍**（77/77 一致，不一致就报错不出结论）。

  | 批次 | Load(60) | ΣT_p95 | 慢台 | 慢台占 Σ | P95中位 | max | 作废轮 | W_rec(60) |
  |---|---|---|---|---|---|---|---|---|
  | A4′ 10-15 | 19.020 | 1141.20 | 27 | 83% | 4.27 | 55.67 | 25 | 28 |
  | 10-16 | 10.034 | 602.05 | 16 | 58% | 4.26 | 47.98 | 2 | 15 |
  | **E1 10-17** | **12.810** | **768.60** | **19** | **68%** | **4.64** | **74.58** | **6** | **19** |

  **★ 定案**：K=3 批 `Load(60)` = min **10.034** / **中位 12.810** / max **19.020**，**极差仍 1.90×**
  → `W_rec` = **19 / 13 / 7**（P=60/90/180）。**取中位而不是上界的理由未被推翻**（`/0.7` 已吃 30% 余量、
  坏时段另有「积压当天可见 → 人工加副本」、下调门槛就是刹车）。
  **`Load` 几乎就是「慢台台数 × 慢台均耗时」的函数，快台部分三批几乎没变**（逐台 P95 中位只 4.27 → 4.64s，+8.7%），
  所以「换成对尾部不敏感的均值」这条路走不通——**要估的正是尾部**。已回写 V7 §2.5 与 §十五。
  **其他事实**：整台作废 **0**、未满 20 轮的台 3 台。**`2873` 在 10-16 那批丢包作废 2 轮，本批 20/20 全有效、只是很慢（P95 39.2s）**
  —— **「采不到」与「采得慢」在慢台统计里会混成同一个现象，但成因不同、处置也不同**。
  副产物：**4 台库内 `mac_source` 与实测不符**（`2877`/`2882`/`2885`/`2891`，库里 `snmp`、实测 `snmp_l2mam`）。
  **测量当天不改 `COLLECT_REPLICAS`**（§2.5.2 第 5 条），只更新文档与向导预览。
  **向导三处改动**（`wizard.py` + 3 项新单测）：① 接入第三批；② `capacity_advice()` 新增 `spread`
  ——**min / 中位 / max 的 `Load` 与 `W_rec` 一起给**，因为只给单值会把 7~13 个副本的不确定性藏起来；
  ③ **第三批在代码里有固化常量**，文件不在时用它 —— **前两批是从 `test/` 现算的，而 `test/` 是可随时清理的临时工作区，
  产品行为不该依赖临时目录**。现算值与固化值不一致时会在 note 里显式告警，不静默采用任一方。

  **★ 本轮第 7~9 次「先查探针」，三处都是我的汇总脚本/填表的错，且其中一处已经写进了 V7**：
  1. **拿「P95 的 nearest-rank 定义」去算「全网 P95 的中位数」**，差一个数量级：
     `p95_nearest_rank(p95s)` 在 77 台时取排序后**第 74 位（38.388s）**，不是**第 39 位（4.64s）**。
     **后果不止数字错**——慢台阈值变成 76.776s，于是算出「**慢台 0 台**」，
     而同一批日志里明明有 `2875` 的 **74.58s**。**一个自相矛盾的结论差点就这么通过了。**
     判别办法：与采集脚本自己输出的中位数对不上，**先怀疑自己用错统计量，别急着怀疑数据**。
  2. **`Load(P)` 的 P 方向写反**：写成 `mid * p / 60`，而 `Load(P) = ΣT_p95 / P`，**Σ 与 P 无关，所以 P 越大 Load 越小**。
     对照既有容量表那行 `Load(90) = 19.020 × 60 / 90 = 12.680` 正是这个方向。
  3. **A4′ 的慢台数填成 13 台，真值 27 台**，而且**这个错已经写进 V7 §2.5**。错因是把另一条记录里的
     「15 台已超 `COLLECT_TIMEOUT_SEC=30`」这个**绝对阈值**的数，与定案的**相对判据**
     `P95 > 2 × 本批中位` 混了，**量纲都不同**。
     查法：**直接重跑 2026-10-16 当时的原脚本 `design_numbers.py`** —— 输出 A4′ **27** 台 / 10-16 **16** 台，
     与本轮现算一致，**CHANGELOG 原本是对的，错的是本轮填的表**。
     **教训：并排表里的每一个数都要有一手出处的脚本背书，跨判据的数字不能互填。**
  **两条单测因此改写**：`test_two_batches_do_not_recommend_a_replica_count` 原来无参调用后断言
  `batches_observed == 2`，第三批落地后转红 —— **红的不是代码，是测试把「当时只有 2 批」当成了规则**；
  现在显式喂 2 批验规则。`test_preview_does_not_write_replicas` 原来断言 `suggested_w is None`
  （同样是「当时的事实」），改为断言真正的不变式 **「预览永远不写 `COLLECT_REPLICAS`」**，
  那一条对 2 批和 3 批都成立。**别把「当前样本够不够」写成不变量。**
  单测 392 → **395 全绿**。

- **2026-10-17 16:12:16** **档 D：写出阻断执行器 `enforce_exec.py`，并把两个固件实测成果落进产品代码。单测 370 → 392 全绿。**
  **新增 `backend/netpulse/enforce_exec.py`**：`enforce_plan`（投递决策）与 `enforce_draft`（命令草稿）之间缺的那一层。**顺序不可调换**——先读设备侧端口配置原文落 `port_config_snapshots`，再下发，再判，**设备确认成功才插 `block_records`**。设备交互抽成 `Channel` 协议 + `NetmikoChannel` 实现，**所以整条链（降级、预检不通过、回显失败、读回不一致）能在离线单测里跑完而不碰设备**；`dry_run` 是默认值，不传落库回调就只算不写。
  **★ 实现期暴露三条「设计没写明、执行器必须自己长出来」的约束，已补进 V7 §5.6 第 3 条**：
  ① **判据是两道不是一道：回显 + 读回。** §15.9 第 2 条只要求判回显，而 §九 的订正证明了**回显完全不足以判成败**（命令不存在时设备回 `Unrecognized`、Netmiko 不抛异常，可那仍然是个错误）。所以下发后再读一次配置，**没变就判失败**（`readback_unchanged`）。只判回显会把「什么都没发生」记成成功。
  ② **固件清单判定必须在执行器里再判一遍。** `enforce_plan` 判一次、执行器不判，两个模块就可能对同一条决策给出不同结论，**而执行器是最后一层**。第一版正是漏了这一层，由单测逼出来。判定函数与 `enforce_plan` 同源，**不另抄一份集合**。
  ③ **`isolate_vlan` 成功后还要判链路仍然 up**（`ifOper=1`、PHY `up`）。改 PVID 若同时把链路弄 down，**这个动作退化成 `shutdown`**，必须判失败而不是记成功——否则库里会留下一条声称「做了隔离」而实际是「断了链路」的记录。
  **`checks.py` 两处清单变更**：① `ISOLATE_VLAN_CONFIRMED_FIRMWARES` **入册 `V200R010C00SPC600`**（依据是本轮 §15.9.2 的三段实测：下发 / 读回 `access_vlan`=177 / 恢复回 321 且哈希逐字节回基线，且实测确认链路保持 up）。**`.27` 的固件仍不入册** —— 它只测过隔离组，`port default vlan` 一次都没验过，**「同型号 / 同族」不构成入册理由**。② 新增 `SHUTDOWN_TESTED_FIRMWARES`（两个固件）。
  **`enforce_draft.py` 的一处真实缺陷**：`sendable` 原本写死成 `firmware == TESTED_FIRMWARE`，**只认一个单值**。于是 `.26` 的固件明明在本轮实测通过了完整 shutdown 流程，却因「只认单串」被判 `firmware_not_tested` 而拒绝下发——**「已实测的固件」是一个集合，不是一个值**。已改为集合判定，并把该模块的默认值从单值改成 `None`（语义等价：缺省即视为可发送）。
  **新单测 22 项（`backend/tests/test_enforce_exec.py`）**，夹具用的是**本轮从 `.26` 拿的真机原文**（`b_evidence.txt` / `c3_pvid_change.txt` / `c31_vlan_gateway.txt`），不是自编样本——所以这批断言验的是「新产品代码能不能吃下真机输出」。覆盖：快照先于下发落库、`shutdown` 成功/回显报错/**回显无错但读回没变**、`isolate_vlan` 的四条降级（固件未确认 / 目标 VLAN 有网关 / 被 trunk 承载 / 未配置隔离 VLAN）、`isolate` 成功但链路 down 判失败、dry-run 不动库、非 `enqueue` 决策不发命令。
  **写解析器时又踩三处格式坑，都记进 `AGENTS.md` 与 V7 §5.6 预检**：`display vlan` 的 Ports 列**同组后续端口不带 `TG:` 前缀**（VRP 只在每组第一个口打前缀，实测 `TG:GE0/0/8(U)  GE0/0/52(U)` **两个都是 tagged**，只看前缀会漏掉）、**数据行开头有 `VID` 与 `Type` 两列不跳过去就会把 `177` 和 `common` 当端口名**、**分隔线 `-----` 会被当成非端口文本而让解析在第一行就提前收工**。第三条最阴险——返回的空列表会被读成「这个 VLAN 没有任何 tagged 口」，于是**预检通过、一个实际承载着上联的业务 VLAN 被当成隔离 VLAN**。
  `test_enforce_plan.py::test_the_confirmed_list_starts_empty` 随之改为 `test_confirmed_list_holds_only_measured_firmware`：断言清单**只装实测过的固件**且**不做前缀/通配**（`"V200R010"` 必须判 False）。

- **2026-10-17 16:05:50** **★ 档 C 查出一处会「静默判成功」的命令语法错误，并实测通 `isolate_vlan` 唯一的落地形态。** 已回写 V7 **§九（订正）**、**§5.6 第 2 条**、**§15.9.2（新增小节）**，并同步 `AGENTS.md`。落盘 `test/2026-10-17-port-ge09/`（`c_isolate_probe.py` / `c12_display_probe.py` / `c2_command_form.py` / `c3_pvid_change.py` / `c31_vlan_gateway.py` 及各自回显原文）。
  **【订正】V7 §九 把 `isolate_vlan` 的命令写成 `port access vlan N`，该命令在华为 VRP 上不存在。** 实测（`.26` / S5720-52P-LI-AC / V200R010C00SPC600，接口视图）：`port access ?` → **`Error: Unrecognized command found at '^' position.`**；`port ?` 列出的 11 个 `port ` 关键字里**没有 `access`**，有的是 `default`（`Specify current port's PVID VLAN characteristics`）；`port default vlan ?` → **`INTEGER<1-4094>  VLAN ID`**。
  **错因：`port access vlan` 是思科 IOS `switchport access vlan` 那一族的语法，被写进了华为 VRP 一节。**
  **为什么一直没被发现**：§七 的快照解析、§5.6 的字段名、设备上真实存在的配置行**全都是 `port default vlan`**，所以这一行**与全文其他各处本来就自相矛盾**，只是一直没人拿它上真机验过。
  **★ 为什么这不是笔误级别**：§15.9 第 2 条已实测「Netmiko 对不存在的命令**不抛异常**」。照原句实现，执行器会拿到一个**没有 `Error:` 的回显**、把失败判成成功，而设备上什么都没变——正是 V7 反复警告的那个失败模式。已加进 `AGENTS.md`：**凡是要写进 §九 / §五 的设备命令，落地前必须有一次真机回显留档。**
  **【实测通过】`isolate_vlan` 其实不需要专用命令。** §1.6 前置已查（AGENTS.md 强制前置）：十二个项目里 isolate 语义唯一可参照的是 **PacketFence `_setVlan`（把 access VLAN 改成策略 VLAN）**，借语义不拷源码（GPL-2.0）；**没有现成的「VRP 隔离 VLAN 命令」，本档为自写探测**。实测 `port default vlan 177`（177 已在 `vlan batch` 内、FDB 0 条、**本机无 `Vlanif177`**）的**下发 → 读回 → 恢复三段全过**。
  **★ C3-3 是 `isolate_vlan` 存在的全部理由，现已有非纸面证据**：改完 PVID，**`ifOper` 仍为 `up(1)`、`ifAdmin` 仍为 1、PHY 仍 `up`、配置里没有 `shutdown`**，目标 MAC 的 FDB 条目换到 VLAN 177；改回 321 后 `access_vlan` 与 running-config 哈希**逐字节回基线**，MAC 回到 VLAN 321、流量恢复。对照之下 `shutdown` 是链路断（`ifOper=2`、PHY `*down`、终端彻底失联）。**若改完 PVID 端口也 down 了，它就等价于 `shutdown`，这个动作就没有独立价值** —— 所以这条判据必须进产品测试。
  **★ 顺带改掉一条会把路堵死的设计**：`checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` 的入册条件原写「找到隔离专用命令才入册」，而**华为 VRP 本来就没有这个命令**（`.27` 与 `.26` 两个固件上都没有，`.26` 只有端口隔离组 `port-isolate group`，那是二层隔离、不涉及 VLAN）——**按那个条件清单一永远填不满，`isolate_vlan` 就永远只能降级 `shutdown`，条件本身把路堵死了。**
  新入册条件：**该固件上 `port default vlan <id>` 的「下发 → 读回 → 恢复」三段都实测通过，且实测确认链路保持 up**。键仍是 `switches.firmware_version` 精确串、**不做前缀/通配**，**只解 1 台不是解一个族**（全网 12 固件 77 台 → 12 次实测）。
  **★ `isolate_vlan` 新增两条预检**（缺了会做出比 `shutdown` 更糟的结果）：① **目标 VLAN 必须没有三层网关**（有网关则终端换过去照样出网，「隔离」是假的；查 `display ip interface brief`，**只匹配 `^Vlanif<vlan-id>` 开头的行**）；② **目标 VLAN 不能是被 trunk 承载的业务 VLAN**。第 ② 条有本轮的反例样本：**VLAN 177 的 FDB 是 0 条、看着像空 VLAN，实际被 GE0/0/8（`.27` 接入口）与 GE0/0/52（上联）两个 trunk 口 tagged 承载**，它当时为空只是因为 `.27` 自己没在下挂终端 —— **「当前没有 MAC」与「没有业务」是两回事**。两条不满足即降级 `shutdown` 并在 `action_taken` 写明理由，禁止静默替换。
  **本档又踩 2 处探针错 + 2 处脚本错**：① **差点只凭 `port ?` 就下结论「本设备没有隔离命令」——错的，`port ?` 只列 `port ` 带空格的关键字族，连字符的 `port-isolate` 根本不在这一层**，而 `.27` 上恰恰有 `port-isolate enable`；**探针问错了问题，答案干净，结论却是错的**。正确做法是从 `display` 侧反推（`display port-isolate ?` → `group`、`display isolate ?` → `Unrecognized`）并**配一条对照探针**（`display qos ?` 正常输出）证明 `?` 本身工作正常。**`display` 是唯一可以放心打 `?` 的命令族**（无配置副作用）。② **`"177" in display ip interface brief 的输出` 判成「VLAN 177 有网关」**，因为 **`192.127.177.251/24` 里就含 "177"** —— 子串匹配 IP 会拿到一个看起来合理的错误结论。③ **`dev.enable()` 没能让设备留在 system-view**：`admin` 已是 privilege level 15，Netmiko 认为已在特权态、`enable()` 直接返回而**并没有发 `system-view`**，紧随的 `interface` 就在用户视图被判 `Unrecognized`；改用 `send_command_timing("system-view")` 并校验回显含 `Enter system view`。**顺带一条通用结论：视图内一律用 `send_command_timing`** —— `send_command` 等的是用户视图提示符 `<sysname>`，`system-view` 一发出去就变 `[sysname]`，等不到抛 `ReadTimeout`。④ `parse_port_config` 的 `access_vlan` 是 **int 不是 str**，拿 `"321"` 比恒为假 → **触发了一次不必要的回退**（设备没坏但白跑）；且本机控制台 GBK，打 `⚠` 抛 `UnicodeEncodeError` 把 `finally` 里的汇总整个打掉，**设备已被正确回退却看不到最终状态** —— **回退逻辑与汇总输出必须互不依赖**。

- **2026-10-17 15:53:43** **在 `.26` 的 `GigabitEthernet0/0/9` 上做完写入类实测（第二个固件），16 项判据全过、端口已恢复、哈希逐字节回基线。** 落盘 `test/2026-10-17-port-ge09/`（`b_write_ops.py` / `b_evidence.txt` / `b_write_ops.json`）。**已回写 V7 §15.9.1（新增小节）、§十五 的 A2 分类、§5.6 第 2 条。**
  **为什么做**：V7 §15.9 原有 9 条写入行为结论全都标着「限 V200R022C00SPC500，换固件必须重测」，而 `.27` 当时是库里唯一可写设备，这条限制一直没机会消。本轮 `.26`（`switches.id=111` / S5720-52P-LI-AC / **V200R010C00SPC600**）可写，于是先把它消掉 —— **也是把 A2「其他固件的写入行为」从「永久接受」捞回成「已有一个第二固件样本」**。
  **复测结果：9 条里 7 条逐条复现**（Netmiko 自动 `system-view` + 末尾 `return` 的回显结构；判成败必须解析回显不看异常；幂等的 `Info: Interface <port> has already been shutdown.`；配置出现独立 ` shutdown` 行且 PHY 变 `*down`；快照 7 字段可得性与「未配置字段不出现」；`parse_port_config` 在本固件输出上直接解出 `access` / `321` / `admin_shutdown=True`）。**首次 `shutdown` 回显无任何提示行；重复下发是 `Info:` 级不是 `Error:`** —— 这一条现在跨两个固件确认。**仍未跨固件验证的：trunk 追加语义、超时基准、reboot 交互、`isolate_vlan` 命令是否存在**（S5720 是老型号，不能从 `.27` 的结论推）。
  **★ 本轮新增两条事实**：① **`ifAdminStatus`（`1.3.6.1.2.1.2.2.1.7`）在阻断期间为 `down(2)`、`undo shutdown` 后回到 `up(1)`** —— 所以采集侧不必解析配置原文就知道端口是否处于我们造成的阻断态，`enforce_plan` 的 `block_effect` 可直接由该列喂，不必为此多开一次 SSH。**但判别力有限：`=2` 只说明「被管理性关闭」，不说明是我们关的**，必须与 `block_records` 里未释放成功记录合看，缺一个就会误判。② **`ifLastChange` 能把阻断时长量出来**：本轮 `shutdown` 落在 `2555373` ticks、`undo shutdown` 落在 `2558451`，**差 3078 ticks = 30.78 秒**。TimeTicks 是 1/100 秒不是毫秒，错算只差 100 倍、看起来仍像模像样。
  **★ 恢复验证比 2026-10-14 那轮强一档**：上轮只比配置哈希，而「配置回到基线」**不等于**「链路真的通了」。本轮加三项独立于 CLI 的判据（SNMP `ifOper` / FDB 重新学到 `002b-67cf-2452` / LLDP 邻居回来）加 PHY 与流量，**四项全部通过且首轮轮询（10 秒）即全恢复**。
  **★ 护栏拦住了一次误判，不只是一次误操作**：档 A 取到的基线与 20 分钟前初测不同（`0b634be8…` → `5ee91374…`，257 → 258 行）。按「哈希清不掉就停止所有写动作」**没有立刻下发**，逐段比对 70 个非空配置段后定位到 **`GE0/0/8` 被从 `access vlan 321` 改成 trunk**（放通 93/177/179/189-193/195/241/300-301/321），**是用户为调通 `.27` 所做**（uptime 7h3m 证明期间没有重启）。**不查就直接下发，「哈希没回到基线」会被归因成实验失败，而真正的原因在旁边。**
  **本轮又踩 3 处探针错 + 1 处纪律失误（第 6~8 次同款）**：① **`walk_column` 的 `rows` 里第一项是完整 OID**（`…2.2.1.2.13`），不是裸索引 `13`；拿它当索引再拼一次 OID，设备回 `No Such Instance` —— **看着像设备没这列，其实是我拼错了**。② **PySNMP 的 varbind 是 `VarBind(oid, value)`：`vb[0]` 是 OID，`vb[1]` 才是值**；`int(vb[0])` 抛 `TypeError`，**若被 `except` 吞掉，四个值会一起变成 `null`，而设备回的是正常的 `= 1` / `= 645589`** —— 静默吞异常把「取值错」伪装成「没采到」。仓库里 `probe_fdb_getnext.varbind_value()` 早就写的是 `varBinds[0][1]`，**该先查没查**。③ **同一台设备两张表两种端口名格式**：`display interface brief` 表头是全名 `GigabitEthernet0/0/9`、`display mac-address` 的 `Learned-From` 是短名 `GE0/0/9`，拿错格式得到的 0 行与「表就是空的」无法区分。④ **纪律失误**：追查哈希时把 `display current-configuration` 全文原样落盘，**带着 4 行设备侧密文**（`radius-server shared-key cipher`、`local-user admin password irreversible-cipher`，VRP 的 `cipher` 形态**可解密**），违反 AGENTS.md「社区和口令不写进本目录」。已补脱敏后重落盘并复验（`%^%#`、`$1a$` 出现 0 次）。**教训：读回类证据落盘前一律过脱敏，别等写完再想起来。**

- **2026-10-17 15:44:12** **`.26` 的 `GigabitEthernet0/0/9` 交作测试口：完成只读盘查并制定后续计划，未下发任何命令。** 落盘 `test/2026-10-17-port-ge09/`（NOTES + PLAN + 四个只读脚本 + 三轮原文）。
  **盘到的硬事实**：`.26` = `switches.id` **111** / sysname `241.26|4#3F_ICN` / **S5720-52P-LI-AC** / 固件 **V200R010C00SPC600**（VRP 5.170）；
  GE0/0/9 是 **access VLAN 321**、描述 `----------------------> xumai-SXF-box`、PHY up、**FDB 上有 1 条真实终端 `002b-67cf-2452`**、
  LLDP 邻居 `LAPTOP-TP` 在线、今天 10:32:47 才 up；**所以这个口不是空口**，用户 15:26 确认「可以断」。
  **三轮只读各取一次 running-config 哈希，三次逐字节相同（基线 `0b634be8…f58c5ab`）** —— 只读无副作用这条可证。
  **这个口的价值在三点**：① 它是**第二个固件**（`.27` 是 V200R022C00SPC500），V7 §十五 的 **A2「其他固件的写入行为」** 此前因「只有一台可写设备」被归进永久接受，本轮是捞回来的机会；
  ② `checks.ISOLATE_VLAN_CONFIRMED_FIRMWARES` **现在是空集**，全网 `isolate_vlan` 一律降级成 `shutdown`（断链路），测出一条就解一个锁；
  ③ 是一次真实场景的阻断演练（GE0/0/9 上 1 个真实终端、单口 MAC 数远低于 `suspect_cascade` 阈值，按 §5.2 就是合法的 `role='user'` 候选）。
  **★ 但一次实验解不开一个族**：`firmware_supports_isolate` **按固件串精确匹配、明确不做前缀/通配**，所以即使测出 V200R010C00SPC600 通过也**只解 1 台**（全网 12 种固件 77 台）——入册是「12 族 × 每族 1 台」的采样任务，不是一次实验。
  **探针错 2 处（第 6 次同款，先查探针）**：① `display mac-address | include GigabitEthernet0/0/9` 返回 0 行，**错在那张表的 `Learned-From` 列是短格式 `GE0/0/9`**，全名 include 一个字都匹配不上，改短格式立刻拿到 1 条；② `display interface brief | include description` 返回 0 行，**因为 `display interface brief` 的输出里没有 description 列**，要查描述得用 `display interface description`。两条都记进 NOTES。
  **顺带纠正 CHANGELOG 2026-10-15 那条「真机 engineID 样本入库」**：`.26` 的 engineID 确实取到了（`800007DB03C4B8B4546770`），**但开发库的 `switches` 表里根本没有 `SNMP_ENGINE_ID` 列** —— `sql/dm8/007_snmp_engine_id.sql` 没执行过。所以 `models.py` 的 `Switch` 没有这列是「与表一致」而不是漏写，但要补执行或写清「该脚本只在生产库跑」。另记：开发库 `BLOCK_RECORDS` / `PORT_CONFIG_SNAPSHOTS` / `DETECTION_EVENTS` / `BLOCK_POLICIES` / `SWITCH_PORTS` / `SWITCH_SVIS` **全 0 行**（采集与阻断还没跑过一轮），26 张表对上 §7.2 清单。
  **产品侧现状已核对**：投递决策 `enforce_plan.plan_round` 完整（护栏 / 策略 / 固件降级 / `already_blocked` / `block_drift`），
  命令草稿 `enforce_draft.py` 齐全但**只冻结 `.27` 那一个固件且不下发**，解除只做配置比对不发命令 —— **真正缺的是执行器**，且要按「先实测再落地」做（用户 15:33 拍板）。
  另外 `.26` 的 `GE0/0/8` 描述写着 `-------------------->xumai-use-for-test` 而它**正是 `.27` 的接入口**，与 GE0/0/9 只差一位数字，**极易混为一谈**；`GE0/0/52` 是到 241.254 的唯一 trunk 上联且 STP ROOT。两者一律禁碰。

- **2026-10-17 11:28:33** 记下搬到可连交换机之后的采集计划，放在 `test/2026-10-17-reconnect/NOTES.md`。尚未执行，未改 V7。
  只补第三批 Load（沿用 `a4_fleet_p95.py`，20 轮、并发 3、带 `ifLastChange`）、tick 整数、一台一次的出端口 GET、以及 PVID 与桥端口映射的成对原文。
  不重采已经闭合的读侧，不把并发调到 12，不在 `switches.id=3172` 上写配置或再拔线。写命令只走已冻结的草稿，且固件必须是 `V200R022C00SPC500`。测量当天不改 `COLLECT_REPLICAS`。

- **2026-10-17 11:21:33** 把 V200R022C00SPC500 上已测过的阻断命令收成草稿，解除只做配置比对。
  `shutdown` 的命令是 `interface <port>` 加独立一行 `shutdown`，不含 `system-view` 和 `save`。回显里的 `already been shutdown` 只表示重复投递，不算首次成功；`Error:` 仍是失败。
  `isolate_vlan` 在这台固件上没有对应命令，草稿降级为 `shutdown` 并写 `firmware_not_confirmed`。不使用 `port-isolate enable`。其他固件的同一命令标成不可发送。
  当前配置与快照一致时，`POST /api/v1/block-records/{id}/release` 只把未释放成功记录标成 `released`，不发恢复命令。`port_NULL0.txt` 这种空配置全部字段保持空。
  不一致时给出补偿步骤：管理性 `shutdown` 用接口视图里的 `undo shutdown`；默认 access 被写成显式 `port link-type` 时用 `undo port link-type`；多出来的 trunk VLAN 每个单独一条 `undo port trunk allow-pass vlan <id>`。记录保持未释放。
  `port default vlan` 只验证过读回、没有验证过下发，字段不一致时草稿 `sendable=false`。本模块不调用 Netmiko。

- **2026-10-17 11:05:48** 把还能离线做完的读侧落库和判定补上，仍然不连接交换机、不下发。
  接口表里的以太网口会新建 `switch_ports`，角色固定 `unknown`。`Vlanif` 只把 VLAN 号写入 `switch_svis`，静态 VLAN 名继续不入库。
  ARP 在同一 MAC 只有一个 IP、且不是冲突 IP 时回填台账，`ip_source` 用 `snmp` 或 `l3_reverse`。
  LLDP 的 `lldpRemPortId` 不像接口名就标未识别，不把乱码当端口；`remote_sys_name` 与在册名称唯一对齐时才写 `matched_switch_id`。
  结算的 appear / move / disappear 写入 `device_location_history`。`last_collect_time` 超过 `2×P` 才记 `collect_stale`，从未采集过的不记。
  端口绑定在绑定口以外记 `binding_violation`，只告警。策略可以入库和停用，`scope_key` 在停用时清空；保存策略、快照函数、配置原文入库都不发命令。
  快照只解析已经拿到的端口配置原文，原文里没有的字段保持空。连续误判只把端口 `enforce_suppressed` 置位，不改策略动作。
  上联路径能算最短路；存在远端 VLAN 时预检保持 `unknown`，因为 `dot1qVlanStaticEgressPorts` 没有正式样本。
  INFORM 接收规则按回环结果写成：不传 engineID 接受，传错拒绝。延迟注入只用已落盘的秒数，不据此给出建议副本数。
  界面补了策略页、告警中文、端口级联列，以及采集时间超过 120 秒标黄。达梦这台当前连不上（`CODE:-70028`），822 原文回放用例因此跳过。

- **2026-10-17 10:49:22** 把已经落盘的读侧数据接成一轮采集，周期采集仍然默认关闭。
  `tick` 在 `SNMP_COLLECT_ENABLED` 关着时返回 `snmp_collect_disabled`；开着但没有数据库会话时返回 `needs_session`，不 walk。
  有会话才跑 `run_collect_round`。barrier 留在同一次调用里：当前 Celery 没有 result backend，按交换机拆任务会在半轮上结算。
  结算之后调用 `plan_round`，只把判定写成 `detection_events`。`isolate_vlan` 在固件白名单为空时仍降级为 `shutdown`，事件类型是 `enforce_held`，详情写明「已判定、未投递」。本波不写 `block_records`、不下发、不调用 `save_config()`。
  CLI 只解析已经拿到的原文。11 个已过门槛的固件走锁定版 `huawei_vrp_display_mac-address`；`V600R023C00SPC500` 与空固件仍是 `CollectionNotReady`。`mac_source=cli` 但没有原文记 `drop`，本波不开 SSH。
  旁路列解析接口、ARP、LLDP 与 PVID。PVID 只有在同一份原文里有走完的 `bridge_ifindex` 时才写入 `access_vlan` / `native_vlan`。`dot1qVlanStaticName` 只解析不入库，空名保留（`id=111` 的 4094 行）。`ifAlias` 在 822 上 walk 报错，描述改用 `ifDescr`，不因此丢掉接口表。ARP 冲突不编 VLAN。
  向导预览带上两批已测容量：A4′ `Load=19.020`、`W_rec=28`（上界），以及 2026-10-16 八列 `Load=10.034`、`W_rec=15`。不足 3 批时 `suggested_w` 为空，文案是「样本不足，不出建议副本数」。预览不写 `COLLECT_REPLICAS`。
  这样做是因为读侧和告警侧用现有夹具就能接上；建议副本数还缺第三批独立测量，写设备也还没有干净的可写交换机。

- **2026-10-16 17:06:41** **⚠ 当场订正自己刚写的一句话：`W_rec = ceil(Load)` 是错的。**
  回头核对容量表时发现：`Load=19.020` 对应 `W_rec=28`，而 `ceil(19.020)=20` **对不上**。
  查 §2.5 公式行（第 438 行），真身是 **`W_rec = max(1, ceil(Load / 0.7))`**（占用率目标 70%），
  六个既有行全部吻合（`ceil(19.020/0.7)=28`、`ceil(12.680/0.7)=19`、`ceil(6.340/0.7)=10`、
  `ceil(17.962/0.7)=26`、`ceil(11.975/0.7)=18`、`ceil(5.987/0.7)=9`）。
  `S = Load × P / W_rec` 也验过：`19.020×60/28=40.76≈40.8s`、`12.680×90/19=60.06≈60.1s`、
  `6.340×180/10=114.12≈114.1s`。
  **错因：数字是照着表抄的，没回头看公式行** —— 「乘除先算一遍再写」这条本轮又省掉了。
  好在**表里六个数互相自洽**，错的是我**新写的这句话**，既有结论一个没改坏，
  且当场核出当场改。**本次回写的每个数都改成由 `Load` 现算，不再手抄。**
  同时把 10-16 那轮加进 §2.5 容量表（`ΣT_p95=602.05s`，三行由公式现算）：

  ```
  P=60    Load=10.034  W_rec=15  S= 40.1s   占用率=67%
  P=90    Load= 6.689  W_rec=10  S= 60.2s   占用率=67%
  P=180   Load= 3.345  W_rec= 5  S=120.4s   占用率=67%
  ```

  并在「正式实测依据」那句上加限定：**28 按上界读，不是定值**。

- **2026-10-16 17:06:41** **锚点连续三次对不上，都是同一类错**：① 回写脚本里两个相邻字符串字面量
  **漏了换行符**；② 抄容量表时 `P=180` 后**多打一个空格**（文件里是 3 个）；
  ③ 给 CHANGELOG 的锚点**加了 2 个前导空格**，而实际那行前面接的是时间戳前缀、没有缩进。
  ⚠ 与本项目已记的 OID（`.32` vs `.9`）、字段名（`columns` vs `column_seconds`）、
  文件名（`step7_` vs `t7_`）、章节标题同源——**都是在写「我认为应该存在的字符串」**。
  **可用的改法（本轮已生效）**：锚点**只取要替换的那一段本身，不带任何推断出来的前后空白**；
  抄表前把目标块 `repr()` 打出来逐行 `equal` 比对；涉及乘除的数一律现算。
- **2026-10-16 17:31:22** **★★ `Load` 建议口径定案（用户拍板「按推荐的来」，但离线复核推翻了推荐的一半）。**
  **先答「能不能靠加样本量解决」**——两份产物各切前 10 / 后 10 轮：
  **批内差（P95）3.9% / 3.0%，批间差 61.9%** —— 
  **批内差小一个数量级，所以差异是环境差异、不是估计量噪声，加样本量这条路走不通。**
  **换统计量也不解决**：批间差最多从 61.9% 压到 40.4%（均值），**没有消掉**。
  另有一条独立佐证：**两批的逐轮全网中位几乎相同**（3.5–3.7 vs 3.6–3.8 秒），
  **「典型设备」的性能两批没变，差的全在少数设备的额外时间上**。

- **2026-10-16 17:31:22** **定案五条**（§2.5.1 / §2.5.2）：
  ① **统计量保留 P95，不换**，`W_rec = max(1, ceil(Load / 0.7))` 与 `/0.7` 目标一并不变；
  ② **建议值取最近 `K = 3` 个独立批次的 `Load` 中位数**，
  **不足 3 批只提示样本不足、不出数**——⚠ **不拿现有 2 批凑中位数当定值**：
  两批区间 `10.034 … 19.020`（极差 **1.90×**），取中位落在 `W_rec=21`，
  **离任何一个真实批次都有 6~7 个副本的差**；
  ③ **建议同时给出 min / 中位 / max 三值**——只给单值会把 7 个副本的不确定性藏起来；
  ④ **慢台数量升为一等现场指标**，定义 `慢台 = 该台 P95 > 2 × 该批全网 P95 中位数`
  （**自相对**，不用 `> 30 秒` 这种换网络规模就失效的绝对阈值）；
  实测 A4′ **27 台（35%）占 ΣT_p95 的 83%**、10-16 **16 台（21%）占 58%**——
  **慢台占比差 2 倍而快台逐台只差 +10.4%，它就是解释 `Load` 波动的那个变量**；
  ⑤ **下调门槛**：往下调需**最近连续 3 批**中位数都低于当前档，**任一批偏高则维持**。

- **2026-10-16 17:31:22** **与本方案「宁保守不冒进」的哲学有张力，已在 V7 里写明而不是绕开**：
  按那条应取**上界**（28）。取中位数是效率侧选择，理由三条同时成立：
  `/0.7` 已吃掉 30% 余量；**常态浪费与极端保护不该压进同一个数**
（用上界会让绝大多数正常时段多跑 13 个副本）；坏时段已有专门手段
（§2.5「积压当天可见」→ 人工加副本），不必在常态配置里预买保险。
  **第 5 条的下调门槛是这条选择的刹车。**

- **2026-10-16 17:31:22** **§1.6 开源参照已查（AGENTS.md 前置步骤，结论：`S ≤ P` 口径为自写）**：
  **Celery 5.6.3 逐行核本地源码**：`worker/autoscale.py` 的 `Autoscaler.qty` 就是
  `len(state.reserved_requests)`——**信号是队列长度而非任务耗时**，
  **Celery 没有「按耗时分位数算副本数」的机制**；借「**缩容抑制**」一条
  （`scale_down()` 要求距上次扩容超 `keepalive`，`AUTOSCALE_KEEPALIVE` 默认 30 秒；
  构造时 `assert self.keepalive, 'cannot scale down too fast.'`）→ 对应第 ⑤ 条下调门槛；
  **Netdisco** 的 `parallel_init()` 并发是配置文件写死的固定进程数；
  **LibreNMS** 官方 Dispatcher 容量判据是
  `"Keep Consumed Worker Seconds below Maximum Worker Seconds … and Devices Pending is 0"`
  —— **工时比值 + 积压量，不是耗时分位数**
  （workers 数是固定值 `PollerConfig(24, 300)`，文档自承 "not always optimal"），
  **这一条正面支持保留 P95**。其余项目均非调度器。
  ⚠ **另记一条防踩坑**：**不得照抄 Celery `--autoscale` 的 help 文本**——
  `Autoscale.name` 写 `"<min workers>, <max workers>"`，
  但 `convert()` 实际是 `tuple(reversed(sorted(map(int, value))))`，
  **两个数会被排序归一化、输入顺序无关，返回 `(max, min)`——help 的顺序与实现相反**。

- **2026-10-16 17:31:22** **`.27` 的 `GE0/0/1` 现状已核对，我那条「网线还插在 GE0/0/2」是过期提醒。**
  只读实测：`GigabitEthernet0/0/1` = **up/up**，FDB 里 `002b-67cf-2452` 挂在
  **`GE0/0/1` VLAN 321**（与基线一致，NOTES §1.5 记的是「配置无需动」）；
  `GE0/0/2` = **down/down**，线不在那里。
  ⚠ **该提醒描述的是阶段 A 期间的中间状态**（NOTES 记「`GE0/0/1` 拔下 1 次 +
  `GE0/0/2` 插上/拔下共 3 轮」），操作者早已插回，**待办自动作废**。
  **教训：写进待办的物理状态是快照，会过期。提醒别人动手之前先读一次设备**，
  否则会把一条不存在的待办说成「你还没做」。
### 20 轮跑完：`Load` 口径被证明是**尾部主导**的，`19.020` 与 `W_rec=28` 的可信度要重估

- **2026-10-16 16:55:03** **★ 20 轮（8 列含 `ifLastChange`、`8/1`、并发 3、77 台）跑完：45 分钟，**
  **77/77 有有效样本、满轮 76/77 = 98.7%、作废 2 轮（`2873` `valid=18/20`，丢包成因，§15.1 已记）。**
  `ΣT_p95 = 602.05s` → **`Load(P=60) = 10.034`**，单轮 P95 中位 **4.263**、max 47.98。
  新增列覆盖 **77/77**、0 台 0 行、逐台行数与 `ifOperStatus` **77/77 相同**、中位 **0.299 秒**
  （对照组 0.291，同量级）。

- **2026-10-16 16:55:03** **★★ 真正的发现：`Load = Σ(P95_i)/P` 被尾部主导，而尾部是当天网络状况的函数。**
  快台 50 台均值 3.98→4.39（**+10.4%**）；慢台 27 台均值 34.90→14.17（**−59.4%**）；
  **中位数 4.27 → 4.26（差 0.24%）**。
  `ΣT_p95` 分解：中位数部分 **328.1 vs 328.3 秒（差 0.8）**，尾部 **942 vs 351 秒**——
  两批差 539 秒**几乎全部来自尾部**。
  **慢台集合根本不稳定**：A4′ 慢台 **27 台**、本轮 **13 台**；
  `2880` **55.67 → 4.15 秒（−93%）**、`2889` 46.66 → 3.98、`407` 41.42 → 5.59。
  同参数同设备，墙钟 **72.3 vs 46.3 分钟（差 36%）**。

- **2026-10-16 16:55:03** **两条结论分开说：**
  ① **加列代价 ≈ +7.5%**（0.3 秒 ÷ 快台 3.98 秒；逐台中位 +3.24%）——
  与波动尺子（中位 2.5% / 最大 9.4%）**同量级，不显著**，但方向一致；
  ② **`19.020` 与 `10.034` 谁也不比谁准**，差 47% 全来自慢台数量。
  **A4′ 那天网络更差，所以 `19.020` 很可能偏保守**；
  ⚠ **但也不能反过来取 10.034** —— 那 46 分钟里同样有 13 台慢台，只是少一些。

- **2026-10-16 16:55:03** **⚠ 这直接影响 §2.5 容量表的输入**：`W_rec = max(1, ceil(Load / 0.7))`（§2.5 公式行，占用率目标 70%）由 `19.020` 推出 **28**；
  若真实 `Load` 接近 10，**28 个副本明显过度**。
  **诚实表述：`Load` 的不确定度远大于它与建议档位的关系；**
  **在拿到多次测量的中位数之前，`W_rec=28` 只能当上界看，不能当定值。**
  处置（待拍板）：`Load` 改用**多次测量取中位数**或换成对尾部不敏感的统计量；
  **并把「慢台数量」当成必须记录的现场指标**，而不只是一个注脚。已回写 V7 §2.5。

- **2026-10-16 16:55:03** **又一处探针错（已修）**：慢台 Top10 那张表我写成 `zip(sorted_a4, sorted_cur)`，
  把两边的**名次**配对了而不是按 id —— 两边排序不同，配出来的「同一台」全是假的
  （表里 `2880` 显示 47.98 秒，实际那是 `2873` 的值）。
  **主结论不受影响**（median / sum 不依赖配对），但那张表不能用；已改成按 id 对齐重出。

- **2026-10-16 16:55:03** **锚点又栽一次（已修）**：回写脚本里 `OLD` 写成两个相邻字符串字面量、
  **中间漏了换行符**，拼出来是一行而文件里是两行，锚点 0 次。
  ⚠ 与本项目已记的 OID / 字段名 / 章节标题同源——**都是在写「我认为应该存在的字符串」**。
  已改成 `NL.join` 显式拼行，且改之前先把目标块逐行打印核对。

### `ifLastChange` 重测探针（全网 3 轮 × 两口径）+ 并发探测

- **2026-10-16 15:42:14** **全网 77 台 × 3 轮、同批次两口径（`8/1`、并发 3）测 `ifLastChange` 的代价。**
  ★ **可以直接用的结论**：**77/77 台全部采到、0 台 0 行**；行数中位 33、区间 13–116，
  **与 `ifOperStatus` 逐台完全相同（77/77）**——两列同表同索引空间，**这是一次独立验证**；
  该列逐轮秒数 `n=231` 中位 **0.296 秒**（对照组 `ifOperStatus` 0.284，**同量级**）；
  **加列没有增加任何作废**（两口径都 77/77 有有效样本、0 轮作废）。

- **2026-10-16 15:42:14** **⚠ 但 `Load(P=60)` 没有更新，3 轮不够 —— 这是探针自己算出来的判定。**
  给对比脚本加了一把**尺子**：口径**没动**的列在同一批次里的差就是纯网络/负载波动。
  实测未改动列 `|Δ%|` **中位 2.5% / 最大 9.4%**，而加列后的 `Δ P95` 中位 **+9.2%**
  —— **落在波动上界之内，3 轮分不出「加列贵 7%」与「这轮网络抖了 9%」。**
  ⚠ 若只看「Δ% 中位 +9.2%」，很容易误当成可靠的代价。
  那个 `Load` 复算（5.350 → 5.746）**不可用**：n=3 时「P95」取到的是样本最大值，
  与 n=20 的第 95 百分位不是同一个统计量（§15.1 已批过「n=3 不是 P95」）。
  **A4′ 的 `19.020` 暂时保留**，V7 §2.5 已加口径边界说明它**不含这一列**；
  **跑满 20 轮（约 77 分钟）才定值，列入待办。**

- **2026-10-16 15:42:14** **★ 实测否定了「加并发能缩短采集时间」这条路（回答提问）。**
  并发 3 → 12：墙钟 303.1s → 191.5s，**加速 1.58× 而并发是 4×**；
  **逐台 P95 中位 +167%、最差 +822%**，未改动列**全部 +99%…+263%**；
  作废轮次 0、77/77 有有效样本 —— 说明是**链路/共享资源饱和**，不是设备被打爆。
  ⚠ 加并发省不下多少时间，却把**每一台**都拖慢；而 `Load = Σ(T_round,i)/P` 用的就是每台耗时，
  **拿被挤慢的数替换 `19.020` 会悄悄低估真实负载。** 已回写 V7 §2.5。

- **2026-10-16 15:42:14** **★ 本轮又踩了一次「补丁部分失败 = 没改」，而且没验证就跑了测量。**
  `main()` 里 `patch()` 在循环内，`raise SystemExit` 直接跳出，
  而 `write_text` 在循环**之后** —— 第一个 patch 打了 `[ok]`，**文件却根本没写**；
  我**没验证开关生效就跑了 312 秒的测量**，跑完才发现并发还是 3。
  ⚠ **`[ok]` 只说明锚点找到了、内存里替换了，不说明写盘成功。**
  凡是用来**改变测量条件**的开关，必须先验证再跑；
  已补 `test/2026-10-17-p0-plan/verify_switches.py` 把四个开关全验一遍。
  ⚠ 跑错的那份产物（`_lcb2`）**已删** —— 它与 `_lcb0` 只差 tag 与测量值，
  留着会被当成不同样本。另两个坑也记在脚本注释里：
  **补丁锚点不能是另一行的子串**（`"repeats": REPEATS,` 命中 2 次），
  **对比脚本字段名要按产物实际结构写**（`column_seconds`/`column_rows`，不是 `columns`），
  **逐台比较必须按 id 对齐**（`zip(sorted, sorted)` 是按 ifIndex 排序，**配出来的「相同」毫无意义**）。

### P1-1：写入类 CLI 夹具化 + 回显解析器（`cli_feedback.py`），并查出一处字段名与取值不符

- **2026-10-16 15:10:44** **新增 `backend/netpulse/cli_feedback.py`：`enforce` 投递层的回显判据，
  从 V7 §15.9 的文字描述变成可执行代码。**
  `parse_cli_feedback()` 判成败**只看 `Error:` 行、不看异常**——
  实测 Netmiko 对**不存在的端口不抛异常**，命令"下发成功"，
  只看异常会把它判成成功而设备上什么都没变。
  ⚠ 这正好是 `block_records` 那个「未释放成功记录」判据要防的场景。
  四种 `Error:` 形态**分开记**（`wrong_parameter` / `unrecognized` / `incomplete` / `too_many`），
  因为处置完全不同：前者重试无用，后两者指向视图层级与「形态相同不代表参数集合相同」。
  ⚠ 另把 `None` 返回显式判成 `no_output` 失败——**静默把 `None` 当成功是同一条坑的另一种写法**。

- **2026-10-16 15:10:44** **新增 `parse_port_config()`：端口配置读回，7 字段里 6 个可从一份输出取到。**
  **未配置的字段一律 `None`，不填默认值**（§5.6 第 1 条第 6 点）——
  填了默认值就分不清「设备上没配」与「设备上配成默认」，
  而快照的唯一用途是事后恢复，编一个值会把端口恢复到错误的 VLAN 上。
  `allowed_vlans` 存**原始文本**；**`undo port trunk allow-pass vlan 1` 不算放行集合**
  （按全文匹配会得到 `'177 241 321 1'`——**一个看起来完全合理的错值**）。
  `shutdown` 必须是**独立成行**的 ` shutdown` 才算 admin down。

- **2026-10-16 15:10:44** **★ 查出一处字段名与取值不符：t6 快照的 `admin_status` 记的是物理状态。**
  `step6_t6_snapshot_fields.py` 的 `admin_status` 取自
  **`display interface brief` 的 PHY 列**，那是**运行态**；
  而「管理状态」的正确来源是**配置里有没有独立的 ` shutdown` 行**（同源、可用于恢复）。
  实测 `GE0/0/3` 的 PHY 是 `down`（**物理 down、管理 up**，注意区分 `down` 与 `*down`），
  配置里没有 ` shutdown`，而 t6 把它记成了 `"down"`。
  **误判方向恰好是安全的**（恢复时多发一条 `undo shutdown`，不会把该关的口开着），
  但**字段名与取值不符**必须记：照它实现快照会把「物理 down」当成「管理 down」。
  已写进夹具的 `known_mismatch` 并由 `test_cli_feedback.py::test_known_admin_status_mismatch_is_recorded` 钉住。

- **2026-10-16 15:10:44** **新增夹具 `backend/tests/fixtures/write_ops_cli.json`（49.8 KB，`device_observed`）**：
  6 条命令回显 + 6 份端口配置读回 + 2 份 7 字段快照实测 + 8 份整份配置（重启前后对照）。
  含 **`NULL0` 一条配置行都没有**的最强样本（所有字段必须 `None`）。
  生成器 `test/2026-10-17-p0-plan/build_write_ops_fixture.py`，
  **期望值全部由原文现算**，测试再用产品代码独立算一遍与之对拍——
  两者都从原文出发，对拍的是「两套实现是否一致」；
  若测试抄一份写死的答案，夹具更新后会与夹具脱节，**而脱节看不出来**。
  ⚠ 生成器**对缺文件直接报错并列出目录实列**：
  第一版凭印象写了 `step7_running_after_reboot.txt` 与 `6_access_snapshot.json`，
  实际是 `t7_running_after_reboot.txt` 与 `t6_access_snapshot.json`——
  **又一次凭印象补全文件名**（同日第 7 次同款）。

- **2026-10-16 15:10:44** **★ 新增 `ifLastChange` 的 OID 常量与换算模块 `if_change.py`。**
  `ifLastChange` 是 `ifEntry` 的**第 9 个子列 → `.9`**，**不是 `.32`**（那是 `ifHCOutUcastPkts`）。
  ⚠ **本仓库「凭印象写 OID」的第 6 次**：第一次写成 `.32`，实测 `rows=0`——
  **不报错、不提示，现象与「设备没这张表」完全一样**。
  换算式 `变化时刻 = 采集时刻 − (sysUpTime − ifLastChange)`；
  ⚠ **TimeTicks 是 1/100 秒不是毫秒**，错算出来的时间戳**仍然像那么回事**，只会差 100 倍。
  ⚠ **值 0 是有效值不是「没实现」**（IF-MIB 原文：状态若早于 NMS 子系统上次初始化则为 0，
  `.27` 上 55/57 行正是如此）——当成「没采到」会把一次「55 个口没变化」
  误报成「55 个口缺数据」，**与「残表当整表」同族**。
  `changed_since()` **只认变大**：设备重启会让它归零变小，那是计数器归零不是接口变了。
  14 项单测钉住以上全部。

- **2026-10-16 15:10:44** **撤销 P0-4（SNMPv2c 对照）为「待做」——2026-10-14 就已完成。**
  证据 `test/2026-10-14-a-class-test-plan/a8_compare.json`：
  `verdict: 通过`，v3/v2c 各 13 MAC，`only_in_v3: []`、`only_in_v2c: []`、`equal: true`。
  且**产品代码路径也验过**——`a8_v2c_read.py` 的 `_read_one()` 里 v2c 与 v3
  走的就是同一套 `_userdata()` + `walk_column()`。
  **错因**：做 P0 盘点时直接采信了 gap-list 的旧条目，**没有核对 A8 那个「主体已完成」的标注**。
  ⚠ 与同日的「`.27` 不发 trap」那条对照：那次的错是**探针的错被当成设备的能力边界**，
  这次的错是**已完成的项被当成待做**——共同点是**结论没有回查一手证据**。
  **V7 §15 那句「仍未验证的两格：① v2c 对照」已过期**，同步订正。

- **2026-10-16 15:10:44** **单测 299 → 336 项，全绿。** 新增 `test_if_change.py`（14）
  与 `test_cli_feedback.py`（23）。

### 调查：SolarWinds NPM 如何获取交换机事件 —— 结论是「轮询」，不是 Trap

- **2026-10-16 14:35:07** **★ 用户内网一手实证：Solidwinds NPM 只配 SNMP 账号密码、没有做任何 trap 配置，
  就能看到交换机接口插拔事件。** 查官方文档与 Orion SDK 后确认，
  **那些事件是轮询出来的**：
  官方文档 *"Interface status is **polled via SNMP**"*、
  *"Status of sub-elements, such as interfaces and volumes, is detected using SNMP"*、
  默认状态轮询 **2 分钟**；
  Orion SDK `Orion.NPM.Interfaces` 写死 *"Status is calculated from the
  **AdminStatus and OperStatus** properties"*，且 8 个合法状态值**无一来自 trap**。
  NPM 另有独立的 **SNMP Trap Receiver**，**那是另一个功能，需要设备侧另配发送目标**。
  **方向与 §1.6 既有结论一致，不是相反** —— 这条实证的价值在于它是**生产现场的一手观察**。

- **2026-10-16 14:35:07** **★ 直接后果：`.27` 不发 Trap 对本方案的检测主链路没有任何影响。**
  本方案主路径本来就是轮询（§4.3 + §4.5），与 NPM 同源。
  **§21.6「Trap destination 下发」是三期功能，其实测阻塞不阻塞一期与二期**；
  §21.6.5 步骤 6 的门禁判据不变（仍标「不可验证」）。已回写 V7 §15.10.1.4 ⑥。

- **2026-10-16 14:35:07** **⚠ 反向也要说清，AGENTS.md「验证某参数不重要必须配反向用例」同款纪律**：
  **NPM 能工作不能证明 Trap 通道正常**；`.27` 不发 Trap **也不能推广成
  「这批设备的 Trap 通道都有问题」**。**「轮询正常 + trap 不发」是合法组合**，
  本轮只能、也只下了「单台单固件实测」这个结论。

- **2026-10-16 14:35:07** **★ 由这条调查直接产出一条可用的采集列：`ifLastChange`（`1.3.6.1.2.1.2.2.1.9`）。**
  接口变化时刻**不必靠 `ifOperStatus` 的前后比较倒推** ——
  `ifLastChange` 是 `TimeTicks`，换算式
  `变化时刻 = 采集时刻 − (当前 sysUpTime − ifLastChange)`，**精确到 0.01 秒且完全不依赖 Trap**。
  参照 NPM 的 *Downtime History*（官方称其对 SLA 商 *"prove specific times of interface
  or port unavailability"* 有用）——**这类需求轮询 `ifOperStatus` 本就满足不了**。
  **`.27` 实测**：整列 **57 行**、`completed=true` / `end_of_column`，
  **55 行为 0、2 行非 0**，而那 2 行正是当天插拔过的 `ifIndex 7` 与 `ifIndex 8`，
  **换算时刻与人工操作吻合**。已回写 V7 §4.3。
  ⚠ **同时记下一个必须写死的判读规则**：IF-MIB 原文说明值可能是 0
  （状态早于 NMS 子系统上次初始化时即 0），**`.27` 上 55/57 行为 0 正是这个原因**；
  **0 是有效值，不是「没实现」**，把它当「没采到」会把一次「55 个口没变化」
  误报成「55 个口缺数据」——与「残表当整表」同族。

- **2026-10-16 14:35:07** **⚠ 第 6 次同款「凭印象写 OID」，当场被自己的实测打回。**
  我把 `ifLastChange` 写成 `1.3.6.1.2.1.2.2.1.32`（`.32` 实际是 `ifHCOutUcastPkts`），
  实测得到 `rows=0` 且定点 GET 返回空。
  **先查探针**后回 `vendor/mibs/huawei/IF-MIB` 的 `IfEntry` 定义，
  确认 `ifLastChange` 是**第 9 个子列 → `.9`**（同一张表的 `ifOperStatus` 是 `.8`，
  与 raw index 里已有的一致），改对后实测 **57 行**。
  **这是 AGENTS.md 已列清单的第 6 次**（前五次见「OID 必须对着 `vendor/mibs` 的原文核」一节），
  **第 6 次的成因与前五次完全同型：凭印象，没用 `resolve_oids.py`。**
  ⚠ **注意这次的现象与前五次不同**：错的 OID 返回 `rows=0` 而不是报错，
  **与「设备没这张表」在返回值上完全一样** —— 又一次「先查探针」的必要性。

- **2026-10-16 14:35:07** **顺带查清一条 MIB 与设备的差异（又一条「库支持 ≠ 设备支持」）**：
  `HUAWEI-BASE-TRAP-MIB` 明确定义了 **`hwPortPhysicalUp` / `hwPortPhysicalDown`**
  （OBJECTS 含 `ifOperStatus` + `ifAdminStatus`），看起来正是「接口物理上下线」trap；
  但 `.27` 的 `display snmp-agent trap all`（88 特征 / 756 条）里**没有这两条**
  → 这一版固件的 agent 不上报它们。
  所以这台设备上唯一的接口上下线 trap 仍是 `RUMNG` 的
  `FMRuMngRuPortLinkUp/Down`，而它虽 `on/on` 却不发包（§15.10.1.4）。

### P0-1 执行完毕：物理插拔实测确认 `.27` 不生成 trap，归因收敛到设备侧

- **2026-10-16 14:20:31** **★ 主结论：`.27`（V200R022C00SPC500）在 6 次真实物理插拔下不生成任何 trap/inform。**
  四层设备侧证据一致：`display snmp-agent statistics` 的 `Inform-PDU sent = 0` 与
  `Trap-PDU accepted = 0`；`display snmp-agent inform` 的 per-target-host
  `retries 0 / pending 0 / sent 0 / dropped 0 / failed 0`；
  **`current notification count 0`（连待发队列都是空的）**；
  抓包 162 端口 **0 个包**、同过滤器下 161 端口 **1240 个**。
  **「待发队列为 0」是关键那一格**：它区分了「发不出去」与「根本没生成」，
  本轮是后者，所以**接收端、路由、USM 全都无从谈起**。
  **这比 10-16 的结论强一层**：那次用 admin `shutdown`，留着
  「也许是 admin 层不算链路变化」的空间；本轮用真插真拔把那个空间排除了。

- **2026-10-16 14:20:31** **比 10-16 多排掉四个候选**：① **Trap 版本联动没生效**
  —— `display snmp-agent sys-info` 显示 `Trap: SNMPv1:disable, SNMPv2c:disable, SNMPv3:enable`；
  ② **trap 特征与 target-host 未关联** —— `display snmp-agent trap all` 里
  `RUMNG` 的 `FMRuMngRuPortLinkUp/Down` 是 `on/on`（当前状态而非出厂默认）；
  ③ **USM engineID 传法错** —— 包根本没到网卡，与接收端配置无关；
  ④ **插拔没生效** —— 每轮插拔都读回 `display interface brief` 确认 PHY 确实变了。
  **六个方向（接收端 / 路由 / USM / 版本联动 / 特征关联 / 事件有效性）至此全部排除。**

- **2026-10-16 14:20:31** **★ 撤销 V7 §15.10.1.2 的「要产生真实链路事件只能物理拔线……也不该做」。**
  **撤销理由**：那句留着没说出口的假设 ——「admin `shutdown` 不发」可能是
  ① admin 层不算链路变化**或** ② 这台设备这类事件根本不发，而当时**只验了 ①**。
  **留着没验的那一半当结论，正是本仓库反复出问题的地方**（探针报的数字先归因到设备那一侧）。
  实测证实了 ②。V7 已在 §15.10.1.2 打删除线并加订正框，
  **§21.6.5 步骤 6 的门禁说明同步改为「物理插拔也不行，换设备从「可能需要」变成「确定需要」」**。

- **2026-10-16 14:20:31** **★ 新增 V7 §15.10.1.4**：本轮完整证据链、排掉的四个候选、
  撤销的两条判断、连带发现，以及对 §21.6 apply 前置「不可验证」判据的更新
  —— **判据不变，只是卡点从「不知道在哪」收敛到「确定在设备的事件生成侧」**。

- **2026-10-16 14:20:31** **★ 撤销「接收端不传 engineID 会静默丢弃」这条推断（写在 10-16 的脚本注释里）。**
  那条推理链**把收发两端搞混了**：INFORM 的**权威引擎在接收方**，
  PySNMP 用**自己的本地 engineID** 派生密钥并回应设备发来的 discovery；
  把设备侧 engineID 塞进 `add_v3_user` 才是错的（会让 `usmUserEntry` 索引对不上），
  **而那正是 AGENTS.md 早就写明的正确形态**。本轮接收端据此改为不传。
  ⚠ **这条不改也不影响本轮结论**（包根本没到网卡），但它会误导下一个写接收端的人，所以必须改。

- **2026-10-16 14:20:31** **⚠ §15.10.1.3 的 engineID 待验项仍然判不了，如实保留。**
  设备侧 `Inform-PDU sent = 0`、待发队列为 0、抓包 162 零个包 ——
  设备连包都没生成，**两个 engineID 传法连被验证的机会都没有**。
  **既未证实也未证伪**，不得写成任何一方成立。

- **2026-10-16 14:20:31** **⚠ 上一轮判死的「P0-1a 设备没有 trap 历史缓冲」是错的 —— 我探错了层级。**
  `display snmp-agent trap log`/`buffer`/`history` 三条全 `Unrecognized`，
  而 `display snmp-agent trap ?` 的帮助只有 `all`/`feature-name`；
  但真正的命令 **`display snmp-agent inform`** 与 **`notification-log`** 在**上一级**，
  我探的是 `trap` 那一级。**「试了几个名字都 Unrecognized」推不出「没有这个功能」。**
  **本轮的核心证据（per-host 发送计数）恰恰就来自我判为「没有」的那条命令。**
  **教训与 V7 §15.10.1.2 ⑥ 一致：用 `?` 确认是对的，错的是打 `?` 的位置。**

- **2026-10-16 14:20:31** **★ 修掉 `catch_device_inform.py` 里一个被惰性求值掩盖的错常量。**
  `PRIV_PROTO["3DES"]` 写的是 `USM_PRIV_CBC56_3DES`，
  而 **PySNMP 7.1.30 的常量是 `USM_PRIV_CBC168_3DES`**（`entity/config.py:36/94`），
  **不存在前者**。原脚本用 `getattr(config, PRIV_PROTO[name])` **只求值用到的那一个 key**，
  而 `.27` 用 AES-128，所以这个错一直没暴露；
  **本轮照抄时把整个映射写成字典字面量，触发了全部 key 求值，于是炸了。**
  → 本轮脚本改用惰性 lookup。**「照抄形似而改变了求值时机」是真实的坑。**

- **2026-10-16 14:20:31** **本轮自己踩的另外三个探针错**（属「先查探针」第 8~10 次）：
  ① `display interface brief` 用 `startswith("GigabitEthernet0/0/1")` 过滤，
  把 `/0/10`~`/0/19` 一并匹配 —— **过滤条件写松了不会报错，只会多给行**；
  ② `display mac-address | include 2b67cf2452` 返回空，四种格式试下来只有
  **横杠分段 `002b-67cf-2452`** 命中 —— **只试一种就会把「格式没对上」写成「终端不在表里」**；
  ③ `display mac-address interface <port>` 返回 0 个 MAC，但全表里明明有该 MAC ——
  **该命令的参数形式不对**，与「`fdb_port_private` 键名装的其实是 BRIDGE 兜底列」同型。

- **2026-10-16 14:20:31** **新增可复用脚本**到 `test/2026-10-17-p0-plan/`：
  `step0_readonly_checkup.py`（只读体检，含路由出接口硬前置）、
  `step0b_probe_fixes.py` / `step0c_local_scan.py`（修探针 + trap 特征全集）、
  `run_capture.py`（接收器 + pktmon 抓包 + 对照 GET 三合一，**流式落盘**以便握手协议随时读条数）、
  `check_state.py`（一步一验证）、`restore_baseline.py`（收尾，**sha256 判据**）、
  `apply_target_host.py`（唯一写配置的脚本，apply/undo 对称）、`read_pcapng.py`
  （**自带 pcapng 解析器** —— 本机无 tshark/dumpcap，且不引入新依赖）。

- **2026-10-16 14:20:31** **计划里新增「握手式交互协议」**：我提醒 → 用户操作 → 用户点确认 →
  我验证 → 我继续。三条硬性配套：**采集器跨等待窗口常驻**（人工响应可能几十分钟）、
  **时钟对齐以设备侧时间戳为锚**、**绝不合并「等待」与「验证」**。
  **每步都验物理层**的理由写进 `PLAN.md` §0.4：**插线没插紧的失败现象与「设备不发 trap」完全一样**，
  没有这道验证，一次没插好的实验会被写成「设备侧不产生事件」。

- **2026-10-16 14:20:31** **收尾：配置层面无残留。** `running config` sha256 从 `a6477584af635efd`
  回到基线 **`3963c5541a304e6a`**；target-host 已撤销读回为空；
  用户临时改的 `GE0/0/2` 的 `port default vlan 321` 已改回 `13`。
  **连带发现**：`display vlan 13` 报 `Error: The VLAN does not exist.` ——
  **基线那个 VLAN 在这台设备上本来就不存在**，不是任何一轮实验造成的。
  **恢复时照原样写回 13，不要「顺手改成存在的 VLAN」**：把修复混进收尾，
  真出问题时没人分得清是本来就错还是刚改的。

- **2026-10-16 14:20:31** **阶段 B 没有执行**，理由已记：阶段 A 结束后四层证据已把归因钉死，
  且阶段 B 的预期在第 0 步就已被削掉（两个口都是 `access`，唯一差别是 VLAN，
  而 VLAN 不影响链路事件是否生成）。**在归因已确定的前提下继续插拔不产生新信息。**

### P0 计划落盘 + 两处 NOTES 订正（含一条撤销）

- **2026-10-16 11:52:07** **新增 `test/2026-10-17-p0-plan/`（`PLAN.md` + `NOTES.md`）：P0 / P1 / P2 数据收集计划。**
  **本轮只产出计划，未执行任何真机动作。** 分级沿用 `2026-10-16-p0-raw-varbinds`：
  **P0 = 真机必采（窗口一关永久丢失）／ P1 = 离线补齐 ／ P2 = 永久接受**。
  **为什么排这一轮**：10-16 那轮之后盘点「已落盘数据够不够离线开发」，结论是读侧够，
  **真机 Trap 是唯一空白**且阻塞 §21.6 apply 的 1~5 条。
  **本轮不改变任何设计决策，故不触发 AGENTS.md「方案计划前先查开源参照」的前置步骤。**

- **2026-10-16 11:52:07** **★ 计划里新增「握手式交互协议」：我提醒 → 你操作 → 你点确认 → 我验证 → 我继续。**
  **为什么需要**：物理插拔由人在现场操作，响应可能是几分钟到几十分钟，
  任何「开始→等→停止」的写法都会漏收事件（10-16 实测里 `shutdown` 后等 6 秒已经不够用）。
  三条硬性配套：
  ① **采集器跨等待窗口常驻**，直到第3 步撤销完成才停；
  ② **时钟对齐以设备侧时间戳为锚**（接收侧落盘时刻 / 确认时刻 / 设备日志时间戳三锚点，
  设备侧同时覆盖接收与生成两端，不受两侧时钟偏差影响）；
  ③ **绝不合并「等待」与「验证」**——没收到确认就不往下走。

- **2026-10-16 11:52:07** **★ 每步操作都带物理层验证点，理由是防「假阴性被写成设备缺陷」。**
  插线后必须先 `display interface brief` 确认 PHY 变 `up`，拔线确认变 `down`，
  阶段 B 插回后确认 `00:2b:67:cf:24:52` 重新出现在 `display mac-address`。
  **插线没插紧 / 接触不良是最常见的失败原因，而它的现象是「收不到任何 trap」——
  与「设备不发 trap」完全一样。** 没有这道验证，一次没插好的实验会被写成「设备侧不产生事件」。
  **这是本仓库第 8 次同款「先查探针」**：操作侧的问题被写成设备的缺陷。

- **2026-10-16 11:52:07** **★ 新增硬前置：插任何一根线之前必须查 `.27` 到 NetPulse 接收地址的路由出接口。**
  10-16 记录「走默认路由 `0.0.0.0/0 → 192.127.241.254`」，
  **但没记录这条默认路由的出接口**。若它绑在 `GE0/0/1` 上，拔线会切断**接收链路本身**，
  零包**会被误判成「设备不发 trap」**，等于把 10-16 的结论再错一遍。
  **不通过则整个实验改在 `GE0/0/2~6` 做，`GE0/0/1` 一根线都不碰。**

- **2026-10-16 11:52:07** **插拔实验改成两阶段对照：`GE0/0/1` 丰富样本 + `GE0/0/2` 干净对照。**
  `GE0/0/1` 是用户的测试设备、可插拔断网重连，**链路已建立所以拔线即 linkDown**，
  且挂着 `00:2b:67:cf:24:52` / VLAN 321，**一次插拔能同时触发链路 + MAC 学习 + 重连后的 ARP/接入事件**；
  `GE0/0/2` 无下挂设备，只有链路事件。
  **哪条 trap 只出现在 `GE0/0/1`，就能判定它来自 MAC 学习而不是链路本身**——所以是对照设计，不是重复劳动。
  **阶段 A（干净对照）先做是 fail-fast**：它只涉及链路事件，是所有可能里最简单的；
  若连它都收不到，阶段 B 就没有做的意义，应立刻停下按四格表归因而不是继续加变量。
  **⚠ 明确禁碰 `GE0/0/7~46`**：那些口是 `*down`（admin down），
  **admin down 口插拔不产生链路事件**（10-16 已实测），插了白插。

- **2026-10-16 11:52:07** **订正：LLDP loc 表不是全网 0 行，822（V100R006C05）实际有 9 行。**
  盘上事实：`raw/index-20261016-090617.json` 与 `raw/20261016-090617-822.json` 里
  `lldp_loc_3` / `lldp_loc_4` 各 9 行，`completed=true` / `stop_reason=end_of_column` /
  `crossed_mid_walk=0`，`lldpLocPortDesc` 含业务描述 `to_241.73|10-1#2F_SBJ@GE11`。
  **错在**：`2026-10-16-p0-raw-varbinds/NOTES.md` §3.3 的解释（`.27` 读视图只纳入
  `lldpRemEntry`、LLDP 根 `1.0.8802` 不在 `internet` 之下）**只对 `.27` 那台成立**，
  V100R006C05 上没有这个读视图限制；**把单台设备的配置形态推广成全网形态**，
  是「先查探针」的第 8 次变种——探针读了 15 台，结论写成「这张表 0 行」，第 16 台没被算进去。
  **影响**：离线写**本地端口解码不是「缺数据」**，1 台 9 行够写解码与测试；
  **不够**写「本机 loc ↔ 远端 `lldpRemPortId` 对齐」，列入 P1-6。
  连带订正 `2026-10-15-oid-closure/lldp_columns_crosscheck.md`
  「`lldpLocPortTable` 读不到」→ 限定为**本批多数设备**。

- **2026-10-16 11:52:07** **⚠ 撤销一条同源错误判断：「`lldpRemTimeMark` 16 台全 0 行是数据缺口」。**
  该判断是本轮盘点时先下结论、没先查 V7 造成的。**V7 §12 早已写明**
  `lldpRemTimeMark` / `lldpRemLocalPortNum` / `lldpRemIndex`
  在 IEEE 802.1AB-2005 原文里标 **`not-accessible`，是索引不是数据列**，
  且明写「**与真机 `rows=0` 吻合**」→ **真机 0 行是符合预期的正确行为**，
  不是缺口，也不可能被用来判「表在不在」。
  **教训**：`not-accessible`（索引列）、「设备不实装」、「读视图挡掉」
  **三者现象都是 `rows=0`，必须分开记**；
  而 `lldpLocPortId`（`…3.7.1.3`）是**有行的数据列**，
  **不能拿 rem 表的 `rows=0` 去推 loc 表的 `rows=0`**——上一条订正的错因正是这么错的。

- **2026-10-16 11:52:07** **V7 不改**：本次两处订正都是 `test/` 内部结论与盘上数据不符，
  而 **V7 对这两件事本来就是对的**（§12 已定性 `not-accessible` 且与 `rows=0` 吻合；
  V7 从未断言「`lldpLocPortTable` 全网读不到」）。**漏的是 `test/` 的表述，不是规格。**
  按 AGENTS.md「结论必须回写 V7」的纪律，此处记录**经复核不需要回写**的理由，
  避免后人误以为漏了。

### C2 第一步之四：阻断判定层落地（`enforce_plan.py`），停在投递决策为止

- **2026-10-16 11:34:19** **新增 `backend/netpulse/enforce_plan.py`：护栏 -> 策略 -> 固件降级 -> 投递决策**
  判定顺序**不可调换**，护栏排第一（白名单式，V5-P0-4）：`role != 'user'` 的五种角色
  一律永不阻断。**为什么护栏必须先于策略**：护栏是「允许什么」的清单，不是「禁止什么」的；
  先查策略的话，一个 `isolate_vlan` 的 global 策略会在角色检查之前就把 `uplink` 排进队列——
  **策略是配置，角色是现场事实，现场事实优先**。
  九个出口：`skipped_protected` / `skipped_cascade` / `skipped_flap` / `no_policy` /
  `action_alert` / `already_blocked` / `block_drift` / `firmware_not_confirmed` / `queued`。
  **门禁：单测 270 → 299 项，全绿**（新增 `test_enforce_plan.py` 29 项，纯离线、不连设备不碰库）。

- **2026-10-16 11:34:19** **本模块刻意停在「投递决策」，三件不做的事写进文件头**
  ① **不写 `block_records`**——V7 §5.6 第 3 条要求「设备确认成功后才插入」，
  而一期不投递（AGENTS.md），没有确认就没有 `result`。
  ② **不写 `port_config_snapshots`**——§5.6 第 1 条明说快照字段的真相是**设备侧的
  `display current-configuration interface`**；拿库里的 `switch_ports` 副本冒充，
  会把端口恢复到一个**过期但看起来合法**的配置上。**不快照是「解除不了」，
  冒充是「解除成另一个错配置」，后者更糟。**
  ③ **不发任何命令**——下发与回显解析见 §5.6 第 2 条。
  另：`port_config_snapshots` / `block_policies` / `block_records` **三张表都还没有 ORM 模型**
  （`sql/dm8/001_schema.sql` 有建表语句）。**没有模型就写不了，也就不该提前建**——
  本轮没有消费方，建了就是空转代码。

- **2026-10-16 11:34:19** **`checks.py` 新增 `ISOLATE_VLAN_CONFIRMED_FIRMWARES`（初始为空）**
  按 V7 §5.6 第 2 条落在 `checks.py`、**不建表**。空清单的语义就是「全网降级 `shutdown`」，
  **是有意的保守默认，不是待补的缺陷**。
  键是 `switches.firmware_version` 而**不是型号**（§4.3.1 已证同型号不同固件行为不同）。
  匹配**精确、不做前缀通配**——通配会把一份实测结论扩到没测过的固件上。
  2026-10-14 实测那台（V200R022C00SPC500）**不在清单里**：`isolate-port vlan` /
  `port isolate vlan` / `isolate-port enable` 三条全部 `Error: Wrong parameter`，
  唯一被接受的是 `port-isolate enable`（二层隔离组、不涉及 VLAN，语义不同）。
  降级时 `requested_action` 与 `action_taken` **分两列写**，`detail` 里带
  `requested=isolate_vlan executed=shutdown reason=firmware_not_confirmed firmware=...`
  ——**禁止静默替换**：`isolate_vlan` 保留二层可达性而 `shutdown` 是断链路。

- **2026-10-16 11:34:19** **查出并修掉两个真缺陷（都在护栏这一侧，错法都是「静默放过」）**
  ① **端口行缺失时曾沿用事件里的 `role`**——写成「查不到就照抄事件」的话，事件一旦由别的路径
  生成或被调用方填成 `user`，**整个未登记端口表会凭空获得阻断资格且不报错**。
  现在 `port is None` 时 `role` **一律 `unknown`**，不看事件。
  ② **`block_effect` 缺项时曾按「无阻断效果」处理**——采集侧暂时读不到端口运行态就会
  报 `block_drift`，于是每轮一条漂移告警，**噪声把信号淹掉**（真漂移已被同样的告警覆盖）。
  现在缺项按「仍在阻断」处理。反过来（缺省当没阻断）会在每轮**重复下发同一条写命令**，更糟。
  另加一条防御：`ports` 传成嵌套字典 `switch_id -> {ifindex: PortState}` 时**当场 ValueError**——
  静默落空的后果是每个端口都变成「查不到」→ 按 `unknown` **全部放过，护栏整体失效**。

- **2026-10-16 11:34:19** **`settle` 的 `unauthorized` 事件补上端口信息（此前判定层看不到端口）**
  事件以前只有 `mac`，于是 `enforce` 这条链**从来没被真正执行过**——
  「uplink 上的未授权 MAC 只写告警」这条语义没有承载者。
  现在带上 `switch_id` / `port_ifindex` / `port_name` / `port_role`；
  带不了位置时给 `reason` 且**两种情形分开记**：
  `uplink_only`（sightings 全在 uplink 上）与 `multi_port_same_switch`
  （同一台交换机上多个非 uplink 端口同时出现）——**两者都不可阻断，但指向完全不同的现场问题**。
  `enqueue_enforce` 仍恒为 false：投递与否是判定层的结论，不是结算层的。

- **2026-10-16 11:34:19** **写判据时踩到的四个坑（都不是实现错，是判据没验到东西）**
  ① **改模块常量来测「精确匹配」根本没用**——本模块是 `from ... import`，
  名字在导入时就绑定，断言恒成立，等于什么都没验。改成给 `firmware_supports_isolate`
  加 `confirmed=` 注入口，并另立一条判据证明**不传时仍读模块常量**（注入口不绕开保守默认）。
  ② **`no_policy` 那个出口压根没被造出来**——传的是 global 策略，它匹配所有端口。
  改用**另一台交换机**来造，并断言 `counts()` 恰好是 `skip 3 / alert 1 / drift 1`，
  出口少一个就判红。
  ③ 第一版「alert 与 skip 都没有 action_taken」只造了两个出口，其中一个**其实会入队**——
  红灯看着对、其实没验到目标。
  ④ 判据里直接断言「模块没有落库入口」用 `dir()` 扫 `session/store/persist/commit` 字样，
  比白盒断言「它没调某个函数」稳（改个函数名就失真的那种白盒不要写）。

### C2 第一步之三：结算落库落地（`collect_store.py`，真机达梦往返判据）

- **2026-10-16 11:23:54** **新增 `backend/netpulse/collect_store.py`：把结算结果写进达梦**
  明确**三层分工**：编排（`collect_round` 管时间顺序）、判定（`settlement`）、
  落库（本模块）。**本模块不重算任何一条规则**——每出现一次「这里再判一次」，
  两处就会走散，而走散之后现象是「界面上的 MAC 数与是否标记级联对不上」这类**不报错**的矛盾。
  所以 MAC 计数抽成 `settlement.port_mac_counts`（`recompute_cascade` 也改用它，
  **计数只有一份实现**），级联直接取 `outcome.settled.cascade`。
  落库遵守五条不可回退约束：`miss_rounds` 只在成功轮更新；`last_collect_time` 只按 `success` 刷新；
  `suspect_cascade` 每轮重算且**小于等于阈值必须清除**；**端口配置列一律不回写**；
  白名单判定以**联查**为准（`device_ledger.is_authorized` 只是缓存，读的时候不许当判据）。
  **门禁：单测 258 → 270 项，全绿**（新增 `CollectPersistDmTests` 12 项，走**真机达梦**）。

- **2026-10-16 11:23:54** **修掉一个会静默失效的缺陷：端口自己的阈值被丢掉了**
  `load_inputs` 建 `PortState` 时**没带 `mac_count_threshold`**，于是 `PortState` 退回默认 5。
  后果：§5.4 第 1 条「端口 `mac_count_threshold` 优先于全局默认」形同虚设——
  「办公区用户口设为 3」这种配置**不报错、只是不生效**。
  修法：`PortView` 多带一列阈值，`load_inputs` 照传；判据用 `threshold=2` 的端口守住。

- **2026-10-16 11:23:54** **落库侧把「不做的事」显式写出来，避免被当成漏做**
  **不创建 `switch_ports` 行**（那是接口表轮询的职责）→ 端口轮询落地前每条 sighting 的 role 都是
  `unknown` → **永不阻断**。这正是 §5.2 护栏要的效果，**不许为了「让阻断能跑」偷偷建端口行**。
  不写 `device_ledger` 的 ip/hostname/vendor_oui/department/owner（IP 通道与人工维护，
  采集轮询覆盖它们会互相覆盖）；不投递 `enforce`（晚于结算）；不写 `audit_logs`
  （审计是人工动作的追溯，采集结果留 `detection_events` + `device_ledger` + `last_collect_time` 三处）；
  **不做端口/交换机级白名单绑定**（§5.3 的 `binding_violation` 未落地）——
  `effective_authorized_macs` 只认 `bind_type='global'`，并把非 global 的条数
  以 `bound_skipped` **原样报出来**，好让「加了 5 条绑定白名单却一条都没生效」这件事可见。

- **2026-10-16 11:23:54** **两条落库口径定案**
  ① **端口没登记过的那条 MAC 不丢弃**，记 `role='unknown'`、`port_name=None` 并计数。
  丢弃的后果是那条 MAC 从表里消失、§4.5 会当成终端离线；而 `unknown` 本就永不阻断，保留无阻断风险。
  ② **`mac_flap` 的 MAC 不给归属**：落库**不许**拿 sightings 里的某一处去补 `current_switch_id`——
  那等于把抖动写成了「确定在 X 端口」，而下一轮它可能就不在了。
  白名单有效性判定**放在库里**（`status='active'` 且 `valid_to IS NULL OR valid_to > :now`），
  **不在 Python 里比字符串**；`valid_to` 用 `is_(None)`（生成 `IS NULL`），
  而布尔仍写 `== True`（达梦 `DMBoolean` 的坑，AGENTS.md 记着）。

- **2026-10-16 11:23:54** **写这组判据时踩的三个坑（都不是实现错，是判据错）**
  ① **按全库条数断言，被共享开发库里的 78 台真实华为设备打红**——
  `assertEqual(len(targets), 1)` 报「停用或非华为的设备进了采集分母」，
  **报错与病因完全无关**，真正的口径问题会被它盖住。
  改成只断言本测试建的设备，并把「共享开发库」这件事写进注释（同 `IP_RANGE` 那条注释的教训）。
  ② **`NOW - LATER` 两个 datetime 相减得到的是 `timedelta`**，不是「两天前」的时间戳，
  插库直接报 `[CODE:-70008] 数据转换失败`——**报错指向达梦，病因在测试里**。
  ③ **`settled is None` 没法靠 `run_round` 造出来**：`run_round` 会把 `waiting` 里的全部标完，
  所以只能直接造一个没收齐的 `RoundOutcome`。第一版写成「手工 mark 一台成功」，
  结果 barrier 已经 ready、`settled` 非 None，判据整条落空。

### C2 第一步之二：一轮编排落地 + `dot1dTpFdbPort` 索引布局回写 V7

- **2026-10-16 11:15:12** **新增 `backend/netpulse/collect_round.py`：一轮采集的编排与时序，worker 的第一步**
  职责只有**一轮之内的时间顺序**：投递 → 逐台回调（**只写终态与 sightings**）→ 全部终态 → **结算一次**。
  **这一层不含数据库、不含 celery、不含网络**，所以能完全离线验。
  **并发与队列刻意不在这一层**——AGENTS.md 要求「采集 worker 共用一个 `collect` 队列，
  禁止按 IP 哈希到固定队列」，那是 celery task 的事；混进来就没法离线验了。
  `run_round` **不投递任何 enforce**，只交出结算结果与 `enqueue_enforce` 标志位——
  **自动阻断必须晚于本轮 MAC 结算**。
  **门禁：单测 236 → 258 项，全绿**（新增 `test_collect_round.py` 22 项）。

- **2026-10-16 11:15:12** **V7 §4.3.4.1 新增：`dot1dTpFdbPort` 的索引布局（实测，与 RFC 1493 不同）**
  这是 `mac_source = 'snmp'` 的实现前提，原文**只说了「索引里没有 VLAN」，从没说 MAC 在哪**。
  三台真机逐值对拍：段数分布全是 `{6: 全部}`（406/820/405 = 342/266/332 行），
  且与私有表解出的 MAC **342/342、266/266、332/332 全对上** →
  **索引就是 MAC6，端口号在值里**；而 **RFC 1493（及 RFC 4188）说索引是
  `dot1dFdbPort`(1) + `dot1dFdbAddress`(6) 共 7 段，设备没这么做**。
  按 RFC 写的后果：把 6 段当 7 段解，**每一条都解不出来且不报错**——表看着「读到 N 行」、内容全空；
  **这比 §4.3.1 那四次更难发现，因为行数与 OID 都对得上，只有内容是空的**。
  同一节记了两条第①级（Q-BRIDGE）的约束：布局**未经实测**（该批固件恒 0 行），
  所以**只判有没有行**，**真命中而解不出时显式报错、不静默跳过**。

- **2026-10-16 11:15:12** **查出并修掉一个真缺陷：终态归类曾按「异常类名」查表**
  `run_round` 第一版是 `FAILURE_TO_TERMINAL.get(type(exc).__name__)`，
  而那张表的键是**失败原因**（`partial_walk` / `timeout` / …），
  **`snmp_source` 抛的 `CollectionFailed` 根本不叫这些名字** → 查不到、
  **全部落进 `failure`，超时被记成失败**。
  改法：新增 `terminal_of(exc)`，**只看异常自带的 `reason` 属性**，
  没有 `reason` 就归 `failure`，**不按类名猜**。
  按类名猜还有更坏的后果：改个类名（`TimeoutError` → `DeviceTimeout`）
  就静默改了终态归类，**没有任何测试会红**。
  判据 `test_terminal_classification_reads_reason_not_the_class_name`
  里就放了一个名叫 `Timeout` 的异常，断言它归 `failure`——把这条钉死。

- **2026-10-16 11:15:12** **一条真机事实写进判据：flap MAC 永远不会被判离线**
  用 `rounds_sequence_observed.json`（真机派生，5 台 × 2–3 个时间点）跑两轮后发现：
  31 条真机观察到的「离开」里，**只有 2 条在上一轮有归属**，其余 29 条**同时出现在 2~4 台交换机上**
  （含共享端口 29 这类），`settle` 对这类 MAC 写 `mac_flap` 后**直接 `continue`、不给 `current_switch_id`**，
  于是本轮它不在任何表里时，推进循环的 `row.current_switch_id not in success_ids` 成立 → **跳过**。
  结论：**没有归属就没有离线判定；`mac_flap` MAC 永远不会变成 `offline`**，
  离线判定与抖动告警是**两条独立出口**。
  **这条在真机数据里占绝对多数（29/31）**，当成边角情况会让判据在生产上大面积落空。

- **2026-10-16 11:15:12** **两份夹具的分工写进用例注释，别互换**
  `rounds_sequence_observed.json`（真机派生，`caveat` 明写「间隔 3.5–9.5 分钟，
  **不能用来标定 `MAC_AGING_SEC`**」）只用来验「**演进对得上真机**」；
  `rounds_sequence.json`（synthetic 8 轮，`caveat` 明写「**轮的进出是造出来的**」）
  只用来验**阈值与累计**。**拿 observed 那份验阈值会在第 3.5 分钟就错。**
  另外「推进 `miss_rounds`」实际需要**三个条件同时成立**：真机观察到离开 **且**
  上一轮**有归属** **且** 本轮**全网都看不到**（离开 A 但出现在 B 上属移动，不推进）。
  三个条件少一个，判据就会拿到偏大的集合——这条是写测试时才发现的，
  `test_the_second_observed_snapshot_advances_exactly_the_placed_removed_macs` 的注释里记着。

- **2026-10-16 11:15:12** **这次写判据自己踩的四个坑（都是「判据算错而不是实现错」）**
  ① **期望的推进集合算错**：只按「真机离开」取集合，实际有 29/31 是 flap 无归属的，
  断言当场判红——**差一步就把夹具的性质写成实现的缺陷**。
  ② **三段快照那台（2612）根本没有可验「连着两轮消失」的样本**（MAC 全被 flap 吞掉），
  原本想写的那条累计判据**落空**；累计改用 synthetic 8 轮才成立。
  ③ **`_play` 只在失败分支更新台账** → 成功轮的台账永远是空的，`miss_rounds` 从 0 起步，
  累计判据全落空，而**失败轮反倒「看起来对」**。
  ④ **`whitelisted={row["mac"] ...}` 把 `Sighting` 当 dict 取**（`TypeError`）；
  同类错误还有一次**台账没一轮轮往下传** → 每轮都从「0 次缺席」重新开始，`miss_rounds` 永远停在 1。
  **③④ 是同一种病：测试夹具自己没把状态传对，于是判据测的是夹具不是实现。**

### C2 第一步：`MacSource.walk` 落地（离线，实现在 `backend/netpulse/snmp_source.py`）

- **2026-10-16 11:05:00** **`snmp_source.py` 从 20 行空壳变成可用的采集口；`collect_shell.tick` 拆成三态**
  `MacSource.walk(switch_id, *, credentials, mac_source, method, walk_fn)` 按 §4.3 的四级阶梯取数，
  逐级「**要求有行**」，0 行不算命中。返回 `WalkResult`（`rows` / `tier` / `column` /
  `skipped_rows` / `skipped_illegal_mac` / `seconds`）。
  **walk 用注入**：测试传假的 `walk_fn`（与 `walk_column` 同签名），**不在测试里伪造 pysnmp 模块**——
  那会让「模块形态对不对」在两层假象里失真。
  `collect_shell.tick` **不再自己调 walk**：原来靠捕 `CollectionNotReady` 表达「一期不采集」，
  那是把「实现是否可用」与「开关是否打开」混成一件；现在三态
  `snmp_collect_disabled`（默认）/ `worker_not_wired` /（将来）`dispatched`。
  **`SNMP_COLLECT_ENABLED` 默认关的理由也改了**：不是「代码还没写」，而是「worker 没接上」。
  **门禁：单测 216 → 236 项，全绿**（新增 `test_mac_source.py` 20 项）。

- **2026-10-16 11:05:00** **定下一条实测事实：`dot1dTpFdbPort` 的索引是纯 MAC6（6 段），与 RFC 1493 不同**
  2026-10-16 在 **406 / 820 / 405 三台上逐值对拍**：段数分布都是 `{6: 全部}`（342 / 266 / 332 行，零例外），
  且索引解出的 MAC 与**私有表**解出的 MAC **342/342、266/266、332/332 全对上**。
  **RFC 1493 说索引 = `dot1dFdbPort`(1) + `dot1dFdbAddress`(6)，共 7 段——设备没这么做。**
  按 RFC 写会让**每一条都解不出来且不报错**（表看着「读到了」、内容全空）。
  它的值是**桥端口号**，须经 `dot1dBasePortIfIndex` 映射成 ifIndex；
  而私有表的 `hwDynFdbPort` **值本来就是 ifIndex、不需要映射**——
  这就是 `mac_source` 要分 `snmp` 与 `snmp_l2mam` 的原因。
  ⚠ **Q-BRIDGE 那一列的索引布局无法验证**（这批固件恒 0 行，A1 已定性为「表在但空」），
  所以第①级**只判有没有行**；**真命中而解不出时显式报错，不静默跳过**——
  静默跳过会让人以为「表是空的」，而真机一旦有行就是「明明有 MAC 却一条都读不出来」。

- **2026-10-16 11:05:00** **六条失败模式写成判据（每条都因为会「静默丢数据」）**
  ① **残表当失败，且不退到下一级**——`partial_walk.json` 的三种成因逐个验；
  退下去会把「设备少报了 N 条」变成「换条路又读到了 N 条」，**掩盖真问题**。
  ② **映射列查不到也是失败**，不是跳过——跳过的后果是那部分 MAC 从表里消失，
  §4.5 会当成终端离线再推进 `miss_rounds`，**凭空造出一批「离线」**。
  ③ **非法 MAC 跳过（E1）**——`illegal_mac.json` 的 8 条全跳过，**其余行照常进账**；
  一条坏索引不许把整台记成失败（那会让指向它的所有台账行推进 `miss_rounds`）。
  ④ **阶梯全落空是失败，不是「成功空表」**——空表语义会把在线终端打成离线。
  ⑤ **`cli` / `unknown` 是 `CollectionNotReady` 而非采集失败**——「还没定路」与「采失败了」混起来，
  worker 会把「没探测」记成「采集失败」。
  ⑥ **`snmp_l2mam` 不读映射列**（有断言）——§2.5 容量口径的由来，而
  `measure_fleet_t_snmp.py` 恰恰多读了那一列，那批样本因此偏保守。

- **2026-10-16 11:05:00** **CLI 回退守卫的措辞按实测更正（原措辞两处都不准）**
  原写「V200/V600 夹具未通过」。实际：**V200 的模板已过门槛**（10 种固件 10/10），
  **V600 的原始样本也拿到了**（206 行、两侧一致率 100%）——
  未通过的只是「锁定版 ntc-templates 解析不了它」，即 **C1 那道决策题**（自写解析 vs vendor 一份），
  **不是待跑的测试**。真正挡住它的是 §4.3 那条「该固件样本未通过前不得进入 CLI 回退」。

- **2026-10-16 11:05:00** **这次写代码自己踩的五个坑（都是「先查探针」的形状）**
  ① **核标准表索引布局时把 6 段当成 7 段**，于是 `len(seg) != 7` 把 342 行全过滤掉、
  两种假设都报 `0/342`——**差一步就把「探针的错」写成「设备的性质」**。
  ② **测试替身里手写的 rows 漏了 OID 前缀**，被测代码按 `startswith(base + ".")` 判否、
  每行都记成 skipped，**表现是「读到表了但一行没有」且不报错**。
  ③ **在同步函数里 `await` 协程**——`_bridge_map` 原本是同步的却要等异步的 `walk_fn`；
  修法是把取数挪进异步段、**让解码保持纯函数**（否则没法单测）。
  ④ **手抄真机样本抄错了配对**（把 820 的尾段配成 406 的 MAC），测试当场判红——
  与 `build_fixtures.py` 给 getbulk 夹具加的「期望值从构造现算对拍」同型，
  已改成**从 raw 现场生成 12 条样本对**，不再手抄。
  ⑤ **`snmp_source` 与 `mac_probe` 顶层互相 import**（后者要 `CollectionNotReady`）→
  `ImportError: partially initialized module`。解码器的 import 已延迟到函数内，
  与既有的 `probe()` 同款。

### 把两件悬着的事一次定掉：INFORM 选型理由重排 + 查出 engineID 的 OID 错误（本轮第二批）

- **2026-10-16 10:20:00** **★ 查出本仓库第 6 次同款 OID 错误，而且这次有实际危害（用户确认「按你推荐的做」时的连带发现）**
  `sql/dm8/007_snmp_engine_id.sql` 与 V7 §7.6.9.7 / §七 都写「engineID 是 `snmpEngineID.0`
  （**`1.3.6.1.2.1.1.5.0`**）」。实测双证：
  | OID | `.27`（V200R022C00SPC500）实测 |
  |---|---|
  | `1.3.6.1.2.1.1.5.0` | 返回 **`test`** ——**这是 `sysName`，不是 engineID**（`resolve_oids.py` 解析 `vendor/mibs` 原文核出 `sysName` = `1.3.6.1.2.1.1.5`） |
  | `1.3.6.1.6.3.10.2.1.1.1.0`（`snmpEngineID.0` 真身，由锁定版 PySNMP 的 `__SNMP-FRAMEWORK-MIB` 核出） | **`No Such Instance currently exists at this OID`** ——**华为 VRP 不实现这个对象** |
  **危害**：原注释让人「采集时顺带 GET 一次 `1.3.6.1.2.1.1.5.0` 更新」，
  **照做会把 sysName 写进 `switches.snmp_engine_id` 列，且不报错**——
  这是**数据污染，不是取不到**，比「读不到」危险得多。
  **已改**：`007` 注释两处（OID + 取数方式）、V7 §七 那行、§7.6.9.7 两行（**并加更正框与实测表**）。
  **§七 表里 `sysName` 行的用法本身是对的，未动**（它说的是「登记时回填 `switches.name`」）。
  **取值路径改为**：engineID **只能走 SSH 读 `display snmp-agent local-engineid`**
  （或 `display snmp-agent usm-user` 的 `Engine ID` 行），**不做成周期采集的一部分**；
  `007`「只加列、不许写回填」的纪律不变。
  **新增 `backend/tests/test_engine_id_oid.py`（5 项）把这条钉住**——
  文档里的更正会被后来人「按印象」写回去，前 5 次同款错误都是这么来的。
  ⚠ 守卫首跑时把我**自己在更正框里引述原句**的那行也判红了，说明判据能生效；
  据此把规则从「行里出现该 OID 就拦」放宽成「主张才拦，引述与更正放行」（`ALLOWED_MARKS`）。
  ⚠ 同一次修 `007` 注释时还撞上**既有守卫** `test_dm.py:1795`（见下条）。

- **2026-10-16 10:20:00** **★ §21.6.2 选型理由重排：核心理由从「省 engineID」改成「有应答」**
  初版（2026-10-14）的三条理由里**前两条作废**——「一条 usmUser 收全网」与它的推论
  「设备重建不用重配」，都建立在「INFORM 的权威引擎在接收方、接收端不传 engineID」之上，
  而那条依据只是**本地回环**（回环收发两端由同一个 PySNMP 栈建，engineID 怎么配都对得上）；
  `.27` 的 `u1` **绑定 engineID 且等于它自己的 local-engineid**，**真机上该前提存疑**。
  **保留的是与 engineID 无关的那一条**：INFORM 属 `CONFIRMED_CLASS_PDUs`、**要求应答**，
  **丢包可发现**——TRAP 是 fire-and-forget，**发出去就没了**。这才是选型的真正理由。
  **同时定案：不再等真机验证，接收端按「两种都能收」双注册**（本地 engineID 一条 +
  每台设备自己的 engineID 一条）。理由是**正确性与优化要分开**——
  真机验证剩下的价值只有「能不能省掉那 77 条」，**那是优化不是正确性**，
  不值得为它把正确性押在未验证的设备行为上。**代价已认**：凭据成本回到 TRAP 路线的同一量级。
  技术可行性**已证实**（读锁定版 7.1.30 源码 + 实测，不是推断）：
  `usmUserEntry` 索引是 `getInstIdFromIndices(securityEngineId, securityName)`（**含 engineID**，
  同名 + 不同 engineID 实测落在两行 `(15,128,0,79,…)` vs `(11,128,0,221,…)`）；
  `add_v3_user` 的 `destroy` 只针对本条 `tblIdx1`；两份本地化密钥必然不同
  （`localize_key(masterKey, securityEngineId)` 依赖 engineID）。
  **新增 `backend/tests/test_trap_usm.py`（3 项）钉住「两条都要注册」与「两份密钥不同」**——
  **只注册一条不报任何异常，只是那台设备静默收不到**，是最容易犯的退化。
  `switches.snmp_engine_id` 与 `007` **从「只服务 TRAP」改为「两条路线都要用」**。

- **2026-10-16 10:20:00** **§15.10.1.3 从「待验的设计前提」降级为「已由双注册吸收的实现细节」**
  保留纪律：**实测事实本身仍未判定，不得写成已推翻，也不得写成已验证**。
  但它**不再阻塞设计**——三条定案：① `snmp_engine_id` 两条路线都要用；
  ② 回填走 SSH 而非 SNMP GET（见上一条的 OID 更正）；③ **省掉那 77 条不再是设计目标**。
  **留一句提醒写进 V7**：将来若证明「一条收全网」成立，**双注册也不要退回去**——
  它只多算几条本地化密钥、**不引入新的失败模式**；反过来从双注册退回单注册则是**赌设备行为**，
  输了是**全网静默收不到**。

- **2026-10-16 10:20:00** **一次既有效又恼人的守卫命中**
  改 `007` 注释时把「不许加回填 `UPDATE`」这条纪律**原文抄了进去**，
  当场被 `test_dm.py:1795` 判红——那条守卫断言 `007` 里不含该关键字
  （纪律：只加列，回填要逐台连设备）。**守卫是对的**：已把注释改成中文表述，
  并在注释里记下这次命中（含「第一次改这段注释时被守卫判红」这句留痕）。

- **2026-10-16 10:20:00** **门禁**：`backend/tests` 由 **208 项增至 216 项，全绿**。

### 离线开发前的数据补采（P0 真机原始 varbind + P1 夹具化 + P2 永久接受）

- **2026-10-16 09:36:00** **P0：LLDP / ARP / 接口表 / VLAN 的原始 varbind 无损落盘（15 台 / 16 份 / 2.9 MB，纯只读）**
  `test/2026-10-16-p0-raw-varbinds/`（`collect_raw_varbinds.py` + `NOTES.md` + `raw/`）。
  **为什么必须重采而不是用已有 raw**：已有 raw 的值是 `str(value)`，**对 `OctetString` 有损**——
  那些 `<Çª` / `Ä¸´Tgp` **不是设备乱码，是客户端 `str()` 的结果**（AGENTS.md §17 记的那批 6 字节 ARP MAC 属此类，
  其本身不是缺陷）。
  采集前**先探连通性**（只发一次 GET/台）：77 台在库、抽测 6 台 5 台在线——**「窗口还开着」是要验的，不是假设的**。
  补上的四类空白：**接口表 6 列**（此前全网只有 id=111 一台 → 13 台 × 13~83 行，含 `NULL0`/`MEth0/0/1`/`Vlanif241`）、
  **ARP 4 列**（逐台齐备，2~513 行）、**LLDP 九列**（87 行，含**二进制 PortId** `002b67cf2452`，需按 subtype 解）、
  **VLAN 名**（**193 行有内容**，此前只有一台 4094 行全空）。覆盖 10 种固件与两棵私有子树。
  选点按 A6 拓扑出度排名（邻居多的优先）。**V7 未改**（不涉设计）。

- **2026-10-16 09:36:00** **采集中途查出的三处 OID / 标签错（全部是「先查探针」那一侧，不是设备缺陷）**
  ① **ARP 三列 OID 整体错位一格**：`RFC1213-MIB` 原文的 `ipNetToMediaEntry` 子列是
  `IfIndex(1)/PhysAddress(2)/NetAddress(3)/Type(4)`。**顺带订正一处历史标签错**——
  `test/2026-10-12-device-verify/snmp_raw_trimmed.json` 与 `collect_snmp.py` 把 `…4.22.1.3`
  标成 `ipNetToMediaIfIndex`，**按原文那是 NetAddress（4 字节 IP）**；真 IfIndex 是 `…4.22.1.1`（整数）。
  实测印证：`.1.2` 值 6 字节、`.1.3` 值 4 字节 `IpAddress`、`.1.1` 值整数。**这是本仓库第四次同款「标签错」。**
  ② **Q-BRIDGE 两列的名字在原文里不是那两个名字**：PVID 列真名 **`dot1qPvid`**（原文里**没有 `dot1qTpPvid`**，
  解析器对它返回 `None`）、出端口列真名 **`dot1qVlanCurrentEgressPorts`（复数）**。
  **两处 OID 值都是对的，错的是名字——与 ① 方向相反，所以分开记：「OID 值错」与「标签错」不是一回事。**
  ③ **`lldpLocPort*` 0 行 ≠ 设备没这张表**：`.27` 读视图只单独加了 `lldpRemEntry`（掩码 FFC0），
  而 LLDP 根 `1.0.8802` 不在 `internet`(1.3.6.1) 之下。**与 2011 子树那次正好相反**（那次是 agent 没实装）。
  另：`.27` 的 `dot1qVlanStaticName` 只有 4 行且**有内容**（`VLAN 0001/0177/0241/0321`），
  而 id=111 是 4094 行全空——**「4094 行全空」是那台设备的属性，不是普遍形态**。

- **2026-10-16 09:36:00** **`walk_column` 新增三个默认不生效的出口（`row_sink` / `transport` / `cmd_fns`）与 `report["cursors"]`**
  ① `row_sink=None`：每命中一行交出**未 `str()`** 的 pyasn1 原对象。**为什么必须加**：`rows` 的 `str()`
  对 `OctetString` 有损，证据一落盘就永久丢字节——补采时才发现历史 raw 无法还原。
  ② `transport=None, cmd_fns=None`：注入点，供离线夹具驱动。**踩过的坑**：`bulk_cmd` 是**函数体内 import**，
  替换模块属性对局部名**无效**（实测），所以只能显式注入。
  ③ `report["cursors"]`：每次发包用的游标。**它不是给测试看的**——游标是「读少了行」的唯一现场证据，
  而行数变少与「设备真的少报了 N 条」在返回值上长得一样；正常每个游标都该落在目标列内。
  三项默认 `None` 时**行为与从前完全一致**，产品路径（周期采集/主动探测）不受影响。**门禁：单测 193 → 208 全绿。**

- **2026-10-16 09:36:00** **P1-6：`perf_per_device.json` 夹具口径过期，已改为两套并列（这批里最要紧的一条）**
  原夹具只收 **A4 旧口径**（`snmp_timeout=4/retries=1`，`Load(P=60)=17.962`，且自带 `bias_warning` 说自己是「下界」），
  而 2026-10-16 上午已拍板**定案依据是 A4′ 的 `19.020` / `W_rec=28`**（`walk_column` 默认已改 8/1）。
  → **夹具在、内容过期**，比「没有夹具」更难发现（离线跑 A3 会拿到一份被自己标注为不可信的旧数据）。
  现 `a4_prime`（定案）与 `a4_original`（对照）并列，`collect.primary = "A4_prime"` 并加断言钉住。
  保留旧口径不是怀旧：**那两条向下偏差本身是证据**（零有效 1→0、满轮 53→64、作废 108→25、ΣT_p95 1077.7→1141.2）。

- **2026-10-16 09:36:00** **P1-7/8/9：新增三份夹具 + 一个回归测试文件**
  `rounds_sequence_observed.json`（`device_observed`）：5 台真机多轮，**进出不是造的**
  （2612 三轮 `+29/-4`、`+4/-0`；340 `+13/-22`；2804 `+3/-5`）。**caveat 写明不能用来标定 `MAC_AGING_SEC`**
  （快照间隔 3.5–9.5 分钟，老化与真实变动混在一起）。
  `port_map_columns.json`：两棵私有映射列 + BRIDGE 兜底两列 + **一份错标样本**（`…17.4.4.1.1` 是 `dot1dTpPort`，
  拿它测换算函数会「看起来通过」——**恒等映射对任何换算都是恒真的**）。
  `getbulk_boundary_synthetic.json` + `backend/tests/test_getbulk_boundary.py`（8 项）：
  把 AGENTS.md 里最高频的「GETBULK 混列」变成回归测试。
  **顺带查清 `crossed_mid_walk` 不是事件数**：`pending_cross` 一旦置位**不复位**，
  一次跨列之后**后面每个本列包各记一次**（夹具期望值是 5 不是 1）。它符合 AGENTS.md 那句定义，
  不是 bug，但**这个数字不能当「发生了几次」用**。
  **包级边界在盘上根本不存在**（历史 raw 存的是 walk 之后的聚合结果，包边界已丢），所以那四格**只能合成**：
  验代码走没走对分支，**不证明设备真会那样回包**。真机侧的事实是另一条且**那一条才是实测**——
  A4 与 A4′ 两轮全网 1540 次 walk 里 `crossed_mid_walk` **恒为 0**；两者**不可互相引用为「已验证」**。

- **2026-10-16 09:36:00** **生成器加了三处护栏（都因为「0 行 / 空改动不报错」而加）**
  ① 设备报 `rows>0` 而解码出 0 行 → **报错退出**（第一版就踩了：`values` 元素是 `[oid, value]` 列表不是字符串，
  且按键名而非 `oid_base` 取列，111 的 `fdb_port_private` 装的其实是 BRIDGE 兜底列、索引 7 段解不了）。
  ② getbulk 夹具的 `expect_rows` / `expect_crossed_mid` **从 `packets` 现算并对拍**，不再手写
  （手写的两版都错了：重复塞行、把「一次跨列」写成记 1 次）。
  ③ 掺入的相邻列**必须 OID 大于目标列**（GETBULK 按 OID 序返回）——
  `HUAWEI-L2MAM-MIB` 原文：`HwdbDynFdbEntry` 第 4 列是 `hwDynFdbPort`，相邻且更大的是第 5 列 `hwDynFdbAtmPort`；
  我第一版取了第 3 列（更小），被新增断言当场判出。

- **2026-10-16 09:36:00** **P0-5 真机 Trap：在 `.27` 上做了完全可撤销的一轮，并查出一条「命令视图」与一条「engineID」的坑**
  过程与结论见 `test/2026-10-16-p0-raw-varbinds/NOTES.md` 与 `test/2026-10-14-gap-list/NOTES.md` 第十节。
  ② **发送成功是配置侧的，不是行为侧的**：`sys-info version` 的 Trap 行确实随 target-host 联动
  `disable → enable → disable`，`display snmp-agent target-host` 读回 `Type=inform/Version=v3/Level=Privacy`，
  前后 running config sha256 **一致**（`3963c554…`，与 10-14 记录的基线也相同）。
  ① **踩坑（本仓库第 7 次同款：凭印象写命令形态）**：我第一版在 **user view** 里发
  `snmp-agent target-host …`，整条报 `Error: Unrecognized command found at '^' position.`；
  而 10-14 的 `step3_inform_write_probe.py:148` 有一句 `_send(conn, "system-view")` **才发那条命令**——
  **该命令只在 system-view 下被识别**；同理 `shutdown` 必须在**接口视图**下，写成 `shutdown <port>` 同样 Unrecognized。
  **两条错误形态可分辨**：`Error:` 后**有**冒号（`Error:Incomplete…`）= 缺参数，
  **无**冒号（`Error: Unrecognized…`）= 关键字在当前视图不被识别。改用 `send_config_set` 后全部通过。
  另两个坑：**`?` 探针把命令执行了**（`reset trap ?` 返回 `<cr>` 而未打印帮助——AGENTS.md 早有此条，
  幸而 `reset trap` 非配置命令、哈希未变）；**ifIndex ≠ 端口序号**（`GE0/0/1` 的 ifIndex 是 **7**、
  `GE0/0/48` 是 **54**，这正是产品用 `port_ifindex` + `port_name` 双字段的原因，脚本里也必须照做）。
  ③ **收到 0 条，按纪律逐个排除候选（第四次同型「先查探针」）**：
  `ping 192.127.32.20` 5/5 通、1ms → **不是路由**；`display snmp-agent target-host` 读回逐字段正确 →
  **配置没问题**；**抓包工具本身**用对照实验验过（同法抓 161 得 **107 KB** pcap，工具有效）；
  同法抓 **162 得 172 字节**（≈ 只有文件头）→ **设备一个包都没发**。
  根因两条：**① `IFNET` 里没有 linkUp/linkDown**——它的 15 个 trap 全是 CRC/流量阈值/端口名变更一类，
  接口链路事件实际在 **`RUMNG`**（`FMRuMngRuPortLinkDown/Up`，默认 on）；
  **② admin 层的 `shutdown` 不产生链路事件**——先用空口 `GE0/0/7`（物理本就 down）试 → 0 包，
  再用**物理 up 的** `GE0/0/1`（ifIndex=7，挂终端 `00:2b:67:cf:24:52`/VLAN 321，
  用户已授权短暂断网）做 `shutdown` → 等 6 秒 → `undo shutdown` → **仍是 0 包**。
  **要产生真实链路事件只能物理拔线。** `reset trap` 与配置变更同样不发。
  **端口已恢复 `UP`，running config sha256 `3963c554…` 与基线一致。**
  ④ **一条与现有结论冲突、但本轮无法判定的发现**：`.27` 的 `u1` **绑定了 engineID
  `8000DDED033CC786D87450`，且正好等于它自己的 `local-engineid`**。
  AGENTS.md 的「INFORM 不需要 engineID」依据是**回环**实验，
  而**回环里收发两端由同一个 PySNMP 建**、engineID 怎么配都对得上；
  **真机上「发送端是华为自己的栈」才是那个未被验证的变量**。
  本轮两种收端设置都试了（不传 / 显式传 `8000DDED033CC786D87450`），
  **但设备一包都没发 → 既不能证实也不能证伪**。
  ⚠ 按纪律标为**待验**，不写成已推翻，也不写成已验证。
  ⑤ **对 §21.6 的影响（建议回写 V7，本轮未改）**：apply 的前置「先收一条真机 trap 验证链路」
  **在这台设备上无法验证**——不是接收端不行，而是这台设备在非物理拔线时不产生任何 trap。
  该前置的**可验证性**需要替代方案（换一台能制造事件的设备，或用会触发 `warmStart` 的手段，
  **两者本轮都没做**）。
  ⑥ **未验证项按纪律留痕**：§15.10 第 5 条「配置模式下设备是否发 trap」——本轮**间接证伪了一半**
  （配置变更本身不发 trap），但「这台设备不发」与「设备在配置模式下不发」是两件事，仍需专机验；
  第 7 条 engineID 稳定性、第 11 条保存命令依旧未验。

- **2026-10-16 09:36:00** **P2：永久接受，不采**（理由逐条见 `test/2026-10-16-p0-raw-varbinds/NOTES.md` 第七节）
  A1 余项 / A2 / A5 / A7 / E5 / E6 / E7 / AES-192 与 AES-256 / 56813 侧的 V600 8 段索引。
  **只更新一个数字**：全网最大 FDB 行数 **434 → 513**（本轮 id=406），
  结论不变——仍无 >5000 的设备，且**耗时不由行数决定**，不可外推。

- **2026-10-16 09:36:00** **V7 回写（用户确认「按推荐的执行」）：§15.10 新增两小节 + §21.6 更正四处设计自相矛盾**
  ① **§15.10.1.2（新增）**：`.27` 在非物理拔线前提下**一个包都不发**。记录六个被排除的候选
  （含**抓包工具的对照实验**：同法抓 161 得 107 KB、抓 162 得 172 字节）、两条设备侧事实
  （**`IFNET` 里没有 linkUp/linkDown，接口链路事件在 `RUMNG`**、**admin 层 shutdown 不产生链路事件**）、
  以及本轮踩的三个坑。**第 5 条「配置模式下设备是否发 trap」由「未验」改写为「实测：配置变更本身不发 trap」**。
  ② **§15.10.1.3（新增）**：`.27` 的 `u1` **绑定了 engineID 且等于它自己的 local-engineid**，
  与 §21.6.2「一条 usmUser 收全网」存在张力。**⚠ 明确标注为待验，不得写成已推翻或已验证**——
  两种收端设置都试过，但设备一包没发，**既不能证实也不能证伪**。
  ③ **§21.6.2 加更正框**：把「`snmp_engine_id` 与 `007_snmp_engine_id.sql` 只服务 TRAP、INFORM 走通即可撤」
  改成 **「两条路线都要留着」**。理由：若 ② 的前提在真机上不成立，该列从「服务 TRAP」升级为
  「TRAP 与 INFORM 都要用」；**在 ② 验完之前不要撤列**。
  **这是本轮唯一改变了「撤列时机」的设计决定，撤销它就要重新做 ②。**
  ④ **§21.6.5 步骤 3 与 5 的两处自相矛盾修正**（原先是现存矛盾，不修会让实现卡死）：
  步骤 3「`snmp_engine_id` 为空 → `refused`」**与 §21.6.2 直接冲突**——按原写法会让**全网在册设备
  因为这一列为空而 refused**。改成按路线分支：INFORM 路线下为空**不构成 refused**，
  但若设备侧 `usm-user` 绑定了 engineID 则**记 warning**；TRAP 路线门禁不变。
  步骤 5「下发 `target-host` 与 `trap enable` 两条」**与 §15.10.1 第 3 条已实测结论冲突**
  （Trap 行随 target-host 自动联动，不存在单独开的命令），且 `trap enable` 会留**不可撤销的 `undo` 残留**，
  而 `IFNET` 里根本没有 linkUp/linkDown。**改为只下发 `target-host` 一条。**
  ⑤ **§21.6.5 步骤 6 加门禁说明**：读回三项对上只证明**配置侧**，不证明设备会发通知、更不证明收得到。
  写明 **`applied` 不得被解读成「链路已通」**；端到端确认必须单独做一个「制造真实事件 → 等一条通知 →
  核对 varbind」的动作，**而这个动作在 `.27` 上做不到**，
  **在替代方案定下来之前不得把它写成 apply 的通过条件**——写成条件就等于把流程挂在当前测不了的门槛上。

- **2026-10-16 09:36:00** **回写范围**
  已回写：`test/2026-10-16-p0-raw-varbinds/NOTES.md`（新建）、`test/2026-10-14-gap-list/NOTES.md`
  （新增第十节）、`backend/tests/fixtures/README.md`（新增 3 行清单 + 3 条纪律）、
  **V7 §15.10（新增 15.10.1.2 / 15.10.1.3，改第 5 条）、§21.6.2（加更正框）、§21.6.5（步骤 3/5/6 三处）**、本文件。
  `gap-list` 第七节那张表的 N5 已执行完毕；第二节「A 类只剩 A3」与第七节步骤表的表述
  需在下次整理缺口清单时一并同步（本次只加了第十节，未动原文）。

### 三项拍板落地（用户确认「按推荐执行」）：`walk_column` 默认 8/1、`COLLECT_TIMEOUT_SEC` 60、分段张力选 B

- **2026-10-16 08:43:03** **① `walk_column` 默认值 `4/1` → `8/1`（`backend/netpulse/snmp_walk.py`）。**
  `DEFAULT_SNMP_TIMEOUT` 4.0→8.0（`DEFAULT_SNMP_RETRIES` 仍 1），模块注释与 docstring
  同步记拍板与依据（A4′：4/1 作废 108/1540=7.0%、慢台整台拿不到样本；8/1 作废 25/1540=1.6%、
  77/77 台有样本）。产品行为自此与 A4′ 口径一致，**`Load(P=60)=19.020` / `W_rec=28`
  成为建议副本数的正式实测依据**；`COLLECT_REPLICAS` 未动（写入仍须人工确认，一期
  `SNMP_COLLECT_ENABLED` 默认关）。V7 §2.5「差两步拍板」、§4.3.3 第九条处置段、
  §15.2 第 1 项、§十五 定案 bullets 已同步改为「已拍板/已闭合」。
- **2026-10-16 08:43:03** **② `COLLECT_TIMEOUT_SEC` 默认 30 → 60（V7 规格值，`LOCK_TTL` 随之 75）。**
  依据：A4/A4′ 两轮全网 >60 秒的轮次均为 0（全局最大 55.67），60 盖住全部实测轮次；
  留 90 的方案落选，将来出现 >60 秒实测轮再重议。代码里尚无此常数（一期不启用周期采集），
  实现采集时按规格落地；V7 §2.4 锁租约句与警示框、§二 阻断时序的「默认 30 待回填」句已改。
- **2026-10-16 08:43:03** **③ N4 分段公式张力拍板选 B：`BATCH_SECONDS` 45 → 60（`frontend/static/app.js`）。**
  `BATCH_PER_ADDRESS` 保持 60；`chunk = floor(60×4÷60) = 4 = workers`，段墙钟上界 =
  单台预算 60 = 段预算，**保证在任意网络形态下成立**（原公式在 `chunk ≤ workers` 时
  恰好失效，本样本靠 OS 约 21 秒收 TCP 才没炸，最紧余量 0.587 秒）。弃选理由已记
  （V7 §18 N4 段拍板记录）：A 会让前端假设低于后端预算 60、保证照样破且实测最坏 44.413
  距 45 只剩 0.587 秒；C 在单台预算 60>45 下给不出 45 保证；D 是差值反推非直接测量、
  需真机复测不伤 3 台 CLI 级设备，**窗口已关闭无法补测**，留作重开连接后的可选项。
  **批量重探同型张力一并按 B 修**：`PROBE_BATCH_SECONDS` 45→75（= `PROBE_BATCH_PER_SWITCH`，
  chunk 2→4 = workers）。界面「预计每段 X 秒内返回」由常量驱动、随之变 60/75；
  N4 的 85 段实测样本是 45 口径采的，V7/NOTES 均注明引用口径。台账第七节拍板清单
  三项全部标记定案，a-class NOTES §十三.5 与 N4 NOTES 第 3 条同步。
- **2026-10-16 08:43:03** **连带修正**：`backend/tests/test_rules.py` 一段过期注释
  （引的是已被证伪的「最慢 CLI 设备 18.4 秒」误标样本与「11 台切 11 次请求」的旧段数，
  已按 N4 实测与新 chunk=4 更正；断言本身未动，其值与公式一致）。
  门禁：单测 193 OK。

### 趁窗口执行 A4′：A4 放宽 PySNMP 超时重跑（=N2），两条向下偏差消除/量化，`Load` 从下界变实测

- **2026-10-16 08:18:48** **A4′ 执行（2026-10-15 16:41:34–17:53:54，72.3 分钟）：A4 唯一未定案的「绝对值」定案。**
  `test/2026-10-14-a-class-test-plan/a4_fleet_p95.py` 加三个环境变量
  （`NETPULSE_A4_SNMP_TIMEOUT=8.0` / `NETPULSE_A4_SNMP_RETRIES=1` / `NETPULSE_A4_TAG=_t8r1`，
  代码默认值不变），产物 `a4_fleet_p95_t8r1.json` 与原版并存不覆盖；对照脚本
  `compare_a4_vs_t8r1.py`、完整报告 `compare_report_t8r1.txt`。结果：
  **77/77 台有样本**（A4 零有效的 2797 复活：20/20 轮、P95 4.08 秒——**4 秒超时曾把一台
  其实不慢的设备整台抹掉**）；**满 20 轮 53→64 台**，满轮 Σ 占比 **23.7%→54.2%**
  （「满轮筛选」的选择偏差消除）；**作废轮 108/1540（7.0%）→ 25/1540（1.6%）**，
  残差全在慢台（16 秒/包仍救不回）；`ΣT_p95` 1077.7→**1141.2（+5.9%）**，
  **`Load(P=60)` 由下界 17.962 修正为 19.020、`W_rec=28`（S=40.8 秒、占用率 68%）**；
  P95 中位 4.27 秒、区间 1.40–**55.67 秒**、**20 台超 30 秒**（A4 时 15 台），
  **两个口径 >60 秒的轮均为 0**（`COLLECT_TIMEOUT_SEC=60` 由此有实测依据）。
  墙钟反而更短（77.6→72.3 分钟，作废少了）。回写 §2.4、§2.5、§4.3.3 第九条处置、
  §15.2 第 1 项、§十五 A 类窗口表/结果表/定案 bullets、§15.1「样本量不够」行。
- **2026-10-16 08:18:48** **慢轮微观成因查清：是丢包，不是设备处理慢（§2.5 更正框③）。**
  逐列拆解 A4′ 最慢几轮：**每丢一个 SNMP 报文（单跳丢失、重试救回）多付约 9 秒**
  （8 秒超时 + 重试应答）。2882 最慢轮 37.75 秒 = 4 列各丢一跳（**正是慢台群 37.5–38.6 秒
  窄带的成因**）；2880 最慢轮 55.67 秒 = ②2011 一列丢两跳（17.84 秒）+ 四列各丢一跳；
  而这些台的**列均值全部 ≤6.6 秒**——慢在轮间偶发，不是每列的固定成本。
  **A4 作废的 108 轮就是「一包两跳全丢」的慢轮**，「作废的恰是慢轮」至此拿到微观证据；
  逐台迁移**升 24 / 降 10 / 持平 42**（17 台有效轮增加）同时证实：
  **A4 的慢台逐台 P95 是 n=9–19 小样本的幸存者噪声，舰队级求和才是稳定量**。
- **2026-10-16 08:18:48** **「③ BRIDGE 兜底命中 4 台」被证实是 4 秒超时假象（§2.5 阶梯段更正）。**
  A4 末轮判③的 407 / 2882 / 2885 / 2893 在 8 秒口径下②级直接读到数据
  ——「私有子树读不到」更正为「私有子树 **4 秒内**读不到」；A4′ 末轮判③只剩 2875，
  走到过③列 21→12 台。**末轮口径必须配「走到过③列的台数」一起引用**
  （同一台 2875 两轮间在②/③摆动）。库内 `mac_source` mismatch 两轮各 5 台、
  交集只有 2877 / 2891，成员随超时参数变化——**重探刷新必须用与产品一致的超时参数**
  （产品默认仍 4/1）。两次均未写库。
- **2026-10-16 08:18:48** **两处旧表述按实测更正，两个新拍板项入台账。**
  §2.4 撤「这些台每轮都会被判超时」（实测 >30 秒的轮全网只占 2.8%，43/1515）；
  §4.3.3 处置段的「当前代码尚未改」过时（`snmp_timeout`/`snmp_retries` 已于 10-14 暴露，
  默认仍 4/1）；§15.2 第 1 项从「未通过、待放宽重测」改为「`T_snmp` 口径已定为 8/1 实测、
  差两步拍板即闭合」。**仍待拍板**：① `walk_column` 默认 `4/1`→`8/1`（不改则 7% 作废与
  「慢台整台拿不到样本」在生产复现）；② `COLLECT_TIMEOUT_SEC` 30→60（`LOCK_TTL`
  随之 75，留 90 亦可）。台账 A4′ / N2 行 ✅、必采 N1–N4 全部执行完毕；
  a-class NOTES 增 §十三（对照表、丢包成因、2797 与③假象，含「撤销本轮不重跑」的改判记录）。

### 趁窗口执行 N4：批量登记分段耗时全量实测（E3 闭合），证伪三处过期注释、查出分段公式张力

- **2026-10-15 16:36:08** **N4 执行（试跑 15:38 / 15:41，全量 15:44–16:20:56）：E3「N 台批量登记的实际耗时分布」从推算变实测。**
  新目录 `test/2026-10-15-onboard-batch-timing/`（新脚本 + NOTES + 三份 JSON + 全量日志 `exit=0`）。
  口径：现场管理网段 `/24` 共 254 地址、`BATCH_PROBE_WORKERS=4`、**带 SSH 档案（最坏情形）**、
  `retries=0` 原样，**照抄 `batch_register_switches` 真路径**（`expand_ip_range` →
  `_switch_probe_credentials` → `probe_fast` → `ThreadPoolExecutor`），
  **唯一差异是不调 `_batch_result`、不落库**。结果：
  **不通地址单台中位 43.532 秒**（P95 43.772、最大 44.413 ≤ `BATCH_PROBE_BUDGET` 60），
  构成 = `probe_fast` 四级 SNMP ≈23.6 秒（不挂 SSH 对照中位 23.586，n=5）+ SSH 级 OS 超时 ≈21 秒；
  真设备中位 0.402 秒；**CLI 级 3 台 16.53 / 21.324 / 24.343 秒——这一档第一次有干净样本**
  （§15.1 记的 18.4 秒是 56813 子树 SNMP 误标成 CLI、已证伪，与 §4.3 的 E4 含建链
  5.33–18.662 秒互相印证）；0 报错。
  **前端口径 3 个/段 × 85 段 = 3207.127 秒（53.5 分钟）**、整批墙钟 2310.84 秒（38.5 分钟）；
  11 地址场景两头 **1.053 秒（全真设备）/ 176.276 秒（全不通）**。
  **V7 §18 回写三处**：①「上限与 `retries=0` 还没在真机上量过」→ 补实测数字与产物路径；
  ②「一个 11 台的网段切 4 次请求、总耗时约 1 分钟」**撤销**（两头都不对、没样本支撑）；
  ③ 新增 N4 实测总结条目，并**显式区分口径**：23.6 秒是 `probe_fast` 四级、
  上文 13.5 秒是 `probe()` 三级 4.5 秒——引用必须带函数名，否则又是一次「没核就写」。
- **2026-10-15 16:36:08** **★ 连带证伪三处过期注释（不改行为，只换数与理由）。**
  ① `backend/netpulse/services.py` 批量登记函数头：「默认 8 秒、128 台约 4.3 分钟」——
  `BATCH_PROBE_BUDGET` 现为 60 秒，整批实测 15.3~23.2 分钟，**旧推算作废**，
  分段的作用是把**单次请求**压进 45 秒、不是把整批压进几分钟；
  ② 同文件 `probe_one` 处：「快路径实测降到 2.5 秒」——实测 43.5 秒（带档案）/23.6 秒（不带），
  **快路径在「不通 + 带档案」这一档与完整判据（10-13 留档 40.3 秒）几乎同价**
  （差值分解 21 vs 14.6 秒，快路径把剩余预算当 `conn_timeout` 下传、完整判据固定 15 秒先收掉，
  属由差值反推），「2.5 秒」在仓库里查不到可复现的样本口径；
  ③ `frontend/static/app.js` 分段注释：引的「CLI 走完整判据 18.4 秒」是已证伪的误标样本，
  改为 N4 的 3 台 CLI 级实测，并补上 85 段实测的段墙钟与余量。
- **2026-10-15 16:36:08** **★ 查出一个结构性张力，列为待拍板（明确不静默改）。**
  `BATCH_PER_ADDRESS(60) > BATCH_SECONDS(45)`，而 `BATCH_CHUNK(3) < BATCH_WORKERS(4)`
  时段内三地址全并行 → 段墙钟上界 = 单台预算 60 秒 > 45 秒，
  **分段公式 `floor(45×4÷60)=3` 给的 45 秒保证，恰好在算出 `chunk ≤ workers` 时失效**。
  本样本没炸是运气：OS 约 21 秒收掉 TCP、单台最高 44.413，85 段全 ≤45 但最紧余量仅 0.587 秒。
  候选 **A)** `BATCH_PER_ADDRESS` 降 45 / **B)** `BATCH_SECONDS` 升 60 / **C)** 压段内并发让公式成立 /
  **D)** 批量 SSH `conn_timeout` 封顶 15 秒（可压到约 38.6 秒，需补分段计时确认不伤 CLI 级）。
  → **V7 §18 N4 条目、台账第七节待拍板清单、`app.js` 注释提示**三处留痕，证据齐了再选。
  **这不是功能改动，是把「公式在什么条件下成立」写清楚——分段常量一个字节没动。**

### 趁窗口执行 N1 与 N3：全网 B2 闭合、§4.3.1 那半句实测复原；10 种固件 CLI 样本过门槛

- **2026-10-15 16:06:19** **N1 执行完毕（15:09:24–15:19:51），§4.3.1 被撤销的那半句这次是实测复原的。**
  `collect_56813_samples.py` 新增 `--cols` / `--outdir`（默认值不变，主轮行为不动），56813 组
  **54 台 × 2 列**落 `raw_n1/`（真列 `…17.1.4.1.1` + `…17.1.4.1.2`，列耗时中位 **0.193s**）；
  上午预筛 `no_response` 的 2819–2822 下午上线，补成完整 5 列样本，**raw 有效设备 72 → 76**。
  新对拍 `compare_n1_bridge_map.py`（复用 `compare_56813_samples` 的解析函数）结论：
  **判据 A 两条独立路径**——全网 76 台、**19,346 个公共 MAC 全对齐、值不符 0、桥端口缺映射 0**
  （56813 组 54 台 13,976 / 2011 组 22 台 5,370）；**判据 B（= 台账 B2）同索引逐值**——
  **2,423 个公共索引 0 处不一致**（56813 组 1,707 / 2011 组 716），索引差集只私有 36 / 只标准 0。
  **V7 已回写**：§4.3.1 更正框补实测闭合、§15.1「还没验证的等价性」行改全网 76 台闭合。
  **为什么这不是「补个数」**：14:48 那次撤销把「两条独立路径」降级成了 2011 组单侧结论，
  56813 侧「私有值 == ifIndex」只有单一来源——**同一句结论，外推和实测是两种证据**，
  现在两侧都过了同一判据。
- **2026-10-15 16:06:19** **★ 订正 14:52:40 那条的「2011 组 23 台 / 744 个公共索引」是按文件计数。**
  340 有 `113142` 与 `113327` 两份样本被算了两次，**744 − 716 = 28 正是该台的公共索引数**；
  按设备取最新 = **22 台 / 716**。索引空间不同者由「4 台 / 只私有 27」更正为
  **全网 6 台 / 只私有 36**（2011 组 4 台 27 + 56813 组 2 台 9）。V7 §15.1 与台账 B2 行都已改。
  **与 `4+9=13`、「8 种型号」同型（本会话第 7 次计数口径错）：写数字前先按集合去重。**
- **2026-10-15 16:06:19** **N3 执行完毕（15:23:33–15:25:45）：10 种固件样本 10/10 过 §4.3 门槛，
  E4 拿到含建链的 `T`。** `test/2026-10-15-cli-per-firmware/`（新目录 + NOTES）：每种缺样本固件取
  `switch_id` 最小的一台，SSH 只读 `display mac-address`，原文 LF 落 `raw/`（10 份，CR=0、
  无 `-- More --`、横幅已剥）。锁定版 `huawei_vrp_display_mac-address` 解析 **8–456 条、
  四列齐全、缺端口 0、缺 VLAN 0**（`--reparse` 补的指标：抓取时只记了缺端口，
  **少记一列就是没过完门槛**）。至此**全网 12 种固件有样本、11 种过门槛，唯一不过仍是
  V600R023C00SPC500** → **C1 模板决策题收敛为 V600 一族**。
  **E4：含 SSH 建链 `T` 中位 15.402s**（5.33–18.662、均值 12.143，n=10），
  **建链中位 13.383s 是大头、命令中位 1.868s**——这是 **CLI 回退侧的 `T_round,i`**，
  不是 `T_snmp`，不得互相回填；n=10 分位数未稳，引用连 n 一起给。
  **V7 已回写**：§4.3（新增两条 bullet，并修掉「V600 样本仍未取」这句**自 10-13 起就过期**的表述）、
  §15.1 CLI 模板行改「11 种通过 / 1 种不通过」、§15.2 第 1 项末补 CLI 侧 `T`、协议表驱动单元格同改。
- **2026-10-15 16:06:19** **两处实现级的坑，均已修并留痕**：
  ① `compare_n1_bridge_map.py` 第一版写 `pick(n1, …) or pick(raw, …)`——**`pick` 找不到返回
  `(None, None)`，非空元组是真值**，`or` 右半边永远不执行，**2011 组 22 台被误报「缺列」**。
  与「先查设备不先查探针」同型：**先怀疑自己的判据**。
  ② 以默认 `outdir=raw` 补采 4 台时，脚本按原逻辑**覆盖了主轮 `skipped.json`**，靠 `git checkout`
  取回（提交态本就 0 条，真证据在 `prescreen-20261015-111130.json`、未受损）。
  **脚本已改成：目标跳过文件已存在就改写带时间戳的新文件，绝不覆盖既有证据。**
- **2026-10-15 16:06:19** **A4′（=必采 N2）改判：本轮跑**——**撤销早前「用户已决定本轮不跑」**，
  理由：它必须连全网 77 台（约 77 分钟），是 `COLLECT_TIMEOUT_SEC`（§2.4）与 §2.5 建议副本数的
  **唯一**可信来源，窗口一关就永久失去机会。参数方案：`snmp_timeout=8.0` / `snmp_retries=1`
  （外层 `WALK_TIMEOUT=30` 不变），给 `a4_fleet_p95.py` 加 `NETPULSE_A4_SNMP_TIMEOUT` /
  `NETPULSE_A4_SNMP_RETRIES` / `NETPULSE_A4_TAG` 三个环境变量（**默认值不变**），
  输出加 TAG 后缀**不覆盖 `a4_fleet_p95.json` 原证据**；排在 N4 之后**单独跑**，避免负载干扰 P95。
  执行顺序 N1 ✅ → N3 ✅ → N4 🔄 → N2（台账第七节已同步）。

### 离线复盘 10-15 采样：撤销 §4.3.1 的半句外推、闭合 E2 与 B2（2011 组）、台账新增「趁窗口必采 N1–N5」

- **2026-10-15 14:52:40** **动机**：评估「断连后还缺哪些测试数据」时，先把**已经落盘的数据算干净**——
  台账里几条标着「要连设备才能采」的项，样本其实早在盘上，只是从没按那个口径算过。
  两个新脚本**全部只读盘、不碰设备**：
  `test/2026-10-15-56813-sampling/offline_gap_check.py`（设备/固件清单、列覆盖与 `oid_base` 自证、
  B2 逐值比对、逐列耗时）、`probe_a4_for_e2.py`（A4 空表耗时）。
- **2026-10-15 14:52:40** **★ 撤销 V7 §4.3.1 的半句外推（这是本会话写错进规格的又一处）。**
  原文写「56813 组 50 台的私有列值 **12,443/12,443 落在标准 `dot1dBasePortIfIndex` 给出的
  ifIndex 集合内**」与「第③级的换算**在两棵子树的设备上都成立**」——**两句都不成立**：
  56813 组那 55 份样本里的 `base_port_ifindex_std` 读的是 `1.3.6.1.2.1.17.4.4.1.1`
  （**真身 `dot1dTpPort`，值恒等于索引**），**真列 `…17.1.4.1.2` 从没被读过**，
  且落盘 verdict 的 `alignment` 字段明写用的是「**私有映射列反查**」。
  **错因不是 OID 又标错（这次核过），而是改完 2011 组的判据后没回头核对 56813 那批样本里到底有没有这一列**——
  于是把 2011 组的结论外推到了 56813 组。**V7 已改**：§4.3.1 拆成「2011 组 22 台 5,379 行 =
  真·两条独立路径」「56813 组 50 台 12,443 行 = 私有映射列反查」两支，并加撤销说明。
  **当前的真实状态：「两条独立路径对撞」只在 2011 组 23 台成立；56813 侧「私有值 == ifIndex」仍是单一来源。**
- **2026-10-15 14:52:40** **E2（空表 walk 时长）离线闭合，不需要连设备。** 天然样本一直在 A4 产物里：
  `a4_fleet_p95.json` 的 `column_seconds["① Q-BRIDGE"]` 全网**行数恒为 0**，逐轮
  **n=1432：中位 0.175s / P95 4.658s / 最大 13.326s**（V7 §15.1「仍缺」句已改）。
  **P95 与最大值是 A4「4 秒超时从未生效」的伪影，不是空表本身慢，引用只引中位数。**
  **原判「从没按这个口径记过」的错因值得单记**：**按想象中的文件结构去找，找不到就当成没记**——
  A4 的结构是 `{列名: [20 轮秒数]}` + `{列名: [行数]}`，我第一版按 `{列名: {rows, seconds}}` 匹配，
  于是报出「没找到 rows=0」，差一点把**盘上已有的数据**写成「仍需连设备补采」。
  **这与「先查探针再查设备」是同一条纪律的盘内版本：先看数据结构样例，再写解析。**
- **2026-10-15 14:52:40** **B2（端口映射两列 ifIndex 逐值比对）离线推进到 23 台。**
  2011 组样本里两列齐备，按同一索引比对：**744 个公共索引 0 处值不一致**（4 台索引空间不同、
  只在私有侧多 27 个索引，属覆盖差异不是值冲突）→ **该组已闭合**。
  **56813 组 55 台缺真列**（同上撤销原因）→ 列为**必采项 N1**：补读 `dot1dBasePort`（`…17.1.4.1.1`）
  + `dot1dBasePortIfIndex`（`…17.1.4.1.2`），**55 × 2 列、纯只读、约 1 分钟**，采完 §4.3.1 与 §15.1 要再回写一次。
- **2026-10-15 14:52:40** **§4.3.1 索引形态段补上固件边界**：56813 组 55 份样本覆盖 **4 种固件**
  （V200R021C10SPC600 23、V200R021C01SPC200 23、V200R022C00SPC500 5、V200R021C00SPC100 4），
  **全是 V200R021/R022、没有一台 V600**，而 8 段索引形态**只在 2011 侧的 V600 上出现过**——
  **所以本批样本在 56813 侧对 8 段既不能证实、也不能证伪**，要有 56813 的 V600 设备才能判（归入永久接受）。
- **2026-10-15 14:52:40** **台账 `test/2026-10-14-gap-list/NOTES.md` 五处更新**：
  ① **订正「A3、A4′ 这两项都不依赖设备」**——A3 是 mock 注入、真不依赖；**A4′ 是全网 77 台 × 20 轮重跑，必须连设备**（约 77 分钟），原话会诱导人以为断连后还能补；
  ② 新增**第七节「趁窗口必采 N1–N5」**（N1 补 2 列、N2 = A4′、N3 按固件 CLI 样本、N4 = E3 分段耗时、N5 可选原始 varbind 夹具），按性价比排序并注明**先做分钟级的 N1/N3/N4**；
  ③ E2 标记已闭合、④ E4 补「**采到的 72 台覆盖 12 种固件、只有 2 种有 CLI 原始样本，其余 10 种按 §4.3 规则全被挡住」**、
  ⑤ B2 与回写状态表同步。
  **为什么 N3 是新增项**：§4.3 写死「该固件的现场样本未通过前，不得让该型号走 CLI 回退」，
  而仓里只有 V200R010C00SPC600 与 V600R023C00SPC500 两份 `display mac-address` 原始输出，
  **10 种固件的第④级一直是死的**；趁窗口各采 1 份（SSH 只读）既能解锁，也顺手拿到 E4 含建链的 `T`。
- **2026-10-15 15:05:12** **★ 同一轮里又犯了一次「没核就写」，当场核正：固件种类写成了 13。**
  台账 E4 与本节上文原写「全网 **13 种固件**（56813 组 4 + 2011 组 9）」「**其余 11 种**无样本」——
  **`4+9` 把两组都有的 `V200R022C00SPC500` 算了两次**；用 `count_firmware_variants.py` 取并集实测
  **12 种**（56813 ∪ 2011，交集 1 种），有 CLI 原始样本的 **2 种**（`fdb_raw_display.txt` 与
  `fdb_cli_now.txt` **同为 .111 / V200R010C00SPC600**，是同一台的两份输出，**按文件数会再数错一次**）
  → **无样本 10 种**，N3 成本改「约 10 台 × 1 次 SSH」。
  **这也顺带订正本文件更早一条（11:34 那次对拍）里的「72 台、13 种固件、两条独立路径对撞」**：
  固件数应为 **12**，且**「两条独立路径」只在 2011 组 23 台成立**（见本节撤销条目）。
  **教训的形状不变**：`4+9` 这种加法看起来不需要核，**但两个集合有没有交集本身就是要核的事实** ——
  与标错 OID、按想象的结构解析文件是同一类：**把未核的前提当成已知。**
  **同批顺手核了「8 种型号」**：按 `sysDescr` 首行实测为 **16 种型号串 + 1 台 YunShan
  （首行 `Huawei YunShan OS`，08:26:08 那条早写明「首行规则在它身上取到平台名不是型号号」）**；
  历史条目里的「8」最可能是**串了八台试点的「型号 8/8 回写」**。**口径未定的数字标为「别引用」，
  不拿一个新数字顶替另一个没核的数字。**

### `vendor/mibs` 原文有了可核对基准：`MANIFEST.sha256` + 5 项单测（单测 188 → 193）

- **2026-10-15 14:03:48** **动机**：`vendor/mibs/README.md` 长期写着「这里只放原文，一个字都不改」，
  `.gitattributes` 的 `vendor/mibs/** -text` 也保证 **git 不动这些字节** ——
  但**两样东西都不阻止有人在工作区里改掉它们**，改了 `git diff` 照常显示、评审未必看得出。
  **那句承诺此前没有任何可核对物**：新补四份的 sha256 只在拉取时**打印**过，
  读者要核对得自己 `Get-FileHash` 再去比 README 里的片段，于是实际上没人核。
- **2026-10-15 14:03:48** **新增 `vendor/mibs/MANIFEST.sha256`**（23 条，`sha256sum` 兼容格式
  `<sha256>  <仓库根相对路径>`，**路径一律 `/`** —— Windows 写反斜杠在 Git Bash 里就对不上；
  **LF**，因为这个目录是 `-text`，git 不做归一化）。
  离线可核：`sha256sum -c vendor/mibs/MANIFEST.sha256`，
  或跑 `test/2026-10-15-oid-closure/make_mib_manifest.py`（不带参数=只校验，有漂移退出 1）。
  **`--write` 不是「改错了就重新生成」的按钮** —— 脚本文档里写了三问：
  是合法替换还是误改？来源与 URL 记进 README 了吗？CHANGELOG 记了吗？**答不上来就别写。**
- **2026-10-15 14:03:48** **新增 `backend/tests/test_vendor_mib_bytes.py`（5 项）**，
  三种红**各报各的**（处置不同，合成一句「哈希不符」就没法处置）：
  **内容变了**（多半是格式化/行尾/尾随空格的误改）、**新增未登记**（来源还没记）、
  **登记了但文件不在**；另两条是**清单自身必须 LF** 与**四份直连下载的 MIB 必须在清单里**。
- **2026-10-15 14:03:48** **「什么算原文」只有一处定义**：测试 **import 生成器**的
  `originals()` / `MAINTAINED` / `relative()` / `digest()`，不在测试里另抄一遍过滤规则 ——
  两份各写一遍，改一处漏一处就出现「测试绿、清单漏」的空档，**那正是本仓库反复吃亏的形状**。
  排除的三个维护产物：`README.md`、`check_closure.py`、`MANIFEST.sha256` 自身。
- **2026-10-15 14:03:48** **闸做过负向验证，确认它真的会红**：往 `vendor/mibs/huawei/` 塞一份
  未登记文件 → 测试 `FAILED` 报「新增未登记: …/ZZ-PROBE」→ 删掉 → 复跑 `OK`、无残留。
  **只跑「正常情况会绿」不算验证过闸**，这是本轮多次教训的直接应用。
- **2026-10-15 14:03:48** **README 同步**：新增「完整性核对」一节，写清离线核对命令、
  三种红的含义与处置表、以及**合法改动三问**；并写明清单与测试共用一处定义的原因。
  这也把上一节那句「脚本里印着 URL 与 sha256」从**运行时打印**升级成**离线固定基准**。

### 采样产物的行尾：根因（`write_text` 没传 `newline`）与存量一并修掉，并钉成单测

- **2026-10-15 13:52:51** **成因**：`Path.write_text()` 默认走 `open(mode="w")`，Windows 上把
  `\n` 翻成 `\r\n`，于是采集与对拍落盘的 **158 份样本 JSON 在工作区全是 CRLF**。
  **为什么这算问题而不是排版**：`* text=auto eol=lf` 只保证**入库**时归一化，
  **工作区里的文件照样是 CRLF** —— 于是 `git diff` 干净、而按字节校验行尾的脚本报错，
  **两边不一致时会先怀疑自己的校验工具**，白花一次排查（AGENTS 记的就是这个坑）。
- **2026-10-15 13:52:51** **两头都改**：① 根因 —— `collect_56813_samples.py` 三处、
  `compare_56813_samples.py` 一处写出口补 `newline="\n"`（在第一处留了注释说明为什么不能省）；
  ② 存量 —— 新增 `normalize_line_endings.py` 逐字节把 `test/2026-10-15-56813-sampling/` 下
  158 个 JSON 的 `\r\n` 归一成 `\n`，**只处理自己生成的 `.json`，并复查有无残留裸 CR**
  （有就报出来退出 1，不猜着改）。
- **2026-10-15 13:52:51** **防回归**：`backend/tests/test_saved_samples.py` 新增
  `test_generated_artifacts_are_lf`（**单测 187 → 188**）—— 扫描采样目录与
  `backend/tests/fixtures`，出现 `0x0D` 即红，**跳过 `__pycache__`**
  （实测 oid-closure 下唯一含 CR 的文件就是 `.pyc`，字节码里有 `0x0D` 完全正常，
  不跳过会让这条测试时红时绿）。
- **2026-10-15 13:52:51** **两条相反的规则别搞混**：**自产的文件必须是 LF**；
  **`vendor/mibs/` 取回的必须原样**（`.gitattributes` 的 `vendor/mibs/** -text`）。
  所以 `IANA-ADDRESS-FAMILY-NUMBERS-MIB` 的 CRLF **保留不动**（CR=206，上游本来的字节，
  README 已登记），本轮全量核验里**只有它一个含 CR**。

### 采样产物落盘一致性：查出**一轮会误导人的样本**并就地标记（`test/2026-10-15-56813-sampling/`）

- **2026-10-15 11:52:00** **★ 落盘了，但「都在盘上」不等于「都不会骗人」——
  审计查出一轮 22 份样本会误导人。** 新增 `audit_saved_samples.py` 逐轮核对
  **「自称组 / 实际用的私有子树企业号 / 私有列是否整轮 0 行」**：
  `20261015-112809` 那 22 份采的是 **2011 设备**，却因采集脚本把私有根**硬编码成 56813**，
  文件里 `group` 写着 `"56813"`、私有列全 0 行 ——
  **将来有人只看这两点，就会写成「22 台 56813 设备没有私有 FDB 表」**，而真实原因是「我 OID 写错了」。
- **2026-10-15 11:52:00** **处置是「就地标记」而不是删除**（`mark_invalid_round.py`）：
  44 份文件加 `valid: false` + `invalid_reason` + `private_root_used`，并把 `group` 改成实际值、
  原来那个错值留在 `claimed_group` 里作为「错在哪」的证据。
  **不删的理由**：这批样本里的**标准表列仍然有效**（`dot1dTpFdbPort`、桥端口表与私有根无关），
  **而且它是「错误怎么发生的」的唯一实物证据——删掉等于把教训删掉。**
  修正后的同一批设备在 `20261015-113142`（22 台，私有列 267–337 行不等）。
- **2026-10-15 11:52:00** **把「样本会不会骗人」变成 CI 可判的闸**：
  新增 `backend/tests/test_saved_samples.py`（5 项，**单测 182 → 187**）——
  审计脚本退出码必须为 0、每份样本必须带四个判据字段
  （`completed` / `stop_reason` / `method` / `oid_base`，**缺了就没法区分残表与整表**）、
  无效轮次必须**还在盘上且带 `valid: false`**（删掉是错、不标记更错）、
  标了 `stale` 的样本在判据里必须 `usable=False`。
  另加 `SAMPLES_INDEX.md` 作为「找到文件之后怎么用它」的入口。
- **2026-10-15 11:52:00** **写审计脚本时我又犯了同一形状的错**（差几位）：
  取企业号先写 `split(".")[3]`（取到 `1.3.6.1` 的 `1`）、再写 `[4]`（取到 `4.1.1` 的 `4`），
  **两次都让所有轮次显示成企业号「1」**。已改成**按前缀 `1.3.6.1.4.1.` 切**——
  **下标错了会当场抛错，而不是悄悄给出一个错的数**。
  这已是本会话第 6 次「拿没核过的常量/下标去写」，与被撤销的那两处 OID 错误同形。

### ★ 撤销一条已写进 V7 的错误结论：第③级的映射在 56813 设备上**是可用的**，错因是我把两个 OID 标错了

- **2026-10-15 11:34:30** **★ 撤销**：上一节写的「`dot1dBasePortIfIndex` 恒等、`dot1dBasePort` 整列 1500，
  → 第③级映射在智选设备上不可用、会稳定把 ifIndex 算错 5」——**这条整个不成立**。
  **两个 OID 我都标错了，而且是凭印象写的、没查原文**：

  | 我以为 | 真身（`resolve_oids.py` 查出） | 于是「异常」其实是 |
  |---|---|---|
  | `1.3.6.1.2.1.17.4.4.1.1` = `dot1dBasePortIfIndex` | **`dot1dTpPort`** | 它给的就是 ifIndex，**「恒等」是正常的** |
  | `1.3.6.1.2.1.17.4.4.1.2` = `dot1dBasePort` | **`dot1dTpPortMaxInfo`** | 1500 是上限值，**正常** |
  | （从没读过） | **`dot1dBasePortIfIndex` = `1.3.6.1.2.1.17.1.4.1.2`** | 在 `dot1Base` 子树（`.17.1.4`）下 |

  读真正的映射表后：桥端口 1→ifIndex 6、2→7…（**ifIndex = 桥端口 + 5**），
  `dot1dTpFdbPort` 的 24（327 行）映射成 **29**，而私有 FDB 列的值也 = **29** ——
  **两条独立路径（标准 BRIDGE 表 vs 厂商私有表）给出同一个 ifIndex**。
  **所以 V7 原来的设计是对的，第③级在两棵子树的设备上都成立。**
  **代价是实打实的**：错误结论已经进了 V7 与 CHANGELOG，**没人来核就会一路指导实现**，
  所以撤销显式写在这里而不是静默改掉。
- **2026-10-15 11:34:30** **留下的纪律**：**写进规格的每个 OID，都要能当场用 `resolve_oids.py` 指出它叫什么**；
  做不到就不该写进规格。`check_oid_sources.py` 现在把这两个 OID 连同真名一起登记
  （含「**不是** `dot1dBasePortIfIndex`」这句提醒），**下次再标错测试会先看见**。
  **这是本会话第 5 次「拿没核过的标识符去测/去写」**，前四次见
  `test/2026-10-15-56813-sampling/NOTES.md` §十四的汇总表。
- **2026-10-15 11:34:30** **另一个同型错误**：采 2011 组时 **22 台全部 FAIL、私有列 0 行**，
  因为采集脚本把私有子树根**硬编码成 56813 的**（`…56813.5.25.42`），而 2011 设备是 `…2011.5.25.42`。
  **若直接下结论，就是把「我 OID 写错」记成「2011 设备没有这张表」**。已改为按组选根并加 `--group`。

### 2011 组 22 台采完：5,379 行逐行对齐、0 处不符；8 段形态锁定在 YunShan V600

- **2026-10-15 11:34:30** **2011 组 22 台：21/22 全过，逐行对齐 5,379 行，值不符 0、解不出 0，
  J5 22/22、J6 22/22、stale 0**，覆盖 9 种固件。`340` 的那 1 条差异重读后 PASS。
- **2026-10-15 11:34:30** **★ 索引形态跨组验证闭合**：**2011 组 21 台 9 段 + 1 台 8 段**，
  而那 1 台正是 **`407`（YunShan V600R023C00SPC500）**，与 V7 形态表的旧记录一致；
  **56813 组 50 台则全部 9 段**。**所以「8 段只在 2011 侧的 V600 上见过、不能跨组假设」
  现在有两组数据支撑**；而**「56813 恒为 9 段」仍然只是 50 台的实测，不是恒等式**。
- **2026-10-15 11:34:30** **至此两棵私有子树的 FDB 表在 72 台设备上逐行对拍通过**
  （56813 组 12,443 行 + 2011 组 5,379 行，值不符 0）。**「56813 照抄 2011 布局」这条推断
  从「5 条样本、单台」升级到「72 台、13 种固件、8 种型号、两条独立路径对撞」**——
  **但它仍然是推断，不是原文**：56813 没有公开 MIB，证据等级不会因为样本变多而改变。
  > **2026-10-15 15:05 更正本条两个数字**：**「13 种固件」应为 12**（`4+9` 把两组都有的
  > `V200R022C00SPC500` 算了两次，`count_firmware_variants.py` 取并集核出）；
  > **「两条独立路径对撞」只在 2011 组 23 台成立** —— 56813 组用的是私有映射列反查、
  > **从没读过 `dot1dBasePortIfIndex`**，详见本文件 14:52 的撤销条目。
  > **「8 种型号」的口径无从考证，别引用**：按 `sysDescr` 首行实测这 72 台是
  > **16 种型号串 + 1 台（`407` YunShan）首行报的是平台名不是型号**；
  > 「8」最可能是把 08:26:08 那条**八台试点的「型号 8/8 回写」**串了行过来。
  > 「证据等级仍是推断」那句不变。
- **2026-10-15 11:34:30** **三次「仅标准表多 1 个 MAC」全部是采样时刻的现象**（`2612` / `2804` / `340`）：
  私有列先读、标准列后读，中间新学到的 MAC 只会出现在后者，**三次重读全部转 PASS**。
  **方向性是关键判据**：设备漏报会稳定复现。已回写 V7 §4.3.1。

### 56813 全量 50 台：12,443 行逐行对齐、0 处不符；两个 FAIL 是瞬时现象，重读即消失

- **2026-10-15 11:35:00** **★ 全量 50 台 56813 设备采完：48/50 全过，逐行对齐 12,443 行，
  值不符 0、解不出 0，J5 走完 50/50、J6 中途跨列 0 为 50/50、stale 0。**
  覆盖固件 4 种（`V200R021C01SPC200` 22 / `V200R021C10SPC600` 20 / `V200R022C00SPC500` 5 /
  `V200R021C00SPC100` 3）、型号 6 种，含 `.27` 与新纳管的 `10.51.6.62`（`10.51.6.62` 也在 56813 组）。
  至此「56813 照抄 2011 布局」这条推断在**索引布局与值语义两层都拿到 50 台量级的支持**。
- **2026-10-15 11:35:00** **两个 FAIL 是瞬时现象，重读证实，不是设备缺陷。**
  `2612`（`.50`）与 `2804`（`.59`）各差 1 个 MAC，**方向一致：私有列没有、标准列有**
  （私有列先读、标准列后读，中间新学到的 MAC 只会出现在后者）。
  **重读这两台：333/333 与 303/303 全对齐、全部 PASS。**
  **方向性是关键判据**：设备漏报会稳定复现，重读即消失的差异属于采样时刻。
  **采样比对出现「差一条」时第一件事是重读，不是下结论。**
- **2026-10-15 11:35:00** **索引形态：56813 组 50 台全是 9 段，8 段一台都没出现**
  （`MAC6 + VLAN + 1 + 48`）。8 段形态（空 VSI 名）此前只在 **2011 侧的 YunShan V600** 上见过，
  **所以形态与子树/固件族相关，不能跨组假设**。已回写 V7 §4.3.1 的形态表。
  **但这不等于「56813 恒为 9 段」** —— 那是 50 台的实测结果，不是恒等式，
  V7 里「一台设备的实测不等于恒等式」的警告仍然成立。
- **2026-10-15 11:35:00** **又抓到自己一个「工具说自己过滤了、实际没过滤」的 bug**：
  `compare_56813_samples.py` 的轮次过滤先写 `split("-")[0]`、改后写 `rsplit("-", 2)[0]`，
  **两次都只取到日期**，于是历史轮次被一起算进「最新一轮」，
  **而终端照常打印「只对最新一轮」，看不出任何异常**。
  已改为 `rsplit("-", 1)[0]` 并在输出里回显轮次戳。
  **这类错误的性质是「判据工具骗人」**，比判据错更隐蔽 —— 所以轮次戳必须能被人一眼核对。
  另记一次同类：快速核对 MAC 时手写 `oid.split('.4.')` 取键，解析出「私有=1」这种荒谬结果，
  **用自己的解析器才对**。

### 56813 试点采样（3 台全过）：定案三条，并查出「取数阶梯第③级的映射列在智选设备上不可用」（`test/2026-10-15-56813-sampling/`）

- **2026-10-15 11:17:13** **★ 试点 3 台 56813 设备，J1–J4 全过，J2 逐行对齐 394/394、8/8、304/304（100%）。**
  三台按固件分散挑（V200R021C01SPC200 / V200R021C00SPC100 / V200R021C10SPC600），
  四列全部 `completed=True` / `end_of_column`、`crossed_mid_walk` 全 0、读间隔 0.68–1.46 秒（远低于 10 秒 stale 阈值）。
  **由此定案三条**：
  ① **`hwDynFdbPort` 的值就是 ifIndex**（值域 294/294 落在 ifIndex 集合内）——V7 原说法成立，**② 路径不需要任何映射**；
  ② **标准 `dot1dTpFdbPort` 的返回值与私有 `hwL2IfPortNum` 是同一套「二层接口序号」，不是 ifIndex**
  （用私有映射列反查逐行验证，**判据里不写死偏移**——这台恰好 +5）；
  ③ **`dot1dBasePortIfIndex` 在这类设备上是恒等映射、与 `ifName` 自相矛盾，`dot1dBasePort` 整列 1500（坏值）**
  → **取数阶梯第③级依赖的映射列在 56813 设备上不可用**，照用会**稳定把 ifIndex 算错 5、不报任何错**。
  **已回写 V7 §4.3.1**，并写明使用前要先自检该映射与 `ifName` 是否自洽，恒等即判不可信。
- **2026-10-15 11:17:13** **★ 这一轮我错了三次，每次都是被自己的判据抓住的**——记下来是因为
  **第一次差点把结论写成「56813 布局与 2011 不同」，而那实际是参照物的缺陷**：
  ① J2 按 `(mac, vlan)` 建键 → 三台全部「标准表 0 行」：**没查标准表索引就假定它含 VLAN**
  （原文 `INDEX { dot1dTpFdbAddress }` 只有 MAC）；
  ② 拿私有值直接比「标准值经 `dot1dBasePortIfIndex` 映射的 ifIndex」→ 100% 不符、恒定差 5：
  **参照物本身坏了，我却先怀疑设备**；
  ③ 以为「恒定差 5 说明两表指向同一物理口」→ 三套编号 + 端口名并排后不成立。
  **共同点是先下结论再找证据**。**这正是 AGENTS 铁律（先查探针 → 再查参照 → 最后才判设备）的反例。**
- **2026-10-15 11:17:13** **预筛实测（1 次 GET/台，77 台）**：`56813` **50 台** / `2011` 22 台 /
  **5 台 `no_response`**（`192.127.241.21`、`.67`、`.68`、`.69`、`.70`）。
  「56813 组占全网多数」这条旧结论得到实测确认；**`skipped` 里没有一台 `auth_error`**，
  说明凭证层是好的、跳过的确实是设备侧。**5 台跳过逐条记在 `skipped.json`**，报告单列不隐藏。
- **2026-10-15 11:17:13** **顺手订正一个我自己写错的说明**：`…5.25.42.1.1.1.3.1.2` 的语义
  **不是「桥端口号 → ifIndex」**（`check_oid_sources.py` 与 V7 §1.6 的对照表都这么写过）。
  对着 `HUAWEI-L2IF-MIB` 原文核：这张表是 `hwL2IfTable`，`INDEX { hwL2IfPortNum }`，
  而 `hwL2IfPortNum` 的 DESCRIPTION 是 *"Number of layer2 interface port"* → **二层接口号 → ifIndex**，
  **与 `dot1dBasePortIfIndex`（桥端口号 → ifIndex）不是一回事，不能当同一张表比对**。
  `hwL2IfPortNum` 还是 `not-accessible` 的索引列（agent 不供实例，与 `hwdbDynFdbMac` 同一个坑）。
- **2026-10-15 11:17:13** **索引形态：3 台全是 9 段**（`MAC6 + VLAN + 1 + 48`，VSI 名恒为 `'0'`），
  **8 段形态（空 VSI 名）本轮没有复现** —— 那仍是**另一台设备上的旧证据**，
  **不能写成「两种形态都已验证」**。扩到全量之前建议补一条 8 段的样本。

### 56813 真机样本采集计划（只读）：把「离线跳过」和「失败」分成两类（`test/2026-10-15-56813-sampling/NOTES.md`）

- **2026-10-15 11:07:22** **新增 56813 采样计划。** 目的是把「56813 照抄 2011 布局」这条
  **推断**（现有证据仅 5 条样本、且全在同一台 `.27`）推到多台多固件实测，**或证伪它**。
  判据写成 6 条可证伪断言（J1–J4 逐行对拍、J5 `completed`、`J6 `crossed_mid_walk`==0），
  **不靠人眼看**；其中 **J4（端口映射列逐值比对）是当前最大空白**——
  56813 那列从未验过，全网只有 3 次「行数一致」，而**行数一致 ≠ 值一致**。
- **2026-10-15 11:07:22** **★ 采样结果分三态，`skipped` 不等于失败**（用户已说明网内设备会临时不在线）：
  `ok` / `partial`（读到但没走完，**不参与结论**，因为残表 ≠ 整表）/ `skipped`。
  **`skipped` 的原因必须枚举**，且 **`auth_error` 单独拎出来算「失败」而不是「跳过」**——
  **把自己的 bug 记成设备的错，是本仓库反复犯的错**（AGENTS 铁律：先查探针再判设备）。
  报告必须单列「本轮跳过 N 台」，**不允许只报成功的那部分**。
- **2026-10-15 11:07:22** **三条只读纪律写进计划**：
  ① 不发任何 SET、不开 SSH、不需要 `write_community`；
  ② **不写数据库、不调 `probe-mac-source`**（那个端点会写 `mac_source_checked_at`，采样不该留这种痕迹）；
  ③ **不复用旧脚本的私有 walk**（`dump_56813.py` 自己写了一份 GETNEXT walk，违反
  「SNMP walk 只有一份实现」），一律用 `snmp_walk.py::walk_column()`，逐表差异用 `method` 表达。
  凭证从 **`credential_profiles` 档案现解**，不读 `switches` 上的解析快照（快照可能过期）。
- **2026-10-15 11:07:22** 顺带记一个**采样有效性**的硬要求：同台各列的读取间隔目标 < 2 秒，
  **超过 10 秒的样本标 `stale`** —— MAC 老化是 300 秒，**间隔过长时老化造成的差异会被误读成
  「布局不同」**。写动作有 running config 哈希可校验，**读出来的差异没有这种自带校验**，
  所以读的时间窗要自己管。

### 补上 `IF-MIB` 之后，查出本轮最严重的一条：`ROOTS` 里的 `ifMIB` 常量是错的（`test/2026-10-15-oid-closure/fetch_ietf_mibs.py`）

- **2026-10-15 10:55:34** **★ `resolve_oids.py` 的 `ROOTS` 里 `"ifMIB": "1.3.6.1.2.1.2"` 是错的**——
  **那是 `interfaces` 的值**，而 `IF-MIB`（RFC 2863）原文第 51 行写的是
  `ifMIB … ::= { mib-2 31 }`，即 **`1.3.6.1.2.1.31`**。
  后果不是「某条 OID 查不到」，而是 **整棵 ifX 子树被挪到 ifTable 底下**：
  `ifName` 被解成 `1.3.6.1.2.1.2.1.1.1.1`（`ifTable` 的第 12 列），
  而产品真正用的是 `1.3.6.1.2.1.31.1.1.1.1`（`ifXTable` 的第 1 列）。
  **两者都不是「读不到」，而是读得出一个错的**——**比查不到更坏**：
  「查不到」会进例外表被人看见，「读得出错的」会一路用到设备上。
  处理：删掉这条常量（改由原文解析），并新增
  `test_the_roots_constants_agree_with_the_bundled_originals` 逐条比「常量 vs 原文」，
  **比不了的必须写出具体理由**（`UNCOMPARABLE_ROOTS`），**新增 `ROOTS` 条目而不归类会失败**。
- **2026-10-15 10:55:34** **它为什么一直没被发现：`IF-MIB` 当时根本没落盘**，
  没有任何对象要从 `ifMIB` 这条链上解析，那个错值永远走不到。
  而 `ROOTS` 上面那句注释「已对着原文核过」**当时是假的**——**没有原文可核，那句话就不该写**。
  **教训不是「以后小心点」，而是「没核过的事不要写成核过了」**：
  注释里的断言如果不成立，**挡住的是别人去查**。这段已写进 `resolve_oids.py` 的注释里。
- **2026-10-15 10:55:34** **本轮补进 `vendor/mibs/huawei/` 的三份原文**（`git ls-tree` 确认此前没有）：
  `IF-MIB`（**RFC 2863** 正文抽取，只剔除分页页眉页脚 77 行，其余逐行原样）、
  `IANAifType-MIB` 与 `IANA-ADDRESS-FAMILY-NUMBERS-MIB`（**IANA 注册表**，直连下载、按字节原样存，
  其中后者上游就是 CRLF，照存不归一）。
  **为什么不用 netdisco-mibs**：这台机器上 `raw.githubusercontent.com` DNS 解析失败、
  `codeload.github.com` 超时，**而 IEEE / IETF / IANA 是一手来源，权威性高于任何转存**。
  取得脚本 `fetch_ietf_mibs.py` 打印每个文件的 URL 与 sha256，可复算。
- **2026-10-15 10:55:34** **`ifName`（`1.3.6.1.2.1.31.1.1.1.1`）从「无原文已登记」变成「原文可核（IF-MIB）」**，
  `ifOperStatus` / `ifIndex` / `ifDescr` 的依据**也从 1990 年代的 `RFC1213-MIB` 升到了 2000 年的 `IF-MIB`**
  ——这是补原文的实质收益，不只是多几行可查。
  **但 ARP 的 `ipNetToMediaPhysAddress` 仍在老 MIB 上**（属 IP-MIB，IP-MIB 没落盘），
  所以 `SOURCE_CAVEATS` 的 `RFC1213-MIB` 条目**必须留着**——
  **别因为「大部分升级了」就把整条 caveat 删掉，那是把还存在的问题一起洗掉。**
  例外表因此从 4 条降到 **3 条，全部是 56813**（没有公开 MIB，永远关不掉）。**单测 178 → 182。**
- **2026-10-15 10:55:34** **更正上一条里的两个错误结论（不是补充，是撤销）**：
  ① 上一条写「`LLDP-MIB` 的 `IMPORTS` 依赖 `RMON2-MIB` 与 `IANA-ADDRESS-FAMILY-NUMBERS-MIB`，
  **两者都不在 `vendor/mibs`**」——**`RMON2-MIB` 早就在仓库里**
  （`git ls-tree HEAD vendor/mibs/huawei/` 里有），**真正缺的只有 `IANA-ADDRESS-FAMILY-NUMBERS-MIB`，现已补上**。
  **错因**：我查了 PySNMP 的 mibs 目录与 `check_closure` 的缺失列表（列的是 `RMON-MIB`，不是 `RMON2-MIB`），
  就断定「没落盘」，**却从来没列过 `vendor/mibs/huawei` 目录**——
  **验证成本只有一条命令，而我没跑。这与本仓库记过五次的那类错误同形。**
  为此还在 rfc-editor / IANA / Observium 白找了一轮 RMON2-MIB（地址都留在 `RMON2_PROBED` 里留痕）。
  ② 上一条把「PySNMP 加载不了 LLDP-MIB」归因于缺 `RMON2-MIB`——**归因也错了**，见下条。
- **2026-10-15 10:55:34** **★ 顺带实测出一个一直写在文档里的错误结论：「PySNMP 能加载 `vendor/mibs`」。**
  `pysnmp==7.1.30` 里 `builder.SOURCE_SUFFIXES == ['.py', '.pyw']`——
  **它只认 Python 写的 MIB 模块**，而本目录是**无后缀的纯文本原文**。
  三步实测：`MibViewController()` 无参会 `TypeError`（必须传 `mibBuilder`）；
  `builder.add_mibdir` **不存在**（那是 pysnmp 4/5 的 API）；
  改用正确的 `add_mib_sources(DirMibSource(...))` 后 `load_modules()` **不抛错但是假成功**——
  `mibSymbols` 里只有它自带的 34 个模块，我们的文件一个都没进，
  逐个 `load_module('LLDP-MIB')` 报 `MibNotFoundError: MIB file "LLDP-MIB.py[co]" not found`。
  **`README.md` 的加载示例已按实测重写**，并加
  `test_pysnmp_cannot_load_these_text_mibs_and_the_readme_says_so` 盯着（后缀要求变了测试会红）。
  **「不抛错」不等于「加载了」**——这一条与「`completed=True` 不等于走完了表」是同一类陷阱。
  **「IMPORTS 齐不齐」与「能不能加载」是两件事，混成一句就两头都错。**
- **2026-10-15 10:55:34** `LLDP-MIB` 的「不声称字节级相同」保留意见**撤销**：
  后来直连重下并比 sha256，**与先前经取回通路落盘的那份完全一致**（`f6f6d1f00632bfcc…`，77,317 字节）。
- **2026-10-15 10:55:34** **一度取来又删掉的一份**：`RMON-MIB`（RFC 1757，**1995 年、已被 RFC 2819 取代**）。
  当时的推断是「`IF-MIB` 的 `ifXTable` 锚在 `rmon` 上」，**回到原文才发现 ifX 链用的是 `ifMIB`**，
  同一份文件就够。**删掉而不是留着「说不定以后用得上」**——
  留着它会让有人照着 1995 年的语义读 RMON 对象。

### 补上 LLDP-MIB 原文：三条 LLDP OID 从「无原文已登记」变成「原文可核」（`vendor/mibs/huawei/LLDP-MIB`）

- **2026-10-15 10:12:56** **★ 取到了 IEEE Std 802.1AB-2005 的 LLDP-MIB 原文并落盘，
  `check_oid_sources.py` 里那三条 LLDP 从例外表移到「原文可核」。**
  上一条记「原文取不到」是**只试了两个来源就下的结论**：`raw.githubusercontent.com` 与
  `pysnmp` 自带的 MIB 集合都不通/没有，但 **`www.ieee802.org` 一直是通的**——
  从它的 MIB 模块清单页（`https://1.ieee802.org/mib-modules/`）找到确切路径
  `…/MIBs/LLDP-MIB-200505060000Z.mib`（= 802.1AB-2005 §12.1，2005-05-06 版），
  取到 77,317 字节 / 2,033 行 / LF，**该页明写 *"Users may freely reproduce the MIB modules"*，
  转载无授权障碍**。
  **落盘不等于完事**，随后补做三项核对，用项目自己的解析器（`resolve_oids.py`）
  逐列从原文解出 OID，九列全部等于 `1.0.8802.1.1.2.1.4.1.1.<列号>`——
  **列号从此不再是反推的**。按错口径读会拿到 `lldpRemChassisIdSubtype` 的枚举 1–7，
  **而 1–7 完全可以是一个合法的端口号，不报任何错**，这种错只有原文能挡。
- **2026-10-15 10:12:56** **★ 查出一条必须说清的保留意见：LLDP 根 `1.0.8802.1.1.2`
  来自 `ROOTS` 常量表，不是从这份原文解出来的。**
  文件里 `lldpMIB` 的定义是 `::= { iso std(0) iso8802(8802) ieee802dot1(1) ieee802dot1mibs(1) 2 }`，
  整条赋值跨行且含 `名字(数字)` 写法，`resolve_oids.py` 的 `DEF_LINE` / `NAME_ONLY` 都不匹配，
  于是 `resolve("lldpMIB")` 走的是 `ROOTS` 的短路分支。**叶子列（`lldpRemPortId` 等）才是原文的。**
  处理方式**不是含糊过去，而是把两边钉在一起**：
  `test_lldp_columns.py::test_the_root_anchor_is_pinned_to_the_original_text_and_the_roots_table`
  断言原文锚点文本一字不变、且与 `ROOTS` 的值一致；`resolve_oids.py` 里也记了补齐方式。
  **说清这点，才不会把「可核」读成「每个数字都翻了 MIB 那一行」。**
- **2026-10-15 10:12:56** **PySNMP 仍然加载不了这份 LLDP-MIB，而这不是实现障碍。**
  它的 `IMPORTS` 依赖 `RMON2-MIB`（`TimeFilter`）与 `IANA-ADDRESS-FAMILY-NUMBERS-MIB`，
  **两者都不在 `vendor/mibs`、PySNMP 也没自带**（`SNMP-FRAMEWORK-MIB` / `SNMPv2-CONF` 自带）。
  本仓库解析器不关心 IMPORTS，**且采集代码走数字 OID、不加载 MIB**（§1.6 对 MIB 的用途只有「解索引布局」），
  **所以不影响实现**；但别把「目录里有原文」读成「能加载」。
- **2026-10-15 10:12:56** **例外表从「记一笔」升级为「哪些缺口还能补」的登记表。**
  剩下的四条例外按能不能补分开：**IF-MIB 只差一个文件**（IETF 公有领域，netdisco-mibs `rfc/` 有），
  所以理由里**必须写清补齐办法**；**56813 那三条没有公开 MIB，永远关不掉**，
  理由里**不许写一个做不到的补齐办法**。新增
  `test_each_remaining_exception_says_how_to_close_it` 同时守这两头——
  **把「没法关」说成「能补」和把「能补」写成「没法补」一样有害**：
  前者会让人一直等一个不会来的东西，后者会让人不再去补那个只需一个文件的口子。
  另把 `test_the_lldp_columns_…` 的方向掉头：原文落盘后断言它**必须**可核，
  **这样原文被删或移位时会红**，而不是让代码继续拿反推的列号去读设备。
  **单测 174 → 178**（`test_lldp_columns.py` 8 → 10 项，`test_oid_sources.py` 7 → 10 项）。
- **2026-10-15 10:12:56** **更正本节前几批时间戳：其中三条是编的。**
  我先前写进本节的 `11:06:33` / `10:41:15` / `10:18:53` **都晚于当时的系统时钟**
  （`Get-Date` 读到 10:10），即**没取时钟就填了数**——正是 AGENTS.md 禁止的编造。
  已按各条目所述改动的**文件 `LastWriteTime`** 回填，并在条目里标出回填依据
  （`probe_lldp_encoding.py` / `check_oid_sources.py` / `sql/dm8/002_legacy_fk.sql`）。
  **为什么值得单独记一条**：这种错比结论错更难被发现，因为它在文档里看着完全正常。
  回填依据留在 `test/2026-10-15-oid-closure/backfill_changelog_timestamps.py` 里，可复算。
- **2026-10-15 10:12:56** 顺带修正 `test/2026-10-15-oid-closure/NOTES.md` 里自己数错的一张表：
  原写「原文可核 14 / 例外 6」（合计 21），而检查器扫的是 **20 条**，LLDP 落盘前的正确拆分是
  **12 / 1 / 7**。**14/6 是我数错的，不是数据变了**——表格是照抄上一版印象写的，没回头看检查器输出。
  现在三个数字都能由检查器末行汇总直接对上。

### LLDP 列号与 IEEE 802.1AB-2005 交叉印证，顺带查出 `lldpRemPortId` 有三行不可识别（`test/2026-10-15-oid-closure/`）

- **2026-10-15 09:53:19**（时间戳回填：按`probe_lldp_encoding.py` 的写入时刻） **A6 当初用「可证伪判据」反推的 LLDP 列号，九条全部与标准一致。**
  对照 IEEE Std 802.1AB-2005（LLDP-MIB §12.1，2005-05-06 版）的 `lldpRemEntry` 逐条比对：
  **PortId = 列 7**、**sysName = 列 9**、**列 1/2/3 是 `not-accessible` 的索引**（与真机 `rows=0` 吻合）、
  列 4 是 `lldpRemChassisIdSubtype`（1–7 枚举，实测值确实落在 1..7）。
  **这次印证同时给 A6 的方法背了书**：没有原文时用「判据可被证伪」的方式反推，推对了；
  而同一份文档里那句**凭列序**推的「PortId=4」推错了——**差别不在运气，在判据**。
  比对表与四个独立来源见 `lldp_columns_crosscheck.md`；新增 `backend/tests/test_lldp_columns.py`（8 项，
  **单测 166 → 174**）把这件事钉住，其中一条专门断言**那条错误结论仍留在证据里**
  （`v7_claimed_portid_col == 4`）——**删掉它，下一个人会重推一遍、再错一遍，而没人知道曾经错过**。
- **2026-10-15 09:53:19**（时间戳回填：按`probe_lldp_encoding.py` 的写入时刻） **★ 顺带查出一件新的事：`lldpRemPortId`（列 7）的值有三行不可识别。**
  真机取样 16 行里 13 行是正常接口名，3 行不是（`.27` 的 `\x00+g\xcf$R`、`111` 的 `` `\xcf\x84\x83\x08j ``、
  `362` 的 `4syj)g`）；**同一台设备上另一行却是正常接口名**，所以不是「这台整体用了某种编码」。
  **我第一版猜这是「UTF-8 被按 latin-1 解读」——被证伪了**：`probe_lldp_encoding.py` 对
  `utf-8` / `gbk` / `gb18030` / `big5` / `shift_jis` / `cp1252` 逐条试，**0/3 能解出中文**，
  **靠重解码救不回来**。
  **因此 V7 §十二 新增一条实现约束**：列 7 的值**必须做形态校验**，只接受形如 `GE0/0/8` 的值，
  其余标「未识别」并计入「读得到但认不出」那一类——**否则台账里会出现 `邻居端口 = "\x00+g\xcf$R"`
  这种记录，而它既不报错也没法排查**。**判据只能是「形态不像」，不能是「含非 ASCII」**——
  `4syj)g` 是纯可打印 ASCII，一样是坏值（我第一版就是这么写错的，被自己的断言抓住）。
  **与 §十二 另一条不要混**：未纳管设备 sysName 的乱码是**另一码事**，那批确实像编码往返问题。
- **2026-10-15 09:53:19**（时间戳回填：按`probe_lldp_encoding.py` 的写入时刻） **本条写的是「原文文件仍然没拿到」——当晚就被推翻，见下一节。** 保留原判断是为了留痕：当时试过 `raw.githubusercontent.com`（无法解析）与 `pysnmp` 自带的 MIB 集合（没有 LLDP-MIB），**只凭这两条就写「取不到」是不够的**——实际上 `www.ieee802.org` 一直是通的，**没试到它就下结论，等于把「我没找到」写成「不存在」**。

### OID 原文可核性核对：把「哪些数字查不到出处」做成检查与单测（`test/2026-10-15-oid-closure/`）

- **2026-10-15 10:04:28**（时间戳回填：按`check_oid_sources.py` 的写入时刻） **新增 `check_oid_sources.py` 与 `backend/tests/test_oid_sources.py`（7 项，**单测 159 → 166**）。**
  **为什么要有这一步**：§1.6 给 MIB 的用途只有一条——**解索引布局**，查不到就只能靠记忆或实测反推，
  而这个仓库已经因此栽过五次（`hwL2IfPortIfIndex` / `dot1dTpPort` / `dot1dBasePortTable` /
  ARP 的 MAC 列 / LLDP 列号）。检查器把产品用到的每个 OID 分成三档
  **原文可核 / 常量依据 / 无原文已登记**，**退出码非零即闸**——新加一个 OID 既没原文也没登记理由就会红。
  **逐条查完的结论：20 个 OID 里 14 个原文可核、1 个只有常量依据、6 个已登记例外、0 个未登记。**
- **2026-10-15 10:04:28**（时间戳回填：按`check_oid_sources.py` 的写入时刻） **★ 更正上一轮口头判断：缺的 MIB 不是三个，是三处，且我说的 IF-MIB / IP-MIB / SNMPv2-MIB 大半不成立。**
  目录里有 **`RFC1213-MIB`**，它逐字定义了 `ifOperStatus`、`ipNetToMediaPhysAddress`、
  `sysName`、`sysDescr`、`sysObjectID`——这五个**能查到出处**。**真正缺原文的只有：**
  ① **LLDP-MIB 整份没落盘**（3 列受影响，**最要紧**：§十二 的列号全靠实测反推，
  A6 已把列 4 当成 `lldpRemPortId`（真身列 7），而**按错口径读不报任何错**，
  拿到的是 1–7 的枚举值、看起来像一个合法端口号）；
  ② `ifXTable` 的 `ifName`（RFC1213 没有 ifXTable）；
  ③ **企业号 56813 没有公开 MIB**（全网 50/76 台走这棵，第②级 FDB 与端口映射两条链都压在这个推断上）。
- **2026-10-15 10:04:28**（时间戳回填：按`check_oid_sources.py` 的写入时刻） **把「可核 ≠ 已验证」写进输出，这是这个检查真正的价值。**
  来自 `RFC1213-MIB` 的那几条单独打上警告：**老 MIB 给出的是 1990 年代的定义，
  不等于设备现在的实现**——接口表与 ARP 恰恰是实测出与教科书有出入的地方
  （VLAN>255 被静默丢弃、6 字节 MAC 的原始字节值）。没有这一层，「可核」会被读成「已验证」。
  同理，`1.3.6.1.4.1.2011` 标成「**常量依据**」而不是「原文可核」：原文里没有这个条目，
  依据只是 `resolve_oids.py` 的 `ROOTS` 常量表——AGENTS.md 要求 OID 必须对着原文核。
- **2026-10-15 10:04:28**（时间戳回填：按`check_oid_sources.py` 的写入时刻） **写检查器时踩到并已修：一个 bug 差点凭空给企业号发通行证。**
  `strip_instance` 剥「末尾任意数字段」，于是 `1.3.6.1.4.1.56813` 被剥成 `enterprises`、
  判成「原文可核」——**企业号是注册编号，不是实例下标**。现在只允许剥 `.0`，
  并加单测 `test_an_enterprise_number_is_never_treated_as_an_instance` 守住。
  另两处也一并收紧了：收集规则原先把 `127.0.0.1`（IP）和 `5.25.42.2.1.3.1.4`（拼接后缀）
  也当成 OID，凭空多出 6 条「未登记」；例外表原先只写名字不写理由，现由
  `test_every_exception_carries_a_reason_not_just_a_name` 拦住。
  解析器**复用** `test/2026-10-13-measure-plan/resolve_oids.py` 而不复写——
  那套排版适配是踩着坑调出来的，抄第二份迟早走散。

### D2 回写：V7 §15.1 的 V600 两格拆开写，顺带订正三个数字（缺口清单 D2）

- **2026-10-15 09:52:40** **「CLI 样本（V600）｜未取得」已改为已取得，并把「模板解析通过」拆成两格。**
  V7 §15.1 现在分别写：**样本**已取得（15,560 字符 / 215 行 / **206 条** / VLAN 179(183)·180(13)·241(10) /
  出接口 16 个）+ 对账 **205/205 全部吻合**（占老化窗口 0.8%）；**模板解析**则是
  **V200 通过 / V600 不通过**（表头多 4 行、列名与数据行多 `Age`、结尾 `Total items: 206`
  而模板只认 `Total items displayed = 416`；按 §4.3 **407 现阶段不得走 CLI 回退**）。
  **为什么要拆格**：原来「CLI 模板（ntc-templates）解析｜通过」那一格的 416 条是 **V200** 的数字，
  与 V600 那一行并排读会得出「V600 也通过了」，**而 V600 恰恰是解析失败的那一份**——
  照那个解读会直接放行一台不该走 CLI 回退的设备。表后补了一句防合并解读的话。
- **2026-10-15 09:52:40** **顺带订正三个数字，并说清 205 与 206 差一条的成因。**
  ① 条数 **206** 不是 209 —— 设备自报 `Total items: 206` 与原文可解析数据行一致，
  **两边对齐说明当初是数错了**；② 出接口 **16 个**，不是「16 接入口 + 1 个 10GE」（那是 17）；
  ③ **对账的 205 与文件的 206 不是同一份数据**：`reconcile_v600_fixed.py` 的 CLI 侧是
  **另一次实时抓取**（`cli_raw` 来自 SSH 现读，不是读那个文件），差的一条是两次抓取之间 MAC 进出
  （该机 Age 上限 942733 秒，条目在缓慢变动）。**不写清就会被当成覆盖缺口**——
  而那正是 `measure-plan/NOTES.md` §1.8 当初误判、并已被推翻的归因。
  三处订正同时写回 `test/2026-10-13-measure-plan/NOTES.md` §1.6.6。

### D1b 验证：002 / 007 / 004~007 串跑全过，并查出 002 描述的目标库在 git 里不存在（`test/2026-10-15-offline-fixtures/`）

- **2026-10-15 09:36:53**（时间戳回填：按`sql/dm8/002_legacy_fk.sql` 的写入时刻） **旧库升级路径上的迁移脚本至此全部验过**：003（上一条，硬语法错误已修）、
  **002**、**007**，以及 **003→004→005→006→007 串跑**。三个场景断言全过：
  002 执行前「删父记录成功、子记录跟着没」（CASCADE），跑完之后被 `[CODE:-6607] 违反参考约束` 挡住；
  007 的 `snmp_engine_id VARCHAR(128)` 建出、存量行 NULL、脚本自带的核查 `SELECT` 可跑；
  串跑后 26 张表、六个相关列都在、`mac_source='snmp_l2mam'` 能写进 005 放宽后的 `CHECK`。
  新增共用件 `legacy_harness.py` 与场景脚本 `run_legacy_002_007.py`（`--cleanup` 清遗留临时用户）。
- **2026-10-15 09:36:53**（时间戳回填：按`sql/dm8/002_legacy_fk.sql` 的写入时刻） **★ 两条关于 002 的实测结论，已写进 `002_legacy_fk.sql` 的注释与 V7 §15.6。**
  ① **原样执行就生效，注释里「先手工 DROP 再 ADD」并不必要**：达梦的 `ADD CONSTRAINT` 是
  **替换**同列旧外键而不是并存——条数 **1 → 1**，名字从自动生成的 `CONSxxxxxx` 变成脚本指定的
  `CONFIG_BACKUPS_SWITCH_ID_FKEY`，规则 `CASCADE` → `NO ACTION`。保留那条手工 DROP 是为了兼容
  「库里有多条外键」的库。② **002 描述的那个库状态在 git 里根本不存在**：
  `001_schema.sql` 的第一个提交（`117f003`）里 `config_backups` / `task_runs` 就已经是 `RESTRICT`。
  **所以它一直没有可复现的目标库，也就没有执行记录——与 003 同一种病：没有受害者就没有人踩到。**
  验证用的 CASCADE 形态是合成的（`make_legacy_fk_cascade.py` → `legacy_001_fk_cascade.sql`，
  只把那 3 处 RESTRICT 换成 CASCADE，文件头写明不要拿去建库）。
- **2026-10-15 09:36:53**（时间戳回填：按`sql/dm8/002_legacy_fk.sql` 的写入时刻） **本轮自己犯的四个错，其中一个差点把假的达梦缺陷写进文档。**
  ① **取错了旧库快照**：第一次跑场景 A 时按 `USER_CONSTRAINTS.DELETE_RULE` 看到的是 `NO ACTION`
  而不是 `CASCADE`，于是判成「达梦不认 `ON DELETE CASCADE`」并改了断言；真相是
  `117f003` 那版快照里 `config_backups` **已经是 RESTRICT**——**同一批输出里就摆着这个事实，
  却没回头核对**。**元数据本身可信，错的是把它当成了「设备事实」。**
  ② **拿「外键条数」当判据**：我断言「条数没增加 = 旧约束还在 = 行为没变」，而真实行为是
  **替换**、行为确实变了——**行为验证早就是对的，是元数据判据把我带偏**。
  ③ `COMMIT` 被当成只读语句去 `fetchall()`，SQLAlchemy 对不返回行的语句会关掉结果集
  → `ResourceClosedError`（harness 里已把 `COMMIT` 单列）。
  ④ 在 PowerShell 里用内联 Python 处理中文多行字符串，引号被吃掉 → `SyntaxError`；
  **中文 + 多行一律写成 `.py` 文件再跑**。
  另给 002 / 007 补了静态断言（约束名固定、都必须是 `RESTRICT`、`007` **不许出现 `UPDATE`**——
  回填要逐台连设备读 SNMP，塞进 `.sql` 会让「执行这条脚本」静默变成「对全网发一轮 SNMP」）。

### 离线夹具：把真机证据整理成 `backend/tests/fixtures/` 下可被测试引用的 9 份夹具（`test/2026-10-15-offline-fixtures/`）

- **2026-10-15 09:07:45** **新增 `backend/tests/fixtures/`（9 份 JSON + README）与 `backend/tests/test_fixtures.py`（29 项自检，**单测 125 → 154 全绿**）。**
  **为什么要有这一步**：仓库里的真机数据都是各探针脚本自带的 JSON，形态不统一（完整 `data` /
  只有 `head`+`tail` / 只有 `rows`），字段也不齐，**能当证据读、不能被测试引用**；
  而取数阶梯的四级、端口映射、结算层的轮次判据都需要可复现的样本。整理时统一加四个判据字段
  `completed` / `stop_reason` / `method` / `oid_base`——**省掉任何一个，「残表」与「整表」就重新长得一样**，
  这个形状本仓库已经吃过两次亏（V7 §4.3.1、§4.3.3）。每份夹具都带 `source.kind`
  （`device_observed` / `synthetic` / `mixed`），**合成件不许冒充真机**。
- **2026-10-15 09:07:45** **补上了三块此前根本没有的离线证据**：
  ① **两棵私有子树的完整一表**——`.27` 上 56813 那棵只落盘了 5 条 head/tail（50/76 台在用这棵），
  现在有 416 行的回归夹具，**index 是重编码的、布局由那 5 条真机样本证明同构**；
  ② **同一设备连续 8 轮的 MAC 序列**——A4 的 `column_rows` 只存行数（111 的 2011 列是 `[397, 398]`，
  看得到行数变了却看不到是哪些 MAC 变了），而 `miss_rounds` / `mac_flap` / 级联清除的判据全是
  「某个 MAC 在第几轮进出」；③ **`completed=False` 的残表样本**（超时 / `authorizationError` /
  row_cap 三种成因）——现网记录里**一个都没有**，而「残表当整表」已经造成过一次凭空捏造的
  「设备少报 17 条 MAC」。
- **2026-10-15 09:07:45** **顺带订正一处数字与一处标签错（两条都写进了夹具与 README）。**
  ① `test/2026-10-13-measure-plan/NOTES.md` §1.6.6 记的「209 条」**应为 206 条**：
  原文可解析数据行 206 行、设备自报 `Total items: 206`，**两边一致 → 是当初数错了，
  不是设备少报 3 条**。② `1.3.6.1.4.1.2011/56813.5.25.42.2.1.3.1.4` 是**端口列 `hwdbDynFdbPort`，
  不是 MAC 列**（`checks.py:79` 是对的）；`private_trees.json` 的段名 `mac` 与
  `b1_b4_retry.py:20` 的注释都写错了——真机样本值是 `7` / `54` 这类 ifIndex 可直接判定。
  **本仓库第二次同款标签错**（第一次见 `2026-10-14-a-class-test-plan/NOTES.md` §十.4，
  同样是靠读代码常量才发现）。两处都已加单测守着。
- **2026-10-15 09:07:45** **发现 `test/2026-10-14-a-class-test-plan/a4_fleet_p95.json` 的工作区副本是坏的，
  已还原（`repair_a4_labels.py`）——但要说清方向：是**工作区坏了，仓库里没坏**。**
  现象：工作区那份的中文列名是编码往返错误导致的乱码、整份文件是 CRLF（19215 个 CR），
  而 `git show HEAD:` 取出来的**仓库版本标签完全正常、行尾也是 LF**，
  还原后 `工作区字节 == 提交字节`（逐字节相等，`git diff` 为空）。
  **成因与 AGENTS.md 那条坑同源**：`.gitattributes` 只保证**入库**归一化，
  工作区里任何一次整块改写（PowerShell / GBK 控制台 / 某个 IDE）都可能把一份好文件写坏，
  而 git 只按入库时的规则比较，于是**看起来只是 `M`，看不出坏在哪**。
  **为什么现在要处理**：A3 负载仿真要读这份数据，乱码标签会让按列名取值的脚本**静默取空**。
  **修复方法留了痕**：标签不是丢了而是错了（U+FFFD 计数为 0，ASCII 部分完好），
  正确标签的权威来源是脚本常量 `TIER_COLUMNS` / `AFTER_TIER`；
  匹配用**最长记号优先**（`Q-BRIDGE` 里也含 `BRIDGE`，按「恰好命中一个」判会贴错列，
  而**贴错之后数字还各自成立**，比没贴更难发现）；核完阶梯分布 22 / 50 / 4 + 1 台无样本，
  与 §十五 一致。

### D1 验证：查出 `003_credentials.sql` 的硬语法错误，脚本已修（缺口清单 D1）

- **2026-10-15 09:31:08** **★ `003_credentials.sql` 原来根本跑不起来，D1 验证查出了这处硬语法错误，脚本已修。**
  达梦拒绝在 `ALTER TABLE … ADD COLUMN` 里同时建立引用约束：
  `[CODE:-2751] 增加列时不允许同时建立引用约束`。
  原写法 `ADD COLUMN snmp_profile_id BIGINT REFERENCES credential_profiles(id) ON DELETE RESTRICT`
  拆成 `ADD COLUMN` + `ADD CONSTRAINT … FOREIGN KEY … ON DELETE RESTRICT` 两句后正常，
  **语义不变**（两个外键仍是 `RESTRICT`）。**与空库脚本的写法差异不是笔误**：
  `001_schema.sql` 把这两个外键写在 `CREATE TABLE` 内部是合法的，受限的只是 `ALTER TABLE … ADD COLUMN`。
  **为什么这一项拖到今天**：开发库走「`DROP … CASCADE` 后重跑 `001_schema.sql`」的重建路线，
  **不需要这个脚本——没有受害者就不会有人踩到**；真要升级的第一个旧库用户才是受害者，
  而升级脚本的坏处是**沉默的**（中途失败、库停在半升级状态）。
  验证方式：用 `git 117f003` 的 **25 表版快照**复刻出旧库形态（新增
  `test/2026-10-15-offline-fixtures/legacy_001_schema_25tables.sql`，文件头写明不要用它建库），
  再原样跑 `003_credentials.sql`。**断言全过**：26 张表、`switches` 23 + 5 列、
  **存量行原值未动且新列为 NULL**、被 `switches` 引用时 `DELETE credential_profiles` 被 `RESTRICT` 挡住、
  临时用户已删除。已回写 V7 §15.6 与 §18；新增
  `backend/tests/test_dm.py::MigrationScriptTests` **4 条静态断言**钉住这个形态
  （`ADD COLUMN` 里不许带 `REFERENCES`、两个外键各自一句、先列后约束、空库不要执行的注释不许被删）。
  **这类断言不需要连库**：写法本身不被接受，连不连库都得拦住。
- **2026-10-15 09:31:08** **更正本次自己的一处误判：「本机没有达梦客户端」是错的。**
  `backend/.venv` 里就有 `dmPython.cp314-win_amd64.pyd` 与全部 DM 客户端 dll（随 `dmpython-2.5.38` wheel 安装），
  真实原因是**方言没注册**：`dm+dmPython://` 靠 `netpulse.dm_dialect` 里的
  `registry.register("dm.dmPython", ...)` 注册，不显式 `import netpulse.dm_dialect`
  就报 `Can't load plugin: sqlalchemy.dialects:dm.dmPython`——
  **一个「缺依赖」的报错，实际是自己少写了一行 import**。另外两条同批踩到：
  `USER_TAB_COLUMNS` 必须按**大写**表名查（达梦折叠标识符，小写名返回 0 行，
  而 0 行看起来像「这张表没有列」）；达梦**没有 `DROP SCHEMA … CASCADE`**（`-2506`），
  要用 `DROP USER … CASCADE`，中断留下的临时用户由脚本的 `--cleanup` 清——
  **清理是这一步的责任，不是别人的**。

### 复核 `test/2026-10-14-gap-list/NOTES.md`：A 类九项按实测重判，补入 8 项「清单漏收」的缺口

- **2026-10-15 08:46:22** **这份缺口清单的 A 类表与证据脱节了，现已订正。** 清单写于 10-14 上午，
  而 **A4 / A6 / A8 / A9 四项当天下午（17:00–18:10）就已执行完毕**，当时只同步了 C5 那一行。
  本次按 `test/2026-10-14-a-class-test-plan/NOTES.md` §十/§十一/§十二逐项重判：**完成 5**
  （A1 定性、A4、A6、A8 主体、A9）、**永久接受 3**（A2、A5、A7）、**还剩 2 项可做**
  （A3 负载仿真、A4′ 放宽超时后重跑）——**剩下这两项都不依赖设备，断连不影响**。
  **为什么必须改**：这份清单是断连后唯一的缺口台账，A 类表停在「.27 一台补不了」会让后续开发
  误以为 P95、拓扑、SNMPv3、SET 四项都还没数据，从而重复排真机窗口——而窗口已经关了。
- **2026-10-15 08:46:22** **同时更正四条容易读反的结论。** ① **A9 的 SET 失败原因是 VACM 只给了
  `read-view`、与凭证对错无关**（`write_community` 为空、auth/priv 全对都推不出 SET 可用），
  故 `enforce` **只能走 CLI，Netmiko 是常态路径不是异常分支**。② **A4 的 `Load(P=60)=17.962` 是下界，
  据此判「未通过」、不给建议副本数**：4 秒硬超时作废的是慢轮（1540 轮作废 108 轮 = 7.0%），
  「满 20 轮」又是选择偏差（53 台满轮口径 `ΣT_p95` 只有全量 76 台的 23.7%）。
  ③ **C1 不是「还没跑」而是「10-13 跑过且为负」**：锁定版 `huawei_vrp_display_mac-address`
  吃不下 V600（表头多 4 行、列名与数据行多 `Age`、结尾是 `Total items: 209`），
  按 §4.3 **407 现阶段不得走 CLI 回退**；剩下的不是待跑的测试而是决策题（库锁定、不能改
  `site-packages`），且 `snmp_source.py:18` 的守卫措辞已过期。④ **A1 的性质反转**：
  不是「这批固件没实现 `dot1qTpFdbPort`」，而是**实装了但表不收敛**（75/75 落点在 `…17.7` 内），
  所以第①级在阶梯里**恒返回「成功的空表」**。
- **2026-10-15 08:46:22** **补入 E 类八项：V7 里明写「未测 / 待补」、但清单没收进来的缺口。**
  非法 MAC 跳过（且 `mac.py` 的 `normalize_mac` 是抛异常，「跳过一条继续」的语义**根本还没实现**，
  所以它是 C2 的验收项而不是待跑测试）、空表的 walk 时长、N 台批量登记的实际耗时分布、
  **CLI 回退设备的 `T`**（A4 阶梯命中 0/22/50/4，**没有一台走 CLI**；10-13 那批标成 `cli` 的
  18.4 秒已被证伪是误标，不能再引用）、`port access vlan` 实际下发、阻断已生效后再下发、
  真实邻居上联链路、§15.10 Trap 待验 3 项（**其中第 5 条决定 §3.3 第 5 条防自激环的设备侧那一半，
  至今仍未确定**）。**为什么值得单列**：漏收的项在别处不会自动冒出来——E1 就是活例子，
  代码里那个语义压根没写，只看 V7「未测」两个字会以为只差一次测试。
- **2026-10-15 08:46:22** **本次没有改 V7 任何一字。** E 类八项在 V7 里本来就写着「未测 / 待补」，
  缺的是清单没收进来；**V7 唯一与证据不符的一处是 D2**（§15.1 表仍写「CLI 样本（V600）｜未取得」，
  实际 10-13 已取得且与 SNMP 一致率 100%、只是**模板解析**未通过）——**按计划留作待办，未顺手改**，
  清单第八节已标注「仍未执行」。

### 收尾：§15.10 十项已验 / 三项待验的状态汇总入 §18，并标注 `.27` 残留处置

- **2026-10-15 11:41:30** **V7 §18 新增第一条，把本轮 Trap 系列实测的收尾状态写全。**
  **已验 10 项**：① `inform` 形态与完整必填语法；② 无 `agent-engine` 类参数；③ 端口默认 162；
  ④ `undo` 必须截断到用户名；⑤ **配 target-host 自动把 Trap 侧对应版本置 `enable`、撤销后自动恢复**；
  ⑥ 读回字段表完整；⑦ 漏写版本被拒而非降级；⑧ INFORM「一条 usmUser 收全网」本地闭环通过；
  ⑨ 密钥类型三种 mode 等价；⑩ 全网 77 台零台配过 target-host。
  **待验 3 项，均不阻塞方案**：第 5 条（配置模式是否发 trap，需开 feature + 可达对端，
  **所以 §3.3 第 5 条防自激环的设备侧那一半仍未确定**）；第 7 条（engineID 稳定性，**INFORM 路线下价值已大幅降级**）；
  第 11 条（保存命令，对 INFORM 属「勾选保存」时才需要的可选项）。
- **2026-10-15 11:41:30** **`.27` 的不可撤销残留正式入档。** `undo snmp-agent trap enable feature-name IFNET`
  成因与定性（运行时等价 / 启动配置干净 / 重启即消失）已在 §18 写明，并**新增一条结论：
  `.27` 已不适合继续做写入实验**——每做一次就多留一行不可撤销的记录，后续写入类实验应另找干净设备。
  同条已更新 §18 里 **A2** 那项（原文只写「唯一可写设备是 .27」，未提它已被用过且带残留）。
- **2026-10-15 11:41:30** **把两条被推翻的结论显式记进 §18，不让它们只留在更正框里。**
  ① §21.6.3 原写「必须先单独下发打开 Trap 侧 v3 的命令」——**那条命令不存在**，
  是「Trap 侧显示 disable」这一**表象**被当成了独立开关；
  ② §21.6.3 原写「漏写版本会静默降级成 v1」——**本固件实测是直接拒绝**。
  **两条都是「看起来自洽、实际上不成立」，且都出在同一天**——这类错误文档自身不写出来，
  后人只会看到更正框而看不到推翻它的是什么。

### §15.10 第 2 条实测：**这台固件不静默降级，漏写版本直接被拒**——与华为官方文档不一致（`test/2026-10-14-trap-syntax/step4_no_version_repro.py`）

- **2026-10-15 11:08:52** **复现「不写版本默认 v1」失败：`.27`（V200R022C00SPC500）上设备直接拒绝。** 故意只写 `params securityname u1`、漏掉 `v3 privacy`，设备回 `Error:Incomplete command found at '^' position.`，且 **`^` 正好落在用户名之后** → **版本是必填项，不写不会取默认值、更不会静默降级成 v1**。配置未建成功，随后的撤销回 `Error: The specified target host does not exist.`——**这条报错有价值：它说明撤销的正确性可验证（找不到对象 = 本来就没有），比「undo 无回显」好用。**
- **2026-10-15 11:08:52** **这与华为官方文档 EDOC1100208827 明写的 *"If no SNMP version is specified… SNMPv1 is used by default"* 不一致。** 按 `AGENTS.md` 的规矩**实测赢文档，但必须划清适用范围**：结论只在 **V200R022C00SPC500 这一台这一版**上成立，**其他固件（尤其 V600）仍按「可能静默降级」对待**，因为文档明写过、不能排除。
- **2026-10-15 11:08:52** **§21.6.3 硬约束第 1 条改写：要求不变，理由变了。** 原写法是「不写会**静默降级**成 v1，所以必须写全」——**这个理由在本固件上不成立，照它写等于把一个不存在的行为当成设计依据**。改为：真实理由是**不同固件行为可能不同**（文档既然明写默认 v1，就不能排除别的固件真会静默降级，而静默降级是本方案最不能接受的后果——配了 v3 凭据、设备发 v1 通知、NetPulse 永远收不到且无报错）。**并且明确不要把「本固件会静默降级」写进代码注释或错误处理**——本固件的事实是**拒绝**，**按拒绝处理即可，按静默降级防御属于对不存在的行为做防御**。
- **2026-10-15 11:08:52** **本轮零残留。** `display snmp-agent target-host` 空、Trap 侧 v3 保持 `disable`、
  running config sha256 回到基线（`3963c5541a304e6a…`）、`saved-configuration` 无相关行（全程从未 `save`）。
  唯一残留仍是**上一轮**留下的 `undo snmp-agent trap enable feature-name IFNET`，不属本轮。

### `.27` 真配一条 `inform`：**完整语法拿到**，**并推翻「必须先单独开 Trap 侧 v3」这条错误结论**（`test/2026-10-14-trap-syntax/`）

- **2026-10-15 10:37:15** **§21.6.3 的骨架不再是骨架——完整语法已在 `.27` 上真机下发并读回验证。**
  `snmp-agent target-host inform address udp-domain <NAC_IP> params securityname <user> v3 privacy`，
  `display snmp-agent target-host` 回显字段齐全（IP / securityname / **Port 162** / Type inform /
  Version v3 / Level Privacy / NMS type / With ext-vb）。**`agent-engine` 之类参数不存在**，设备接受不带它们的完整命令。
  目的地址用的是 **`192.0.2.100`（RFC 5737 TEST-NET-1，不可路由）**，这样万一设备真的尝试发包也不会打扰任何真实设备。
- **2026-10-15 10:37:15** **★ 用「报错信息当答案」拿到必填项，比继续打 `?` 安全。** 先发不带 `params` 的短命令，
  设备回 `Error: Incomplete command found at '^' position.` 且 **`^` 正好落在 IP 之后** → 直接得出「`params` 必填」。
  **这条路径比 `?` 强在**：`?` 一旦参数够全就会**执行命令**（上一轮就是这么误下发的），
  而报错只会告诉你**第一个不被接受的位置**。
- **2026-10-15 10:37:15** **★ 推翻「必须先单独打开 Trap 侧 v3」，并说明它错在哪。** 上一轮据「Trap 侧三项全 disable」
  推断必须另下一条 `sys-info version trap v3` 命令。**实测证明那条命令根本不存在、也不该找**——
  `sys-info version` 的 running config **始终只有一行**（Polling 侧），而 `display` 的 Trap 行**随 target-host 联动**：
  配 inform v3 前 `SNMPv3:disable` → 配完 **`SNMPv3:enable`** → undo 掉 target-host 后**自动回到 `disable`**。
  **那个 `disable` 只是「还没配 target-host」的外在表征，不是独立开关。** 已从 §21.6.3 删除该步骤；
  保留「读这一行做诊断」——Trap 行全 disable 就判 `refused`。
- **2026-10-15 10:37:15** **★ `undo` 的参数形态与正向命令不同，照抄会直接失败。** 三种写法实测：
  不带 `params` → `Incomplete command`；照抄完整正向形式 → **`Too many parameters`**；
  **`params securityname <user>` 为止 → 成功**。**版本与级别不能出现在 `undo` 里。**
  这是 §21.6.5「撤销不为反向操作另写模板」那条纪律的具体反例：**形态相同不代表参数集合相同。**
  同时记录：本次 undo **干净移除、未变成 `undo …` 残留**，但**不外推**——`trap enable` 那次撤销就留下了残留行。
  **撤销后一律读回确认。**
- **2026-10-15 10:37:15** **安全探针判据成立：只对「还有必填参数没给」的那一层打 `?`。** 三次全部打印帮助、
  **无一次执行**，配置哈希前后一致。**并且查明 `?` 的边界**：`…address udp-domain ?` 给出的是
  **值格式 `X.X.X.X`** 而非关键字列表 → 说明 `udp-domain` 是该层最后一个关键字、后面只接值 →
  **「IP 之后还有什么」这个问题 `?` 根本答不了，只能真配一次看报错。**
- **2026-10-15 10:37:15** **全网 77 台只读扫描：0 台配过 target-host。** 77 台全部连接成功、
  `display current-configuration | include snmp-agent target-host` **零命中**。两个含义：
  **没有现成真实样本可抄**（本节语法只能靠真配获得）；**现场没有任何设备配置了 trap 接收方**，
  即 NetPulse 现在**一条 trap 都收不到**——**Trap 通道在现场完全关闭**，
  这反过来印证「轮询是唯一可用通道」是**现状**而不是理论偏好。
- **2026-10-15 10:37:15** **本轮零残留。** `display snmp-agent target-host` 已空、
  running config sha256 回到本轮配之前的基线（`3963c5541a304e6a…`）、
  `display saved-configuration` 无任何 target-host / trap enable 行（**全程从未 `save`**）。
  仍在的那条 `undo snmp-agent trap enable feature-name IFNET` 属**上一轮**（`2026-10-14-trap-readonly`），不属本轮。

### §15.10 第 8 条本地闭环：INFORM 确认「一条 usmUser 收全网」，**并把「不需要 engineID」校准成不会误导实现的表述**（`test/2026-10-14-trap-inform/`）

- **2026-10-15 09:12:40** **INFORM 路线的机制假设验掉了，不再只是引用 net-snmp 文档。** 改方案的全部理由是一条引用来的说法，而本仓库已吃过六次「照抄别处写法而不核」的亏（OID 四次、PySNMP 参数名一次、`?` 探针一次），所以本地闭环验一遍。三个用例全部符合预期、exit 0：接收端**不传** `securityEngineId` 发 inform → **收得到**；接收端**传错** → **收不到**；对照 TRAP 传错 → 收不到。
- **2026-10-15 09:12:40** **★ 把一个会导致全网静默失败的错误表述校准掉。** 首跑时用例 G 的预期写的是「传错了也该收到 —— INFORM 根本不按发送方 engineID 找凭据」，**实测与预期相反**。差一步就按错的那个结论写进 V7。**准确表述是**：INFORM 的权威引擎是接收端自己，所以接收端做密钥本地化时**用它自己那一个** engineID —— **一条 usmUser 收全网、`securityEngineId` 只配一次（或干脆不传）**；**传错照样失败**，因为 `add_v3_user` 是**当场把本地化结果算好存表**的。**如果照「不需要 engineID」实现成「每台填一个」，结果就是全网收不到且没有任何报错。** 已把这个警告显式写进 §21.6.2 与 AGENTS.md。
- **2026-10-15 09:12:40** **应答免写从「读源码的推断」升级为实测。** INFORM 属 `CONFIRMED_CLASS_PDUS` 需接收端应答，实测**发送端确实拿到了应答**，证明 `ntfrcv.py` 的 `process_pdu` 已内置应答。§21.6.2 那句「trap-listener 不必改造成收发」有实测支撑。
- **2026-10-15 09:12:40** **记一条方法论。** 验证「某参数不重要」的说法时**必须配一个反向用例**，否则只能证明「不重要」的一个方向，推不出「完全不重要」。这次只跑 F 会得出过度泛化的结论，而那个结论恰好会诱导出错误实现。
- **2026-10-15 09:12:40** **记一笔「查不到但已有更硬证据」的处置。** 原计划派 subagent 查华为官方文档的 INFORM 完整语法，**因网络不可达失败**（`getaddrinfo ENOTFOUND`），**但不影响结论**——真机 `?` 的证据比文档更权威，剩下的语法细节归 §15.10.1 第 1 条。**查不到却已有更硬的证据，是可以接受的结论形态；查不到又没别的证据，才是缺口。**

### `.27` 只读检查：**INFORM 可行（改方案取向）**、`sys-info` 理解更正，**并发生一次真实误下发**（`test/2026-10-14-trap-readonly/`）

- **20:31:07** **★ §21.6.2 从 TRAP 改为 INFORM。** `.27`（V200R022C00SPC500）实测 `snmp-agent target-host ?` 输出 `inform` / `trap` 两个子关键字，且 `snmp-agent target-host inform ?` 下有 `address`。**INFORM 的权威引擎在接收方、`createUser` 不需要 `-e`**，所以三个包袱同时消失：接收端**不必为 77 台各注册一条 usmUser**、`switches.snmp_engine_id` **不再必需**、设备重建后 engineID 变**不再导致静默收不到**。PySNMP 侧也**不用写应答代码**——`ntfrcv.py` 的 `process_pdu` 对 `CONFIRMED_CLASS_PDUS` 已内置 `return_response_pdu`。**但 `switches.snmp_engine_id` 与 `sql/dm8/007_snmp_engine_id.sql` 先保留不撤**——INFORM 全链路尚未在真机跑通（设备侧没配过、inform 完整关键字没验），中途撤列后面还要加回来。
- **20:31:07** **★ 更正 §21.6.3 第 3 条：理解不是"版本要对齐"而是"Trap 侧要单独打开"。** `.27` 实测 `display snmp-agent sys-info version` **分 Polling 与 Trap 两行**（`Polling: … SNMPv3:enable` / `Trap: v1/v2c/v3 全 disable`），而 running config 里**只有一行** `snmp-agent sys-info version v3`。**这台现在 Trap 侧三项全 disable，即使配好 target-host 也不会发一条 trap**——原写的"target-host 版本必须与 sys-info 一致"理解错了。已改为：dry-run 读 `Trap` 那一行，**不含 v3 就先开 Trap 侧 v3**；**开 Trap 侧 v3 的确切关键字仍未验，序列标注为"骨架不是可执行命令"**。
- **20:31:07** **★ 发生一次真实误下发，已定性为无影响。** `?` 探针列表里的 `snmp-agent trap enable feature-name ifnet ?` **没有打印帮助，而是把命令执行了**——VRP 的 `?` 只在「还有必填参数」时才触发帮助，而 `trap-name` 可选、帮助里给了 `<cr>`，于是 `?` 不被当作帮助请求。`.27` running config 因此多出一行 `snmp-agent trap enable feature-name IFNET`。**处置**：发 `undo` 后原行消失、但配置里多出一条 `undo …` 本身（**`undo` 无法撤销 `undo`；VRP 全局视图没有"删除某行配置"这个操作**）。**已定性为运行时等价、无功能影响**：该行语义是「不启用 IFNET trap」，与原始状态一致；**Trap 侧版本仍全 disable、target-host 仍为空，所以设备不会发任何 trap**；**启动配置干净——全程从未执行 `save`**；设备重启后自然消失。完整经过见 `test/2026-10-14-trap-readonly/NOTES.md`。
- **20:31:07** **两条设备侧硬事实写进 §21.6.3 与 AGENTS.md。** ① **裸 `snmp-agent trap enable` = 全局打开所有 trap** 且弹 `[Y/N]`，绝不能发裸形态；而且这条提示本身是陷阱——弹出后**后续命令的首字母会被当成 Y/N 的答案、整个序列错乱**，本次就是这样把 `?` 探针毁掉的。② **`?` 在参数已完整时直接执行命令**，所以**任何 `?` 探针列表都不能包含一条本身就能 `<cr>` 执行的命令**；探针只能对「还有必填参数」的层级打。
- **20:31:07** **★ 顺带查清两个自己的失误，都已加护栏。** ① **第一版按 `ssh_profile_id=151` 定位"唯一可写设备"，但 151 是 76 台共用的共享档案**，查出来第一条是 `id=111 / 192.127.241.26`——**一台生产设备，而且是 `.27` 的真实上联对端**（`.27` 的 GE0/0/48 就是 `description uplink-trunk-to-26`）。**已改为按 `switches.id = 3172` 精确定位，并加 sysname 护栏：连上先比 sysname（期望 `test`），不符立即断开、一条命令都不跑。** ② **`?` 那一发无回显、不报错**，只表现为 running config 哈希变了——**是前后哈希比对把它抓出来的**，没有这道比对就发现不了。这是 §15.9「写动作与记录动作分离」的延伸：**记录动作本身也要能被校验**。
- **20:31:07** **真机 engineID 样本入库，验证了两处既有判断。** `.26` = `800007DB03C4B8B4546770`、`.27` = `8000DDED033CC786D87450`，**都是 20 字节 / 40 字符、首字节 `0x80`**，与 §7.6.9.7 和 `007_snmp_engine_id.sql` 里"20 字节 40 字符、`VARCHAR(128)` 够用"一致；两台不同，再次印证"设备重建后 engineID 就是新值"。另确认 `.27` 现存 u1 为 `sha` + `aes128`、group `nms01`，与 §7.6.9 的交集吻合；**该机 SNMPv2c 为 disable，与 `.26` 一致——选 v3 在设备侧也是对的，v2c 根本没有可选**。`udp-domain` 与 `ifnet` 两个关键字实证存在。
- **20:31:07** **顺带发现两个本仓库自身的问题（不在本次任务范围，已记待修）。** ① **达梦 `model` 是保留字**，`where(Switch.model == ...)` 报 `[CODE:-2007] 语法分析出错`；② **`dm_dialect.DMBoolean` 只重写了 `bind_processor`（True→1）、没重写 `literal_processor`**，所以 `.is_(True)` 生成 `= true` 达梦同样报错，要改用 `== True`。**需确认生产代码里有没有 `is_(True)` 的用法——若有则是潜伏缺陷。** 另：临时脚本取名 `inspect.py` 会与标准库 `inspect` 冲突导致 `ImportError: circular import`，已改名避开。

### §15.10 第 9 条本地回环实测：「档案不区分口令与十六进制串」成立，但**含义被读反过**，已补警告（`test/2026-10-14-trap-keytype/`）

- **19:04:52** **第 9 条实测通过，并查出一句容易读反的断言。** V7 §7.6.9.7 原写「密钥可以是口令，也可以是十六进制串，两种都由 PySNMP 处理，**档案不区分**」。实测表明 PySNMP 的处理方式是**一律按 `USM_KEY_TYPE_PASSPHRASE` 把你填的那个字符串做一次哈希，它不会判断"这看起来像个十六进制 key"**。所以准确说法是——**能不能连通取决于两端填的是不是同一个字符串，与那个串长什么样无关**。五个用例（纯回环，不碰真机）：两端都填口令 → 通；两端都填 hex → 通；接收端传 `LOCALIZED` → 通；接收端不传 `keyType` → 通；**一端 hex 一端口令 → 不通**。
- **19:04:52** **补上原文缺的前提，并点出它是静默失败。** **档案里填的字符串必须与交换机上配置的字符串逐字符相同**（含大小写与前导零）。**若某固件把 40 字符十六进制串当作「已本地化的 key」直接使用、而不是当口令再哈希一次，两端就对不上——且失败是静默的：连不上、不报错，只表现为"配了但读不到"。** 这种固件要改设备侧，不要改档案来迁就。这条**对轮询侧同样适用**，是对原句的补充而非推翻。
- **19:04:52** **实现侧不必猜 `keyType`。** 原第 9 条担心的是"档案不区分 key 类型，实现侧要挑一个传哪个"。实测 `PASSPHRASE` 与 `LOCALIZED` 等价，且**不传时默认就是 `PASSPHRASE`**（实测值 `PASSPHRASE=0 / MASTER=1 / LOCALIZED=2`），所以一律用默认即可，这条担心解除。
- **19:04:52** **记一次测试设计上的自我修正。** 首版把用例 B 写成"接收端填 hex、发送端固定填口令"，**两端字符串不同，失败是必然的**。这个"失败"一度被当成脚本 bug，查下来它本身是个有效结论——**PySNMP 不会把不同的 key 误当成通过**。于是保留为安全对照（用例 E），并补上真正要验的 B（两端都填 hex）。**教训**：一个用例失败时先问"是判据错了还是被测物错了"，这里两者都不是，是**用例本身没测到该测的东西**——而它测到的那件事恰好有价值。

### §15.10 第 6 条本地回环实测：v3 TRAP 接收端走通，同时**发现 §21.6.2 参数名写错并已更正**（`test/2026-10-14-trap-v3-loopback/`）

- **18:22:10** **第 6 条实测通过：PySNMP 7.1.30 能按发送方 engineID 收下并解密 v3 TRAP。** 做法是同一进程起两个 `SnmpEngine`，一个冒充设备（`snmpEngineID` 固定为 `0x80007db034c0ffee0001`，u1/SHA/AES-128），一个当接收端（`127.0.0.1:16200`，**非特权端口以避开 162 的权限问题**）。**纯本机回环，不发真机流量**，因此不占 `.27` 这个唯一可写设备的名额。三个用例：A 传对 engineID → **收到，3 个 varbind**；B 不传 → 未收到；C 传错 engineID → 未收到。**A 收到的 `1.3.6.1.6.3.1.1.4.1.0 = 1.3.6.1.6.3.1.1.5.3`（snmpTrapOID.0 = linkDown）与 `1.3.6.1.2.1.2.2.1.1 = 7`（ifIndex.1）正是 §4.2 判定所需的两项。**
- **18:22:10** **更正 §21.6.2 初稿的一处参数名错误：是 `securityEngineId`，不是 `securityName`。** 查 `pysnmp/entity/config.py` 的 `add_v3_user` 发现：`usmUserEntry` 索引虽是 `(securityEngineId, securityName)`，但 `securityName` **就是用户名**（源码 `if securityName is None: securityName = userName`），拿 engineID 去填它会让索引对不上、**静默收不到任何 trap**。**成因与 AGENTS.md 记的 OID 错误同款——凭印象写参数名，没打开源码看。** 这次是查源码时才发现的，说明**照抄 net-snmp 的 `-e <engineID>` 语义直接套到 PySNMP 上会错**，两者参数名不同源。
- **18:22:10** **把"为什么 engineID 传错就收不到"写深了一层。** 初稿只说"索引对不上"，不对。PySNMP 在 `add_v3_user` 里**当场做密钥本地化并存表**：`localize_key(masterKey, securityEngineId)` —— **用的是 `securityEngineId`**。USM 密钥本地化（RFC 3414 A.2）依赖引擎 ID，**同一个口令在不同 engineID 下派生出不同的本地化密钥**，所以 engineID 传错时**口令全对也验签失败**。**net-snmp 的 `createUser -e <engineID>` 解决的不是索引，是本地化。** 这条也反过来解释了为什么接收端必须**预先**知道每台 engineID——trap-listener 是常驻进程，跑起来之后没有现场 discovery。
- **18:22:10** **顺带测出三条取值坑，全部写进 §21.6.2 的表格**：① `OctetString(hexValue=...)` **不带 `0x` 前缀**，带了 pyasn1 直接 `ValueError: invalid literal for int()`；② engineID 必须传 `OctetString`，传裸十六进制字符串则本地化算错；③ varbind 的值必须是 pyasn1 的 `Integer` 而非 Python `int`，否则报 `'int' object has no attribute 'getTagSet'`。
- **18:22:10** **§3.2 的 MIB 自检得到实证，不只是抄来的做法。** 脚本没加载 MIB，收到的 `snmpTrapOID.0` 打印出来是**数字 OID 而非符号名**——即**MIB 没装载就分不出 linkUp 和 linkDown**，§4.2 的判定无从谈起。LibreNMS 那条自检因此不是形式主义。
- **18:22:10** **明确本条没有覆盖什么，不许当成"第 6 条全通过"。** 以上只证明 **PySNMP 这一侧链路成立**。**真机华为交换机发来的 trap 能否被收下尚未测**——取决于 §15.10.1 的 1–5 条（设备侧命令语法、`sys-info version` 一致性）与第 7 条（真机 engineID 是否一致）。**§21.6 的 apply 仍被 §15.10.1 阻塞。**

### Trap destination 批量下发（新增 §21.6 / §15.10）：一次做完「查参照 → 改设计 → 记留痕」

- **17:07:34** **更正 §4.2 的一条命令语法错误（硬事实错误）。** 原文写的 `snmp-server enable traps linkupdown` 是 **Cisco IOS 语法，华为 VRP 上不成立**。华为官方《FAQs About SNMP — S Series (V600)》给出的准确写法是 `snmp-agent trap enable feature-name ifnet [ trap-name { linkdown | linkup } ]`（系统视图）。同时更正两个被混用的关键字：Trap 目的地址在 VRP 上是 `snmp-agent target-host`，`snmp-agent trap destination` 是 **H3C Comware** 语法。**为什么必须改**：这条命令此前从未被核对过，而 V7 已有的教训（本仓库第 5 次同款 OID 错误）正是"照抄别处的写法而不核原文"——命令语法是同一族错误，只是发生在 CLI 侧而非 MIB 侧。
- **17:07:34** **补 §3.2 的实现缺口：用哪一层 PySNMP API 此前没写。** 查 `backend/.venv` 里 `pysnmp==7.1.30` 的源码确认：`hlapi/v3arch/asyncio/` 下只有 `auth.py` / `cmdgen.py` / `context.py` / `lcd.py` / `ntforg.py` / `transport.py`，其中 `ntforg` 是**发** Trap 的，**hlapi 层没有接收接口**。Trap 接收只有底层 `pysnmp/entity/rfc3413/ntfrcv.py` 的 `NotificationReceiver(snmpEngine, cbFun, cbCtx=None)` 配 `carrier/asyncio/dgram/udp.py` 的 `open_server_mode`。原文只写"由锁定版本的 PySNMP 接收"，两层的用法完全不同。
- **17:07:34** **§3.3 新增第 5 条「防自激环」。** NetPulse 自己下发配置所产生的 Trap 不得反过来触发自己的采集——否则批量下发会自激成任务风暴。**为什么原四条不够**：§3.3 前四条管的是 linkUp/linkDown 的**端口级**洪峰，自激环发生在**设备级**——一台设备一批配置动作可能只产生零到两条 Trap，总量在阈值之下，但每台被下发的设备都会触发一次自己的采集。**量小不代表不成立**。做法是双向：接收侧按 per-host 锁持有的设备名单丢弃，设备侧屏蔽 NetPulse 账号自身的上报。**只做一侧都不够**（设备侧可能没配屏蔽；设备重启后未保存的屏蔽会失效）。
- **17:07:34** **新增 §21.6「Trap destination 批量下发」与 §15.10 实测清单（本节为自写）。** 起因是发现 V7 有个真实缺口：§3.2 只写接收侧、§4.2 只写启用通知，**"交换机怎么知道往哪儿发"从来没写过**。按 `AGENTS.md` 的规矩先查 §1.6 全部十二个项目，**结论是没有一个项目有下发实现**，已在 §1.6 末尾留痕。借 SolarWinds 的三样东西（都是思路不是代码）：批量形态取"勾选节点 + Execute Script 敲 CLI"；**保存改为默认不勾选 + per-operation 显式选项**；读回校验作为成功门禁。**不借它两处更松的**：它没有"读回通过才算成功"的门禁，配置审批默认关闭。
- **17:07:34** **§21.6.2 定案用 SNMPv3 而非 v2c。** 全网 77 台在册设备全是 v3。设备侧**复用采集用的 u1/u2，不新建用户、不改 auth/priv**——理由是改 u1/u2 会直接断采集（§十五 已记"改坏即断采集"，且 `.27` 是唯一可写设备）。**但 v3 接收端必须为每台设备各注册一条 usmUser**，这与"77 台共用两个档案"不冲突——同一个 `userName` 配不同 `securityEngineId` 调多次即为每台注册一条。⚠ 本条此处写的参数名（当时写成 `securityName`）**已于同日由 §15.10 第 6 条实测更正为 `securityEngineId`**，见上方条目。
- **17:07:34** **§7.6.9.7 的「不存 engineID」收窄适用范围（撤销的是适用范围，不是结论）。** 原文讲的是**轮询侧**——PySNMP 做客户端时每次查询都能现场 discovery，所以没有存的理由，**这条仍然成立**。**Trap 接收侧不一样**：trap-listener 是常驻进程，配置必须先于收包存在，没有"每次现场 discovery"这一说。故新增 `switches.snmp_engine_id VARCHAR(128)`，**明文存不加密**——`snmpEngineID.0`（`1.3.6.1.2.1.1.5.0`）用一次 SNMP GET 就能公开读到，加密只会凭空造出一个新的读取障碍。
- **17:07:34** **记下一条未解矛盾，不写成定论。** net-snmp 官方 wiki 明确 v3 **TRAP** 接收端必须 `createUser -e <设备 engineID>`（*"SNMPv3 USM users are uniquely defined by a combination of the authoritative EngineID and the user name"*），而 SolarWinds 全站 8078 条 URL **没有任何页面提到 engineID**、只说 *"the same authentication type… for both polling and traps"*。两者对不上。备选是让设备发 INFORM（net-snmp 明确 INFORM 的权威引擎是接收方，`createUser` 不需要 `-e`，可绕开逐台 engineID），但**华为 VRP 能否发 INFORM 未实测**，挂 §15.10 第 8 条，实测前不得写成确定值。
- **17:07:34** **§3.2 加 MIB 自检。** 借 LibreNMS：trap 文本里出现 `iso.3.6.1.6.3.1.1.4.1.0`（`snmpTrapOID.0` 未被解析成符号名）就是接收端 MIB 装载坏了，直接报错放弃处理。**收到未翻译的原始 OID 是接收端的锅，不是设备没发**，排查先查自己——与 `AGENTS.md`「探针报的数字先查探针」同源。
- **17:07:34** **§1.6 补齐 Trap 能力的留痕，并新增 SolarWinds 一行。** PacketFence 逐行核 `lib/pf/Switch.pm`（143,589 字符）确认**零 SSH 能力**、trap 目的地靠人工粘；且它与本方案**完全相反**——把 linkUp 当判定主路径，`handleUpTrap` 反复调 `_getMacAtIfIndex()` 抓 MAC（最多 `macSearchesMaxNb` 次、合计 120 秒），明确不采用。Oxidized 上游**无任何 SNMP trap 输入**（`git commits --path lib/oxidized/input/snmp.rb` 返回 0 条，gemspec 连 SNMP 库都没有）。ntopng 无 trap 采集（issue #2903 未实现）。Netdisco 的 trap 组件正式记为"不可考"（`commits?path=bin/netdisco-trapd` 返回空数组）。LibreNMS 的 **poll 与 trap 是两条独立链路、trap 不触发 poll**，正面印证 §3.3 第 2 条与 §4.5。
- **17:07:34** **新增 `sql/dm8/007_snmp_engine_id.sql` 与 `switches.snmp_engine_id VARCHAR(128)`。** 参照 `006_firmware_version.sql` 的体例（只加列、不回填）。**为什么不回填**：回填要逐台真连设备读 `1.3.6.1.2.1.1.5.0`，塞进 `.sql` 里会让「执行这条脚本」变成「静默地对全网发一轮 SNMP」——这与 `006` 注释里写的同一条纪律是同一件事，**本仓库第 6 次同款坑，不再犯**。存量行留 `NULL` 表示「还没探测过」，此时 §21.6 对该台记 `refused` 而非静默配错——**这一列错了，接收端会静默收不到那台的 trap，而设备侧一切正常，排查起来极难**。
- **17:07:34** **记一条"不得引用的说法"。** SolarWinds 当前官方文档里**没有任何一页**说过 trap 不可靠、需轮询兜底或两者会不一致（8078 条 URL 里含 trap 的只有 6 页，逐一读过）。"trap 不可靠"是 **RFC 层面的事实，不是 SolarWinds 的书面结论**——V7 引就引协议层，不得假借厂商背书。
- **17:07:34** **记一处 NPM 也没有的设计。** NPM 全站**没有"trap 触发一次 poll"这条链路**，唯一的即时轮询是人工 `Poll Now`；它的加速手段是 **fast-poll**（轮询失败后 120 秒内密集重试）。所以 §3.3 第 2 条的加速语义**是自写，不是抄它**，§1.6 已如实标注。同时更正一个流传的说法：NPM 轮询默认值是**节点/接口状态 120 秒**，与本方案 60–90 秒同量级、甚至更慢，**"NPM 重度依赖 trap"在状态判定上不成立**。

### A 类缺口测试计划 + 全网 77 台三轮复测：推翻三处旧结论，回写 V7 六节（`test/2026-10-14-a-class-test-plan/`）

- **14:54:21** **落盘 A 类测试计划 `test/2026-10-14-a-class-test-plan/NOTES.md`（5 个探查脚本 + 6 份 JSON 产物），A 类 9 项按实测重新分类，与缺口清单原判定有两处关键出入。** **为什么重判**：原 A 类的定义是「必须真机、但 .27 一台补不了」，那个判断做在 B 类采集**之前**，隐含了「只有 .27 能用」这个前提——**而实测证明断连前窗口根本没关**：77 台在册设备里 **75 台可达**（仅 822、2797 两轮 GET 均超时）。**重新分类**：**窗口内可做（纯读）** A4 全网每台 20 轮的 P95、A6 全网 LLDP 拓扑还原率；**窗口内可做（写，仅 .27）** A9 `ifAdminStatus` 的 SNMP SET、A8 的 v2c 对照；**移入离线** A3（§15.2 负载仿真——它自己就写着「不需要更多真机」，与 A 类定义自相矛盾）；**永久接受** A1「有行」样本 / A2 其他固件写入 / A5 >5000 条 FDB / A7 ARP VLAN。**两处误判的成因**：A6 需要的是**多台视角**而不是可写设备，A8 已有 **77 台 v3 生产样本**，A9 需要的是**可写**而 .27 正好满足——把「需要真机」当成了「只有 .27 能做、而它单台不够」。逐项的方法、判据、风险、时间预算与四项待拍板都写在该 NOTES 里。
- **14:54:21** **全网复测推翻三处 V7 旧结论，这是本次最重要的产出，已回写六节。** ① **Q-BRIDGE 不是「没有一台实现」**：77 台逐台用 GETNEXT 判落点，**可达 75 台 100% 落在 `…17.7` 内**（子树实装、表存在但空），**0 台子树不存在、0 台有行**——所以取数阶梯第①级**恒返回「成功的空表」**，§4.3 那个陷阱在本批固件上是**必然发生**而非小概率，**阶梯必须按「行数 > 0」推进、绝不能按 `completed` 推进**，否则全网在线终端都会被判成离线（判据已写进 §4.3.1）。② **「320、362 没有私有列」是只测 2011 造成的错归因**：它们的 `hwL2IfPortIfIndex` **就在 56813 那棵树下**（28 / 52 行），与同机 MAC 列同树，**六台 6/6 一致**；§4.3.4 的「待复核」警告**关闭**，六台表按两棵子树重写。③ **「V200R021 那台两条 SNMP 路径都没有」已证伪**，§15.1 三台分布段的「固件越老反而越可能走私有表」归纳随之作废——它建立在错误归因上，样本（三台）也不足以支撑。**连带的正面结论**：两棵私有子树的互斥性从「两点拟合」升级为 **75 台实测通则**（53 台在 56813、22 台在 2011、**0 台两棵都有行**），`_any_l2mam_fdb`「两棵都试」的前提得到全网支撑；且 **56813 那棵占 71%**，只写 2011 会漏掉 53/75。
- **14:54:21** **`dot1dTpFdbPort`（阶梯第③级）在 75 台里 73 台有行（中位 323、最大 434、合计 19765）——阶梯的实际形态与「Q-BRIDGE 优先」的设计预期相反。** 第①级全网空、第③级全网有行，本批设备的真实执行路径是 **② → ③**，已写进 §4.3.1。同时六台两轮之间 FDB 行数**全部变化**（111: 356→384、320: 305→427、406: 385→434），**这给 A4 加了一条硬约束：20 轮样本必须一次连续跑完，不能跨时段拼**——跨时段等于把两个总体混进一个 P95。
- **14:54:21** **探针教训第 7 次（§4.3.3 新增）：并发 4 挤掉一台设备，把它记成「两棵私有子树都无行」。** 全网那轮跑完后有 3 台落在「两棵都无行 + Q-BRIDGE 落点出错」；按「先查探针」的纪律逐台复验，发现 2612 **窄参数（`timeout=3, retries=1`）0.1 秒就通**——那一行是探针在并发下被挤掉的结果，不是设备事实。**麻烦在于被挤掉的可能不止一台**，只是另外两台（822、2797）在宽参数（`timeout=8, retries=2`，26.3 秒）下仍然不通，才把 2612 这一处暴露出来——**排除法要真正排除每一个候选，这里「只有 2612 被复验到」本身就是运气**。处置已写进 §4.3.3：并发探测的超时必须逐台复验再定性；不可达样本单列排除、不进分母；**「不可达」永远不等于「不支持」**。更正后为 75 台可复核。
- **14:54:21** **V7 回写 11 处：§4.3.1（21 台分布表加更正框、Q-BRIDGE 行改定性、阶梯推进判据与第③级覆盖）、§4.3.3（探针教训第 7 次）、§4.3.4（六台表重写、待复核警告关闭）、§2.5（重探预算段）、§15.1（Q-BRIDGE 定性、三台分布、状态表两行、三类缺口进度表）、§十五（A 类重新分类总表）、§十八（v3 算法实测状态、四项永久接受）。** 其中三处是**改事实、保留结论**：§2.5 的 `BATCH_REPROBE_BUDGET = 75.0`、§十八 的「保留 CLI 那一级」、§15.1 的「容量按最坏代际做压力场景」——**理由都从被推翻的比例换成仍然成立的依据**（`unknown` 设备与 SNMP 超时设备只能靠 CLI 纳管）。所有被推翻的原文**保留为历史记录并紧跟更正框**，不静默改写；审计编号一律未动。
- **14:54:21** **A3 负载仿真的 §1.6 查证结论（AGENTS.md 前置步骤）：已查全表，没有可直接参照的负载仿真模块，本项为自写。** PySNMP / Netmiko / Celery+Redis 是库，Netdisco 的轮询框架 §1.6 明确「不采用」，PacketFence / FreeNAC / Oxidized / NetBox / ntopng 都不提供调度仿真。**自写理由**：要仿真的是本方案自己的 barrier / per-host 锁 / `K_ssh` 语义，别人的仿真器不认这些模型。该结论已写进 §十五 的 A3 行。
- **16:05:11** **V7 §15.1 的 v2c 对照判据换了对照列：`dot1qTpFdbPort` → `dot1dTpFdbPort`。** **为什么换**：同一次全网复测证明 Q-BRIDGE 在**可达 75 台上 100% 子树实装但表为空**，拿它做对照得到的是「空集 = 空集」，**零信息量**——**判据本身要能被证伪，一个必然相等的比较验不了任何东西**。换上 `dot1dTpFdbPort` 的两条理由：75 台里 **73 台有行**（中位 323 行），以及它正是 `mac_source = 'snmp'` 时读的那一列。**判据其余部分不变**（仍要求两侧 MAC 集合一致、仍以通过与否决定 §7.6.9 算法路径是否可用）。同条一并对齐两件事：① **`AES-192` / `AES-256` 由「要单独测」改为放弃实测**——实测必须改设备侧 `usm-user` 的 privacy mode，**改坏即断采集**，而 .27 既是唯一可写设备、又是当前唯一在测设备，代价大于收益；按 §7.6.9.5 保持双候选、不写死 OID 族，此项标为未测（与 §十八 已记结论一致）。② **写明现状**：v2c 对照**尚无凭证可用**——两个在册 `v3` 档案的 `snmp_community_encrypted` 全为空（§7.6.9 规定 `v3` 下 community 必须为空，服务端也拒绝非空提交），要对照须先在设备侧新建 community、新建 `v2c` 档案并改绑，属写操作且只有 .27 可做。
- **16:05:11** **`vendor/mibs/README.md` 的 Q-BRIDGE 结论做第二次更正：原写「在 agent 树里**不存在**」是错的，真身是「子树实装、表存在但空」。** **为什么原来判错**：原记录是「按原文真身 `1.3.6.1.2.1.17.7.1.2.2.1.2` 复核，抽检 12 台全部响应且**确为 0 行**，结论维持」——**但「0 行」不等于「不存在」**，这两个状态在 `walk_column` 的返回值上长得一模一样（`completed=True` / `rows=0` / `stop_reason=end_of_column` 全部相同），**只做 walk 的探针区分不了**。按真身做 **GETNEXT 判落点**、全网 77 台复测：**可达 75 台全部落在 `…17.7` 内**（形如 `1.3.6.1.2.1.17.7.1.4.1.0`），**0 台子树不存在**。**连带修正取数阶梯的推进判据**：第①级在本批固件上**恒返回「成功的空表」**，所以**必须按「行数 > 0」推进、不能按 `completed` 推进**，否则全网在线终端都会被判成离线（V7 §4.3.1 已写入）。README 同段里 `dot1dTpFdbPort` 那一半的更正（`.4.3.1.1.2` 不存在、真身 `.4.3.1.2`、全网有行）**本身是对的，未改动**。目录里现存的 `check_closure.py` 等工具**不提供区分这两种状态的能力，能区分的只有 GETNEXT**，这一点已写进 README。
- **16:10:55** **探针教训第八次（§4.3.3 新增）：弃台判据漏了一条失败路径，已知不可达的设备白跑满 20 轮。** A4 全网实测里设了「连续 2 轮超时即弃台」，但累加计数的前提是 `one_round` 返回 `timed_out=True`，而该函数有**两条**失败路径——① **整轮超 90 秒预算**（置 `timed_out=True`）；② **必读列 `walk` 超时**走提前 `return`，**沿用当时仍为 `False` 的局部变量**。已知不可达的 **2797** 每轮都走第 ② 条（四级阶梯各超时一次约 48 秒，仍在 90 秒预算内），**计数恒为 0、弃台永不触发**，白跑满 20 轮 / 16 分钟，最后记成 `DONE valid=0` 而非 `ABANDON`。**数据没有受影响**——`valid=0` 进了 `zero_valid` 单列、不进分母，**但那是另一道兜底救的，不是弃台生效了**。**产品代码不受此影响，这点要写明以免误读**：采集侧只看 `walk_column` 的 `completed`，而它是**单一且完备**的判据（`timeout` / `error` / `row_cap` 三种中途退出全让为假）；出问题的是测试脚本为区分「整轮超时」与「单列失败」而**多加的那个中途标志**——**判据一旦从「是否失败」退化成「是否以我预想的那种方式失败」，每条没被枚举到的路径都会绕过它**。写快速失败/弃台判据时先问「一共有几种方式会让它失败」，并让判据由最上游那个完备状态位驱动。同日复核 A6（用 `completed` 分 `read_fail` / `no_neighbors`）、A8、A9（单台单动作，无弃台）均不在此列。
- **17:26:00** **A4 跑完（全网 77 台 × 20 轮 / 77.6 分钟），产出 §15.2 门槛数据，但结论是「未通过」——`T_round` 是下界，§2.5 据此不给建议副本数。** 规模：1540 轮、并发 3、单轮预算 90s、GETBULK、阶梯按「`completed` 且行数 > 0」推进。**耗时分布**（76 台，单轮 P95 中位 **3.75s**、范围 **1.84–51.05s**）：53 台满 20 有效轮（min 1.84 / P25 3.43 / P50 3.75 / P75 4.07 / P90 7.17 / P95 12.59 / max 28.28=407），23 台有效轮 9–19 轮且 P95 24.7–51.1s，1 台零有效轮（2797，`mac_source=unknown`，按 §2.5 既有规定不产出样本）。**取数阶梯**：① Q-BRIDGE **0** 台、② 私有 2011 **22** 台、② 私有 56813 **50** 台、③ 标准 BRIDGE 兜底 **4** 台（407/2882/2885/2893）——**第③级第一次在全网量上体现出价值**，这 4 台私有子树读不到但标准表有行，按 §4.3.4 口径 `mac_via_snmp` 仍为 `+0` 不占 VTY，否则会退到 CLI 各占一个 SSH 会话。**最慢 6 台与 10-13 的独立实测逐秒吻合**（821 = 18.07s 对 17.42s、319 = 12.59s 对 11.02s、111 = 7.17s 对约 7s），是一次有效交叉复核，且再次印证「耗时由 agent 每包响应决定，不由 FDB 行数决定」——407 行数不是最多却最慢；§18 里「821 的 17.42s 是宽上界不是全网上界」这句被证实，全网上界其实是 2889 的 51.05s。
- **17:26:00** **探针教训第九次（§4.3.3 新增），这一条与前八次不同：不是探针的错，是产品代码的缺陷。** A4 有 **108/1540 轮（7.0%）被作废**，原因 `ARP:error 52` / `PVID:error 31` / `ifName:error 21` / `ifOperStatus:error 4`，**`timeout` 零次**。零条 `timeout` 本身就不正常，顺着查下去发现：**`walk_column(timeout=…)` 这个参数从来没有生效过**——真正决定「一个包等多久」的是 `UdpTransportTarget.create(..., timeout=4, retries=1)`，**硬编码在函数体内**；`asyncio.wait_for(timeout=…)` 只是外层兜底上限。PySNMP 约 8 秒（4s × 2 次）内没等到响应时返回的是 **`errorIndication`**（`No SNMP response received before timeout`），**不是**抛 `asyncio.TimeoutError`，所以走的是 `if ei:` 分支、记成 `stop_reason="error"` 而非 `timeout`。专项复测（`a4b_error_probe.py`，3 台 × 6 列 × 20 轮 = 360 次 walk）取证：error 原文**全部**是 `No SNMP response received before timeout`，**零条权限错误、零条 `noSuchName`、零条报文过大**——所以那 52 次 `ARP:error` 不是 OID 错、也不是权限问题，是真的没收到响应。
- **17:26:00** **两个偏差叠在一起，方向都是朝下的，合计让 `Load` 低估 4.2 倍——这是本次最重要的产出。** ① **慢轮更容易被作废**：慢设备每轮读的列多、耗时长，任一列撞 4 秒无响应就整轮作废，**有效轮于是只剩快轮**，`T_round` 的 P95 系统性偏低；② **「每台 20 个成功样本」这个门槛本身就是选择偏差**：慢台天然更难凑满 20 轮，**于是「满轮样本」筛出来的只有快设备**。实测对照：**53 台满轮口径 `ΣT_p95 = 255.5s`，全量 76 台 `ΣT_p95 = 1077.7s`——前者只有后者的 23.7%**，差的 822.2s 全部来自那 23 台慢设备。§2.5 的 `Load = Σ(T_p95,i)/P` 是**全网求和**，按「样本数达标」筛过再求和会**漏掉四分之三的工时**。**结论：`Load(P=60) = 17.962` 是下界，真实 `Load ≥ 17.962`、真实 `W_rec ≥ 26`，因此 §2.5 不产出建议副本数。** 连带：**15 台的单轮 P95 已超过 `COLLECT_TIMEOUT_SEC` 默认值 30 秒**（最慢 2889 达 51.1s），这批台在生产上会被持续判超时、按 §2.4 不更新 `last_collect_time`，表现为「这一片区域的准入判定整体失效」而非「几台设备采集失败」；该默认值对本批次固件确实不够，但**具体调到多少不在此处拍板**，须先重测拿无偏差长尾，且是否分档要看 §2.3 的 `P` 怎么定。**两条普适教训**：① 一个参数名与它的实际作用脱节时**比没有这个参数更糟**——调它的人以为调了，其实什么都没变，而文档还在说它管用；② **凡是按「样本数达标」筛过再汇总的地方，先问一句被筛掉的是什么**。这两个偏差叠起来时数字看起来仍然完全正常（有均值、有分位、有样本量），只是整体偏低，**所以不会自己暴露**，只能靠「拿 53 台和 76 台各算一遍」这种显式对照才发现差 4 倍。
- **17:26:00** **改代码：`walk_column` 暴露 `snmp_timeout` / `snmp_retries`，默认 `4.0` / `1`，**既有行为完全不变**；`snmp_walk.py` 的模块与函数 docstring 一并改正（原文声称 `timeout` 管单包超时、`error` 是「设备报错」，与实际都不符）。**为什么这次连代码一起改**：那个参数形同虚设是真实的缺陷，不改的话下一次谁按文档调它都会白调。改完 `Ran 125 tests ... OK`，`backend/netpulse/snmp_walk.py` 纯 LF。**注意这次改的是产品代码不是测试脚本**——所以处置不是「复验后写进教训」，而是「参数化 + 改文档 + 跑回归」。
- **17:26:00** **一个我自己犯的错，记下来：核对 OID 时我没读 `a4_fleet_p95.py` 的常量定义，凭印象认定「A4 用的 ARP 是 `1.3.6.1.2.1.4.20.1.1`」，然后拿 MIB 原文去"验证"这个印象**，得出「A4 用了错 OID、本仓库第 6、7 次同款错误」的结论，并把这个错误结论**写进了 `a4b_error_probe.py` 的 docstring 与 `COLUMNS` 标签**。实际去读 A4 的常量才发现它写的是 `1.3.6.1.2.1.4.22.1.2`（对的）。**两条本该立刻否掉这个假设的证据当时都没被利用**：① a4b 里那个「原文 MAC 列」实测 20–22 行、6 字节 MAC，**与 A4 记录的 20/22 行完全吻合**，吻合本身就是「A4 没读错列」的反证；② 那个被我标成「A4 用的」OID 只有 2 行，与 A4 的任何记录都对不上。**代价控制住了，只因为在写进 V7 之前去读了 A4 的常量**——错结论没有污染规格，`a4b_error_probe.json` 已用更正后的标签重跑覆盖。**教训：核对代码时「我以为它是这样」不能当输入**，先读代码、再比 MIB，顺序反了就是在给自己的记忆做校验和，而记忆正是最容易错的那一项。**仍然成立的独立结论**：`1.3.6.1.2.1.4.20.1.1` 确实**不是** ARP 的 MAC 列（只返回 2 行、值 `127.0.0.1`），真身是 `1.3.6.1.2.1.4.22.1.2`（20–22 行、6 字节 MAC）——将来谁要用 ARP 表，取后者。
- **17:26:00** **C5（§15.2 口径降级提案）撤销，不再执行。** A4 已给出全网 77 台 × 20 轮真样本，C5 那份「21×3 + .27×20」的降级理由消失。但**撤销 C5 不等于口径问题解决**：C5 想解决「样本量不足」，A4 把样本量补满了，**可 A4 引出的是另一个更隐蔽的问题——样本是偏的**。现在的状态是「样本量够了，但样本是偏的」，接替 C5 的待办不是那个文档修订，而是**放宽 PySNMP 超时后重跑 A4**（用户已决定本轮不重跑，数据按下界入档）。`test/2026-10-14-gap-list/NOTES.md` 的 C5 行与 §十 回写表同步标记；`test/2026-10-14-a-class-test-plan/NOTES.md` 新增 §十 记完整结果、偏差机理与这个错误更正。
- **16:10:55** **A 类四项已拍板全部执行，三个执行脚本就绪（`test/2026-10-14-a-class-test-plan/`）。** ① **A4** 全网 77 台 × 20 轮真实阶梯 P95（`a4_fleet_p95.py`，并发 3、每台串行 20 轮、单轮预算 90s、LLDP 失败不作废轮；**已跑完，实耗 77.6 分钟**），产出供 §2.5 与 §15.2；② **A6** 全网 LLDP 拓扑还原率（`a6_lldp_topo.py`，**强制分 `verify` / `graph` 两步**）——先 `verify` 是因为 **V7 §12 记的列编号「PortId=4」与 IEEE 802.1AB 标准列序冲突，而 `vendor/mibs` 里没有 LLDP-MIB 可核**，故判据改为**确定性匹配**：先读每台 `sysName` 标量（`1.3.6.1.2.1.1.5.0`，MIB-II 标量、与争议无关），看哪列的值真的出现它——**命中即为该列，无命中则停下来换判据、不挑最像的凑数**；③ **A9** `ifAdminStatus` 的 SNMP SET（`a9_ifadmin_set.py`，默认 dry-run，`apply` 过白名单与禁碰清单两道闸，`ifIndex` 必须由 `ifName` 解析、不接受直传数字，全程不 save）；④ **A8** v2c 对照（`a8_v2c_read.py`，`status → enable → compare → revert → restore` 五步）。**A8 的做法与原设想两处出入，都是读 `.27` running-config 后才发现的**：设备 `snmp-agent sys-info version` **只开了 `v3` 且全网无任何 community**，所以必须先改设备**全局** SNMP 版本配置（影响面比「新建档案 + 改绑」大），故每步读回、`enable` 后先验 v3 通道仍通；同时**改为不改库、不改绑**，community 只在设备侧临时建、读完即拆，`switches.snmp_profile_id` 全程不动。前置已离线核过：.27 的 SSH 快照 `admin`/22 可用，SNMP 为 v3 `u1`/SHA/AES-128、community 空（符合 §7.6.9）。`NOTES.md` §八 由「待拍板」改为「四项全做」，§九 回写清单 7 条状态据实更新为 6 条已完成 + 1 条部分完成。
- **17:55:23** **A6 完成（全网 76 台 LLDP 邻接矩阵），产出 §15.5 的第一份量化数据：单侧声称 170 条有向链路、双向确认 126 条、端到端还原率 74.1%、可判定部分 92.0%（126/137）。** **关键结论是「还原率不足 100% 的主因不是本机配置」**——把 44 条单向拆开看：**30 条的对端 `lldpRemSysName` 是空字符串**（LLDP 的 system name TLV 是可选的，对端不上报就永远判不了双向，属结构性不可判定）、3 条指向未纳管设备（一个纯数字串疑似 IMEI、一个华为型号名 `DS-3E0510P-110W-E`、一个中文乱码）、**只有 11 条是「在库但没反向」**。这 11 条又全部来自 3 台设备（851/853/2876），而它们 `walk_column` 返回的是 `completed=True` + 0 行——**看起来像「没连任何设备」，实际上被 11 台指向**。用 GETNEXT 判落点才区分开：三台落点是 `1.3.6.1.2.1.1.1.0`（**跳出 LLDP 子树**）= **`lldpRemEntry` 未纳入 SNMP 读视图**（就是 §12 那条配置前置），对照组 111 落在子树内。**这正是 §4.3.1 那条「`walk_column` 的 0 行区分不了『表空』与『子树不存在』」的又一次实例**——而这次它伪装成「3 台孤岛设备」，若照单全收就会去改错的东西：把这 3 台的读视图配好，还原率也只从 74.1% 升到 **75.7%（+1.6 个点）**，**因果搞反就会去优化那个只值 1.6 个点的因素，而放过占 17.6% 的真因**。
- **17:55:23** **V7 §12 的 LLDP 列推导被实测证伪并更正：PortId 不是列 4，是列 7。** 原推导写「`lldpRemEntry` 列序 TimeMark=1 / LocalPortNum=2 / Index=3 / **PortId=4**」，实测**第 4 列是 `lldpRemChassisIdSubtype`——一个 1–7 的整数枚举**，按原口径读会拿到 `7`/`5` 这种数字当端口名，**而且不报任何错**，邻居会被挂到错误端口上而拓扑照样画得出来。**因为 `vendor/mibs` 没有 LLDP-MIB，不能凭记忆改**，所以定列号用的是可证伪的判据：先读每台 `sysName` 标量（`1.3.6.1.2.1.1.5.0`，MIB-II 标量、与争议无关）取**全批设备的 sysName 集合**，再看九列里哪一列的值与该集合有交集——**实测列 9 命中 3 个、其余八列全部 0**。**「行数即邻居数」这句仍然成立**（列 4–9 行数相同，实测 28/28）。
- **17:55:23** **`lldpRemLocalPortNum`（列 2）在华为设备上没有实例，连同列 1、3 也是 0 行，所以不读它。** `localPortNum` 改从 `lldpRemSysName` 的 **OID 索引第 2 段**解析（实测样例 `…1.1.9.8413.8.1` → timeMark=8413、**localPortNum=8**、remIndex=1），既避开不可访问的列也少一次往返；**列 7 与列 9 行数严格一致**（3/3、1/1、5/5）证明索引对齐正确。已回写 §12。
- **17:55:23** **探针教训第十次（§4.3.3 新增）：「静默覆盖」——探针不报错，但结果被冲掉。** A6 第一次跑完是**三个零**：还原率 `0.0%`、邻居 sysName 可解析 `0/170`、本机 sysName 归到本批设备 `0 台`。根因是标量结果与 walk 结果**写进同一个 dict 且用了同一个键名**（都叫 `sysname`），后写的把先写的覆盖了，于是 `x["sysname"].get("value")` 取不到键 → `to_id` 全 `None` → 双向判定必然全 False。**整个过程不报任何错**（dict 覆盖是 Python 正常语义）。两条教训：① **多个来源写进同一个容器时键名必须错开**——`dev_sysname` 与 `sysname` 只差一个词，但那是「本机名」与「邻居名」的区别，混用会让后面所有基于它的统计归零；② **多个指标同时为零，本身就是最强的信号**——单看「还原率 0%」完全能自圆其说（「这批设备 LLDP 本来就是单向的」），单看「可解析 0/170」也一样，但三个零同时出现不可能用任何现场原因解释。**这是「先查探针」最省时间的一种用法：先问「这个 0 是不是必然的」，而不是先给 0 找一个说得通的解释。** 修正后实测 74.1%——相差的不是几个百分点，而是全部。
- **17:55:23** **定列号的过程中，两个错误叠在一起看起来像「验证通过」，比单纯判错更危险。** 第一版判据用「值像不像整数」当端口标识的特征，于是把列 4 判成了 PortId——**而 V7 原来的错误推导恰好也是 4**，两者互相印证、判为「一致」；同时另一版判据拿**本机一台**的 sysName 去比列 9（列 9 装的是**邻居**的 sysName），必然 0 命中。**教训两条**：判据的特征不能选「像整数」这种 subtype 也满足的弱特征；**判据的参照物要对**，要用全集而不是单点。§15.5 的四条判据（只做「对方也看到我」不做端口互指、`completed=False` 不进分母、0 行单列、sysName 匹配不上照样进分母）与「0 邻居/读不到」的 GETNEXT 区分方法也已一并写入 §15.5。
- **17:55:23** **中文 sysName 的乱码是接收端的锅**（记入 §4.3.3 与 §15.5）：实测出现 `å\x9dæ\x84\x9fè¾¹ç\x95\x8cNSG`——PySNMP 返回的是**字节串**，必须按设备实际编码（多为 UTF-8）解码，沿用默认编码会把中文解成乱码，于是它**永远匹配不上库里存的值**，表现为「拓扑里有一台查不到来源的设备」。设备也可能用 GBK，解码策略要一并定，**列为待定项，本轮不自行拍板**。
- **18:10:09** **A9 结论确定：`ifAdminStatus` 的 SNMP SET 通道不可用，原因是 VACM 授权限制而非凭证问题。** `.27` 的 `GigabitEthernet0/0/5`（ifIndex 11）下发 SET `ifAdminStatus=down`，设备返回 **`errorStatus = 16 authorizationError`**，端口状态未变（`admin` 全程 1，回到基线）。**认证是通的**——同一套 v3 `u1`/SHA/AES-128 读所有表都正常，**被拒的是「写」这一步**。直接原因在 `running_config` L237：`snmp-agent group v3 nms01 privacy **read-view** HWview` **只声明了读视图、没有 `write-view`**。
- **18:10:09** **因此要更正一条容易推错的因果：`write_community` 为空、auth/priv 全对，都推不出 SET 可用。** 凭证正确只保证「身份认得出来」，能不能写由设备侧 VACM 授权决定，**那是现场配置，产品侧改任何字段都改不动**。连带把 §7.6.9.6 补成三条可执行要求：① 判「SET 可用」必须看返回值（SET 成功 **且** `ifAdminStatus` 读回确实变了 **且** 能恢复基线），不能看凭证齐不齐；② `authorizationError`(16) / `notWritable`(22) / `noAccess`(6) / `noSuchName`(2) 要**分开记**，它们指向的原因不同（授权 / 对象类型 / 视图范围 / OID 错）；③ **§5.6 的「`shutdown` 优先写 `ifAdminStatus`」要保留但不能当前提**——实测该通道在只配 `read-view` 的设备上不通，**Netmiko 兜底不是异常分支而是常态路径**，否则会在只配 `read-view` 的现场每一次阻断都白占一次 SSH。已回写 §15.3 与 §7.6.9.6。
- **18:10:09** **A9 里我自己差点把探针的构造错误写成设备的结论，这条同样要记。** 第一次跑 `apply` 返回 `AttributeError: 'int' object has no attribute 'getTagSet'`，脚本按预设分支记成了「SET 不可用」。**那是包根本没发出去**：`pysnmp==7.1.30` 的 `ObjectType.__init__` 标注是 `SimpleAsn1Type`，varbind 的值**必须传 pyasn1 对象**（正确类型是 `pysnmp.proto.rfc1902.Integer`，注意**不是** `pyasn1.type.Integer`——那个名字根本不存在，`pyasn1.type.univ.Integer` 才是 pyasn1 的整数类）。改对之后同一台设备回了 `authorizationError`，**证明设备确实收到了包**。**这里的关键是错误分类**：`exception` 是本地构造错、`error_indication` 是传输层失败，**这两者都不能归为「设备拒绝」**，脚本现在把它们与真正的 `errorStatus` 分开判，并有独立输出分支提示「本次不作任何设备结论」。修正方法同样来自 AGENTS.md 那条「查源码时才发现的，说明前一次是凭印象」——先看 `ObjectType.__init__` 的类型标注，再看 `set_cmd` 的签名，确认转换发生在 `resolve_with_mib`（需要 MIB），才没继续猜。
- **18:10:09** **A9 的实验端口选择本身也是判据设计的一部分**：`.27` 上 57 个接口里 45 个 `ifAdminStatus=2`（down），**选一个本来就是 down 的端口做 SET，读回还是 down，分不出「SET 生效」与「它本来就 down」**。最终选 `GE0/0/5`：`admin=1` 所以变化读回可观察（判据成立的前提），同时 `oper=2` 说明**物理链路本来就是断的**，down/up 不会中断任何真实流量——**风险最低又最有判别力的那一个**。
- **18:10:09** **A8 v2c 对照通过：§7.6.9 的 v2c 路径可用，`snmp_version` 三个取值全部验过。** `.27` 上 `dot1dTpFdbPort`（`1.3.6.1.2.1.17.4.3.1.2`，取数阶梯第③级）两侧各读一次：v3（SHA+AES-128）`completed=True` / 13 行 / **13 个唯一 MAC** / 0.206 秒，v2c `completed=True` / 13 行 / **13 个唯一 MAC** / 0.131 秒，**集合完全相等**。**两侧走的是同一个 `_userdata()` 的不同分支与同一个 `walk_column()`**，所以差异只可能来自协议版本本身——这正是要验的那条生产代码路径（它从没在真机上跑过，全网 77 台全是 v3）。**顺带得到一个有用的量化**：v3 比 v2c 慢约 **1.6 倍**（0.206s vs 0.131s），这是 USM 的认证 + 加密开销，可供 §2.5 估算 v3 与 v2c 的 `T_round` 差。已回写 §15.1 与 §7.6.9。
- **18:10:09** **A8 实测中更正了三处华为 VRP 命令语法，三处都是原计划里凭印象写的**（AGENTS.md 前置要求「华为 VRP 的命令必须实测」，这次是实测代价比预期大的一个例子）：① **所有 `snmp-agent` 配置命令必须先进 `system-view`**——用户视图 `<test>` 下一律 `Unrecognized command`。**第一次 enable 失败的真因是这个，不是命令写错**，而我当时先怀疑的是命令拼写；② **`snmp-agent sys-info version` 一次只接受一个参数**（`?` 给出的选项是 `all`/`v1`/`v2c`/`v3`，没有「一次列多个」这种写法），原计划的 `version v1 v2c v3` 是错的；**并且它是追加语义**——实测执行 `version v2c` 后配置行变成 `version v2c v3`，**原有 v3 没被覆盖**，所以 revert 只需撤掉 v2c、不必先重建 v3（恢复步骤因此比原计划更简单也更安全）；③ **`snmp-agent community read` 的 community 名必须 8–32 字符**（`STRING<8-32>`），7 字符的探测值被设备以 `Wrong parameter` 拒绝。
- **18:10:09** **踩到了 AGENTS.md 新记的那条「`?` 在参数已完整时会直接把命令执行掉」，而且是配置哈希比对抓出来的。** 探 `snmp-agent sys-info version v2c ?` 时，前一个 `?`（`version ?`，少一个参数）返回的是 `Incomplete command`、是安全的，我据此以为加了参数也安全——**结果 `version v2c` 后面可以 `<cr>`，`?` 被当成 `<cr>` 真下发了一发，设备当场开了 v2c**（并回 `Warning: SNMPv1/SNMPv2c is not secure`）。**这一发无回显、不报错，只有配置哈希变了才看得出来**（`3963c554…` → `04b013fe…`）。**教训写死：`?` 的安全性取决于当前命令串的完整度，同一条命令在不同参数位置行为完全相反**，「上一层安全」推不出「加了参数也安全」。这条已归入 AGENTS.md 那条 ★ 约束，本条补一个实例：**该约束不是「别用 `?`」，而是「每次都要重新判断当前这一层有没有必填参数」**。
- **18:10:09** **A8 收尾：设备哈希 `3963c5541a304e6a`、276 行，与实验前逐字节一致**（仅 v3、无 community；`undo snmp-agent sys-info version v2c` 与 `undo snmp-agent community read a8cmp2026` 均成功）。**「行数一致」不等于「内容一致」**——revert 脚本自己报的是行数相同，真正的判据是哈希。实验期间未执行任何 save / `save_config()`。另修掉 A8 脚本自己的三个 bug（`send_command` 在切视图后 expect 匹配失败会抛 `ReadTimeout` 并**掩盖真实异常**，改 `send_command_timing`；`cmd_compare` 是 async 而 `main()` 同步分发，表现为 `coroutine ... was never awaited` 且什么都不做；`read_config` 与改配置必须用同一种调用方式，否则会把「已改但读回失败」伪装成「命令失败」）。
- **18:13:22** **A 类 9 项收口：四项窗口内可做的（A4 / A6 / A9 / A8）已全部执行完毕，§十五 的分层表从「窗口内可做」改为「已做完」并补上四项结果与回写位置。** 结果一览：**A4** 77 台 × 20 轮 / 77.6 分钟，P95 中位 3.75s、范围 1.84–51.05s、`Load(P=60)=17.962`，**结论是下界、不给建议副本数**（4 秒 PySNMP 超时 + 「满 20 轮」的选择偏差，两者叠加低估 4.2 倍），且 **15 台已超 `COLLECT_TIMEOUT_SEC=30`**；**A6** 170 条有向链路 / 126 条双向，**端到端 74.1%**、**可判定部分 92.0%**，主因是**对端不上报 `lldpRemSysName`**（占 30/44 条单向）而非本机配置，顺带**证伪 §12 的「PortId=4」**（实为列 7，第 4 列是 subtype 整数）；**A9** SET 返回 **`authorizationError`(16)**，根因是只配了 `read-view` 没有 `write-view`，**`enforce` 只能走 CLI** 且 Netmiko 是常态路径；**A8** **通过**（v3 13 MAC / v2c 13 MAC 集合相等，v3 慢约 1.6 倍），**设备哈希 `3963c5541a304e6a` 与实验前逐字节一致**。**至此 A 类 9 项的状态是：4 项做完、4 项永久接受、1 项（A3）留作离线。** 唯一因偏差未能定案的是 **A4 的绝对值**——**样本量够了（每台 20 轮）但样本是偏的**（§2.5 的更正框），待放宽 PySNMP 超时后重测；**这是「做完了」与「有结论」的区别，本轮如实分开记**。`test/2026-10-14-a-class-test-plan/NOTES.md` 新增 §十一（A6）、§十二（A9 与 A8），连同 §十（A4）构成四项的完整过程记录。最终校验：12 个改动文件**零 CRLF 污染**、`Ran 125 tests ... OK`。**全部改动未做 git commit。**

### 批量登记的逗号单点列表被前端改写成闭区间，一次用户实测查出的静默多探（V7 §4.3.6 新增约束）

- **15:05:28** **前端按时间预算切段时无条件写成 `首-尾` 闭区间，把用户写的逗号单点列表也合成了区间。** 用户实测：填 `10.51.6.62,192.127.8.2`（**2 个地址**）报「这一段有 3058434501 个地址，单次请求最多 128 个」。`app.js` 的 `splitRangeIntoBatches` 把点展开后逐段 `first + "-" + last`，两个点于是变成 `10.51.6.62-192.127.8.2`，后端按区间一算正是 3058434501（已用 `ipaddress` 复算核对，分毫不差）。**后端一行没错**——`iprange._split` 本来就支持逗号列表，是前端把语法合法但语义不同的东西发了过去。
- **15:05:28` 同一个缺陷还有两个方向，后果比报错严重。** ① **跨子网**：报一个离谱的数字，用户只写了 2 个地址却看到 30 亿，**错误信息指向的地方和真正的原因差了十万八千里**，不查前端就会一直怀疑自己是不是写错网段。② **同一子网：它根本不报错**——`10.1.1.5,10.1.1.9` 被改写成 `10.1.1.5-10.1.1.9`，后端老老实实探了 **5 个**地址；多出来那 3 个若真有设备，**会被登记进台账**，是一次用户没要求的写操作，且结果表里看不出哪些是用户点名的。**「静默多做的写操作」比「报一个错的错」严重**，所以这条不能只靠后端兜底。③ **混写最隐蔽**：`10.1.1.0/29,10.1.1.20` 展开后末点与前点不相邻，一样被合成大区间。
- **15:05:28` 改法：切段只允许两种写法——本来就连续的点段压成闭区间，不连续的点用逗号原样列出。** 新增 `chunkToIpText()` 按连续段分组、组间用逗号连：`10.1.1.5,10.1.1.6,10.1.1.9` → `10.1.1.5-10.1.1.6,10.1.1.9`（邻近的仍然压成一条区间，可读性不丢；不连续的不摊成区间）。逗号列表本来就是后端支持的三种写法之一，**后端不需要改任何东西**。分段的时间预算、`BATCH_CHUNK`、`BATCH_LIMIT` 与 `PROBE_BATCH_*` 一个字未动。
- **15:05:28` 判据写成不变式才牢靠：「前端提交出去的地址集合 == 用户写的地址集合」（不多不少）。** 只断言「每段不超过 N 个」这次也是满足的，照样出事——**指标满足而性质被破坏，是这类 bug 最容易被放过的地方**。回归里两条都留：函数级用「不变式」扫一组样本，端到端用「明细里出现的 IP 必须就是用户点名的那几个」。
- **15:05:28` 回写 V7 §4.3.6：新增「前端切段不得改写用户写的地址集合」一条约束。** 原节只写了后端接受三种写法，**没写前端不得改写**，于是一份完全符合规格的前端也能出这个事。三个子网/同子网/混写三个方向与不变式判据都写进 V7，并写明「静默多做的写操作比报错的错严重」。
- **15:05:28` 回归落 `test/2026-10-14-comma-ip-list/`（三件，共 44 项全过）。** ① `check_split.js` **16/16**：从 `app.js` 按名字把 `splitRangeIntoBatches` / `chunkToIpText` / `ipToInt` / `intToIp` 抽出来在 Node 里跑——**纯计算不需要页面，更不需要真发一次批量登记去碰真设备**；覆盖用户报的那一例、同子段不越界、邻近点仍压成区间、CIDR、反写纠正、四种分隔符、CIDR 混写、4096 护栏、空与非法输入，以及那条不变式。② `verify_against_iprange.py` **22/22**：把前端切出的每一段交给后端 `iprange` 展开，与原输入展开出的集合**逐个比对**（多 / 少 / 单段超 `SCAN_LIMIT` 三件事）。**为什么两端都要验**：这次正是「前端改写、后端照单全收」，**任何一端单独看都没错**。③ `probe_comma_list.js` **6/6**：界面上真填用户那一串，看提交出去的 payload 与明细里的 IP（假 `fetch` 拦掉批量登记，跑完核对台账仍是 77 台、`探针假设备` 0 条）。
- **15:05:28` 期望值一律从地址数推导，不写死段数——这次我自己踩了一次。** 初版断言 `/30` 应合成一段、反写的 60 个地址应是一段，结果 `/30` 是 4 个地址按每段 3 个切两段、60 个地址切 20 段，两条都红。**红的是断言不是代码**，而这正是本仓库反复记的那条：写死的期望值在参数一改时集体报错，会把注意力从真问题上引开。已改成「每段 ≤ BATCH_CHUNK 且合起来正好 N 个」。
- **15:05:28` 全量回归：单测 125 项、布局探针 47 项、`probe_ui_rebind.js` 26 项，全部通过。** 后端与表结构未动。

### 交换机页布局：两张登记表单收进对话框，台账成为视口焦点（纯呈现层，`test/2026-10-14-switches-layout/`）

- **14:47:21** **「交换机登记」「批量登记」两张表单卡片收进一个带页签的对话框（单台 / 批量），页面上只剩一行登记动作条 + 台账卡片；台账表格改为按视口算高度、内部滚动。** **为什么要改**：原来首屏要先滚过约 300px 的单台表单与一整张批量卡片（含提示条与字段）才看得到台账，而台账才是这块页面天天要用的东西；批量登记与批量探测跑完之后，两张 `max-height=420` 的明细表还会**继续常驻**在页面下方，把台账越挤越低。**只改呈现层**：接口、字段、后端一行未动，`app.js` 里与后端对齐的分段常量（`BATCH_LIMIT` / `BATCH_CHUNK` / `PROBE_BATCH_*`）与计算式一字未动，`test_rules.py` 那 4 条前端常量对齐测试不受影响。
- **14:47:21** **过程状态与结论拆成两处，各归其位。** 过程条 `{ text, cur, total }` **只在操作进行中存在，跑完在 `finally` 里置空**——进度留在页面上不撤，过一会儿就没人知道它说的是哪一次操作，而它还占着台账上方的位置。跑完的结论落成台账卡片下方那一行摘要（数字直接由 `batchResult` / `probeBatchResult` 渲染，不另造文案），明细按「查看明细」展开、再点「清空」收走。**批量登记提交后对话框立即关闭**，否则进度条被对话框挡着看不见，而这趟要跑几分钟；单台登记则相反——**提交后对话框不关**，只清名称 / IP / 型号，**档案选择保留**：机房是连着敲十几台的，每台重开对话框、每台重选档案纯属折磨，而换档案是有后果的动作，不该顺手带进下一台。
- **14:47:21** **明细表默认折叠，但不删。** V7 §4.3.6 要求批量登记的三类结果在界面上是三种颜色（分不清「地址填错 / 凭证不对 / 本来就在台账里」），§4.3.7 要求批量重探逐台结果可见——两张表原样保留、一个字节没少，只是默认不摊开。**「折叠」不是「丢弃」**，V7 也没有为此改动。
- **14:47:21` :height` 窄屏要传空串而不是 `undefined`，这是 Element Plus 的一个坑。** 它的 `setHeight` 只在值是数字或字符串时才写 `style`，两者都不是时**原样保留上一次的 style**——于是一旦在宽屏量过高度，切到窄屏会留着一张 509px 的表，看上去像「没生效」。改成 `:height="ledgerTableHeight || ''"`。
- **14:47:21` 高度算式错了两版，都是探针量出来的、不是看代码看出来的。** ① **拿 `.el-main` 的底边当基准 → 量出 6777px，整页照旧滚**：主区高度是内容撑出来的，表格还是自然高度时页面就比视口高，底边落在几千像素之下，算出来的「可用高度」比整张表还高。② **把主区内容顶当成视口顶 → 上面 56px 的头栏被当它不存在**，整页多出 76px、滚动条一条没消；逐个量盒子才发现这 56px 的出处（按「我以为的层级」加起来 282px，表格上沿却量到 338px）。**「找不到」就是还没量对，不是「差一点」。** 另有第三处：漏算主区下内边距。**少算任何一段都会让整页多一截高度。**
- **14:47:21` 什么时候要重量，改用 `ResizeObserver` 盯 `.el-main` 与台账卡片，不再手写触发条件。** 可用高度不只随窗口变：顶部 error 条出现、页头那句话折行、台账从空状态变成有表、摘要行长出来，每一个都会挪动表格的起始位置。靠 `refresh` / `hashchange` / `resize` 去凑早晚会漏一项，漏掉的表现是「页面莫名其妙多出一截滚动条」。**不会死循环**：算式只取决于表格**上沿**，而上沿与表格自己多高无关，第二次算出来相同、尺寸不再变化，观察器也就不会再触发。窄屏（`innerWidth <= 960`，与 `app.css` 媒体查询同一个数）或算出不足 240px 时回落到自然高度、整页滚动；卡片被 `v-show` 藏起来时同样置空，避免切回来之前撑着一个离谱高度。
- **14:47:21` 「已登记」卡片内部的 `.table-tools`（搜索 + 3 个筛选）必须留在原地，不能挪到外面的动作条上。** `test/2026-10-12-device-verify/probe_ui_rebind.js` 靠「卡片头含『已登记』」+ 卡片内 `.table-tools` + **恰好 3 个** `.el-select` 定位台账，共 26 条断言。挪走会让它静默失效，而失效的方式是「探针不再报错、也不再验证任何东西」。该探针重跑 26 / 26 通过。
- **14:47:21` 浏览器探针 `test/2026-10-14-switches-layout/probe_layout.js` 落盘，47 项全过；单测 125 项全过。** 探针覆盖首屏只剩一张表、对话框懒挂载、5 + 3 字段与两条提示原样保留、1600×900 下台账 509px 且 `scrollH == innerH == 900`、900×700 退回整页滚动且无横向溢出、过程条出现并带真在走的进度、跑完消失、摘要出现后整页仍不滚动、明细默认折叠 / 展开后三色标签齐全、单台登记成功后对话框不关而 IP 与名称被清空且档案保留。**全程不连设备、不写库**：批量登记与单台登记都用注入的假 `fetch` 拦掉，跑完核对台账仍是 77 台、假设备 0 台。**未跑 `probe_ui_macsource.js`**——它会点「重新探测」，那会真连设备并写库，本次是布局调整，不该由它触发。
- **14:47:21` 探针自己的三个坑，记下来免得下次再犯。** ① `document.querySelectorAll(".el-table")` 把其它 `v-show` 隐藏页面的表一起数进来，「首屏只有一张表」因此恒假。② **对话框是 `position: fixed`，它内部每个元素的 `offsetParent` 都是 `null`**——用 `offsetParent` 判可见性会把页签内所有东西判成不可见，「单台页签有 5 个字段」永远数出 0。③ `el.click()` 打不开 Element Plus 的下拉（弹层在 teleport 出去的位置，开合走真实指针序列），于是「SNMP 档案必选」把提交提前挡回来，现象是「点了提交但什么都没发生」，很容易被误判成界面坏了；改用 `Input.dispatchMouseEvent` 发真实鼠标事件。另：假 `fetch` 瞬间返回时循环在断言跑到之前就结束，「过程条出现」永远验不到——**不是功能没做，是快到没法观察**。
- **14:47:21` Node 模板字符串里两个隐蔽的坑。** 反斜杠会被吃掉一层：`/\/api\/v1\/switches$/` 实际是 `//api/v1/switches$/`，开头的 `//` 把后半截变成注释；**注释里写反引号会当场把模板字符串截断**，报出来的位置指向下一段 `evaluate`，与真正的原因差了十万八千里。两处都在假 `fetch` 注入里，改用 `endsWith` 并把说明移到模板外面。
- **14:47:21` 顺带修一处旧探针的陈旧夹具：`probe_ui_rebind.js` 把台数写死成 8**（库里早已 77 台），改成从表头读分母。**一条与改动无关的红断言会让人误以为是自己刚把界面改坏了**，下次就懒得看它了。
- **14:47:21` 明确记账：`test/2026-10-12-device-verify/check_switches_page.js` 5 条 FAIL 未修，且与本次无关。** 全部是数据与列漂移：表头 10 列（实际 12，`固件版本` 是 14 日 11:37:24 加的）、按 `heads.indexOf` 取列导致索引串位、写死「已探测的 8 台」、以及这些设备已经有 `last_collect_time`。**证据**：本次 `index.html` 的 diff 里 `el-table-column` 删除 0 行、新增 25 行且全在新增的对话框与明细表里，台账自身的列定义一行未动。修它们属于对齐 10-14 加列那次改动，是另一件事。
- **14:47:21` 查了 V7 §1.6 全部项目，没有可参照的现成做法，本节布局为自写。** 已查：PySNMP / Netmiko / Celery+Redis / Netdisco / netdisco-mibs / PacketFence / FreeNAC / ntc-templates / Oxidized / NetBox / ntopng —— 全部是协议栈、采集、解析或凭据管理的参照，**没有「后台台账页怎么排版」这一类**；不新增依赖，仍只用锁定版本的 Vue 与 Element Plus。V7 未改动，理由见 `test/2026-10-14-switches-layout/NOTES.md` 开头。

### 断连前最后一轮纯读采集：B1–B5 全部执行，并回写 V7 §4.3.3 / §4.3.4 / §15.1 / §十二（`test/2026-10-14-dot27-collection/`）

- **14:01:27** **落盘 `test/2026-10-14-dot27-collection/`（NOTES + 5 个脚本 + 6 份产物），缺口清单的 B 类五项执行完毕，断连前的最后窗口关闭。** **为什么是现在做**：B 类是「必须真机、且只有 .27 这一台可写设备」的纯读项，断连后永久失去——A 类 9 项补不了是因为需要其他固件/更多设备，B 类补得了却只能靠这台。逐条结论：B1 在本机跑出 20 轮 `T_snmp`（20/20 有效、0 作废、每轮行数一致，中位 1.02s / **P95 1.56s** / 最大 1.79s / 标准差 0.216s）；B2 端口映射两列逐值比对通过（私有 52 / 兜底 52，逐索引 0 处不同、值集合交集 52/52）；B3 `display current-configuration` 连跑 3 次均 275 行 / 5782 字符、`-- More --` 残留 0 处、与 10-14 基线等长；B4 `sysObjectID` 企业号确为 **56813**、Q-BRIDGE **子树实装但表空**；B5 四通道全部可读（ARP 7、`ifName`/`ifOperStatus` 57/57、PVID 52、LLDP 2）。**五项里三项带出原清单没预料到的结论，见下三条。**
- **14:01:27** **最重要的一条：华为私有 MIB 分两棵子树（`1.3.6.1.4.1.2011` 与 `1.3.6.1.4.1.56813`，同后缀 `5.25.42.*`），只测一棵会得出相反结论。** 本机上 2011 那棵的 MAC / 映射 / PVID 三列**全 0 行**、56813 那棵是 8 / 52 / 52 行——**2011 那棵在它的 agent 里根本不存在**，GETNEXT 落点精确跳到 `1.3.6.1.4.1.56813.5.2.…`。**为什么必须回写**：§4.3.4 的 OID 说明此前**只写了 2011 那棵**，照它实现的采集会在这种设备上恒读 0 行，进而按 §4.5 把在线终端判成离线；而库里的 `mac_source = snmp_l2mam` **是对的**（`_probe_async` 第 2 级会两棵都试）。已补 §4.3.4 的两棵对照表，并在 §4.3.4 与 §4.3.3 都写明**判子树在不在要用 GETNEXT 看落点，不要拿 0 行反推**。同表还暴露 320、362 那两台「私有列 0 行」的旧判断**可能也只测了 2011**，已标为待复核、不当定论继承——断连后无法再验。
- **14:01:27** **`walk_column` 的 `completed=True, rows=0` 区分不了「表存在但空」与「表根本不存在」，已在 §4.3.3 立对照表。** 两者的处置含义正好相反：表空要按 §4.3 记**成功的空表**（这台此刻没有 MAC），子树不存在则该走阶梯下一级、**绝不能**当成「这台没有 MAC」。**为什么以前没发现**：GETBULK 从不存在的子树出发会直接越过去、落在别的树上，`split_by_column` 挑不出 varbind，于是判 `end_of_column` ——**「越过去」和「走到头」在返回值上完全一样**。本机恰好同时给出两种状态（Q-BRIDGE 表空 / 私有 2011 不存在），是现成的对照样本。现有分工仍是安全的（`mac_probe._has_rows` 用**前缀匹配**判表在不在，采集只读探测已命中的那张表），**但这个前提是隐含的，不写下来后人一定会拿 `walk_column` 的 0 行去反推表的有无**。
- **14:01:27** **§4.3.4 的「两列 ifIndex 是否一致」缺口已补，但只在单台单固件上。** 结论：V200R022C00SPC500 上私有列与兜底列**逐索引完全一致、值集合交集 52/52**，该节「逐值比对通过前只承认『兜底有行』、不承认『兜底等价』」的限制**在本机解除**。**同时写死了两条边界**：全网 21 台仍未验，且六台表里 406 是私有 58 行 / 兜底 51 行、**行数都不同**，等价性在那里很可能不成立——**单台等价不等于通则**，不写死就会被后人当成通则继承。
- **14:01:27** **B1 的口径修正：「7 列」是错的，正确是 6 列。** 原清单照抄 10-13 的 `measure_fleet_t_snmp.py`，而 §4.3.4 第 1 条定论 `mac_source='snmp_l2mam'` **不读任何映射列**（MAC 表已给 ifIndex），该定论**晚于**那次测量。**连带结论**：全网 21 台的 `T_snmp` 因此**比 §4.3.4 口径多读一列、偏保守**（那列实测只要 0.10–0.35 秒，影响不大）——已写进 §15.1，**容量表引用时要注明，且 21 台的 7 列样本不得与本机的 6 列样本直接比**。20 轮的价值主要在**轮间波动**：最大值是中位数的 1.75 倍、标准差占中位数 21%，**n=3 会把这层波动整个漏掉**；同时它是唯一达到 §2.5 样本量要求的设备，但 **21 台仍是 n=3，按台的样本量缺口没补**。
- **14:01:27** **B4 只补了一半，A1 不算关闭。** Q-BRIDGE `dot1qTpFdbPort` 的 GETNEXT 落点是 `1.3.6.1.2.1.17.7.1.4.1.0`、**仍在 `…17.7` 内**，所以是**子树实装、表存在但空**（同机 BRIDGE 兜底列有 12 行）——**补上的是「表空」这个样本，「有行」的样本仍然零**。因此 §15.1 里「Q-BRIDGE 标准表没有可用样本」这句话改为更精确的表述：仍无「有行」样本，**空表的耗时更不能冒充有行的耗时**。§15.1 的三类缺口汇总段同步改成进度表，三类各有进展但**一类都没全清**。
- **14:01:27** **LLDP 能读是配置前提，不是代码能力，已写进 §十二。** 本机 running-config 里 `snmp-agent mib-view included HWview internet` 与 `… HWview lldpRemEntry` 并列，**因为 LLDP 的根 `1.0.8802` 不在 `internet`（`1.3.6.1`）之下**——只含 `internet` 的视图读不到 LLDP，而**失败表现（walk 失败或 0 行）与「对端没开 LLDP」完全一样，现场必然归因错**。这是**代码绕不过的部署前置条件**，须进部署文档与 §15.5 验收前提。同节补上列 OID 的推导（`vendor/mibs` 无 LLDP-MIB，按外部 MIB 手拼：`lldpRemPortId` = `1.0.8802.1.1.2.1.4.1.1.4`，行数即邻居数），并写明**别用 entry 基址 `…2.1.4.1.1` walk**——那会把整行 6+ 列全拉回来，行数是 varbind 数不是邻居数，与其他地方的「行数」不可比。同一份配置还反证了一件事：`HWview` 含整个 `internet`（含 `1.3.6.1.4.1.2011`），**所以私有子树读到 0 行不是视图限制**，排除了这个候选成因。
- **14:01:27** **「把探针的错当成设备的缺陷」从四次涨到六次，第五、六次是同一个脚本里连着犯的两回。** ① 只测了私有 MIB 的 2011 那棵就断言「私有表不可用、库里判定错误」——**是自己 OID 选错**；② 分页判据里写死「首行应当是 `sysname`」、实测首行是 `!Software Version`，于是判 False——**是判据错不是设备错**。两次都是被「三张私有表同时 0 行、三张标准表同时有行」这个整齐得可疑的模式逼出的自检抓住的。**新增的判据：把「我以为应该是什么」写成判据，等于给自己埋一个假阳性；判据本身必须能被证伪。** 已随 §4.3.3 留档。
- **14:01:27** **缺口清单 `test/2026-10-14-gap-list/NOTES.md` 同步更新**：B 类五行补「状态」列（B1/B2/B3/B5 ✅、B4 ⚠ 部分）、B1 的「7 列口径」原话标注修正、第六节推进顺序第 1 步划掉并写明「断连前不再有可做的事」、第七节回写状态表新增 B1–B5 一行（**已回写**）。**C5 与 D2 两项仍待拍板，状态未动。** 本目录 `running_config_full.txt` 含设备侧密文（`cipher` / `irreversible-cipher` / `local-engineid`），与 10-14 基线同一处理口径——**若要收紧，两份文件需一并处理**，不单改新文件。

### 新增 `scripts/netpulse.ps1`：本机服务的启停与状态（2026-10-14 14:00）

- **14:00:33** **新增 `scripts/netpulse.ps1`，支持 `status` / `start` / `stop` / `restart` / `foreground`。** 仓库里原本**没有**任何启动脚本，手动启动只有一条命令（`cd backend; .\.venv\Scripts\python.exe -m netpulse.main`）。**这不是审美问题，是可复现性问题**：每次「服务访问不了」都要重新拼命令、重新找旧进程，多半还会拼错工作目录。脚本补上三件手工做的事：① **停的时候按监听端口找 PID，不按进程名**——按进程名会把无关的 python 一起杀掉，而本机可能还有达梦的工具进程；② 启动前检查前置条件（`.venv` / `dm8/netpulse.pwd` / 达梦 5236 在不在监听），少一样就早说，**别等界面上只剩一句「请求失败」**；③ 日志落 `backend/.runtime/server.{out,err}.log`，**该目录已在 `.gitignore` 里**，不会有运行日志被提交进仓库。默认动作是 `status`，省略动作时只查状态、不做任何改动。
- **14:00:33** **脚本只管应用进程，不管达梦，也不管 Redis。** 达梦是独立服务（`dm8/docker-compose.yml`），Redis 一期用不到——`main.py` 的 `FileReplicaStore` 把副本数写在文件里，**根本没连 Redis**；应用也不挂载 Docker socket、不自己启停容器（AGENTS.md 的 must）。脚本里检查达梦 5236 只是**提前说一声**，不是要去启它。
- **14:00:33` 启动必须用 `Start-Process` 起独立进程，不要用 `&` 或 `Start-Job`。** 前两者都会把服务挂在当前 PowerShell 会话上：**会话一关服务就没了**，从 IDE 终端或计划任务调用时更是直接不返回。本次开发中就踩到过——服务挂在工具会话的后台命令上，会话重启时进程被一起带走，表现就是「服务突然访问不了」，而原因不在代码里。
- **14:00:33` `.ps1` 必须存成带 BOM 的 UTF-8，否则 Windows PowerShell 5.1 会按 GBK 读脚本。** 实测踩过：UTF-8 无 BOM 时中文注释与字符串被按 GBK 解码，一个全角逗号变成乱码字符后**把整段语法带崩**（报 `MissingExpressionAfterToken`，报错位置还落在不相干的行上，看起来像脚本写坏了）。**这与 AGENTS.md「行尾符一律 LF」不冲突**：LF 是行尾符，BOM 是文件头标记，两者独立；本脚本仍是 LF，仓库其余文件仍是无 BOM 的 UTF-8。
- **14:00:33` 停服务之后要等端口真的释放再启。** 脚本停完会轮询端口最多 5 秒，`Start-Process` 紧跟着启动时若撞 10048 会静默失败，而现象是「命令返回了、服务却没起来」。这是「先查探针再归因设备」的同款：撞端口时先看端口状态，别急着改代码。
- **14:00:33` 已实测四个动作**：`status` 正确报出「在跑：PID 60436，端口 8080」；`restart` 停掉旧进程、等待端口释放、起新进程并等到端口监听才返回（PID 60436 → 62272）；启动后首页返回 HTTP 200 / 806 行 HTML，`server.err.log` 无异常。

### 批量重探已登记设备（V7 §4.3.7 新增）

- **11:37:24** **新增 `POST /api/v1/switches/batch-probe`（body `{"switch_ids": [...]}`）与界面上的「批量探测」按钮。** 台账表格加选择列（可多选）与序号列，工具栏按选中台数启用按钮，逐台结果用一张表呈现（MAC 来源、型号、固件、回填标记、失败原因）。**为什么必须有这个接口，而不是让人一台一台点**：上一条刚查明 `switches.firmware_version` 是 10-14 才加的列、加列不回填历史行，于是存量 77 台这一列全是 NULL，而它是 §5.2 第 6 条 `isolate_vlan` 固件白名单的键——逐台点 77 次在操作上不成立，把回填写进 `.sql` 又会让「执行这条脚本」静默变成「对全网发一轮 SNMP」。这条是第三条路：人工发起、逐台留审计、结果逐台可见；它同时是 §十八「固件升级后不会自动重探」的人工兜底（**自动重探仍未实现，待补项不变**）。
- **11:37:24** **批量重探是写操作，单台预算必须大于批量登记：`services.BATCH_REPROBE_BUDGET = 75.0`，不小于 `mac_probe.BATCH_PROBE_BUDGET`（60）。** **这条是本次最容易出事的地方**：批量登记里探不通就「不登记」，判错只影响这一台能不能进台账；批量重探是刷新已在册的结论，判错会把**库里已有的正确结论覆盖成 unknown**。现场 21 台里有 2 台（320、362）只有走 CLI 才读得到 FDB，那三级加起来实测就要几十秒——预算一旦被「顺手统一」到更小的值，**重探一次就等于把这几台刷坏**。已加规则测试 `test_batch_reprobe_must_not_reuse_the_registration_budget` 守着（写这条测试时它当场抓到我第一版取的 45 秒比 60 还小，已改）。
- **11:37:24** **同一台绝不探两遍**：批量阶段并发探出的结论交给 `probe_mac_source(probed=...)` 落库，该参数与 `create_switch` 的同名参数同一口径。**两次探测的结论可能不同，于是「结果表里显示的」与「真正落库的那份」不是同一份，排查时一直盯着的是前者**——这个坑在批量登记时踩过。`probe_mac_source` 因此新增 `probed` 参数：给了它就不再发起任何设备连接。
- **11:37:24** **停用与不存在的 id 不占网络往返**，逐台校验放在探测之前，原因码 `"switch"`（与单台接口的 404 同义）。**已停用的设备不再参与任何判断，刷它的 `mac_source` 没有意义。**
- **11:37:24** **「未探测」不算「失败」。** `probe_disabled` 与 §15.1 未通过都让 `failed` 保持 0——前者是运维自己关的开关，后者是还没具备能力，报成「失败」会让人以为设备出了问题。返回体 `total` / `probed` / `unchanged` / `failed` / `firmware_filled` 五个数加逐台 `results`，界面的「未探测」由 `total - probed - failed` 反推。**`firmware_filled` 单独计数，是因为「补上了几台固件」比「探测成功几台」有用得多。**
- **11:37:24** **单台接口顺带回报 `firmware_changed`。** 界面上「批量探测成功 N 台」本身不说明白干成了什么，说清的是「补上固件 N 台」。`probe_mac_source` 因此在返回体里加 `firmware_changed`，让批量汇总能数得出来。
- **11:37:24** **前端新增 `PROBE_BATCH_SECONDS` / `PROBE_BATCH_WORKERS` / `PROBE_BATCH_PER_SWITCH` / `PROBE_BATCH_LIMIT` 四个常量**，与后端 `BATCH_REPROBE_BUDGET` / `BATCH_PROBE_WORKERS` / `BATCH_REPROBE_LIMIT` 一一对应，并加规则测试 `test_frontend_reprobe_chunk_constants_match_the_backend` 比对。**分段依据是时间预算不是台数**，与批量登记同一口径（见 §4.3.6）；两边各写一份时很容易只改一边，用户看到的界和真正的界就不是一回事。
- **11:37:24** **主表新增「固件版本」列，空值显示「未回填」标签并带提示。** **这推翻了下面 10:57:47 那条里「界面暂不显示这一列，等 enforce 落地时一起决定放哪」的决定**——理由是本功能做完之后，用户需要**看得见哪些还没回填**，否则点完批量探测仍然不知道有没有效果。空值不等于「设备没有固件」，多半是还没探测过（这一列 10-14 才加）。
- **11:37:24** **测试 115 → 125 项。** `test_dm.BatchProbeDmTests` 七项（逐台落库与顺序、停用与不存在的不占网络往返、一台抛异常不带走整段且已落库的确实留住了、空列表与超上限的拒绝、重复 id 去重只探一次、探测开关关着时不发包且 `failed` 为 0、汇总审计）；`test_rules` 三项（新路由已注册、预算不得复用登记的值、前后端分段常量对齐）。规则测试那条同源于既有 `test_rules` 里前端常量对齐的写法。
- **11:37:24** **真机端到端验证（`test/2026-10-14-firmware-null/verify_batch_probe.py`）：对两台真设备并发探测，两台的固件都从 NULL 正确回填（`V200R010C00SPC600` 与 `V100R006C05`），`mac_source` 未变，不存在的 id 报 `switch`，`total=3 probed=2 unchanged=2 failed=1 firmware_filled=2`。** 验证包在一个事务里，结束后 `rollback()`，设备探测是真发生的（只读 SNMP），**库里的改动一步也没留**。
- **11:37:24** **修正 CHANGELOG 第 126 行一处历史乱码**（「第一??拿到」→「第一次拿到」）。纯文本损坏，不涉及结论。

### 断连后开发缺口清单落盘，顺带记两处「代码守卫的措辞已过期」（`test/2026-10-14-gap-list/`）

- **11:12:48** **落盘 `test/2026-10-14-gap-list/NOTES.md`**：评估「断开交换机连接后，已有实测信息是否足够支撑后续开发」，缺口按四类列成可执行清单——A 类 9 项（必须真机、但 .27 一台补不了：Q-BRIDGE 零样本、其他固件的写入类行为、§15.2 第 2/3 项仿真、每台 20 样本的 P95、>5000 条 FDB、§15.5 拓扑、§15.7 ARP VLAN context、SNMPv3、`ifAdminStatus` 的 SNMP SET）、B 类 5 项（.27 上纯读可补、断连后永久失去：检测侧 20 轮 `T_snmp`、端口映射两列 ifIndex 逐值比对、`display current-configuration` 分页边界、Q-BRIDGE 探测、ARP/接口/VLAN/LLDP 四通道）、C 类 5 项、D 类 3 项。**结论分层：写代码够用，宣布「检测链路与阻断闭环已过实测」不够用。** 清单末尾逐条标了回写 V7 的位置与状态，其中 D2 与 C5 是待办。
- **11:12:48** **`snmp_source.py` 的两条守卫措辞已与实测状态不符**，实现采集时必须重判，不能照抄：① `MacSource.walk` 拒绝理由写着「§15.1 尚未用华为样本对账」——**对账 2026-10-13 已完成**（`hwdbDynFdbTable` 与 CLI 一致率 99.5%）；② `cli_fallback` 写着「V200/V600 夹具未通过」——**V200 模板已通过，V600 夹具已取得**（`fdb_raw_display_v600_407.txt`，215 行，两侧一致率 100%），未通过的只剩「ntc-templates 对 V600 夹具的解析」这一项。两条守卫的存在理由仍然成立（一期不采集、CLI 回退关闭），但**理由文本会误导后来者以为对账还没做**，这正是 §4.3.1 那四次「先查设备不先查探针」的同款风险。
- **11:12:48** **V7 §15.1 表第 2437 行「CLI 样本（V600）｜未取得」已过期，尚未回写**（见缺口清单 D2）。按 AGENTS.md「结论必须回写 V7」，这一条本该在 2026-10-13 取得夹具时就改，漏了。回写时要标注「ntc-templates 对 V600 夹具是否通过仍未验」，不要写成整项已完成。

### `isolate_vlan` 语义错配定案：走方向②（V7 §5.2 第 6 条、§5.5、§5.6 第 2 条、§7.3、§7.4、§15.4、§15.9、§十八）

- **10:57:47** **定案：`isolate_vlan` 只在已实测支持隔离 VLAN 命令的固件上执行，其余固件一律降级为 `shutdown`。** 前提是 2026-10-14 在 V200R022C00SPC500 上的实测：`isolate-port vlan` / `port isolate vlan` / `isolate-port enable` **三条全部报 `Error: Wrong parameter`**，唯一被接受的 `port-isolate enable` 落的是**二层隔离组**（`port-isolate enable group 1`），组内端口互相隔离、**不涉及 VLAN**，`port default vlan` 保持不变。**为什么不选方向①（改用隔离组）**：① 那要把 `switch_ports.isolate_vlan_id` 的语义从「隔离 VLAN 号」改成「隔离组号」，一列两义，还与 `block_policies.action='isolate_vlan'` 的字面含义对不上，§5.6 第 5 条的恢复算法也得按两种语义分叉；② **隔离组的隔离效果本身一条都没验过**——同组端口是否真互相隔离、会不会连带隔离到上联、与 VLAN 表是否彻底无关。拿一个未验证的语义去替换一个已定义的语义，只会把一处未知换成两处未知。方向② 不动任何已有列的语义，且与「只有 `role='user'` 才可阻断」的白名单护栏、§二十一「未确认固件不得 apply」是同一条保守口径。
- **10:57:47** **降级是「往激进方向走」，所以禁止静默替换。** `isolate_vlan` 保留二层可达性，`shutdown` 是断链路——把温和的动作悄悄执行成激进的动作，等于运维以为做了隔离、实际把人踢下线了。§5.2 第 6 条定三条可见性要求：`block_records.action_taken` 写**实际执行**的动作，策略表 `block_policies.action` 仍是 `isolate_vlan`，**两列的差值本身就是降级这件事，因此不加新列**；`detection_events.detail` 写 `requested=isolate_vlan executed=shutdown reason=firmware_not_confirmed`；审计照常留痕。
- **10:57:47** **固件能力判定排在 §5.5 预检之前。** 预检读 VLAN 表、判的是「策略 VLAN 在不在、上联放行没有」，与「这台有没有隔离命令」无关；先跑预检会白读一次定点 GET，更坏的是让「预检 `pass`」被后来的人误读成「这台支持 `isolate_vlan`」。
- **10:57:47** **新增 `switches.firmware_version`**（V7 §7.3 / §7.4，`sql/dm8/006_firmware_version.sql`，已在开发库 `dm8-NetPulse` 执行并核查：77 行存量全为 NULL）。**白名单的键是它，不是型号**——§4.3.1 已实测同型号不同固件行为不同（S5735S-L 两台，一台走私有表一台走 CLI），按型号套结论会把一台的结论安到另一台上。值本来就有：`mac_probe.parse_sysdescr()` 一直都在从 sysDescr 按 `V<三位>R<三位>` 抽这个串，只是此前没落库。**撤销 `services.py` 里「固件版本不单独存列，只留在审计里备查」的旧理由**——那条写于定案前，理由是「要做『固件升级后自动重探』才需要持久化」；现在 `isolate_vlan` 每次阻断都要按这一行判白名单，而**审计日志是留痕不是查询接口**，替代不了。回写与 `model` 同一条纪律：**认不出时保持原值不动**——固件串读不出会让这台从白名单里静默掉出去，比抹掉型号更贵。顺带补上 §十八「固件升级后不会自动重探」那条遗留缺的比对基线，**但「版本一变就自动重探」这个动作本身仍未实现**。
- **10:57:47** **白名单清单初始为空，且现在不写成代码。** 空清单的语义就是「全网都降级 `shutdown`」，这是有意的保守默认，不是待补的缺陷。入册只认实测（要像 §十五 那样留下命令原文、回显与恢复路径并记本文件），不认官方文档——V200R010 的 `ssh server key-exchange` 就是查不到实测才不敢写成结论的先例；**不做自动探测**，因为判定能力要发**写**命令，不像读 MIB 那样无副作用。清单实现时落在 `checks.py` 的常量，与 `MAC_SOURCES` / `SSH_KEX_ALGORITHMS` 同处，与 §二十一 apply 的固件确认共用同一份；**一期无 `enforce`，现在不提前写成空转代码**。§15.4 与 §15.9 的对应条目由「待定案，定案前不得写下发代码」改为「**降级分支待测**」——它要等 enforce 写出来才能在本机验：请求 `isolate_vlan` → 实际下发 `shutdown` → 两处留痕都对。
- **10:57:47** **测试 112 → 115 项**（`test_rules.py` 两条：认不出不覆盖、固件换版跟走；`test_dm.py` 一条：登记与重探落库并回传、空串与 `None` 都不覆盖）。接口侧 `switch_public` 与探测、登记的返回体都带上了 `firmware_version`；**界面暂不显示这一列**，等 enforce 落地时一起决定放哪。
- **11:20:29** **回写 V7 §7.3：`switches.firmware_version` 不做历史回填，这是有意的。** 起因是运维查开发库发现这一列 77 行全空。查下来不是缺陷：**这 77 行的 `created_at` 全部落在 2026-10-12 ~ 10-13，`updated_at` 最晚 2026-10-13 17:51，而这一列是 10-14 才由 `006_firmware_version.sql` 加上的**——加列之后这批设备一次都没被重探或重新登记过（10-14 之后新建 0 行、更新 0 行），所以全 NULL 是必然结果。**迁移脚本不回填也是有意为之**：回填要逐台真连设备读 `sysDescr`，把它塞进 `.sql` 会让「执行这条脚本」静默变成「对全网发一轮 SNMP」；这类动作必须有审计痕迹。存量行的回填路径只有「逐台重新探测」一条（`POST /switches/{id}/probe-mac-source`，走 `_apply_identity`）。**顺带把一条容易被误读成缺陷的现象记下来**：固件串不是解析失败——真机 `sysDescr` 第 3 行 `VRP (R) software,Version 5.170 (S5720 V200R010C00SPC600)`，`parse_sysdescr()` 正常返回 `V200R010C00SPC600`，`probe()` 也确实带 `firmware` 键返回。**在存量行填上之前，它们在 §5.2 第 6 条里一律按「不在白名单」处理、降级 `shutdown`**，这是保守默认，符合定案口径。

### 写入类操作实测（V7 §5.6、§9、§15.3、§15.4、§15.8、新增 §15.9）

- **09:55:25** **在库内唯一可写入的交换机 192.127.241.27（FutureMatrix S5735S-S48T4X-A / V200R022C00SPC500）上做完一轮写入类操作实测，结论回写 V7 §15.9。** 覆盖 shutdown、隔离 VLAN、trunk 追加 VLAN、快照字段、失败模式、重启动态验证。**为什么现在做**：一期骨架里没有 enforce、没有解除阻断、没有 trunk（`guard.phase1_enforce_jobs()` 恒返回空），而这台是唯一一台允许做写入实验的设备；等这些功能要写的时候如果已经没有设备可连，就只能照文档拍脑袋。**这轮的产物是行为数据，不是功能。** 实验端口 GE0/0/2~6（管理 up / 物理 down，状态变化可见且不误伤下挂设备）与 GE0/0/10~12（已 `*down`），**GE0/0/48（`description uplink-trunk-to-26`，到 .26 的真实上联）、GE0/0/1、Vlanif241、NULL0、MEth0/1 全程禁碰**；跑完逐端口复查，8 个实验端口全部逐字节回到基线。
- **09:55:25` 三条 V7 表述据实测更正。** ① **`device_type` 是 `huawei_vrp` 不是 `huawei`**（§9）——代码 `mac_probe.py:430` 与实测都是 `huawei_vrp`，两者是 Netmiko 的不同 platform、模板不同、写入路径 driver 行为也不同，原文是凭印象写的。② **`isolate_vlan` 在本固件上没有对应命令**（§5.6 第 2 条）——`isolate-port vlan <id>` / `port isolate vlan <id>` / `isolate-port enable` **三条全部 `Error: Wrong parameter`**，唯一被接受的是 **`port-isolate enable`**，落配置为 `port-isolate enable group 1`，那是**二层隔离组、不涉及 VLAN**（已验证 `port default vlan 13` 保持不变）。**这是设计语义与真实命令的错配，不是小疏漏**：`switch_ports.isolate_vlan_id` 设想的是切隔离 VLAN。两个方向二选一（改用隔离组并改列语义 / 按固件限定该动作），**定案前不得写该动作的下发代码**。③ **快照 7 字段的可得性落定**（§5.6 第 1 条）：未配置的字段在 `display current-configuration interface` 输出里**根本不出现**，一律 `NULL` 不填默认值——快照唯一用途是事后恢复，编造的值会把端口配到错误的 VLAN 上；**`native_vlan` 在 trunk 未配 PVID 时读不到**（默认 PVID=1 但不写进配置）；**`port_role` 不是设备字段**，取自台账 `switch_ports.role`，必须由应用层从库里取。
- **09:55:25` 「不保存配置 → 重启后端口自动恢复」这条硬约束第一次拿到动态证明（§15.4）。** 此前只有静态推论（saved-configuration 里没有那条 `shutdown`），而静态证明只说明启动配置文件里没有，没说明重启后确实会丢——中间隔着配置有没有被隐式落盘、`saved-configuration` 读到的是不是真正会被加载的那份、running/saved 双轨在重启时怎么合流。**实测：下发 `shutdown` 且不执行任何保存 → `reboot` → 约 120 秒 SSH 恢复 → 端口精确回到基线**（`shutdown` 消失、`port default vlan 13` 保留）。**为什么这条值得专门验**：它是「设备重启后端口必须自动恢复——这是最后一道兜底」的唯一凭据，若被推翻，不保存这条红线就没有兜底了。
- **09:55:25` §15.8「追加 vs 覆盖」在 V200R022 上确认为追加语义，§二十一 的 apply 可以只提交这一个 VLAN。** 实测：`port trunk allow-pass vlan add 13` → **`Error: Wrong parameter found at '^' position.`，该固件没有 `add` 关键字**；不带 add 的 `port trunk allow-pass vlan 13` 把 {177,241,321} 变成 **{13,177,241,321}，是追加不覆盖**；`undo port trunk allow-pass vlan 241` 只移除该 VLAN。**这与 §21.1 原先担心的「覆盖整表」相反**，所以不需要「读到的集合 ∪ {新 VLAN}」兜底算法——**但该算法必须保留**，因为它服务于尚未测过的固件，V600 仍为未测、**V600 上不得 apply**。同时把 §15.8 要的**保存命令与确认提示**记下来：`reboot` 问两次，第一次 `Warning: ...saved to the next startup saved-configuration file flash:/vrpcfg.zip. Continue? [Y/N]:`，**第一次答 `Y` 就等于 `save_config()`**，正确序列是**第一次答 `N`、第二次答 `Y`**。
- **09:55:25` 最有价值的一条失败模式：Netmiko 对不存在的端口不抛异常（§15.3、§15.9）。** 对 `GigabitEthernet0/0/99` 下发，回显是 `interface GigabitEthernet0/0/99` 报 `Error: Wrong parameter found at '^' position.`，**driver 仍停在 `system-view`**，于是下一条 `shutdown` 被当成系统视图命令再报 `Error: Unrecognized command found at '^' position.`——**全过程无异常**。**⇒ 后续 enforce 判成功/失败绝不能只看有没有抛异常，必须解析回显文本**（含 `Error:` 或 `Wrong parameter` 即失败）。**为什么这类数据最值钱**：正常路径可以照文档写，异常路径只能靠实测，而这正是「没有交换机连接时」最容易写错的地方。配套记下幂等信号（重复下发返回 `Info: Interface <port> has already been shutdown.`，配置行数仍为 1、不产生冗余行）、生效读数（PHY 列 `down` → `*down`）与耗时基准（`display current-configuration` 2.09s、`display interface brief` 4.27s 最慢、`display mac-address` 0.51s）。
- **09:55:25` 恢复必须逐字段比对补偿，不能靠反向命令（§5.6 第 5 条）。** 端口原是**默认 access**（配置里没有 `port link-type` 这一行），改成 trunk 再改回 `port link-type access` 会留下一行**显式**配置，**与原始状态不逐字节相同**，要还原必须再发 **`undo port link-type`**；另外 `undo port trunk allow-pass vlan 177 241 321`（一次撤多个）会 `ReadTimeout`，必须逐个 undo、每条之间读回确认。**这两条决定了解除阻断的实现形态**，现在写进 §5.6，避免后面有人按「反向命令」实现。
- **09:55:25` 本轮 3 次触发「先查探针」纪律，其中一次差点推翻 V7 一条硬约束（§15.9 末）。** ① SSH 报 `No authentication methods available` 看着像设备不支持该认证，实际是 `_switch_probe_credentials()` 的第 4 个参数 `ssh_profile` 传了 `None`，`ssh_username` 为 `None`，**探针根本没提供认证**。② **「`shutdown` 也进了 saved-configuration」**——`segment()` 拿 `return` 当段落边界，而整份配置**只在最末尾有一个 `return`**，于是从目标端口一路抓到文件末尾，把 `XGigabitEthernet0/0/1~4` 的 shutdown 算到目标端口头上；**设备是无辜的**，而这个错误结论一旦写下来会直接推翻「不保存」那条硬约束。③ `expect_string="save or not"` 抓不到，不是设备问题是**提示文本与预期不同**，用 `write_channel` + `read_channel` 把真实文本读出来才定下来。**另有一条流程教训**：写入动作与记录动作写在同一个 `try` 里，记录一崩就出现「写已发出而恢复没跑到」的半个状态，端口停在 trunk 没恢复——**写入类实验必须把写与记录分离，验证脚本要能独立反复跑。**
- **09:55:25` 查了 §1.6：本轮属「已有依赖的写入路径首次验证」，无新增开源依赖。** Netmiko 在 §1.6 本就是 `直接依赖`（`ConnectHandler` / `device_type` / 分页与配置视图），本轮只是把它的**写入路径**从「没验证过」变成「已验证」，用法与锁定版本一致，未拷任何源码、未引入新项目。**已查过 §1.6 全部项目，没有需要补充的条目**——写入类操作是设备命令交互，与 §1.6 里 SNMP / 采集 / 队列 / 解析类参照没有交集。**明确留痕以区分「没查」和「查了没有」。**
- **09:55:25` 过程留档放 `test/2026-10-14-write-ops-baseline/`（`PLAN.md` / `NOTES.md` / 逐步脚本 / 读回存档），结论已全部回写 V7。** `test/` 内容可随时清理，不构成产品结论。**本轮全部结论限 V200R022C00SPC500，换固件必须重测**，特别是 trunk 追加语义与隔离命令名——不同 VRP 版本可能不同。尚未做的：`ifAdminStatus` 的 SNMP SET 通道、「trunk 口上主动拒绝阻断」这条产品护栏、阻断已生效后再下发的幂等、有真实邻居的上联链路上的行为。

### 批量登记 + 名称由 sysName 回填（V7 §4.3.1 / §7.6.10 新增）

- **13:54:44** **交换机页面新增批量登记：输入 IP 范围，逐个探测，探不通的不进台账。** `POST /api/v1/switches/batch`，前端一张新卡片。IP 范围支持三种写法并可逗号混写：`10.1.1.1-10.1.1.60`、`10.1.1.0/24`、单点列表；反写（`.60-.1`）当笔误纠正而不是报错，中文顿号也收。**上限 128 个地址，超限整单拒绝、不截断**——截断出去的是哪一段没人知道，运维看结果会以为整个段都扫过了（`netpulse/iprange.py`，`SCAN_LIMIT`）。**为什么定 128**：每个不通的地址都要等满 SNMP 超时，一个 /24 就是 256 个，放太大只会让一次点击挂到分钟级，而枚举出来的绝大多数地址本来就没有设备。计数**先算再展开**：`10.0.0.0/8` 有 16777216 个地址，先展开再数会先把内存吃光才报错。
- **13:54:44` 「登记的前提是凭证真的进得去」——探测在入库之前。** 判定直接取 `mac_probe.probe()` 的既有结论：`snmp` / `snmp_l2mam` / `cli` 三者取一就是「至少有一条路进得去」，`unknown` 判为不可达并跳过。**不另写一套判活**：ping 通不代表 SNMP 放行，而 §4.3.1 记的那台就是配置正确、视图放行、固件不实现 FDB 列。再叠一层 ping 只会得到一个**不同的、更弱的**结论，还得多发一批包。**为什么必须前置**：台账里多一台注定采不到 MAC 的设备，§4.3 的空表语义随后会把指向它的台账行静默推进 `miss_rounds`，把在线终端打成离线——和当初把 `mac_source` 默认定成 `unknown` 是同一类事故。
- **13:54:44` 名称由设备 sysName 回填，手动单个登记同样对齐。** 名称与型号都由设备自报的值落库，**不由人工填**（与 §7.3 的型号同一口径）。回填规则只有一条：**当前值不是人填的就改，是人填的就不动**——判据是「当前 `name` 等于 `ip_address`」，那是登记时探不到 sysName 的兜底值，等于说这一格从来没有人替它做过决定。**不跟着设备改名**：台账里的名字是运维之间的称呼，「三楼那台」这种记法必须能活过设备改名，所以 `sysName` 原样返回给界面但不落列。认不出 sysName 时用 IP 兜底（`name` 是 NOT NULL）。
- **13:54:44` 顺带修掉 `_get_scalar` 没判无效值的缺陷。** 原实现直接 `str(varbinds[0][1])`，设备不提供 sysDescr 时会把字面量 `"NoSuchObject"` **当成型号存进库**。改成一次 GET 取系统组三个标量（`sysDescr` / `sysObjectID` / `sysName`，同属 `mib-2 1`），并按 **RFC 3416 §4.2.1 剔掉 `noSuchObject` / `noSuchInstance` / `endOfMibView`**。**按请求顺序对齐，不按回包 OID 反查**：回包与请求等长且下标一一对应，反查 OID 会踩前导点大小写与 `ObjectIdentity` 格式化的两个坑。
- **13:54:44` 批量登记的并发定为 4，且明确它不是 §2.2 的 `K_i`。** `BATCH_PROBE_WORKERS = 4`。`K_i` 算的是稳态周期采集要同时占多少条会话（采集常驻、每轮准点跑完），这里算的是一次性扫一段网段的最优并发（跑完就结束），生命周期不同，搬过来会让维护窗口里的登记极慢或反过来撑爆稳态采集。取 4 的理由：**丢包在结果里长得和「设备不可达」一模一样**，并发更高时目标网段的 agent 容易丢包，归因会先怀疑设备而不是探针。并发只用在网络探测上，**SQLAlchemy Session 全程留在调用线程**，没有一次写库离开当前线程。
- **13:54:44` 一台失败不带走整段。** 每台单独 catch，失败原因按台记进结果。**已登记的（含已停用的）直接挑出来跳过、不浪费一次探测**——`ip_address` 上有唯一约束，停用的行仍然挡着，提前说清楚比事后撞 409 省事。整段留一条 `switch.batch_register` 汇总审计（四个计数 + 档案 id），每台再留一条 `switch.create` 明细。
- **13:54:44` `SNMP_PROBE_ENABLED=0` 时批量登记退回「登记即成功」，并逐台标 `probed: false`。** **开关管的是探测，不是登记**——把它扩大成「不许登记」会让这个开关一关就完全没法纳管设备。结果里的 `probed` / `reason` 如实说没探测过，不假装跑过。同理单个登记 `POST /api/v1/switches` 也一样。
- **13:54:44` 查了 §1.6 全部项目，批量扫描的具体做法照 NetBox 的 `snmp_discovery` backend 改写。** 它**直接用 SNMP 扫子网、不用 nmap**，配 `snmp_probe_timeout: 1` 秒先判活、`snmp_timeout: 5` 秒做正式读取、`retries: 0`；`sysDescr` 必读、`sysObjectID` 用来匹配厂商模板、**`sysName` 映射成设备名**（`emit_device_name` 默认 `true`，设 `false` 才是不提议改名）。取的是「sysName 作为设备名」与「按 sysObjectID 判厂商」两条；**不采用**它的 nmap 网络发现（那是二层存活扫描，与我们只认华为三层纳管的口径不合），也不采用 Diode 的实体摄入模型（我们是关系库 + 自己审计）。sysObjectID 只用于把非华为设备标出来提醒运维，**不作为纳管判据**：认到 `1.3.6.1.4.1.2011` 只能说明是华为的设备，而同一根下还有路由器、防火墙与光模块。该企业号根已对着 `vendor/mibs/huawei/HUAWEI-MIB:2876` 核过原文（`huawei ::= { enterprises 2011 }`）。
- **13:54:44` `sysName` 的清洗只去控制字符，不动中文。** `sysName` 是 `DisplayString(0..255)`，MIB 只对 `sysDescr` 限定了可打印 ASCII（`vendor/mibs/huawei/RFC1213-MIB:119`），`sysName` 没有这条要求。控制字符会落进表格、审计日志与导出里到处显示成乱码，但**现场设备的 sysName 带汉字是真实存在的**，当成垃圾过滤掉等于把运维自己的命名规则扔了。**超长截断不拒绝**（`CHAR_CAP['name']` 是 100 字符而 sysName 上限 255，截断必然发生），且截断必须在响应里报出来，否则看的人无从判断台账上那条名字是设备就这么叫的还是我们砍了一半。
- **13:54:44` 顺带修一个既有的校验缺口：单个登记原先不校验 SSH 档案。** 传一个 `kind='snmp'` 的档案 id 也照收，`resolve_profile` 按 snmp 分支走，把值写进了 `ssh_*` 几列。`rebind_switch_credentials` 一直是对的，现在补上（不存在的档案 / kind 不对 → `400`，已停用 → `409`）。
- **13:54:44` 单个登记接口改走线程池。** `create_switch` 现在会先探测，CLI 那一级要开 SSH、VRP 还会分页，整趟可能几十秒；跑在事件循环上会卡住整个服务，而且探测内部用 `asyncio.run` 驱动 PySNMP，在事件循环里调用直接抛 `RuntimeError`。理由与 `probe-mac-source` 相同。
- **13:54:44` 三处既有测试断言跟不上行为变更，已改测试而不是改实现。** ① `test_probe_fills_in_model_from_sysdescr` 的前置断言「登记时没填型号」现在不成立（登记也探测，型号入库即落库），改名为 `test_registration_fills_in_model_from_sysdescr`，并追加一次换型号的重探以覆盖原路径；② `test_probe_model_is_reported_even_when_all_fdb_paths_fail` 原先用「登记一台 FDB 全不通的设备」构造场景，**登记现在压根不收这种设备**，改为「先登记成功、设备侧变化后再重探失败」，另加 `test_registration_refuses_an_unreachable_device` 单独覆盖拒绝路径；③ `test_probe_result_carries_no_secrets` 的字段白名单要补 `name` / `name_changed` / `name_truncated` / `sys_name`。单测 62 → **94 项**。
- **14:52:07** **修一个真实的可用性缺陷：`/24` 批量登记只报「请求失败」。** 用户填 `192.127.241.0/24`（256 个地址）点批量登记，界面上只有一句「请求失败」。**两层问题叠在一起**：① `explain(code)` 只接收错误码，**后端 `data` 里那对 `{count:256, limit:128}` 根本没传到文案层**，于是 `ip_range` 不在 `messages` 表里就落进 `code || "请求失败"` 的兜底；② 地址数预览做成了一个叫「只看地址数」的**被动按钮**，等于没人按，用户一路点到提交才吃后端的拒绝。改法：`explain(code, data)` 带上 `data`，超限时把真实数量与上限念出来；预览改成**输入时实时更新**。
- **14:52:07` 超限不抬上限，改为前端自动分段提交。** 上限 128 保留不动，理由是**算过账的**（**注意：下面 15:08 那条把这个估算修正了，结论方向对、数字错**）。前端把范围展开成地址点、按 128 切成若干段**串行提交**并累计结果，好处有两个：每段请求短到不会被掐断；**中途失败时已完成那几段的结果留着**，不会因为最后一段超时而全丢。
- **15:08:31` 「请求失败」的真正原因是旧进程，而且错误处理把真相吃掉了。** 用户改填 `192.127.241.1-192.127.241.127`（127 个地址，**没超 128 上限**）后仍报「请求失败」。查下来是 **8080 上跑着 09:01 启动的旧服务**——那时 `POST /switches/batch` 还不存在，FastAPI 对未注册的方法回的是 **405 `{"detail":"Method Not Allowed"}`**。而前端错误处理**只认 `body.message`**，FastAPI 自己的错误没有这个字段，于是 `explain(undefined)` 落进 `code || "请求失败"`，**把「服务是旧进程、接口还不存在」伪装成一句毫无线索的提示**。这是两处疏忽叠加：改完后端没提醒重启，以及错误处理对非业务错误没有兜底。改法：`api()` 先认 `detail` 再认 `message`（422 的 `detail` 是对象数组，逐条拼成人话），并新增 `test_every_api_route_the_ui_calls_is_registered` 把「界面调了但路由没注册」挡在测试里。
- **15:08:31` 顺带发现上一条那个「算过账」的时间估算是错的：批量探测已改为「单台总时限」。** 我按「单台 4 秒」估算 128 的上限，**但那个 4 秒只对「通」的设备成立**。实测两类地址：不通且无 SSH 档案 **25.7 秒**、不通且有 SSH 档案 **40.3 秒**（三级判据逐级等满：sysDescr 12s → Q-BRIDGE 8s → L2MAM 8s → SSH 15s）。**一个 `/24` 要 13~21 分钟**，单个 HTTP 请求撑不到——**即使 127 个地址也扛不住**。新增 `mac_probe.probe_fast`：整台共享一个总时限并**逐级递减传递**（`BATCH_PROBE_BUDGET = 8` 秒），还剩 2 秒就不去试下一级；无 SSH 凭证时直接跳过第 3 级，省掉那 15 秒连接超时。实测不通地址降到 **2.5 秒**，127 台端到端 **≈1.3 分钟**（原来 21 分钟）。
- **15:08:31` 分段判据从「地址数」改成「时间预算」。** 之前的逻辑是「超过 128 个地址才拆」，于是 **128~255 这一段反而成了危险区间**：地址数没超限、不分段，一次请求却要挂 80 秒——**比 nginx 默认超时 60s 还长**。真正的约束是**能挂多久**，不是有多少个地址。前端现在按 `BATCH_SECONDS(45) × BATCH_WORKERS(4) ÷ BATCH_PER_ADDRESS(2.5) = 72` 个/段切分，`BATCH_LIMIT` 只作兜底，**无论是否超限都分段**。用户这次的 127 个地址切成 2 段（72 + 55）。
- **15:08:31` 快路径有明确代价，写进规格而不是藏起来：走 CLI 的老设备会被漏判。** 现场 21 台里 2 台走 `cli`，实测 17.8~18.9 秒，**超过 8 秒预算**，批量登记时会被判为不可达而跳过。取舍是刻意的——「漏掉」可以事后用单台完整探测补登记（那条路径不限时），「卡住」则让整段没有结论且界面只剩一句「请求失败」。**这个漏判率还没在真机上验证过**，§15.1 要量。
- **15:08:31` 测试桩只打了 `probe` 没打 `probe_fast`，后果不是断言失败而是真的发包。** 批量路径改调 `probe_fast` 之后，测试从 3 秒涨到 **25 秒**，结果全是 `unknown`——**127 个 SNMP 包真的发给了 10.255.8.x**。这正是 AGENTS.md 那条 must 的又一次印证：症状（耗时暴涨 + 结果全错）指向「设备没响应」，而病因是「探针没接上」。夹具现在同时打两个入口，并用 `addCleanup` 保证一定还原。
- **14:52:07` 一个待改行为的确诊失误，说明「先查最可能的原因」这条还得再前置。** 用户第一次报「请求失败」时我直接去改错误文案与分段逻辑，**没有先确认服务是不是新进程**；实际上主因就是旧进程。更该先做的是 `Get-NetTCPConnection` 看 8080 的持有进程与启动时间——这一步 10 秒钟，能直接定位到根因。**AGENTS.md 已有「改完后端要确认监听进程是新起的那个」这条，这次没先执行它。**
- **14:52:07` 两个值各写各的，是个会长期烂掉的隐患：补了一条测试把它们绑在一起。** 前端 `BATCH_LIMIT` 与后端 `SCAN_LIMIT` 同为 128，但一个在 JS、一个在 Python，改了一边忘了另一边就会出现「前端说自动拆、后端仍拒绝」或「前端按 128 拆、后端按 256 放行」的错配。新增 `test_frontend_batch_limit_matches_the_backend` 用正则读 app.js 比对，**读不到常量就让测试失败**——常量被改名时必须报警，而不是退化成一条永远绿的空测试。另加 `test_over_limit_range_is_rejected_whole_not_truncated`，把这次真实的 `/24` 固化成夹具，并顺带锁住边界：`/25` 正好 128 个要放过（边界写错会让 `/25` 的用户莫名其妙被拒）。
- **16:22:05** **S5735S-L24P4S-A2 的 `mac_source` 全是 `cli`，查出两个独立缺陷，其中一个是探针的错。** 用户问「这个型号很新为何没有 SNMP」。**「先查探针」这条 must 又一次救了场**——我第一反应是「这台没实现 FDB 表」，按下去才发现表就在那儿，是**我们没读它的地方**：
  - **① 私有 FDB 表有两棵企业号子树，我们只查一棵。** 现场 `.51` 实测 `sysObjectID = 1.3.6.1.4.1.**56813**.2.23.994`（不是 2011），`sysDescr` 版权是 `FutureMatrix Co., Ltd.`。两棵树**互斥**：`.51` 只有 56813 有行（20+ 行）、`.26`（华为 S5720 对照）只有 2011 有行。56813 那棵的表结构与华为一致（`…2.1.3.1` 第 4 列、98 行、索引 `[MAC6][VLAN][VSI名]`），现有解码器直接解出 70 个 MAC。只查 2011 让这整批走 CLI，**每台白占一个 SSH 会话**（§2.2 的 `K_i`）。
  - **② 解码器把 VLAN > 255 的行静默丢弃——这条影响现有全部华为设备，与 56813 无关。** VLAN 是 12 位字段、上限 4094，原代码按 `0..255` 判。现场 `.26` 实测 **424 行里丢了 46 行（10.8%）**，全是 VLAN 300。**丢弃是静默的**：不报错、不计数、结果里看不出来，**与「设备真的少报」在现象上完全无法区分**——而 §4.3 的空表/少表语义会把「少读」当成「设备上就这些 MAC」，指向它们的台账行按 §4.5 推进 `miss_rounds`，**把在线终端打成离线**。修复后 424 行 100% 解出。
  - **③ 顺带修正一条方向错了的旧断言**：`test_l2mam_index_layout` 原先断言 VLAN 300 的索引应当被拒，注释写「段值超出 0..255」——**那个理由本身是错的**。
- **16:22:05` 我一度把这批判断成「非华为的兼容设备」，那是错的，已按要求核查官方资料并纠正。** **华为智选 FutureMatrix S5735S-L 系列**：面向企业网络的精简型千兆交换机，**经华为数通智选认证**、由华为渠道（金牌代理商）销售，官方文档挂在 `support.huawei.com/enterprise/…/S5700系列交换机硬件描述（V200版本）` 下——**产品线属于华为**。设备由 FutureMatrix 生产、**上报自有企业号 56813**，这两件事不矛盾：「华为智选」= 华为认证 + OEM 生产。**教训：设备身份要从官方文档核实，不能只看 sysDescr 的一行版权就下结论。**
- **16:22:05` 判据两棵都试，而不是按 sysObjectID 选一棵。** 实测两棵互斥，按 sysObjectID 选在 `.51`/`.26` 上也成立，**但那是两点拟合**：`sysObjectID` 是设备自报的，OEM 固件未必与它实现 MIB 的企业号一致——**本例正是如此**（产品线华为、sysObjectID FutureMatrix）。多试一棵的代价是不通时约 1 个 GETNEXT 包，换来是不依赖那个假设。
- **16:58:40` 修「厂商标签只认一个企业号」：52 台 FutureMatrix 被标成「非华为」。** `is_huawei()` 只认 `2011`，会把华为智选那 52 台挂上错误的标签——**挂错标签比没有标签更糟**。改成与 FDB 判据**共用同一份企业号事实**（从 `checks` 导入，不在两处各定义一遍；各写一份必然走散）。测试 `test_huawei_check_covers_both_enterprise_roots` 盯着。
- **16:58:40` 盘点全库 75 台，两个企业号都有 FDB 表，零 CLI。** 51 台 `56813` + 21 台 `2011` + 3 台见下条。**顺带修了自己盘点脚本的一个 bug**：切 sysObjectID 取企业号时，我凭印象连着错了三次（取 4 段 → 5 段 → 6 段，每次都把 72 台不同厂商归成同一类）。正确做法是拿已验证的根做前缀匹配——**段数要对着真实 OID 数，不能凭印象**。企业号在第 **7** 段。
- **16:58:40` 三台 S2700（`.21/.22/.25`）一度显示「SNMP 全读不到」，虚惊一场——是脚本的错，不是设备的错。** 盘点脚本统一用了档案 152，而这三台绑的是档案 349（v3 账号按设备建立、**互斥**）。换 349 后 0.2 秒就通，SSH 档案 151 也能登进去读到 MAC 表。**教训：先用设备自己绑定的档案复测，再谈设备的问题**——与「先查探针」同源。另附一条实测结论：`switches.snmp_profile_id` 只能绑一档，而现场两档 v3 档案互斥，**批量登记前要先确认所选档案对这批设备都有效**。
- **16:58:40` V600（`192.128.241.187` / YunShan OS）验证通过：SNMP↔CLI 一致率 100%，且发现这台设备会丢包。** 同刻对账（间隔 6.0 秒，老化窗口的 2.0%）：SNMP 212 / CLI 212 / 交集 212 / **一致率 100%**，VLAN 分布 `{179:183, 180:15, 241:14}`。**V7 §4.3.3 记的「VLAN 179 少报 17 条」没有复现**，该条可视为已消解。
  - **但过程中撞上一个必须写下来的现象：同一台设备同一份凭证，walk 结果在 129 / 185 / 210 / 211 / 212 之间波动**，`why` 有时是 `error`。**残表与「设备真的少报」在返回值上完全一样**——我第一次对账就拿到了 129 行的残表，若直接下结论就会把丢包写成「设备少报 82 条」，而这个锅本该由探针背。**必须重试到 `why == 'end'` 才允许下结论。**
  - 另外对账脚本的 MAC 归一化也栽了一次：CLI 输出是 `2432:aee4:6a78`（**4-4-4 共 12 位**），我先按 4-4-4 拼成 `2432:aee4:6a78` 就以为对了，与 SNMP 的 `24:32:ae:e4:6a:78`（2-2-2-2-2-2）仍不相等 → **交集恒为 0**，看起来极像「设备不报 MAC」。**NOTES §14.1 记过一次这个坑，今天又踩了**；已改成统一展开成六段，并加五种写法的自检。
- **16:22:05` 效果（真机）：`.51`/`.55`/`.60` 从 `cli`（18~59 秒）变成 `snmp_l2mam`（0.4~0.7 秒）。** §2.2 的 `K_i`、§2.5 的工时都要按新比例重算。**遗留未做**：V600（407）那台此前是 `cli`，需重测；56813 子树下的**其它表**（ARP/接口/VLAN/LLDP）是否同样布局一致尚未查证——**本次只验证了 FDB，不能假定其余各表也在 56813 下**。详见 `test/2026-10-13-mac-source-check/NOTES.md`。
- **16:22:05` 排查方法记下来：先在一台已知 `snmp_l2mam` 的设备上跑通脚本作对照。** 没有对照就分不清「这台特殊」与「探针普遍失效」——`.26` 的 20+ 行就是那把尺子。两个脚本放 `test/2026-10-13-mac-source-check/`。
- **15:58:40** **修一个严重的真 bug：批量与单个对同一台设备给出相反的结论。** 用户反馈批量登记 `192.127.241.50-192.127.241.60` 报「SNMP 与 SSH 都进不去」，而**单独登记 `.50` 完全正常**。查到两层原因：
  - **① 直接原因（我写的代码 bug）**：`probe_fast` 里写成 `asyncio.run(_probe_async_fast(credentials, budget))`，把 `budget`（60.0，**相对秒数**）直接当成**绝对 deadline** 传了进去。而 `_probe_async_fast` 的 `left()` 是 `deadline - loop.time()`，`loop.time()` 在那台机器上是 **1923302**，于是 `left()` 恒为约 **-1923242**，**每一级都被 `remaining <= 0` 短路**，函数 0.1 秒返回 `unknown`，**CLI 那一级一次都没被调用过**。改为 `loop.time() + budget`。**教训：量纲不一致的量不要互相传**，而这类错误靠读代码看不出来——它是"能跑、通、只是结论错"。
  - **② 底层原因（上一轮埋的）**：`BATCH_PROBE_BUDGET` 当时写的是 **8 秒**，理由是「snmp_l2mam 占 90%、0.3~0.6 秒绰绰有余，CLI 那 9.5% 漏掉以后单独补」。**那是把一个没有验证过的取舍当成了既成事实。** 真机实测 `.50` 走完整判据要 **18.4 秒**，`.50~.60` **整段全是 CLI 设备**——8 秒预算会把它们**全部**判成不可达。**漏判比慢糟得多**：慢只是等一会，漏判会让运维以为那台设备不存在。已按你的选择改为**保证不漏**（预算 60 秒）。
- **15:58:40` 修正两处基于错误基准样本的估算，这是同一个毛病的两次发作。** ① 上一轮量「单台 1.3 秒」用的是 `192.0.2.x`——**无路由地址、秒回 ICMP**，不代表真实网段；真实网段里不通的设备要 **13.5 秒**（三级 SNMP，retries=0）。② 更早量「单台 4 秒」只对**通**的设备成立。**两次都是基准样本选错，整条估算跟着错。** 现在 `.50` 18.4s / `.26` 0.3s / 不通 40s 全部来自真机。
- **15:58:40` 顺带修掉 CLI 那一级的两个无界等待。** ① `conn_timeout=max(2, int(remaining))` 里那个下限 2 会让这一级在预算只剩 1 秒时**突破总时限**，批量 128 台时每台都可能被偷走 2 秒。② `send_command(read_timeout=40)` 是写死的，一台**连接得上但命令迟迟不回**的设备能靠它吃掉大半预算。现在两个都按剩余预算收。
- **15:58:40` 分段容量随预算收紧到「每段 3 个地址」。** 单台 60 秒、并发 4、`BATCH_SECONDS=45`，`45×4÷60 = 3`。**一个 11 台的网段会切成 4 次请求、总耗时约 1 分钟**——这是「宁可慢也不漏」的直接代价，已在界面上如实告知。
- **15:58:40` 三条新测试锁住这个 bug，其中一条是行为等价而不是结构。** ① `test_probe_fast_passes_a_relative_budget_not_an_absolute_deadline` 守量纲（结构）；② `test_both_probe_paths_agree_within_the_budget` **用 mock 走完前两级无行、CLI 有行的场景，断言快路径必须判成 `cli` 且 CLI 那一级被调用过**——这是行为等价，快路径漏掉任何一级两边就会矛盾；③ `test_budget_must_cover_the_slowest_real_cli_device` 断言预算必须 > 25 秒。**②那条正是这个 bug 本该被抓住的地方**：它不需要连真机就能复现。
- **15:41:12** **批量探测去掉重试（`retries=0`），但保留 CLI 那一级。** 用户提出「要么只用 SNMP 不用 SSH」。**实测否掉了这个方向的一半**：`probe_fast` 传给 SSH 那一级的预算本就很小，**有没有 SSH 档案实测都是 2.3 秒**——去掉 CLI **不会更快**。真正的成本在**重试**：PySNMP 的实际等待是 `timeout × (retries+1)`，实测 `timeout=4/retries=1` 要等 **8.9 秒**、`timeout=4/retries=0` 等 **1.3 秒**。所以改的是 `BATCH_PROBE_RETRIES=0`（单台保持 `SINGLE_PROBE_RETRIES=1`，那里「不可达」是要报给运维的明确结论，重试一次能挡掉偶发丢包的假阴性）。实测不通地址 **2.3 → 1.3 秒**，127 台端到端 **21 分钟 → 0.8 分钟**。
- **15:41:12` 用户明确不接受去掉 CLI 那一级，理由记下来防止后人「顺手优化」掉。** 现场 21 台里 **320、362 两台（S5735S 系列）两条 SNMP 路径都没有，只有走 `display mac-address` 才读得到 FDB**，去掉这一级它们就纳管不了。而实测去掉也**并不更快**——**只有损失没有收益**。已加 `test_batch_keeps_the_cli_tier` 盯着这件事，因为「批量里反正多数设备走不到第 3 级，省掉还能更快」是个很有诱惑力的错误理由。
- **15:41:12` 分段容量随单台成本下调而上调：每段从 72 个变成 128 个（即上限本身）。** 不重试后单台 1.3 秒，`45s × 4 ÷ 1.3 = 138`，被 `BATCH_LIMIT=128` 兜住。用户实际填的 127 个地址**一次提交就够**（预估 41 秒），不再分两段。**这不是「放宽上限」，是单台成本降了 1.8 倍之后时间预算算出来的结果**——上限本身一个字没动。
- **15:41:12` 顺带删掉 `mac_probe` 里一处重复定义的 `_FIRMWARE`。** 同一个正则在本模块写了两遍，改动时容易只改一处。
- **15:41:12` 本轮所有验证都是直接调函数与起测试进程做的，**没有重启 8080 上的服务**。用户那边若还在测，**必须重启**才能看到 `retries=0` 的效果——这已经是连续第二次栽在「改了没重启」上。
- **14:52:07` 分段逻辑是抄进临时脚本验证过的，不是看代码觉得对。** 跑了 9 个用例确认：`/24`→2 段共 256 个、`/23`→4 段共 512 个、`/25`→1 段 128 个、混合写法 `10.1.1.1,10.1.1.3-10.1.1.9`→1 段共 9 个且**自动合并重叠**、单点 `/8` 与垃圾串→本地拆不开时给出明确提示而不是崩溃。验证脚本里我一度看到「总数 167837958」这种荒谬数字，查下来是**脚本自己**在算单点段大小时把 `undefined` 当 0 了，与被测逻辑无关——**先查探针再改结论**这条在这里同样适用。
- **13:54:44` 三处自查出来的错误，其中一处是我先下了错结论才改对的。** ① **SAVEPOINT 必须开在 `session.add(row)` 之前。** 我最初把 savepoint 开在 add 之后，而 `begin_nested()` 自己会触发 autoflush——那个 INSERT 于是发生在**任何 savepoint 之外**，撞唯一约束时 IntegrityError 直接冲出去，整段事务作废。② **`savepoint.commit()` 不能写在 `finally` 里。** rollback 之后再 commit 会把 savepoint 拉回「已提交」状态，随后 `resolve_profile` 的 INSERT 就在一个已经结束的 savepoint 里执行，达梦报 `-6607` 外键冲突，而错误栈指向 `resolve_profile`，**和真正的病因隔着两层**。改用 `else` 分支，只在成功时 commit。③ **rollback 之后不能再 `expunge(row)`**，对象已被摘出 session，会抛 `Instance ... is not present in this Session`，把一个本该翻译成「这台已存在」的冲突换成内部错误。
- **13:54:44` 「一台失败带走整段」这个说法我一开始说过头了，实测口径如下。** 达梦上逐台 flush、第 N 台撞唯一约束时，裸 `session.rollback()` **会丢掉那些尚未被 SAVEPOINT 固化的行**；但**前一台的 savepoint 一旦 commit 过，那一行就留得住**（两个隔离实验：`persisted: []` vs `['199.199.199.1', '199.199.199.2']`）。所以它不是任何一种写法的必然结果，真正兜住的是 savepoint 这层，create_switch 与 `_batch_result` 两层都在才稳。**写进 CHANGELOG 是为了纠正我第一版那句「SAVEPOINT 一定比 rollback 强」**——差别来自 savepoint 的提交状态，不是来自写法优劣。
- **13:54:44` 回归测试本身栽了两次，都记下来。** ① 断言写在 `with Session(...)` **内部**，读到的是同一事务的内存状态，裸回滚之后那些行「看起来还在」，**用例恒过、等于没测**；断言必须在 commit 之后用另一个 session 查。② 冲突起初藏在第 2 台，此时前面没有「已成功登记」的台，裸回滚与 SAVEPOINT 表现完全一致，同样测不出差别；**冲突必须安排在第 3 台**，前面得有两台正常登记着。两条都不是看代码能看出来的，是把 savepoint 回退成 rollback 反复试才发现用例一直是绿的。
- **13:54:44` 我的测试往共享的开发库里写进了真数据。** 批量用例用 `IP_A-IP_D`（`.11-.21`）当范围，把 `.14-.20` 七台**真的插入**了 `dm8-NetPulse`；而 `_wipe` 只清理 `IP_A/B/C/D`，于是那些行留在库里，下一轮 `_wipe` 的外键级联报 `-6607`，**而报错指向 `setUp`，与真正的病因（上一个用例写脏了数据）隔着两层**。已清理（删掉 id>=1567 的 11 行），并把清理列表扩成 `IP_RANGE`（`.11-.21` 全段）、用例收紧到 3 个地址。**教训：任何会展开地址区间写库的用例，清理范围必须覆盖整个区间**——中间那些没人显式提到的地址同样会被写进去。
- **13:54:44` 三个待确认点先问过再动手，没有替用户假设。** 「探测做到哪一步」选了完整探测（与「重新探测」同一趟，含 FDB 三级判据，登记完 MAC 来源列直接有值）；「界面一步还是两步」用户答的是**登记的前提条件**而非步骤数，据此定为**单步**——不做独立的预扫描接口，探测就是登记的一部分，因为判定「能不能登录」必须跑完 FDB 三级判据才有答案；并发选 4。
- **09:07:12** **修一个真实的部署缺陷：静态资源没有任何 `Cache-Control`。** `index.html` 与 `app.js` 是分开请求的，靠全局属性名约定耦合（模板引用 `filteredSwitches` / `openRebind`，由 app.js 暴露）。`StaticFiles` 默认只发 `ETag` / `Last-Modified` 不发 `Cache-Control`，浏览器按「距上次修改时间的 10%」启发式决定缓存多久，对一个上午刚改过的文件可以长到几十分钟。**一旦拿到旧 `app.js` 配新 `index.html`，模板引用的属性不存在，整个 section 渲染失败**——表现是「列表不见了」，控制台未必有刺眼报错，很容易被当成后端挂了。加中间件：`/`、`index.html`、`app.js`、`app.css` 发 `no-cache`（每次回源校验，ETag 仍在，正常返回 304），`/vendor/*` 发 `public, max-age=604800, immutable`（vue / element-plus 是锁定版本、永远不变，长缓存才划算）。
- **09:07:12` 排查上述问题时，我自己的测试脚本造了两次假复现，差点得出错误结论。** ① 在页面还没提交导航时就写 `sessionStorage`，结果写到 `about:blank` 上，真页面读不到 token 停在登录页，截图一看「复现成功」；② 用 `Page.navigate` 导航到 `/#switches`，但**只改 hash 的导航不会重新加载文档**，新设的 token 应用根本读不到，又一次「复现」。两次都是脚本的时序问题，修正后 16/16 全过。**教训：浏览器自动化里 sessionStorage 与片段导航这两个坑，每次都要显式处理，别拿「页面不对」当结论。**
- **09:07:12** **台账表拆出「探测时间」独立列，超期标黄。** 原先把 `mac_source_checked_at` 塞在「MAC 来源」格子里，两行堆叠、110px、字号小，既看不清也起不到警示作用。现在 MAC 来源列只放标签，探测时间独立成列与「上次采集」并排。**为什么这个时间有必要留**：它是唯一能回答「这个结论还作数吗」的信息——V7 §十八 明写「固件升级后不会自动重探」，一台设备升级到支持 SNMP 的固件后 `mac_source` 不会自己翻转，仍会走 CLI。超过 **30 天**标黄，悬停提示写明「固件升级后不会自动重探，这台可能已经换了一条采集路径——请重新探测」。秒级精度对「几天前探的」没意义，去掉。
- **09:07:12` 「上次采集」的空值从「—」改成「未采集（一期）」。** 一期 `SNMP_COLLECT_ENABLED` 默认关、`MacSource.walk` 拒绝连设备，**从来没有一次采集成功过**，这一列必然为空。写成「—」会让人以为采集坏了，写清楚是设计如此。顺带写明：**点「重新探测」不会让它有值**——探测不结算、刻意不刷新 `last_collect_time`，否则就把「探过」伪装成了「采过」。
- **09:07:12` 探测时间「有结论但没有时间戳」的情况显示「无记录」并标黄，而不是当成刚探测过。** 这是 §4.3.1「没有结论就没有时间戳」的镜像情况：真出现了就说明数据不对，得提示重探，不能粉饰过去。
- **09:07:12` 验证标黄分支时踩到达梦 `ADD_MONTHS` 的坑。** 写 `ADD_MONTHS(SYSDATE, -40)` 本意是减 40 天，**实际减的是 40 个月**，落到 2023-06-13、1218 天前。测试照样「通过」——因为只断言了「标黄」，没断言「差多少天」，验的根本不是 40 天这个场景。改成在 Python 侧算好日期再当参数传，并让断言同时检查天数。**教训：造夹具时改的量本身也要被断言，否则测的是「变了」而不是「变了多少」。**
### 1.6 V600 CLI 样本完成，并修掉一个会把在线终端打成离线的解码器 bug

- **09:52:30` §4.3.2 的「索引恒 9 段」是过度概括，V600 实测是 8 段，产品代码已改。** 布局是 `[MAC 6][VLAN][VSI 名长度][VSI 名]`，**段数随 VSI 名长度变**：V200 的 VSI 名是单字符 `'0'` → 9 段；V600（`Huawei YunShan OS`）VSI 名为空 → 8 段（实例 `36.50.174.228.106.120.179.0`）。`mac_probe._decode_l2mam_index` 原先写死 9，**V600 上的 192 行会被全部解不出来，于是「有数据」被误判成「空表」**——而 §4.3 的空表语义会把空表当成「这台交换机没有 MAC」，进而按 §4.5 把在线终端打成离线。改成按 `8 + VSI 名长度` 判，`checks.L2MAM_INDEX_SEGMENTS` 更名 `L2MAM_INDEX_MIN_SEGMENTS`。单测 62 → **72 项**，新增覆盖 8 段 / 9 段 / 长度段被截断 / 段值超 0..255。**教训：一台设备的实测不等于恒等式**，是我自己写进规格的那句话错了。
- **09:52:30` 锁定版 ntc-templates 吃不下 V600 的 `display mac-address`，三处不匹配。** ① 表头前多 4 行（`Flags:` / `# - forwarding…` / `BD : bridge-domain…`）；② 表头列名多 `Age`，而模板的表头正则尾部是 `\s*$`；③ 数据行末尾多 Age 列；④ 结尾是 `Total items: N` 而模板只认 `Total items displayed = N`。模板里的 `VLAN\/VSI(?:\/BD)?` **已经支持三段形式，所以不必另立模板**，但锁定版的这四处规则都要动，而 site-packages 里的模板会在重装时丢失。**按 §4.3「样本未通过前该型号不得进入 CLI 回退」，407 现阶段不得走 CLI**——它现在走 `snmp_l2mam`，不受影响。原文已落 `test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt`（15,560 字符 / 215 行 / 209 条）。
- **09:52:30` 发现一个真实的 MAC 覆盖缺口：V600 上 `hwdbDynFdbTable` 对 VLAN 179 的上联口 `10GE1/0/1` 少报 17 条。** 同刻对账（**两侧时间差 2.4 秒，占老化窗口 1%**）：CLI 209 / SNMP 192 / 交集 192，**VLAN 192/192、端口 192/192 全一致，只在 SNMP 0 个**（SNMP 从不多报）；按 (VLAN, 端口) 共 30 格，**29 格完全一致，唯一不等的就是这一格：CLI 79 / SNMP 62**。少报的 17 条全是 `fc:9f:fd` 这个 OUI，但同口 SNMP 侧也有 2 条该 OUI，**不是按 OUI 整体排除**。**为什么这条要紧**：§4.5 的 `miss_rounds` 按「本轮没看到 MAC」推进，上联口后面挂着的终端若被稳定少报，**会被判成离线**——和当初把默认值定成 `unknown` 而不敢默认 `snmp` 是同一类事故，只是这次更隐蔽：不是整台读不到，而是**一个上联口少读一部分**。**成因未查**，候选是转发流量条目不进该表、或按某种上限截断；**在查清前「SNMP 侧等于全量 MAC 表」这个假设不能写进实现**。
- **09:52:30` 407 的 SSH 档案已换成新建的 821「华为YunShan OS」，一次连通。** 拉黑在等待期间已过期（banner 恢复响应）。原档案 151 对 6 台里的 5 台都有效、只有 407 不行，所以此前判定「407 需要自己的账号」是对的。
- **09:52:30` 本项里我自查出三个错误，都属于已记录过的老坑。** ① 对账第一次跑出「SNMP 0 条」实际表有 192 行——是我的解码器把 8 段索引全拒了，**探针报 0 先查探针**；② **MAC 归一化又没做**，CLI 的 `2432-aee4-6a78` 与 SNMP 的 `24:32:ae:e4:6a:78` 是同一个 MAC，不归一化交集恒为 0——这在 NOTES §14.1 记过一次，这次重犯，而且我第一版归一化还写错了（CLI 每组是 4 位十六进制 = 2 字节，不是一个字节）；③ **同一个 `asyncio.run()` 里连走多张表，后面几次全返回 0 行**（PySNMP 的 dispatcher 被前一次 `close_dispatcher()` 关掉），`ifName` 一度被我记成「V600 没实现 ifXTable」，实际有 32 行、首行 `GE1/0/1`——**这是今天第二次被同一个问题咬**，说明采集实现必须有一个按表选择取数方式的统一封装，不能各处各写一份 walk。
### 「17 条 MAC 缺失」查实：**是探针的 walk 有 bug，设备没有缺口**（上一条的结论作废）

- **10:12:04` 先查资料再动手，不猜。** 本仓库锁定的 ntc-templates 9.3.0 里 `huawei_*` 模板 90 个，**没有 V600 / YunShan 专用模板**。华为官方（CloudEngine V600R022C00 / V600R023C10 配置指南）列出的 `display mac-address` 子命令里有两个关键维度：**`display mac-address tunnel verbose`（经二层隧道学到的条目）** 与 **`display mac-address static bridge-domain bd-id`（桥域）**。而官方 MIB Reference（S110/S110E/S210 V600R025C10）写明 `hwdbCfgFdbTable` 的索引只有 `hwCfgFdbMac, hwCfgFdbVlanId, hwCfgFdbVsiName` —— **只有 MAC + VLAN + VSI 三维，没有 bridge-domain、没有 slot/forward-engine、没有隧道**。据此得到一个**可检验**的假设：那 17 条是不是 BD 或隧道条目？
- **10:12:04` 设备上用官方命令验证，假设被推翻。** 407 跑 `display mac-address tunnel verbose`（输出仅 85 字符）与 `display bridge-domain`（78 字符）——**这台设备既没有隧道条目也没配置任何桥域**，17 条一条都不在其中。而它们在总表、`dynamic interface 10GE 1/0/1`、`dynamic vlan 179` 三处**全部命中**。**它们是普通的 VLAN 179 动态条目。**
- **10:12:04` 真正的机制：这台设备的 GETBULK 会把下一个列的条目混进同一个响应。** 把每包内容打出来看到：`max_repetitions=64` 的第 4 包返回 64 个 varbind，**只有 13 个落在目标列**，首个 OID 是 `…3.1.4.…`（列 4）而末个是 `…3.1.8.…`（列 8）。我的 walk 有两个 bug——用**整包最后一个** varbind 当游标而没先过滤出目标列，且末个不在目标前缀就**整个 break**——于是同一包里那 13 行被一起丢掉，**205 行被读成 192 行**，看起来就像「设备少报了 13 条」。
- **10:12:04` 修好后重做对账：100% 一致。** 按列过滤、用最后一个目标列的 OID 当游标、**只有整包都没有目标列才停**。时间差 2.4 秒（占老化窗口 1%）：**CLI 205 / SNMP 205 / 交集 205，VLAN 205/205，端口 205/205，只在 SNMP 0，只在 CLI 0，按 (VLAN, 端口) 共 30 格不等 0 格。设备侧没有任何覆盖缺口。**
- **10:12:04` 处置：新增 `backend/netpulse/snmp_walk.py`，把按列 walk 收敛成唯一实现。** 之前各处探测脚本各写一份，行为不一致，已连续坑过三次（同一 `asyncio.run` 里连走多张表后续全 0、MAC 归一化没做、跨列被当成到头）。返回值带 **`crossed_packets`：响应混进别的列时不是 0**，这是设备侧的信号，界面上应当提示而不是静默吞掉。单测 72 → **75 项**。**产品现有代码走 GETNEXT，一次一个 varbind，天然不受跨列影响，所以之前没踩到；但 GETNEXT 慢 3 到 6 倍，要用 GETBULK 提速就必须走新模块。**
- **10:12:04` 这一条自身的教训，比结论更值得留。** 上一条我写的是「这是一个真实的、稳定的覆盖缺口，**不是老化、不是探针错**」——**这个判断是错的，而且错得很自信**。我没有任何证据支持「不是探针错」，只是因为查设备比查自己容易，就先查了设备。这与 NOTES §14.1「私有 MIB 也不行」、§16 的几次是同一类错误的变种：**把探针算出来的数字当成事实，而没先问「这个数字是谁算的」。** 排除法要真正排除**每一个**候选，不能只排除那个不方便查的。
- **10:31:47** V7 新增 §4.3.3「按列 walk：GETBULK 会把下一个列混进同一个响应」，AGENTS.md 新增两条 must（walk 只有一份实现、探针报的数字先查探针）。**起因是纠正上一条自己刚写下的结论**：NOTES §1.6.8 记的「407 上 `hwdbDynFdbTable` 在 VLAN 179 / `10GE1/0/1` 少报 17 条 MAC，是真实的覆盖缺口」**是探针的 walk bug，不是设备的缺口**——修好后同刻对账（时间差 2.4 秒，占老化窗口 1%）**CLI 205 / SNMP 205 / 交集 205，VLAN 205/205、端口 205/205，只在 SNMP 0、只在 CLI 0，30 个 (VLAN, 端口) 格全部一致**。追查过程按 AGENTS.md「先查开源参照」的要求做了：ntc-templates 9.3.0 无 V600/YunShan 专用模板；华为官方 V600 配置指南列出 `display mac-address tunnel verbose` 与 `display mac-address static bridge-domain bd-id` 两个子命令，而官方 MIB Reference 写明 `hwdbCfgFdbTable` 索引只有 `hwCfgFdbMac, hwCfgFdbVlanId, hwCfgFdbVsiName`——**没有 bridge-domain、没有 slot/forward-engine、没有隧道**，据此提出「17 条是 BD 或隧道条目」的可检验假设；**设备上跑官方命令后假设被推翻**（`display mac-address tunnel verbose` 输出仅 85 字符、`display bridge-domain` 仅 78 字符，这台设备既无隧道条目也未配置任何桥域，而 17 条在总表 / `dynamic interface 10GE 1/0/1` / `dynamic vlan 179` 三处全部命中）。**真正的机制是 GETBULK 跨列**：`repetitions=64` 的第 4 包返回 64 个 varbind，落在目标列的只有 13 个，首个 OID 是 `…3.1.4.…`（列 4）而末个是 `…3.1.8.…`（列 8）；天真的写法（拿整包最后一个当游标、末个不在目标前缀就 break）把同包内那 13 行一起丢掉，**205 行读成 192 行，现象上与真实覆盖缺口无法区分**。**为什么这条要进规格而不是留在 NOTES**：现有取数走 GETNEXT，一次一个 varbind，天然不受跨列影响，**所以产品代码目前是对的**（这也是这个 bug 一直没被发现的原因）；但 GETNEXT 慢 3 到 6 倍，§15.1 的 `T_snmp` 重测一旦切 GETBULK，这个 bug 就会在部分固件上静默少读数据——不报错、不超时、返回的又是一张「看起来正常的表」。因此规定正确算法三步（先挑出落在目标列的 varbind、前缀用「列 + `.`」而非只判 `startswith(base)`、只有整包无目标列才判定到头），并要求 `crossed_packets` 非 0 时上报而非静默吞掉。**顺带新增 `backend/netpulse/snmp_walk.py` 把按列 walk 收敛成唯一实现**——各处探测脚本各写一份已经连续坑过三次（同一 `asyncio.run` 连走多张表后续全 0、CLI 侧 MAC 未归一化、这次的跨列），逐表逐设备的差异改用 `method` 参数表达而不是复制粘贴。单测 72 → **75 项**（跨列包必须保留同包内目标列行、前缀过滤必须用「列 + 点」、写错 method 立刻报错）。
- **10:31:47** AGENTS.md 新增 must「探针报的数字在归因到设备之前，先查探针」，把仓库里已经踩过三次的同类错误固化成约束。**理由**：前两条 must（walk 唯一实现）是这次的具体技术结论，这一条是它们共同的**方法论**根因——三次里有两次的原始记录都写着「不是探针错」，而当时手上并没有任何支持这个排除的证据，只是查设备比查自己容易就跳过了探针。写成 must 是因为它不写下来就会被下一个人重犯：设备侧的归因结论（尤其「覆盖缺口」「表不存在」这类）一旦写进 V7 就会被当成事实继承下去，而**这类错误不报错、不留痕迹，只会在换设备、换固件时以另一个现象重新出现**。
- **10:44:12** 更正 V7 §4.3.2 两处已过期的 `mac_source` 比例数字，并记 `sysDescr` 首行规则覆盖不到框式设备这一形态。**为什么**：登记过程中把在册设备从 8 台扩到 **21 台**并全部探测过一遍，真实分布是 **`snmp_l2mam` 19 台（90.5%）/ `cli` 2 台（9.5%）/ Q-BRIDGE 标准表 0 台**，而 V7 原先写的是「三台：2/1」与「八台：5/3」——两个都已被实测覆盖。**关键不是数字错了，是它从写下来的那天起就是一个会过期的快照**：没带样本量、也没带「样本变了这个比例还能不能用」的说明。已在 V7 补上分母并写明失效条件。**同时明确了一条不能拿去当设计输入的结论**：`cli` 占比从 37.5% 掉到 9.5%，但第 2 台 `cli` 设备是在扩容过程中才出现的、位置看起来是型号代际（V200R021 那条线），**样本从 8 涨到 21 比例就变了 4 倍，说明它对代际高度敏感**——§2.3 的容量表要按「最坏代际全部走 CLI」做压力场景，而不是用当前比例当期望值。另外记下 `cli` 与否**不在产品线名称上**（851/853/881 同为 S5735-L24P4S-A 走 `snmp_l2mam`，320 的 S5735S 走 `cli`），一期不做按型号预置规则表。最后是 `sysDescr` 首行规则的覆盖边界：818 抽出的是 `S12700E-4 assembly chassis`，**框式设备首行报的是整机框信息而不是板卡型号**；这不影响 `mac_source` 判定（两件事独立），但 `switches.model` 对框式设备不能当板卡型号用，一期不加列，真要加的触发场景是「按型号选 CLI 模板」。
- **11:26:40** V7 定 `T_snmp` 口径并给出全网实测值，新增 §4.3.4 端口映射规则，**重写 §4.3.3 的诊断**，AGENTS.md 新增三条 must。**背景**：第 1 批 1.2（定 `T_snmp`）与 1.7（`hwL2IfPortIfIndex` 是否每轮读）一起做——两项共用同一批 walk，拆开要连两次设备。**先做的一步是对 OID**：`T_snmp` 是「一轮采集实际发出去的请求」，口径必须对着**列级 OID**（walk 一个 entry 会把该表所有列都拉一遍，那不是采集里会发生的事），所以新增 `test/2026-10-13-measure-plan/resolve_oids.py` 直接解析 `vendor/mibs` 原文得出编号。结果发现**上一轮有两个 OID 直接用错**：`hwL2IfPortIfIndex` 记成 `…2011.5.25.41.1.1.1.1`（真身 `…5.25.42.1.1.1.3.1.2`，`.41` 分支下根本不是二层接口表），`dot1dTpPort` 记成 `…17.1.4.1.1.1`（真身 `…17.4.4.1.1`）；**据此得出的「这张表最贵、占 4.90 秒」量的不是这张表**。**1.2 结论**：`T_snmp` = 一轮 7 列（MAC + ARP + 接口名 + 接口状态 + 端口 PVID + LLDP + 端口映射）walk 求和，**默认 GETBULK，只有 GETBULK 走不完或读到 0 行而 GETNEXT 能走到时才退回 GETNEXT**——不采用「逐表选本次更快的那个」，因为实测发现 319/362 的 ARP 在两次运行之间会翻转，那是单包延迟抖动而非方法差别，照它实现要每轮两种都跑一遍。全网 **21 台每台 3 轮，0 轮作废，`T_snmp` 区间 1.01–17.42 秒、中位 2.79 秒**；21 台的 `Load` 在 `P`=60 时为 2.061、`W_rec`=3、占用率 69%。**明确标注 `n=3` 不是 §2.5 要求的 P95**（那条要每台 20 个成功样本），且 **`T_onboard = 15s` 约为实测中位数的 5.4 倍，但实测最慢的 821（17.42s）已经超过它**——它是多数设备的宽上界、不是全网上界，按最慢一台算 200 台/`P`=60 需 88 份、比向导初值 72 还多。**另一条不得外推的硬约束**：**FDB 行数解释不了耗时**——821（393 行）17.42 秒 vs 852（410 行）2.79 秒，行数更少反而慢 6.2 倍；406 与 819 同为 S6730，470 行与 39 行只差 1.5 倍。**耗时由 agent 的每包响应决定，不由表的大小决定**，所以 §十五 要测的「>5000 条 FDB 的设备」不能从现有样本按比例推。**1.7 结论**：`mac_source = 'snmp_l2mam'` 的设备**每轮不读端口映射列**，理由是 **`hwdbDynFdbTable` 的 `hwDynFdbPort` 返回的就是 ifIndex**（407 上用它对过账，`ifName` 按 ifIndex 查出来与 CLI 端口名 205/205 吻合），**不是「省 0.3 秒」**——实测那张表只要 0.10–0.35 秒、占一轮 7%–15%，省它不值得做缓存决策，写成性能理由后人会当优化又加回来。`mac_source = 'snmp'`（Q-BRIDGE）仍需读，但 21 台零样本；§5.5 的 trunk 预检是定点 GET 不在本轮。**顺手纠正了 1.3 的前提**：先前记「`dot1dBasePortTable` 全 0 行、兜底接不住」是因为测了 `…17.1.1.1`（那是 `dot1dBaseBridgeAddress.1`），真身是 `…17.1.4`；按列 `dot1dBasePortIfIndex`（`…17.1.4.1.2`）重测**六台全有行，且对同时缺私有列的 320 / 362 正好有效**（28 / 52 行）——**兜底不是死的，1.3 不必另找方案**，但「两列的 ifIndex 值是否一致」还没逐值比对，§4.3.4 只承认「兜底有行」不承认「兜底等价」。
- **11:26:40** **重写 V7 §4.3.3，撤销昨天自己刚写下的诊断。** 昨天写的是「**407 这台设备的 GETBULK 会把下一个列的条目混进同一个响应，更像是实现不完整**」。**这个诊断是错的**：把统计口径改成「只算**中途**跨列」之后，全网 21 台 × 7 列 × 两种取数方式共 100 余次 walk，**中途跨列一律为 0**。真实情况是 **GETBULK 的最后一个包越过表尾，是 RFC 3416 §4.2.3 规定的正常行为**（它返回游标的 N 个后继，表尾之外的也照给），所以**每一次成功 walk 都必然**「有一个包混进别的列」。**是我把一个必然当成了异常**，再顺着「异常 = 设备缺陷」一路走到错误结论。**判定设备缺陷要能回答三个问题，昨天一个都没问**：同样的行为在别的设备上出现吗（没查，今天查了——全网都有）、这是规范允许的吗（没查，今天查了——是）、计数口径本身对吗（没查，今天查了——恒 ≥1，是个废指标）。第 3 条最要记：**「所有样本都出现了 X」不等于「X 是异常」，要先问 X 是不是必然出现**。相应地把 `snmp_walk.py` 的 `crossed_packets` 改成 `crossed_mid_walk`（只统计「某包越了列、而后面的包里又出现本列的行」），并新增单测覆盖「表尾越界不算中途跨列」。**这是本仓库第四次把探针的错当成设备的事**，四次的共同点都是先查了设备、没先查探针，已把它固化进 AGENTS.md 的 must。
- **11:26:40** `snmp_walk.walk_column()` 的返回值由 `(rows, crossed)` 改为 `(rows, report)`，**新增 `report["completed"]`**：只在 `stop_reason == "end_of_column"` 时为真。**起因是实测抓到一次残表**：407 上一轮 GETNEXT 只取到 **47** 行而整表约 **205** 行，单包超时被静默 `break` 掉了——**把残表当整表等于凭空造出一次「设备少报了 158 条 MAC」，而且这次连跨列指标都不会非零**，比 §4.3.3 那个 bug 更隐蔽（那个至少有跨列告警可循）。**这不只是测量工具的问题，是产品取数层必须补的纪律**：`completed` 为假时本轮按**采集失败**记，不更新 `last_collect_time`，不拿残表推进 `miss_rounds`（§4.5）。这不是新规则，是 §4.5 既有纪律在取数层的落实，所以直接写成 must。单测 75 → **78 项**（超时必须标 `completed=False`、正常到头必须为真、表尾越界不算中途跨列）。同时把测量脚本里的「两种方式行数不一致」判据改成先看 `completed`——原先的判据把 **MAC 表在样本之间的正常老化**当成了方法差异，误报了一堆。
### 交换机实测计划启动：1.6 卡在 SSH 凭证，并发现源 IP 被设备拉黑

- **09:31:25` 开执行 `test/2026-10-13-measure-plan/` 的第 1 批，首项 1.6「取 V600 CLI 样本」未能完成，卡在凭证。** 407（`Huawei YunShan OS` / `V600R023C00SPC500`）端口 22 可达、SSH 有响应，但用档案 151 的 `admin` **认证失败**。拿同一个档案横向对照 6 台：**111 / 319 / 320 / 362 / 406 五台都成功，只有 407 失败**——所以不是档案配错，是这台需要自己的账号。此前 SSH 打通那次用的是脚本环境变量里的另一套账号，当时没和档案 151 对齐。
- **09:31:25` 操作副作用：407 把我们的源 IP 拉黑了。** 第一次拿到的是**正常的认证失败**，在又试了两次之后变成 `ConnectionResetError` ×3、**连 SSH banner 都不发**，而 111 对照正常。这是 VRP `ssh server authentication-failed blackhole` 的特征（连续若干次认证失败后按源 IP 拉黑、连上即重置）。**影响**：V600 的 CLI 采样做不了；若拉黑未过期，407 将来真要走 CLI 回退时也会连不上。**教训比结果更要紧：不要对一台没有凭证的设备反复重试。** 第一次拿到「认证失败」就该停——那已经说明问题了，再试只会把「本来只缺一个账号」变成「连都连不上」。这条要进 §4.3.1 的探测重试纪律：**认证失败不重试**。
- **09:31:25` 由此得到一条产品事实：SSH 凭证完全不可用的设备，探测依然显示「成功」。** 407 的 `mac_source` 是 `snmp_l2mam`，说明探测在第 2 级就返回了、**CLI 那级从没走到过**。§十八 已写「凭证的连通性未验证」，现在有了活证据：**在册 9 台里至少 1 台的 SSH 档案是坏的，而界面上看不出来**。建议（不在本次范围）：探测在 SNMP 判定成功后顺带做一次**只建连、不执行命令**的 SSH 预检，把这类问题暴露出来。§4.3.1 的「纳管时做 SSH KEX 预检」只覆盖纳管时，不覆盖后续的档案变更。
- **09:31:25` 先前一处口头更正：`snmp_l2mam` / `cli` 的分布是 6 / 2，不是 5 / 3。** 走 CLI 的是 320 与 362，占 SSH 的比例 25%。此前统计时把两台 FutureMatrix 数错了一台。
### 交换机台账页：改档案、改绑、搜索筛选、探测真正可用

- **08:26:08** **主动探测从周期采集的开关里拆出来。** 新增 `SNMP_PROBE_ENABLED`（**默认开**）只管人工触发的探测，`SNMP_COLLECT_ENABLED`（**默认关**）仍只管周期采集。**为什么必须拆**：两个开关共用的话，打开探测会连带让 `beat_schedule()` 注册 60 秒一次的 `collect_tick`——那个任务一期是空转。探测是「人点一下、跑一次只读查询、结束」，周期采集是「按 P 自动跑、驱动台账结算」，触发方式与失败后果都不同。AGENTS.md 那条 must 已相应从「一期不连接设备」改为「一期不做周期采集」，并写明**人工触发的探测是真连设备的**及放开理由（§15.1 对账已达成、探测不结算不碰 `miss_rounds`、最坏只是没结论）。
- **08:26:08** **探测顺带用 sysDescr 回写 `switches.model`，型号不再由人工填**（V7 §7.3）。**型号取 `sysDescr` 第一行，不写正则搜型号串**——现场三台实测首行就是完整型号（`S5720-52P-LI-AC` / `S2700-18TP-EI-AC` / `S5735S-S24T4X-XA`），而型号串在不同产品线上长度与连字符形态差异大（8 台里最长的 17 个字符），正则极易在某一款上漏掉或多吃。固件版本另按 `V<三位>R<三位>` 搜全文，正则要求数字开头，所以 `Version 5.170` 里的 `Version` 不会被误当版本号。**认不出型号时保持 `model` 原值不动，不用 None 覆盖**——覆盖后界面上再也分不清是「这次没读到」还是「设备真没型号」，人工填的值也会被一次空探测悄悄抹掉。**FDB 三条路都不通时型号照样有效**，两者是独立的事。`sysDescr` 原文不回传不落列，只回抽出的型号与版本号。
- **08:26:08** **八台在册设备全部探测成功，型号 8/8 回写**：`snmp_l2mam` 5 台（0.3–0.6 秒）、`cli` 3 台（17.8–18.9 秒）、**`snmp`（Q-BRIDGE 标准表）0 台**。**这个分布直接影响 §2.3 的容量估算**：`K_i` 必须按 3/8 = 37.5% 占 SSH 来算，不能按「SNMP 主路径为主」的乐观假设。顺带确认 407 号就是 AGENTS.md 一直记着的 **V600 设备**（`Huawei YunShan OS` / `V600R023C00SPC500`），它的 `sysDescr` 首行不是 `S####` 而是平台名——首行规则在它身上取到的是平台名不是型号号，这不是解析 bug，是这类设备本来就不按 S 系列报身份；V600 的 CLI 模板样本仍未取，§15.1 的 CLI 侧**只覆盖 V200**。
- **08:26:08** **修一个从未被执行过的 500。** `POST /switches/{id}/probe-mac-source` 在 uvicorn 事件循环里调 `asyncio.run()`，直接抛 `RuntimeError`。之前探测从没走到过（`snmp_enabled()` 短路了），这条路径**一次都没被真正执行过**，开关一放开就炸。改用 `run_in_threadpool` 包住整个 `probe_mac_source`。**这也是必须的**：CLI 那一级要开 SSH 会话且 VRP 分页翻页，实测 17.8–18.9 秒，跑在事件循环上会把整个服务卡死近 20 秒。
- **08:26:08** **档案编辑入口**（`PUT /credential-profiles/{id}` 后端早就有、界面一直没入口）。对话框把 V7 §7.6 的轮换顺序写在最上面——**先在设备上换口令 → 再改这里 → 再点「解析到设备」**，并按 kind 显示会从 v_N 升到 v_N+1、引用了几台。**密钥字段一律留空表示「不改」，用 `has_*` 布尔渲染成占位提示**：后端只按 body 里真实存在的键更新，送空串会被读成「把这个字段清空」，而接口按 §7.6.7 永不回显明文密文，所以只能「不填即不改」，不能先看再决定。
- **08:26:08** **档案列表补回 5 个非密钥字段**：`version` / `v3_user` / `auth_protocol` / `priv_protocol` / `ssh_username`。**它们不是密钥**（版本号是枚举、用户名是账号名、算法名是公开取值），但编辑框得让人看见「现在是什么」才能改，只给 `has_*` 的话界面上一片空白。**真正不能回的仍是 community / auth_key / priv_key / password 这四个**，它们在接口里只以 `has_*` 出现。
- **08:26:08** **改绑档案入口**（`PUT /switches/{id}/credentials`）。对话框预填当前 SNMP 与 SSH 档案，写明「改绑后会立刻按新档案重新解析一次」与「换档案不等于换口令」。前端**只送真正选了的键**，`null` 不送，避免误清空另一半。
- **08:26:08** **台账搜索与筛选**。此前**全站 9 张表一处都没有**搜索、筛选、排序或分页。台账页现有一个搜索框（名称/IP/型号/档案名，档案名可搜是因为「哪些设备绑了这个档案」是轮换时最常问的问题）与三个筛选（状态 / MAC 来源 / 凭证状态），表头显示「已登记 N / M」。纯前端本地过滤，不走后端——数据本来就全在内存里。
- **08:26:08** **测试 62 → 71 项，CDP 26/26，写接口直驱 16/16。** **`setUp` 里把 `SNMP_PROBE_ENABLED` 压成 0 是硬要求**：不压的话探测用例会真的发 SNMP 包，实测单元测试耗时从 2 秒涨到 **75 秒**，而且结果取决于开发机上有没有到设备的路由。CDP 验的是渲染后的 DOM 而非模板字符串——少写一个 `v-else-if` 只会让那一行空白，只看模板发现不了。
- **08:37:32` 自测脚本里被自己骗到三处，如实记录。** ① 断言 `has_read_community is True` 报 False——档案 152 是 **v3**，v3 不用 community，`False` 才是对的，断言要按版本分支。② 从 `input.value` 读预填值读到空——**Element Plus 把选中标签渲染在 `.el-select__selected-item`，不在 `input.value`**，界面其实正常预填出了「华为V3」。③ JS 正则写成 `/改绑档案 · \\S+/` 不匹配——写在 .js 文件里不用双写反斜杠。另外 `audit_unused_endpoints.py` 的 docstring 自称「只做只读调用」却发了两个 `PUT`，留下 3 条审计（`revision` 未变、凭证值未动，但脚本自称只读却写了库这个不一致本身就是错的）。
- **08:37:32` 前端 TDZ 把页面整片打白。** `const editProfileForm = ref(emptyProfileForm())` 写在 `const emptyProfileForm = ...` 之前，`Cannot access before initialization` 导致 setup 挂掉。**这类故障的表现很有欺骗性**：控制台有红字，但页面既不是报错页也不是空数据，就是白板，很容易被当成后端挂了去查后端。改法是初始化成 `ref({})`，等 `openEditProfile` 里再用。
### 现场验证回写：真机 S5720-52P-LI-AC（2026-10-12）

- **15:14:33** 新增 V7 §4.3.1「采集路径按型号分叉」：`switches` 增 `mac_source`（`unknown`/`snmp`/`cli`）与 `mac_source_checked_at`，一次探测后落库，不在每轮重判。**为什么落库**：采集 worker 多副本常驻，内存缓存会让每个副本各探一次、进程重启后又回到未探测；存库则所有副本读同一行、跨重启存活、结论可追溯。参照 LibreNMS 的 `devices.features`，已按 AGENTS.md 口径补进 §1.6（GPL-3.0，不作依赖、不拷贝源码，只借语义）。**默认必须是 `unknown` 不能是 `snmp`**：预设为 `snmp` 会让未探测的设备在 V200R010 上拿到一次「成功但 0 行」，被 §4.3 的空表语义当成「这台交换机没有 MAC」，再按 §4.5 把在线终端静默打成离线。
- **15:14:33** **撤销上一轮「FDB 读不到是 SNMPv3 VACM 视图未放行」的结论。** 根因是取证前提错误：当时拿 ARP 表里的 MAC 去查 VLAN 241/300，而那些是设备自身 SVI 的 MAC，本来就不该出现在 FDB 里。SSH 打通后用真实 FDB 条目重查：设备 `dot1qTpFdbPort` / `dot1dTpFdbPort` 恒 0 行，但 `display mac-address` 有 28 条；设备侧 `snmp-agent mib-view included HWview internet` 的掩码 `F0` 已覆盖 `1.3.6.1.2.1` 整棵树；整棵 `1.3.6.1.2.1.17` 枚举可见 `GETNEXT(1.3.6.1.2.1.17.5.1.4)` 直接跳过该子树，而同子树的 `dot1dBasePortTable`（45 行）与 `dot1qVlanTable`（4094 行）正常。**结论：V200R010 固件未通过 SNMP 提供这两张表，不是 VACM，放行视图无用。** 不撤销 V7 原有约束，只是把 §15.1 的状态从「阻塞待查」改成「该固件主路径不通过，走 CLI 回退」。
- **15:14:33** V7 §1.6 把 `paramiko` 锁定版本从隐含的最新版改为显式 **`paramiko==3.5.1`**，`vendor/wheels` 同步换轮子（离线安装已验证可解析）。**原因**：现场 V200R010 只提供 `diffie-hellman-group-exchange-sha1` 与 `diffie-hellman-group14-sha1`，paramiko 4.x / 5.x 的 KEX 表与设备**交集为空**，调算法列表无效，CLI 回退、配置备份、`isolate_vlan`、§二十一 全部不可用；netmiko 4.8.0 的依赖声明是 `paramiko>=3.5.1`（`>=4.0` 只挂 `par4` extra），降级合法。已在真机实测连通。安全交代见 §十六。
- **15:14:33** V7 §9 新增「SSH 算法前置条件」与纳管时的 KEX 预检，并写明**不以 `ssh server key-exchange` 为解法**：华为公开的命令参考覆盖的是 V200R024 及以后，V200R010 是否支持未经验证，现场也禁止改设备配置。**为什么强调前置**：KEX 协商失败发生在登录之前，报错不像「口令错了」，排查方向容易指错。
- **15:14:33** V7 §5.5 预检第 1、2 条改为**按 VLAN 定点 GET**（`dot1qVlanStaticName.<vid>` / `dot1qVlanStaticEgressPorts.<vid>`），禁止 walk 整张 VLAN 表。**原因**：实测 `dot1qVlanStaticName` 走一遍 78.71 秒、`dot1qVlanStaticEgressPort` 65–67 秒，都是 4094 行，按 `PRECHECK_TTL = 1 小时` × 200 台算 per-host 锁占用 200 × 70s ≈ 3.9 小时/小时，不可接受；定点 GET < 1 秒。同时写死一条约束：**采集路径不读 `dot1qVlanTable`**，防止以后有人为「补 VLAN 名称」把整表 walk 加回采集路径。§2.5 与 §10.2 同步注明 `T_snmp` / `Load` 不含该表。
- **15:14:33** V7 §5.5 补一条实测结论：**不能靠 `dot1qVlanStaticName` 是否为空判断 VLAN 是否存在**——这台设备「名字为空」和「VLAN 不存在」是同一种表现，判断依据只能是定点 GET 是否报 `noSuchInstance`。
- **15:14:33** 更正 V7 §7.6.9.5 的一处规格错误：原文写「RFC 7860 用 `1.3.6.1.6.3.10.1.2.5` / `.2.6`」是**错的**。`snmpPrivProtocols` 在 IANA 注册下只有 4 个子节点（`.1` noPriv / `.2` DES / `.3` 3DES / `.4` AES-128），**没有 `.5` 与 `.6`**；RFC 7860 的标题是 *HMAC-SHA-2 Authentication Protocols in USM for SNMPv3*，定义的是 **auth** 一侧（挂 `snmpAuthProtocols`，该注册点 7 个子节点），与 priv 无关。AES-128 有标准 OID 是因为 RFC 3826 专门为它申请了注册点，AES-192 / AES-256 从未进过标准注册点，只能落在企业号（Blumenthal）那一族。§15.1 的实测项同步改为只试企业号族。**为什么必须更正**：写标准 OID 会让人以为有标准可依，实测时会先去试不存在的 `.2.5`。
- **15:14:33** V7 §4.4 补「接入层但兼做本 VLAN 网关」这一类，并写明**不能用设备角色或命名判断有无 SVI**，判据只能是实际读到的 `switch_svis`。**原因**：现场这台设备装在配线间、52 个 GE 接入口，却带 `Vlanif241` / `Vlanif300` 两个 SVI，ARP 表 42 条。原表第一行「纯 L2 接入 ARP 为空」在这台设备上不成立。同节补第二个反例：FDB 里有 VLAN 189/190 共 28 条而本机无对应 SVI，说明「FDB 里有、ARP 里没有」是正常状态，`l3_reverse` 匹配失败不应当成采集异常。
- **15:14:33** V7 §16 新增两条：SSH 库版本的安全交代（Terrapin 只影响 3.4.0 之前，3.5.1 不受影响；CVE-2026-44405 是 CVSS 2.3 的 Low 项且只针对 RSA 密钥签名，本方案走口令认证不触发），以及「锁 3.5.1 不等于放开旧算法」——KEX 白名单强算法在前，显式禁用 `ssh-dss` 与 `diffie-hellman-group1-sha1`。
- **15:14:33** V7 §16 与 §十八 新增「端口描述带个人信息」：现场 `ifAlias` 有 **10 条非空描述、内容是员工姓名拼音**，其中 7 条在 up 口上。采集 `ifDescr` / `ifAlias` 一定会收进 `switch_ports.description`，因此与台账里的姓名/IP/MAC 同属个人信息，走同样的最小化采集、访问控制与保留期限。**同时写明端口描述不能作为端口归属判据**，只认人工标注的 `role`。**为什么重要**：原方案只把终端台账列为个人信息，漏了设备侧的配置文本，而这一路是自动采集的、不经人工确认。
- **15:14:33** V7 §十八 新增三条遗留：固件升级后不会自动重探 `mac_source`（缺 `sysDescr` 快照，先靠人工按钮）；`display mac-address statistics` 在 V200R010 上不存在；`ifIndex 52` 对应 `GigabitEthernet0/0/48`，**ifIndex 与端口号不是一回事**。同时改写「没有连过任何真交换机」这句——现在连过，只读，写入类动作仍未验证。
- **15:14:33** V7 §15.1 状态表化：SNMP 主路径**不通过（针对该固件）**、V200 CLI 样本**已取得**、ntc-templates 模板解析**未通过**（本轮取数用的是临时正则不是模板，不能声称通过）、V600 样本未取、`T_snmp` **未取得**（该设备 SNMP 侧 FDB 恒空，拿不到非空样本，须换一台 SNMP 侧 FDB 有行的设备补测）。**§15.1 不解除 go/no-go**，但 SSH 已打通，CLI 侧验证不再受阻断，可立即补做。
- **15:14:33** 代码落地：`models.py`（2 列 + CHECK 约束）、`checks.py`（`MAC_SOURCES`、`SSH_KEX_ALGORITHMS`、`SSH_DISABLED_ALGORITHMS`）、`snmp_source.py`（`probe` / `probe_pending`，与 `MacSource.walk` 共用「不连设备」前提）、`services.py`（`probe_mac_source`，不结算、不碰 `miss_rounds`、不刷 `last_collect_time`，探测不通过就不写时间戳）、`httpapi.py`（`POST /api/v1/switches/{id}/probe-mac-source`）、`sql/dm8/004_mac_source.sql`（增量脚本，已在开发库执行并核查）、`frontend/static/`（台账页「MAC 来源」只读标签 + 「重新探测」按钮，提示条把内部原因码翻成人话）。
- **15:14:33** 测试 46 → 58 项，连跑三次稳定；接口直驱 11 项、无头 Chrome + CDP 纯 DOM 交互 11 项全过。

- **17:19:59** 前端补一处**由本轮引入的显示缺陷**：`mac_source_checked_at` 之前恒为 `null`，模板里直接印出来无所谓；探测跑通后它第一次有值，页面就露出原始 ISO 串 `2026-10-12T09:12:07Z`。新增 `fmtTime()`（`app.js`）转成本地时区的 `MM-DD HH:mm:ss`，`mac_source` 与 `last_collect_time` 两处共用；`null` / 非法值一律回 `—` 而不是 `Invalid Date`。顺带把 `v-if` 的守卫从 `mac_source !== 'unknown'` 收紧为 `mac_source && mac_source !== 'unknown'`——原写法在 `mac_source` 为 `null` 时会渲染出一个只有时间的孤零零单元格。**为什么要现在改**：这不是旧账，是本轮把值填上之后才暴露的，不改就等于本轮交付了一个脏界面。
- **17:19:59** **CDP 验证从 11 项扩到 17 项，重点补的是「逐行标签与接口取值一一对应」。** 原断言只验「有未探测」，这在三台都 `unknown` 的时代够用；三级化之后不够了——**模板里少写一个 `v-else-if` 只会让那一行空白，集合里恰好有那个取值时最容易被当成「渲染正常」漏过去**。现在的断言是：拉接口原始 `mac_source`，按行序与 DOM 单元格首行文本逐个比对，映射表 `unknown→未探测 / snmp→SNMP 标准 / snmp_l2mam→SNMP 私有MIB / cli→CLI`，任一行对不上就报出 id、取值与期望；另加「无空单元格」「页面不出现原始枚举值 `snmp_l2mam`」。实测 8 台设备 17/17 通过。
- **17:19:59** **接口验证脚本 `check_api_after_l2mam.py` 覆盖的不只是取值**：派生位 `mac_via_snmp` 与枚举自洽（`unknown`/`cli` 为假，`snmp`/`snmp_l2mam` 为真，逐台验）、**返回里不含任何凭证明文或密文字段**、已探测的必须有 `checked_at`、**未探测的必须没有** `checked_at`（探测没通过就不刷时间，否则会让人以为探测过了）。实测 8 台全部满足，分布 `cli=1 / snmp_l2mam=2 / unknown=5`。
- **17:19:59** 验证用的登录账号走一次性用户 `l2mam-verify`（`make_verify_user.py` 建、`disable_verify_user.py` 停）。**为什么不用 admin**：admin 的口令只存在于启动进程的环境变量里，脚本取不到，也不该取。**验证完已停用并复验登录返回 401**——口令是公开写在脚本里的弱口令，不能长期可登录；`ensure()` 遇到同名用户会直接返回、既不改口令也不看启用状态，所以两个脚本分开做「开」和「关」，不会互相踩。
- **18:04:12** **补做一次脱敏复查，发现并修掉两个漏洞**（AGENTS.md 要求「真机 IP、community、口令、Token 一律用占位符」，之前的处理只覆盖了两个 JSON）。① **五个探针脚本硬编了真机地址**，已按本目录既有约定改成 `os.environ["NP_SSH_HOST"]`（`probe_fdb_final.py` / `probe_fdb_index.py` / `probe_fdb_vlan_cmp.py` / `probe_l2mam_tables.py` / `probe_view_and_l2mam.py`）——**为什么不直接抹成占位**：那样脚本就不能再跑了，而 AGENTS.md 要求的是「用占位符」不是「删掉」，既满足脱敏又保住可执行性，六个文件改完逐一 `py_compile` 通过。② **`scrub_ips.py` 漏了 OID 索引形态**：ARP 的键是 `3.6.1.2.1.4.22.1.2.57.192.127.241`（`ipNetToMediaPhysAddress` 索引 `<ifIndex>.<ip1>.<ip2>.<ip3>.<ip4>`，末段被上游截掉只剩三段），而 `SUBNETS` 是 `192\.127\.\d{1,3}\.\d{1,3}` **要求四段**，所以一处都没匹配到，`snmp_summary.json` 里 8 处网段原样留着。新增 `scrub_ips_oidform.py` 处理三段形态，**按原串段数产出同形状的占位**（三段还三段）以免破坏 OID 索引语义，并保证同一地址在任何文件里映射到同一占位、可交叉比对。**为什么单独写脚本不改正则**：四段形态要保持首两段不变、三段形态会被当成完整地址的一部分，混在一个正则里容易互相吃掉。
- **18:31:47** **更正上一条的诊断，并记录「不脱敏」的决定。** 上一条把成因写成「`collect_snmp.py:311`
  的 ARP 分支**没走** `token()`」是错的——读 311 行就能看到 ARP 分支**也调了** `token()`。真正的缺陷在
  `token()` 内部：FDB 传进来的是 6 段 ASCII 十六进制，走哈希分支；ARP 传进来的是 PySNMP `OctetString`
  的字符串形式（latin-1 字节串），`split(":")` 拿不到 6 段，于是落到 `len(parts) != 6` 的兜底分支——
  **兜底返回的是 `"m?" + clean[:8]`（原文前 8 个字符），不是哈希**。所以这是**兜底分支的缺陷**
  （该哈希时没哈希），不是调用点的遗漏。**两类输入的差别值得记住：OID 索引能拿到干净的 ASCII 数字，
  列值拿到的是二进制。**
- **18:31:47** **决定：MAC 不脱敏，保持原样。** 本产品以 MAC 为核心识别键，`fdb_raw_display.txt` 与
  `snmp_raw_trimmed.json` 里的 MAC 是复核 ntc-templates 解析、比对 SNMP↔CLI 两侧采集的唯一依据，
  脱敏等于把证据换成不可复现的结论；端口描述里的员工姓名同理（`switch_ports.description` 的用途就是
  让运维查到「这个口是谁的」）。**代价是这个兜底分支在别的场景还会再咬人**——只要有第二处传二进制进
  `token()` 就会重演同样的泄漏，所以缺陷本身要记着，只是现在不动：`token()` 是本目录的临时脚本不是产品代码，
  产品侧的 MAC 归一化走的是 `backend/netpulse` 里「统一小写冒号格式」那条硬约束，两者不是一回事。
  为免下一个 Agent 把它当新缺陷再报一遍，**已在 `AGENTS.md` 的 `test/` 约定里明写「MAC 不在脱敏范围」
  并写清准确成因**，另记 `test/2026-10-12-device-verify/NOTES.md` §17、`collect_snmp.py` 的 `token()`
  docstring 也加了注记。
### `hwdbDynFdbTable` 可用 —— MAC 采集路径从两级改三级

- **17:19:59** **推翻「华为私有 MIB 不是出路」的结论，V7 §4.3.1 的路径由两级改为三级：`unknown` → `snmp` → `snmp_l2mam` → `cli`。** 根因是**动态 MAC 地址表就在华为私有 `HUAWEI-L2MAM-MIB` 的 `hwdbDynFdbTable` 里**（`1.3.6.1.4.1.2011.5.25.42.2.1.3`，列 4 可读，索引 = `[MAC 6 字节][VLAN][VSI 名长度][VSI 名]`，实测恒 9 段）。同一次抓取对账：SNMP 416 条 vs CLI 418 条（相隔 8.9 秒，MAC 老化 300 秒），**交集 416、一致率 99.5%，VLAN 400/400、端口 ifIndex 400/400 逐条吻合**。**为什么不走标准表就退 CLI**：Q-BRIDGE 的 `dot1qTpFdbPort` / `dot1dTpFdbPort` 在 V200R010 的 agent 树里确实不存在（同视图同子树 5 张表 2 读 3 不读，视图配置是正确的），但私有表能读，之前判「私有 MIB 也不行」是**比对方法的错**，不是设备的错。
- **17:19:59** **记下判定「私有 MIB 不可用」时的两个方法错误，避免后续 Agent 重犯。** ① 拿**相隔 40 多分钟**的两次抓取做比对，而 MAC 老化只有 300 秒，交集必然为空——**比对两个来源必须同一时刻取**；② 两侧 **MAC 归一化规则不一致**（CLI 输出 `000d:810d:19b4` 省略前导零，SNMP 解出 `00:0d:81:0d:19:b4`），字符串永远不相等——**归一化不是入库时才做的事，是比对前就要做的事**，这正是 AGENTS.md 那条硬约束的本意。另有第三处：探针自身把索引当「长度+字节」切分，MAC 整体错位。**结论：探针报异常时先怀疑探针，再怀疑设备。**
- **17:19:59** V7 新增 **§4.3.2**「华为私有 MIB 的动态 MAC 地址表」，写死索引布局与三个坑：① 第 1 列 `hwDynFdbMac` 是 `not-accessible` 的**索引对象，agent 不供**，对它 walk 得 0 行是正常的，索引必须从可访问的列（列 4）反推；② **MAC 不带长度前缀**，按 SMIv2 的「长度+各字节」去解会整体错一位；③ `hwDynFdbVsiName` 恒为 `1.48`。并注明**编号随 MIB 版本变**（本仓库这版 V2.52 是 `.3`，Observium 浏览器那版是 `.29`），**照仓库原文写，不要照网上的编号**。
- **17:19:59** V7 §15.1 状态表**收敛**：SNMP↔CLI 对账**已达成**（走私有表），`T_snmp` **已取得 7.4 秒 / 416 行**，但明确标注**这是链式 GETNEXT 的值、还没用 GETBULK，不是可承诺值**，且 §十五第 1 项相应改为「用 GETBULK 重测」。同时**撤掉「该设备 SNMP 侧 FDB 恒空、拿不到非空样本」的旧表述**。**为什么仍不解除 go/no-go**：Q-BRIDGE 标准表在这批设备上**没有可用样本**（唯一实现它的新设备还没遇到），**不能拿私有表的耗时冒充标准表的耗时**，这一点要在 §2.3 容量表里注明。
- **17:19:59** **三台在册设备全部跑通真实探测**（走产品自己的 `netpulse.services.probe_mac_source()`，不是临时脚本，写进去的是探测结论而非人手填）：111 S5720 / V200R010 → `snmp_l2mam`；319 S2700 / **V100R006** → `snmp_l2mam`；320 S5735S / V200R021 → `cli`。**结论：固件越老反而越可能走私有表**——S2700 是 V100R006，比 S5720 还老一代却照样有私有表；V200R021 那台两条 SNMP 路径都没有。**固件差异只能实测，不能按版本号推断。**
- **17:19:59** **§2.1 / §2.5 的 SSH 占用口径改为按设备数加权。** 新增派生位 **`mac_via_snmp`**（`mac_source ∈ {snmp, snmp_l2mam}`，**不存列**，接口返回）：`K_i` 只看这个位，**不看 `mac_source` 的具体取值**——两个 SNMP 路径都是 `+0`，`cli` 才是 `+1`。`collect_snmp` 的 P95 样本**含两级 SNMP**（读哪张 MIB 不同但都不占 VTY，工时口径相同）。**为什么要改**：原写法隐含「SNMP 主路径为主」的乐观假设，实测三台里两台走私有表、**一台占 SSH**，按乐观假设算 VTY 会严重低估。
- **17:19:59** **新增 `backend/netpulse/mac_probe.py`：后端第一段真实的 MAC 采集路径探测实现。** 三级判据按序试、**先标准后私有、最后才占 SSH**，前两级都**要求有行**（0 行不算通过——现场 V200R010 的 Q-BRIDGE 恒 0 行但 FDB 实际 416 条）。**为什么放在 `mac_probe.py` 而不是 `snmp_source.py`**：后者是采集口，一期必须保持 `walk` 拒绝连接设备；探测是独立能力，由调用方按 `SNMP_COLLECT_ENABLED` 放行，`snmp_source.probe()` 只做转发。索引解码抽成 `_decode_l2mam_index()` 并有单测覆盖（含段数不对、出现 >255 八位组时**拒绝而不是硬解**）。CLI 级走 Netmiko 而非裸 paramiko（VRP 分页会打 `---- More ----`，模板抛 `TextFSMError`），并剥离 VTY 提示头。**探测不结算、不碰 `miss_rounds`、不刷 `last_collect_time`、MAC 明文不落库不回传。**
- **17:19:59** **MIB 原文落盘 `vendor/mibs/huawei/`（19 个文件，依赖闭包 31 个模块）+ `README.md` + `check_closure.py`。** **为什么要留**：本项目 SNMP 代码走数字 OID 不加载 MIB，但**索引布局只能从 MIB 原文读**——没有它就只能猜，猜错就把「MAC 表」读成别的表，本次两次错误定性都源于此。`HUAWEI-*` 取自 LibreNMS `mibs/huawei/`、**原文保留华为版权头一字未改**，其余取自 netdisco-mibs `rfc/`，均按 §1.6「只带 PoC 证明需要的 MIB、保留原文」。`check_closure.py` 递归展开 IMPORTS 并逐符号核对，**所有非 external 的导入符号都能在来源模块里找到定义**；仍有 3 个缺失（`RFC-1212` / `RMON-MIB` / `TOKEN-RING-RMON-MIB`，GitHub API 限流），是 **`RMON2-MIB` 自己的**传递依赖，**不影响 `HUAWEI-L2MAM-MIB` 的任何对象**，已在 README 与脚本的 `TOLERATED_MISSING` 里如实标注而不是悄悄忽略。
- **17:19:59** 代码与建表语句同步：新增 `sql/dm8/005_mac_source_l2mam.sql`（**先 `DROP CONSTRAINT` 再重建**——CHECK 里加了新值，旧约束会拒绝它），已在开发库执行并核查；`001_schema.sql` 与 `models.py` 的 CHECK 放宽到四个取值；`checks.py` 加 `MAC_SOURCES_VIA_SNMP` 与 L2MAM 的三个 OID 常量；`services.py` 三处返回与 `probe_mac_source` 的三段返回统一带上 `mac_via_snmp`；前端台账页「SNMP」标签拆成「SNMP 标准」/「SNMP 私有MIB」，提示文案同步。**`'snmp_l2mam'` 正好 10 个字符，列宽 `VARCHAR(10)` 不加宽**（已加断言防回归）。
- **17:19:59** 测试 58 → **62 项全通过**，连跑两次稳定。新增覆盖：`mac_source` 四值枚举全合法且默认值不是 `snmp`、`mac_via_snmp` 派生位对四个取值逐一验证、`_decode_l2mam_index()` 的正反例、CHECK 约束**接受全部合法值**（原来只测了拒绝非法值，放宽约束后必须补正向测试）。
### 测试缺陷修复

- **15:14:33** 修 `backend/tests/test_dm.py` 三处隔离缺陷：它直接跑在共享开发库上，而这三处断言假设「库里只有测试数据」——`count(*)` 全表计数、`huawei_ids()` 集合相等、`next(kind == "snmp")` 取列表第一个。库里登记了真机后三条全挂。**改为按测试自己的键精确定位**（按 IP 过滤计数、按 id 断言归属、按 profile id 取行）。**为什么这是缺陷而不是环境问题**：测试必须在有真实数据的库上也能跑，否则开发库里一登记真机就全线红灯。
- **15:14:33** 把 `test_dm.py` 的夹具从 `DmTests` 拆成独立的 `DmFixture`，`DmTests` 与新增的 `MacSourceDmTests` 都继承它。**原因**：继承 `unittest.TestCase` 会把父类的测试方法一起重跑，测试数从 58 虚增到 74。

### 测试工作区

- **15:14:33** `test/2026-10-12-device-verify/scrub_ips.py` 一次性脱敏本目录全部落盘产物，合计 94 处业务网段地址 + 12 处员工姓名标识，全部换成 `0.<md5 派生>` 与 `p-描述-NN` 占位，JSON 仍然合法、跨来源对账能力保留。**纠正上一轮的错误说法**：「改 `analyze.py` 一处即可」是错的——ARP 的 IPv4 还作为 OID 索引的一部分出现（`ipNetToMediaPhysAddress` 索引为 `<ifIndex>.<ip1>.<ip2>.<ip3>.<ip4>`），只改 `analyze.py` 的话原始采集文件 `snmp_raw_trimmed.json` 里仍留着 **84 处**，`report_data.json` 里另有 **10 处**。
- **15:14:33** 更正 `test/2026-10-12-device-verify/NOTES.md` 第三节的两处错误：原文写「仅 GE0/0/1 有端口描述」「唯一有描述的口当前 down」，实测 `ifAlias` **10 条非空、7 条在 up 口上**。原因：上一轮没有对 `ifAlias` 的 57 行逐条统计。

### 探针自身的三处错误更正

- **15:54:01** **更正「FDB 只有 28 条」这个数字——实际是 416 条。** 原因是 `cli_dump_fdb.py` 用裸 paramiko 的 `recv` 循环读取，VRP 在 28 行后分页停下、读取提前结束，而当时没有核对行数就下了结论。实际：416 条全部 `dynamic`，跨 9 个 VLAN（`190` 227、`191` 66、`300` 47、`193` 22、`192` 19、`241` 16、`195` 12、`189` 4、`321` 3），4 个端口（`GE0/0/52` 409、`GE0/0/48` 5、`GE0/0/6` 与 `GE0/0/12` 各 1），缺端口 0 条、缺 VLAN 0 条。**由此还推翻了此前对这台设备的定性**——原先据 28 条判它是「纯二层过路、所有 MAC 都在 GE0/0/52」，实际它是个正常的带 SVI 网关的接入交换机（VLAN 241 有 16 条）。V7 §4.3.1、§4.4、§15.1、§十八 与本目录 NOTES.md 全部同步更正，并写进 §十八 提醒：截断的读取会造出「设备很简单」的错误印象，进而推出「这台不受影响」的错误结论。
- **15:54:01** **更正「私有子树 0 个节点」这个结论——那是探针的 bug，不是设备为空。** `probe_private_tree.py` 只统计深度 ≤2 的节点，而华为私有子树实际深度到 12，于是 **11,338 个 varbind 全被筛成 0**。设备明明有数据，被探针筛没了。**教训写进 §4.3.1：探针报「0 行」时，先查探针本身，再归因到设备。**
- **15:54:01** 更正 V7 §4.3.1 对 VACM 掩码 `F0` 的解读：先前写成覆盖 `directory/mgmt/mib-2/transmission`。按 RFC 3415 的掩码语义，置位对应 `internet` 之下的第 1..4 号子标识符，即 `directory(1)/mgmt(2)/experimental(3)/private(4)`——**含 `private`，也就是 `1.3.6.1.4.1` 企业子树同样放行**。这与「私有子树有数据」一致，原来的解读反而对不上。

### 现场验证第二轮：三个关键问题的收敛（2026-10-12 下午）

- **15:54:01** **回答「SNMP 侧 FDB 要不要开」：不用开，也开不出来。** `HUAWEI-L2MAM-MIB`（根对象 `1.3.6.1.4.1.2011.5.25.42.2`，官方 EDOC1100129255 用其中的 `hwDynMacAddrQueryTable` 按条件查动态 MAC）在这台设备上**存在且可以走**——整棵子树 11,338 个 varbind、14 张表。但拿 CLI 已知的 MAC（`00b0:d0:53:84:4d` → `0.176.208.83.132` 形式）在其索引里搜索，**一条都没命中**。Q-BRIDGE 的两张 FDB 表在 agent 树里也不存在（`GETNEXT` 直接跳过）。**两条路都断，且都不是配置问题——固件没把动态 MAC 表放进 SNMP，改配置不会有用。** 结论写进 §4.3.1 与 §15.1。
- **15:54:01** **V200 的 ntc-templates 模板复核 → 通过。** 锁定版 `huawei_vrp_display_mac-address` 解析夹具 `fdb_raw_display.txt`（33,630 字符 / 422 行）出 **416 条**，`destination_address` / `destination_port` / `vlan_id` / `type` 四列齐全，缺端口 0、缺 VLAN 0。§4.3 与 §15.1 的「模板未通过」改为「已通过」。
- **15:54:01** V7 §4.3 补两条实测约束（均在模板复核过程中踩出来）：**抓夹具与生产回退路径都必须走 netmiko**，裸 paramiko 的 `exec_command` 不发 `screen-length 0 temporary`，VRP 按终端宽度分页、28 行就打出 `---- More ----`，模板抛 `TextFSMError`——这正是 §九「分页用该驱动的 `screen-length 0 temporary`，不自写分页状态机」的实测依据；**喂模板前必须去掉 VTY 提示头**（三行，第一行 `Info: The max number of VTY users is 10, and the number` **行首没有空格**，按前导空格匹配会漏掉），模板抛 `TextFSMError: State Error raised`。这三条是登录横幅不是命令回显，不能依赖驱动自动剥离。
- **15:54:01** §15.1 的未通过项收窄为**一项**：仍需在一台 SNMP 侧 FDB 有行的设备上补主路径对账与 `T_snmp`（本机 SNMP 侧恒空，拿不到非空样本）。CLI 侧已不再阻塞。**V600 样本按决定后遇到再处理，不计入当前门槛**，已在 §15.1 状态表与 §十八 记录。

### 端口描述不脱敏（撤销上一条）

- **15:54:01** **撤销 15:14:33 那条「端口描述按个人信息处理」的设计，改为按原样落盘、不脱敏。** 理由：`switch_ports.description` 的用途就是让运维查到「这个口是谁的」，姓名本身就是有效信息，脱敏会让这份数据失去意义。已撤销的落盘替换全部还原——用 `recover_ifalias.py` 从设备重新取回 `ifAlias` 权威值，按 ifIndex 写回 `snmp_raw_trimmed.json` 与 `snmp_summary.json`。**还原时不能反向替换占位符**：上一轮的占位号与真实值的对应关系是手算的、算错了（把 `songchaoyang` 标成了 `xumai-sxf-box` 的槽位），只能按 ifIndex 重新取。V7 §16 相应改写为「原样落盘不脱敏」，但**保留**两条约束：端口描述是人工填的，**不能作为端口归属的判据**，只认人工标注的 `role`；`description` 不受 NetPulse 控制、可能过期，**不能当台账依据**，台账身份以 §5.3 的白名单绑定为准。
- **15:54:01** `test/2026-10-12-device-verify/scrub_ips.py` 收敛为只处理 IPv4，移除姓名脱敏逻辑（`SENSITIVE_TOKENS` 与 `scrub_names()` 已删）。业务网段地址的 94 处脱敏保留。

### 变更日志机制

- **16:51:49** 新增本文件，并新增 `AGENTS.md`「变更日志维护」章节，规定每次改动后必须维护。
- **16:51:49** 变更日志时间戳由纯日期改为精确到时分秒。
  原因：本项目单日迭代密集（一次审计会话内即产生 V4、AGENTS.md、CHANGELOG.md 三份文件），
  仅按日期分组无法判断同一分钟内改动的先后顺序与因果关系。

### 新增 V5 设计文档

- **17:02:06** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V5.md`（937 行，19 节）。
  针对 V4 审计发现的 5 个阻断级、14 个高风险、7 个中等问题完成修订。
  数据模型从 16 张表扩至 20 张表（新增 `port_config_snapshots`、`api_idempotency`、
  `roles`/`permissions`/`user_roles`/`role_permissions`）。

- **17:02:06** 新增中等问题（V4-P2）的推荐修改意见，已全部落入 V5 §1.3。

### 工作区与约定

- **17:07:07** 新增 `test/` 目录，用于存放临时性测试与验证文件（PoC 脚本、解析样本、输出留档）。
  原因：V5 §十五 列出多项待实测的 PoC，其执行产物需要一个明确归属，否则会散落在仓库根目录或被误当作设计文档。
  同目录新增 `README.md` 明确该目录**不是测试套件、不构成产品结论、不参与交付**。
- **17:07:07** 修正 `AGENTS.md` 中因 V5 产生而过时的描述：当前规格由 V4 改为 V5；版本规则由"保持 V3 冻结"改为"保持 V3、V4 冻结"；
  端口护栏约束由 V4 的黑名单式（`uplink`/`trusted` 永不阻断）更新为 V5 的白名单式（**仅 `role='user'` 可阻断**），
  并补充配置快照回写、级联端口保护两条 V5 新增约束；审计编号约定改为指向本文件的「审计编号索引」。
  原因：AGENTS.md 若停留在 V4 口径，会诱导后续改动把 V5 已修正的设计改回去。

### 新增 V6 设计文档

- **17:30:35** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V6.md`（973 行，19 节）。
  针对 V5 审计发现的 4 个阻断级、7 个高风险、5 个中等问题完成修订。
  表数量更正为 23 张（V5 标称 20 张但漏列 `role_permissions`）。

- **17:30:35** **并发度模型引入会话数 K**（V5-P0-3）。V5 的容量表只预算了 MAC 表轮询，
  漏掉 V5 自己新增的通道三采集会话——这是 V5 批评 V4 的同一类错误。V6 改为 `W ≥ N×T×K/P`，
  按 K=1.2 重算各档并发（20→2、50→5、200→17、500→24），并明确通道三优先走 SNMP 以压低 K。
  原因：K 若按 CLI 回退（K=2.2）会使 200 台规模所需 worker 接近翻倍，直接影响部署成本。

- **17:30:35** **`miss_rounds` 仅在成功采集后递增**（V5-P0-4）。
  原因：V5 用轮次计数替代墙钟差来判断离线，但熔断、SSH 超时、队列丢弃都会造成连续取不到 MAC，
  误判来源只是从时钟换成了计数，故障模式并未消失。V6 把"采集健康度"与"终端离线"彻底分离，
  后者只看成功采集结果，前者由 `last_collect_time` 陈旧告警独立反映。

- **17:30:35** **修正审计留存 DDL**（V5-P0-1）。
  原因：V5 对 `config_backups.switch_id`、`task_runs.switch_id` 执行 `ADD COLUMN`，
  但这两列在 V4 中已存在，重复加列会直接报错。要改的是外键级联行为，正确写法是先 `DROP CONSTRAINT` 再重建。
  V6 同时记录了 `IF EXISTS` 在达梦 DM8 下的可用性待 PoC 确认。

- **17:30:35** **通道三按设备类型分层**（V5-P1-1）。
  原因：V5 称"从各纳管交换机采集 ARP 表天然覆盖所有网段"属过度声明——纯 L2 接入交换机通常无 VLAN SVI，
  ARP 表为空。V6 明确 L2 设备的终端 IP 需从上联 L3 设备反查，并在 `device_ledger` 增加 `ip_source` 标注来源。

- **17:30:35** **预检结论拆为三列**（V5-P1-4）。`isolate_vlan_id` 由一列三义拆为
  `isolate_vlan_id` + `precheck_status` + `precheck_time`，并明确策略与预检不一致时拒绝执行。

- **17:30:35** **幂等键改按 `client_name` 归属**（V5-P1-2）。
  原因：V5 按 `token_id` 唯一，但 OA 凭证轮换或多副本会使用不同 Token，
  同一 `approval_ticket_id` 会产生多条记录导致重复写入。业务键归属应是调用方系统，不是某次签发的凭证。

- **17:30:35** **达梦 DM8 中文字段按 3 倍字节放大**（V5-P1-6）。
  原因：达梦 `VARCHAR(n)` 按字节计长，UTF-8 下一个汉字占 3 字节，`device_name VARCHAR(100)` 只能放约 33 个汉字
  且**静默截断**——这是跨库兼容中最容易被忽略的一类静默故障。V6 规定 DAO 层统一放大 3 倍，
  并在 PoC §15.6 增加中文写入回归。

- **17:30:35** 补出 `switches.is_active` 的完整 ORM 定义（V5-P1-5），
  补 `detection_events.event_type` 完整枚举含 `binding_violation`（V5-P1-7），
  策略表补 `ck_policy_scope` 约束（V4-P2-22 落地）。
  原因：V5 修完模型与 DDL 漂移问题后又复现一次，V6 明确"§7.3 是权威模型，§7.4/7.5 DDL 与之一致"。

- **17:30:35** PoC 清单明确 **go/no-go 门槛仅为 §15.1（MAC 表解析）与 §15.2（并发实测）**（V5-P2-5），
  并新增"负载仿真验证"作为规模化验证的唯一手段（V5-P1-3）。
  原因：V4/V5 的 SLA 错误都源于"用单台测时延推算全网"，而 PoC 阶段也无法用几台真机实测 200 台规模。

- **17:30:35** 修正 `AGENTS.md` 中因 V6 产生而过时的描述：当前规格由 V5 改为 V6；版本规则由"保持 V3、V4 冻结"改为"保持 V3、V4、V5 冻结"；
  审计编号索引补入 V5 审计命名空间，后续新审计改用 `V6-Pn`。
  新增两条不可回退约束：**`miss_rounds` 仅成功采集后递增**（V5-P0-4）、
  **并发度计算必须含会话数 K**（V5-P0-3）。
  原因：同上——指令文件若停留在 V5 口径，会诱导后续改动退回 V6 已修正的缺陷。

### V6 初稿审计落盘

- **2026-10-10 21:46:57** 按 V6 初稿审计修订正文（`V6-P0-1`～`V6-P0-3`、`V6-P1-1`～`V6-P1-8`、`V6-P2-1`～`V6-P2-6`），并改 `AGENTS.md` 中会把旧算法写回去的约束。下列各条写明撤销了初稿的哪一句、为什么撤销。

- **2026-10-10 21:46:57** **撤销初稿 `K=1.2` 与 CLI 回退 `K=2.2`（V6-P0-1）。**
  初稿把 K 标成「SNMP 通道三 + 摊销」，分项相加只有约 1.05；同时又要求 MAC 与 ARP 合并为一次 SSH，容量表却按两次 SSH 把 K 写成 2.2。
  现行为 `K(P) = 1 + P/1800 + P/3600`。20/50/200 台建议 W 改为 **2 / 5 / 14**。超过 200 台不再给建议 W（撤销 500 台、W=24 那一行，它和「另行评估」是两套承诺）。
  ARP 走 CLI 时默认并进同一次 SSH，用实测 `T` 重算；只有合并不了的那一台 `K_i += 1`。发现延迟改为 `max(P, S)`，且要求 `S ≤ P`，不再把 `P` 与 `S` 相加。20 台与 50 台的发现延迟都改为 ≤ 2 分钟。

- **2026-10-10 21:46:57** **收紧 `miss_rounds` 的观察域，并补上从未出现的 DDL（V6-P0-2、V6-P1-7、V6-P1-8）。**
  初稿写「采集成功且 MAC 未出现就加一」。台账是全网一行一个 MAC，其他交换机的成功采集会把在线终端打成离线。
  现改为本轮成功结果收齐后结算，只处理 `current_switch_id` 落在本轮成功交换机上的行。
  撤销固定 3 轮：阈值改为 `ceil(300 / P) + 1`，避免短于交换机 MAC 老化时间。
  `device_ledger.miss_rounds` 与 `device_ledger.ip_source` 写入 §7.3 和 §7.4。未给 DDL 的表改以 V5 为基线，**撤销「沿用 V4」**——V4 没有 `miss_rounds`。
  §十四的「每小时约 12 万行」改为 12 万次 upsert，台账仍约 3000 行。

- **2026-10-10 21:46:57** **去掉重复的 `ADD COLUMN is_active`（V6-P0-3）。**
  初稿在 §7.4 和 §7.5 各加一次，第二句会因列已存在失败，与 V5-P0-1 是同一类错误。现在全库只保留 §7.4 的那一次。

- **2026-10-10 21:46:57** **撤销「enforce 可抢占采集会话」（V6-P1-1）。**
  Celery 取消不了阻塞在 Netmiko 里的 SSH，强行断开会留下 VTY。对外不再承诺固定 5–15 秒。阻断等待带租约的 per-host 锁，最坏加上一次 `COLLECT_TIMEOUT_SEC`（默认 30 秒，待实测回填）。

- **2026-10-10 21:46:57** **幂等主体从 `client_name` 改为 `client_id`（V6-P1-2、V6-P2-4、V6-P2-5）。**
  撤销「`(client_name, idem_key)` 唯一即可」：`client_name` 在 Token 表上不唯一，两个都叫 OA 的系统会串单；初稿也没写这个名字必须来自 Token。
  新增 `api_clients`（第 24 张表），Token 引用它，幂等键为 `(client_id, idem_key)`。
  撤销「冲突后直接返回首次响应」：响应未回填时返回 `409`，只有插入成功的一方执行。达梦不写 `ON CONFLICT`。
  幂等行过期后先查业务表，禁止同一票据再执行一次。防重放增加 `X-Nonce`。
  `users.role` 退出鉴权；人机走 RBAC，外部接口只看 Token scope。
  示例时间戳由错误的 `1789012345` 改为 `1789045945`（`2026-09-10T13:12:25Z`）。

- **2026-10-10 21:46:57** **补回隔离预检条件，并加宽回滚快照（V6-P1-3、V6-P1-4）。**
  预检仍须确认 VLAN 存在且上联 trunk 已放行，`PRECHECK_TTL = 1 小时`。策略按 port > switch > global，同一范围只允许一条启用策略，无命中视为 `alert`。
  **撤销「trunk 口须先转 access」**：trunk / voice VLAN 口直接拒绝 `isolate_vlan`。快照增加 `link_type`、`native_vlan`、`allowed_vlans`、`voice_vlan`。
  解除阻断必须命中未释放的 `block_records`。`suspect_cascade` 每轮重算，低于阈值清除。

- **2026-10-10 21:46:57** **写清 IP 归属与软删除（V6-P1-5、V6-P1-6）。**
  多台 L3 命中同一 MAC 时，先选接入 VLAN 的网关。`ip_mac_conflict` 定义为同一 VLAN、同一 IP、两个 MAC。SNMP ARP 必须带 VLAN context。
  软删除只走 `is_active=false`，调度与阻断都跳过；不提供 `DELETE FROM switches`。快照外键改为 `ON DELETE RESTRICT`。
  **撤销「DAO 层把中文字段乘 3」**：权威模型没有跟着改，乘 3 也不是对症。现行要求达梦 `LENGTH_IN_CHAR=1`，超长由应用拒绝，不假设数据库静默截断。

### V6 复审

- **2026-10-10 21:55:28** **阻断改到本轮 MAC 结算之后（V6-P0-4）。**
  复审发现：单台采集回调里就投递 `enforce`，同一轮另一台交换机上的同一 MAC 来不及合并，漂移会被当成未授权接入去关端口。时序图还把 `miss_rounds` 画在单台成功分支里，和 §4.5 相反。
  现规定采集回调只入缓冲。结算完成、处理完 `mac_flap` 与 `suspect_cascade` 之后才投递阻断。白名单放行先于级联判断。`isolate_vlan` 预检失败的分支不再落到后面的下发步骤。

- **2026-10-10 21:55:28** **锁必须续租，采集队列不再按 IP 分片（V6-P1-9）。**
  `LOCK_TTL` 默认短于可能的长尾采集。不续租的话，会话还在，锁已经过期，第二路 SSH 会进来。现要求持有者每 10 秒续租，超时先关套接字再解锁。
  撤销「按 switch_ip 哈希到固定队列」：热分片会让 `S = Σ(T_i×K_i)/W` 不再是上界。所有采集 worker 共用一个 `collect` 队列，串行只靠 per-host 锁。

- **2026-10-10 21:55:28** **启用策略用 `scope_key` 做唯一约束；误判不再改 global 策略的 action（V6-P1-10）。**
  只 SELECT 再 INSERT 挡不住并发的第二条 global 策略，而且 UNIQUE 对 NULL 不互斥。启用时写入非空 `scope_key`，禁用时置 NULL。
  撤销「把该策略对该端口降级为 alert」：改 global 策略的 `action` 会波及所有端口。改为该端口 `enforce_suppressed=true`，只告警，直到人工清除。

- **2026-10-10 21:55:28** **Trap 不得推迟周期轮询，也不得给缺席 MAC 加轮次（V6-P1-11）。**
  60 秒最小间隔若作用于一切采集，会把 `P=60s` 的周期点推后，§2.3 的上界不成立。现仅丢弃过密的 Trap 触发。周期点照常采集。Trap 成功可以归零已出现的 MAC，但不对缺席 MAC 加 `miss_rounds`。

- **2026-10-10 21:55:28** **补上网关、上联集合，并区分失败的阻断记录（V6-P1-12）。**
  新增 `switch_svis`（第 25 张表）。接入 VLAN 的网关 = 拥有该 VLAN SVI 的 L3，不再使用没有载体的 `collected_at`。上联集合定义为同一交换机上 `role=uplink` 且 up 的端口；集合为空则预检失败。
  `ip_mac_conflict` 只告警。CLI 失败写入 `result=failed` 且 `released=true`，解除接口只接受 `result=success` 且未释放的记录。`skipped_*` 不进 `block_records`。
  预检过期的判断写成 `now - precheck_time > 1 小时`，避免把时间戳和「1 小时」这个时长直接比。

### 新增 V7 设计文档

- **2026-10-10 22:58:23** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V7.md`，并把当前规格从 V6 改为 V7。V3–V6 冻结。`AGENTS.md` 与 `test/README.md` 的回写目标改为 V7。
  原因：功能点若在成熟开源实现里已经存在，就引用该实现，不再自写交换机 CLI、MIB 和任务队列。

- **2026-10-10 22:58:23** **MAC 与 LLDP 的默认采集改为 PySNMP。** 叶名对照 Netdisco 的 `SNMP::Info`（`fw_mac`、`fw_port`、`bp_index`、`at_paddr`、`at_netaddr`、`LLDP-MIB`）。CLI 只在标准表为空或 walk 失败时经 Netmiko 回退。锐捷使用已有的 `device_type=ruijie_os`，PoC 证明登录失败之前不自写驱动。
  **撤销「每台每轮为 MAC 记一次 SSH、为 LLDP 记 `P/1800`」作为默认基线。** 这两项在 Netdisco 里本来就是 SNMP，继续占 VTY 没有依据。SSH 的默认 `K_ssh(P) = P/3600`，只摊每小时一次的配置备份。`W ≥ Σ(T_i×K_i)/P` 保留。V6 的建议 `W` 2 / 5 / 14 降为「全网 CLI 回退」包络。`T_snmp` 实测之前不发布新的建议 `W`。

- **2026-10-10 22:58:23** **`shutdown` 优先写 `ifAdminStatus`。** `isolate_vlan` 仍走 Netmiko，效果对照 PacketFence `_setVlan`，命令用 Python 重写。不调用 `save_config()`，不使用 RADIUS CoA。
  PacketFence 是 GPL-2.0，FreeNAC 自 2009 年起处于维护模式且面向 VMPS。两者的源码都不进入仓库，FreeNAC 不作为参考实现。运行时依赖只有 PySNMP、Netmiko、Celery。
  一轮收口用 beat 的 barrier 任务。不用 Celery `chord` 做结算：子任务失败时它会跳过回调，一台交换机失败就会让整轮停住。

- **2026-10-10 23:23:24** **华为 VRP 的 CLI 回退解析器定为 ntc-templates。** MAC 使用模板 `huawei_vrp_display_mac-address`，同一回退会话中的 ARP 使用能匹配实机输出的 `huawei_vrp_display_arp_brief` 或 `huawei_vrp_display_arp_all`。库版本锁定。V200 与 V600 分开用现场样本验证，未通过前该型号不得走 CLI 回退。解析失败或条目没有端口时，本轮记失败，不用残表结算。
  原因：现场设备以华为、中兴交换机和海康摄像头为主。ntc-templates 已有华为 VRP 的 MAC 模板，许可是 Apache-2.0。它没有中兴的 `show mac` 模板，摄像头也没有 MAC 表可解析，所以范围只限华为 VRP。SNMP 仍是主路径。`AGENTS.md` 已写入这条约束。

- **2026-10-10 23:32:12** **增加轻量运维：沿 LLDP 上联给 trunk 追加一个 VLAN。** 写入 V7 §二十一，并在 §8.3 增加 dry-run 与 apply。默认只读走查；apply 使用同一 `ticket_id` 和 `dry_run_digest`，且要 `confirm: true`。一次只追加一个 VLAN，从接入侧逐跳执行，读回必须等于原集合并上这个 VLAN。路径不完整、命令未锁定或中途失败则停止，不自动回滚已成功的跳。任务走 `ops` 队列，由现有 `worker-enforce` 消费，不计入 `K_ssh`。不新增表。交付放在三期，apply 还要等 §15.8。
  原因：现场会在接入交换机 trunk 上新增 VLAN，然后要在每一跳上联 trunk 上再放行一次。成熟网管没有现成按钮。GVRP/MVRP 会把 VLAN 扩散到不该到的范围，所以不采用。华为 `port trunk allow-pass vlan` 在部分 VRP 上会覆盖整表，因此未按固件确认语义前不得下发。中兴命令未锁定，不在方案里编造。准入路径仍然不保存配置；只有这一条运维路径在读回成功后可以保存该跳，且仍然禁止 `save_config()`。`AGENTS.md` 已把这条例外和「不得并进阻断」写进约束。

- **2026-10-10 23:42:31** **开发库改为达梦 DM8，方案不再使用 PostgreSQL。** 撤销「PostgreSQL 先行、四期再适配达梦」。一期按 V7 §7.4 在达梦建库。ORM 仍用标准 SQLAlchemy 类型。建表语句改为达梦语法：`BIGINT IDENTITY(1,1)`、`TINYINT`、`CLOB`、`TIMESTAMP`。时间由应用层写 UTC，不建数据库触发器。唯一约束冲突用 `INSERT` 捕获，不写 `ON CONFLICT`。删外键先查 `user_constraints`。`LENGTH_IN_CHAR=1` 保留。§15.6 改为建库前提，不再是四期事项。以后换库只改 §7.4 与 §7.5。
  原因：应用已经用 ORM，数据库差异集中在建表语句。继续把达梦留到最后一期，会让模型和 DDL 各写一套。`AGENTS.md` 已改成开发库就是达梦。

- **2026-10-10 23:57:33** **采集副本数改为可人工配置。** 新增 V7 §2.5。向导按计划台数 `N`、周期 `P` 和占位耗时 `T_onboard = 6s` 预填 `COLLECT_REPLICAS`，提交前可以改。运行满 24 小时且每台至少 20 次成功周期采集后，用 `task_runs` 的 P95 耗时计算建议值；再确认一次才写入目标。应用不挂载 Docker socket，不因任务启停容器。
  **工人副本不再用 `T_snmp × K_ssh`。** `K_ssh` 仍只数 SSH。SNMP walk 每轮按一次工时进入 `Load`，CLI 回退和配置备份分项相加，再除以 0.7 向上取整。建议值是「`S ≤ P` 且占用率不超过 70%」下的最小整数。`AGENTS.md` 已同步。
  原因：原公式把不占 VTY 的 SNMP walk 乘上约 0.02 的 `K_ssh`，会把副本数算得过小。副本要能先按台数开工，再凭日志修正，并且必须由人确认后才改常驻份数。

- **2026-10-11 08:42:09** **采集净空改为按墙钟工时，向导占位改为 15 秒。** 撤销把 `S = Σ(T_i × K_i) / W` 和 `W ≥ Σ(T_i × K_i) / P` 用于 SNMP 主路径：`K_ssh = P/3600` 乘上 walk 耗时会把副本数缩小约两个数量级。现行 `S = Σ(T_round,i) / W`，`T_round` 是该设备这一轮的墙钟秒数；周期采集只计一次，备份按 `T_backup × P/3600` 摊入。`K_i` 只对照 VTY。
  撤销向导 `T_onboard = 6s`。改为 15 秒（单次超时 30 秒的一半），`W_init = max(1, ceil(N × 15 / P / 0.7))`。§2.3 默认周期下 20 / 50 / 200 台预填 **8 / 18 / 48**。这三个数不是建议 `W`，也没有发现延迟承诺。
  样本规则仍是 24 小时、每台至少 20 次成功周期采集。建议改为 `Load = Σ(T_p95,i / P) + Σ(T_backup,i / 3600)`，`W_rec = max(1, ceil(Load / 0.7))`，`S = Load × P / W`。`collect_snmp` 与 `collect_cli` 合成一台的一个 P95，不再乘 `K_cli`。确认前不改 `COLLECT_REPLICAS`。样本未到时，轮次超过 `P` 或 `collect` 队列积压就提示，不自动改副本。CLI 回退包络 2 / 5 / 14 保留，其 `T_round = T × K(P)`。`AGENTS.md` 已同步。
  原因：Oxidized 用 `ceil(台数 × 耗时 / 间隔)`、LibreNMS 用「消耗工时 < 工人数 × 周期」，都按墙钟秒数定并发，不用 SSH 会话数去乘 SNMP。本方案的 24 小时门槛比 Oxidized 的逐任务重算慢，所以初值必须偏宽，并且积压要当天可见。

- **2026-10-11 09:13:27** **写入审计后直接采纳的 8 条，不新开审计编号。** 采集工时公式保持 08:42:09 的版本，本条不改它。
  1. 上联 trunk 的 dry-run 与 apply 共用一行 `(client_id, ticket_id)`。`op_state` 是 `api_idempotency` 的列。apply 只有把 `planned` 条件更新为 `applying` 且影响行数为 1 时才写设备。尚未写入任何跳时，现场摘要不一致就改回 `planned`。`applied` / `failed` / `refused` 的重放只返回已记录结果。不靠第二条 `INSERT`，也不新增第 26 张表。原因：已回填的 dry-run 响应会被 §8.2 第 4 条当成「已经执行过」，第二次 apply 会直接返回计划而不改设备；两支并发 apply 也会同时写入。
  2. 空库只执行 §7.4 的 25 张达梦 `CREATE`。主键和外键都是 `BIGINT`，ORM 仍用 `Integer`。`switch_ports` 增加由采集回写的 `native_vlan`、`allowed_vlans`。四张流水表按月 `INTERVAL` 分区，主键包含时间列，因为达梦水平分区的主键必须包含分区键。`api_idempotency` 的业务唯一索引是 `GLOBAL (client_id, idem_key)`，不把 `created_at` 加进去；达梦若拒绝，则这张表不分区，按 `expires_at` 删除。§7.5 只重建旧库上仍为 `CASCADE` 的外键，不再 `CREATE switches_deleted_log`，也不再 `ADD COLUMN`。原因：旧脚本从 `switch_ports` 建起，引用尚未创建的 `switches`，未给 DDL 的表又被退回 V4/V5，空库无法一次建完，而且 `INTEGER` 外键对不上 `BIGINT` 主键。
  3. SNMP 读写凭证分开：`snmp_write_community_encrypted` 与 SNMPv3 的 user、auth、priv 都加密存放。写凭证为空或 SET 被拒绝时，`shutdown` 改走 Netmiko。禁止用 `snmp_community_encrypted` 做 SET。原因：读 community 通常没有写权限，用它 SET 会失败后又没有明确退路。
  4. 同一端口已有 `result = success` 且 `released = false` 的阻断记录时，不再投递 `enforce`。`mac_flap` 只记事件。解除阻断只有设备确认恢复成功才把 `released` 写成 true；失败保持 false，原因写入 `audit_logs.detail`，记录仍可再次解除。原因：每轮都对已关闭的端口重复下发，以及恢复失败却标成已释放，都会让端口状态和台账对不上。
  5. trunk 路径止于 `switch_svis` 已有目标 VLAN 的交换机，只保留到该终点的最短上联；等长的两条都保留，旁路上联不改。环路或超过 `TRUNK_VLAN_MAX_HOPS = 8` 整单拒绝。路径不完整或命令未锁定时不先推前半段。成功写入的交换机，其全部端口的预检改为 `unknown`，`allowed_vlans` 仍等下一轮采集回写。原因：沿所有 up 的上联扩散会改到不在去往网关的路径上的 trunk。
  6. 删掉「拓扑周期还没定」。LLDP 周期就是 §2.2 的 30 分钟。`collected_at` 早于 60 分钟，或没有邻居行，apply 拒绝。
  7. 一轮 barrier 等到每台进入成功、失败、丢弃或超时（`COLLECT_TIMEOUT_SEC`）再结算。还在执行的不当成失败。超时不改 `miss_rounds`，也不刷新 `last_collect_time`。仍不用 Celery `chord`。原因：按时钟收口会把尚未返回的交换机算进失败，缺席 MAC 的结算就会偏。
  8. 思科桥表必须带 `community@vlan` 或 SNMPv3 context，不带 context 的表不得用于结算。华为与 H3C 在基础 community 上 walk `dot1qTpFdbPort`，索引是 `dot1qFdbId` + MAC；华为端口映射优先 `hwL2IfPortIfIndex`。`community@vlan` 在华为或 H3C 上为空，不能单独触发 CLI。CLI 文本仍只用锁定的 ntc-templates。原因：把思科的 VLAN context 套到华为上，会把其实有 Q-BRIDGE 行的设备误判成空表并退回 CLI。
  `AGENTS.md` 已同步超时终态、华为 Q-BRIDGE 主路径，以及 trunk 的最短路径和 `op_state` 条件更新。

- **2026-10-11 09:36:23** **第一版只适配华为 VRP。** 思科 IOS/IOS-XE、思科 NX-OS、H3C、锐捷、中兴从可执行的适配矩阵改为 §九 的 TODO，不写 `device_type`、MIB 上下文或命令。纳管只接受 `vendor=huawei`。调度只拉取华为。MAC、ARP、隔离 VLAN、CLI 回退和 §十五 的 PoC 只保留华为路径。trunk 路径上出现非华为交换机则整单拒绝。海康仍然不登录。
  原因：多套未在现场锁定的命令一起写进规格，实现时会把占位命令当成已验证路径。先做通华为的样本，其他品牌后期再单独立项。`AGENTS.md` 已改成第一版不得为其他品牌写驱动。

- **2026-10-11 09:45:50** **写入复审的 16 条修改，不新开审计编号。**
  1. 华为 MAC 只 walk `dot1qTpFdbPort`。`dot1dTpFdbPort` 不再采 MAC。`hwL2IfPortIfIndex` 在 Q-BRIDGE 有行时也做端口映射。原因：传统桥表常常只有默认 VLAN 的残行，会被当成非空标准表。
  2. 隔离 VLAN 预检的上联集合改为与 §21.3 同一条最短路径。等长的两条都要放行，更长的旁路上联不查。原因：原先要求每一个 up 的上联都放行，trunk 追加成功后预检仍然失败。
  3. barrier 的分母是本轮华为设备。熔断在投递前记为终态。上一轮 barrier 未结束时不投下一轮。终态含成功、失败、丢弃、超时、熔断。原因：熔断设备不属于旧的四种终态，barrier 会一直等；两轮重叠会把 `miss_rounds` 加两次。
  4. `applying` 持有按票据的 Redis 锁。锁还在时另一支 apply 返回 `409`。锁过期且未写入则改回 `planned`；已写入则改为 `failed`，返回部分结果，不自动撤回。原因：进程在写成终态前退出会把票据永久停在 `applying`。
  5. 预检第 1 条改为当场读 `dot1qVlanStaticName`。样本未通过前不能判 `pass`。第一版仍不创建 VLAN。`switch_svis` 不证明二层 VLAN 存在。原因：不创建 VLAN 又要求 VLAN 已存在，却没有读取办法。
  6. 积压提示改为「尚未进入上述五种终态」，或采集队列长度持续大于 0。仍不改 `COLLECT_REPLICAS`。
  7. `suspect_cascade` 大于阈值置位，小于或等于阈值清除。等于阈值不再保持旧值。
  8. `event_type` 注释补上 `skipped_protected` 与 `skipped_cascade`。不加 CHECK。
  9. 白名单指纹覆盖方法、路径、MAC 和 PUT 的目标 `status`。同一票据先开通再停用返回 `409`，停用换新票据。
  10. 本轮周期 MAC 表成功时，结算只用这份表。60 秒内的另一份只在周期采集没有成功时顶上。
  11. `arp_via_cli` 注释改为：仅 ARP 走 CLI 时 `K_i += 1`；已因 MAC 回退加过 1 的不再加第二次。`K` 不乘 `T_round`。
  12. 写明分区表的 ORM 逻辑主键是 `id`，达梦主键是 `(id, 时间列)`。§15.6 确认 `IDENTITY` 全表唯一；若按分区各发一套，改为序列。不把 `created_at` 加进幂等唯一索引。
  13. LLDP 与 `switch_svis` 在同一事务里替换。§21 读到 0 行时，本轮采集未结束返回 `409`；上一轮仍在 60 分钟内则用上一轮。原因：先删后插会让 dry-run 把空窗看成没有邻居。
  14. 纳管只看 `vendor=huawei`。`device_type` 只在调用 Netmiko 时由代码选定，不加列。
  15. 同一 `worker-enforce` 镜像起两个进程，分别只消费 `enforce` 和 `ops`。不新增镜像，不自动改副本数。
  16. 起点交换机自己的 `switch_svis` 已有该 VLAN 时，只处理点名的那一跳，不再向外扩散。尚未放行则计划保留这一跳，已经放行则为 `noop`。撤销「计划为空、不改任何 trunk」。
  `AGENTS.md` 已同步 barrier 终态、级联阈值、Q-BRIDGE 主路径，以及预检上联集合和 `applying` 的锁。

- **2026-10-11 10:12:58** **写入复审的 11 条修改，不新开审计编号。**
  1. 隔离预检第 2 条的远端终点改为其他华为的 `dot1qVlanStaticName`，不再用 `switch_svis`。除本机外都没有该 VLAN 时，上联集合为空，第 2 条记 `pass`。未读完保持 `unknown`。放行集合候选叶是 `dot1qVlanStaticEgressPorts`，样本未通过不能 `pass`。撤销 09:45:50 第 2 条「预检与 §21.3 共用 SVI 终点」的理由：隔离 VLAN 通常没有网关，那条规则会让 `isolate_vlan` 永远降级为 `alert`。
  2. 未释放成功记录只在采集仍看到阻断效果时禁止再投递。端口已回到启动配置时写 `block_drift`，下一轮可再下发并更换 `snapshot_id`，不另插第二条未释放记录，仍然不保存。运行态已等于快照时，解除只标 `released`，不再下发恢复命令。原因：不保存使重启会撤掉阻断，旧规则又禁止再下发，兜底之后准入停在「记录仍显示阻断」。
  3. §21.3 新鲜度只看路径上的边。0 行是空结果，SVI 为 0 不拒绝。本轮 LLDP 未终态时，60 分钟内有上一轮就用上一轮，否则 `409`。撤销 09:45:50 第 13 条「0 行即本轮尚未结束」的理由：事务替换后读者看不到空窗，纯二层交换机的 SVI 本来就是 0 行；原先的绝对拒绝会挡住「起点已有 VLAN、只改点名一跳」。
  4. 二期按 §2.2 用 SNMP 采 LLDP，只入库供预检。三期才做拓扑展示和 trunk 追加。原因：预检在二期就要用邻居，分期表原先把 LLDP 放到三期。
  5. 白名单和解除阻断的 `request_fingerprint` 改为 SHA-256 十六进制。原因：PUT 的方法、路径、MAC 和 `status` 原文会超过 `VARCHAR(64)`。
  6. LLDP 第一版不走 CLI。walk 成功且 0 行记成功空表；失败不加 `K_i`。原因：§十二 允许空表回退 CLI，但没有锁定命令，边缘交换机没有邻居时会占 VTY。
  7. 预检用到的邻居须在 60 分钟内。下发 `isolate_vlan` 时再查一次，过期则降级 `alert` 并清空预检。本机隔离不看邻居时间。`PRECHECK_TTL` 仍是 1 小时。
  8. 熔断改为 `CIRCUIT_FAILS = 5`，休息时间 `min(P × 2^k, 15 分钟)`。丢弃不计数。一次成功清零。原因：原先只写「连续失败 N 次」，N 没有数。
  9. per-host 锁和票据锁的续租放到独立定时任务。续租失败则停止写设备。原因：Netmiko 堵住工作线程时，10 秒续租不会发生，45 秒后第二路会话可以进来。
  10. 每一跳读回后立刻写入 `response_body`。「已经写入」以这份正文为准。恢复时正文还没有该跳，先读设备：已含目标 VLAN 则记 `noop`，集合对不上计划则 `failed`，不自动撤回。
  11. `AGENTS.md` 的上联约束改为：回到已离开交换机的边不延伸；没有简单路径或超过 8 跳才整单拒绝。并写入预检终点、0 行语义、`block_drift` 后再下发，以及 LLDP 不走 CLI。原因：旧条文仍写「环路整单拒绝」和「预检使用 SVI 上联集合」，后续改动会把本次结论改回去。

- **2026-10-11 11:00:44** **空库建表脚本落盘，并在 `dm8-NetPulse` 上执行通过。依赖按锁定 wheel 存放。**
  可执行脚本是 `sql/dm8/001_schema.sql`，业务用户 `NETPULSE` 下建齐 25 张表。`sql/dm8/002_legacy_fk.sql` 只给旧库，这次没执行。
  达梦把 `MODEL` 当作保留字，不加引号时建表和查询都报 `-2007`。交换机型号列改为 `"model"`，§7.3 用 `quote=True`。原因：这是列名和保留字撞车，不是类型写错。
  这台 disql 按 GBK 预扫描脚本。UTF-8 注释里的 `。` `，` `（）` `「」` 会把换行吃进注释，随后把下一行的 `BIGINT` 误报成 `-2007`。脚本仍保存为 UTF-8，交给 disql 之前转成 GBK。库字符集仍是 UTF-8。
  §15.6 在这台库上的结果：100 个汉字写入 `VARCHAR(300)` 成功（`LENGTH` 100，`LENGTHB` 300），101 个报 `-6169`；`scope_key` 的两个 NULL 可以共存；分区表 `IDENTITY` 跨月是 1 和 2；`GLOBAL` 唯一索引拒绝跨月重复的 `(client_id, idem_key)`（`-6602`）。因此不改用序列，也不取消 `api_idempotency` 分区。删除交换机时端口行级联消失。`LIMIT`/`OFFSET` 可用。
  直接依赖锁定在 `backend/requirements.txt`。传递依赖的 wheel 放在 `vendor/wheels`（当前 51 个，Windows CPython 3.14），不拆包，不放虚拟环境。`redis` 从 8.1.0 改锁到 6.4.0，因为 Celery 5.6.3 的 kombu 5.6 要求 `redis>=4.5.2,<6.5`。`ntc-templates==9.3.0` 含 `huawei_vrp_display_mac-address.textfsm`。Vue 3.5.43 的包是 `vendor/npm/vue-3.5.43.tgz`。PyPI 没有 `sqlalchemy-dm`，建表不走 ORM。PacketFence 与 FreeNAC 的源码不进仓库。

- **2026-10-11 11:52:00** **落了一期骨架，仍不连接交换机。**
  代码在 `backend/netpulse`。纳管只接受 `vendor=huawei`，其他品牌在插入前返回 `400`。端口角色由人工写入 `switch_ports`。白名单开通和停用走 `approval_ticket_id`，冲突指纹或空的 `response_body` 返回 `409`，已回填的响应原样重放。`operator` 与 `client_id` 取自登录或 Token。默认不投递 `enforce`。调度只拉启用的华为，失败、丢弃、超时、熔断不刷新 `last_collect_time`。`MacSource.walk` 在样本通过前直接拒绝，避免没有设备时把全网记成采集失败。向导预览不写 `COLLECT_REPLICAS`；确认后写入 Redis 键 `netpulse:COLLECT_REPLICAS`（本机没有 Redis 时用 `backend/.runtime`），并记审计。不新增表，不启停容器。
  原因：设备还要过几天才到，§15.1 和 §15.2 过不了，但这几项不依赖真机。若现在就把 SNMP walk 接上，调度会把连不上的交换机记成失败。
  同一条目把两处原先没写死的字节序补进 V7。HMAC 是方法、路径、时间戳、nonce 四段用 `\n` 连接后再接原始 body。指纹各段也用 `\n` 连接。一期 `status` 只接受 `active` 和 `disabled`，绑定只接受 `global` 且 `bindings` 为空。原因：代码已经按这个算，规格不写分隔符的话，下一次实现会对不上。
  `AGENTS.md` 不再把仓库说成纯文档，并改掉「这台实例 `LENGTH_IN_CHAR=1`」。这台库的该参数是只读 0，列宽已经乘 3。撤销那句的理由：照着去改 `dm.ini` 会得到 `-836`，或者让后面的人把已加宽的列改回去。
  达梦方言不读驱动的 `lastrowid`（那不是 `IDENTITY`），插入后用 `@@IDENTITY`。连接改为手动提交，否则失败语句会留下前一条插入。布尔按 0/1 绑定。`model` 继续加引号。
  明确没做：阻断、隔离 VLAN、LLDP 入库、trunk 追加、配置备份、Trap、per-host 锁续租、台账结算落库。`backend/tests` 33 项通过，其中达梦往返用的是测试行并已删掉。这不是 §15.1，也不是 §15.2。环境没有 `httpx`，没有跑 HTTP 客户端。`vendor/wheels` 仍是 Windows CPython 3.14，不能装进 Linux 容器。

- **2026-10-11 12:10:46** **补上一期人机界面，以及界面要用的列表接口。**
  页面在 `frontend/static`：登录、只登记华为、手工端口角色、全局白名单、台账、告警、审计、副本数向导。Vue 3.5.43 与 Element Plus 2.14.7 用锁定包里的浏览器构建，不提交 `node_modules`。Vis-network、阻断、隔离、解除阻断、trunk 和在线 MAC 表没有做。
  原因：这些页面只读写已经有的表和人工录入，不需要交换机。若现在把采集状态画成「正常」，会把还没接通的轮询说成已经在跑。
  界面走会话 Token，不走外部 HMAC。白名单在界面上 `source=manual`，不占用 OA 的 `approval_ticket_id`。列表最多 200 行，响应不带回 community 或 SSH 口令。向导预览仍不写 `COLLECT_REPLICAS`，未勾选确认时保存返回 `400`。任一启用用户可以登录，因为 `roles` 还没有灌入；`users.role` 继续不参与鉴权。
  用无头 Chrome 走通了登录、登记交换机、端口角色、白名单停用，以及未确认时不能写入副本数。测试行和临时用户已删除。`backend/tests` 现为 34 项。

- **2026-10-11 12:50:10** **空库脚本写入默认界面用户 `admin`。**
  `sql/dm8/001_schema.sql` 与 V7 §7.4 在建表之后增加一条 `INSERT`。登录用户名是 `admin`，口令原文是 `admin`，`password_hash` 只存 `pbkdf2_sha256`。已有同名用户时不覆盖。`users.role` 仍取默认 `viewer`，不参与鉴权。
  原因：界面已经要求登录，但 `users` 没有初始行，打开页面无法进入。这次只在已建好的库上执行了这条插入，没有重建 25 张表。入库后用同一哈希核对口令通过。

- **2026-10-11 12:54:13** **登录后可从用户菜单修改自己的口令。**
  右上角用户名展开「修改密码」和「退出登录」。对话框填写当前口令、新口令和确认口令。接口是 `PUT /api/v1/session/password`，只改当前会话用户。当前口令错误返回 `400`，会话继续有效。审计动作 `change_password` 不写口令原文。
  原因：默认账号 `admin` 的口令也是 `admin`，需要在界面上改掉，而又不能把改口令做成未登录接口。

- **2026-10-11 14:29:18** **补记界面重排，并补上改密后的测试数。**
  `frontend/static` 的布局改为控制台：登录页左侧说明、右侧表单；侧栏按资产、准入、系统分组；顶栏是当前位置和用户菜单。每页有标题和一句说明，表单与列表分卡片。状态用标签，没有数据时用空状态。窄屏把侧栏收成顶部可横滑入口。接口、字段和阻断规则都没有改。
  原因：12:10:46 的页面是组件默认堆叠，登记项挤在一行，空表看不出下一步。这次只改呈现。
  同时补记 12:54:13 漏写的测试数。改密之后 `backend/tests` 是 35 项，不再是 12:10:46 写下的 34 项。原因：当时条目只写了接口，没有把新增的那一项算进去。

- **2026-10-12 10:03:19** **新增凭证档案：交换机登记改为「名称 + IP + 选档案」，不再逐台填 community 与 SSH 口令。** 不新开审计编号。
  1. 新增第 26 张表 `credential_profiles`，是 SNMP 与 SSH 凭证的**唯一真相**。用 `kind` 区分 `snmp` / `ssh`，两张档案而非一张合成档案——两者的认证方式、轮换周期和责任人通常不同，合成一份会导致改 community 时被迫连带改 SSH 口令；3 份 SNMP × 3 份 SSH 也会变成 9 个档案。档案名唯一，`enabled` 软删除，`revision` 每次内容变更 +1。
  2. `switches` 增加 `snmp_profile_id`、`ssh_profile_id`（均 `ON DELETE RESTRICT`）、`snmp_profile_revision`、`ssh_profile_revision`、`credential_resolved_at`。原有 `*_encrypted` 列**不删**，降级为**解析快照**：服务端在登记、改绑或显式 resolve 时把档案的值解密后重新加密写入。**任何路径都不再接受请求体直填。**
  3. 保留快照而不是让采集路径每次 JOIN 档案：§4.3、§4.4、§5.6、§九、§10.1、§二十一 六条已闭合的读路径全部在读 `switches` 上那几列，改成 JOIN 会让六处同时变动。代价是两处可能不一致，`revision` 就是对账用的版本戳；`switches.snmp_profile_revision < 档案.revision` 即「待生效」，列表页显示标签。
  4. **改档案不自动改设备。** `PUT` 只让 `revision + 1`，要 `POST .../resolve` 才落到交换机。理由：一次编辑不可能让 200 台在同一瞬间换掉密码；做成自动生效的结果是 NetPulse 认为凭证已换、设备还在用旧口令，表现为全网采集失败，而根因在设备侧，极难定位。轮换顺序固定为**先改设备 → 再改档案 → 再 resolve**。resolve 不连设备、不写设备配置、不占 per-host 锁、不计入 `K_ssh`，重复执行幂等。
  5. 被交换机引用的档案拒绝停用，返回 `409` 与引用清单。档案只停用不删除，也没有 `credential_profiles_deleted_log` 一类的留痕表，因为它不存在物理删除路径。
  6. 登记交换机时 `snmp_profile_id` 必填（为空 `400`），`ssh_profile_id` 可留空。SNMP 是一期唯一采集主路径，不绑定等于登记一台注定采集失败的设备；SSH 只服务于 CLI 回退、配置备份、`isolate_vlan` 与 §二十一，留空只是这台设备不参与这几条路径。
  7. `snmp_profile_id` / `ssh_profile_id` 允许为 NULL，用于存量设备与「先建台账后接档案」。`switches` 上的旧凭证列保留，所以**不需要数据迁移**。
  8. 列表与详情接口永不返回凭证明文或密文，只回 `has_read_community` / `has_write_community` / `has_auth_key` / `has_priv_key` / `has_password` 布尔，与 `users.password_hash`、§8.7 交换机列表同一口径。`audit_logs` 的 `detail` 只记改动的**字段名**不记值。`created_by` / `updated_by` 取自会话用户。
  9. **撤销 §7.2 的「不为此再增加第 26 张表」整体封顶。** 该约束原本只针对 `COLLECT_REPLICAS`（写 Redis 键）与 §二十一 的 `op_state`（挂 `api_idempotency` 的列），两者仍然成立、仍然不建表；§二十一 与 `stores.py` 里提到「第 26 张表」的地方已改为不带序号的说法。撤销的是「表总数止于 25」。原因：`switches` 上逐台直填意味着 200 台就是 200 份 community、200 份口令散在 200 行，一次全网改密要改 200 行，任何一次导出设备清单都可能把 200 份口令一起带走。
  10. §8.1 的 `credential:write` scope 落到具体对象：档案的建、改、停用、resolve 与交换机的绑定、改绑。一期这些接口**只在界面暴露**，不进 §8.3 的对外清单，因此一期实际不校验 scope（界面走会话 Token，`users.role` 不参与鉴权、`roles` 未灌入）。这条限制记入 §十八。
  原因：现场是按厂商分组管的，同一型号的几十台交换机用同一套 community 和同一个 SSH 账号。让登记人每次凭记忆或翻文档去填，迟早会填错，而且填错之后没有任何地方能看出「第 3 号和第 7 号用的不是同一个口令」。凭证预设把「用哪套账号」变成一次选择，把「改密」变成一次改档案加一次显式 resolve。
  开源参照记在 §1.6，均**只借语义、不引依赖**：Oxidized 的 `vars:` 全局预设加每节点 `vars_map` 的分层优先级，以及 source 文件可用 GPG 加密，对应本方案的档案 + 引用与加密存储；NetBox 作为反面参照，其核心不存设备凭证、`netbox.netbox.netbox_device` 模块没有任何用户名/口令参数，所以不能照它做成「设备上不带凭证」；ntopng 每台各存一份 community 与 v3 九字段、另有默认值预填，其中**默认值预填**与 CSV/JSON 的列序可借鉴，**逐台各存一份**不采用。ntopng 是 GPL-3.0，作不作依赖与 PacketFence 同样处理。
  配套改动：`001_schema.sql` 建表序号整体后移一位并插入 `credential_profiles`；新增 `sql/dm8/003_credentials.sql` 给已建过 25 张表的旧库做增量（建表 + 5 个 `ADD COLUMN`，空库不执行）；§15.6 增加四条档案验证项（`CHECK` 拒绝第三种 `kind`、同名拒绝、两个 `RESTRICT` 外键挡住 `DELETE`、resolve 前后密文与 `revision` 一致性）。§二十一 写明逐跳会话用的是快照、该跳没有 SSH 档案即失败停止。§十三 的一期 MVP 交付内容加入「建凭证档案并按档案登记」。
  **本次只改规格与脚本，代码全部未实现**：`backend/netpulse/models.py` 还没有 `CredentialProfile` 与 `switches` 的 5 个新列，`services.create_switch` 仍接受请求体里的 `snmp_community` 与 `ssh_password` 直填，`httpapi.py` 还没有档案接口，前端没有档案页。因此 §7.1 的「模型与 DDL 一致」目前**尚未成立**，这是本次改动留下的已知缺口，必须在下一次实现里补齐——先把 ORM 与服务层改成档案引用，才算兑现 §7.6。`001_schema.sql` 与 `003_credentials.sql` 均**未在 `dm8-NetPulse` 上执行**，建库验证仍停在 2026-10-11 的 25 张表状态。
  `AGENTS.md` 的凭证条目从「必须加密存储」扩为「加密存储且只有一个真相」，写入档案、快照、resolve、轮换顺序、被引用拒停五条。

- **2026-10-12 10:09:54** **补全 SNMP 版本与 auth/priv 算法的选择规则，新增 §7.6.9。** 不新开审计编号。本次是 10:03:19 那条的设计细化，不改档案/引用/resolve 的任何一条结论。
  1. `snmp_version` 取 `v1` / `v2c` / `v3` 三值，默认仍是 `v2c`。三者在 PySNMP 里是同一套 API，只换 `mpModel`，不产生分支代码。`v1` 保留是因为华为命令里有，不给就是人为设障，但不作默认值也不进向导初值。
  2. **安全级别由字段推导，不新增 `snmp_security_level` 列。** LibreNMS 存 `authlevel`、ntopng 的 CSV 模板有 `LEVEL`、`SNMP::Info` 的参数是 `SecLevel`，本方案三项都不跟。auth 空 priv 空 = `noAuthNoPriv`；auth 有 priv 空 = `authNoPriv`；两者都有 = `authPriv`；auth 空 priv 有 = 非法 `400`。理由是这三值完全由另外两列决定，单独存一列会造出「`authPriv` 但没填 priv key」这种设备侧不存在的状态；华为 CLI 的 `authentication-mode` 与 `privacy-mode` 本身也是两个独立可选关键字，填了哪个就是哪一级。
  3. **auth 算法只开放 `MD5` / `SHA`，不开放 PySNMP 的 SHA-2 系列。** 华为 VRP 的 `snmp-agent usm-user v3 ... authentication-mode` 官方命令参考只给 `md5` 和 `sha` 两个值（华为企业技术支持 DOC1000047414、EDOC1100208827）。PySNMP 7.1.30 按 RFC 7630/7860 实现了 `usmHMAC128SHA224AuthProtocol` 到 `usmHMAC384SHA512AuthProtocol`，但**库里能选不等于设备支持**，界面上给了只会连不上，而且 SNMPv3 连不上时 PySNMP 抛的是认证失败，排查时容易先怀疑口令不怀疑算法。取交集，不取超集。
  4. **priv 算法取 `DES` / `3DES` / `AES-128` / `AES-192` / `AES-256`**，对应华为的 `des56` / `3des168` / `aes128` / `aes192` / `aes256`。注意 `des56` 与 `3des168` 是华为写法而非 RFC 里的 `DES` 与 `3DES`，档案里存通用名，映射写在 §7.6.9.5。`DES` 保留但标注不推荐——56 位密钥不满足等保 2.0 访问控制项，但相当一批老华为只支持 `des56`，不给这个选项那批设备就纳管不了。
  5. **AES-192 / AES-256 的 OID 归属不在本次拍板。** 这两档有两个并存草案族：RFC 7860 用 `1.3.6.1.6.3.10.1.2.5` / `.2.6`，早期企业号草案用别的树（PySNMP 里分别是 `usmAesCfb192Protocol` = `1.3.6.1.4.1.9.12.6.1.101`、`usmAesCfb256Protocol` = `.102`，以及 `usmAesBlumenthalCfb192Protocol` = `1.3.6.1.4.1.9.12.6.1.1`、`usmAesBlumenthalCfb256Protocol` = `.2`）。华为 VRP 实际用哪一族要 §15.1 实测。处理办法是映射表对这两档保留候选，实测出结论再回写 §7.6.9.5；在那之前这两个取值不得写成确定值。
  6. **`DES` / `3DES` / `AES-128` / `MD5` / `SHA` 五项到 PySNMP 常量的映射已在锁定的 7.1.30 上实测核对过**（直接读 `backend/.venv` 里该版本 `pysnmp.hlapi.v3arch.asyncio` 的常量元组取值），不是照文档抄的：`usmHMACMD5AuthProtocol` = `1.3.6.1.6.3.10.1.1.2`、`usmHMACSHAAuthProtocol` = `.1.1.3`、`usmDESPrivProtocol` = `1.3.6.1.6.3.10.1.2.2`、`usm3DESEDEPrivProtocol` = `.2.3`、`usmAesCfb128Protocol` = `.2.4`。
  7. **OID 与 PySNMP 常量的映射写在代码里，不入库。** 档案只存人类可读名。理由：OID 是实现细节不是业务事实，PySNMP 升级或厂商采用不同草案时改映射表即可，入库就成了第二真相。
  8. **`v3` 下 `snmp_write_community_encrypted` 必须为空。** SNMPv3 没有写 community，读写由 VACM 视图控制。§5.6 的 `shutdown` 优先写 `ifAdminStatus` 时，v3 走 `snmp_v3_user` 加 auth/priv 三元组；两处必须一致，否则 v3 设备会因「写凭证为空」每次都回退 Netmiko，白占一次 SSH。
  9. auth key 与 priv key 至少 8 字符（USM 要求，Net-SNMP 的 `-a` 建用户报同一下限），应用层校验，超长过短都 `400`。可为口令也可为十六进制串，档案不区分，输入框不校验字符集。**不存 engineID**——密钥本地化由 PySNMP 发现 `snmpEngineID` 后自动完成，engineID 属于设备且设备重建即失效。
  10. 新增一条 `CHECK`：`ck_credential_profile_snmp`（有 priv 必须有 auth）。与原有的 `ck_credential_profile_kind` 一起构成两条 `CHECK`，**但算法名不建 `CHECK`**——与 §七 的 `event_type` 同一口径，算法名写错不会静默，PySNMP 建 USM 用户时会直接抛异常，而 `kind` 写错会静默返回空。
  11. 界面上**安全级别不单独做输入框**，由 auth/priv 组合推导后在表单下方显示，让操作者看见结论而不给一个能填错的输入项。选 `v3` 时读 community 与写 community 两项禁用并置空。
  原因：把「PySNMP 支持什么」直接当成「档案能填什么」是这一项最容易犯的错。PySNMP 是通用库，算法集比单厂商设备宽得多；照库的枚举发选项，现场登记的人会选到一个设备根本不支持的组合，而失败信息（认证失败）指向的是口令，排查方向会被带偏。同理，AES-192/256 的 OID 族在不同厂商之间并不统一，在没有真机结论前先猜一个，会把一台本来能纳管的交换机变成连不上。
  改动落点：V7 新增 §7.6.9（7 个子节），§7.3 补 `CheckConstraint` 与列注释，§7.4 与 `sql/dm8/001_schema.sql`、`sql/dm8/003_credentials.sql` 同步 `ck_credential_profile_snmp` 与枚举注释，§15.1 增加 SNMPv3 凭证的真机验证项（含 AES-192/256 的 OID 归属实测），§十八 增加三条限制，§8.7 的档案页表单说明写明派生级别。仍未实现任何代码，也仍未在 `dm8-NetPulse` 上执行脚本。

- **2026-10-12 10:14:23** **`AGENTS.md` 新增「方案计划前先查开源参照（必须遵守）」章节。** 不新开审计编号。这是流程规则，不改任何设计结论。
  规定任何新功能或既有设计的改动，**在动笔写方案之前**先去 V7 §1.6 表里列出的开源产品查一遍有无可直接参照的内容。§1.6 是唯一入口，发现该表没有但功能相关的成熟项目按同一口径补进 §1.6。查完必须落到 `直接依赖` / `只借用语义` / `不采用` 三列之一，并写具体做法而不是"参考了 X 的思路"这种空话。
  同时定下四条来自本次实际教训的细则：
  1. **必须核实，不许凭印象**，优先读一手材料，优先级为「本仓库 `backend/.venv` 锁定版本的源码 > 项目官方命令参考 / 官方文档 > 官方文档站 > 二手文章」。理由：本次写凭证档案时预设 ntopng 采用引用式档案，实际查下来它是每台各存一份 community 与 v3 九字段、另有 Preferences 默认值预填，预设错了整段设计理由都要重写。同理，PySNMP 的算法常量是直接读锁定版本 `pysnmp.hlapi.v3arch.asyncio` 核对的，不是照文档抄的。
  2. **通用库的枚举不等于设备支持的枚举**，差集要在方案里显式写出并取交集（V7 §7.6.9 即此条实例）。
  3. **查了但结论不确定的不要猜**，写明候选与适用条件，把实测挂到 §十五，实测前不得写成确定值（`AES-192` / `AES-256` 的 OID 族即是此例）。
  4. **查不到也要留痕**，写明"已查过 §1.6 全部项目，没有现成做法，本节为自写"并给出理由，否则"没查"和"查了没有"分不出来。
  许可边界沿用 §1.6：GPL 项目（PacketFence GPL-2.0、ntopng GPL-3.0）与维护模式项目（FreeNAC）只读文档、借语义，不作依赖、不拷源码、不放仓库。结论一律回写 V7 并记 `CHANGELOG.md`，因为参照实现的事实会过期。
  原因：本次加凭证档案时，§1.6 表里新增的 Oxidized / NetBox / ntopng 三行确实直接改变了设计（两条成了依据，一条成了反面教材）。但这套查证动作原本只是临场发挥，没有沉淀成规则；下一次换个人做同样的事，很可能又变成凭印象写。这条规则同时把"查不到"也变成可留痕的动作，避免"没查"被当成"查过"。

- **2026-10-12 10:52:29** **凭证档案的代码落地，交换机登记改为「名称 + IP + 选档案」。** 不新开审计编号。兑现 10:03:19 与 10:09:54 两条的规格。
  1. `models.py` 补 `CredentialProfile` 与 `switches` 的 5 个新列，两个外键带 `ondelete="RESTRICT"`，两条 `CHECK` 与 §7.4 一致。`switch_ports` 顺带补齐 `Index('ix_port_role')` 与 `ondelete='CASCADE'`。**§7.1 的「模型与 DDL 一致」至此成立**，10:03:19 记下的那个缺口关闭。
  2. `services.py` 新增 `create_credential_profile`、`update_credential_profile`、`deactivate_credential_profile`、`resolve_profile`、`rebind_switch_credentials`、`list_credential_profiles`、`credential_profile_public`，以及 `checks.py` 里的 `derive_security_level`、`require_enum`、`require_min_chars` 与四个枚举常量。`create_switch` 的 `community` / `ssh_username` / `ssh_password` 三个参数**删除**，换成 `snmp_profile_id`（必填）与 `ssh_profile_id`（选填）——§7.1 不接受请求体直填，留着旧参数等于留后门。调用点共 7 处（`httpapi.py` 1、`test_dm.py` 6）全部改完。
  3. `httpapi.py` 新增 6 条路由。`ApiError` 增加 `data` 字段，用于停用被引用档案时回带 `switch_id` 清单；错误响应在有 `data` 时附上。
  4. 界面新增「资产 → 凭证档案」页（菜单首位），SNMP / SSH 两个分组；登记表单从 6 项收缩到 5 项，community / SSH 用户 / SSH 口令三个输入框移除。安全级别是**只读文字**不是输入框。auth 下拉只给 `MD5` / `SHA`，priv 下拉五项且 `DES` 标「不推荐」。
  5. **实现中改了两条规格语义并已回写 V7**：一是 `PUT` 的 `revision` 只在**凭证字段**变化时才 +1，只改名称或说明不算；二是判断「变没变」必须比明文不能比密文。后者的原因写进了 §7.6.4——Fernet 每次加密都换随机 IV，同一段口令重加密后密文必然不同，按密文比对会把任何一次保存都判成轮换。
  6. 对账只看 `kind` 对应的那一半列。`ssh_port` 在 DDL 上带 `DEFAULT 22`，达梦会把默认值填进去，SNMP 档案读回来也是 22，拿它判断「这个字段被改过吗」必然误判。
  7. **`PUT` 是部分更新**，HTTP 层只把 body 里真实存在的键交给服务层。原先一律传 `None` 会让服务层读成「把这个字段清空」，一次「只改说明」就能抹掉已有 community。
  8. `parse_optional_json`：停用接口原本强制解析 body，客户端不带 body 直接 POST 会拿到 `400 json`。新增该函数后停用与 resolve 都可不带 body。
  9. **顺手修好 `test_dm.py` 的共享库隔离缺陷**（`test/2026-10-12-env-check/NOTES.md` 记的那一条）。`_wipe()` 补上凭证档案清理，台账改为先按 MAC 再按归属交换机删（交换机被删后 `current_switch_id` 置空，只按 switch_id 删会漏），审计断言从 `select(...).one()` 改为按 `username` 过滤。`backend/tests` 从 **35 项（3 项失败）变成 46 项全通过，连跑三次稳定**。
  10. 空库已重建。`dm8-NetPulse` 上 `DROP ... CASCADE` 清空后重跑 `001_schema.sql` 的 44 条语句，建齐 26 张，档案排在 `switches` 之前。`users` 的 `admin` 默认行写入 1 条。测试数据已清理，库停在只有 `admin` 一个用户的空状态。
  验证结果：`test/2026-10-12-credential-rebuild/` 下三个脚本 + 一个无头 Chrome 检查全部通过——§15.6 的四条建库检查项 4/4；ASGI 直驱接口 31/31（含「审计不含任一明文」「被引用档案停用返 409 带清单」「resolve 幂等」「缺 SNMP 档案 400」）；无头 Chrome 走 DOM 交互 31/31（含「auth 下拉只有两项」「v3 下 community 禁用」「三个输入框已不在 DOM」）。结论已回写 §7.6.3、§7.6.4、§8.7、§15.6、§十八。
  **过程中最值得记的一条**：界面实测曾全部打在一个上一轮会话遗留的旧 uvicorn 进程上——`POST /credential-profiles` 返回 405，排查方向一度指向前端和路由。改完后端若发现行为没变，**先确认监听进程是新起的那个**（看端口持有进程与启动时间）。已写进 §十八。
  仍未做：`003_credentials.sql` 未执行，旧库增量的 `ALTER TABLE ... ADD COLUMN ... REFERENCES` 语法未验证；SNMPv3 真实连通与 `AES-192` / `AES-256` 的 OID 族归属要等 §15.1；环境没有 `httpx`，接口验证用的是自写的最小 ASGI 调用器而非 `starlette.testclient`。

### 探测取数增加标准 BRIDGE-MIB 兜底，并更正第 5 次同款 OID 错误（V7 §4.3 / §4.3.1）

- **08:19:48** **取数从三级改四级：新增标准 BRIDGE-MIB `dot1dTpFdbPort` 作为第③级兜底。** 阶梯：Q-BRIDGE `dot1qTpFdbPort`（记 `snmp`）→ 私有 `hwdbDynFdbPort` 的 2011/56813 **两棵都试**（记 `snmp_l2mam`）→ **标准 `dot1dTpFdbPort`（`1.3.6.1.2.1.17.4.3.1.2`，记 `snmp`）** → CLI（记 `cli`）。**起因是用户问「以后遇到类似设备会自动适配吗」**，当时诚实的答案是**不会**——判据硬编码了两个企业号。**要解决的不是「能不能认出更多厂商」，是「企业号不认识时不该直接退去占 SSH 会话」**：我们没有那台的 MIB 不等于它读不到 FDB，而 §2.2 的 `K_i` 只该在真要回退时才涨。**顺序上② 排在③ 前面不是因为②更标准，而是因为它更富**：私有表的 `hwDynFdbPort` 直接给 ifIndex、索引里还带 VLAN；标准表给的是**桥端口号**，要再经 `dot1dBasePortIfIndex` 映射，且**索引里没有 VLAN**。代码加在 `_probe_async` 与 `_probe_async_fast` 两处，各带预算检查。
- **08:19:48` 为什么它记 `snmp` 而不是新枚举值。** `snmp` 与 `snmp_l2mam` 的区别**不是「用了哪份 MIB」，是「要不要做端口映射」**。私有表直接给 ifIndex、§4.3.4 明写「`snmp_l2mam` 每轮不读映射列」；标准表给桥端口号、必须映射。**标准兜底天然落在 `snmp` 这一侧，所以数据库 CHECK 约束一个字没动。** 反过来说，如果这里新增一个枚举值，`§4.3.4` 那条「`snmp_l2mam` 不读映射列」就会被它破坏——判断新增枚举值的正确姿势是先问「它会不会让某条既有规则的语义反号」。
- **08:19:48` 第③④之间只差一个判断，不要把③ 省掉。** 非华为固件的 ntc-templates 本来也解析不了，④ 对真正的异厂商设备是死路；能走 SNMP 拿到的，就不要开 SSH。
- **08:19:48** **更正（错进生产代码）：`mac_probe.QBRIDGE_FDB` 指错了子树。** 原值 `1.3.6.1.2.1.17.5.1.4.1.2`，而按 `vendor/mibs/huawei/BRIDGE-MIB` 原文 `dot1dStatic OBJECT IDENTIFIER ::= { dot1dBridge 5 }`——**`.17.5` 是 `dot1dStatic`，qBridgeMIB 是 `.17.7`**。**这个 OID 根本不存在**，GETNEXT 一跳就出前缀，**判据第 1 级恒判 0 行、形同虚设**。改为原文真身 `1.3.6.1.2.1.17.7.1.2.2.1.2`。**它没有改变现网任何一台的结论**——用真身复核，抽检 12 台同样 0 行。**修它不是为了立刻改行为，是为了不留一个「标着 `dot1qTpFdbPort`、指着 `dot1dStatic`」的常量**：错常量在没人复核的那天就会变成错结论，这轮正是这么发生的。
- **08:19:48** **更正：V7 §4.3.1 表里另两个 OID 也是错的，且带出两处作废的行数结论。** `dot1dTpFdbPort` 原记 `.4.3.1.1.2`（不存在，`.4.3.1.1` 是 `not-accessible` 的 `dot1dTpFdbAddress`，没有子标识符），真身 `.4.3.1.2`；`dot1dStpPortTable` 原记 `.4.1.1`（那是 `dot1dTpPortEntry`），真身 `.2.15`。**行数结论随之作废**：原「`dot1dTpFdbPort` 全 6 台 0 行」实测**四代四款 112~452 行且走到列尾**；原「`dot1dStpPortTable` 0 行」实测**四台 18~52 行**。**唯一复核后维持的是 Q-BRIDGE 那一条**——抽检 12 台全部响应且确为 0 行，**没有被误伤**。§4.3 原写的「`dot1dTpFdbPort` 不用来采 MAC」、§4.3.2 表里的「`fw_mac` / `fw_port` 不用于采 MAC」两处一并改掉。
- **08:19:48` 根因链条（值得记住，因为还会再发生）。** `test/2026-10-12-device-verify/` 那批脚本**整批用的就是 `.17.5.1.4.1.2`**，由此得出「这两张表在 agent 树里不存在」，再扩散到 `vendor/mibs/README.md`、`sql/dm8/005_mac_source_l2mam.sql`、V7 表格与 AGENTS.md，**最后进了生产代码**。`2026-10-13-measure-plan` 把 Q-BRIDGE 改对了（注释还标了 `Q-BRIDGE-MIB:411`），**却仍用 `.4.3.1.1.2` 去「确认 `dot1dTpFdbPort` 查不到」**，8 台全 0 行把错结论「印证」了一遍——**同一个文件里改对了一个、漏了另一个**，说明当时核的是「这一条对不对」，而不是「这组 OID 都对不对」。这是本仓库**第 5 次**同款错误，**形状完全一致**：拿没核实过的 OID 去测 → 把「探针测不到」写成「设备没有」→ 再拿它去支持一个预设判断。**新增两道防线**：① `test_standard_fdb_oids_derive_from_mib` **从两份 MIB 按 `::= { parent n }` 逐级推导**再跟常量比对（**不抄数字**——抄两份数字必然走散）；② 所有 FDB OID 收进 `checks.py` 一处，代码与文档不再各写一份。
- **08:19:48` §1.6 查证（新增取数路径的前置步骤）。** 查的是 §1.6 表里的 `SNMP::Info` / netdisco-mibs / Netdisco：**`SNMP::Info::Bridge` 本来就用这三张表**，`fw_mac()` = `dot1dTpFdbAddress`、`fw_port()` = `dot1dTpFdbPort`、`bp_index()` = `dot1dBasePortTable`，manpage 的取值写法是 `$bp_id = $fw_port->{$fw_index}; $iid = $bp_index->{$bp_id}`——**「标准表给桥端口号、必须再经 `dot1dBasePortIfIndex` 换 ifIndex」这条语义是它明写的**，不是本方案发明，**列仍取「只借用语义，不拷贝源码」**。同一模块的 `i_vlan()` = `dot1dPvid`、`fw_status()` = `dot1dTpFdbStatus`，**二者都拿不到逐 MAC 的 VLAN**（`dot1dPvid` 是端口默认 VLAN），所以这条路只适合兜底。**OID 号另有 RFC 1493 / RFC 4188 / H3C 与 IBM 的 MIB Companion 四处独立佐证**，不是只有一家说法；HPE 官方文档还有现成的三步操作手册（walk `dot1dTpFdbAddress` → 按值 walk `dot1dTpFdbPort` → 查 `dot1dBasePortIfIndex` → 对 `ifDescr`）。**已查过 §1.6 其余项目**，没有针对「厂商无关取数兜底」的现成做法，本节阶梯为自写。
- **08:19:48` 全网验证。** `sweep_bridge_fdb.py`：在册 77 台，**可读的 59 台全部有行，0 台空列**；抽 6 台走到列尾 201 / 197 / 226 / 112 / 8 / 192 行，**全部 `end`**；Q-BRIDGE 抽检 12 台**全部响应且 0 行**。单测 110 → **112 项**。
- **08:19:48` 那 18 台报超时的：先查了探针，再查设备。** 第一版扫完正要写「18 台读不到标准表」，停了一下——**这 18 台里 17 台是同一型号 S5735S-L24P4S-A2**，而同型号的 `.181` 是通的。用 `_read_identity` 复测 **sysDescr**：**同一个 18 台也全读不到**，说明是**设备当前 SNMP 整体不通**，跟这张表没关系。**若直接采信扫描结果，就会写出「18 台没有标准表」**——又一次把探针的账算到设备头上，只是这次探针是我现写的脚本。**`net`（设备没响应）与 `end`（设备响应了但列空）必须分开记**，两者在「0 行」这个数字上长得一模一样。这 18 台昨天还是通的，属隔夜环境变化，**没有动它们的台账**。
- **08:19:48` 我自己的扫描脚本也栽了一次，已修。** 第一版每台都把整列走完，而 **400 行 = 400 个 GETNEXT 往返**，75 台把 15 分钟超时吃满、**一条结果都没拿到**。改成两段式：**判「有没有行」一次 GETNEXT 就够**（「0 行」被任何一行推翻），行数与完整性只在抽样设备上走到列尾再看，全程约 2 分钟。**测量也要分层：推翻一个「0 行」结论不需要全网行数，只需要一个非零。**
- **08:19:48` 同步改掉三处写着同一句错结论的文件**，否则以后会被当成规则把这次的改动「修」回去：`vendor/mibs/README.md`（「与 `dot1dTpFdbPort` 在 agent 树里不存在」）、`sql/dm8/005_mac_source_l2mam.sql`（加更正注释，**迁移本身不受影响**，新增的 `'snmp_l2mam'` 值与约束重建照样成立）、`AGENTS.md`（「`dot1dTpFdbPort` 不采 MAC」改为四级取数阶梯并点明它是第 5 次同款错误）。V7 回写落在 §4.3（阶梯 + 端口映射）、§4.3.1（更正框 ①~⑧ 与五表对照重写）、§4.3.2 表。
- **08:19:48` 仍未做：** ① 标准表路径拿不到逐 MAC 的 VLAN，**一期周期采集关闭所以暂无受害者**，但真要做采集时它只能是兜底不能当主路径；② 第三个企业号**仍不做自动发现**——这次的改进是「不认识企业号也能读到 FDB」，不是「能自动认出任何厂商」，遇到真不认识的 `is_huawei` 仍返回 False。以上全部**未提交**。

---

## 2026-10-10

### 新增

- **16:42:19** 新增 `NetPulse 轻量级网络准入产品设计与技术方案 V4.md`。
  基于对 V3 的可行性审计，将数据模型从 3 张表补全至 16 张表，补充 4 张 Mermaid 时序图
  （检测链路、阻断链路、解除阻断、OA 联动），新增对外接口鉴权闭环、多厂商适配矩阵、
  SSH 调度器设计、分期路线与 PoC 清单。
  时间取自该文件最后写入时间。
- **16:51:18** 新增 `AGENTS.md`，固化版本规则、9 条不可回退约束与变更日志维护要求。
  时间取自该文件最后写入时间。

### 审计结论（V3 → V4 的修订依据）

以下为审计发现并已在 V4 中修复的问题，编号在文档与本文件中保持稳定：

- **P0-1** 依赖 SNMP Trap 做"实时非法接入"监听不可行（标准 MIB 无此事件、UDP 丢包）→ 改为
  linkUp Trap + MAC 表轮询 + 网段扫描三通道，SLA 修正为分钟级发现。
- **P0-2** 阻断动作可能关闭级联口/上行口导致全网中断 → 新增 `switch_ports.role`
  与三级降级，默认仅告警。
- **P0-3** "DHCP 指纹识别"无数据采集通道 → 降级至三期（需 SPAN 探针），
  一期仅保留 OUI + 主动探测。
- **P0-4** 数据模型仅 3 张表且存在硬伤（MAC 唯一约束与多端口绑定冲突、端口未存 ifIndex、
  MAC 未归一化）→ 补全至 16 张表，绑定关系独立成表，凭证全部加密。
- **P1-1 ~ P1-7** 多厂商 CLI 适配、隔离 VLAN 前置条件、SSH 并发调度、LLDP 拓扑定位、
  达梦 DM8 适配、对接口鉴权幂等越权、凭证与 162 端口部署细节。

### 已知问题

- 四个 P0 缺陷均只在**文档层面**完成修订，尚未经真机验证。
  验证前提见 V4 §十四「开工前 PoC 清单」。
- V5 的 SLA 分档与并发度表依赖实测基准 `T = 4s`，该值尚未实测（见 V5 §十八）。
- V5 的全部修订同样**未经真机验证**，V5 §十五 已把 PoC 第 1 项改为"多厂商 MAC 表输出解析"，
  优先级高于 CLI 下发——检测链路的地基比阻断地基更容易塌。

---

## 审计编号索引

为避免语义混淆，三轮审计使用不同命名空间，**编号一经分配不再变更或复用**：

| 命名空间 | 出处 | 覆盖范围 | 状态 |
|---|---|---|---|
| `P0-1 ~ P0-4`、`P1-1 ~ P1-7` | V3 审计 | V3 文档缺陷 | 已在 V4 闭合 |
| `V4-P0-1 ~ V4-P0-5`、`V4-P1-1 ~ V4-P1-14`、`V4-P2-18 ~ V4-P2-24` | V4 审计 | V4 文档缺陷 | 已在 V5 闭合 |
| `V5-P0-1 ~ V5-P0-4`、`V5-P1-1 ~ V5-P1-7`、`V5-P2-1 ~ V5-P2-5` | V5 审计 | V5 文档缺陷 | 已在 V6 闭合 |
| `V6-P0-1 ~ V6-P0-4`、`V6-P1-1 ~ V6-P1-12`、`V6-P2-1 ~ V6-P2-6` | V6 初稿审计与复审 | V6 文档缺陷 | 已落入 V6 §1.4、§1.5 与正文 |

> V4 审计的 P2 编号从 18 起编号，是为避开 V3 审计已占用的 1–17 号段。
