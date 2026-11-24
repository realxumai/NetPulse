# 列表页统一形态 + 服务端分页验证（2026-11-23）

## 目的

用户要求：把所有列表页对齐交换机台账页——上方查询条件与功能按钮、表头点击正/反排序、
分页（默认 20 行、最大可选 500 行）、操作按钮固定在列表最右侧。

本目录沉淀两件事：

1. **端点验证脚本** `verify_endpoints.py`：sqlite 内存库 + 离线会话令牌，**真走 ASGI 栈**
   调 6 个改动的端点，断言响应形状与排序白名单。退出码 0 = 全过。
2. **真机实测结论**（本机 77 台在册、`detection_events` 847 万行）的留档。

## 跑法

```bash
backend/.venv/bin/python test/2026-11-23-list-paging/verify_endpoints.py
```

## 结论（均已回写 V7 §8.7 / §8.8 / §26.3 与 CHANGELOG）

| 项 | 改动前 | 改动后 | 实测 |
|---|---|---|---|
| `/api/v1/devices` | 裸数组，写死 `limit=200` 截断 | `{items,total}` + limit/offset/sort(白名单)/query/status/switch_id | total 999→1000（采集在跑） |
| `/api/v1/events` | 裸数组，写死 `limit=200` 截断 | `{items,total}` + 同上 + `event_type`/`severity`/`since`/`until` | 24h 窗口 total 119,668 |
| `/api/v1/audit-logs` | `limit` 钳 200（`services` 与 `httpapi` 两层） | 两层同改到 500 + 排序白名单 | `limit=500` 真回 500 条，total 3,130 |
| `/api/v1/block-records` | 裸数组，靠「撞 200 猜截断」 | `{items,total}` + 排序白名单 | total 13（全部已释放，`released=false` 为 0，符合库况） |
| `/api/v1/config-backups` | 默认 50、界面不传参、无任何提示 | `{items,total}` + 分页/排序 | 选一台回 3 份，total 3 |
| `/api/v1/trap/events` | 已有分页，排序写死 | 排序白名单参数 | `sort=source_ip&order=ascending` 生效 |
| 非法 `sort` | — | 一律 `400 sort` | devices / trap 两处实测 |

**性能结论（重要）**：`detection_events` 现场 **847 万行且无保留期**，全表 `COUNT` 实测
**9.7~10.2 秒**；改用「直接对基础表计数、不走子查询物化」**并没有变快**（两种写法都测了）。
真正把请求压到 **0.63 秒**的是界面默认带的 **24 小时 `since`**。「全部时间」保留但显式
标注「较慢」。**不要把这个因果写成「优化了 SQL」**。

## 界面实测（headless Chrome + 现有 token）

- 终端台账 20/页、共 1000；改页长 50 → 请求 `limit=50`、渲染 50 行；翻第 2 页 → `offset=20`。
- 告警点「时间」表头两次 → 请求 `order=ascending` / `descending`，首行随时序变化（服务端排序）。
- 审计 20/页、共 3,130；阻断记录 13 条、操作列 `fixed="right"`；trap 20/页、共 76。
- 凭证档案 4、策略 4、设备状态 20/页（共 77）、交换机台账 20/页（共 77）、白名单 20/页（共 913），
  页长下拉均含 **20 / 50 / 100 / 200 / 500**。
- 配置备份：选交换机后按 `switch_id` 请求，返回 `{items,total}` 并渲染分页。

## 冒烟抓到的真 bug（已修并加回归）

`LIST_DEFAULT_PAGE_SIZE` 最初定义在 setup 中段，而 `blockPageSize` / `trapPageSize`
在 setup 开头就 `ref(...)` → **TDZ `Cannot access before initialization`，整站白屏**。
模板棘轮（只查「已定义 + 已导出」）看不见这种错，是 headless 冒烟抓到的。
现已定义在 setup 最前，并由 `test_ui_templates.py::test_page_size_constants_defined_before_first_use`
钉住（任何使用点出现在定义之前即红）。

## 未纳入

弹窗/明细小表（批量登记明细、副本向导预览、阻断记录展开恢复卡）按用户确认**不纳入**；
它们是一次性操作的即时结果，行数有界且需要整表扫读。

## 已回写

V7 §8.7（列表统一形态 + 分页口径 + 告警时间窗）、§8.8 端点表、§26.3（状态页默认 20）；
`CHANGELOG.md` 2026-11-23 条目；`AGENTS.md` 前端与响应形状两处。