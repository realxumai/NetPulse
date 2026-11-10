// §30.15 真 Vue / Element Plus 挂载验收（jsdom）。
//
// 用户报的三件事都要在界面上真的说得通，不能只改后端字符串：
//   1. 「缺 IFNET 开关，未证实」这句自相矛盾的文案要消失；
//   2. 「走查」这个术语要换成「只读预演」，并在对话框里解释清楚；
//   3. 列表说「可下发」、点进去说「无需下发」的矛盾要消失。
//
// 三个场景：
//   ① `.26` 形态（三件套齐、无 IFNET 显式行）→ 具备 + IFNET 待核，无下发入口，
//      但有「连设备核对（只读预演）」；
//   ② 真缺 target-host → 仍给「可下发」角标与「在此下发」；
//   ③ 核对走一遍 → 对话框是只读语义，预演结果把 noop 的原因说成人话。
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

//: `.26` 的三件套齐、只少那行显式 IFNET —— 正是用户看到「缺 IFNET 开关」的那台。
function rowIfnetOnly() {
  return {
    switch_id: 126, name: "241.26|4#3F_ICN", ip_address: "192.127.241.26",
    firmware: "V200R010C00SPC600", online: true, reach: "online",
    status_fresh: true, backup_at: "2026-11-09T03:35:57Z",
    verified_at: "2026-11-09T03:35:57Z", evidence_at: "2026-11-09T03:35:57Z",
    evidence_age_days: 0.2, backup_stale: false, unchanged_verified: false,
    capabilities: {
      trap_send: {
        code: "trap_send", state: "ok", pushable: false, summary: "具备",
        detail: {
          target_hosts: ["192.127.32.11"], notify_view: "HWview",
          view_covers_trap: true, global_switch: "enable",
          ifnet_feature_on: false, feature_lines: [],
          missing: [], unverified: ["IFNET 开关"],
          receive_address: "192.127.32.11", receive_address_configured: true,
          push: { packs: [], order: [], uncovered: [] },
        },
      },
      syslog_center: { code: "syslog_center", state: "none", pushable: false, summary: "无", detail: {} },
      clock_timezone: { code: "clock_timezone", state: "ok", pushable: false, summary: "具备 +08:00", detail: {} },
      ntp_server: { code: "ntp_server", state: "none", pushable: false, summary: "无", detail: {} },
    },
  }
}

//: 真缺 target-host（R024，白名单内）——「可下发」该照旧出现。
function rowMissingTarget() {
  const row = rowIfnetOnly()
  row.switch_id = 127
  row.ip_address = "192.127.241.27"
  row.firmware = "V200R024C00SPC500"
  row.capabilities.trap_send = {
    code: "trap_send", state: "partial", pushable: true,
    summary: "缺 target-host",
    detail: {
      target_hosts: [], notify_view: "HWview", view_covers_trap: true,
      global_switch: "enable", ifnet_feature_on: false, feature_lines: [],
      missing: ["target-host"], unverified: ["IFNET 开关"],
      receive_address: "192.127.32.11", receive_address_configured: true,
      push: {
        packs: [{ id: "trap-target", items: ["target-host"], requires_risk_confirmation: false }],
        order: ["trap-target"], uncovered: [],
      },
    },
  }
  return row
}

function capData(rows) {
  return {
    receive_address: "192.127.32.11", receive_address_source: "web",
    receive_address_warning: null, receive_address_env_conflict: false,
    status_window_sec: 300, backup_stale_days: 7,
    summary: {
      total: rows.length, online: rows.length, offline: 0, status_unknown: 0,
      stale_backup: 0, pushable: rows.filter((r) => r.capabilities.trap_send.pushable).length,
      trap: { ok: 0, partial: 0, none: 0, no_backup: 0 },
    },
    rows,
  }
}

const NOOP_TEXT = "链路 trap 的三块前置（notify-view / 全局开关 / feature 开关）"
  + "在本设备上已全部就绪；本包没有可写的动作。这三块是按设备 `display snmp-agent trap all`"
  + " 与 running config 的 Current 列现场读的，权威性高于离线配置文本。"

async function mount(label, rows, opts = {}) {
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
  window.confirm = () => true
  window.alert = () => {}

  const dryRuns = []
  window.fetch = async (url, options) => {
    const u = String(url)
    if (u.includes("/api/v1/switch-capabilities")) {
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: capData(rows) }) }
    }
    if (u.includes(":dry-run")) {
      dryRuns.push(JSON.parse((options && options.body) || "{}"))
      return { ok: true, status: 200, json: async () => ({ code: 0, message: "ok",
        data: {
          ticket_id: "ticket-render", pack: "snmp-link-trap", form: "trap",
          target_address: "", security_name: "u1", dry_run_digest: "digest",
          items: [{
            switch_id: rows[0].switch_id, name: rows[0].name,
            ip_address: rows[0].ip_address, state: opts.dryState || "noop",
            reason: "already_configured", reason_text: NOOP_TEXT,
            detail: { missing: { notify_view: false, global_switch: false,
                                feature_switch: false, feature_names_off: [] } },
          }],
          summary: { planned: 0, noop: 1, refused: 0 },
        } }) }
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
  const results = []
  const check = (name, ok, extra = "") => {
    results.push({ name, ok })
    fs.writeSync(1, (ok ? "OK   " : "FAIL ") + label + " / " + name
      + (extra ? " — " + extra : "") + "\n")
  }
  const buttons = () => [...doc.querySelectorAll("button")]
  const buttonWith = (text) => buttons().find((b) => b.textContent.includes(text))
  const exactTag = (text) => [...doc.querySelectorAll(".el-tag")]
    .find((t) => t.textContent.trim() === text)
  const click = async (el, wait = 500) => {
    if (!el) return false
    el.click()
    await tick(wait)
    return true
  }

  check("Vue 挂载、0 渲染期异常", has("设备能力自检") && errors.length === 0,
    errors.slice(0, 2).join(" | "))
  return { dom, doc, has, check, buttons, buttonWith, exactTag, click, dryRuns, results }
}

async function scenario(label, rows, opts, body) {
  const ctx = await mount(label, rows, opts)
  try {
    await body(ctx)
  } finally {
    ctx.dom.window.close()   // 关掉 app.js 的自动刷新 setInterval
  }
  return ctx.results
}

const all = []

// ① `.26` 的形态：三件套齐、只少那行显式 IFNET。
all.push(...await scenario("① 三件套齐 + 无显式 IFNET", [rowIfnetOnly()], {}, async (c) => {
  c.check("状态显示「具备」而不是「缺 IFNET 开关」",
    !!c.buttonWith("具备") && !c.has("缺 IFNET 开关"))
  c.check("「未证实」不再挂在状态后面", !c.has("IFNET 开关（未证实）"))
  c.check("出现独立的「IFNET 待核」灰标", !!c.exactTag("IFNET 待核"))
  c.check("没有「可下发」角标", !c.exactTag("可下发") && !c.exactTag("部分可下发"))

  await c.click(c.buttonWith("具备"))
  c.check("抽屉给出「离线证据覆盖不到，不是缺件」的说明",
    c.has("离线证据覆盖不到，不是缺件"))
  c.check("抽屉说明为什么配置备份证明不了（Current 列）",
    c.has("Current 列"))
  c.check("抽屉明确「不计入残缺、也不驱动下发」",
    c.has("不计入残缺、也不驱动下发"))
  c.check("抽屉没有「在此下发」（没有要补的件）",
    !c.buttonWith("在此下发（预填这台）"))
  c.check("抽屉给出「连设备核对（只读预演）」", !!c.buttonWith("连设备核对（只读预演）"))
  c.check("抽屉不再出现「走查」这个词", !c.has("走查"))
}))

// ② 真缺 target-host：可下发照旧，同时核对入口也在。
all.push(...await scenario("② 真缺 target-host", [rowMissingTarget()], {}, async (c) => {
  c.check("状态显示「缺 target-host」", c.has("缺 target-host"))
  c.check("仍给「可下发」角标", !!c.exactTag("可下发"))
  await c.click(c.buttonWith("缺 target-host"))
  c.check("抽屉给「在此下发（预填这台）」", !!c.buttonWith("在此下发（预填这台）"))
  c.check("抽屉同时给核对入口", !!c.buttonWith("连设备核对（只读预演）"))
  c.check("IFNET 待核仍标注（不影响状态）", c.has("IFNET 待核"))
}))

// ③ 核对走一遍：只读语义 + noop 的原因说成人话。
all.push(...await scenario("③ 核对（只读预演）", [rowIfnetOnly()], {}, async (c) => {
  await c.click(c.buttonWith("具备"))
  await c.click(c.buttonWith("连设备核对（只读预演）"))
  c.check("对话框标明这是「连设备核对」", c.has("本次是「连设备核对」"))
  c.check("对话框说明不发写命令、不会出现确认下发按钮",
    c.has("一条写命令都不发") && c.has("不会出现确认下发按钮"))
  const dialog = c.doc.querySelector(".el-dialog") || c.doc
  const packShown = [...dialog.querySelectorAll(".el-select__selected-item, .el-select__placeholder")]
    .map((el) => (el.textContent || "").trim()).join(" ")
  c.check("预选包是 snmp-link-trap（只有它读 trap all）",
    packShown.includes("snmp-link-trap"), packShown.slice(0, 80))

  // 打开后先勾风险确认，再点只读预演：核对也要过这个闸门，但勾了仍然只读。
  const boxes = [...c.doc.querySelectorAll(".el-checkbox")]
  const risk = boxes.find((el) => el.textContent.includes("feature 级开关"))
  const riskInput = risk && risk.querySelector("input")
  await c.click(riskInput || risk)
  // footer 的按钮文本是「只读预演」，而抽屉里那个是「连设备核对（只读预演）」——
  // 用包含匹配会点错，重新打开一次对话框，什么请求都不会发。
  const dryButton = c.buttons().find((b) => b.textContent.trim() === "只读预演")
  c.check("footer 有精确的「只读预演」按钮", !!dryButton)
  await c.click(dryButton, 700)
  c.check("预演真的发了请求，且带 pack=snmp-link-trap",
    c.dryRuns.length === 1 && c.dryRuns[0].pack === "snmp-link-trap",
    JSON.stringify(c.dryRuns[0] || {}).slice(0, 90))
  c.check("预览把 noop 说成「无需下发」", c.has("无需下发"))
  c.check("noop 原因说明三块是设备侧读数、比离线文本权威",
    c.has("权威性高于离线配置文本"))
  c.check("只读模式下没有「确认下发」按钮", !c.buttonWith("确认下发"))
}))

// ④ 过渡态：后端还是旧的（IFNET 仍挂在缺件里、无 unverified 字段）。
//    这时候页面必须直说是旧进程，不能让「不是缺件」和「可下发」并排出现。
function rowLegacyApi() {
  const row = rowIfnetOnly()
  const detail = row.capabilities.trap_send.detail
  delete detail.unverified
  detail.missing = ["IFNET 开关"]
  row.capabilities.trap_send = {
    ...row.capabilities.trap_send,
    state: "partial", pushable: true, summary: "缺 IFNET 开关",
    detail: {
      ...detail,
      push: {
        packs: [{ id: "snmp-link-trap", items: ["IFNET 开关"], requires_risk_confirmation: true }],
        order: ["snmp-link-trap"], uncovered: [],
      },
    },
  }
  return row
}

all.push(...await scenario("④ 旧 API 过渡态", [rowLegacyApi()], {}, async (c) => {
  c.check("旧后端下状态仍写「（未证实）」而不是裸「缺 IFNET 开关」",
    c.has("缺 IFNET 开关（未证实）"))
  await c.click(c.buttonWith("缺 IFNET 开关（未证实）"))
  c.check("抽屉直言判据来自旧版 API", c.has("这台的判据来自旧版 API"))
  c.check("提示重启后会自动变成「具备 + IFNET 待核」",
    c.has("重启 netpulse-api 后这条提示会消失"))
  c.check("提示重启前以核对读数为准、别按列表下发",
    c.has("别按列表去下发"))
  c.check("同时仍给出证据边界说明", c.has("离线证据覆盖不到，不是缺件"))
}))

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, "\n合计 " + all.length + " 条，失败 " + failed.length + " 条\n")
fs.writeSync(1, failed.length ? "FAILED\n" : "ALL OK\n")
process.exit(failed.length ? 1 : 0)
