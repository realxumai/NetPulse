# -*- coding: utf-8 -*-
"""B4 前端批次的接线断言（2026-11-05）。

与 test_rules.py 的前端常量断言同一惯例：app.js 是无构建的原生文件，
无法在单测里执行，只能读源码文本钉住关键接线。断言失败即报警，
读不到文件也让测试失败——不写成永远绿的空测试。

每条对应《NetPulse 审计整改方案 2026-11-05.md》B4 表格的一行
（2026-11-26 起在 `docs/changes/2026-11-04-audit-remediation/`）。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_JS = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
INDEX_HTML = (ROOT / "frontend" / "static" / "index.html").read_text(encoding="utf-8")


class BatchRegisterScopeTests(unittest.TestCase):
    """M-01 / M-01b：批量登记与批量探测的 catch 不许引用循环变量 i。"""

    def test_source_is_readable(self):
        # 放在第一个：文件读不到时上面的模块级 read_text 已经抛错，
        # 这条只是把「文件存在且非空」显式化。
        self.assertGreater(len(APP_JS), 10000)

    def test_batch_register_catch_uses_done_counter(self):
        """catch 里引用 for 里的 i 是 ReferenceError；必须用循环外的 done。"""
        self.assertIn("let done = 0", APP_JS)
        self.assertNotIn('"已完成 " + (i + 1) + " / " + batches.length', APP_JS)

    def test_probe_batch_catch_not_stringify_computed(self):
        """probeBatchBatchCount 是 computed ref，直接拼串会印 [object Object]。"""
        self.assertNotIn('"已完成 " + probeBatchBatchCount', APP_JS)
        self.assertIn('"已完成 " + done + " / " + batches.length', APP_JS)


class EventTimeFormatTests(unittest.TestCase):
    """M-03：事件与表格时间列统一走 fmtTime（本地时区），不印 UTC 字面量。"""

    def test_event_text_uses_fmt_time(self):
        self.assertIn('fmtTime(row.created_at) + " · "', APP_JS)

    def test_no_raw_iso_slice_in_event_text(self):
        self.assertNotIn("row.created_at.slice(0, 19)", APP_JS)

    def test_template_time_columns_use_fmt_time(self):
        # 四张表（备份 / 告警 / 审计 / 阻断记录）的 created_at + last_seen
        # + released_at = 6；第 7 处是停采提示的 paused_at（本就存在）。
        # 第 8 处是 trap 事件页的 received_at（2026-11-06）：**这是第一个
        # 不是 `created_at` 的时间列**——它的语义是「报文到达本机」，
        # 与行写入时间最多差 1 秒（缓冲批量写），所以两列都留着、都走 fmtTime。
        # 第 9 处是能力自检页的备份时间（2026-11-08，§30）：直接印 ISO 串
        # 会比本地钟点早 8 小时，且超龄要红显——统一走 fmtTime。
        # 第 10 处是同一页的**配置核实时刻**（2026-11-09，§30.11）：
        # 「版本时间」与「核实时间」分开显示，两个都是 UTC 串，都不许裸印。
        # 第 11 处是白名单页的「最后看到」（2026-12-02，§5.3.1）：值来自
        # `device_ledger.last_seen`，UTC 入库，裸印会早 8 小时。
        self.assertEqual(INDEX_HTML.count("{{ fmtTime(scope.row."), 11)
        self.assertIn("{{ fmtTime(scope.row.verified_at) }}", INDEX_HTML)
        self.assertIn("{{ fmtTime(scope.row.last_seen) }}", INDEX_HTML)
        self.assertNotIn('prop="created_at" label="时间"', INDEX_HTML)


class BlockPagingTests(unittest.TestCase):
    """阻断记录：2026-11-23 起改**服务端分页**。

    M-04 原来的形态是「取回条数撞 200 就提示可能截断」——那只是把截断说出来，
    并没有真的能翻到第 201 条。现在响应是 `{items,total}`，分页与排序都在服务端；
    `blockTruncated` 随旧形态一起撤销（不是丢掉判据：`total` 就是全集条数）。
    """

    def test_state_wiring(self):
        self.assertIn("const blockTotal = ref(0)", APP_JS)
        self.assertIn('params.set("limit", String(blockPageSize.value))', APP_JS)
        self.assertNotIn("const blockTruncated = ref(false)", APP_JS)

    def test_template_pager_and_contract(self):
        # 缺 items/total 时整块不画并明说（新前端 + 旧后端是真实状态，D11 同口径）。
        self.assertIn('v-if="blockContractError"', INDEX_HTML)
        self.assertIn(':total="blockTotal"', INDEX_HTML)

    def test_exported_to_template(self):
        self.assertRegex(APP_JS, r"blockRecords, blockFilter, loadBlockRecords, releaseBlock")
        self.assertRegex(APP_JS, r"blockTotal, blockLoading, blockContractError")


class BusyMutexTests(unittest.TestCase):
    """M-05：写操作互斥 + 按钮 loading 态。"""

    def test_with_busy_helper_exists(self):
        self.assertRegex(APP_JS, r"async function withBusy\(fn\)")

    def test_write_ops_wrapped(self):
        # addWhite / saveWhiteEdit / flagFalsePositive 都要包 withBusy。
        # 用函数体窗口而非整段正则：saveWhiteEdit 里先构造 body 对象，
        # `[^}]` 会在对象字面量处断掉。
        for name in ("addWhite", "saveWhiteEdit", "flagFalsePositive"):
            start = APP_JS.find("async function " + name + "(")
            self.assertNotEqual(start, -1, f"找不到函数 {name}")
            window = APP_JS[start:start + 1200]
            self.assertIn("await withBusy", window,
                          f"{name} 没有走 withBusy 互斥")

    def test_release_block_has_reentry_guard(self):
        self.assertIn("if (busy.value) return", APP_JS)

    def test_buttons_have_loading(self):
        self.assertEqual(INDEX_HTML.count(':loading="busy" @click="addWhite"'), 1)
        self.assertEqual(INDEX_HTML.count(':loading="busy" @click="saveWhiteEdit"'), 1)
        self.assertEqual(INDEX_HTML.count(':loading="busy"\n                      @click="flagFalsePositive(scope.row)"'), 1)


class AuthFetchTests(unittest.TestCase):
    """M-08：文件流请求统一带 token + 401 处理。"""

    def test_helper_exists_and_used(self):
        self.assertRegex(APP_JS, r"async function authFetch\(path, options\)")
        self.assertIn('await authFetch(url)', APP_JS)
        self.assertIn('await authFetch("/api/v1/topology/layout"', APP_JS)

    def test_raw_fetch_not_used_for_authed_routes(self):
        # 不许再出现手工拼 Authorization 的裸 fetch
        self.assertNotIn('fetch(url, { headers: { Authorization: "Bearer "', APP_JS)


class DownloadRevokeTests(unittest.TestCase):
    """L-04：revokeObjectURL 延迟，不能 click 后立刻断流。"""

    def test_revoke_is_delayed(self):
        self.assertIn("setTimeout(() => URL.revokeObjectURL(href)", APP_JS)


class LayoutUploadGuardTests(unittest.TestCase):
    """B0-5：版面上传前端早拒超限文件。"""

    def test_size_check_before_upload(self):
        self.assertIn("if (file.size > 10 * 1024 * 1024)", APP_JS)


class DeadCodeRemovedTests(unittest.TestCase):
    """L-03：addPort / portForm 死代码已删（它是 port_ifindex: NaN 的唯一入口）。"""

    def test_add_port_removed(self):
        self.assertNotIn("async function addPort()", APP_JS)
        self.assertNotIn("const portForm = ref(", APP_JS)
        self.assertNotIn("addPort, addWhite", APP_JS)


if __name__ == "__main__":
    unittest.main()
