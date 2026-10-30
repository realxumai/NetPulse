# 2026-10-30 拓扑导出模具化 + 版面人工校准（PoC 与实施留档）

对应计划：2026-10-30 与用户对定的《拓扑 Visio 导出模具化 + 版面人工校准闭环（V7 §二十四 增量）》。
结论与判据以 V7 §二十四 的回写为准；本目录是过程留档，可清理（清理前确认 V7/CHANGELOG 已记）。

## 验证目的

1. 导出的 `.vsdx` 能否用参考文件（仓库根 `工控网拓扑.vsdx`）的**同一套微软「基本网络图」模具**
   替掉现在的「矩形 + 直线」，在 Visio 里观感基本一致。
2. 版面能否打通「导出 → 人工在 Visio 整理 → 上传回写 → 后续导出按校准版面出图」闭环。

## 环境与材料

- 参考文件：仓库根 `工控网拓扑.vsdx`（142,489 B，16 个 master：交换机×62 实例、服务器×15、
  虚拟服务器×8、防火墙×5、路由器×3、通信链路×1、动态连接线×92；页面 47×34 英寸；
  胶接公式 `_XFTRIGGER(Sheet.N!EventXFMod)` + `_WALKGLUE`，`ConLineRouteExt=2` 直角路由；
  配色全主题继承）。**文件含真实 IP 与设备名，属敏感材料，不提交、不外发。**
- `vsdx==0.6.1`（vendor 锁定版）；PoC 脚本 `poc_mold_export.py`，运行：
  `backend/.venv/bin/python test/2026-10-30-topology-mold/poc_mold_export.py`

## T0 PoC 结论（2026-10-30，PASS）

1. **`Shape.copy()` 把 Switch 组实例复制到清空页成立**：master 引用（`Master='2'`）原样保留，
   组内子形状 ID 由库自动重映射，文本/坐标可设（`192.0.2.1|node-A` 等假数据复读一致）。
2. **手写胶接成立**：复制 Dynamic connector 实例 → 正则改写 `BegTrigger`/`EndTrigger` 的
   `F`（`Sheet\.\d+!` → 目标新形状 ID）→ 写两条 `<Connect>` 行（`BeginX/FromPart=9`、
   `EndX/FromPart=12`）。复读公式精确指向复制后的新 ID（`Sheet.1!`/`Sheet.7!` 等）。
   **不走库的 `Connect.create()`**——它写死用自带模板的直线连接线，对已有模具的文件会
   落进带 `todo` 的坏分支（源码 `connectors.py` L34-78 实读确认）。
3. **包结构合法**：`_sanitize_package()` + `package_problems()` 全过；Connect 行数 4
   （两根线 × 两端）符合预期。
4. **无泄漏**：产物中不含参考文件的真实 IP / 设备名样本。
5. **连线两变体**：A=几何段原样保留（靠 `_WALKGLUE` 重算）、B=几何段重写成两点直线。
   两者结构都合法；**初显哪个正确由 G2 人工门禁在 Visio 2016 里定**（推测 B 更稳：
   A 携带来源线的旧折线缓存，Visio 交互前可能显示旧路径）。
6. **兜底路线未启用**：原计划 B 路（完全手写 shape XML）不需要。

## T1 模板产物

- `backend/netpulse/templates/topology-template.vsdx` —— 由 `build_template.py` 从参考文件
  一次性生成：单页、只留 1 个清空文本的 Switch 实例 + 1 个 Dynamic connector 实例（作
  运行时复制的「调色板」来源，渲染时先取引用再清页）、全部 16 个 master 保留、
  `docProps/thumbnail.emf` 与真实数据清除。合规注记：模具来自微软 Visio 内置模具，
  内部部署使用。

## 未做 / 门禁

- **G2 人工门禁未做**：需要 Visio 2016 实际打开 PoC 产物（`/tmp/poc_mold_export.vsdx`）与
  参考文件并排比对：节点模具观感、连线直角路由、拖动节点连线跟随、变体 A/B 初显。
- 坐标回写闭环（T3–T6）见计划；实施完成后在本文件补执行记录。
