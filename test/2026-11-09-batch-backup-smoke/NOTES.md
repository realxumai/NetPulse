# 2026-11-09「一键备份」验收留档

功能见 V7 §30.10 / `CHANGELOG.md` 同日条目。本目录三个脚本分别覆盖一层，
**全部不连任何交换机**：

| 脚本 | 覆盖 | 本次结果 |
|---|---|---|
| `backend_e2e.py` | 真 ASGI app（中间件 / 会话鉴权 / 生产同款配置）+ **真达梦库**取在线集合 + 真并发池与状态机；只把 `backup_batch.run_one`（连设备那一步）和 `services._audit` 换成假实现 | 21 条全过：真库 77 在册 / 76 在线 / 1 失联；POST 202、重复点击 409、峰值 8 ≤ W 8、76/76 完成、计数守恒、F5 接回、未知批次 404、可再起第二批 |
| `render.mjs` | jsdom + 仓库自带 Vue 3 / Element Plus UMD，**真的挂载一次配置备份页**并跑完整点击 → 202 → 每秒轮询 → 终态 | 19 条全过：卡片/按钮/并发控件、进度条 100%、并发与峰值反馈、逐台结果行、失败原因人话、按钮禁用与恢复、0 渲染期异常 |
| `smoke.mjs` | puppeteer-core + 系统 chrome 的逐页冒烟（沿用 `test/2026-11-09-ui-smoke/` 的做法） | **本沙箱跑不了**：见下 |

## 为什么没有用真浏览器

`ulimit -v` 硬上限 4 GB（`ulimit -Hv` 也是 4194304，无 `CAP_SYS_RESOURCE` 提不上去）：

- `google-chrome --headless --dump-dom 'data:text/html,<h1>hi</h1>'` 直接
  `Trace/breakpoint trap` core dump（连最简单的 data: 页都起不来）；加
  `--no-zygote --single-process --disable-gpu` 同样 core dump；
- Node 侧的 `fetch`（undici 的 `lazyllhttp` WASM）也报
  `WebAssembly.instantiate(): Out of memory`，puppeteer 依赖链同样起不来。

所以改用 jsdom 走真 Vue 渲染（能抓住 §30.8 那类「模板引用未定义名字 ⇒ 渲染中断」
的事故），加上真 ASGI 端到端。`smoke.mjs` 留给没有这条内存上限的机器跑：

```bash
cd /opt/test/NetPulse/backend && .venv/bin/python -c "
from datetime import datetime, timezone
from netpulse.main import load_master
from netpulse.auth import issue_session
print(issue_session('admin', load_master(), datetime.now(timezone.utc)))" > /tmp/np_batch_token.txt
cd ../test/2026-11-09-batch-backup-smoke
node smoke.mjs        # 需 npm i puppeteer-core，且 NP_PUPPETEER 指向它
```

## 复现命令

```bash
# 后端端到端（真库只读，假 SSH）
cd /opt/test/NetPulse/backend
.venv/bin/python ../test/2026-11-09-batch-backup-smoke/backend_e2e.py

# 真 Vue 渲染 + 点击轮询（jsdom）
cd /opt/test/NetPulse/test/2026-11-09-batch-backup-smoke
NODE_PATH=/home/xumai/.workbuddy/binaries/node/workspace/node_modules \
  /home/xumai/.workbuddy/binaries/node/versions/22.22.2/bin/node render.mjs
```

## 明确没做的事

**没有在真机上发起过一次全网备份。** 那会对现场 76 台设备同时发 SSH，是运维动作
而不是实现验证。功能已上线（api 于 11:03:00 重启后 `/current` 返回 401 未授权、
静态页能取到新卡片），点一次「一键备份」即可跑真实批次。
