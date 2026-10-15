# 离线开发要用的夹具：从真机证据整理到 `backend/tests/fixtures/`

- 日期：2026-10-15
- 目的：把 `test/2026-10-14-gap-list/NOTES.md` 第六节 E 类里「离线必须新建的夹具」
  落成可被测试直接引用的文件，并按 C2 采集实现与 A3 负载仿真的先后顺序交付。
- 依据：`test/2026-10-12-device-verify/`、`test/2026-10-13-measure-plan/`、
  `test/2026-10-14-dot27-collection/`、`test/2026-10-14-a-class-test-plan/` 的真机落盘证据，
  以及 `backend/netpulse/checks.py`、`mac_probe.py`（产品口径）。
- **是否已回写 V7：否。** 夹具不改变任何设计；本目录是数据整理与验证记录。
  `CHANGELOG.md` 已记一条（夹具是新增资产，且顺带订正了一个数字与一处标签）。

---

## 一、交付物

| 文件 | 内容 | 规模 |
|---|---|---|
| `build_fixtures.py` | 生成器 + 自检（行数非零、逐行解码回原值、非法样本必须被拒） | — |
| `backend/tests/fixtures/*.json` | **9 份**夹具（其中 7 份共 1038 行索引，全部能被 `_decode_l2mam_index` 解回原值） | 约 360 KB |
| `backend/tests/fixtures/README.md` | 清单 + 三条使用纪律 + 两处订正 | — |
| `backend/tests/test_fixtures.py` | **29 项**夹具自检（外壳字段、真机样本、8 段形态、非法样本、残表、多轮序列、CLI 负例、性能下界、Trap 负例） | **154 项单测全绿（原 125）** |
| `repair_a4_labels.py` | 修 `a4_fleet_p95.json` 的乱码列名与 CRLF | — |
| `legacy_001_schema_25tables.sql` + `run_d1_legacy_alter.py` | D1 的材料与脚本（**跑不了，缺达梦客户端**，见 §5.2） | — |

## 二、口径与来源（哪部分是真机、哪部分是造的）

| 夹具 | 真机部分 | 合成部分 |
|---|---|---|
| `l2mam_2011_full.json` | **全部**——index 字符串与端口值都是设备原样上报（`probe_fdb_final.py` GETNEXT） | 无 |
| `l2mam_56813_full.json` | `real_samples` 里 5 条 index + 两棵子树的行数（2011 = 0 行 / 56813 = 8 行） | 416 行的 index 是**按 2011 的同一布局重编码**。布局不是猜的：5 条真机样本逐段同构 |
| `l2mam_v600_8seg.json` | MAC / VLAN / CLI 端口名（来自 V600 CLI 原文） | 8 段 index 字符串反推；端口列的值没落盘，置 `null` |
| `rounds_sequence.json` | 每行的 MAC / VLAN / 端口 | **轮的进出是造的**，真机没有落盘时序 |
| `partial_walk.json` | 真表前缀 + 真错误原文 | 三种 stop_reason 的组合 |
| `illegal_mac.json` | — | 全部按 AGENTS.md §17 已知的坑造 |
| `cli_negative.json` | V600 真机片段 | 缺端口那段 |
| `perf_per_device.json` | 全部（逐台耗时、行数、阶梯判定，都是 A4 的真机输出） | 无。但 `bias_warning` 写明 **`Load` 是下界**，两条偏差随数据走 |
| `trap_negative.json` | 全部（本地回环实测的用例与结论） | 无。`method` 写 `walk_not_applicable`，`evidence_method` 写 `loopback` |

**为什么不把 56813 的值也造出来**：夹具里那一列的值语义是 **ifIndex**，
重编码时沿用 2011 的端口号，而 `.27` 上的真实端口映射是另一套（52 行映射列）。
**端口号与 ifIndex 对不对得上，取决于映射列，而映射列不在这份夹具里**——
所以这份夹具只验解码，不验端口映射，README 里写死了这条边界。

## 三、生成过程中撞到的四个问题（都记下来）

1. **V600 列序搞错 → 整份夹具 0 行而不报错。** 我按 `VLAN MAC …` 去切，
   实际真机是 `MAC  VLAN/VSI/BD  Learned-From  Type  Age`，
   `int("179/-/-")` 抛 ValueError 被 except 吞掉 → 0 行。
   **自检当时也通过了**，因为自检只查「能解码的行对不对」，0 行自然没有行可查。
   → **已在生成器里加死「rows 为空即失败」**。这正是「0 行区分不了表在不在」那条纪律
   在夹具生成阶段的同一个形状。
2. **`179/-/-` 里的 `-` 被当成非空。** 修掉列序后仍然 0 行：三段式里的 `-` 表示「无」，
   不是空串，按 `if vsi or bd` 判会把每一行都过滤掉。
3. **`leaver` / `returner` 取错了对象。** 第一版从全表取 `rows[100]`，
   那个 MAC 根本不在每一轮的行集里，于是「移除它」是个空改动——
   **夹具有 8 轮，第 5/6 轮与第 4 轮完全一样，flap 根本没造出来**。
   → 改成从该轮真的带在里面的行里选，并由单测断言第 4 轮在场、第 5/6 轮缺席、第 7 轮回来。
4. **`row_cap` 那一段留了 20000 行。** 真机该列最多 434 行，上限根本触发不了，
   于是那一段等于整表 + `completed=False`，验不到任何东西 → 改成 200 行。

> 四个问题的共同形状：**「0 行 / 空改动 / 看起来有实际上没有」都不会报错。**
> 所以生成器里凡是能判空的地方都判空，单测里凡是能断言性质的地方都断言。

## 四、顺带订正（不属于夹具，但会误导后人）

1. **`Total items: 206`，不是 209。** `test/2026-10-13-measure-plan/NOTES.md` §1.6.6 记「209 条」；
   原文可解析数据行 206 行，设备自报 `Total items: 206`，**两边一致 → 是当初数错了**。
   **不是设备少报 3 条**——差一条先查两边，而不是先给设备定罪。
2. **`…5.25.42.2.1.3.1.4` 是端口列 `hwdbDynFdbPort`，不是 MAC 列。**
   `private_trees.json` 的段名 `mac` 与 `b1_b4_retry.py:20` 的注释「私有 FDB（56813 那棵）MAC」都写错了；
   真机样本值是 `7` / `54` 这类 ifIndex，可直接判定。`checks.py:79` 与 `checks.py:47-50` 的注释是对的。
   **本仓库第二次同款标签错**（第一次见 `a-class-test-plan/NOTES.md` §十.4，也是标签写错、
   靠读代码常量才发现）。已加单测守着。

## 五、顺带做的两件事（不属于夹具，但都属于「离线开发前必须先收拾干净」）

### 5.1 `a4_fleet_p95.json` 的工作区副本是坏的，已还原 —— **方向要说清：工作区坏了，仓库里没坏**

`repair_a4_labels.py`。现象与处置：

| | 工作区（修复前） | 仓库（`git show HEAD:`） |
|---|---|---|
| 中文列名 | 编码往返错误导致的乱码 | **正常**（`① Q-BRIDGE` / `② 私有 2011` / …） |
| 行尾 | CRLF（19215 个 CR） | **LF** |

修复后 `工作区字节 == 提交字节`（逐字节相等，`git diff` 为空）。
**所以这不是「仓库里的数据坏了」，是「工作区里的好文件被写坏了」**——
成因与 AGENTS.md 那条坑同源：`.gitattributes` 只保证**入库**归一化，
工作区里任何一次整块改写（PowerShell / GBK 控制台 / 某个 IDE）都可能写坏一份好文件，
而 git 只按入库时的规则比较，**看起来只是 `M`，看不出坏在哪**。

**为什么现在要处理**：A3 负载仿真要读这份数据，乱码标签会让按列名取值的脚本**静默取空**。

修复留痕（脚本可重跑）：

1. **标签不是丢了而是错了**——U+FFFD 计数为 0，说明是编码往返错误，**ASCII 部分完好**
   （`Q-BRIDGE` / `ifName` / `2011` / `56813` …）。正确标签的权威来源是脚本常量
   `a4_fleet_p95.py` 的 `TIER_COLUMNS` / `AFTER_TIER`，不是凭记忆重打。
2. **文本级替换而不是重新序列化**：保留其余字节，diff 只落在 9 个标签上。
3. **匹配用「最长记号优先」**：第一版按「恰好命中一个记号」判，
   `Q-BRIDGE` 同时命中 `Q-BRIDGE` 与 `BRIDGE`，脚本直接报错退出——护栏起作用了。
4. **按位置映射也不行**：每个设备的 `column_seconds` 只有它**实际走到的列**
   （本批 7 个不是 9 个：`② 私有 56813` 只在 56813 设备上出现，`③ BRIDGE 兜底` 只在 4 台上出现），
   贴错之后**数字还各自成立**，比没贴更难发现。
5. 修完复算核对：阶梯分布 **22 / 50 / 4 + 1 台无样本**，与 §十五 记的一致。

### 5.2 D1：旧库增量脚本 —— **已验证，并查出一处硬语法错误（原脚本根本跑不起来）**

- `legacy_001_schema_25tables.sql` —— 从 `git 117f003:sql/dm8/001_schema.sql` 取的
  **25 表版快照**（那次提交建 25 张；`33dc21c` 起变 26 张）。文件头写明
  **不要用它建库**，唯一用途是让临时用户停在「旧库」状态。
- `run_d1_legacy_alter.py` —— 建临时用户 → 建 25 表 → 插一行存量 `switches` →
  **原样**跑 `sql/dm8/003_credentials.sql` → 断言 → 无论成败都删掉临时用户
  （`--cleanup` 可清遗留）。

**结果（2026-10-15，全部断言通过）**：

```
25 张表建齐 → 003 跑完 10 句 → 26 张表
switches 23 + 5 列；存量行原值未动、新列为 NULL
被 switches 引用时 DELETE credential_profiles 被 RESTRICT 挡住
临时用户已删除
```

**查出的错误**：原脚本写的是

```sql
ALTER TABLE switches ADD COLUMN snmp_profile_id BIGINT
  REFERENCES credential_profiles(id) ON DELETE RESTRICT;
```

达梦**直接拒绝**：`[CODE:-2751] 增加列时不允许同时建立引用约束`。
拆成 `ADD COLUMN` + `ADD CONSTRAINT … FOREIGN KEY … ON DELETE RESTRICT` 后正常。
**语义不变**（两个外键仍是 `RESTRICT`）。**与空库脚本的差异不是笔误**：
`001_schema.sql` 把外键写在 `CREATE TABLE` 内部是合法的，受限的只是 `ALTER TABLE … ADD COLUMN`。

**为什么这一项拖到现在**：开发库走的是「`DROP … CASCADE` 后重跑 `001_schema.sql`」的重建路线，
**不需要这个脚本，所以没有受害者，也就没有人踩到它**——直到现在把旧库形态复刻出来，
它当场就炸了。**升级脚本的坏处是沉默的**：真正要升级的旧库用户会在中途失败。

### 5.3 这一节自己的三次误判（都是「先查自己」的实例）

1. **「本机没有达梦客户端」是错的。** `backend/.venv` 里就有 `dmPython.cp314-win_amd64.pyd`
   与全部 DM 客户端 dll（随 `dmpython-2.5.38` wheel 装的）。真实原因是
   **方言没注册**：`dm+dmPython://` 这个 URL 靠 `netpulse.dm_dialect` 里的
   `registry.register("dm.dmPython", ...)` 注册，不显式 `import netpulse.dm_dialect` 就是
   `Can't load plugin: sqlalchemy.dialects:dm.dmPython`。
   **一个「缺依赖」的报错，实际是「自己少写了一行 import」。**
2. **`USER_TAB_COLUMNS` 查小写表名返回 0 行。** 达梦把未加引号的标识符折叠成大写，
   于是断言打印成「插入存量行后 switches 有 0 列」——**0 行看起来像「这张表没有列」**，
   和「设备没这张表」是同一个形状。
3. **达梦没有 `DROP SCHEMA … CASCADE`。** 删用户的默认模式报 `-2506`，要用
   `DROP USER … CASCADE`。中断失败留下的临时用户由 `--cleanup` 负责清——
   **清理是这一步的责任，不是别人的**。

### 5.4 002 / 007 / 004~007 串跑（缺口清单里新加的一条）

**起因**：003 查出硬语法错误之后，「还有哪些迁移脚本从没跑过」就成了同一种风险的清单。
逐个查执行记录的结果：`002_legacy_fk.sql` CHANGELOG 明写「只给旧库，这次没执行」；
`007_snmp_engine_id.sql` 新增后**没有任何执行记录**。两者与 003 是**同一条旧库升级路径**。

三个场景（`run_legacy_002_007.py` + 共用件 `legacy_harness.py`）全部通过：

| 场景 | 内容 | 结果 |
|---|---|---|
| A | 002：外键从 CASCADE 改成 RESTRICT | 执行前删父记录成功、子记录跟着没；跑完 002 后被 `[CODE:-6607]` 挡住 |
| B | 007：旧库 + 003 之后加 `snmp_engine_id` | `VARCHAR(128)` 建出、存量行 NULL、脚本自带的核查 `SELECT` 可跑 |
| C | 003→004→005→006→007 串跑 | 26 张表；`snmp_profile_id` / `snmp_engine_id` / `firmware_version` / `mac_source` / `snmp_community_encrypted` / `snmp_write_community_encrypted` 都在；`mac_source='snmp_l2mam'` 可写（005 的 CHECK 确实放宽了） |

**三条实测结论**（已回写 V7 §15.6、002 脚本注释、CHANGELOG）：

1. **002 原样执行就生效，注释里的「先手工 DROP」不必要。**
   达梦的 `ADD CONSTRAINT` 是**替换**同列旧外键：条数 **1 → 1**，名字从自动生成的
   `CONSxxxxxx` 变成脚本指定的 `CONFIG_BACKUPS_SWITCH_ID_FKEY`，规则 `CASCADE` → `NO ACTION`。
   注释保留那条手工 DROP，是为了兼容「库里有多条外键」的库。
2. **002 描述的那个库状态在 git 里根本不存在** —— `001_schema.sql` 的第一个提交（`117f003`）
   里 `config_backups` / `task_runs` 就已经是 `RESTRICT`。所以它一直没有可复现的目标库，
   也就一直没有执行记录——**与 003 同一种病：没有受害者就没有人踩到**。
   验证用的 CASCADE 形态是合成的（`make_legacy_fk_cascade.py` → `legacy_001_fk_cascade.sql`，
   只把那 3 处 RESTRICT 换成 CASCADE，文件头写明不要拿去建库）。
3. **007 的纪律要钉住**：只加列、**不许加回填 `UPDATE`**——回填要逐台连设备读 `sysDescr`，
   塞进 `.sql` 会让「执行这条脚本」静默变成「对全网发一轮 SNMP」。已写成静态断言。

### 5.5 这一轮自己犯的四个错（都是「先查自己」的实例）

1. **取错了旧库快照，差点把一个假的达梦缺陷写进文档。**
   场景 A 第一次跑，按 `USER_CONSTRAINTS.DELETE_RULE` 看到的是 `NO ACTION` 而不是 `CASCADE`，
   于是判成「达梦不认 `ON DELETE CASCADE`」并据此改了断言。
   真相是我用的是 `117f003` 那版快照，**那版里 `config_backups` 已经是 RESTRICT**——
   我甚至在同一批输出里看到过它写的是 RESTRICT，却没回头核对。
   **元数据本身是可信的**（达梦如实报 `CASCADE`），错的是我拿它当成了「设备事实」。
2. **拿「外键条数」当判据**。我断言「条数没增加 = 旧约束还在 = 行为没变」，
   而真实行为是 `ADD CONSTRAINT` **替换**旧约束、行为确实变了 —— 行为验证早就是对的，
   是元数据判据把我带偏了。**判据要落在行为上**（插子记录 → 删父记录 → 看子记录）。
3. **`COMMIT` 被当成只读语句**去 `fetchall()`，SQLAlchemy 对不返回行的语句会关掉结果集，
   于是 `ResourceClosedError`。harness 里已把 `COMMIT` 单列。
4. **在 PowerShell 里用内联 Python 处理中文多行字符串**，引号被吃掉导致 `SyntaxError`。
   凡是中文 + 多行的，一律写成 `.py` 文件再跑。

## 六、边界（这份夹具证明不了什么）

| 证明不了 | 原因 |
|---|---|
| 56813 子树在全网 50 台上的取值分布 | 真机只落盘了 5 条样本 |
| 8 段形态在真机上的索引字符串 | 只有 MAC/VLAN/端口名是真的，index 是反推的 |
| 端口映射（私有列 → ifIndex） | 映射列不在这份夹具里；B2 只在 `.27` 单台验过，全网未验 |
| 时序行为（老化、flap、级联） | 轮的进出是造的。**判据本身要靠 `settlement.py` 的规则来验，不是靠这份数据像不像真的** |
| CLI 回退通道的耗时 | 唯一可用的数字仍是 §15.9 记的 `display mac-address` 0.51s（不含建链） |