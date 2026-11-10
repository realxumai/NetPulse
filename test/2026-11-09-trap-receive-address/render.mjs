// §30.14 真 Vue / Element Plus 挂载验收（jsdom）。
//
// 用户要的是「在网页中设置 trap 接收地址」。这里用真编译器挂载 index.html +
// app.js，逐个场景验证设置卡的渲染与交互，专抓渲染期 TypeError（capSummary
// 事故就是这么漏出去的）。沙箱 chrome 在 4GB ulimit -v 下 core dump，跑不了
// 真浏览器；jsdom 是本地唯一能真挂载 Vue 的通道。
//
// 六个场景：未配置 / 保存 / 非法地址 / env 冲突 / 清除 / 旧 API 过渡态。
// 全程不连设备、不连库、不改任何真实文件。
//
// 用法：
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
const SETTINGS = "/api/v1/settings/trap-receive-address"
const tick = (ms = 160) => new Promise((r) => setTimeout(r, ms))

const state = (extra = {}) => ({
  address: null, source: "unset", stored_address: null, env_address: null,
  env_conflict: false, warning: null, updated_at: null, updated_by: null,
  env_key: "TRAP_RECEIVE_ADDRESS", ...extra,
})

function capData(address) {
  return {
    receive_address: address, receive_address_source: address ? "web" : "unset",
    receive_address_warning: null, receive_address_env_conflict: false,
    status_window_sec: 300, backup_stale_days: 7,
    summary: {
      total: 0, online: 0, offline: 0, status_unknown: 0, stale_backup: 0,
      pushable: 0, trap: { ok: 0, partial: 0, none: 0, no_backup: 0 },
    },
    rows: [],
  }
}

async function mount(label, initial, opts = {}) {
  const errors = []
  const vc = new VirtualConsole()
  vc.on("jsdomError", (e) => errors.push("jsdomError: " + e.message))
  vc.on("error", (...args) => errors.push("console.error: " + args.join(" ")))
  vc.on("warn", (...args) => {
    const text = args.join(" ")
    if (text.includes("[Vue warn]")) errors.push("console.warn: " + text)
  })

  const dom = new JSDOM(html, {
    url: "http://127.0.0.1:8080/#capabilities",
    runScripts: "outside-only", pretendToBeVisual: true, virtualConsole: vc,
  })
  const { window } = dom
  window.sessionStorage.setItem("netpulse_token", "render-check-token")
  window.sessionStorage.setItem("netpulse_user", "admin")
  window.requestAnimationFrame = (cb) => setTimeout(() => cb(Date.now()), 0)
  window.cancelAnimationFrame = (id) => clearTimeout(id)
  window.matchMedia = () => ({
    matches: false, media: "", onchange: null,
    addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false },
  })
  window.confirm = () => (opts.confirmAnswer !== false)
  window.alert = () => {}

  const posts = []
  let capCalls = 0
  // 真后端 GET 会读到刚 POST 的值；夹具必须记住状态，否则「保存后重读」
  // 会被打回初始值，那测的是假的后端。
  let current = initial
  window.fetch = async (url, options) => {
    const u = String(url)
    if (u.includes(SETTINGS)) {
      if (options && options.method === "POST") {
        posts.push(JSON.parse(options.body))
        current = opts.afterPost ? opts.afterPost(posts.at(-1)) : state()
        return { ok: true, status: 200,
          json: async () => ({ code: 0, message: "ok", data: current }) }
      }
      if (opts.settingsStatus) {
        return { ok: false, status: opts.settingsStatus,
          json: async () => ({ detail: "Not Found" }) }
      }
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: current }) }
    }
    if (u.includes("/api/v1/switch-capabilities")) {
      capCalls += 1
      // 保存后能力端点重算：把此刻生效的地址当成新的「指向」。
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: capData(current.address) }) }
    }
    return { ok: true, status: 200,
      json: async () => ({ code: 0, message: "ok", data: [] }) }
  }

  for (const file of ["vendor/vue.global.prod.js", "vendor/element-plus.full.min.js",
    "vendor/zh-cn.min.js"]) {
    window.eval(read(file))
  }
  window.eval(read("app.js"))
  await tick(900)

  const doc = window.document
  const has = (s) => doc.body.textContent.includes(s)
  const buttonWith = (text) => [...doc.querySelectorAll("button")]
    .find((b) => b.textContent.includes(text))
  const addressInput = () => [...doc.querySelectorAll("input")]
    .find((i) => (i.placeholder || "").includes("192.127.32.11"))
  const results = []
  const check = (name, ok, extra = "") => {
    results.push({ name, ok })
    fs.writeSync(1, (ok ? "OK   " : "FAIL ") + label + " / " + name
      + (extra ? " — " + extra : "") + "\n")
  }
  const typeAddress = async (value) => {
    const box = addressInput()
    if (!box) return false
    box.value = value
    box.dispatchEvent(new window.Event("input", { bubbles: true }))
    await tick()
    return true
  }
  const click = async (text) => {
    const btn = buttonWith(text)
    if (!btn) return false
    btn.click()
    await tick(opts.postWait || 500)
    return true
  }

  check("Vue 挂载、0 渲染期异常", has("设备能力自检") && errors.length === 0,
    errors.slice(0, 2).join(" | "))
  return { dom, doc, has, check, buttonWith, addressInput, typeAddress,
    click, posts, getCapCalls: () => capCalls, results }
}

async function scenario(label, initial, opts, body) {
  const ctx = await mount(label, initial, opts)
  try {
    await body(ctx)
  } finally {
    ctx.dom.window.close()   // 关掉 app.js 的自动刷新 setInterval
  }
  return ctx.results
}

const all = []

// ① 未配置：设置卡显示来源与后果，不给「已配置」的假象。
all.push(...await scenario("① 未配置", state(), {}, async (c) => {
  c.check("设置卡标题与优先级说明", c.has("trap 接收地址") && c.has("网页设置 > 环境变量"))
  c.check("来源标为未配置", c.has("当前来源：未配置"))
  c.check("生效值显示未配置", c.has("生效值：未配置"))
  c.check("明确降级后果", c.has("指向未核"))
  c.check("地址输入框在位", !!c.addressInput())
  c.check("清除按钮在未设置时禁用",
    !!c.buttonWith("清除网页设置") && c.buttonWith("清除网页设置").disabled)
}))

// ② 保存：真 POST、confirm=true、成功后立即重算能力判据。
all.push(...await scenario("② 保存 192.127.32.11", state(), {
  afterPost: (body) => state({ address: body.address, source: "web",
    stored_address: body.address, updated_at: "2026-11-09T08:00:00Z",
    updated_by: "admin" }),
}, async (c) => {
  c.check("填入地址", await c.typeAddress("192.127.32.11"))
  c.check("点保存设置", await c.click("保存设置"))
  c.check("POST 带 confirm=true 与地址",
    c.posts.length === 1 && c.posts[0].confirm === true
      && c.posts[0].address === "192.127.32.11",
    JSON.stringify(c.posts[0] || {}))
  c.check("提示已保存且无需重启", c.has("已保存 192.127.32.11") && c.has("无需重启"))
  c.check("来源切到网页设置", c.has("当前来源：网页设置"))
  c.check("能力判据按新地址重算", c.getCapCalls() >= 2
    && c.has("target-host 指向 192.127.32.11"), "capCalls=" + c.getCapCalls())
}))

// ③ 非法地址：前端本地拦，不发 POST，露中文文案不露字段码。
all.push(...await scenario("③ 非法地址", state(), {}, async (c) => {
  c.check("填入非法地址", await c.typeAddress("999.1.1.1"))
  c.check("点保存设置", await c.click("保存设置"))
  c.check("没有发出 POST", c.posts.length === 0, "posts=" + c.posts.length)
  c.check("中文错误提示", c.has("接收地址不是可用的 IPv4"))
  c.check("不露错误码", !c.has("receive_address:"))
}))

// ④ env 冲突：说清「生效的是网页设置」，避免运维改 env 后误判。
all.push(...await scenario("④ env 冲突", state({
  address: "192.127.32.99", source: "web", stored_address: "192.127.32.99",
  env_address: "192.127.32.11", env_conflict: true,
  updated_at: "2026-11-09T08:00:00Z", updated_by: "admin",
}), {}, async (c) => {
  c.check("生效值取网页设置", c.has("192.127.32.99") && c.has("当前来源：网页设置"))
  c.check("环境变量值也如实显示", c.has("环境变量当前是") && c.has("192.127.32.11"))
  c.check("冲突警示点明谁生效", c.has("生效的是网页设置"))
  c.check("保存人/时刻可见", c.has("由 admin 保存"))
}))

// ⑤ 清除：回落未配置，按钮禁用，POST 地址为空串。
all.push(...await scenario("⑤ 清除网页设置", state({
  address: "192.127.32.11", source: "web", stored_address: "192.127.32.11",
}), {
  afterPost: () => state(),
}, async (c) => {
  c.check("清除按钮可用", !!c.buttonWith("清除网页设置")
    && !c.buttonWith("清除网页设置").disabled)
  c.check("点清除", await c.click("清除网页设置"))
  c.check("POST 地址为空串", c.posts.length === 1 && c.posts[0].address === "",
    JSON.stringify(c.posts[0] || {}))
  c.check("提示已清除", c.has("已清除网页设置"))
  c.check("回到未配置", c.has("当前来源：未配置"))
}))

// ⑥ 旧 API：404 不能伪装成「地址没配」，编辑控件不显示。
all.push(...await scenario("⑥ 旧 API 过渡态", state(), {
  settingsStatus: 404,
}, async (c) => {
  c.check("明确提示要重启 API", c.has("netpulse-api 还是旧进程"))
  c.check("不显示保存/清除控件", !c.buttonWith("保存设置") && !c.addressInput())
  c.check("仍能显示能力页", c.has("设备能力自检"))
}))

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, "\n" + (failed.length
  ? "失败 " + failed.length + " 条：\n" + failed.map((f) => "  - " + f.name).join("\n")
  : "全部通过（" + all.length + " 条，真 Vue/Element Plus 挂载，未连设备/未连库）") + "\n")
process.exit(failed.length ? 1 : 0)
