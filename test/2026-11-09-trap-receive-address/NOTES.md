# §30.14 trap 接收地址网页设置 — 验收留档（2026-11-09）

## 目的

用户两条诉求：① 确认 15:46 重启的 `netpulse-api` 已生效；② 把接收地址补上，
且「最好能做成在网页中设置」。本发验证：地址改成网页可设后，产品判据、能力页、
下发预填三者同源；确认 `/etc` 不可写这一约束被绕开而不是被绕过。

**现场地址按纪律不落留档**：脚本 `live_apply.py` 的地址由命令行传入，
本文件与 V7 用「用户指定的 NAC 接收 IPv4」占位。

## 环境与权限事实

| 项 | 值 |
|---|---|
| `/etc/netpulse.env` | `root:root 0644`，会话 `uid=1000(xumai)`、`CapEff=0` ⇒ **写不了** |
| `/etc/netpulse.env` 里 `TRAP_RECEIVE_ADDRESS` | 本次检查仍不存在 |
| 写入前设置端点 | `{"address":null,"source":"unset",...}` |
| 服务重启 | 第一次 D-Bus `Method call timed out`，第二次成功；`ExecMainStartTimestamp=16:26:05`、PID 2251320 |
| 设置文件 | `backend/.runtime/app_settings.json`（`xumai:xumai 0664`，服务账号可写） |

## 结论

1. **§30.13 已生效**（用户第 1 点）。线上判别式：`POST /api/v1/ops/trap-target:dry-run`
   带 `snmp-link-trap` + 空 `target_address` + 非法 `security_name` +
   `risk_confirmed:true`，返回 `400 {"message":"security_name"}`。旧进程会在
   `_normalize_inputs` 强校验地址处回 `target_address`；两步都在连设备 / 写库之前，
   这个探针不会碰真机。
2. **地址已生效，且不用改 `/etc`**。真实 HTTP
   `POST /api/v1/settings/trap-receive-address` `{address, confirm:true}` → 200
   `source=web`；`GET` 重读一致；`/api/v1/switch-capabilities` 返回 77 行且
   `receive_address` 同步、`receive_address_source=web`、`warning=null`。
   POST 200 同时证明 `audit_logs` 那行已 commit（审计失败时端点会 500）。
3. **网页设置 > env**。env 里没有该键，所以 `env_conflict=false`；若以后补了
   env，页面会显示两个值并写明「生效的是网页设置」。

## 验收清单

| 通道 | 结果 |
|---|---|
| `backend/tests/test_app_settings.py` | 18 条 OK（优先级 / 清除 / 四种 warning / 原子写 / 端点 / 判据同源） |
| `test_ui_templates.py` 新增 | 3 条 OK（设置卡接线 / 错误码中文 / 旧 API 降级） |
| 全量 `scripts/run-regression.sh be` | **1457 OK / 0 FAIL（14 条惯例 skip）** |
| `render.mjs`（jsdom 真 Vue/Element Plus 挂载） | 6 场景 35 条全过：未配置 / 保存 / 非法 / env 冲突 / 清除 / 旧 API |
| `backend_e2e.py`（`main.build()` + 真达梦只读 + ASGI） | 20 条全过 |
| `live_apply.py`（线上 8080 真 HTTP） | 6 条全过 |

`backend_e2e.py` 把设置文件指向临时目录、`services._audit` 换成空操作，
**不改线上设置、不在审计表留幻影行**；只有 `live_apply.py` 那一次写是真的。

## 未做 / 边界

- 未连任何交换机、未下发任何配置、未改 `/etc/netpulse.env`、未提交 git。
- 多实例部署下设置文件不共享，需要另定共享存储（当前单 API 实例）。
- 若运维仍要在 env 里留一份（部署包一致性），命令见 V7 §30.14；两边值不同时
  网页设置优先，改 env 不会覆盖它。

## 回写

- **已回写 V7 §30.14**（设计定案、端点契约、环境兜底命令、边界与回归钉子）。
- **已回写 `CHANGELOG.md`**（2026-11-09 16:29:11 条）。
- 前端 / 后端 / 测试改动见仓库 diff；`test/` 本目录不构成产品结论。
