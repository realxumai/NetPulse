# 2026-10-21/22 —— 整机序列号取值判据真机验证

## 验证目的

`switches.serial_number`（2026-10-22 新增列）的取值判据要上真机验两件事：

1. **chassis 行判据是否成立**——取 `entPhysicalClass == chassis(3)` 且
   `entPhysicalContainedIn == 0` 的行，三台不同固件上这条判据能否选中整机行；
2. **「部件行也有 serial」的坑是否真实存在**——若部件行不带号，
   「取任意非空行」与「只取 chassis 行」就没有区别，判据可以简化（省一列 walk）。
   NetBox / SNMP::Info 的文档都说部件上有号，那是它们的文档，不是本现场的证据。

纯 SNMP 只读 walk（ENTITY-MIB 四列：descr / containedIn / class / serial），
不写任何配置、不下发任何命令。脚本 `probe_serial.py`，留档 `probe_serial.json`。

## 设备与结果

| id | 型号 / 固件 | 行数 | chassis 行 | 部件行 serial |
|---|---|---|---|---|
| 111 | S5720 / V200R010C00SPC600 | 79 | serial=`21980106002SJ8602179`（19 位华为 ESN） | MPU module 行**复制了整机号** |
| 2815 | FutureMatrix S5735 / V200R021C10SPC600 | 55 | serial=`4E22B0053872`（12 位） | 无独立部件号 |
| 3172 | S5735S-S48T4X-A / V200R022C00SPC500 | **0（当轮）** | **当轮四列全 `timeout`（单包 15s 无响应）；2026-10-22 复测正常** | —— |
| 407 | eKitEngine S310 / V600R023C00SPC500（CE，YunShan OS） | 43 | serial=`4E23B0142795` | **光模块行 serial=`A4FBLBM`（部件号）** |

## 结论

1. **chassis 判据三台全部成立**：三台有效设备的 `class=3` 行
   与 `contained_in=0` 行完全重叠（交集 = 并集），判据取交集不损失覆盖。
2. **「部件行带号」不是理论风险**：407 的光模块行带自己的部件号 `A4FBLBM`——
   「取任意非空行」在这一台上就会把光模块的号写成整机序列号。
   而 module 行复制整机号说明「这行有号」也不代表「这行是整机」。
   **判据必须按 chassis 行取，不能简化。**
3. **3172 的「四列全 timeout」是瞬时态，已被 2026-10-22 复测推翻，不能当稳定形态**：
   当轮四列全 `timeout`（单包 15.0s 未返回，`walk_column` 记 `stop_reason=timeout`），
   探测与库里序列号都保持「未回填」。**2026-10-22 同目录两支探针复测该台**：
   - `probe_3172_entity.py`（分层：标量 GET / GETNEXT / GETBULK rep=1·4 ×
     正常子树与 ENTITY 对照）——**8 步全部毫秒级返回**，「视图裁剪 47 子树」
     「固件不实现 ENTITY」「walk 机制坏掉」三个假设**全部证伪**；
   - `probe_3172_reps.py`（`repetitions` 从 64 往下扫，按 `walk_column`
     的真实请求形态：cursor = 列 base 不带 `.0`、`lexicographicMode=False`）——
     **`GETBULK entPhysicalClass rep=64` 0.06s 返回 64 行**，64/32/16/8/4/2/1
     全通，ifDescr 对照列同；111 对照台 rep=64 也正常。
   - 随后走**产品服务层** `probe_mac_source` 落库：`serial_number='3G2490033536'`
     （`serial_changed=True`）。
   **归因**：同一台、同参数、同一台机器，10-21 那几秒设备没答话（与 AGENTS 已记的
   「407 一次 GETNEXT 只取到 47 行」同属瞬时态）。**教训**：一次抓取的 timeout
   只反映那几秒的设备状态，把它写成「这台取不到 / 设备侧不响应」就是第 9 次
   同款错误的变体——**把瞬时态定性成了稳定缺陷**。分层探针的判读矩阵
   （① 5 超时 2 通 → 视图裁剪；② 5 快速 No Such Instance、6 通 7 超时 →
   GETBULK 实现；③ 4 超时 → walk/凭证层）**三格都没落中**，因为前提就错了。
4. **CE（V600R023）也实现 ENTITY-MIB**——此前不确定 YunShan OS 是否有这张表，实测有。
5. RFC 层面佐证：`entPhysicalContainedIn` 的 DESCRIPTION 明写
   *"A value of zero indicates this physical entity is not contained in any other
   physical entity"*；§2.9 写明整机行 *"would likely have 'chassis' as the value of
   its entPhysicalClass"*——判据与原文一致。

## 是否已回写 V7

**已回写（2026-10-22）**：

- §4.3.1 新增「整机序列号」段：三条件判据、四种取不到、参照核查、接入点；
- §1.6 Netdisco/`SNMP::Info` 行：`entity_derived_serial` 的并集判据与 descr 正则回退
  （**不采用 descr 回退**，现场 descr 无 `serial#:` 形态）；
- §1.6 NetBox 行：snmp-discovery 的 chassis 判据与「留空不猜」（正面参照）；
- §4.3 旁路列行、§4.3.7 批量重探落库表、§7.3 模型镜像、§7.4 建表语句；
- **§4.3.1「四种取不到」第 ① 条已按 2026-10-22 复测更正**：3172 从
  「设备侧不响应」改定性为「瞬时无响应、下一轮自愈」，并写入复测证据
  与「一次 timeout 不能当稳定缺陷」的教训（见结论 3）；
- `backend/netpulse/mac_probe.py` 的 `_read_serial` docstring 同步更正
  （原「3172 实测四列全超时」措辞已删，改为瞬时态 + 不做记忆化说明）；
- `vendor/mibs/huawei/ENTITY-MIB` 已落盘（RFC 4133 正文抽取，MANIFEST 24 条），
  `backend/tests/test_oid_sources.py` 钉住四个列号；
- `CHANGELOG.md` 已记。

## 清理条件

V7 §4.3.1 与 §1.6 已包含本目录的全部结论；`probe_serial.json` 是 chassis 判据
唯一的真机留档（407 光模块部件号是「不能取任意行」的唯一现场证据），
**2026-10-22 的 3172 复测留档在 `test/2026-10-22-entity-timeout/`（两支探针 +
NOTES），清理这两个目录前确认 V7 §4.3.1 第 ① 条的瞬时态表述与实测数字仍在**。
