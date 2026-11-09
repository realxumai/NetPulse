# 2026-11-09 能力自检页「只剩一段文本」事故 + 页面级冒烟

## 症状

用户重启 api 后打开「运维 → 设备能力自检」，整页**只有页头那段导语**，
下面卡片、表格、汇总条全都没有。服务 active、两个端点 200/401 正常、
静态文件是最新的（`curl /` 能看到菜单项与脚本引用）——所有「服务端」证据都指向没问题。

## 真因

`index.html` 汇总条用了 6 处 `capSummary.total / online / stale_backup / pushable / trap.*`，
而 `app.js` 的 setup 里**从来没有定义 `capSummary`**（Phase 1 上线时只在模板里写了名字）。

浏览器控制台：

```
TypeError: Cannot read properties of undefined (reading 'total')
```

Vue 在渲染汇总条那一行抛异常 ⇒ 该次渲染中断 ⇒ 页面停在页头。
能力页单测（Python 侧判据）、端点冒烟全绿，**没有一条能覆盖「模板里这个名字存在吗」**。

## 修复

- `app.js` 新增 `const capSummary = computed(() => (capData.value && capData.value.summary) || {})`
  并从 setup 导出（数据来自端点 `summary`，不在模板里逐行现算）。
- 顺手修掉同一类隐患：`probeReasonText` 在 `index.html:698`（批量探测结果明细）
  被引用但**没从 setup 导出**——只有展开批量探测结果那一刻才会炸，同样静默。
  已补进导出表。
- 抽屉证据表不再渲染嵌套对象：`push`（缺件→指令包的映射）原样塞进
  `el-descriptions` 会显示成一串 JSON，改由下面的结构化区块呈现。
- trap 列「可下发/部分可下发」角标改独占一行：挤在「残缺 缺 …」后面会被列宽
  裁成「部分可…」，而「部分」正是必须看见的字。

## Ratchet

`backend/tests/test_ui_templates.py`（3 条）：模板表达式里的**根标识符**必须在
`app.js` 里定义**并**从 setup 导出（剔除 `.属性`、对象键、箭头形参、`v-for`/插槽
局部量、`#pp-body` 子组件模板）。修 `capSummary` 之前这条是红的。

## 页面级冒烟（本目录 smoke.mjs）

静态扫描只能查名字存不存在，**渲染有没有炸只有真浏览器知道**。脚本用
puppeteer-core + 系统 chrome 打开全部 15 个页面，逐页收集
`console.error` / `pageerror` 与正文长度。

```bash
mkdir -p /tmp/np-verify && cd /tmp/np-verify && npm init -y && npm install puppeteer-core
cd backend && .venv/bin/python -c "
from datetime import datetime, timezone
from netpulse.main import load_master
from netpulse.auth import issue_session
print(issue_session('admin', load_master(), datetime.now(timezone.utc)))" > /tmp/np_token.txt
NODE_PATH=/tmp/np-verify/node_modules node ../../test/2026-11-09-ui-smoke/smoke.mjs
```

结果（2026-11-09 08:5x）：15 页全部 0 异常；能力页 77 行；trap 抽屉正常显示
归因、「修复参考（配置模板库）」、缺件→指令包与「补不了：target-host」提示。

**坑**：设完 sessionStorage 必须 `reload()`；只改 `location.hash` 是同一文档导航，
不会重新挂载 Vue，会一直停在登录页。
