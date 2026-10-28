# 核验记录 — 拓扑图生成与 Visio 导出评估（2026-10-28）

> **核验对象**：本目录 `NetPulse 拓扑图生成与 Visio 导出技术评估 2026-10-28.md` 及 V7 §二十四 / §1.6 回写。
> **核验窗口**：2026-10-28 09:07–09:12。**只读**：未连设备、未改库结构、未写实现代码。
> **方法**：① 文档里每条可验证的硬事实回代码/库内实查；② 文献类结论回一手页面复核（不采信原稿转述）；③ 图形态按库内真实数据重算。

---

## 一、核验结论

**技术栈推荐站得住，不需要推翻**——vis-network、vsdx 两条选型的许可、能力、版本全部对上了一手材料，四条硬要求也都能落到具体 API 上。

但原稿有 **1 处数字错、1 处结论说过头、2 处落地细节缺失、1 处 V7 内部表述打架**。其中「结论说过头」这条最要紧：它会让第一版拓扑上线时被误判成功能故障。

| 类别 | 数量 | 处置 |
|---|---|---|
| 确认无误 | 13 项 | 无需改动 |
| 事实错误（已改） | 3 项 | 171→170、行号 845→848、vsdx 实为 4 个轮子 |
| 结论收口（已改） | 2 项 | 「数据层基本齐」→ 附 §2.1 图形态实测；R4 边标签 83% 补缺失约定 |
| 落地约束（已补） | 2 项 | vis-network 必须取 `./standalone`；`.cjs` 无 MIME 映射需改名 |
| V7 内部矛盾（已补限定） | 1 项 | §8.x「Vis-network 不在这一期」与 §二十四 打架 |

---

## 二、确认无误（逐项回原文）

### 2.1 代码与库内事实

| 原稿断言 | 复核结果 |
|---|---|
| `LldpNeighbor` 在 `models.py:334` | ✅ 334 行，字段 `remote_port_id` / `remote_sys_name` / `matched_switch_id` / `collected_at` 全在 |
| 唯一键 `(switch_id, local_port_ifindex, remote_chassis_id)` | ✅ `uq_lldp_neighbor` 三列一致 |
| `switches.ip_address` 在 `models.py:87`，唯一非空 | ✅ `nullable=False, unique=True` |
| `trunk_path` 有 `MAX_HOPS=8`、`FRESH=60min`、`edges=(src,dst,collected_at)` | ✅ 17/18 行常量；23 行 docstring 原文；34 行解包 `for src, dst, collected_at in edges` |
| `trunk_path` 无生产调用方 | ✅ 模块 docstring 自述「现在是**没有生产调用方**的模块」，全仓 grep 确认无引用 |
| `vendor/npm` 只有 `vue-3.5.43` + `element-plus-2.14.7` | ✅ 两个 tgz，无其他 |
| `vendor/wheels` 存在（wheel 进这里的口径成立） | ✅ 目录存在且已装 FastAPI/pysnmp 等全套轮子 |
| venv 为 Python 3.14 | ✅ 3.14.5 |
| V7 §二十四 已新增、§1.6 补三行、自写范围已更新 | ✅ 三处全部落盘（§1.6 在 126/127/128 行） |
| CHANGELOG 记 `2026-10-28 08:55:00` | ✅ |
| AGENTS「表内没有但功能相关的成熟项目补进 §1.6」这条规则真实存在 | ✅ `AGENTS.md:69` |

### 2.2 文献类结论（一手复核，非转述）

| 原稿断言 | 复核结果 |
|---|---|
| vis-network 许可 `Apache-2.0 OR MIT` | ✅ `package.json` 原文 `"license": "(Apache-2.0 OR MIT)"`，逐字吻合 |
| vsdx BSD、0.6.1、2026-01-04 发布、依赖 Jinja2 + deprecation、classifier 到 3.14 | ✅ 五项全对。PyPI `requires_dist` 原文 `["Jinja2","deprecation"]`；Key dates 原文「Released: Jan 4, 2026」；`License: BSD License` |
| vsdx 连接线「incomplete」的自述 | ✅ changelog 0.5.4 逐字为 *"Added better (but still incomplete) support for adding connectors between shapes"* |
| Netdisco 默认只显示 parent + 一跳邻居；`Neighbor Hops` 控制推几跳；`Neighbor Cloud` 显示从 parent 可达全部；位置可保存恢复；>1000 台隐藏部分选项 | ✅ 五条全部在 wiki `Network-Map` 原文中逐字可查 |
| SolarWinds NTM 导出 Visio 未获一手，不作依据 | ✅ 处理正确，未把未核当已核 |

---

## 三、发现的问题

### F1 数字错：LLDP 不是 171 行，是 170 行〔已改〕

原稿两处写「171 行」。实查 `select count(*) from lldp_neighbors` = **170**。差 1 不影响结论，但这是评估正文里唯一的可证伪数字，留在那里会削弱其余判断的可信度。

### F2 「数据层基本齐」说过头了——图是 5 个碎片，不是一张网〔已改，新增 §2.1〕

这是本次核验最重要的一条。按库内数据重算：

- 77 台交换机、136 条已匹配 LLDP 行、**去重后只有 72 条无向边**。77 个节点要连通至少需 76 条边——**数学上就必然是多分量**。
- 实测 **5 个连通分量：49 + 24 + 2 + 1 + 1**。
- 度数分布 `0→2、1→47、2→14、3→8、5→2、7→1、8→2、12→1`：**47 台是叶子**（只有 1 个邻居）。

对功能的三点直接影响，原稿一条都没说：

1. **R1 的真实产出是「最大 49 台的子图」**，不是「全网拓扑」。用户若在分量 2 里选根，只能看到 24 台；选 `362` 或 `818`，画布上只有 1 个节点。
2. **从叶子（47 台里任一台）起根时，层级树会拉成一条长链**，不是扇面。这是 vis-network `sortMethod:'directed'` 的正常结果，但会被当成「布局坏了」。
3. `362`（8.10|Security）和 `818`（8.2|Router）各自上报了 1 条 LLDP，但**对端一台都没匹配上台账** → 零度孤立。另有 `851`/`853`/`2876` 自身 0 行、只靠邻居反指入图（3/7/2 条），**永远不能作为根展开新边**。

原稿 P-4 其实提到了「匹配不上台账」的现象，但只当成个案；实际它已经吃掉 2 台。**如果不先在页面/文档里把这层预期讲清，第一版拓扑必然被当成功能故障报上来。**

### F3 R4 边标签实际完整率 83%，不是「顺手就有」〔已改，补缺失约定〕

原稿把 `switch_ports` 当「边的本端接口名」直接取，把 R4 当成已满足。实测 136 条已匹配行里，**只有 114 条能 join 到口名（83%）**，剩 22 条 `local_port_ifindex` 为空或对不上（`local_port_ifindex` 非空仅 146/170）。

所以「连线上包含上下联接口信息」这条硬要求在真实数据上**最多只能做到 83%**。已在 §5.2 补硬约定：**标签缺了边照画，退化为 `— ↔ b_port` 并在悬停说明「本端接口未采到」，不许因标签缺就丢边或丢节点**——否则会把「采不到」伪装成「没有链路」，这在准入产品里是错的。

### F4 vis-network 有两个方案没写的落地坑〔已补 §四附注〕

核 `package.json` 原文发现：

1. **主入口需要 6 个 peerDependencies**：`@egjs/hammerjs`、`component-emitter`、`keycharm`、`uuid`、`vis-data`、`vis-util`。`main` 指向 `./peer/umd/vis-network.cjs`（peer 构建）。原稿写了「standalone UMD 免构建」方向是对的，但**没说清必须走 `exports["./standalone"]`**——照默认入口 `<script>` 引进来，无构建前端会直接报 `hammerjs is not defined`。
2. **standalone 的物理文件名是 `.cjs`**：`exports` 把 `./standalone/umd/vis-network.min.js` 解析到 `vis-network.min.cjs`。实测本机 Python `mimetypes.guess_type('a.cjs')` → `(None, None)`（连 `a.js` 都只给 `text/plain`），FastAPI `StaticFiles` 会以 `text/plain` 发送。现有 `vue.global.prod.js` 同样如此且能跑（响应无 `nosniff`，浏览器嗅探执行），但那是**靠运气**。落地时应重命名成 `.js` 放进 `frontend/static/vendor/`，与现有命名惯例一致。

> **⚠️ 二次复核已撤回本条**（见 §七）：tgz 内 `standalone/umd/vis-network.min.js` 实体存在（653,617 B），无需改名。以下 §七 N1–N7 与上文 F1–F8 以 §七 为准。

### F5 vsdx 要补 4 个轮子，不是 1 个〔已改〕

原稿写「vsdx 的 wheel 进 `vendor/wheels`」。实测 `vendor/wheels` 里 **vsdx / Jinja2 / MarkupSafe / deprecation 一个都没有**。`requires_dist` 原文 `["Jinja2","deprecation"]`，Jinja2 自身依赖 MarkupSafe → 离线装需要 **4 个轮子**。`backend/requirements.txt` 只锁直接依赖（23 行，注释写明「传递依赖的轮子在 ../vendor/wheels」），所以 vsdx 要加进 requirements.txt，另三个只进 wheels。

### F6 V7 §8.x 与 §二十四 打架〔已补限定〕

`V7:4019` 原文：「静态页面在 `frontend/static`，Vue 3.5.43 与 Element Plus 2.14.7 用各自锁定包里的浏览器构建。**Vis-network 不在这一期。**」

§二十四 现在把 vis-network 定为拓扑页选型。两句单独看都不错（拓扑是三期），但并排读会让后人以为「vis-network 被否了」。已改为明确指向：「它只用于 §二十四 三期拓扑页；二期页面仍然只用 Vue + Element Plus，不要因为 §二十四 的选型提前把它引进来。」

### F7 行号引用已失效〔已改〕〔低危〕

原稿写「§三 技术栈行 | V7:845」。因为 §1.6 补了 3 行（在 845 之前），当前实际在 **848**。写入时刻的 845 没错，但正文留着硬行号会误导。已改成带位移说明的写法。

### F8 P-1 的风险其实可以定位到具体原因〔已改，降一档〕

原稿把 vsdx 连接线只当「官方说不完整，所以要做 PoC」。查全 changelog 后有更精确的结论：

- `0.5.17` 修的是 *"Fix bug with adding multiple connectors to a vsdx with **no existing master files/rels**"* → **坑集中在「模板里没有连接线 master」这个条件**。
- `0.4.19` 起就有「correctly position new connector shapes between 'from' and 'to' shapes」；`0.5.5` 加了 `Shape.set_start_and_finish()`。
- `0.6.1` 自身只改「解压到内存而非工作目录」——说明该模块仍在活跃修补。

所以 P-1 的处置可以从「先试试看」升级为硬约束：**模板必须预置连接线 master**。PoC 仍要做（模块活跃修补，不能凭 changelog 断定），但不确定性降了一档。

---

## 四、本次改动清单

| 文件 | 改了什么 |
|---|---|
| `NetPulse 拓扑图生成与 Visio 导出技术评估 2026-10-28.md` | ① 「数据层基本齐」改为量化结论 + 新增 §2.1「图形态实测」表；② 171→170；③ `switch_ports` 行补 83%；④ §5.2 补「端口名缺失约定」；⑤ 新增「§四附注：vis-network 两条硬约束」；⑥ P-1 补 0.5.17 证据并升级为硬约束；⑦ P-5 补 4 个轮子；⑧ 行号 845→848 加位移说明 |
| `NetPulse 轻量级网络准入产品设计与技术方案 V7.md` | §8.x（4019 行）给「Vis-network 不在这一期」补限定，指向 §二十四、禁止提前引入 |
| `CHANGELOG.md` | 一条（2026-10-28 09:12:25） |

**未改**：技术栈结论本身（vis-network / vsdx / 不用 X6 / 不用手写 VDX / 3.5–5.5 人日）——核验后维持，没有推翻依据。

---

## 五、仍未核（保持挂账，别当成已核）

1. **vsdx 在 Python 3.14 上实跑**——classifier 到 3.14（0.5.21 明确「Add support for Python 3.14」），但没装没跑。PoC 一并验。
2. **drawio → vsdx 的实际转换质量**——兜底路径，未核。
3. **netbox-topology-views 的 LICENSE 正文**——只借语义不拷码，风险低。
4. **SolarWinds NTM 的 Visio 导出**——仍无一手，维持「不猜、不作依据」。
5. **vis-network 具体版本号**——`master` 的 `package.json` 里 `version` 是 `0.0.0-no-version`（semantic-release 占位），实际发布版本要等 vendor 落包时以 tgz 内 `package.json` 为准。

---

## 七、二次复核修正（2026-10-28 09:17–09:35）

> 二次复核的完整结论见 `NetPulse 拓扑功能最终开发计划 2026-10-28.md`。本节只记**对上文 F1–F8 的更正**。

### ★ F4-2 撤回：`.cjs` 改名是不必要的

上文 F4-2 说「standalone 的物理文件名是 `.cjs`，落地时须重命名成 `.js`」。**这条错了。**

实拉 `vis-network-10.1.4.tgz` 后，`package/standalone/umd/` 下同时存在：

| 文件 | 字节数 |
|---|---|
| `vis-network.min.js` | **653,617** ← 直接用这个 |
| `vis-network.min.cjs` | 653,618 |
| `vis-network.js` | 1,609,539 |
| `vis-network.cjs` | 1,609,540 |

`vis-network.min.js` 头注 `@version 10.1.4`、`@date 2026-10-27`，UMD 收尾 `});`，是**标准自包含 UMD 包**。`package.json` 的 `exports` 把 `.js` 名映射到 `.cjs` 文件是给打包器用的，**不影响直接 `<script src>` 引用 `.js` 实体**。

→ **「必须改名」取消，「MIME 坑」降级为不适用。** 落地时直接取 `standalone/umd/vis-network.min.js` 放 `frontend/static/vendor/vis-network.min.js` 即可。

（F4-1「必须走 `./standalone`、主入口有 6 个 peerDeps」**仍然成立**，未撤回。）

### F5 修正：离线轮子是 5 个，不是 4 个

上文 F5 说「vsdx / Jinja2 / MarkupSafe / deprecation 共 4 个轮子」。**漏了一个。**

实装（`pip install --target`）后 `importlib.metadata` 实测：

```
vsdx==0.6.1        requires=['Jinja2', 'deprecation']
deprecation==2.1.0 requires=['packaging']      ← 传递依赖，漏了
Jinja2==3.1.6      requires=['MarkupSafe>=2.0']
MarkupSafe==3.0.4  requires=None
packaging==26.3    requires=None
```

→ **5 个轮子**：vsdx / Jinja2 / MarkupSafe / deprecation / **packaging**。`requirements.txt` 仍只加 `vsdx==0.6.1`（该文件只锁直接依赖）。

### 新增三条（上文未覆盖）

| # | 发现 | 影响 |
|---|---|---|
| N1 | **vsdx 0.6.1 在 Python 3.14.5 上实装成功** | 原「未核清单」第 1 项可划掉大半 |
| N2 | **连接线 PoC 程序侧通过**：10 节点 9 边导出，回读 9/9 有 Connect 胶点（`<ns0:Connect FromSheet=… FromCell="EndX" ToSheet=… ToCell="PinX">`），节点/边文本齐全，masters 自动补入 | **P-1 降级**；路径定死为 `Connect.create(page, from_shape, to_shape)`。产物 `poc_topology_10n9e.vsdx` |
| N3 | **库自带 `Media().rectangle` / `Media().straight_connector`**，会自动把 master 补进目标文件 | **P-2 消解**，不必再手工做 .vsdx 模板 |
| N4 | **库内约 20 处裸 `print()`**（`geometry.py` 的 `set_move_to`/`set_line_to`/`x_cell`/`y_cell`、`connectors.py:124`、`shapes.py:339/362` 等活跃路径） | 导出会向 stdout 刷调试行，**必须 `contextlib.redirect_stdout` 压制**（计划 D2 / 门禁 G4） |
| N5 | **`vsdx.Media()` 跨盘抛异常**：`media.py:12` 用 `os.path.relpath(__file__)`，包在 C: 而 cwd 在 D: 时 `ValueError: path is on mount 'C', start on mount 'D'` | 生产同盘不受影响；记为已知限制（P-8） |
| N6 | **`httpapi.py` 56 条路由里无任何文件流/下载路由**（`Content-Disposition`/`StreamingResponse`/`FileResponse` 零命中） | 导出接口是本仓库首例该模式，按新首例做并补接口测试（P-9） |
| N7 | **vis-network 版本号 = 10.1.4**（`dist-tags.latest`，tgz 构建日 2026-10-27） | 原「未核清单」第 5 项划掉 |

### 仍未核（二次复核后仍然挂着）

1. **人工用 Visio 打开导出文件**——程序侧已过（胶点/文本/结构均在），但「Visio 真的打得开、形状可编辑」只有人能确认。列为门禁 G2。
2. drawio → vsdx 转换质量（兜底路径）。
3. netbox-topology-views LICENSE 正文（只借语义不拷码，风险低）。
4. SolarWinds NTM 的 Visio 导出一手（维持不猜）。


```bash
# 1) 代码侧事实
grep -n "class LldpNeighbor" -A 20 backend/netpulse/models.py
grep -n "MAX_HOPS\|FRESH" backend/netpulse/trunk_path.py
ls vendor/npm && ls vendor/wheels | grep -iE "vsdx|jinja|markupsafe|deprecation"

# 2) MIME 坑
backend/.venv/Scripts/python.exe -c "import mimetypes;print(mimetypes.guess_type('a.cjs'))"

# 3) 图形态（需达梦在线，只读）
backend/.venv/Scripts/python.exe -c "..."   # 见本次核验脚本：计数→建去重无向边→并查集求分量→度数分布→join switch_ports
```
