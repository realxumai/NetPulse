# 2026-10-30 进度评估（NOTES）

## 目的

对 `test/2026-10-28-progress-review/` 之后的三天（10-28 ～ 10-30）做一次对账：哪些落地了、
完成度怎么变、剩下的活各自卡在谁手里。**不是规格，也不是承诺。**

## 方法（全程只读）

- 读 V7 全部章节标题 + 「未落地/待实测/暂不/后续」类表述；
- 读代码：`backend/netpulse/httpapi.py` 路由、`frontend/static/index.html` 页面、各模块调用点；
- 只读 SQL（`netpulse.db.make_engine`，纯 SELECT）：业务表计数、`switch_status` 分布、最近 `task_runs`；
- 运维面：`systemctl is-active/show`、`journalctl -p warning`、`/etc/netpulse.env`、`backend/.runtime/collect_replicas.json`。

**没有做的事**（都是有意为之）：

- **没跑后端单测**：周期采集正在跑（`P=150`），跑单测等于在同一库批量写，§4.3.8 记过会把单轮从 7.2 秒拖到 435.9 秒。
  所以文档里的 824 条是 `grep -c 'def test_'` 的静态统计，**不是「全绿」**。
- **没连任何设备**，没下发任何命令，`ENFORCE_MODE` 全程 `off`。
- **没写业务库**（没有一次 INSERT/UPDATE/DELETE）。

## 结论落点

- 评估正文：`NetPulse 开发进度评估 2026-10-30.md`（同目录）。
- 已记 `CHANGELOG.md`（2026-10-30 15:3x 条）。
- **没有回写 V7**：本轮没有任何新事实推翻规格里的判断，只是把已完成项与缺口重新对齐。

## 两个需要后来人注意的坑

1. **「人工确认」没有库内字段**。本轮用 `audit_logs.action='port.role'` 的不同 `target_id`（`switch_id:ifindex`）
   当作「被人工改过角色的口」，得 592；与 10-28 评估里的「166 / 2040」不是同一口径，不可直接比。
2. **`switch_ports` 的 `link_type` 有 936 个 NULL**。绝大多数是 VRP 的默认 access 口（配置里不打印
   `port link-type access`），不要把它读成「数据缺失」。

## 清理

本目录可随时删除：判据以 V7 与 `CHANGELOG.md` 为准。评估里的完成度百分比是判断，**不要当基线引用**。
