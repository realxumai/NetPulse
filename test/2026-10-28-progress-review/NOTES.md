# NOTES — 2026-10-28 进度评估

## 验证目的

对项目开发进度做一次只读评估，对账 10-27 计划（`test/2026-10-27-progress-review/`）的 N1/N2/N3，
输出 `NetPulse 开发进度评估 2026-10-28.md`。

## 做了什么 / 没做什么

- **只读**：库内查询、读代码、复跑测试。**未连任何设备、未下发任何命令、未写业务库。**
- 环境动作仅两件：① 拉起 Exited 的达梦容器 `dm8-NetPulse`（`docker start`，数据卷未动）；
  ② 修 `test/2026-10-26-w3-3-whitelist-seed/check_page_structure.js` 一处提取逻辑（见下）。
- **未回写 V7（有意）**：本次是进度评估，不产生设计结论。与 10-27 评估同一处理口径。
  待拍板项 D14/D15 拍板后如有设计结论，届时回写 V7 并记 CHANGELOG。

## 测试口径（报数必须注明）

| 口径 | 结果 | 说明 |
|---|---|---|
| 逐模块枚举 `python -m unittest $(ls tests/test_*.py ...)` | **607 全绿** | 与 10-27 基线一致，报数用这个 |
| `python -m unittest discover -s tests` | 584 通过 + 3 跳过 | `tests/` 无 `__init__.py`，Python 3.14 下 discover 漏模块（10-26 NOTES 已记），**不是回归** |
| `node test_whitelist_list.js` | 38/38 | — |
| `node test_switch_paging.js` | 10/10 | — |
| `node check_page_structure.js` | 修前 14/16 → 修后 **16/16** | 见下 |

## 修 check_page_structure.js 的原因（已记 CHANGELOG）

- 现象：10-26 时 16/16，本次 14/16，失败两条都依赖 `pageHead` 变量。
- 根因：提取用字面串 `src.indexOf('<header class="page-head">')`；10-27 页头改版给 `<header>`
  加了 `v-if="(pageMeta.title && pageMeta.heading !== false) || pageMeta.lead"`，字面串失配 →
  `pageHead` 为空串 → 「页头标题是 pageMeta.title」「按钮在页头内」两条**假失败**。
- 页面本身没坏：`index.html:110-126` 按钮仍在 `<header class="page-head">` 内，h2 仍是 `{{ pageMeta.title }}`。
- 修法：提取改成属性容错正则 `<header\b[^>]*class="page-head"[^>]*>`。
- **教训**：结构性断言定位元素别用整标签字面串，标签一加属性就全员假失败，且报错文案指向内容而非提取。

## 取数坑（沿用 10-27 NOTES，本次又踩到两个）

1. `netpulse.dm_dialect` 必须先 import，否则 `create_engine` 报 `Can't load plugin: dm.dmPython`。
2. **库里时间戳是 naive UTC**（`db.utcnow()`），本地 GMT+8。`task_runs` 的 `08:09` = 本地 16:09。
3. DM8 不吃关联子查询外层列别名（`A.SWITCH_ID` → `-2207`）——`status_snapshot.py` 的第一条查询至今会失败，
   本次改用「先把 `audit_logs.target_id` 拉成 Python 集合再比」绕开。
4. `block_policies` 是 `scope_type` 不是 `scope`——`status_snapshot.py` 的策略查询至今会报
   「无效的列名 SCOPE」，本次改写后才拿到 3 条策略的真身。
5. 「某口是否人工确认过」唯一凭据：`audit_logs.action='port.role'` 且 `target_id='<switch_id>:<port_ifindex>'`
   （`audit_logs` **没有** `switch_id` 列，直接查会报无效列名）。
6. 达梦容器 `dm8-NetPulse` 可能处于 Exited（本次摸底前 9 分钟刚退过一次，137）。
   连库前先 `docker ps -a | grep dm8`，别把「库连不上」当代码问题。

## 复现本次摸底

```bash
# 达梦（如未运行）
docker start dm8-NetPulse

# 单测（枚举口径）
cd backend && ./.venv/Scripts/python.exe -m unittest $(ls tests/test_*.py | sed 's|/|.|g; s|\.py$||')

# 页面测试
node test/2026-10-26-w3-3-whitelist-seed/test_whitelist_list.js
node test/2026-10-26-w3-3-whitelist-seed/check_page_structure.js
node test/2026-10-27-switch-paging/test_switch_paging.js

# 库内盘点（只读；注意 status_snapshot.py 有两条查询会因 DM8 方言失败，属已知）
backend/.venv/Scripts/python.exe test/2026-10-27-progress-review/status_snapshot.py
```

## 设备

本次评估**未接触任何真机**。固件/型号相关结论一律引自 10-27 及更早的留档。

## 结论去向

- 评估正文：本目录 `NetPulse 开发进度评估 2026-10-28.md`。
- CHANGELOG：`## [未发布]` 一条（2026-10-28 08:30:59）。
- V7：不回写（无设计结论变更）。
