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

```powershell
backend\.venv\Scripts\python.exe test\2026-10-15-offline-fixtures\build_fixtures.py
Set-Location backend; .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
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
| `perf_per_device.json` | `device_observed` | 77 台 × 20 轮的**逐台耗时分布**，供 §15.2 第 2/3 项的负载仿真取用。`bias_warning` 把两条向下偏差写进数据里——`Load=17.962` 是**下界** | `test/2026-10-14-a-class-test-plan/a4_fleet_p95.json` |
| `trap_negative.json` | `device_observed` | Trap / INFORM 接收端 **6 个用例**：3 条负例（engineID 传错 ×2、未装 MIB）+ 3 条对照 | `test/2026-10-14-trap-v3-loopback/`、`trap-inform/` |

## 生成时钉住的三件事

1. **`2011` 与 `56813` 用的是同一个后缀**（`5.25.42.2.1.3.1.4`），产品常量在
   `backend/netpulse/checks.py::L2MAM_FDB_PORT_SUFFIX`。测试里有一条断言把夹具的
   `oid_base` 跟这个常量比对——常量改了夹具没改的话，测试会**拿旧 OID 比对而看起来通过**。
2. **`9 段` 与 `8 段` 是两种形态，不许混用**：9 段 = MAC6 + VLAN + 长度1 + `'0'`；
   8 段 = MAC6 + VLAN + 长度0。写死段数的后果是「表明有 192 行、解码后一条不剩」。
3. **`l2mam_2011_full.json` 只代表 9 段**：采集脚本当时写了 `if len(idx) == 9`，
   9 段以外的行被静默丢弃，夹具里也没有那些行。这是它自带的 `caveat`。

## 两处顺带订正的数字 / 标签

- **`Total items: 206`，不是 209。** `measure-plan/NOTES.md` §1.6.6 记「209 条」，
  但原文里可解析的数据行是 206 行、设备自己打印的也是 `Total items: 206`——
  **两边一致，所以是当初数错了，不是设备少报 3 条**。
- **`…5.25.42.2.1.3.1.4` 是端口列 `hwdbDynFdbPort`，不是 MAC 列。**
  `private_trees.json` 把段名写成 `mac`、`b1_b4_retry.py` 的注释写成「私有 FDB MAC」，
  都是标签错；真机样本的值是 `7` / `54` 这类 ifIndex，直接证明这一点。
  这是本仓库第二次同款标签错（第一次见 `a-class-test-plan/NOTES.md` §十.4）。
  测试里有一条断言守着：样本值必须是 int 且不含 `:`。