# 2026-10-14 固件版本列为空——成因排查

## 验证目的

运维查开发库 `dm8-NetPulse`，发现 `switches.firmware_version` **77 行全为 NULL**，来问原因。
要区分的是三件事：① 迁移脚本没执行；② 探测代码没抽到固件串；③ 抽到了但没往这一列写。

**结论是第四种：这一列是 2026-10-14 才加上的，这 77 台设备在列存在之后一次都没被重探过。**
不是缺陷，也不是解析失败。

## 核查到的事实

| 项 | 值 |
|---|---|
| 总行数 / NULL 行数 | 77 / 77 |
| `created_at` 跨度 | 2026-10-12 11:07:38 ~ **2026-10-13 17:51:59** |
| `updated_at` 最晚 | **2026-10-13 17:51:59** |
| 10-14 之后新建的行数 | **0** |
| 10-14 之后被更新过的行数 | **0** |
| `model` 为空的行数 | **0**（77 行都有型号 ⇒ 探测当时确实跑通、sysDescr 读到了） |
| `mac_source` | 全部 `snmp_l2mam`；`mac_source_checked_at` 无一为空 |

关键对照：`firmware_version` 由 `sql/dm8/006_firmware_version.sql` 在 **2026-10-14 10:57** 加到开发库
（CHANGELOG 同刻条目）。**加列动作发生在全部 77 行 `created_at` / `updated_at` 之后**，期间零写入。

## 先查探针，再归因设备（AGENTS.md 要求）

真机取库里第一台设备（`id=111`，IP 不打印），跑当前代码：

```
sysDescr 第1行: 'S5720-52P-LI-AC '
sysDescr 第2行: 'Huawei Versatile Routing Platform Software '
sysDescr 第3行: ' VRP (R) software,Version 5.170 (S5720 V200R010C00SPC600) '
sysDescr 第4行: ' Copyright (C) 2007 Huawei Technologies Co., Ltd.'

parse_sysdescr() -> model='S5720-52P-LI-AC'  firmware='V200R010C00SPC600'
probe()          -> 键=['firmware','mac_source','model','sys_name','vendor_oid']
                   firmware='V200R010C00SPC600'  mac_source='snmp_l2mam'
```

**代码路径完好**：`firmware` 键存在，值抽得出来。所以现象与「正则失效 / sysDescr 读不到」无关。

设备型号/版本（本次涉及）：`S5720-52P-LI-AC`，固件 `V200R010C00SPC600`。
其余 76 台的型号见 `out.txt` 第 6 节（`S2700-18TP-EI-AC`、`S5735S-S24T4X-XA`、`S6730-H48X6C`、
`Huawei YunShan OS`、`S12700E-4 assembly chassis` 等）。

## 为什么迁移脚本不回填

回填要逐台真连设备读 `sysDescr`，属于现场动作。塞进 `.sql` 会让「执行这条脚本」静默变成
「对全网发一轮 SNMP」——没有审计痕迹，也没法逐台记成功失败。这与「调用方传入的身份不可信」
「阻断动作必须留痕」是同一条纪律。**存量行的回填路径只有一条：逐台「重新探测」**
（`POST /switches/{id}/probe-mac-source` → `_apply_identity`）。

## 影响

在这 77 行被重探填上之前，它们在 §5.2 第 6 条的 `isolate_vlan` 固件白名单里
**一律按「不在清单」处理，降级为 `shutdown`**。这是定案时有意选的保守默认，不是待补的缺陷。
反正白名单清单现在初始为空、全网都在降级，行为上暂时无差别——但**等清单开始入册时，这批 NULL 的设备
就会成为"漏登记"的来源**，所以该填还是要填。

## 是否已回写 V7

**已回写。**

- V7 §7.3 `firmware_version` 字段注释：新增「加列时不做历史回填」段，写明原因、回填路径、
  以及填上之前一律降级 `shutdown`。
- `CHANGELOG.md` `## [未发布]` → `isolate_vlan 语义错配定案` 节，新增 **11:20:29** 条目。

## 复现

```
cd backend
.\.venv\Scripts\python.exe ..\test\2026-10-14-firmware-null\check_fw.py   # 库内分布
.\.venv\Scripts\python.exe ..\test\2026-10-14-firmware-null\check_why.py  # 时间线 + 真机走一遍
```

`check_why.py` 会真连设备（只读 SNMP GET）。单元测试相反，必须把 `SNMP_PROBE_ENABLED`
压成 0，否则会真的发包。

产物：`out.txt`（库内分布与审计）、`out2.txt`（时间线与真机验证）。敏感信息未落任何文件。

---

# 追加：批量重探功能的真机端到端验证（2026-10-14 11:37）

## 验证目的

`switches.firmware_version` 查明为空之后，给台账加了「批量探测」按钮与
`POST /switches/batch-probe`。这一节验证它**在真机上真能用**，不只是单测里过。

## 做法：探测真发生，落库后整体回滚

`verify_batch_probe.py` 把整段调用包在一个事务里，结束时 `session.rollback()`：

- 设备探测是真的（只读 SNMP GET，对两台真机并发跑）；
- 库里的 `mac_source` / `mac_source_checked_at` / `model` / `firmware_version`
  与两条审计**一步也没留**。

**为什么不直接提交**：回填这 77 台是运维的决定，不是验证的副产品。验证要证明的是
「会写对」，不是「留在库里」。

## 结果（`out3.txt`）

```
探测前 id=111 model='S5720-52P-LI-AC'    firmware_version=None mac_source='snmp_l2mam'
探测前 id=319 model='S2700-18TP-EI-AC'   firmware_version=None mac_source='snmp_l2mam'

返回: total=3 probed=2 unchanged=2 failed=1 firmware_filled=2
  id=111  probed=True  mac_source='snmp_l2mam'  firmware='V200R010C00SPC600'  firmware_changed=True  changed=False
  id=319  probed=True  mac_source='snmp_l2mam'  firmware='V100R006C05'        firmware_changed=True  changed=False
  id=999999 probed=False reason='switch'

回滚后复查：id=111 / id=319 与探测前一致（True）
```

要点：

1. **两台的固件都从 NULL 正确回填**，其中 319 的 `V100R006C05` 正是 `test_rules` 里
   那种「不是 V200R0xx」的形态，正则抽得到。
2. **`changed=False` 而 `firmware_changed=True` 同时成立** —— `changed` 只讲 MAC 来源
   （§4.3.1 的三级判据），固件是另一件事。两者不混，是这一版返回体刻意分开的。
3. 不存在的 id 报 `switch` 且**不占网络往返**。
4. `failed=1` 只数了那个不存在的 id；两台真设备都算 `probed`，`unchanged=2`
   因为它们的 MAC 来源本来就没变（`changed=False`）。

## 这次验证顺带抓到的真问题

写规则测试 `test_batch_reprobe_must_not_reuse_the_registration_budget` 时，
第一版把 `BATCH_REPROBE_BUDGET` 取成 45 秒，测试当场失败：

```
AssertionError: 45.0 not greater than 60.0
```

`mac_probe.BATCH_PROBE_BUDGET` 实际是 **60 秒**，不是我以为的 8 秒（8 秒那个数字记错了，
是 `_probe_async_fast` 文档里「把超时压到最低后实测 2.5 秒」的推论）。
**批量重探的预算必须大于 60，而不是小于它。** 已改为 75。

**为什么这条值得一条测试守着**：批量登记判错的后果是「这台没进台账」，
批量重探判错的后果是「库里已有的正确结论被覆盖成 unknown」——
后者是**写操作上的数据损坏**，而且现场有 2 台（320、362）只有走 CLI 才读得到 FDB，
正好是最容易被误判的那类设备。

## 是否已回写 V7

**已回写。** V7 新增 §4.3.7「批量重探已登记设备」，含两个接口的对照表、
预算为什么必须更大、同一次不探两遍、停用设备不占往返、「未探测」不算「失败」。
`CHANGELOG.md` 未发布区新增 11:37:24 条目组。