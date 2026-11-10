// §30.16 真 Vue / Element Plus 挂载验收（jsdom）——下发对话框的三处现场问题。
//
// 用户 `241.22` 上遇到的三件事，都要在界面上真的说得通：
//   1. 预检时 securityname 默认 `u1`，而这台设备的 usm-user 是 `u2`
//      → 必须按交换机台账带出来，并说清「候选 ≠ 判据」；
//   2. 只读预演通过、勾了确认，「确认下发」还是灰的
//      → 灰只能因为「没勾」，而且要说清为什么；
//   3. 下发完能不能再核一遍、能不能一键保存到启动配置
//      → 结果页两个按钮，核对给逐项读数，保存只认设备回显。
//
// 三个场景：
//   ① 从「在此下发」进表单 → 安全名跟着台账走（u2），候选来自备份；
//   ② 从「连设备核对」进 → 预演算出待下发项 → 勾确认后按钮**可点**；
//   ③ 下发完成 → 重读核对逐项通过 → 保存启动配置成功，「重启会丢」消失。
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

//: 241.22：老 VRP，台账里 v3 用户是 u2，固件不在任何实测白名单内。
function row22({ pushable = false } = {}) {
  const detail = {
    target_hosts: [], notify_view: "HWview", view_covers_trap: true,
    global_switch: "enable", ifnet_feature_on: false, feature_lines: [],
    missing: ["target-host"], unverified: ["IFNET 开关"],
    receive_address: "192.127.32.11", receive_address_configured: true,
    push: {
      packs: [], order: [], uncovered: ["target-host"],
    },
  }
  if (pushable) {
    detail.push = {
      packs: [{ id: "trap-target", items: ["target-host"], requires_risk_confirmation: false }],
      order: ["trap-target"], uncovered: [],
    }
  }
  return {
    switch_id: 820, name: "241.22|4#1F_JY", ip_address: "192.127.241.22",
    firmware: "V100R006C05", online: true, reach: "online",
    status_fresh: true, backup_at: "2026-11-09T03:35:57Z",
    verified_at: "2026-11-09T03:35:57Z", evidence_at: "2026-11-09T03:35:57Z",
    evidence_age_days: 0.2, backup_stale: false, unchanged_verified: false,
    snmp_user: "u2", trap_users: ["u2"],
    capabilities: {
      trap_send: {
        code: "trap_send", state: "partial", pushable,
        summary: "缺 target-host", detail,
      },
      syslog_center: { code: "syslog_center", state: "ok", pushable: false, summary: "具备 ×1", detail: {} },
      clock_timezone: { code: "clock_timezone", state: "ok", pushable: false, summary: "具备 +08:00", detail: {} },
      ntp_server: { code: "ntp_server", state: "ok", pushable: false, summary: "具备 ×1", detail: {} },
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
      stale_backup: 0, pushable: rows.filter((r) => r.capabilities.trap_send.pushable).length,
      trap: { ok: 0, partial: rows.length, none: 0, no_backup: 0 },
    },
    rows,
  }
}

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

  const calls = { dryRuns: [], applies: [], verifies: [], saves: [], all: [] }
  const applyBody = {
    ticket_id: "ticket-1", pack: "trap-target", form: "trap",
    target_address: "192.127.32.11", security_name: "u2",
    dry_run_digest: "digest-1",
    items: [{
      switch_id: rows[0].switch_id, name: rows[0].name,
      ip_address: rows[0].ip_address, state: "planned", reason: null,
      commands: ["snmp-agent target-host trap address udp-domain 192.127.32.11 "
        + "params securityname u2 v3 privacy"],
      undo_commands: ["undo snmp-agent target-host trap address udp-domain 192.127.32.11 "
        + "params securityname u2"],
      detail: {},
    }],
    summary: { planned: 1, noop: 0, refused: 0 },
  }
  const appliedBody = {
    ticket_id: "ticket-1", pack: "trap-target", form: "trap",
    target_address: "192.127.32.11", security_name: "u2",
    dry_run_digest: "digest-1", op_state: "applied",
    items: [{
      switch_id: rows[0].switch_id, name: rows[0].name,
      ip_address: rows[0].ip_address, state: "applied", reason: null,
      commands_sent: ["snmp-agent target-host trap address udp-domain 192.127.32.11 "
        + "params securityname u2 v3 privacy"],
      undo_commands: ["undo snmp-agent target-host trap address udp-domain 192.127.32.11 "
        + "params securityname u2"],
      before_sha: "aaaa1111", after_sha: "bbbb2222",
      startup_saved: false, duration_sec: 3.2,
    }],
    summary: { planned: 0, noop: 0, refused: 0, applied: 1, failed: 0 },
  }

  // §30.17：重试一台「上一次写成功了、票记 failed」的设备时，apply 会把这张票
  // 收成 `noop`（设备已就绪、没有可写的动作）。运行配置在、启动配置没存，
  // 所以**保存按钮必须照样出现**，且那句话不能再说「这次已经写进运行配置」。
  const noopBody = {
    ticket_id: "ticket-1", pack: "snmp-link-trap", form: "trap",
    target_address: "192.127.32.11", security_name: "u2",
    dry_run_digest: "digest-1", op_state: "applied",
    items: [{
      switch_id: rows[0].switch_id, name: rows[0].name,
      ip_address: rows[0].ip_address, state: "noop", reason: "already_configured",
      reason_text: "链路 trap 的三块前置已全部就绪；本包没有可写的动作。",
      commands_sent: [], undo_commands: [],
      before_sha: "aaaa1111", after_sha: "aaaa1111",
      startup_saved: false, duration_sec: 41.2,
    }],
    summary: { planned: 0, noop: 1, refused: 0, applied: 0, failed: 0 },
  }
  // §30.18：`241.21` 的真实形态——link 包三块前置就绪（noop），但设备上一条
  // target-host 都没有。后端在 `item.warnings` 里带回这句实话，界面必须直说，
  // 否则「无需下发」会被读成「trap 已经通了」。
  const deliveryBody = {
    ticket_id: "ticket-2", pack: "snmp-link-trap", form: "trap",
    target_address: "", security_name: "u2", dry_run_digest: "digest-2",
    risk_confirmed: true, summary: { planned: 0, noop: 1, refused: 0 },
    items: [{
      switch_id: rows[0].switch_id, name: rows[0].name,
      ip_address: rows[0].ip_address, state: "noop",
      reason: "already_configured",
      reason_text: "链路 trap 的三块前置已全部就绪；本包没有可写的动作。",
      detail: { delivery: { state: "no_target_host", ok: false,
        receive_address: "192.127.32.11", target_hosts: [] } },
      warnings: ["这台设备上没有任何 snmp-agent target-host，trap 发不出本机"
        + "（192.127.32.11）。本包不管 target-host——要让它真的送过来，"
        + "还得再用 trap-target 包下发一次接收端。"],
    }],
  }

  // §30.18：白名单外固件在 trap-target 上被拒（这个拒绝是对的），过去界面对
  // pack-1 没有例外通道入口 ⇒ 241.21 的接收端在界面上根本配不了。
  const refusedBody = {
    ticket_id: "ticket-3", pack: "trap-target", form: "trap",
    target_address: "192.127.32.11", security_name: "u2", dry_run_digest: "",
    summary: { planned: 0, noop: 0, refused: 1 },
    items: [{
      switch_id: rows[0].switch_id, name: rows[0].name,
      ip_address: rows[0].ip_address, state: "refused",
      reason: "firmware_not_tested",
      reason_text: "该固件没有本包命令的下发/撤销实测证据，不下发。",
      detail: { firmware: "V100R006C05", tested: ["V200R024C00SPC500"] },
      warnings: [],
    }],
  }

  let ticketBody = appliedBody
  const setTicket = (body) => { ticketBody = body }
  let dryRunBody = applyBody
  const setDryRun = (body) => { dryRunBody = body }

  window.fetch = async (url, options) => {
    const u = String(url)
    const method = (options && options.method) || "GET"
    calls.all.push(method + " " + u)
    if (u.includes("/api/v1/switch-capabilities")) {
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: capData(rows) }) }
    }
    if (u.includes(":dry-run")) {
      calls.dryRuns.push(JSON.parse((options && options.body) || "{}"))
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: dryRunBody }) }
    }
    if (u.includes(":apply")) {
      calls.applies.push(JSON.parse((options && options.body) || "{}"))
      return { ok: true, status: 202,
        json: async () => ({ code: 0, message: "accepted",
          data: { ticket_id: "ticket-1", op_state: "applying" } }) }
    }
    if (u.includes("/tickets/")) {
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok",
          data: { ticket_id: "ticket-1", op_state: ticketBody.op_state || "applied",
            response_status: 200, created_at: "2026-11-09T09:30:00Z",
            result: ticketBody } }) }
    }
    if (u.includes(":verify")) {
      calls.verifies.push(JSON.parse((options && options.body) || "{}"))
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: {
          ticket_id: "ticket-1", pack: "trap-target", pack_label: "trap",
          verified_at: "2026-11-09T09:31:00Z", all_ok: true,
          items: [{
            switch_id: rows[0].switch_id, name: rows[0].name,
            ip_address: rows[0].ip_address, apply_state: "applied",
            startup_saved: false, ok: true, state: "verified",
            checks: [
              { key: "target_host", blocking: true,
                label: "target-host 指向本机接收地址", ok: true,
                detail: { expected: "192.127.32.11", target_hosts: ["192.127.32.11"] } },
              { key: "notify_view", blocking: false,
                label: "notify-view 覆盖链路 trap（上下文）", ok: true, detail: { missing: [] } },
            ],
          }],
        } }) }
    }
    if (u.includes(":save")) {
      calls.saves.push(JSON.parse((options && options.body) || "{}"))
      return { ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: {
          switch_id: rows[0].switch_id, name: rows[0].name,
          ip_address: rows[0].ip_address, firmware: rows[0].firmware,
          saved: true, reason: null, elapsed_sec: 1.8,
          output: "Info: Save the configuration successfully.",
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
  //: 抽屉里有个「连设备核对（只读预演）」，`includes` 会先命中它（DOM 更靠前）。
  //: 对话框里的动作按钮一律用**全等**取，免得点在背景那个上。
  const buttonExact = (text) => buttons().find((b) => b.textContent.trim() === text)
  const tag = (text) => [...doc.querySelectorAll(".el-tag")]
    .find((el) => el.textContent.trim() === text)
  const click = async (el, wait = 500) => {
    if (!el) return false
    el.click()
    await tick(wait)
    return true
  }
  const dialog = () => doc.querySelector(".el-dialog")
  const dialogText = () => (dialog() ? dialog().textContent : "")

  check("Vue 挂载、0 渲染期异常", has("设备能力自检") && errors.length === 0,
    errors.slice(0, 2).join(" | "))
  return { dom, doc, has, check, buttons, buttonWith, buttonExact, tag, click,
    dialog, dialogText, calls, results, setTicket, setDryRun, noopBody,
    deliveryBody, refusedBody }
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

// ① 从「在此下发」进表单：安全名跟着台账走，候选来自备份。
all.push(...await scenario("① 安全名按台账预填", [row22({ pushable: true })], {}, async (c) => {
  c.check("列表给出「可下发」角标", !!c.tag("可下发"))
  await c.click(c.buttonWith("缺 target-host"))
  c.check("抽屉给出「在此下发（预填这台）」", !!c.buttonWith("在此下发（预填这台）"))
  await c.click(c.buttonWith("在此下发（预填这台）"))

  const text = c.dialogText()
  c.check("表单已打开", !!c.dialog())
  c.check("securityname 按台账预填 u2（不是默认 u1）",
    text.includes("u2") && !text.includes("已按交换机台账的 SNMPv3 用户名预填 u1"),
    text.slice(0, 120))
  c.check("说清预填来源是「交换机台账的 SNMPv3 用户名」",
    text.includes("交换机台账的 SNMPv3 用户名"))
  c.check("说清用户名区分大小写、预演会核对",
    text.includes("区分大小写") && text.includes("预演会核对"))
  c.check("候选来自配置备份（选项里有 u2）",
    !!c.doc.querySelector(".el-select") && text.includes("u2"))
}))

// ② 从「连设备核对」进，预演算出待下发项：勾确认后按钮必须可点。
all.push(...await scenario("② 只读入口 + 待下发", [row22()], {}, async (c) => {
  await c.click(c.buttonWith("缺 target-host"))
  await c.click(c.buttonWith("连设备核对（只读预演）"))
  c.check("对话框说明本次是「连设备核对」", c.dialogText().includes("本次是「连设备核对」"))

  // 核对默认选 snmp-link-trap（requires_risk_confirmation），先勾风险确认才能预演。
  const risk = [...c.doc.querySelectorAll(".el-checkbox")]
    .find((el) => el.textContent.includes("feature 级开关"))
  await c.click(risk ? risk.querySelector("input") || risk : null)
  await c.click(c.buttonExact("只读预演"), 700)

  c.check("预演回「待下发 1」", c.dialogText().includes("待下发 1"),
    c.dialogText().slice(0, 160))
  const apply = c.buttonExact("确认下发")
  c.check("确认下发按钮存在", !!apply)
  c.check("未勾确认时是灰的（唯一原因）", !!apply && apply.hasAttribute("disabled"))

  const ack = [...c.doc.querySelectorAll(".el-checkbox")]
    .find((el) => el.textContent.includes("我知道这会改设备上的运行配置"))
  c.check("出现「我知道这会改设备…」确认项", !!ack)
  await c.click(ack ? ack.querySelector("input") || ack : null)

  const apply2 = c.buttonExact("确认下发")
  c.check("勾选后确认下发**可点**（不再被 readonly 挡住）",
    !!apply2 && !apply2.hasAttribute("disabled"))
  c.check("从核对进来时给出解释：勾了才会真的写",
    c.dialogText().includes("这次是从「连设备核对」进来的"))

  await c.click(apply2, 900)
  c.check("真的发出了 apply", c.calls.applies.length === 1)
  c.check("apply 带 confirm 与指纹",
    c.calls.applies[0] && c.calls.applies[0].confirm === true
    && c.calls.applies[0].dry_run_digest === "digest-1")
}))

// ③ 下发完成 → 重读核对 → 保存启动配置。
all.push(...await scenario("③ 核对 + 保存", [row22({ pushable: true })], {}, async (c) => {
  await c.click(c.buttonWith("缺 target-host"))
  await c.click(c.buttonWith("在此下发（预填这台）"))
  await c.click(c.buttonExact("只读预演"), 700)
  const ack = [...c.doc.querySelectorAll(".el-checkbox")]
    .find((el) => el.textContent.includes("我知道这会改设备上的运行配置"))
  await c.click(ack ? ack.querySelector("input") || ack : null)
  await c.click(c.buttonExact("确认下发"), 1200)

  c.check("进入结果页（票状态 applied）",
    c.dialogText().includes("状态 applied") && c.dialogText().includes("ticket-1"))
  c.check("结果页提示「启动配置未保存」",
    c.dialogText().includes("启动配置未保存"))

  c.check("结果页有「重读设备核对（只读）」", !!c.buttonExact("重读设备核对（只读）"))
  await c.click(c.buttonExact("重读设备核对（只读）"), 700)
  c.check("核对请求带的是这张票", c.calls.verifies[0]
    && c.calls.verifies[0].ticket_id === "ticket-1")
  c.check("核对结论是「通过」", c.dialogText().includes("核对通过"))
  c.check("逐项读数给了「期望 … 现有 …」",
    c.dialogText().includes("target-host 指向本机接收地址")
    && c.dialogText().includes("192.127.32.11"))

  const save = c.buttonExact("保存启动配置（save）")
  c.check("结果页有「保存启动配置（save）」按钮", !!save)
  await c.click(save, 900)
  c.check("保存请求带 confirm:true 与 switch_id",
    c.calls.saves[0] && c.calls.saves[0].confirm === true
    && c.calls.saves[0].switch_id === 820)
  c.check("保存成功有明说", c.dialogText().includes("已保存启动配置"))
  c.check("设备回显随行展示（只认回显）",
    c.dialogText().includes("Save the configuration successfully"))
  c.check("「重启会丢」的警示消失", !c.dialogText().includes("启动配置未保存"))
  c.check("按钮变成「启动配置已保存」", !!c.buttonExact("启动配置已保存"))
}))

// ④ 重试一台「上一次写成功了、票记 failed」的设备（§30.17 的 241.21）：
//    预演这一步就是 `noop`（设备已就绪），apply 根本发不出去——所以保存入口
//    必须在**预演页**就有；那句话也不能说「这次已经写进运行配置」。
all.push(...await scenario("④ 无待下发也要能保存", [row22({ pushable: true })], {}, async (c) => {
  c.setDryRun(c.noopBody)
  await c.click(c.buttonWith("缺 target-host"))
  await c.click(c.buttonWith("在此下发（预填这台）"))
  await c.click(c.buttonExact("只读预演"), 700)

  const text = c.dialogText()
  c.check("预演说「没有一台需要下发」", text.includes("没有一台需要下发"), text.slice(0, 140))
  c.check("没有「确认下发」按钮（没有可执行的命令）", !c.buttonExact("确认下发"))
  c.check("保存按钮照样出现", !!c.buttonExact("保存启动配置（save）"))

  await c.click(c.buttonExact("保存启动配置（save）"), 900)
  const body = c.calls.saves[0] || {}
  c.check("保存请求带 confirm:true / switch_id / 这张票",
    body.confirm === true && body.switch_id === 820 && body.ticket_id === "ticket-1",
    JSON.stringify(body))
  c.check("保存成功有明说", c.dialogText().includes("已保存启动配置"))
  c.check("按钮变成「启动配置已保存」", !!c.buttonExact("启动配置已保存"))
  c.check("说明改成「现在没有要写的动作」",
    text.includes("这台现在没有要写的动作") || c.dialogText().includes("这台现在没有要写的动作"))
  c.check("不再谎称「这次已经写进运行配置」", !c.dialogText().includes("这次已经写进运行配置"))
}))

// ⑤ §30.18：三块前置就绪、但设备没有 target-host（241.21 的真实形态）。
//    预演仍是 `noop`，可「无需下发」旁边必须有一句实话——否则人去设备上
//    找接收地址是找不到的。
all.push(...await scenario("⑤ 无需下发但送不到", [row22({ pushable: false })], {}, async (c) => {
  c.setDryRun(c.deliveryBody)
  await c.click(c.buttonWith("缺 target-host"))
  await c.click(c.buttonWith("连设备核对（只读预演）"))
  const risk = [...c.doc.querySelectorAll(".el-checkbox")]
    .find((el) => el.textContent.includes("feature 级开关"))
  await c.click(risk ? risk.querySelector("input") || risk : null)
  await c.click(c.buttonExact("只读预演"), 800)

  const text = c.dialogText()
  c.check("预演仍是「无需下发 1」（判据没被送达问题污染）", text.includes("无需下发 1"),
    text.slice(0, 160))
  c.check("同时说清「本包不管 target-host」", text.includes("本包不管 target-host"))
  c.check("点名设备上没有 target-host", text.includes("没有任何 snmp-agent target-host"))
  c.check("给出下一步：用 trap-target 包", text.includes("trap-target"))
  c.check("「无需下发」不再被读成「已经通了」",
    text.includes("不代表 trap 已经能送到本机"))
}))

// ⑥ §30.18：白名单外固件在 trap-target 上被拒——这个拒绝是对的，但必须有
//    例外通道的入口（票据级确认 + 审计），否则接收端在界面上永远配不了。
all.push(...await scenario("⑥ 白名单外的例外通道入口", [row22({ pushable: true })], {}, async (c) => {
  c.setDryRun(c.refusedBody)
  await c.click(c.buttonWith("缺 target-host"))
  await c.click(c.buttonWith("在此下发（预填这台）"))
  await c.click(c.buttonExact("只读预演"), 800)

  c.check("拒绝原因说清（固件不在白名单）",
    c.dialogText().includes("不在本包白名单"), c.dialogText().slice(0, 160))
  c.check("第一次预演没有带风险确认", !c.calls.dryRuns[0].risk_confirmed)
  const retry = c.buttonExact("确认风险，按例外通道重跑预演")
  c.check("出现例外通道入口", !!retry)
  c.check("全被拒时不说「本包负责的项都已就绪」",
    !c.dialogText().includes("本包负责的项都已就绪"))

  await c.click(retry, 800)
  const second = c.calls.dryRuns[1] || {}
  c.check("重跑时 risk_confirmed:true", second.risk_confirmed === true,
    JSON.stringify(second))
  c.check("重跑仍用同一个包（trap-target）", second.pack === "trap-target",
    JSON.stringify(second))
}))

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, "\n合计 " + all.length + " 条，失败 " + failed.length + " 条\n")
process.exit(failed.length ? 1 : 0)
