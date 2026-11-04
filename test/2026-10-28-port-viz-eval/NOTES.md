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
- **2026-10-28 11:14 复核（库恢复后全量重查，只读）**：2485 / 77 / 每台分布 / 字段覆盖率 / role 分布 /
  `Eth-Trunk` 16 行 6 台 / `MEth` 7 行全 `role=management` / 818 五舱 101 口 / 未释放阻断 0 全部复现一致。
  **更正一处数据**：`40GE` 原记 6 行，实为 **12 行**（`10GE` 4 行不变），九类相加 2479→**2485** 闭合。
  同时补两条设计约束：① 类型判断复用 `collect_columns.port_kind()`，不自建前缀表；
  ② `MEth` 是物理管理口（`port_kind` 判 `port`），按物理格画，不归「逻辑口」。
  后端单测基线由 632 更新为 **635**。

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

> 库内数字（端口总数 / 前缀分布 / 字段覆盖率 / 逻辑口）已于 2026-10-28 11:14 全量复核，见上文「复核」段。

## 结论去向

- 评估正文：本目录 `NetPulse 交换机端口面板可视化技术评估 2026-10-28.md`。
- **V7 §二十五（新增）+ §1.6（补 PortGrid/Switchmap 一行、NetBox 行补机柜立面与端口模板语义）+ §三 技术栈行补注**。
- CHANGELOG：`## [未发布]` 两条——原评估 **10:24:06**，本次复核 **11:14:22**。

## 复现查证

```bash
# 端口实数、前缀分布与字段覆盖率（只读，需达梦在线）
cd /opt/test/NetPulse/backend && .venv/bin/python - <<'EOF'
import sys, re, collections
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, ".")
from sqlalchemy import text
from netpulse.db import make_engine
import netpulse.dm_dialect  # noqa
from netpulse.collect_columns import port_kind
pwd = open("../dm8/netpulse.pwd", encoding="utf-8").read().strip()
with make_engine(pwd).connect() as c:
    names = [r[0] for r in c.execute(text("select port_name from switch_ports")).all()]
    print("ports", len(names))
    for p, k in collections.Counter(re.match(r"^[A-Za-z]+|^[0-9]+[A-Za-z]+", n).group(0) for n in names).most_common():
        print(f"{p:22s} {k}")
    print("kind", collections.Counter(port_kind(n) for n in names))
EOF

# 图标集是否存在（应为 0）
grep -c "el-icon-connection" frontend/static/vendor/element-plus.full.min.js

# 列表列落点
grep -n 'prop="id" label="id"' frontend/static/index.html
```

## 实现落地（2026-10-28 11:40:08）

按本目录方案与 §25 全部落地，**只读功能**：不新增设备轮询、不写库、不改库结构、不下发配置。
设计与偏离的理由回写到 V7 §25.8，变更记入 `CHANGELOG.md` 同时间戳条目。

- **后端**：`backend/netpulse/port_panel_service.py`（布局契约，**类型判断直接调 `collect_columns.port_kind()`**）
  + `GET /api/v1/switches/{switch_id}/port-panel` + 单测 `backend/tests/test_port_panel.py`（31 项）。
- **前端**：台账 id 列前图标按钮 → `el-dialog`；**同一组件**（`<script type="text/x-template" id="pp-body">`，
  在 `#app` 外面，`app.component("port-panel-body", …)`）在端口角色页还有第二个容器（P-2 同批做完）。
- **契约偏离 3 处**（都写在 §25.8）：`logical[]` 不发 `members`（全库未采集，发了就是断言「没有成员」）、
  `list_switches` 增 `port_count`（0 口置灰）、VLAN 文案只在 `title` 里带前缀（详情区重复渲染成「VLANVLAN」）。

验证口径与结果：

| 层 | 做法 | 结果 |
|---|---|---|
| 后端单测 | `python -m unittest discover -s tests -q` | **666 全绿**（635 基线 + 31 新增，skipped=7） |
| 真库接口 | 临时实例 `:8090`（只读）+ 主密钥签的 `admin` 会话 | 818 → 5 舱 / 97+4 / **28 448 B**；822 → 2 979 B；406 → 55+4；3172 → 53；不存在的 id → `404 switch` |
| 真机渲染 | 同一实例 + 浏览器实点（弹层、端口角色页两处） | 97 格 / 4 胶囊 / 5 舱；`title` 多行带全名；up 绿 / down 灰；角色顶部色条（管理口橙、可信紫）；点格出详情；陈旧横幅与图例齐全 |
| 前端纯函数 | 真数据 213 端口 × 5 台 + 4 个合成用例 | 0 失败（字段集合、状态类唯一、未采集不回落 up、`title` 无 `undefined`） |
| 模板 | `Vue.compile`（补 `document` 桩） | 根模板 0 错误、面板模板 0 错误；两处容器、标记各 1 份 |
| 页面回归 | 结构 16 / 白名单 38 / 分页 10 | 全绿 |

**没能验证的**：浏览器自动化只在 **:8090 的临时实例**上跑过；**8080 上的生产进程是 root 起的、跑的是旧代码**，
要重启（`scripts/netpulse_manager.sh`，需 sudo）才会加载新代码。真机验证的会话是用 `.runtime/master.key`
签出来的，**没有改库、没有建用户**，临时实例用完即停。

**顺带修掉**：`test_whitelist_list.js` 里 `D:/test/NetPulse/...` 硬编码（Linux 迁移漏改）；
两个页面测试脚本的 `createApp` 桩补 `component()`（组件注册是新调用链）。


## 修正落地：舱内按端口家族分组（2026-10-28 14:01:32）

**现场反馈**：241.12（switch 320）的 24 个 `GigabitEthernet0/0/1..24` 与 4 个 `XGigabitEthernet0/0/1..4`
同属 `unit 0 / slot 0`，面板按「名字里的序号」线性排，结果交错成 `GE1, XGE1, GE2, XGE2…`——
两格都叫「1 号」，人只能读前缀分辨。行业惯例是同族连续排列。

**改动**：

- 契约 `bays[].cells[]` → `bays[].groups[]{family,label,cells[]}`（舱不再带 `cells`，同一批格子只出现一次）。
- 家族键复用 `media_of()`（不另建前缀表）；组序 `Eth → GE → MultiGE → 10GE → XGE → 40GE → 100GE → MEth 管理口 → 其他`，
  组内仍按「序号 + ifIndex」。
- 前端 `#pp-body` 每组一网格，组标签常显、单组时省口数；`.pp-group + .pp-group` 留 10px。

**真库逐台核对（全 15 台多前缀设备）**：320 `GE24/XGE4`；407 `GE24/10GE4`；406、819 `XGE48/40GE6/MEth1`；
851、853、881 `GE28/MEth1`；3172 `GE48/XGE4/MEth1`；818 五舱各一族（Eth/XGE/GE/GE/MultiGE）。

**验证**：后端 **671 全绿**（666 + 5 项分组用例）；模板 `Vue.compile` 0 错误；
临时实例 `:8090` 浏览器实点——弹层与端口角色页折叠区都是 `GE 24 口` 一整块 + `XGE 4 口` 一整块，
818 的 5 个单组舱显示族名不带口数。用完即停，**8080 生产实例未动**（仍需重启才生效）。

**校验脚本自己的错**：模板编译桩里 `getAttribute` 写成箭头函数读 `this._html`（`this` 不是元素），
属性值一律解成 `null`，含 `&&` 的 `:class` 被误报「编译失败」。改成闭包变量后 0 错误——
**先查探针，别先改模板**。


## 修正落地：聚合口成员与 trunk VLAN（2026-10-28 14:19:32）

**现场反馈**：241.253（switch 2894，S500-32ST4X / V200R021C00SPC100）上面板对 `Eth-Trunk` 支持不足——
`XGE0/0/3` / `XGE0/0/4` 上看不出是聚合成员，逻辑口区只有一个 `Eth-Trunk1` 胶囊，**没有成员组成也没有 trunk VLAN**。

**根因（两个，别混）**：

1. `switch_ports` **没有成员关系列**。采集只写 `ifIndex` / `ifName`；成员关系只在设备配置原文里
   （成员口视图一行 `eth-trunk N`）。
2. 16 个 `Eth-Trunk` 行的 `link_type` / `access_vlan` / `allowed_vlans` 全 `NULL` 是**时序**造成的：
   现存 77 份备份是 2026-10-19 应用的那批，聚合口 2026-10-26（W3-4）才进表，`apply_link_fields` 无处可写。

**做法**：只读推导。`parse_port_config` 加 `aggregate`；`port_panel_service._config_facts()` 读该台
最新一份 `config_backups`（`id desc`），补成员清单与聚合口三列链路字段。**不加列、不迁移、不连设备、不写库。**

**三条口径**：① 库里三列有值就整组用库里的，备份只在 `link_type IS NULL` 时整组补（不逐字段混用，
否则拼出「access + trunk 放行列表」这种不存在的状态）；② `members` 三态（`null` 读不到 / `[]` 配置里没有 /
数组），成员 `port_ifindex=null` = 配置有、端口表没有；③ `config_backup_at` 随契约返回并显示「读自 N 天前」。

**视觉**：第四个通道 `T1` 角标，不占填充（状态）/ 顶部色条（角色）/ 红描边（阻断）。
逻辑口区一个聚合口一块 `.pp-agg`（标题行 + trunk 放行 + 只读成员标签）。成员口详情不写 VLAN，
改写「聚合 Eth-Trunk1 的成员（VLAN 由聚合口决定）」。

**真库核对（只读）**：2894 → `trunk 放行 10 177 to 180 182 241 251`，成员 `XGE0/0/3`(down) / `XGE0/0/4`(up)，
备份 `2026-10-19T02:28:27Z`；全库 34 个成员口都能在 `switch_ports` 找到行，16 个聚合口块都有对应行；
818 的 access 模式聚合口（102/101）与 406 的 `Eth-Trunk0`（`members=[]`）逐一看过。

**验证**：后端 **681 全绿**（671 + 10）；模板 `Vue.compile` 0 错误；临时实例 `:8090` 浏览器实点
弹层与端口角色页折叠区（`T1` 角标、聚合块、成员标签、来源提示、成员详情）。用完即停，**8080 未动**。
结论已回写 V7 §25.5（契约）、§25.6（D10）、新增 §25.9，并记入 `CHANGELOG.md` 同时间戳条目。

## 修正落地：面板空白的成因是契约错位，不是数据缺口（2026-10-28 16:33:01）

**现场报的问题**：10.51.6.62、192.127.8.2、192.127.8.10、192.127.8.26 打开端口面板是空白的。
这四台是端口角色下拉框的头四项，名字分别带 `10-1#APP` / `Router` / `Security` / `DataCenter`，
第一眼像「非接入交换机没采到端口」。

**逐条证否数据缺口（只读 SQL + 直接调服务）**：

| id | IP | 名称 | vendor | is_active | last_collect_time | switch_ports | build_port_panel |
|---|---|---|---|---|---|---|---|
| 3173 | 10.51.6.62 | 6.62\|10-1#APP | huawei | 1 | 2026-10-28 01:35:45Z | 55 | 1 舱 / 52 格 + 3 逻辑口 |
| 818 | 192.127.8.2 | 8.2\|Router | huawei | 1 | 同上 | 101 | 5 舱 / 97 格 + 4 逻辑口 |
| 362 | 192.127.8.10 | 8.10\|Security | huawei | 1 | 同上 | 52 | 1 舱 / 52 格 + 0 逻辑口 |
| 819 | 192.127.8.26 | 8.26\|DataCenter | huawei | 1 | 同上 | 58 | 1 舱 / 55 格 + 3 逻辑口 |

**数据一份不缺**（`last_collect_time` 是 UTC，对应本地 09:35）。空白在渲染侧。

**真因**：静态文件即时生效，Python 进程要重启。生产 :8080 进程 `ps -o lstart` = **14:04:39**，
§25.9 的聚合改动 **14:19** 之后才落地 → 浏览器跑新模板、接口回旧契约。控制台只有一条：
`TypeError: Cannot read properties of undefined (reading 'length')`，来自
`#pp-body` 里 `v-else-if="!item.members.length"`（旧契约的 `logical[]` 没有 `members` 键）。
Vue 渲染异常后把**整个组件**换成 `<!---->`，于是「弹层标题正常 + 正文全空 + 界面无任何提示」。

**受影响的是六台，判据是「有没有 Eth-Trunk 逻辑口」**：406 / 818 / 819 / 2894 / 2895 / 3173。
`192.127.8.10`（362）**不在其中**——:8080 实测正常画 52 格（弹层与折叠区都是），现场属误报。
**空白与「是不是路由器/安全设备/服务器区」无关**；把四台归因成「非接入交换机」会漏掉
2894 / 2895 / 406 三台真受影响的接入交换机。

**改动（V7 §25.10，D11）**：`frontend/static/app.js` 的 `portPanelContractIssue(panel)` 在渲染前
自检，`#pp-body` 命中就渲染 `el-alert` 并整块不画。只查三项：`bays[].groups`、
有聚合口时的 `logical[].members`、有聚合口时的 `config_backup_at`。**没有聚合口的台缺
`config_backup_at` 不报**（第一版报了，把 362 / 3172 两张正常面板也藏掉——判据要按「模板是否
真会读到它」收，不是按「字段是否存在」收）。

**验证**：`node test/2026-10-28-port-viz-eval/pp_contract_check.js <token>`（token 用
`.runtime/master.key` 签的 `admin` 会话，:8080 与 :8090 同源可用）——
模板编译通过；5 个合成用例判据符合；旧后端六台全报、新后端六台全空、362/3172 不误报。
浏览器：:8080 的 3173/818 变红色报错条、362 仍 52 格；:8090 的 3173 = 52 格 + 3 聚合块 +
7 成员标签 + 7 角标。后端 **681 全绿**（本次未改后端）。

> 沙箱里 `Vue.compile` 需要能给属性值做实体解码的 `document.createElement` 桩
> （`innerHTML` setter + `children[0].getAttribute('foo')`），否则编译任何带属性的模板都会抛
> `getAttribute of undefined`——那是桩不够，不是模板错。

## 2026-11-04：没有 token 时不再 exit 2

原来 `if (!token) process.exit(2)` 写在**离线段之前**：模板编译与五条合成判据都在
联机段里，于是「没给 token」连带把离线校验也跳过了，而且退出码非零——
回归里它永远是一条红，红久了没人看。

现在：`root` 改按脚本位置反推；离线段（模板编译 + 5 条合成判据）**无条件先跑**，
没 token 时打印 `SKIP 联机段` 并 `exit 0`（离线判据有失败仍 `exit 1`）。
联机段需要 `:8080` 旧后端 + `:8090` 新后端 + 一个会话 token。
