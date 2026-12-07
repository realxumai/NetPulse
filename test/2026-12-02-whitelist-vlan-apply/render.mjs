// 白名单「按当前位置落库授权 VLAN」界面验收（jsdom，2026-12-02）。
//
// 要钉住的不是「按钮好看」，而是四条会静默写错数据的接线：
//   ① 工具条入口能打开弹窗，且**默认预演不带 refresh 参数**（= 不重写已有观测值）；
//   ② 勾选「刷新已有观测值」后**重新预演**，请求带 refresh_observed=1，
//      弹窗里的「计划写入」跟着变——数字与落库参数必须同源；
//   ③ 点落库发出 POST，body 是 {confirm:true, refresh_observed:<勾选值>}；
//   ④ 二次确认被拒时**一个请求都不发**（误落库会改几百行授权属性）。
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

const WHITELISTS = [
  {
    id: 1, mac_address: "aa:bb:cc:dd:ee:01", ip_address: "10.0.0.9",
    device_name: "前台 PC", device_type: "PC", location: "1F",
    authorized_vlan: null, vlan_source: null, vlan_initialized_at: null,
    vlan_observed_at: null, current_vlan: 321, current_vlan_known: true,
    current_vlan_stale: false, current_vlan_observed_at: "2026-12-01T02:00:00Z",
    last_switch_ip: "10.0.0.7", last_switch_port: "GE0/0/8",
    status: "active", source: "manual", created_at: "2026-11-01T00:00:00Z",
  },
  {
    id: 2, mac_address: "aa:bb:cc:dd:ee:02", ip_address: null,
    device_name: "打印机", device_type: "打印机", location: "2F",
    authorized_vlan: 321, vlan_source: "manual", vlan_initialized_at: "2026-11-20T00:00:00Z",
    vlan_observed_at: null, current_vlan: 3500, current_vlan_known: true,
    current_vlan_stale: false, current_vlan_observed_at: "2026-12-01T02:00:00Z",
    last_switch_ip: "10.0.0.7", last_switch_port: "GE0/0/9",
    status: "active", source: "manual", created_at: "2026-11-01T00:00:00Z",
  },
]

const item = (mac, category, vlan, source, detail) => ({
  mac_address: mac, authorized_vlan: vlan, vlan_source: source,
  vlan_observed_at: "2026-12-01T02:00:00Z", before: null,
  category, detail,
})

// 两次预演给不同的 `writes`：只有重新算过，界面数字才会从 3 变 5。
const PREVIEW_DEFAULT = {
  total: 4, writes: 3, refresh_observed: false,
  counts: {
    observed_filled: 2, observed_stale_filled: 1, manual_skipped: 1,
    no_ledger_or_port: 0, vlan_unknown: 0, non_terminal: 0,
    no_config_evidence: 0, already_set: 0,
  },
  items: [
    item("aa:bb:cc:dd:ee:01", "observed_filled", 321, "observed", "在线且证据新鲜"),
    item("aa:bb:cc:dd:ee:02", "observed_stale_filled", 3500, "observed_stale", "台账离线"),
    item("aa:bb:cc:dd:ee:03", "observed_filled", 322, "observed", "在线且证据新鲜"),
    item("aa:bb:cc:dd:ee:04", "manual_skipped", 321, null, "人工值不覆盖"),
  ],
}
const PREVIEW_REFRESH = {
  ...PREVIEW_DEFAULT, writes: 5, refresh_observed: true,
  counts: { ...PREVIEW_DEFAULT.counts, already_set: 2 },
  items: PREVIEW_DEFAULT.items.concat([
    item("aa:bb:cc:dd:ee:05", "observed_filled", 323, "observed", "已有观测值，本次刷新"),
    item("aa:bb:cc:dd:ee:06", "observed_filled", 324, "observed", "已有观测值，本次刷新"),
  ]),
}

async function mount({ confirmAnswer = true } = {}) {
  const dom = new JSDOM(html, {
    url: "http://localhost/", runScripts: "outside-only", pretendToBeVisual: true,
    virtualConsole: new VirtualConsole(),
  })
  const { window } = dom
  const errors = []
  const calls = []
  const confirms = []
  window.sessionStorage.setItem("netpulse_token", "render-check-token")
  window.sessionStorage.setItem("netpulse_user", "admin")
  window.matchMedia = () => ({
    matches: false, media: "", onchange: null,
    addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false },
  })
  window.confirm = (prompt) => { confirms.push(String(prompt)); return confirmAnswer }
  window.alert = () => {}
  window.requestAnimationFrame = (cb) => setTimeout(() => cb(Date.now()), 0)
  window.cancelAnimationFrame = (id) => clearTimeout(id)
  window.onerror = (msg) => errors.push(String(msg))

  window.fetch = async (url, options = {}) => {
    const u = String(url)
    const method = (options.method || "GET").toUpperCase()
    calls.push({ url: u, method, body: options.body })
    const ok = (data) => ({ ok: true, status: 200,
      json: async () => ({ code: 0, message: "ok", data }) })
    if (u.includes("/api/v1/whitelists/vlan-init/apply") && method === "POST") {
      return ok({ written: 5, total: 6, refresh_observed: true, counts: {} })
    }
    if (u.includes("/api/v1/whitelists/vlan-init/preview")) {
      return ok(u.includes("refresh_observed=1") ? PREVIEW_REFRESH : PREVIEW_DEFAULT)
    }
    if (u.includes("/api/v1/whitelists?")) return ok(WHITELISTS)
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
  const button = (text) => [...doc.querySelectorAll("button.el-button")]
    .find((el) => (el.textContent || "").trim().includes(text))

  const menu = [...doc.querySelectorAll(".el-menu-item")]
    .find((el) => (el.textContent || "").trim() === "白名单")
  if (menu) {
    menu.dispatchEvent(new window.MouseEvent("click", { bubbles: true }))
    await tick(700)
  }
  return { dom, window, doc, errors, calls, confirms, check, results, button, tick,
    has: (s) => doc.body.textContent.includes(s) }
}

const all = []
const errorsAll = []

// —— ① 默认预演 + 弹窗内容 ——
{
  const ctx = await mount()
  try {
    ctx.check("工具条有「授权 VLAN 初始化」入口", !!ctx.button("授权 VLAN 初始化"))
    ctx.button("授权 VLAN 初始化")?.dispatchEvent(
      new ctx.window.MouseEvent("click", { bubbles: true }))
    await ctx.tick(600)
    const previewCalls = ctx.calls.filter((c) => c.url.includes("vlan-init/preview"))
    ctx.check("打开弹窗只预演一次", previewCalls.length === 1, JSON.stringify(previewCalls))
    ctx.check("默认预演不带 refresh_observed",
      previewCalls.length === 1 && !previewCalls[0].url.includes("refresh_observed"))
    ctx.check("弹窗标题说明「按当前位置落库」", ctx.has("按当前位置落库"))
    ctx.check("七类计数渲染（在线已填）", ctx.has("在线已填"))
    ctx.check("人工值原因可读", ctx.has("人工值不覆盖"))
    ctx.check("落库按钮显示计划条数", !!ctx.button("按当前位置落库（3 条）"),
      (ctx.button("按当前位置落库") || {}).textContent)

    // —— ② 勾选刷新 → 重新预演 ——
    const box = [...ctx.doc.querySelectorAll('.el-checkbox')]
      .find((el) => (el.textContent || "").includes("刷新已有观测值"))
    ctx.check("有「刷新已有观测值」勾选框", !!box)
    const input = box && box.querySelector("input[type=checkbox]")
    if (input) {
      input.click()
      await ctx.tick(600)
    }
    const refreshed = ctx.calls.filter(
      (c) => c.url.includes("vlan-init/preview") && c.url.includes("refresh_observed=1"))
    ctx.check("勾选后重新预演并带 refresh_observed=1", refreshed.length >= 1,
      JSON.stringify(ctx.calls.map((c) => c.url)))
    ctx.check("勾选后计划条数同步为 5", !!ctx.button("按当前位置落库（5 条）"),
      (ctx.button("按当前位置落库") || {}).textContent)

    // —— ③ 落库请求体 ——
    ctx.button("按当前位置落库")?.dispatchEvent(
      new ctx.window.MouseEvent("click", { bubbles: true }))
    await ctx.tick(700)
    const posts = ctx.calls.filter(
      (c) => c.method === "POST" && c.url.includes("vlan-init/apply"))
    ctx.check("落库发出一次 POST", posts.length === 1, String(posts.length))
    let body = {}
    try { body = JSON.parse(posts[0]?.body || "{}") } catch (_) { body = {} }
    ctx.check("落库 body 带 confirm:true", body.confirm === true, posts[0]?.body || "")
    ctx.check("落库 body 带勾选后的 refresh_observed", body.refresh_observed === true,
      posts[0]?.body || "")
    ctx.check("二次确认说了条数与覆盖规则",
      ctx.confirms.length === 1 && ctx.confirms[0].includes("5 条")
      && ctx.confirms[0].includes("人工设置的值不会被覆盖"), ctx.confirms.join(" | "))
    ctx.check("落库后刷新白名单列表",
      ctx.calls.filter((c) => c.url.includes("/api/v1/whitelists?")).length >= 2,
      JSON.stringify(ctx.calls.filter((c) => c.url.includes("/api/v1/whitelists?"))
        .map((c) => c.url)))
    ctx.check("落库后提示写入条数", ctx.has("授权 VLAN 已落库 5 条"))
  } finally {
    errorsAll.push(...ctx.errors)
    ctx.check("① 渲染期无异常", ctx.errors.length === 0, ctx.errors.slice(0, 2).join(" | "))
    all.push(...ctx.results)
    ctx.dom.window.close()
  }
}

// —— ④ 二次确认被拒 → 不发写请求 ——
{
  const ctx = await mount({ confirmAnswer: false })
  try {
    ctx.button("授权 VLAN 初始化")?.dispatchEvent(
      new ctx.window.MouseEvent("click", { bubbles: true }))
    await ctx.tick(600)
    ctx.button("按当前位置落库")?.dispatchEvent(
      new ctx.window.MouseEvent("click", { bubbles: true }))
    await ctx.tick(400)
    const posts = ctx.calls.filter((c) => c.url.includes("vlan-init/apply"))
    ctx.check("取消二次确认时一个落库请求都不发", posts.length === 0,
      JSON.stringify(posts))
    ctx.check("取消时弹窗仍开着", ctx.has("按当前位置落库"))
  } finally {
    errorsAll.push(...ctx.errors)
    ctx.check("② 渲染期无异常", ctx.errors.length === 0, ctx.errors.slice(0, 2).join(" | "))
    all.push(...ctx.results)
    ctx.dom.window.close()
  }
}

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, "\n" + (all.length - failed.length) + "/" + all.length
  + " 通过，渲染期异常 " + errorsAll.length + " 条\n")
process.exit(failed.length ? 1 : 0)
