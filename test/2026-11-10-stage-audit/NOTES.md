# 2026-11-10 阶段性体检：验收留档

本目录是**随时可删的临时验收产物**；判据与结论以 V7 §30.26、
`CHANGELOG.md` 18:42:08 条目、根目录
`NetPulse 阶段性体检审计报告 2026-11-10.md` 为准。

## 内容

- `render.mjs`：真 Vue / Element Plus + jsdom 挂载验收，**13 条全过**。
  三个场景：① 能力页收到整行缺 `capabilities` 的降级数据不打断渲染；
  ② trap 事件页空态文案说清「进程启动以来累计」；
  ③ 下发轮询第一次请求失败后仍安排第二次，最终走到 `applied`。
  ③ 用源码注入把 setup 里的 ref / 函数挂到 `window.__npSetup`（**不改产品源码**），
  避免走完「选台 → 预演 → 勾确认 → apply」整条 UI 流程。
  `NP_DEBUG=1` 可打印诊断行。

## 跑法

```bash
cd /opt/test/NetPulse/test/2026-11-10-stage-audit
/home/xumai/.workbuddy/binaries/node/versions/22.22.2/bin/node render.mjs
```

## 踩到的两个桩问题（不是产品 bug）

1. `/api/v1/trap/stats` 的桩数据必须带 `published.reconcile.ok`：模板直读
   `trapPublished.reconcile.ok`，缺这一项会让整个 trap section 渲染成空白，
   空态文案自然也找不到。
2. `app.js` 的 setup 导出块缩进是 **4 空格** `return {`（不是 2 空格），
   注入锚点用 `lastIndexOf("\n    return {")`。

## 期间确认的既有事实

`test/2026-11-09-capability-ifnet/render.mjs` 与
`test/2026-11-09-trap-push-address/render.mjs` 在**改动前的 HEAD 前端**上
各红 3 条（用 `git show HEAD:frontend/static/app.js` 临时替换后实跑对照），
属过期验收脚本，不是本次回归。其余 7 个既有 jsdom 脚本全绿。

全程未连设备、未写库、未碰 Redis。
