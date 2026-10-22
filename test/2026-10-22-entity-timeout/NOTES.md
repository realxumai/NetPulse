# 2026-10-22 —— 3172「ENTITY 子树取不到」归因复测（结论：瞬时态，已自愈）
# + S2700 三台 chassis 缺号的判据回退（结论：module 行 = 整机号，已落库）

## 验证目的

用户问「192.127.241.27 这台交换机型号比较新，为何还取不到序列号」。
2026-10-21 的留档（`test/2026-10-21-serial/probe_serial.json`）显示该台
（id=3172，S5735S-S48T4X-A / V200R022C00SPC500，写实验机 `.27`）ENTITY 四列
walk 全部 `timeout`（单包 15s 无响应），库中 `serial_number` 保持 NULL。

**「型号新取不到」这个归因必须先分层定位再定论**（AGENTS：先查探针、
排除法要排除每一个候选）。四个候选成因：

1. SNMP 视图裁掉了 47 子树（agent 对视图外子树不回包 → 表现为超时）；
2. 固件 GETBULK 实现问题（GETNEXT 通、GETBULK 不通）；
3. walk 层 / 凭证层全局问题（所有子树 walk 都超时）；
4. 探针问题 / 设备瞬时无响应。

## 探针与结果

纯 SNMP 只读，不发任何配置、不 `save`。API 形态照 `snmp_walk.walk_column`
与 `mac_probe._get_scalars` 抄，不凭印象写。

### 第一支：`probe_3172_entity.py`（分层，8 步 × 2 台）

标量 GET / GETNEXT / GETBULK 三层 × 正常子树（ifDescr）与 ENTITY 对照，
外加 `dot1qTpFdbPort` 单发 GETNEXT。**结果：3172 的 8 步全部毫秒级返回**
（`GET entPhysicalClass.0` 快速回 `No Such Instance`、`GETNEXT` / `GETBULK rep=1`
立刻回 `entPhysicalClass.67108867 = 1` 等行），111 对照台同样全通。

→ **候选 1、2、3 全部证伪**（视图裁剪该在第 5 步超时、GETBULK 实现问题该在
第 7 步超时、walk 全局问题该连第 4 步都超时——三格都没落中）。

### 第二支：`probe_3172_reps.py`（maxRepetitions 扫描）

按 `walk_column` 的**真实请求形态**（cursor = 列 base 不带 `.0`、
`lexicographicMode=False`、`repetitions` 默认 64——`_read_serial` 不传该参数），
在 3172 上扫 64/32/16/8/4/2/1：**全部秒回**，`GETBULK entPhysicalClass rep=64`
**0.06s 返回 64 varbinds**；ifDescr 对照列同；111 对照台 rep=64 正常。

→ **「3172 不支持 rep=64」的假设也被证伪**（该假设若成立还能顺带解释
`mac_source=unknown`，同样不成立）。

### 落库复核

走产品服务层 `probe_mac_source`（operator=`serial-recheck`）：
`serial_number` 从 `NULL` → **`3G2490033536`**（`serial_changed=True`），
`_read_serial` 直调同样读到该值。

## 结论

1. **不是「型号新取不到」，是 10-21 那一轮抓取时设备没答话（瞬时态）**。
   同一台、同参数、同一台机器：当时四列 15s 无响应；次日 GETBULK rep=64
   0.06s 回 64 行，序列号当场落库。
2. **判读教训（AGENTS 第 9 次同款错误的变体）**：一次抓取的 `timeout`
   只反映那几秒的设备状态。把它写成「设备侧不响应 / 这台取不到序列号」
   等于**把瞬时态定性成了稳定缺陷**——10-21 当时「系统组 GET 正常」这一条
   **不足以**排除瞬时态，因为标量与 walk 是两次独立发包。分层探针本身没错，
   错的是**前提**（默认「它现在应该还是坏的」）。
3. **V7 §4.3.1「四种取不到」第 ① 条已更正**：3172 改定性为
   「瞬时无响应、下一轮自愈」，并写入复测证据；
   `mac_probe._read_serial` docstring、`2026-10-21-serial/NOTES.md` 同步更正。
4. **单轮「列残 → 不写、不覆盖原值」的纪律不变**——它本来就是为瞬时态设计的：
   这轮读不到就保持 NULL，下一轮探测/采集重试即可。3172 恰好证明了
   「不猜、不覆盖、重试自愈」这条路径是通的。

## 第二问：S2700 三台（.21 / .22 / .25）为何 `serial_number` 为空

用户问「这三台应该也有序列号」。三台同为 S2700-18TP/9TP、V100R006C05，
库里 `serial_number=None` 但 `firmware_version` 已回填（批量探测跑过）。

### 探针与结果

1. **`probe_s2700_serial.py`（分层 + 产品同参数 walk）**：5 步单发全通
   （`GETNEXT entPhysicalClass.0` 回行、`GETNEXT entPhysicalSerialNum.0`
   回 `67108867 = Huawei`…），三列 walk `completed=True`（26/26/17 行）——
   **不是瞬时态、不是视图裁剪、不是不实现**。原始 `parse -> None` 需要归因，
   见下面「探针第 10 次」（那个 None 是探针 blob 形态错出来的，walk 事实有效）。
2. **`dump_s2700_rows.py`（四列按 index 拼表，留档 `dump_s2700_rows.txt`）**——
   三台形态完全一致：

   | 行 | class | contained_in | serial |
   |---|---|---|---|
   | 67108867（根） | **3 chassis** | **0** | **`''`（空）** |
   | 67108873（唯一板卡） | **9 module** | → container → chassis | **19 位 ESN**（.21 `210235233210J9000367` / .22 `…J9000147` / .25 `2102352337DMK9000373`） |
   | 67240078 等 port 行 | 10 port | → module | 光模块条码（.21 `EC142100250030` / .22 `S9185078956`） |

   **主判据第三条（chassis serial 非空）不过 → 按设计返回 None**——
   这是「chassis 空不选部件」（NetBox 策略）在真机上第一次命中。
3. **`ssh_display_esn.py` / `ssh_find_esn_cmd.py`（SSH 只读）**：
   `display esn` 在 V100R006 上 **`Unrecognized`**（老固件没有这条命令——
   又一条「命令必须对真机核」）；`display ?` 帮助里无 esn / serial / entity；
   `display device`（无 SN 列）、`display version`（无 ESN）。
   **`display elabel` 是这固件唯一的整机条码口径**：
   `[Main_Board] BarCode=210235233210J9000367` ——**与 module 行 serial
   逐字相同**；同文件 `[Port_2] BarCode=EC142100250030`（1Gbps-1310nm，WTD）
   与 port 行对应——「module = 整机、port = 部件」的设备侧硬证据。

### 处置（已全部落地）

- **判据回退**：`parse_entity_serial` 增设「chassis 缺号 → 取**唯一**非空
  module 行」（0 或 ≥2 个非空 module 仍 None；port / fan 永不进；
  主判据优先，chassis 有号的设备行为不变）。新增 2 个用例
  （S2700 真实形态回退选中 / 双 module 留空），原「部件不选」用例改为
  port 侧（module 侧由回退接管）。全套 **534 绿**。
- **参数缺陷一并修**：`_read_serial` 外层 `walk_column(timeout=…)` 原与传输层
  `snmp_timeout` 同值（1.34==1.34），外层先掐 → **`retries=1` 的重试一次都
  发不出去**（本轮 .21 的 `ent_contained_in` 首包丢一次即整列残；
  `dump_s2700_rows.py` 首跑 4.0==4.0 时 `requests=0` 同款）。改为
  `snmp_timeout×(retries+1) + 1.0`：单包时长不变、批量（retries=0）实际等待
  不变、`stop_reason` 也回归「传输层超时记 `error`」的既有语义。
- **三台全部落库**（产品服务层 `probe_mac_source`）：
  .21 `210235233210J9000367` / .22 `210235233210J9000147` /
  .25 `2102352337DMK9000373`（.21 第一轮列残返回 None、参数修复后一轮过）。

### 探针第 10 次同款：blob 形态没照产品抄

`probe_s2700_serial.py` 首版 B 段自写 `"values": [{"oid", "value": str()}]`，
而产品 `_read_serial` 用 `encode_varbind` 产出 `{"hex","text"}` / `{"int"}`——
`_text/_int` 解析不到任何值，**三台恒 `parse=None`**，差点把「判据 bug」
当成结论（实际 walk 全通、判据问题是 dump 才看出来的）。已改为照抄
`encode_varbind`。**与第 ⑤⑥⑦⑧ 次同族：拿没核实过的形态去喂同一段解析，
再用返回值支持预设判断。**

### 是否已回写 V7（S2700 判据回退部分）

**已回写（2026-10-22，S2700 部分）**：V7 §4.3.1 判据段（主判据 + 回退规则、
证据链、保守边界三条、剩余风险、「四种取不到」第 ③ 条改写、接入点补外层
参数修复）；§1.6 NetBox 行（现场反例 + 回退为自写）、SNMP::Info 行
（descr 正则数据源三轮超时）；§7.3 / §7.4 注释；`CHANGELOG.md` 已记。

### 是否已回写 V7（3172 归因复测部分）

**已回写（2026-10-22 上午）**：V7 §4.3.1 第 ① 条（瞬时态定性 + 复测证据 +
「一次 timeout 不能当稳定缺陷」教训）；`CHANGELOG.md` 已记；
`2026-10-21-serial/NOTES.md` 结论 3 已更正；`mac_probe._read_serial`
docstring 已更正。~~chassis 判据本身无改动~~——**当日下午 S2700 三台
已为判据增设唯一 module 回退，见上一节**（此句留作时间线，勿再引用）。

## 清理条件

V7 §4.3.1 与 §1.6 已包含本目录的全部结论；`probe_serial.json`（10-21 目录）
是 chassis 主判据的真机留档，本目录的 `dump_s2700_rows.txt` 是 **chassis 缺号
形态与 module 回退的唯一留档**（`display elabel` 的 BarCode 佐证也只在本
NOTES 里）。清理前确认 V7 §4.3.1 的第 ① 条瞬时态表述、回退规则与实测数字仍在。
