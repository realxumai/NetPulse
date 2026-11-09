"""界面导航的**可达性** ratchet（2026-11-09）。

起因是一个真实事故：能力自检页 2026-11-08 上线时只加进了 `quick-nav`
（`<nav class="quick-nav">`），而它在桌面宽度是 `display: none`（`app.css:214`），
只在窄屏媒体查询里显示。桌面端用的是另一个 `el-menu`，菜单里没有这一项——
页面对用户**根本点不到**，只能靠手输 `#capabilities`。

这种漏法不会报错、不会白屏，页面本身完全正常，所以只能靠结构比对钉住：

- 每个 `<section v-show="page === 'x'">` 都必须在桌面菜单里有一项；
- `pageMeta` 里登记的每个页面键同理（页面标题/说明有了，菜单却没有 = 点不到）；
- 菜单项反过来不许指向不存在的 section（打字错误的方向）。

`quick-nav` 只保证「不指向不存在的页面」，不要求覆盖全部——它是窄屏快捷条，
`credentials` 历来不在里面。
"""
import os
import re
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_STATIC = os.path.join(_HERE, "..", "..", "frontend", "static")


def _read(name: str) -> str:
    with open(os.path.join(_STATIC, name), encoding="utf-8") as fh:
        return fh.read()


class NavReachabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = _read("index.html")
        cls.js = _read("app.js")

    def _sections(self) -> set[str]:
        return set(re.findall(r"<section v-show=\"page === '(\w+)'\"", self.html))

    def _menu_items(self) -> set[str]:
        return set(re.findall(r'<el-menu-item index="(\w+)">', self.html))

    def _quick_nav(self) -> set[str]:
        block = re.search(r'<nav class="quick-nav">(.*?)</nav>', self.html, re.S)
        self.assertIsNotNone(block, "quick-nav 块不见了")
        return set(re.findall(r"href=\"#(\w+)\"", block.group(1)))

    def _page_meta_keys(self) -> set[str]:
        return set(re.findall(r'\n      (\w+): \{ group: "', self.js))

    def test_every_section_is_reachable_from_desktop_menu(self):
        missing = self._sections() - self._menu_items()
        self.assertEqual(missing, set(),
                         "这些页面有 section 但桌面菜单点不到：" + "、".join(sorted(missing)))

    def test_every_page_meta_key_is_reachable_from_desktop_menu(self):
        missing = self._page_meta_keys() - self._menu_items()
        self.assertEqual(missing, set(),
                         "pageMeta 登记了但桌面菜单没有：" + "、".join(sorted(missing)))

    def test_menu_items_all_point_to_real_sections(self):
        ghost = self._menu_items() - self._sections()
        self.assertEqual(ghost, set(),
                         "菜单项指向不存在的页面：" + "、".join(sorted(ghost)))

    def test_quick_nav_has_no_ghost_targets(self):
        ghost = self._quick_nav() - self._sections()
        self.assertEqual(ghost, set(),
                         "窄屏快捷条指向不存在的页面：" + "、".join(sorted(ghost)))

    def test_capability_page_is_in_both_navigations(self):
        # 事故复现钉：两处必须都有，缺一处就会有一类用户点不到。
        self.assertIn("capabilities", self._menu_items())
        self.assertIn("capabilities", self._quick_nav())


if __name__ == "__main__":
    unittest.main()
