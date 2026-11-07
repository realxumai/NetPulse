# B4：`.27` 上 trap-target 下发的首次实跑（2026-11-07 09:40–09:58）

设备：`id=3172` / `192.127.241.27` / sysname `test` / `V200R024C00SPC500` /
`local-engineid=8000DDED033CC786DE2240`。全程只对这一台，动设备前先比 sysname。

本文是**执行记录**，判据以 V7 §21.6 / §21.6.4 / §21.6.5 为准。范围：B3 的部署自检 +
P1（队列/开关/token）+ B4 的读写全链路；**不含**批量（76 台 engineID 回填）与前端入口。

---

## 1. 部署侧（P1）先落地，否则 apply 根本走不动

| 项 | 结果 | 判据 |
|---|---|---|
| `netpulse-ops-worker` | `active` / `enabled`，09:40:01 起，`NRestarts=0` | banner `[queues] .> ops` 只有一条，无别的队列 |
| `CONFIG_PUSH_ENABLED=1` | 已写 `/etc/netpulse.env`，API 09:40:13 重启 | 无 Token 打端点从 `409` 变 `401 bearer` |
| Token（带 scope） | `client_id=2575`，scopes `device:read,ops:trap-target`，7 天 | dry-run 能进业务分支 |
| Token（无 scope） | 同 client，scopes 只有 `device:read` | 打同一端点 **`403 scope`** |

**明文 token 不落仓库**：写在 `backend/.runtime/ops-check-tokens.txt`（0600，
`.gitignore` 已忽略 `backend/.runtime/`）。调用器 `ops_call.py` 现读现签，脚本里没有密钥。

> ⚠ 这两个 Token 是**临时验证用**，7 天后自然过期。现场上线要按 §8.1 由管理界面签发，
> 不要沿用 `ops-check` 这个 client。

---

## 2. 为什么要 `ops_call.py`，而不是 curl

三个外部端点都要求 `Bearer` + `X-Timestamp` / `X-Nonce` / `X-Signature`，签名覆盖
`方法\n路径\n时间戳\nnonce\n` + **原始 body**（`netpulse/sign.py`）。curl 只能测到
`401 bearer`，测不到 scope 与票据状态机——那两条恰好是本节要验的东西。

`hmac_secret` 从 `api_tokens` 行的密文用 `APP_MASTER_KEY` 解出来，与 API 进程同一套
（`netpulse.crypto.decrypt`），所以签出来的请求与真实调用方同构。

---

## 3. 六步实跑

### 3.1 dry-run：设备已有完全相同的一行 → `noop`

票据 `B4-2026-11-07-01`，`192.127.32.11` / `u1`：

```
state=noop  reason=target_present
detail: group=nms01, view=HWview, engine_id=8000DDED033CC786DE2240, target_present=true
summary: planned=0 noop=1 refused=0
```

这是**正确**行为，不是缺陷：设备上那条 `trap` 行（`192.127.32.11` / `u1` / v3 / Privacy /
162）与包要下发的一字不差。留痕：`api_idempotency` 一行 `planned/200`、`audit_logs`
一条 `trap_target_dry_run`、`task_runs` **零行**（dry-run 不入队）。

### 3.2 三条负向判据（都在真端点打的，不是单测）

| 情形 | 期望 | 实测 |
|---|---|---|
| 全 `noop` 的票据去 apply | `409 nothing_to_apply` | ✅ 一致 |
| 缺 `confirm: true` | `400 confirm` | ✅ 一致 |
| `dry_run_digest` 与票据指纹不符 | `409 fingerprint` | ✅ 一致 |

### 3.3 换诱饵地址：`planned` → `applied`

因为 3.1 是全 noop，apply 会被闸门挡住。**没有去删基线那行**（那会让设备中途处于
「无 target-host」状态，失败就没人兜），而是加一条**诱饵** `192.127.32.99`
（同一 `u1`、v3、Privacy），测完撤销——写路径全覆盖，基线全程未动。

票据 `B4-2026-11-07-02`：

```text
dry-run: state=planned, 命令 = snmp-agent target-host trap address udp-domain 192.127.32.99 params securityname u1 v3 privacy
apply  : 202 accepted → ops worker 01:53:18 收到 → 01:53:44 succeeded（26.46 s）
task_runs: trap_target_apply / applied / 01:53:19→01:53:44
item: state=applied, startup_saved=false, duration_sec=24.81,
      before_sha=2640e3ed…5e80d, after_sha=c1dbb505…21a4d
```

设备读回：`Target-host NO. 2` 出现，字段与命令一致；`NO. 1`（基线 `.11`）未变。
**`startup_saved=false` 是硬要求**（§21.6：默认不保存启动配置），已验。

### 3.4 幂等重放：不重复写设备

同一票据再 apply 一次 → `202` + 原样回放 `applied` 结果；`task_runs` 仍是 **1 行**；
设备侧 `Target-host NO.` 计数仍是 **1**（诱饵已撤后）。**重放没有触发第二次入队**。

### 3.5 撤销：running config 哈希精确回到 `before_sha`

`undo_decoy.py` 用**产品自己的模板**（`config_pack.TRAP_TARGET.undo_commands`）生成命令，
走 `send_config_line`（进 system-view），不手抄命令——否则测的是「我记的那行」而不是
「产品会发的那行」。

```text
$ undo snmp-agent target-host trap address udp-domain 192.127.32.99 params securityname u1
判据 1 诱饵消失: True      判据 2 基线 .11 仍在: True
判据 3 sha: after=2640e3ed…5e80d == apply 的 before_sha  ✅
```

第 3 条比前两条硬：前两条只覆盖 `target-host` 段，看不出别处被顺手动过。

---

## 4. 自激环：这轮**没有**观测到，但原因是顺序正确

`self_loop_dropped=0`。**不是防护没接线**，而是判据顺序决定的：

`trap_throttle.decide()` 的顺序是 `classify_trap`（白名单）→ `self_loop` → 上联口 →
近期采集 → 去抖 → 队列。VTY 登录/登出类通知**不在白名单**，在第一步就被记成
`ignored_type`，**根本到不了自激判据**。这与 V7 §21.6 第 0 条「先过滤、再抑制，
顺序不能反」一致。

本次计数自洽：`packets_seen=20 = ignored_type 16 + accepted 3 + suppressed_debounce 1`。
16 条正是本轮反复 SSH 登录 `.27` 产生的（8 次登录 × 登录/登出各一条）。

**所以自激环判据本身仍未实测**，它要求「白名单内事件（`linkUp`/`linkDown`）正好落在
该设备的 per-host 锁窗口里」。做到它要么现场拔插一次，要么等一次真实的端口翻转撞上
采集/下发窗口。**不要用这轮的 0 去写「自激防护已验证」**。

---

## 5. 本轮顺带确认的事实

- `snmp-agent trap enable`（**全局**）仍开着（11-06 为拿链路事件开的）。它的代价
  §21.6 已记：ARP / STP / 登录等 feature 也会发到接收端（16 条 `ignored_type` 就是它）。
  本轮按计划**没有动它**。
- `notify-view HWview` 在 `snmp-agent group v3 nms01` 上，dry-run 的 `detail` 也读到了
  `view=HWview`——前置判据读的是设备原文，不是库里缓存。
- 设备基线（本文开工前）：`Type: trap`、一条 `target-host`（`192.127.32.11`/`u1`/162）、
  `notify-view` 在、`snmp-agent trap enable` 在。收工时与开工时**逐字节一致**（判据 3 的哈希）。

---

## 6. 下一步（按优先级）

1. **76 台 engineID 回填**：全库仍只有 1/77。不补，批量下发逐台 `missing_engine_id`，
   且 listener 只注册得上 1 台（启动日志 `跳过 {'missing_engine_id':76}`）。现有 PoC
   在 `test/2026-11-06-trap-arms/backfill_engine_id.py`，只覆盖一台。
2. **前端下发入口**（P3）：台账多选 → 预览（`planned`/`noop`/`refused` + 指路文案）→
   确认 → 逐台结果 + 撤销。四个状态词分开展示，缺字段整块不画。
3. **自激环实测**：等一次「白名单内事件 + 锁窗口」重叠，或现场配合拔插。
4. **第二个指令包** `snmp-group-notify-view`（77/77 缺，`refused` 是主路径）。
5. **批量限速**：批内持锁时长 ≤ 一个 `P`。

---

## 7. 本文用到的脚本

| 脚本 | 作用 | 是否写设备 |
|---|---|---|
| `ops_call.py` | 带 HMAC 的外部端点调用器（`which=full|noscope`） | 否（dry-run）/ 是（apply） |
| `ui_smoke.py` | 人机界面三条端点的端到端冒烟（会话鉴权） | **否**（只 dry-run；非 `noop` 跳过 apply） |
| `undo_decoy.py` | 用产品模板撤销诱饵 + 三条判据读回 | **是**（仅撤销诱饵） |
| `../2026-11-06-trap-arms/state_snapshot.py` | 只读状态快照（engineID/target-host/notify-view/计数） | 否 |

快照留档：`../2026-11-06-trap-arms/snapshot-20261107-015116.json`（apply 前）、
`snapshot-20261107-015441.json`（apply 后）。

---

## 8. P3：人机界面下发入口（2026-11-07 10:2x）

外部端点要 HMAC + scope，前端拿不到 `hmac_secret`（也不该拿）。所以并行开一套**会话鉴权**的
入口，服务层完全复用：`POST /api/v1/ops/trap-target:dry-run`、`:apply`、
`GET /api/v1/ops/trap-target/tickets/{ticket_id}`。

**票据的 `client_id` 是固定的内部 client `ui-console`**（`api_idempotency.client_id` 是
NOT NULL 外键），但 `username` 逐条进 `audit_logs`——所以「谁点的」查得到。**台数上限不在这层
另立**：直接用 `config_push.MAX_SWITCHES_PER_TICKET`（本期 = 1，拍板 5），超了返回
`400 too_many_switches` + `limit` + `next`。

### 端到端验收（`ui_smoke.py`）

```
401（无 Bearer）                       ← 端点注册上了
dry-run → noop / target_present        ← 设备已有同一行，一条命令都没发
apply   → 409 nothing_to_apply         ← 全 noop 不许入队
GET     → op_state=planned, items 可读
GET（不存在）→ 404 ticket
2 台     → 400 + limit=1 + next 文案
```

### 一次真机事故（重要教训）

脚本第一版对 `planned` 的票也调了 apply。用诱饵地址 `192.127.32.99` 跑时这台判 `planned`，
于是 `ops` worker **真的给设备写了一条 target-host**（23.59 秒后 `applied`，
`startup_saved=false`），只能再用 `undo_decoy.py` 撤掉。

撤销后 running config 哈希精确回到 `2640e3ed…`（与 B4 apply 前的基线同一值）。
**这条链路本身也顺带把「会话 → dry-run → apply → worker → applied → undo」整条走通了**，
但那是意外，不是设计。

⇒ **冒烟脚本不许有「顺手写一下设备」的分支**。现在 `ui_smoke.py` 遇到非 `noop` 一律跳过
apply 并打印原因；要测写路径就用专门的脚本，并且先想好怎么撤。

### 前端两个判据（因为浏览器在这台机器上起不来）

容器里的 `google-chrome` 与 playwright 的 `headless_shell` **一律 SIGTRAP**
（`--no-sandbox`、`--single-process`、`--disable-dev-shm-usage` 都试过），所以前端没有截图验收。

`Vue.compile()` 在 node 环境里对本模板抛 `Cannot read properties of undefined (reading '0')`，
**但改动前的 HEAD 版本同样抛** ⇒ 是假阳性，不能当判据。实际用的是两条：

1. **严格标签配平**：抹掉 `<!-- -->` 后逐标签入栈，栈空、无「多余闭合」、无「与栈顶不匹配」
   （改后 0 错误）；
2. **绑定必须都在 `setup()` 返回值里**：把新增块里出现的标识符与 `return {` 区间比对，
   `trapPush*` / `openTrapPush` / `closeTrapPush` / `copyText` 全部命中。
   Vue 对未返回的绑定只在运行时告警，界面表现为空白——这是这个仓库最容易静默失效的一类。

### 界面行为（写下来是为了将来改它的人知道哪些是故意的）

- **多选时按钮置灰**并说明「本期一次只对 1 台」，不是点了才报 400。
- **没有「直接下发」入口**：必须先走查（§21.2 规则 1）。
- **预览里只有 `planned` 带命令**（后端就是如此），`refused` 带命令会诱导人直接复制执行。
- **结果页三件事分三处**：`state` / `startup_saved` / 「有没有包来」。第三件永远只是一个指路，
  **不在这一页给任何「通了」的结论**——`.27` 那次配置全对但一个包都没发，本轮实测同样如此。
- **轮询超时不画成失败**：票可能仍是 `applying`，红色失败会诱人再点一次 apply（会 `409`）。
- **撤销只展示命令**，不自动下发——本节没有 undo 端点。界面上写清「需人工执行 + 用
  `display snmp-agent target-host` 核对」。
