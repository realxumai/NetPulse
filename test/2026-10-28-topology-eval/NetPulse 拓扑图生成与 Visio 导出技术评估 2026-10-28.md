# NetPulse 拓扑图生成与 Visio 导出 —— 技术评估与技术栈推荐（2026-10-28）

> **本文件是评估 + 技术栈推荐，不是规格。** 规格是 V7；本次结论已回写 **V7 §二十四** 与 §1.6，判据以 V7 与 `CHANGELOG.md` 为准。
> 摸底窗口：2026-10-28 08:45–08:55。纯文档与代码盘点 + 网络查证，**未连设备、未改库、未写代码**。
> 前置动作：按 `AGENTS.md`「方案计划前先查开源参照」，已查 §1.6 全表并补查拓扑/Visio 相关候选，记录见 §三。

---

## 一、需求拆解（4 条硬要求）

| # | 要求 | 落到设计上是什么 |
|---|---|---|
| R1 | 选中哪个交换机就从哪个交换机开始推导拓扑 | **以选中交换机为根的有向 BFS 子图**（不是全网平面图）。Netdisco 的「parent device + Neighbor Hops / Neighbor Cloud」正是这个语义（§三） |
| R2 | 页面展示 | 交互式图：点节点换根、悬停看详情、层级布局 |
| R3 | 导出微软 Visio 格式 | **`.vsdx`**（Visio 2013+ 的 OPC/XML 格式）；不是 `.vsd` 二进制 |
| R4 | 节点带交换机 IP；连线上带上下联接口信息 | 节点文本 = `名称 + ip_address`；边标签 = 两端接口名（`本端口 ↔ 对端口`） |

另有 V7 §十二 已定的既定约束要一起满足：节点标注**采集时间**、孤儿链路虚线 + 低置信度、`lldpRemPortId` 形态校验过的才显示。

---

## 二、现有资产盘点（先看仓库里已有什么）

| 资产 | 位置 | 对本功能的作用 |
|---|---|---|
| `lldp_neighbors` 表 | `models.py:334` | 边的来源。已有 `remote_port_id`（对端口名）、`remote_sys_name`、**`matched_switch_id`**（`collect_worker._match_neighbor` 按 sysName 匹配写入）、`collected_at`。唯一键 `(switch_id, local_port_ifindex, remote_chassis_id)`。**实测 170 行，其中 136 行已匹配上台账** |
| `trunk_path._shortest` / `uplink_plan` | `backend/netpulse/trunk_path.py` | **BFS 语义现成**：`edges=(src,dst,collected_at)`、`FRESH=60min`、`MAX_HOPS=8`、等长最短路。拓扑推导复用同一套「新鲜度过滤 + 跳数上限」纪律 |
| `switches.ip_address` | `models.py:87` | R4 的节点 IP，唯一非空 |
| `switch_ports`（`local_port_ifindex` → 口名） | `port_ifindex` + `port_name` | 边的本端接口名。**实测 136 条已匹配行里只有 114 条能 join 到口名（83%）**，其余 22 条 `local_port_ifindex` 为空或对不上——边标签缺失是常态，不是异常（见 §5.2 缺失约定） |
| §十二 拓扑采集说明 | V7 | LLDP 列号、孤儿链路、置信度、采集时间标注——**展示语义已定，本功能只补「推导 + 渲染 + 导出」** |
| §三 技术栈行 | V7 §三（核验时实测在 848 行；§1.6 补三行后从 845 位移，**勿按行号硬定位**） | 「前端：Vue 3 + Element Plus + **Vis-network**（大规模拓扑外接 dagre/elkjs）」——本次核实**维持**（§四） |
| 前端无构建架构 | `index.html` + `app.js` + `/vendor/` | 第三方库必须 UMD/独立构建、锁进 `vendor/npm`（现只有 `vue-3.5.43`、`element-plus-2.14.7`），**不能上 CDN、不能引构建链** |
| `trunk_path` 无生产调用方 | 模块头注释 | 它本来是留给 §二十一 的；拓扑展示（三期）可以**先行**复用其图语义，不受阻断链路进度影响 |

结论：**数据层可用，但不是「齐」**——实测 **170 行 LLDP / 136 行已匹配 / 72 条去重无向边 / 77 台交换机**（原稿写 171 行，2026-10-28 核正为 170）。缺的是「从某台推导」的查询服务、前端渲染页、Visio 导出管线。

### 2.1 图形态实测（决定「选中哪台能看到什么」）

> 2026-10-28 09:10 实查库内（达梦在线，只读）。下表是本功能的真实输入，不是估算。

| 指标 | 实测值 | 对功能的意义 |
|---|---|---|
| 交换机总数 | 77 | 分母 |
| 已匹配 LLDP 行 / 去重无向边 | 136 / **72** | 77 节点至少需 76 边才连通——**必然多分量** |
| **连通分量** | **5 个：49 + 24 + 2 + 1 + 1** | **R1 的真实产出是「最大 49 台的子图」，不是全网图**。选分量 3 的台只看到 2 台，选孤立台只看到 1 个节点 |
| 零度（完全无边） | 2 台：`362`（8.10\|Security）、`818`（8.2\|Router） | 两台各自上报 1 条 LLDP，但**对端一台都没匹配上台账** → 图上只剩自己一个点 |
| 只被反指、自己不上报 | 3 台：`851`、`853`、`2876` | 自身 0 行，靠邻居指到才入图（3/7/2 条），**永远不能作为根展开出新边** |
| 度数分布 | 0→2、1→**47**、2→14、3→8、5→2、7→1、8→2、12→1 | 47 台是叶子。**从叶子起根时树会拉成长链**，不是好看的扇面——页面要能接受这个观感 |
| 两端口名都可解析 | 114 / 136 = **83%** | R4 边标签的完整率上限 |
| `matched_switch_id` 悬空指向 / 自环 | 0 / 0 | 数据干净，不需清洗 |

**这条必须记住**：评估原稿说「数据层基本齐」，准确的说法是「**数据层可用，但图是 5 个互不相连的碎片**」。页面上的空图、单点图、长链都不是 bug，是采集覆盖率的真实投影。若不先把这层预期讲清，第一版上线必然被当成「拓扑功能坏了」。


---

## 三、开源参照核查（AGENTS 口径，§1.6 全表 + 拓扑/Visio 候选）

### 3.1 §1.6 表内项目逐项结论

| 项目 | 拓扑渲染 / 导出有无 | 三列落点 | 具体做法（查到什么、取什么） |
|---|---|---|---|
| PySNMP / Netmiko / Celery / ntc-templates / FreeRADIUS | 无拓扑渲染 | 不适用 | 本功能不涉采集协议变更 |
| **Netdisco + SNMP::Info** | **有，且语义最贴 R1** | 只借用语义 | 官方 wiki `Network-Map`（2026-10-28 核）：地图**默认只显示 parent device 及其一跳邻居**；**`Neighbor Hops` 选项控制「从 parent 设备往外推几跳」**；`Neighbor Cloud` 显示从 parent 可达的全部设备；节点位置可拖拽、**保存后重进恢复**；>1000 台时隐藏部分选项。**取三条**：① 以选中设备为 parent、按跳数推导（= R1）；② 布局坐标可保存复用（二期再做）；③ 大规模时降选项保性能。**不取**它的 Perl 运行时与画图实现。SNMP::Info 的 LLDP 叶名语义 §十二 已借 |
| **NetBox** | 核心无拓扑图；插件 **netbox-topology-views** 有 | 只借用语义（插件随 NetBox 行口径） | 该插件（2026-10-28 核 README）：从 NetBox **cables** 画设备拓扑；导出 **XML（drawio/diagrams.net）与 PNG**；**坐标可保存**（Coordinate Groups）；按设备角色换图标。**取两条**：① 导出要给**可编辑图格式**而不只是图片——但目标格式换成 Visio（用户要求 R3，drawio XML 只作兜底）；② 设备图标按角色区分、坐标持久化。**不取**：它依赖 NetBox cable 数据（我们用 LLDP 自动发现）、不导出 vsdx。插件许可随仓库（Apache-2.0 生态），不拷源码 |
| ntopng / LibreNMS / PacketFence | 均有设备图/链接视图类能力 | 不采用（GPL 边界，与既有行一致） | 三家均为 GPL，照既有口径不拷源码；其拓扑布局本次未深核，不作为做法依据 |
| Oxidized / FreeNAC / netdisco-mibs / SolarWinds | 无拓扑渲染导出可借 | 不适用 / 不采用 | SolarWinds 侧：**「拓扑图导出 Visio」在商业产品里确有其类**（百科载旧产品 LANsurveyor「连接图可输出到 Visio」），但 **NTM 的 Visio 导出未拿到一手官方文档**，按「查了但结论不确定不猜」处理，**不作为依据** |

### 3.2 表外候选（按同一口径补查，落点见 §四）

| 候选 | 许可（核实来源） | 落点 | 查到的具体做法 |
|---|---|---|---|
| **vis-network**（vis.js） | **Apache-2.0 OR MIT**（package.json `(Apache-2.0 OR MIT)`，仓库双 LICENSE，2026-10-28 核） | **直接依赖**（补进 §1.6） | canvas 渲染、`DataSet` 数据模型、**hierarchical 布局 `sortMethod:'directed'`**（按边方向定层，配合后端 BFS 树即「以选中交换机为根」）、`edges.label` 边文本、`nodes.shape: box/image` 多行 label（名称+IP）、**standalone UMD `vis-network.min.js` 免构建**（契合本项目无构建前端）。官方口径几千节点内流畅——本场景单点拓扑几十节点，充裕 |
| **vsdx**（Python） | **BSD**（PyPI 0.6.1，2026-01-04 发布，纯 Python，依赖 Jinja2 + deprecation，2026-10-28 核 PyPI + readthedocs） | **直接依赖**（补进 §1.6） | 以**现成 .vsdx 为模板**：`VisioFile(template)` → `Shape.copy()` 复制 master（交换机/连接线）→ 设 `text`/`x`/`y` → `save_vsdx()`；Jinja 模板支持 for 循环批量出节点。**风险**：连接线 API 官方变更日志自述 *better (but still incomplete) support for adding connectors* → **必须 PoC**（§六） |
| AntV X6 | MIT（有 UMD） | 不采用 | 图**编辑**引擎（拖拽/框选/撤销），我们是只读展示，过重；且 socket.dev 记录 3.2.73/3.2.74 为供应链攻击受影响版本——引第三方图库必须锁版本进 vendor（教训通用） |
| cytoscape.js | MIT | 备选不采用 | `breadthfirst(roots)` 树布局可用，但节点「图标+双行文本」定制不如 vis-network 直接；V7 §三 已点名 vis-network，无硬伤不换 |
| 手写 VDX（Visio 2003 XML） | — | 不采用 | **新版 Visio 对 VDX 的打开支持度未获一手确认**，不猜；统一走 .vsdx |
| Aspose.Diagram | 商业授权 | 不采用 | 付费组件，与仓库「不引商业依赖」口径冲突 |
| drawio XML 导出 | Apache-2.0（diagrams.net） | 兜底 | netbox-topology-views 的导出形态；用户可用 drawio 转 vsdx。**未一手核 drawio 的 vsdx 导出细节**，只作兜底不作主路径 |

**留痕**：已查 §1.6 全部项目 + 上表候选。**「网络拓扑 → 直接生成 Visio .vsdx」没有任何现成开源实现可整段搬**（Netdisco/NetBox 插件都止步于图片或 drawio XML）——**vsdx 生成管线为自写**，借 vsdx 库的模板/复制形状能力。

---

## 四、技术栈推荐（结论）

```
推导：后端 Python（复用 trunk_path 的 BFS/新鲜度语义，新增 topology_service）
      └─ 数据源 lldp_neighbors（matched_switch_id 边）+ switches.ip_address + switch_ports 口名
页面：Vue 3 + Element Plus（既有）+ vis-network（新增，UMD 锁进 vendor/npm）
      └─ hierarchical directed 树布局，点节点换根，edges.label 带接口
导出：后端 Python + vsdx 库（BSD，锁进 vendor/wheels）+ 自带 .vsdx 模板（交换机 master + 连接线 master）
      └─ 同一份 topology JSON 同时喂页面与导出，保证两边一致
兜底：drawio XML 导出（可后补）；PNG 截图不算交付
```

| 决策点 | 选择 | 为什么 |
|---|---|---|
| 页面图库 | **vis-network** | ① 与 V7 §三 一致（本次核实无硬伤，不推翻）；② `sortMethod:'directed'` 直接表达 R1 的有根树；③ `edges.label` 原生支持 R4 边标签；④ UMD 免构建，契合无构建前端；⑤ 许可 Apache-2.0 OR MIT，可进 vendor。**落地两条硬约束见 §四附注** |
| 不用 X6 | — | 编辑器定位过重；供应链有污点版本记录 |
| Visio 格式 | **.vsdx**（不用 .vsd/.vdx） | .vsd 是二进制没法生成；.vdx 新版支持不确定；.vsdx 是现行格式且有 BSD 库 |
| Visio 生成器 | **vsdx 库 + 模板** | 纯 Python、BSD、模板驱动成熟路径（复制 master → 改文本坐标）；连接线能力需 PoC 验证 |
| 布局 | 后端算树坐标 + vis-network hierarchical 微调 | Visio 侧没有布局引擎，坐标必须后端出；页面与 Visio 用**同一份坐标**保持一致 |
| dagre/elkjs | **暂不引入** | §十二 的「大规模外接 dagre/elkjs」保留原语义；单点子图几十节点用不上。>200 节点再议 |
| 导出触发 | 后端接口出文件流 | 与页面同源 JSON；前端只带 `root` / `hops` 参数 |

### 四附注：vis-network 落地两条硬约束（2026-10-28 核 `package.json` 原文）

1. **必须取 `./standalone` 子路径，不能取主入口。** 该包 `main` 指向 `./peer/umd/vis-network.cjs`（peer 构建），`peerDependencies` 有 **6 个**：`@egjs/hammerjs`、`component-emitter`、`keycharm`、`uuid`、`vis-data`、`vis-util`。无构建前端用 `<script>` 引主入口会直接报 `hammerjs is not defined` 之类。只有 `exports["./standalone"]` 下的 `standalone/umd/vis-network.min.js` 是**自包含**的。
2. **物理文件名是 `.cjs`，本机 `mimetypes` 没有映射。** `exports` 里 `./standalone/umd/vis-network.min.js` 实际解析到 `vis-network.min.cjs`。实测本机 Python：`mimetypes.guess_type('a.cjs')` → `(None, None)`；连 `a.js` 都只返回 `text/plain`。FastAPI `StaticFiles` 会退成 `text/plain` 发送——现有 `vue.global.prod.js` 同样如此且能跑（响应未带 `nosniff`，浏览器会嗅探执行），但这是**靠运气**。落地时**把文件重命名成 `.js` 再放进 `frontend/static/vendor/`**，与既有的 `vue.global.prod.js` 命名惯例一致，不要留 `.cjs` 后缀。


---

## 五、实现方案要点（供后续开工）

### 5.1 推导（R1）
- **无向图**：`lldp_neighbors` 里 `matched_switch_id` 非空的行生成边 `(switch_id, matched_switch_id)`，两端口名分别从 `local_port_ifindex`（join `switch_ports`）与 `remote_port_id` 取。
- **从选中交换机 BFS**：`root=switch_id`，`hops` 参数（借 Netdisco Neighbor Hops 语义），**默认 3**，上限沿用 `MAX_HOPS=8`；60 分钟新鲜度过滤沿用 `trunk_path.FRESH`，过期边降置信度不删除。
- **环与重边**：BFS 树保留第一次到达的父边；非树边（同层/回边）仍画出但标「冗余链路」——真实网络有双上联，藏掉会误导。
- **孤儿**：`matched_switch_id` 空的邻居画成虚线叶子（§十二 既定），可点但不展开。
- **换根**：点任意节点 → 以它为 root 重新推导（前端重新请求，不做前端图算法）。

### 5.2 数据契约（页面与 Visio 共用）
```json
{
  "root": 3172, "hops": 3, "generated_at": "...",
  "nodes": [{"switch_id": 111, "name": "...", "ip_address": "…",
             "hops_from_root": 0, "collected_at": "...", "confidence": "high|low|orphan"}],
  "edges": [{"a_switch": 111, "a_port": "GE0/0/24",
             "b_switch": 406, "b_port": "GE0/0/1",
             "collected_at": "...", "tree": true}]
}
```
- 边标签（R4）：`a_port ↔ b_port`；页面悬停可加台名/IP。
- **端口名缺失的约定（必写进契约）**：实测只有 83% 的匹配行能取到本端口名。取不到时**边照样画**，标签退化为 `— ↔ b_port` 或 `?`，并在悬停里说明「本端接口未采到」，**不许因为标签缺就丢边或丢节点**——那会把「采不到」伪装成「没有链路」。
- 节点文本（R4）：`name` 第一行、`ip_address` 第二行（vis-network label 支持 `\n`）。

### 5.3 页面
- 新页面「拓扑」：交换机下拉/搜索选 root → 画布渲染；点击节点换根；右上「导出 Visio」按钮。
- vis-network `layout.hierarchical: {direction:'UD', sortMethod:'directed'}`，`physics:false`（坐标由后端给初值）。

### 5.4 Visio 导出（R3）
- 模板 `vendor/visio/topology-template.vsdx`：含**交换机 master**（矩形，文本两行）与**连接线 master**（带文本）。一次人工制作（或最小 vsdx 脚本生成，见 PoC）。
- 后端按 BFS 层级算坐标（y=层深×间距，x=层内序），`Shape.copy()` 出节点、设文本；边用连接线 API 或复制连接线 master 后设 `text=a_port ↔ b_port`。
- 页面与导出共用同一份坐标/文本计算函数，**禁止两套实现**。

### 5.5 接口
| 接口 | 说明 |
|---|---|
| `GET /api/v1/topology?root={switch_id}&hops=N` | 只读推导，返回 §5.2 JSON |
| `GET /api/v1/topology/export.vsdx?root=&hops=` | 出 `.vsdx` 文件流（`Content-Disposition`） |
| （后补）`GET /api/v1/topology/export.drawio` | 兜底格式 |

只读接口，不碰设备、不写库；走会话鉴权即可，不进 §8.3 对外清单（一期口径）。

---

## 六、风险与 PoC 挂账

| # | 风险 | 处置 |
|---|---|---|
| P-1 | **vsdx 连接线能力官方自述 incomplete**（changelog 0.5.4 原文：*Added better (but still incomplete) support for adding connectors between shapes*） | **开工先做 PoC**：模板 + 10 节点 9 边导出，Visio 打开验证连线/文本/可编辑。实现开工时按 AGENTS 补进 §十五 PoC 清单。**风险已可定位、不必只靠试**：0.5.17 修的是 *adding multiple connectors to a vsdx with **no existing master files/rels***，即坑集中在「模板里没有连接线 master」——所以**模板必须预置连接线 master**，这条当硬约束写进模板要求；同时 0.6.1 自身只是改内存解压，说明该模块仍在活跃修补，PoC 不可省。仍不过则退 drawio XML 兜底 |
| P-2 | 模板 .vsdx 的来源 | 两条路：① 有 Visio 的环境人工做一次（推荐，master 图形好看）；② 脚本生成最小 vsdx（OPC zip 手写 XML）。PoC 一并验 |
| P-3 | LLDP 还原率 | §十二/§15.5 已定「尽力而为」；孤儿虚线 + 采集时间标注是既定缓解。**不承诺 100% 还原** |
| P-4 | 邻居匹配率 | `matched_switch_id` 按 `remote_sys_name` 匹配，10-20 留档有「406 侧邻居没匹配上台账」个案——拓扑页对未匹配行展示为孤儿，不静默丢弃 |
| P-5 | 依赖锁定 | vis-network UMD 与 **vsdx 及其传递依赖**都要进 `vendor/`（npm tgz / wheels），锁版本；**X6 的恶意版本事件是前车之鉴**，第三方包一律锁哈希口径照 §1.6 既有做法。**实测 `vendor/wheels` 里现在一个都没有**：vsdx 需要补 `vsdx` + `Jinja2` + `MarkupSafe` + `deprecation` **共 4 个轮子**（`requires_dist` 原文为 `["Jinja2","deprecation"]`，Jinja2 自身依赖 MarkupSafe），只写「vsdx 的 wheel」会漏装 |
| P-6 | 服务旧代码问题（10-28 评估 §六-2） | 新功能上线前先解决服务常驻 + 代码刷新，否则页面看不到新功能 |

## 七、工作量粗估（1 人）

| 项 | 估 |
|---|---|
| topology_service + 接口 + 单测 | 1–1.5 天 |
| 前端拓扑页（含换根/标签/导出按钮） | 1–1.5 天 |
| vsdx PoC + 模板 + 导出管线 | 1–2 天（PoC 不过则 +1 天走兜底） |
| 留档/回写/回归 | 0.5 天 |
| 合计 | **3.5–5.5 人日**（三期「LLDP 拓扑展示」的主体） |
