// 2026-11-10 阶段性体检：前端三处修复的真 Vue / Element Plus 挂载验收（jsdom）。
//
//   ① 能力页收到一行**完全没有 capabilities** 的降级数据，不许退回「整页只剩
//      页头」的事故形状（loadCapabilities 补齐四项默认形状）；
//   ② trap 事件页空列表的文案必须说清「进程启动以来累计」，不能拿累计计数
//      冒充当前筛选窗口的结论；
//   ③ 下发轮询第一次请求失败后仍会安排下一次，最终能走到 applied 结果页。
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

const NAME_MISSING = "241.90|能力字段缺失"
const NAME_OK = "241.21|4#1F_LT"

function fullRow(name = NAME_OK) {
  const detail = {
    target_hosts: [], notify_view: "HWview", view_covers_trap: true,
    global_switch: "enable", ifnet_feature_on: false, feature_lines: [],
    missing: ["target-host"], unverified: ["IFNET 开关"],
    receive_address: "192.127.32.11", receive_address_configured: true,
    push: { packs: [], order: [], uncovered: ["target-host"] },
  }
  return {
    switch_id: 319, name, ip_address: "192.127.241.21",
    firmware: "V100R006C05", online: true, reach: "online", status_fresh: true,
    backup_at: "2026-11-10T03:35:57Z", verified_at: "2026-11-10T03:35:57Z",
    evidence_at: "2026-11-10T03:35:57Z", evidence_age_days: 0.2,
    backup_stale: false, unchanged_verified: false,
    snmp_user: "u2", trap_users: ["u2"],
    capabilities: {
      trap_send: { code: "trap_send", state: "partial", pushable: false,
        summary: "缺 target-host", detail },
      syslog_center: { code: "syslog_center", state: "ok", pushable: false,
        summary: "具备 ×1", detail: {} },
      clock_timezone: { code: "clock_timezone", state: "ok", pushable: false,
        summary: "具备 +08:00", detail: {} },
      ntp_server: { code: "ntp_server", state: "ok", pushable: false,
        summary: "具备 ×1", detail: {} },
    },
  }
}

function capData(rows) {
  return {
    receive_address: "192.127.32.11", receive_address_source: "web",
    receive_address_warning: null, receive_address_env_conflict: false,
    status_window_sec: 300, backup_stale_days: 7,
    summary: {
      total: rows.length, online: rows.length, offline: 0, status_unknown: 0,
      stale_backup: 0,
      pushable: rows.filter((r) => r.capabilities && r.capabilities.trap_send
        && r.capabilities.trap_send.pushable).length,
      trap: { ok: 0, partial: rows.length, none: 0, no_backup: 0 },
    },
    rows,
  }
}

const PUBLISHED = {
  packets_seen: 12, decoded_ok: 12,
  counts: { accepted: 7, ignored_type: 5, suppressed_debounce: 0 },
  reconcile: { ok: true, gaps: [] },   // 模板直读 `.ok`，桩里少这一项会整段不渲染
  ignored_by_oid: {}, ignored_by_source: {},
  published_at: new Date().toISOString(),
}

async function mount(label, { hash = "#capabilities", rows = [fullRow()],
  fetchHook, exposeSetup = false } = {}) {
  const errors = []
  const vc = new VirtualConsole()
  vc.on("jsdomError", (e) => errors.push("jsdomError: " + e.message))
  vc.on("error", (...args) => errors.push("console.error: " + args.join(" ")))
  vc.on("warn", (...args) => {
    const text = args.join(" ")
    if (text.includes("[Vue warn]")) errors.push("console.warn: " + text)
  })
  const dom = new JSDOM(html, {
    url: "http://127.0.0.1:8080/" + hash,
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
  window.confirm = () => true
  window.alert = () => {}

  const calls = []
  window.fetch = async (url, options) => {
    const u = String(url)
    const method = (options && options.method) || "GET"
    calls.push(method + " " + u)
    if (fetchHook) {
      const hooked = await fetchHook(u, options, calls)
      if (hooked) return hooked
    }
    if (u.includes("/api/v1/switch-capabilities")) {
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: capData(rows) }) }
    }
    if (u.includes("/api/v1/trap/events")) {
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok",
          data: { items: [], total: 0, counts: {} } }) }
    }
    if (u.includes("/api/v1/trap/stats")) {
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok",
          data: { published: PUBLISHED, counts: {}, window_hours: 24,
            last_ingest: null, device_side_suppression: {} } }) }
    }
    return { ok: true, status: 200,
      json: async () => ({ code: 0, message: "ok", data: [] }) }
  }

  for (const file of ["vendor/vue.global.prod.js", "vendor/element-plus.full.min.js",
    "vendor/zh-cn.min.js"]) {
    window.eval(read(file))
  }
  let js = read("app.js")
  if (exposeSetup) {
    // 验收桩：把 setup 里的几个 ref / 函数挂到 window，直接驱动轮询，
    // 不必走完「选台 → 预演 → 勾确认 → apply」整条 UI 流程。产品源码不改。
    const at = js.lastIndexOf("\n    return {")
    if (at < 0) throw new Error("app.js 里找不到 setup 的 return 块")
    js = js.slice(0, at)
      + "\n    window.__npSetup = { trapPushTicket, trapPushStage, trapPushBusy, "
      + "trapPushError, trapPushPoll, trapPushResult };\n"
      + js.slice(at)
  }
  window.eval(js)
  await tick(900)

  const doc = window.document
  const results = []
  const check = (name, ok, extra = "") => {
    results.push({ name, ok })
    fs.writeSync(1, (ok ? "OK   " : "FAIL ") + label + " / " + name
      + (extra ? " — " + extra : "") + "\n")
  }
  return { dom, window, doc, errors, calls, check, results,
    has: (s) => doc.body.textContent.includes(s) }
}

const all = []

// ① 能力页的降级数据：整行没有 capabilities。
{
  const degraded = { switch_id: 990, name: NAME_MISSING,
    ip_address: "192.127.241.90", online: true, reach: "online" }
  const ctx = await mount("① 能力字段缺失", { rows: [degraded, fullRow()] })
  try {
    ctx.check("Vue 挂载、0 渲染期异常",
      ctx.has("设备能力自检") && ctx.errors.length === 0,
      ctx.errors.slice(0, 2).join(" | "))
    ctx.check("降级行仍被画出来（没有整段渲染中断）", ctx.has(NAME_MISSING))
    ctx.check("正常行也照旧画出来", ctx.has(NAME_OK))
    ctx.check("补齐的默认值给出「—」而不是空白页",
      ctx.doc.querySelectorAll(".el-table__row").length >= 2)
  } finally {
    ctx.dom.window.close()
  }
  all.push(...ctx.results)
}

// ② trap 事件页空态：累计计数不许冒充窗口结论。
{
  const ctx = await mount("② 空态文案口径", { hash: "#trap", rows: [] })
  try {
    if (process.env.NP_DEBUG) {
      fs.writeSync(1, "DEBUG trap calls: " + ctx.calls.join(" | ") + "\n")
      fs.writeSync(1, "DEBUG empty text: "
        + [...ctx.doc.querySelectorAll(".el-empty__description")]
          .map((e) => e.textContent).filter((s) => s.includes("累计")).join(" | ") + "\n")
    }
    ctx.check("空列表给出非空废话的解释", ctx.has("自启动以来累计忽略过"))
    ctx.check("点名累计忽略的条数", ctx.has("5 条非链路事件"))
    ctx.check("不再声称「这个窗口内只有非链路事件」",
      !ctx.has("这个窗口内只有非链路事件"))
    ctx.check("同时说清当前筛选条件下没有事件",
      ctx.has("当前筛选条件下没有事件"))
  } finally {
    ctx.dom.window.close()
  }
  all.push(...ctx.results)
}

// ③ 下发轮询：第一次请求抛错，仍要安排下一次并最终走到结果。
{
  let ticketCalls = 0
  const ticketBody = {
    ticket_id: "ticket-retry", pack: "trap-target", form: "trap",
    target_address: "192.127.32.11", security_name: "u2",
    dry_run_digest: "digest-retry", op_state: "applied",
    items: [{ switch_id: 319, name: NAME_OK, ip_address: "192.127.241.21",
      state: "applied", commands_sent: [], startup_saved: false }],
    summary: { applied: 1 },
  }
  const ctx = await mount("③ 轮询失败重试", {
    exposeSetup: true,
    fetchHook: async (u) => {
      if (!u.includes("/tickets/")) return null
      ticketCalls += 1
      if (ticketCalls === 1) throw new Error("模拟反代 502")
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok",
          data: { ticket_id: "ticket-retry", op_state: "applied",
            response_status: 200, created_at: "2026-11-10T09:30:00Z",
            result: ticketBody } }) }
    },
  })
  try {
    const setup = ctx.window.__npSetup
    ctx.check("拿到注入的 setup 句柄（能直接驱动轮询）", !!setup)
    if (process.env.NP_DEBUG) {
      fs.writeSync(1, "DEBUG errors: " + ctx.errors.slice(0, 3).join(" | ") + "\n")
    }
    if (setup) {
      setup.trapPushTicket.value = "ticket-retry"
      setup.trapPushStage.value = "sending"
      setup.trapPushBusy.value = true
      await setup.trapPushPoll(0)
      ctx.check("第一次失败后没有把 busy 直接清掉（仍在重试）",
        setup.trapPushBusy.value === true)
      ctx.check("第一次失败给出了「正在重试」的说明",
        String(setup.trapPushError.value).includes("正在重试"))
      await tick(2400)
      ctx.check("失败后真的发起了第二次轮询", ticketCalls >= 2,
        "ticketCalls=" + ticketCalls)
      ctx.check("第二次拿到 applied 后进入结果页",
        setup.trapPushStage.value === "done",
        "stage=" + setup.trapPushStage.value)
    }
  } finally {
    ctx.dom.window.close()
  }
  all.push(...ctx.results)
}

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, "\n合计 " + all.length + " 条，失败 " + failed.length + " 条\n")
process.exit(failed.length ? 1 : 0)
