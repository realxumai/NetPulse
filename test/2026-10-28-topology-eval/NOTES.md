# NOTES — 2026-10-28 拓扑图生成与 Visio 导出技术评估

## 验证目的

评估「选中交换机推导拓扑 → 页面展示 + 导出 Visio」的实现路径并推荐技术栈。
按 `AGENTS.md` 先做 §1.6 开源参照核查，再定技术栈；结论回写 V7 §二十四 与 §1.6。

## 做了什么 / 没做什么

- 读 V7（§1.6 / §三 / §十二 / §15.5）、`models.py`（LldpNeighbor）、`trunk_path.py`、`collect_worker._match_neighbor`、vendor/npm、前端加载方式。
- 网络查证（2026-10-28）：Netdisco 官方 wiki Network-Map、netbox-topology-views README、PyPI/readthedocs 的 vsdx、vis-network 许可与布局文档、AntV X6 / cytoscape 许可、SolarWinds NTM（未获一手，已如实记）。
- **未连设备、未改库、未写实现代码**。纯评估。

## 查证口径与来源（一手优先）

| 结论 | 来源 | 备注 |
|---|---|---|
| Netdisco「parent + Neighbor Hops/Cloud」语义 | netdisco GitHub wiki `Network-Map` | 一手 |
| netbox-topology-views 导出 drawio XML + PNG、坐标持久化 | 该插件 GitHub README | 一手 |
| vsdx 库 BSD、模板驱动、Shape.copy/text/坐标、Jinja 循环 | PyPI 0.6.1 页 + readthedocs | 一手；**连接线 API 自述 incomplete**（changelog 0.5.4） |
| vis-network Apache-2.0 OR MIT、hierarchical directed、edges.label、UMD | package.json / 仓库双 LICENSE / 官方文档转述 | 许可为二手汇总页引 package.json 原文，倾向可信；实现前可在锁定包内再验 package.json |
| X6 MIT 但 3.2.73/3.2.74 有供应链事件 | socket.dev 包页 | 二手聚合，作为「必须锁版本」的教训，不作核心依据 |
| SolarWinds NTM 导出 Visio | **未获一手官方文档** | 按「不确定不猜」处理，不作依据；仅记商业产品有此类 |
| 新版 Visio 打开 VDX 的支持度 | **未核** | 所以不推荐手写 VDX |

## 未核清单（后续别当成已核）

1. drawio（diagrams.net）导出 vsdx 的具体能力（只作兜底提及）。
2. LibreNMS / ntopng 拓扑布局细节（GPL 不采用，未深核）。
3. netbox-topology-views LICENSE 正文（只借语义，不拷码，风险低）。
4. vsdx 在 Python 3.14（本项目 venv 版本）上的实跑——PyPI classifiers 到 3.14，但须 PoC。

## 结论去向

- 评估正文：本目录 `NetPulse 拓扑图生成与 Visio 导出技术评估 2026-10-28.md`。
- **V7 §二十四（新增）+ §1.6（补 vis-network / vsdx / netbox-topology-views 三行）**。
- CHANGELOG：`## [未发布]` 一条（2026-10-28 08:55:00）。

## 复现查证

```bash
# 库内资产核对（只读）
grep -n "class LldpNeighbor" backend/netpulse/models.py
grep -rn "matched_switch_id" backend/netpulse --include=*.py
ls vendor/npm
```
