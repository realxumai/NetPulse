# 2026-10-26-w3-3-whitelist-seed — W3-3 白名单种子工作计划留档

## 本目录是什么

存放 **W3-3 白名单种子的执行计划**，不是设备验证产物，也不是规格。

| 文件 | 内容 |
|---|---|
| `NetPulse W3-3 白名单种子工作计划 2026-10-26.md` | 目标、现状事实（代码证据）、候选判据 S1–S5、关键约束、Step 0–5 步骤与验收、风险回退、待定参数 |

## 验证目的 / 设备信息

**不适用**。本目录当前**没有探针、没有真机动作**，全部结论来自只读代码核对（2026-10-26 09:25–09:33）：

- `backend/netpulse/collect_store.py`（白名单集合读取口径）
- `backend/netpulse/settlement.py`（`mac not in allowed` 判定）
- `backend/netpulse/services.py`（`create_manual_whitelist` / `create_whitelist` / `list_whitelists` / `set_*_whitelist_status`）
- `backend/netpulse/models.py`（`Whitelist` / `WhitelistBinding` / `DeviceLedger` / `DetectionEvent` / `DeviceLocationHistory` / `SwitchPort`）
- `backend/netpulse/checks.py`（`require_chars` 对 None 放行）
- `backend/netpulse/mac.py`（`normalize_mac` 小写冒号格式）

关键事实（都当场核对，不是推算）：
- 白名单判定只认 `whitelists` 表 `status=active + bind_type=global + 未过期`；`whitelist_bindings` 表存在但**两个创建入口都 `400 bindings`**。
- 台账 `device_ledger` 四个可选字段（device_name/device_type/department/owner）**允许为 None**，不会挡批量建。
- `device_ledger.is_authorized` 是**死字段**（白名单判定不读它），导出仅展示、不筛。
- 数据窗口约 7 天（10-19 首采 → 10-26），`N` 取值受此限制，默认 3。

## 是否已回写 V7

**未回写，也暂不需要**——本文件是执行计划：

| 内容 | 状态 |
|---|---|
| 候选判据 S1–S5 与 Step 0–5 步骤 | 计划层，V7 白名单章节未变 |
| `is_authorized` 是死字段这一事实 | 执行 Step 0 时若确认，按 AGENTS 回写 V7 白名单章节并记 `CHANGELOG.md` |
| 待定参数 N / S4 / S5 档位 | 拍板后回写 V7 与 `CHANGELOG.md` |

## 清理条件

满足以下任一条即可删本目录（先确认结论已落权威位置）：

1. Step 0–5 全部完成，且候选判据、N 取值、导入口径已回写 V7 + `CHANGELOG.md`；
2. 本计划被更新的 W3-3 计划取代。

## 本次处理记录（2026-10-26 09:55:11）

**用户直接提供 917 条 MAC 名单**（改为「用户名单优先 + 机器兜数据错误」的路径，比原计划的「机器导出→人工勾选」更高效）。

处理链路：`917 原始 → 1 条格式非法 → 916 有效 → 去重合并 6 条 → 910 唯一 MAC`。

| 分类 | 条数 | 处置 |
|---|---|---|
| A 可直接建（台账在 + 绑 user 口） | 293 | **已建，白名单 0 → 293**（source=manual，审计 293 条） |
| D 台账未定位 | 366 | 待定，见下 |
| C 台账查无 | 242 | 待用户确认 |
| D 非 user 口 | 9 | 待用户确认（含 1 条全零 MAC `00:00:00:00:b5:04`） |
| B 已存在 | 0 | — |

**格式非法 1 条**：`30of-0e00-2230`（第 384 行，`30of` 含字母 o，疑似应为 `300f`）。

**366 条「未定位」的成因已查实（重要）**：
- `detection_events` 里这 366 条**全部是 `mac_flap`，unauthorized 0 条**；`device_location_history` 全是 `appear`、带 switch_id 的 0 条。
- 根因：**59 个 `role=unknown` 且 `link_type=trunk` 的口**，`mac_count` 高达 193–338（明显是上联/级联口，学会了整栋楼的 MAC）。判定层 `settlement._non_uplink` 只排除 `role in ('uplink','downlink')`，**这 59 个口漏网** → 同一 MAC 同时出现在终端 access 口与未标上联口 → 跨台 → 判 `mac_flap` → 不定位。
- **结论：用户「access 口优先」的直觉方向正确，但当前实现不是「排序」问题，而是「排除规则覆盖不全」**——把 59 个口标成 `uplink`（或让判定层按 trunk+高 mac_count 识别上联口）才能定位，单纯调整 access/uplink 优先级无效。
- 清单：`unknown_trunk_ports.csv`（59 口 / 32 台）。

**产出文件**：`user_macs_raw.txt`、`compare_macs.py`、`compare_detail.csv`（910 行）、`buildable.csv`（293）、`to_confirm.csv`（251）、`format_invalid.csv`（1）、`c_oui_group.csv`、`unknown_trunk_ports.csv`、`import_whitelist.py`、`verify_and_analyze.py`、`q_port_roles.py`、`export_trunk_unknown.py`。

## 标注 59 口后的定位验证（2026-10-26 10:28:36）

**前提**：用户重新标注 59 个口 → 核对 **56 个已改（24 uplink / 32 downlink）、3 个仍 unknown（mac_count=0）**。采集前 366 条仍全部未定位（ledger 是旧值）。

**两轮实测（同一批 366 条）**：

| 轮次 | 锁模式 | 采集成功 | 366 条定位 |
|---|---|---|---|
| 1 | redis（默认） | 59/77（15 台 `per-host lock renew failed` 被丢） | 187 |
| 2 | `NETPULSE_HOST_LOCK=memory` | 76/77（仅 2797 `partial_walk`） | **241（66%）** |

**结论**：
1. **标上联口角色有效**：0 → 241/366。定位率受采集完整率直接影响（15 台一丢，66% 掉到 51%）。
2. **剩余 125 条已排除「上联口误标」**：`role=user/trusted` 且 `mac_count>=20` 的口为 0。这 125 条仍 `mac_flap`，OUI 集中 `bc:5e:33`(60) / `e0:ca:3c`(24) / `24:32:ae`(16) / `24:97:ed`(9)，指向真环路 / 非网管交换机一拖多 / 无线漫游。
3. **Redis 时钟跳变再次暴露**：默认 redis 锁模式一轮丢 15 台。单副本建议 `NETPULSE_HOST_LOCK=memory` 或修 NTP。

**产出**：`relocate_redis_mode.csv`（第 1 轮）、`relocate_after.csv`（第 2 轮）、`run_and_check.py`、`analyze_unlocated.py`、`q_mislabel.py`、`q_check_roles.py`。**V7 §4.5 已回写**（2026-10-26 10:28:36）。

## 白名单页改造成查询列表（2026-10-26 13:58）

**需求**：把白名单页从「一屏滚 293 条」改成常规数据查询列表——上方查询条件、表头点正/反排序、序号列、分页。

**设计取舍**：
1. **全部在前端做**（`whiteFiltered` → `whiteRowsSorted` → `whiteRows`），不新增查询接口。几百条时本地筛切零延迟；服务端分页会变成每敲一个字回后端一次。代价是「筛选只作用于已载入部分」→ 撞上限必须告警（`whiteTruncated`）。
2. **三步顺序不可换**：先筛 → 再对**全集**排序 → 最后切页。先切页再排 = 只排当前页，翻页重排（「点表头没反应」的经典成因）。列上 `sortable="custom"`，不交给 el-table。
3. **`sort-orders` 只两态**，取消排序只走「重置」（第三态回入库序，与「取消=重置」冲突）。
4. **页码写进可写 `computed` + 夹子**：停用一条/改页长会让 page 越过总页数，越界页渲染成空表 → 看着像数据丢了。
5. **序号跨页连续**（第 2 页从 51 起）。
6. 后端 `limit` 夹 `1..5000`，非整数 `422`；服务层默认 1000 → 5000 抽常量。

**验证手段（本次新增，值得复用）**：`test_whitelist_list.js` 用最小 Vue 桩（`ref` 直通、`computed` 每次重算、`watch` 快照+手动 flush、`createApp` 捕获 options 后直接调 `setup()`）**加载线上 `app.js`**，对返回的绑定做 30 项断言。**不复制逻辑**——复制一份单独测只能证明副本对，证明不了线上那份对。踩过的坑：`whiteRowsSorted` 没导出给模板，测试要走模板真正消费的 `whiteRows`（临时放大页长让第 1 页装下全集）。

**结果**：30/30 通过；后端单测 **587 → 588 全绿**；真实 293 条数据下接口实测（默认 293 / limit=20 等于全量前 20 / 0 夹 1 / 999999 夹 5000 / abc→422 / 未登录 401）；页面 16 字段齐全、293 条全部有位置。
**无头浏览器不可用**：Edge `--headless --dump-dom` 在本机输出 0 字节（同 `wsl.exe` 被安全策略限制），所以页面级验证改用「真实 JS 逻辑 + Vue 模板编译 + HTML 闭合 + 标识符导出」四道静态/半动态检查，不依赖真实浏览器。

## 白名单页去掉重复标题（2026-10-26 14:22）

**现象**：页头 `h2` 写「白名单」，卡片标题栏又写一遍「白名单」，两个同名标题上下叠着。

**用意复核**：卡头当初是为放「加入白名单」按钮才留下的，标题是顺手写的。这页只有一张卡，卡头既不区分区块、也不带计数（计数在分页条），删掉不丢信息。上一轮「挂页头会被读成整页开关」的顾虑只有一张卡时不成立；`.page-head` 本来就是 `space-between` 两栏，右槽一直空着，正是留给页面级动作的。

**做法**：按钮 → 页头右侧（`.page-action` + `v-if` 收窄到白名单页）；删 `<template #header>` 与 `.card-head`；卡片直接从查询条件开始。空表仍能入库（按钮在页头，不在 `v-else` 里）。其余页面卡头带计数，不动。

**窄屏坑**：`width: 100%` 与 `align-self: stretch` 实测同宽（`el-button` 自带 `border-box`），选 stretch——拉伸不经过盒模型。用无头浏览器量出来的值：`btn 456.0px [24.0..480.0] | head 456.0px | viewport 504 | box border-box | alignSelf stretch`。

**新增校验**：`check_page_structure.js`（8 项）——标签闭合、白名单区块无 `#header` / `.card-head` 残留、`openWhiteAdd` 全模板只绑一次且落在 `.page-head` 内、空表入口仍在。改嵌套结构时最容易漏删一个 `</template>` 或把事件绑丢，这类断言比截图稳。

**⚠ 更正上文「无头浏览器不可用」那条**：`--dump-dom` 确实输出 0 字节，但 **`--headless=new --screenshot` 可用**，配 `--hide-scrollbars --window-size=W,H --user-data-dir=<独立目录>` 就能出图。注意两点：① 截图宽高跟 `--window-size` 不完全一致（实测 CSS viewport 比给的 430 宽，量到 504），**不要凭截图目测像素宽度**，要量就往页面里插一个显示 `getBoundingClientRect()` 的探针；② 必须每次换独立 `--user-data-dir`，否则可能拿到上一轮的渲染。截图前页面需要登录态，所以只适合做「离线版式样张」（把目标区块的静态结构放进临时页，引用线上 `app.css` 与 `vendor/`），不适合直接截登录后的真实页面。

## 白名单列表加「IP 地址」列（2026-10-26 14:35）

**需求**：数据列表加 IP 地址。

**关键决定——不加列、现查台账**：IP 在 `device_ledger.ip_address`，随 `list_whitelists` 已有的 `LEFT JOIN` 一起取。白名单上存副本会与台账分叉（同「所在交换机 IP / 端口」的处理）。

**顺带补两个凭据字段**：`ip_source`（`snmp` = ARP 采自终端所在交换机；`l3_reverse` = 从别的三层交换机 ARP 反查，地址可能已漂走）+ `ip_observed_at`，做成 `title` 悬浮提示。**IP 的可信度不是均质的**，看到怪 IP 时这是判断依据；放悬浮是因为绝大多数行不需要看，多一列只是挤。

**真实数据**：293 条里 289 条有 IP（`l3_reverse` 286 / `snmp` 3 / 无 4）——现场 98.6% 的行直接能看到地址，这列不是装饰。

**三个容易做错的地方**：
1. **排序必须按段比**（复用 `compareIpText`）。字符串序 `.10 < .100 < .9`，与「按 IP 找邻居」的用法相反。测试专门造了 `.9 / .10 / .100` 三档数据来区分。
2. **搜索语义变了**：加了终端 IP 之后，一段地址可能命中两列中的任一列。原断言「结果里 `last_switch_ip` 必须等于它」是加列前的旧语义，已改成「命中落在两列地址之一」；另加一条用 `.100`（只存在于终端 IP 列）反向验证。
3. **`PATCH` 要挡 `ip_*`**：否则接口能写出一份与台账分叉的 IP。已进 `WHITELIST_IMMUTABLE_FIELDS`，并配 `test_patch_rejects_ip_keys`。

**另一个小坑**：搜索框 340px 装不下新提示（「/ 资产编码」被截半截，看着像输入框坏了），加到 400px。**这类「提示被截断」只能靠截图看，断言测不出来**。

**回归**：页面逻辑 32 → **37**；结构校验 8 → **11**；后端 588 → **590**。

## 敏感信息

无真机 IP、无 SNMP community、无 SSH 口令、无 Token。文中出现的 `switches.id` / `port_ifindex` 属内部标识，不是凭证。候选 CSV 里的 MAC 是产品核心识别键，**不脱敏**（见 `AGENTS.md`）。

## 「IP 地址列看不到」的复盘（2026-10-26 14:41）

**现象**：加了「IP 地址」列后用户刷新仍看不到。

**排查顺序（先证伪，再动手）**：
1. `curl` 线上 `index.html` → 878 行有 `prop="ip_address" label="IP 地址"`；
2. `app.js` → 1154 行 `ipHint`，2122 行已导出（模板引用得到）；
3. 直连库跑 `list_whitelists` → 15/15 条带 `ip_address`，全量 289/293；
4. `netstat` → 8080 只有 1 个实例，不是旧进程；
5. 响应头 → `Cache-Control: no-cache` 已正确。

**结论：服务端与代码都对，问题在浏览器没有去请求新文件。**
`no-cache` 只保证「请求了必须回源校验」，管不了「根本不发请求」——已打开的
标签页、前进/后退、恢复会话都不发请求。这个项目没有构建步骤，`index.html`
与 `app.js` 是两个独立请求、靠全局属性名耦合，**新旧两代混配的表现是整块
列表空白，而不是一句报错**，很容易被误判成后端挂了。

**根治**：`backend/netpulse/httpapi.py` 的 `_ui_index` 接管 `GET /` 与
`/index.html`，把 `"/app.css"` `"/app.js"` 改写成 `?v=<mtime>`。`/vendor/`
不动。

**渲染复核手法（复用）**：复制 `index.html`，在 `<script src="/app.js">`
前插一段 mock `fetch`（`/api/v1/whitelists` 返回 JSON 快照，其余返回空，
`sessionStorage` 塞假 token），访问 `#whitelists` 直接截图——加载的是真实
模板与真实 `app.js`，**不需要账号密码**。产物见
`shots/observed_ip_column.png`。

**回归**：后端 591（+1 `test_index_links_carry_a_file_stamp`）、页面逻辑 37、
结构校验 11，全绿。



## 主机名字段的落地事实（2026-10-26 14:56）

**先查了数据再动手，结论是「只能人工登记」**：

| 事实 | 数值 |
|---|---|
| `device_ledger.hostname` 有值的行 | **0 / 930** |
| 白名单能通过台账拿到 hostname 的 | **0 / 293** |
| `whitelists.device_name` 有值的行 | **0 / 293** |
| 声明不写 hostname 的位置 | `collect_store.py:33`（「由 IP 采集通道与人工维护」） |

终端主机名从交换机 ARP 读不到（ARP 只有 MAC↔IP），要自动拿必须接
DHCP lease / DNS PTR / NetBIOS，三条都没接。**所以 `whitelists.hostname`
是人工字段，不做台账回落**——回落会导致编辑弹窗空框、列表有值。

**与 `device_name` 的区别**（新增单测守这条）：主机名 = 机器自报
（`FIN-PC-003`），设备名 = 运维起的（「三楼财务打印机」）。

**空值留白不加 `—`**：`—` 只给采集观测列用。

**回归**：后端 590 → **592**（+`test_hostname_and_device_name_do_not_overwrite_each_other`
+ 超长断言），页面逻辑 37 → **38**，结构校验 11 → **15**。

**踩坑（同一个坑第二次）**：搜索框提示加一个词后又被截断，400px 时
「资产编码」的「码」被切掉。断言测不出「提示被裁」——文字还在 DOM 里。
**改完提示文案必须截图**，这次改到 440px。

## 按 mac.csv 扩到 910 条 + 补全资产字段（2026-10-26 15:44）

**输入**：`C:\Users\Administrator\Downloads\mac.csv`，**GBK 编码**（`utf-8` 解不开，
位置 3 就有非法字节），917 数据行 × 9 列。列名与白名单人工字段几乎一一对应：
`MAC地址 / 主机名 / 设备名 / 类型 / 设备型号 / 部门 / 位置 / 备注 / 资产编码`。
**没有「使用人(owner)」列**，所以 `owner` 不在本次写入范围内。

**清洗**：

| 项 | 数值 |
|---|---|
| 数据行 | 917 |
| MAC 非法 | **1**（行 385 `30of-0e00-2230`，`o` 疑为 `0`，与上一轮同一行，仍待确认） |
| CSV 内重复 | 6 组（同 MAC 两行，其中一组只有一行带设备名） |
| 唯一 MAC | **910** |

重复的处理：**逐字段取第一个非空**。例：`00:e0:0a:b8:63:86` 行 91 有「工控机」、
行 92 全空 → 合并后设备名 = 工控机。**不要「保留第一行整条」**，那样会白扔字段。

**比对**：293 已存在（正是上一轮 W3-3 那批）/ 617 新增 / 库内有而 CSV 无 **0**。
→ 上一批是这份名单的**真子集**，所以这次不会产生任何「库里多出来的孤儿」。

**「补充」的口径：只填空，不覆盖非空。**
- 293 条共补 **951** 个字段值。
- **冲突 0 条**——`update` 前逐条比过 `before`，没有任何一条已有值会被 CSV 改写。
  所以这条保守规则本次零代价；但**必须保留**，因为下次名单再来时未必这么干净。
- `owner` 一个字没动（293 条仍是 `W3-3 用户名单 2026-10-26`，那是批次标记不是人名）；
  617 条新记录 `owner` 为 `NULL`——CSV 没给就是没给，不编。

**实现**：走 service 层（`create_manual_whitelist` / `update_manual_whitelist`），
单事务提交，失败整体回滚。审计操作者 `asset-import-20261026`，
产生 `whitelist.create` 617 + `whitelist.update` 293，**0 失败**。

**安全含义（务必记住）**：白名单是**准入授权**。这次不是「补资料」，是**把放行
范围从 293 台扩到 910 台**。新进来的 617 台里就包含上一轮统计的
「D 档台账未定位」「C 档台账查无」——即**先放行、后定位**。回滚办法是把
`username='asset-import-20261026'` 且 `action='whitelist.create'` 的那 617 条按
审计里的 MAC 删掉；`whitelist.update` 那 293 条要逐条按 `detail.changed.from` 还原。

**复核**：库内 910（`manual` / `active` / `global` 三项全等），字段填充率
`device_name 85% / device_type 78% / device_model 69% / location 25% /
remark 19% / hostname 15% / department 5% / asset_code 5%`，与 CSV 去重统计逐项吻合。
其中 `hostname` 比「首现统计」多 1 条（142 vs 141），正是重复行合并补出来的。
截图 `shots/after_import.png`：共 910 条、46 页。

**踩坑**：
1. 用 `USER_TAB_COLUMNS WHERE TABLE_NAME='whitelists'` 判断列是否存在会**查回空集**
   ——DM8 里表名大小写与建表时一致。要看列有没有，**直接 SELECT 一次最可靠**。
2. Git Bash 里 `curl` 会走 `HTTP_PROXY`（127.0.0.1:54181），后端没起时返回
   502 `upstream connect failed`，看起来像「服务在跑但网关挂了」——**先
   `--noproxy '*'` 直连**再判断。
3. `scripts/netpulse.ps1` 启动报「字典中的关键字 HTTPS_PROXY」——环境里大小写两份
   代理变量共存，进程创建时建不了字典。同一次会话里先删掉小写那份再启动即可。
4. 脚本用探针方式拉起的进程会随宿主 shell 退出被回收。要长期在线，仍用后台任务
   方式起 `python -m netpulse.main`。
5. Git Bash 的 `/tmp` 与 Windows Python 的 `/tmp` **不是同一个目录**：curl 写
   `/tmp/x.json`、python 再读 `/tmp/x.json` 会 FileNotFoundError。跨工具传文件
   统一用项目内路径。

### 补正：行 385 的 MAC（2026-10-26 16:01:51）

用户确认 `30of-0e00-2230` 应为 **`300f-0e00-2230`**（`o` → `0`）。该行原文是
`['30of-0e00-2230', 'MES035', '', '', '', '', '', '', '']`——**只有主机名有值**。

- 写入前先查 `30:0f:0e:00:22:30` 是否已在库：**不在**，所以没有产生重复。
- 按 `create_manual_whitelist` 补入，operator 仍用 `asset-import-20261026`
  （同一批操作一个 operator，回滚时能整批处理）。
- 结果：白名单 **910 → 911**，审计 `whitelist.create` **617 → 618**，
  带主机名 **142 → 143**；新行 `source=manual` / `status=active` / `bind_type=global`。
- 6 组重复行的「逐字段取第一个非空」处理，用户**确认按此保留**，不做改动。

**注意**：源文件 `C:\Users\Administrator\Downloads\mac.csv` **没有改**——它属于
用户下载目录，未经许可不动。以后若再拿这份文件重跑导入，`30of` 那行仍会被跳过，
需要按本节手动补，或让用户给一份修正后的文件。

## 列名去掉「最近」：`所在交换机 IP` / `所在端口`（2026-10-26 16:08）

用户要求把列表里「最近交换机 IP」改成「所在交换机 IP」、「最近端口」改成「所在端口」。

**这不只是措辞。** 两个字段取的是 `device_ledger.current_switch_id` /
`current_port_name`——**当前**定位结果，每轮采集覆盖写，系统里**没有历史位置表**。
写「最近」会让人以为系统还留着一条轨迹，接着就会问「它上一台交换机是哪台」，
而这个问题现在**答不了**。同理，空值的含义也因此明确：**从没定位成功**，
不是「最后一次没采到」。

**改了什么**（纯文案，无逻辑）：

| 位置 | 旧 | 新 |
|---|---|---|
| `index.html` 表格列 | 最近交换机 IP | 所在交换机 IP |
| `index.html` 表格列 | 最近端口 | 所在端口 |
| `index.html` 两处注释 | 最近交换机 IP | 所在交换机 IP |
| `app.js` `compareIpText` 注释 | 最近交换机 IP | 所在交换机 IP |
| `app.js` 表单字段说明 | 最近一次所在交换机 IP / 端口 | 所在交换机 IP / 端口 |

**列宽不用动**：`所在交换机 IP` 与旧的 `最近交换机 IP` 同为「5 字 + 空格 + IP」，
`所在端口` 与 `最近端口` 同为 4 字，`min-width` 130 / 170 不变，不会新出现截断。
这是这次唯一能提前算准的风险点，算完就不必再猜。

**加了 1 条结构校验（15 → 16）**：断言两个 `label` 精确等于新列名，并且断言
`label="最近交换机 IP"` / `label="最近端口"` **不再出现**。这一步是为了让「改回去」
这件事会红——纯文案改动最容易被后人顺手回滚，没有断言就没人拦。

**验证**：
- `curl` 线上首页 → `label="所在交换机 IP"`、`label="所在端口"`，旧文案命中数 **0**；
- 结构校验 **16/16**、页面逻辑 **38/38**；
- 截图 `shots/renamed_columns.png`（把表格横向滚到最右才拍得到这两列；
  两列在 1500px 宽下本来就在可视区外，直接截会以为"没改"）。

**顺带发现**：`CHANGELOG.md` 里有不是我写的条目（15:52、16:03 两条 §二十二/§二十三），
说明**有并行的另一次操作在写同一个文件**。改这类共享文档前必须 `Read` 最新内容再 `Edit`，
否则会把别人的条目整段覆盖掉。


