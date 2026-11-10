// §30.23 真 Vue / Element Plus 挂载验收（jsdom）：trap 页的「非链路已忽略」明细。
//
// 三件事在界面上要说清：
//   ① 有 OID 明细时，悬停能看到**哪一类事件**被挡、各几条、来自哪台；
//   ② 旧版本 listener（没上报这一项）时必须说「没上报」，不能显示成「没有忽略事件」；
//   ③ 上报了但确实没有忽略事件时，是另一句话（`{}` 与 `null` 不许同形）。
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

const MSTP = "1.3.6.1.4.1.2011.5.25.207.2.2"
const VTY = "1.3.6.1.4.1.2011.5.25.207.1.1"

function statsBody(ignoredByOid, ignoredCount = 3) {
  return {
    published: {
      packets_seen: 12, decoded_ok: 12, rejected: 0,
      counts: { accepted: 9, ignored_type: ignoredCount },
      counted: 12,
      published_at: new Date().toISOString(),
      registration: { registered: { device: 77 }, skipped: {}, failed: 0 },
      ignored_by_source: { "192.127.241.21": ignoredCount },
      ignored_by_oid: ignoredByOid,
      reconcile: { ok: true, gaps: [] },
    },
    counts: [], window_hours: 24, last_ingest: null,
    device_side_suppression: "not_implemented",
  }
}

async function mount(label, stats, errors) {
  const dom = new JSDOM(html, {
    url: "http://localhost/", runScripts: "outside-only", pretendToBeVisual: true,
    virtualConsole: new VirtualConsole(),
  })
  const { window } = dom
  // 签好的会话：不设 token 会停在登录页，下面所有断言都只是在读登录页文案
  // （2026-11-09 那次就踩过，整页「用户名密码登录」还以为模板没渲染）。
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

  window.fetch = async (url) => {
    const u = String(url)
    const ok = (data) => ({ ok: true, status: 200,
      json: async () => ({ code: 0, message: "ok", data }) })
    if (u.includes("/api/v1/trap/stats")) return ok(stats)
    if (u.includes("/api/v1/trap/events")) {
      return ok({ events: [], total: 0, limit: 15, offset: 0 })
    }
    if (u.includes("/api/v1/switches")) {
      return ok([{ id: 319, name: "241.21|4#1F_LT", ip_address: "192.127.241.21",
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
    fs.writeSync(1, (ok ? "OK   " : "FAIL ") + label + " / " + name
      + (extra ? " — " + extra : "") + "\n")
  }

  // 切到 trap 页：菜单项 index="trap"
  const item = [...doc.querySelectorAll(".el-menu-item")]
    .find((el) => el.textContent.trim() === "trap 事件")
  if (item) {
    item.dispatchEvent(new window.MouseEvent("click", { bubbles: true }))
    await tick(700)
  }
  return { dom, doc, check, results, has: (s) => doc.body.textContent.includes(s), tick }
}

function tagWith(doc, text) {
  return [...doc.querySelectorAll(".el-tag")]
    .find((el) => el.textContent.includes(text))
}

async function scenario(label, stats, body) {
  const errors = []
  const ctx = await mount(label, stats, errors)
  try {
    body && await body(ctx)
    ctx.check("0 渲染期异常", errors.length === 0, errors.slice(0, 2).join(" | "))
  } finally {
    ctx.dom.window.close()   // 关掉 app.js 的自动刷新 setInterval
  }
  return ctx.results
}

const all = []

// ① 有明细：tag 在、悬停后能看到 OID / 条数 / 来源
all.push(...await scenario("① 有 OID 明细", statsBody({
  [MSTP]: { count: 2, sources: { "192.127.241.21": 2 } },
  [VTY]: { count: 1, sources: { "192.127.241.27": 1 } },
}), async (c) => {
  const tag = tagWith(c.doc, "非链路已忽略")
  c.check("健康条上有「非链路已忽略 3」", !!tag && tag.textContent.includes("3"))
  c.check("tag 上写明了可以悬停看明细",
    !!tag && tag.textContent.includes("悬停看是哪类"), tag && tag.textContent)

  if (tag) {
    tag.dispatchEvent(new c.dom.window.MouseEvent("mouseenter", { bubbles: false }))
    await c.tick(400)
  }
  c.check("弹出层里出现第一个 OID", c.has(MSTP), c.doc.body.textContent.slice(0, 200))
  c.check("弹出层里出现第二个 OID", c.has(VTY))
  c.check("显示条数（2 条 / 1 条）",
    c.has("2 条") && c.has("1 条"))
  c.check("显示来源与次数", c.has("192.127.241.21×2") && c.has("192.127.241.27×1"))
  c.check("说清「名字要回设备上对 Trap-Name 列」",
    c.has("display snmp-agent trap all") && c.has("不猜名字"))
}))

// ② 旧版本 listener：`ignored_by_oid` 为 null ⇒ 必须说「没上报」，不许说「没有事件」
all.push(...await scenario("② 旧进程未上报", statsBody(null), async (c) => {
  const tag = tagWith(c.doc, "非链路已忽略")
  c.check("tag 仍在（总数可信）", !!tag)
  if (tag) {
    tag.dispatchEvent(new c.dom.window.MouseEvent("mouseenter", { bubbles: false }))
    await c.tick(400)
  }
  c.check("说「没有上报 OID 明细」", c.has("没有上报 OID 明细"))
  c.check("并说明需要重启 netpulse-trap-listener",
    c.has("netpulse-trap-listener"))
  c.check("没有把「没上报」说成「没有忽略事件」",
    !c.has("没有任何被忽略的事件"))
}))

// ③ 上报了但为空：另一句话
all.push(...await scenario("③ 上报了但为空", statsBody({}), async (c) => {
  const tag = tagWith(c.doc, "非链路已忽略")
  if (tag) {
    tag.dispatchEvent(new c.dom.window.MouseEvent("mouseenter", { bubbles: false }))
    await c.tick(400)
  }
  c.check("说「上报过，但没有任何被忽略的事件」",
    c.has("上报过，但没有任何被忽略的事件"))
  c.check("没有误报「没上报」", !c.has("没有上报 OID 明细"))
}))

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, `\n共 ${all.length} 项，失败 ${failed.length}\n`)
process.exit(failed.length ? 1 : 0)
