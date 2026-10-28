# 离线夹具（fixtures）

**这些文件是证据，不是测试数据。** 它们由 `test/2026-10-15-offline-fixtures/build_fixtures.py`
从真机落盘证据生成，供 `backend/tests/test_fixtures.py` 与后续采集/结算测试引用。

## 三条使用纪律

1. **看 `source.kind` 再用。**
   - `device_observed`：真机原文或真机派生，**可以用来推翻结论**；
   - `synthetic` / `synthetic_index`：按已实测的布局反推或人工造，**只能用来跑代码路径**；
   - `mixed`：同一份里两种都有，用到哪一段看 `cases[].kind`。
2. **四个判据字段不能省**：`completed` / `stop_reason` / `method` / `oid_base`。
   少了任何一个，「残表」与「整表」在返回值上就长得一样——这个形状本仓库吃过两次亏
   （V7 §4.3.1、§4.3.3）。
3. **重新生成只跑那个脚本**，不要手改 JSON。改了夹具而不改生成脚本，
   下一次生成会把改动冲掉，而且没人知道它曾经存在。

重建夹具 / 跑单测（Windows 的 PowerShell 写法，保留；改文件后确认工作区仍是 LF）：

```powershell
backend\.venv\Scripts\python.exe test\2026-10-15-offline-fixtures\build_fixtures.py
Set-Location backend; .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

Linux（2026-10-28 迁移后）：

```bash
backend/.venv/bin/python test/2026-10-15-offline-fixtures/build_fixtures.py
cd backend && .venv/bin/python -m unittest discover -s tests -p "test_*.py"
```

## 清单

| 文件 | kind | 内容 | 来源 |
|---|---|---|---|
| `l2mam_2011_full.json` | `device_observed` | 华为私有 `hwdbDynFdbTable` 端口列，**V200R010 单台全表 416 行**，含 49 行 VLAN > 255 | `test/2026-10-12-device-verify/fdb_snmp_now.json` |
| `l2mam_56813_full.json` | `synthetic` | 智选 FutureMatrix 子树（56813）全表 416 行，**index 是重编码的**；`real_samples` 里存着 5 条真机样本与两棵子树的行数 | `test/2026-10-14-dot27-collection/private_trees.json` |
| `l2mam_v600_8seg.json` | `synthetic_index` | V600 的 **8 段**索引形态 206 行：MAC/VLAN 取自真机 CLI 原文，索引字符串按布局反推 | `test/2026-10-13-measure-plan/fdb_raw_display_v600_407.txt` |
| `rounds_sequence.json` | `synthetic` | 同一台连续 **8 轮**的 MAC 集合：稳定 → 一个 MAC 缺席 → 又回来（flap）→ **本轮采集失败（`rows: null`）** | 真值取自 2011 全表；进出是造的 |
| `partial_walk.json` | `synthetic` | 残表三种成因（超时 / `authorizationError` / 触到 row_cap），**每段都非空**——空残表验不到「残表当整表」 | 真表前缀 + 真错误原文 |
| `illegal_mac.json` | `synthetic` | 8 条不可解码的索引（截断、越界、非数字…）+ `token()` 兜底形态 | 按 AGENTS.md §17 已知的坑造的 |
| `cli_negative.json` | `mixed` | V600 **真机片段**（证明锁定模板为什么吃不下）+ 合成的缺端口片段 | `fdb_raw_display_v600_407.txt` |
| `perf_per_device.json` | `device_observed` | 77 台 × 20 轮的**逐台耗时分布**，**两套口径并列**：`a4_prime`（`8/1`，**定案**，`Load(P=60)=19.020`）与 `a4_original`（`4/1`，已被取代，`17.962` 是下界）。`collect.primary = "A4_prime"` | `a4_fleet_p95_t8r1.json` + `a4_fleet_p95.json` |
| `trap_negative.json` | `device_observed` | Trap / INFORM 接收端 **6 个用例**：3 条负例（engineID 传错 ×2、未装 MIB）+ 3 条对照 | `test/2026-10-14-trap-v3-loopback/`、`trap-inform/` |
| `rounds_sequence_observed.json` | `device_observed` | 5 台 × 2–3 个时间点的**真机** MAC 集合演进（**进出不是造的**：2612 三轮 `+29/-4`、`+4/-0`；340 `+13/-22`）。**不能用来标定 `MAC_AGING_SEC`** | `test/2026-10-15-56813-sampling/raw/` |
| `port_map_columns.json` | `device_observed` | 端口映射四列的逐条 varbind（两棵私有映射列 + BRIDGE 兜底两列 + **一份错标样本** `dot1dTpPort`） | 同上 `raw/` 与 `raw_n1/` |
| `getbulk_boundary_synthetic.json` | `synthetic` | GETBULK **包边界**四形态：混列 / 表尾越界 / 中途跨列 / 整包无目标列 | `AGENTS.md` 跨列坑 + `l2mam_2011_full.json` |
| `write_ops_cli.json` | `device_observed` | **写入类 CLI 的真机原始回显**：6 条命令回显（正常 / 隔离组 / 两种错端口 / 幂等 / 错视图）、6 份端口配置读回（含 `NULL0` 一条配置行都没有的最强样本）、2 份 **7 字段快照实测**、8 份整份配置（重启前后对照）| `test/2026-10-14-write-ops-baseline/` |

## 生成时钉住的三件事

1. **`2011` 与 `56813` 用的是同一个后缀**（`5.25.42.2.1.3.1.4`），产品常量在
   `backend/netpulse/checks.py::L2MAM_FDB_PORT_SUFFIX`。测试里有一条断言把夹具的
   `oid_base` 跟这个常量比对——常量改了夹具没改的话，测试会**拿旧 OID 比对而看起来通过**。
2. **`9 段` 与 `8 段` 是两种形态，不许混用**：9 段 = MAC6 + VLAN + 长度1 + `'0'`；
   8 段 = MAC6 + VLAN + 长度0。写死段数的后果是「表明有 192 行、解码后一条不剩」。
3. **`l2mam_2011_full.json` 只代表 9 段**：采集脚本当时写了 `if len(idx) == 9`，
   9 段以外的行被静默丢弃，夹具里也没有那些行。这是它自带的 `caveat`。

## 2026-10-16 新增的三条纪律

4. **按 `oid_base` 认列，不要按列名认。** `port_map_columns.json` 里特意留了一份
   **名字是错的**样本（`…17.4.4.1.1` 是 `dot1dTpPort`，不是 `dot1dBasePortIfIndex`）。
   拿错列去测换算函数会「看起来通过」——**恒等映射对任何换算都是恒真的**。
   同一条纪律在采 10-15 那批 raw 时也救过场：`fdb_port_private` 这个键名在 111 上
   装的其实是 BRIDGE 兜底列（索引 7 段，`_decode_l2mam_index` 解不了），
   按键名取会**静默解出 0 行**。
5. **合成与真机的边界写在数据里，不写在嘴上。** `getbulk_boundary_synthetic.json`
   的 `caveat` 写明「不证明设备真会那样回包」；`rounds_sequence_observed.json`
   的 `caveat` 写明「不能用来标定老化」。真机上 `crossed_mid_walk` 恒为 0（A4/A4′
   两轮全网 1540 次 walk），**那是实测，与这份合成夹具不可互相引用为「已验证」**。
6. **期望值必须与构造自洽。** `getbulk_boundary_synthetic.json` 的 `expect_rows` 与
   `expect_crossed_mid` 由生成器**从 `packets` 现算并对拍**，不是手写——
   手写的那两版都错了（重复塞行、把「一次跨列」写成记 1 次而实际记 5 次）。
   **落 0 行也一律报错**：设备报了几百行而解出 0 行，只可能是解码错了。
7. **两份轮次夹具不可互换，用途写死。** `rounds_sequence_observed.json`
   （`device_observed`）只用来验「**演进对得上真机**」——它的时间点是相邻抓取，
   间隔 3.5–9.5 分钟；`rounds_sequence.json`（`synthetic`）只用来验
   **阈值与累计**（`miss_rounds` 离线判定）——它的进出是造的，但造得可控。
   **拿 observed 那份验阈值会在第 3.5 分钟就错；拿 synthetic 那份声称「真机就是这样」
   是编证据。** 2026-10-16 写 `test_collect_round.py` 时两条都踩了：
   先用 observed 验「连着两轮消失累计到 2」，结果三段快照那台（2612）
   的 MAC 全被 `mac_flap` 吞掉、**一条可用样本都没有**，判据直接落空。
8. **真机数据里的多数派不等于边界情况。** observed 那份 31 条「离开」里
   **29 条同时出现在 2~4 台交换机上**，`settle` 写 `mac_flap` 后 `continue`、
   不给 `current_switch_id`，于是它们**永远不会被判离线**。
   写成「绝大多数」才有判据价值；写成「偶尔有几条 flap」会在生产上大面积落空。

## 三条针对 `write_ops_cli.json` 的纪律（2026-10-16）

9. **「解析回显」而不是「判异常」。** 夹具里两条错端口回显是**判据本体**：
   Netmiko 对不存在的端口**不抛异常**，命令"下发成功"，
   只看异常就会把它判成成功，而设备上什么都没变——
   这正好是 `block_records` 那个「未释放成功记录」判据要防的场景。
   ⚠ 同源的一条：`send_command_timing` 失败时可能返回 **`None`** 而不是抛异常，
   **静默把 `None` 当成功就是同一条坑的另一种写法**，所以 `parse_cli_feedback(None)` 判失败。

10. **「看起来合理」的错误值比明显的错更难发现。** 三处：
    `undo port trunk allow-pass vlan 1` 被吃进放行集合会得到 `'177 241 321 1'`；
    未配置的字段填默认值就分不清「没配」与「配成默认」；
    TimeTicks 错成毫秒算出的时间戳**仍然像一个合理时刻**，不报错，只差 100 倍。

11. **期望值由生成器现算，测试再独立算一遍与之对拍。**
    两者都从原文出发，所以对拍的是「两套实现是否一致」；
    若测试抄一份写死的答案，夹具更新后测试会与夹具脱节，**而脱节看不出来**。

## 两处顺带订正的数字 / 标签

- **`Total items: 206`，不是 209。** `measure-plan/NOTES.md` §1.6.6 记「209 条」，
  但原文里可解析的数据行是 206 行、设备自己打印的也是 `Total items: 206`——
  **两边一致，所以是当初数错了，不是设备少报 3 条**。
- **`…5.25.42.2.1.3.1.4` 是端口列 `hwdbDynFdbPort`，不是 MAC 列。**
  `private_trees.json` 把段名写成 `mac`、`b1_b4_retry.py` 的注释写成「私有 FDB MAC」，
  都是标签错；真机样本的值是 `7` / `54` 这类 ifIndex，直接证明这一点。
  这是本仓库第二次同款标签错（第一次见 `a-class-test-plan/NOTES.md` §十.4）。
  测试里有一条断言守着：样本值必须是 int 且不含 `:`。