# P1 白名单授权 VLAN 与准入摘要——零设备验证（2026-11-20）

## 目的

P1 与 P5 的全部改动都必须有「不碰交换机也能验」的那一半先过。本轮只走
API / 界面 / 进程内函数，**不连任何设备、不改 `ENFORCE_MODE`、不留测试数据**。

- 时间：2026-11-20 00:05–00:12（UTC），本机 `127.0.0.1:8080`
- 会话：用 `auth.issue_session("admin", master, now)` 本地签发 1 小时 token，
  只为测试注入，未改密码、未新建账号
- 数据：白名单临时条目 `02:00:00:00:00:a1`（id=4608）、临时通道 id=119

## P1 白名单授权 VLAN

| 检查 | 结果 |
|---|---|
| `GET /api/v1/whitelists` | 返回 `authorized_vlan / vlan_source / vlan_initialized_at / vlan_observed_at / current_vlan / current_vlan_known / current_vlan_stale` |
| `POST /api/v1/whitelists` | MAC 归一化为小写冒号；`authorized_vlan=321` → `vlan_source=manual`、`vlan_initialized_at` 有值、`vlan_observed_at=null` |
| `PATCH authorized_vlan=3500` | 200；`vlan_initialized_at` 刷新 |
| `PATCH` 非法值 | `0` / `4095` / `"321"`（字符串）/ `true` 全部 `400 authorized_vlan` |
| `PATCH` 不可变字段 | `status` / `bind_type` 均 `400` |
| `PATCH authorized_vlan=null` | 200，清空授权 |
| `GET /whitelists/vlan-init/preview` | `total=912 / writes=685`，分类计数与 P1 条目一致；只读 |
| 白名单页 | 列「当前位置 VLAN」「授权 VLAN」（`321（证据超龄）` 正常显示）、按钮「授权 VLAN 预演」 |
| 编辑弹层 | 有「授权 VLAN」输入（占位「留空表示未授权」），并写明「只在隔离恢复时作为目标」 |

## 准入摘要通道

先验「不该通」的两条：

- `kinds=["bogus"]` / `kinds=[]` → `400 kinds`（列出允许值）
- `url=http://127.0.0.1:18099/hook` → `400 url_target`（SSRF 默认拒绝回环/私网）

再验「该通」的链路（临时在 `/etc/netpulse.env` 加 `NETPULSE_WEBHOOK_ALLOW_CIDRS=127.0.0.1/32`，
结束后已删除并重启 api）：

| 检查 | 结果 |
|---|---|
| 建通道 `kinds=["admission"]` | 200，`has_secret=true`，`url_host` 只到 `http://127.0.0.1:18099` |
| `POST /{id}/test` | `ok=true, status=200, attempts=1, elapsed_ms=6` |
| 接收端 | 收到 `X-Test` 自定义头与 `X-Netpulse-Signature`；HMAC-SHA256 重算**逐字节一致** |
| 试发载荷 | `kind=netpulse.test / sample=true / version=1`（试发只验通道，不是摘要） |
| `GET /alert-channels` | 无 `url` 键、无 path、无 secret；只有 `url_host` 与 `has_secret` |
| `PUT {"url":...}` | `400 immutable_field`（换 URL 必须新建重走审计） |
| `PUT {"enabled":false}` | 200 |
| kinds 路由 | `_channels_for(session,"admission")=[119]`、`"device_status"=[]` |
| 摘要载荷 | `build_admission_payload` → `kind=netpulse.admission.digest / window_sec=600 / events=2 / summary` |

## 清理（已核对）

- 通道 119、白名单 4608 **直接按 id 删除**（不是停用），白名单绑定数 0；库回到
  `alert_channels=0`、`whitelist=912`
- `/etc/netpulse.env` 从备份还原，`NETPULSE_WEBHOOK_ALLOW_CIDRS` 计数 0；`netpulse-api`
  已重启且 `active`，无 Traceback
- 本地接收端已停止；`/tmp` 下测试脚本、回包、env 备份已删
- **审计表保留了本轮 create/update/test 行**：审计是追加证据，不为了「看起来干净」删它；
  其中会出现测试 MAC 与 `准入摘要验证-临时` 字样

## 未覆盖（边界）

- **没有在真实库上跑 `run_admission`**：那会插入假的 `detection_events` / `task_runs`，
  宁可只验构建器 + 通道投递。真正的「事件 → 摘要 → 投递」由单测覆盖，端到端要等
  有隔离/未授权事件时再观察。
- 本轮**未触任何交换机**；`ENFORCE_MODE` 仍 `off`，`TRAP_TRIGGERED_PROBE` 仍 `0`。

## 是否回写

无新设计结论，不回写 V7；本文件是验证留档，按 `test/` 约定可清理。
