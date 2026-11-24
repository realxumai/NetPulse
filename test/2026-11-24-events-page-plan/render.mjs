// 告警页字段链路 P3/P4 真 Vue / Element Plus 挂载验收（jsdom）。
//
// 这一页此前的毛病是「字段在库里、界面上没有」，所以断言必须落在**渲染出来的文本**上：
//   ① 交换机列：名字 + 管理 IP 两行；没有 switch_name 时退回 `#id`，再没有是「—」；
//   ② 新增的 IP 列：有值显示值，无值显示「—」；
//   ③ 12 种下发/看护事件有中文名（不再出现 `isolate_escalate_shutdown` 这类原串）；
//   ④ 级别、端口角色翻中文（此前是 `warning` / `user` 裸值）；
//   ⑤ detail 列有 show-overflow-tooltip（Element Plus 渲染成 `.el-tooltip` 单元格）；
//   ⑥ 空态文案：stale 时指向顶部横幅、never_collected 时说明没有数据来源。
//
// 全程不连设备、不连库。用法：
//   /home/xumai/.workbuddy/binaries/node/versions/22.22.2/bin/node render.mjs

import { createRequire } from "node:module"
const require = createRequire(import.meta.url)
const { JSDOM, VirtualConsole } = require(
  process.env.NP_JSDOM
  || "/home/xumai/.workbuddy/binaries/node/workspace/node_modules/jsdom")
import fs from "node:fs"
import path from "node:path"

const ROOT = path.resolve(import.meta.dirname, "..", "..")
const STATIC = path.join(ROOT, "frontend", "static")
const read = (p) => fs.readFileSync(path.join(STATIC, p), "utf8")
const html = read("index.html")
const tick = (ms = 160) => new Promise((r) => setTimeout(r, ms))

const ITEMS = [
  {
    id: 1, event_type: "isolate_escalate_shutdown", severity: "warning",
    mac_address: "aa:bb:cc:dd:ee:01", ip_address: "10.0.0.9",
    switch_id: 7, switch_name: "sw-7", switch_ip: "10.0.0.7",
    port_ifindex: 8, port_name: "GE0/0/8", port_role: "user",
    source_channel: "collect", handled: false,
    detail: "连续 3 次未授权，已 shutdown；进入人工处理",
    created_at: "2026-11-24T01:00:00Z",
  },
  {
    id: 2, event_type: "offline", severity: "info",
    mac_address: "aa:bb:cc:dd:ee:02", ip_address: null,
    switch_id: 9, switch_name: null, switch_ip: null,
    port_ifindex: null, port_name: null, port_role: null,
    source_channel: "collect", handled: false, detail: null,
    created_at: "2026-11-24T01:00:01Z",
  },
  // 「未能定位」那一档（2026-11-24）：`switch_id` 与端口全空，`detail` 是成因码。
  // 这一行在界面上**不能**显示成和「查不到」一样的「—」。
  {
    id: 3, event_type: "uplink_only", severity: "warning",
    mac_address: "aa:bb:cc:dd:ee:03", ip_address: null,
    switch_id: null, switch_name: null, switch_ip: null,
    port_ifindex: null, port_name: null, port_role: "unknown",
    source_channel: "collect", handled: false, detail: "uplink_only",
    created_at: "2026-11-24T01:00:02Z",
  },
]

async function mount(freshness, events, errors) {
  const dom = new JSDOM(html, {
    url: "http://localhost/", runScripts: "outside-only", pretendToBeVisual: true,
    virtualConsole: new VirtualConsole(),
  })
  const { window } = dom
  window.sessionStorage.setItem("netpulse_token", "render-check-token")
  window.sessionStorage.setItem("netpulse_user", "admin")
  window.matchMedia = () => ({
    matches: false, media: "", onchange: null,
    addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false },
  })
  window.confirm = () => true
  window.alert = () => {}
  window.requestAnimationFrame = (cb) => setTimeout(() => cb(Date.now()), 0)
  window.cancelAnimationFrame = (id) => clearTimeout(id)
  window.onerror = (msg) => errors.push(String(msg))

  // 记下每次请求的 URL：`located` 是查询参数，只在网络层看得见，渲染结果看不出来。
  const calls = []
  window.fetch = async (url) => {
    const u = String(url)
    calls.push(u)
    const ok = (data) => ({ ok: true, status: 200,
      json: async () => ({ code: 0, message: "ok", data }) })
    if (u.includes("/api/v1/events")) {
      return ok({ items: events, total: events.length, limit: 20, offset: 0 })
    }
    if (u.includes("/api/v1/collect/freshness")) return ok(freshness)
    if (u.includes("/api/v1/switches")) {
      return ok([{ id: 7, name: "sw-7", ip_address: "10.0.0.7",
        status: "online", is_active: true }])
    }
    return ok([])
  }

  for (const file of ["vendor/vue.global.prod.js", "vendor/element-plus.full.min.js",
    "vendor/zh-cn.min.js"]) {
    window.eval(read(file))
  }
  window.eval(read("app.js"))
  await tick(900)

  const doc = window.document
  const results = []
  const check = (name, ok, extra = "") => {
    results.push({ name, ok })
    fs.writeSync(1, (ok ? "OK   " : "FAIL ") + name
      + (extra ? " — " + extra : "") + "\n")
  }

  const item = [...doc.querySelectorAll(".el-menu-item")]
    .find((el) => el.textContent.trim() === "告警")
  if (item) {
    item.dispatchEvent(new window.MouseEvent("click", { bubbles: true }))
    await tick(700)
  }
  return { dom, doc, check, results, calls, has: (s) => doc.body.textContent.includes(s), tick }
}

const FRESH = {
  period_sec: 90, threshold_sec: 180, last_collect_at: "2026-11-24T00:50:00Z",
  age_sec: 600, stale: false, never_collected: false, active_count: 77,
  stale_count: 0,
}

async function scenario(label, fresh, events, body) {
  const errors = []
  const ctx = await mount(fresh, events, errors)
  try {
    body && await body(ctx)
    ctx.check(`${label} / 0 渲染期异常`, errors.length === 0,
      errors.slice(0, 2).join(" | "))
  } finally {
    ctx.dom.window.close()
  }
  return ctx.results
}

const all = []

all.push(...await scenario("① 有数据", FRESH, ITEMS, async (c) => {
  const headers = [...c.doc.querySelectorAll(".el-table__header th")]
    .map((el) => el.textContent.trim())
  c.check("表头有「交换机」列", headers.includes("交换机"), headers.join("|"))
  c.check("表头有「IP」列", headers.includes("IP"), headers.join("|"))
  c.check("详情列表头还在", headers.includes("详情"), headers.join("|"))

  c.check("交换机名渲染出来了", c.has("sw-7"))
  c.check("交换机管理 IP 渲染成第二行", c.has("10.0.0.7"))
  c.check("设备已删（有 id 无名）时退回「#id」而不是消失", c.has("#9"))

  c.check("类型翻中文（已升级关断）", c.has("已升级关断"))
  c.check("类型原串不再直接出现", !c.has("isolate_escalate_shutdown"))
  c.check("级别翻中文（警告）", c.has("警告"), c.doc.body.textContent.slice(0, 160))
  c.check("角色翻中文（接入）", c.has("接入"))
  c.check("IP 有值就显示值", c.has("10.0.0.9"))
  c.check("详情文本完整渲染", c.has("连续 3 次未授权"))

  const tipCells = c.doc.querySelectorAll(".el-tooltip")
  c.check("detail 列有 show-overflow-tooltip 的单元格", tipCells.length > 0,
    String(tipCells.length))

  c.check("类型筛选分组标题在 DOM 里（隔离看护）", c.has("隔离看护"))
  c.check("下发类选项在 DOM 里（已下发阻断）", c.has("已下发阻断"))

  // 2026-11-24 信噪比：默认只看可定位的，`located` 是查询参数、渲染结果看不出来，
  // 所以断言必须落在**请求 URL** 上，否则「默认没过滤」这种缺陷界面完全正常。
  const eventCalls = c.calls.filter((u) => u.includes("/api/v1/events"))
  c.check("默认请求只取可定位（located=1）", eventCalls.length > 0
    && eventCalls.every((u) => u.includes("located=1")),
    eventCalls.slice(-2).join(" | "))

  c.check("未定位行的类型翻中文", c.has("未定位（仅上联可见）"))
  c.check("uplink_only 原串不再出现在页面上", !c.has("uplink_only"),
    c.doc.body.textContent.slice(0, 200))
  c.check("未定位行的位置列给成因而不是「—」", c.has("仅上联可见"))
  c.check("未定位行的详情翻成中文", c.has("仅在本机非终端口可见"))
  c.check("筛选栏有「含未能定位」开关", c.has("含未能定位"))
}))

all.push(...await scenario("② stale 空列表", { ...FRESH, stale: true, age_sec: 9999 },
  [], async (c) => {
    c.check("空态指向顶部横幅", c.has("采集已停摆（见顶部提示）"),
      c.doc.body.textContent.slice(0, 200))
    c.check("空态明说「空列表不等于没有事件」", c.has("空列表不等于没有事件"))
  }))

all.push(...await scenario("③ 从未采集过", { ...FRESH, never_collected: true,
  last_collect_at: null, age_sec: null }, [], async (c) => {
    c.check("说明系统还没有采集过设备", c.has("系统还没有采集过任何设备"))
    c.check("说明列表为空只表示没有数据来源", c.has("没有数据来源"))
  }))

all.push(...await scenario("④ 勾选「含未能定位」", FRESH, ITEMS, async (c) => {
  const box = [...c.doc.querySelectorAll(".el-checkbox")]
    .find((el) => el.textContent.includes("含未能定位"))
  c.check("能找到「含未能定位」勾选框", !!box)
  if (!box) return
  box.querySelector("input").click()
  await c.tick(600)

  const eventCalls = c.calls.filter((u) => u.includes("/api/v1/events"))
  // 只看**最后一次**：首次加载（默认视图）一定带 located=1，那是设计如此。
  const last = eventCalls[eventCalls.length - 1] || ""
  c.check("勾选后最后一次请求不再带 located（不过滤）", !last.includes("located="),
    last)
  c.check("勾选前后确实发了两次请求", eventCalls.length >= 2, String(eventCalls.length))
  c.check("勾选后出现这一档的语义说明", c.has("已包含"))
  c.check("勾选后仍说明「而非查询失败」", c.has("而非查询失败"))
}))

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, `\n${all.length - failed.length}/${all.length} PASS\n`)
process.exit(failed.length ? 1 : 0)
