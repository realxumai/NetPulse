# §30.13 验收留档：能力页「在此下发」报 `target_address`

日期：2026-11-09。全程只读，未连真机、未写生产库、未下发任何配置。

## 用户现场

在能力自检页对 `.26`（`192.127.241.26`）点「缺项 → 抽屉 → 在此下发 → 走查」，
出现红色提示，内容只有一个英文词 `target_address`。

## 实测事实（线上 14:58:04 起的 API 进程）

| 项 | 值 |
| --- | --- |
| `/api/v1/switch-capabilities` 的 `receive_address` | `null` |
| `/etc/netpulse.env` 的 `TRAP_RECEIVE_ADDRESS` | **不存在**（只有 `CONFIG_PUSH_ENABLED=1`） |
| `.26` 的 `firmware` | `V200R010C00SPC600` |
| `.26` 的 `trap_send.detail.missing` | `["IFNET 开关"]` |
| `.26` 的 `detail.push.order` | `["snmp-link-trap"]`（`requires_risk_confirmation=true`） |
| `.26` 的 `detail.target_hosts` | `["192.127.32.11"]` |

错误码链路：`config_pack.validate_target("")` → `ValueError("target_address")`
→ `config_push._normalize_inputs` → `ApiError(400, "target_address")`
→ 前端 `api()` → `explain()` → `messages[code] || code` → 红条印字段名。

## 三层根因

1. 缺 `TRAP_RECEIVE_ADDRESS`，`capGotoTrapPush()` 的「预填」是空串。
2. 地址输入框 `v-if="trapPushPack === 'trap-target'"`，`.26` 预选的
   `snmp-link-trap` 界面上根本没有地址框。
3. `_normalize_inputs()` 对**所有包**无条件 `validate_target()`；而 link-trap
   的命令里不写 target-host。

## 修复

- `backend/netpulse/config_pack.py`：两个包声明 `needs_target_address`
  （trap-target=True / snmp-link-trap=False）；新增 `validate_user()`。
- `backend/netpulse/config_push.py`：`_normalize_inputs(..., pack=pack)` 按包
  决定地址是否必填。不需要地址的包只校验 securityname；**传入的非空地址仍
  必须合法 IPv4**（票据指纹与审计会记）；未声明属性的包按最严处理。
- `frontend/static/app.js`：`messages` 补 6 个裸码的人话文案；`trap-target`
  提交前本地校验 IPv4，先给中文提示不再撞 400。
- `frontend/static/index.html`：env 未配置且地址为空时给出明确警示；抽屉
  文案改成如实描述（不再说「地址预填为 NetPulse 接收地址」）。

**不做**：不拿设备现有 `target_hosts[0]` 兜底预填（会把「设备现配去向」冒充
「系统认可地址」，在 trap-target 的 `target_present` 里直接变 noop 掩盖错配）；
不放松 trap-target 的地址必填；不改 dry-run→apply 闸门。

## 验收

- `backend/.venv/bin/python -m unittest tests.test_config_pack_link_trap
  tests.test_ui_templates`：32 条 OK（新增 6+3 条）。
- `test/2026-11-09-trap-push-address/render.mjs`：jsdom + 仓库自带
  Vue/Element Plus 真挂载，三个独立场景 **37 条全过**：
  - ① `.26` + link-trap + 空地址 → 真的发起 dry-run 请求，`target_address === ""`，
    进入 preview，0 报错红条；
  - ② trap-target + 空地址 → **不发请求**，红条给出中文「接收端地址没填或不是
    合法 IPv4…」，不再露英文标签；
  - ③ 模拟线上旧 API 回 400 `target_address` → 红条点明「旧版 API 仍在强制
    校验，请重启 netpulse-api」，**不叫用户去填界面上不存在的地址框**。
  - 0 渲染期异常。脚本里 `dom.window.close()` + `process.exit()` 是必需的：
    app.js 的自动刷新 `setInterval` 会让 jsdom 进程一直不退出。
- 全量 `scripts/run-regression.sh be`：**1436 OK / 0 FAIL**（14 条按惯例 skip）。

## 线上状态（2026-11-09 15:3x）

- 前端静态文件读磁盘即时生效，已 curl 确认新警示与人话文案可取。
- `systemctl restart netpulse-api` **连试两次 `Connection timed out`**，进程仍是
  `ExecMainStartTimestamp=14:58:04`，后端还是旧代码。判别式：
  `snmp-link-trap` + 空地址 + 非法 securityname → 返回 `target_address`
  （新代码应返回 `security_name`）。未带会话的 dry-run 仍 401。
- 所以**重启前** `.26` 走查仍会失败，但红条会说「请重启 netpulse-api」而不是
  英文标签或误导性的「请填地址」。重启后走查才真正放行。
- 判别式请求都在 `_normalize_inputs()` 阶段被拒，**未连设备、未写票据**。

## 留给运维

`/etc/netpulse.env` 补 `TRAP_RECEIVE_ADDRESS=<本机 NAC 接收 trap 的 IPv4>` 并
重启 `netpulse-api`。该项同时是 trap「具备」判据里 target-host 指向的权威值，
缺配置时整机判据走「配了即具备（指向未核）」的降级分支。本沙箱 `/etc` 不可写，
未代改。
