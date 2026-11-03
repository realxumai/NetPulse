# 2026-11-02 设备状态页「告警提示框」（NOTES）

## 目的

给「静默失效」找一个出口。触发事实：2026-10-30 21:51 → 11-02 08:39 一次 fd 泄漏让
**1405 轮 77 台全部采集失败、静默约 58.8 小时**，而界面上当时**只有一条「采集已停摆」横幅**，
它分不清「beat 没投轮」与「轮子在跑但一台都没采到」——后者库里有原因原文，没人去翻就看不见。

人工拍板：**出口做在设备状态页上（一个告警提示框），本阶段不接外部 webhook。**

## 做了什么

| 文件 | 改动 |
|---|---|
| `backend/netpulse/status_service.py` | 新增 `_last_round()` / `_open_block_records()`，`summary` 加 `last_round` / `open_block_records` 两个字段 |
| `frontend/static/app.js` | 新增 `statusAlerts()`（四条判据按严重度排），并在 setup 返回值里导出 |
| `frontend/static/index.html` | 原来那条独立的停摆 `el-alert` 并进 `.st-alerts` 提示框（**停摆文案原样保留**） |
| `frontend/static/app.css` | `.st-alerts` 两行样式 |

## 设备/账号形态

- 全网 77 台在册，验证时 76 在线 / 1 不可达（`2612`：`icmp_failed: exit=1; snmp_get_failed: sysUpTime.0 无响应`）；
- `ENFORCE_MODE=off`、`SNMP_COLLECT_ENABLED=1`、`P=150`、`W=19`；
- 浏览器验证用临时账号 `alert-box-verify`（`users.id=750`），**用后已置 `is_active=0`、`sessionStorage` 已清**。

## 结论与判据（已回写 V7 §26.8.1）

1. 「最近一轮一台都没采到」必须是**第一条**，且带 `task_runs.message.failed[0].detail` 原文；
2. 与停摆同时成立时**合并成一条**，同一条判据不画两遍；停摆那条的 D16 文案（「不是这批设备同时掉线」）原样保留；
3. **计数全部服务端算**，前端不做计数（D15）；
4. `last_round` 缺失（新前端 + 旧后端）要显式报「后端版本过旧」，不许静默当没有故障（D11 / D17 同族）；
5. **没有 `counts` 的轮次不算「0 台成功」**（`round_busy` / 开关关闭 → `None`），否则就是一次假告警；
6. 停摆时**不列逐台异常计数**（那时每行都被降成「采样过期」）。

## 是否已回写 V7

**已回写**：V7 §26.8.1（新增小节，含与 §27 的分工与「只算部分兑现」的代价）；`CHANGELOG.md` 两条
（`09:36:23` 本项、`08:51:52` fd 修复）。AGENTS 的 systemd 条已在 `08:51:52` 那轮补过 fd 上限。

## 两个坑（后来人必读）

1. **`/api/v1/status/switches` 的返回是 `{"code":0,"data":{...}}` 包了一层的**，
   冒烟脚本直接取 `data["summary"]` 会 `KeyError`。写脚本前先读 `httpapi.py` 的 return。
2. **浏览器里拿 Vue 实例**：`app._instance` 是 `null`，要用
   `document.querySelector('#app').__vue_app__._container._vnode.component.setupState`；
   `Object.keys(proxy)` 只给 `['_']`，别据此以为拿不到状态。

## 验证怎么重跑

```bash
node test/2026-11-02-alert-box/test_alert_box.js                 # 12 条判据
cd backend && PYTHONPATH=$PWD .venv/bin/python \
  ../test/2026-11-02-alert-box/verify_alert_box_api.py           # 真发一次请求，跑完自动停用临时账号
```

**没跑后端全量单测**（周期采集在跑，§4.3.8）。本目录属临时产物，结论已在 V7 与 CHANGELOG，随时可清理。
