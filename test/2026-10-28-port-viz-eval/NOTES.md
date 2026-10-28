# NOTES — 2026-10-28 交换机端口面板可视化技术评估

## 验证目的

需求：交换机登记页列表中 id 列前加一列可点击图标按钮，点开该台的端口可视化界面；并推荐实现用的技术栈。
按 `AGENTS.md` 先做 §1.6 开源参照核查，再定技术栈；结论回写 V7 §二十五（新增）+ §1.6 + §三 技术栈行。

## 做了什么 / 没做什么

- 读 V7（§1.6 全表、§三 技术栈行、§二十四 拓扑定案）、`models.SwitchPort` 全字段、`services.list_ports`、
  `httpapi.py` 端口路由、`index.html` 交换机表格列定义、app.js 端口页数据流、vendored Element Plus 内容。
- 库内实测（只读 SQL）：2485 端口 / 77 台 / 每台端口数分布 / 9 种端口名前缀 / 逻辑口 23 行 / 单台最多 101 口 /
  字段非空率 / role 与状态分布 / 未释放阻断 0 条。
- 网络查证（2026-10-28）：NetBox 机柜立面 SVG（release notes v2.7 + dcim/api/views.py）、NetBox 前后端口模板、
  Switchmap 停更与社区反馈、PortGrid（README + 案例页，MIT / Next.js / TanStack Table / 状态色 / 无导出）、Port Map。
- **未改任何代码、未加依赖、未连设备、未改库结构**。纯评估。

## 查证口径与来源（一手优先）

| 结论 | 来源 | 备注 |
|---|---|---|
| NetBox v2.7 起机柜立面**服务端渲染 SVG**，原文称旧 HTML+CSS 方式 *cumbersome and had several shortcomings*，动机含「让用户拿去做自己的工具」 | `docs/release-notes/version-2.7.md`（GitHub 原文）+ `netbox/dcim/api/views.py` 的 `elevation` action | 一手。**本文把它作为反面证据正面回应** |
| NetBox `FrontPortTemplate`/`RearPortTemplate` 是设备类型上的组件模板，实例化成 Front/RearPort；`front_ports.paths()` 走通道 | 同上 `dcim/api/views.py` 的 ViewSet 清单 + pynetbox DCIM 文档 | 一手。**只借语义** |
| Switchmap 是 Perl、生成静态 HTML、自带 SNMP 轮询、2016 停更、新版交换机支持差 | LibreNMS 社区帖（2020）+ PortGrid 案例页 | 二手但两源互证；作**反面参照** |
| PortGrid MIT、Next.js 15/React 19、**TanStack Table**、60 秒刷新、状态色 green/amber/red/gray、hover 显示端口名/VLAN/MAC/LLDP/流量、**无导出** | 仓库 README + 作者案例页 | 一手 |
| Port Map 支持 8/16/24/48/custom 端口布局、Next.js 16/React 19/Lucide | 仓库 README | 一手；只借建模思路 |
| 全项目无图标库；vendored `element-plus.full.min.js` 内 `Connection`/`Monitor`/`el-icon-connection` 命中 0 | 本机 grep + `ls frontend/static/vendor` | 一手实测 |
| Falconet 类「自动生成可视化设备面板」 | 百度百科 | **二手，不作依据** |

## 未核清单（后续别当成已核）

1. **PortGrid / Port Map 的 LICENSE 正文**（只借 UX 语义、不拷码，风险低；README 写 MIT）。
2. **CSS Grid 在 101 格 + 长端口名的换行表现**：本机无浏览器自动化，未实测；实现时先用 818 验收（D2）。
3. **`el-dialog` 1080px 宽在 1366px 屏的实际可读性**：未实测，需人工看一眼。
4. **面板导出（SVG/PNG）** 的开源现成件：未找到，故列为不做（布局已做成数据契约，将来可加渲染器）。
5. Switchmap 的许可证正文（不采用，未深核）。

## 结论去向

- 评估正文：本目录 `NetPulse 交换机端口面板可视化技术评估 2026-10-28.md`。
- **V7 §二十五（新增）+ §1.6（补 PortGrid/Switchmap 一行、NetBox 行补机柜立面与端口模板语义）+ §三 技术栈行补注**。
- CHANGELOG：`## [未发布]` 一条（2026-10-28 10:2x）。

## 复现查证

```bash
# 端口实数与字段覆盖率（只读，需达梦在线）
cd /d/test/NetPulse && backend/.venv/Scripts/python.exe -c "
import sys; sys.path.insert(0,'D:/test/NetPulse/backend')
from sqlalchemy import text; from netpulse.db import make_engine; import netpulse.dm_dialect
pwd=open('dm8/netpulse.pwd',encoding='utf-8').read().strip()
with make_engine(pwd).connect() as c:
    print(c.execute(text('select count(*) from switch_ports')).scalar())"

# 图标集是否存在（应为 0）
grep -c "el-icon-connection" frontend/static/vendor/element-plus.full.min.js

# 列表列落点
grep -n 'prop="id" label="id"' frontend/static/index.html
```
