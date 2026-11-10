// §30.24 真 Vue / Element Plus 挂载验收（jsdom）：设备告警（entity_fault）在事件页的样子。
//
// 要钉的三件事：
//   ① `entity_fault` / `entity_resume` 有**自己的标签与配色**，不再落进「其他」；
//   ② 「原因」列显示的是**设备原文**（不是类型串 `entity_fault`）；
//   ③ 页面提示写清了「同一条告警 30 分钟内只记一行」——否则用户会以为漏记了。
//
// 全程不连设备、不连库、不写任何状态。用法：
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

const OID_FAULT = "1.3.6.1.4.1.2011.5.25.129.2.1.9"
const REASON = "Optical module exception, RX power too low."

const EVENTS = {
  items: [
    {
      id: 66,
      received_at: "2026-11-10T06:00:12Z",
      source_ip: "192.127.241.21",
      switch_id: 319,
      switch_name: "241.21|4#1F_LT",
      switch_ip: "192.127.241.21",
      trap_oid: OID_FAULT,
      event_type: "entity_fault",
      port_name: "GigabitEthernet0/0/2",
      port_ifindex: null,
      admin_status: null,
      oper_status: null,
      outcome: "accepted",
      reason: `${REASON}（probable_cause=67697）`,
      security_name: "u2",
    },
    {
      id: 65,
      received_at: "2026-11-10T05:50:00Z",
      source_ip: "192.127.241.21",
      switch_id: 319,
      switch_name: "241.21|4#1F_LT",
      switch_ip: "192.127.241.21",
      trap_oid: "1.3.6.1.6.3.1.1.5.3",
      event_type: "link_down",
      port_name: "Ethernet0/0/1",
      port_ifindex: 5,
      admin_status: 1,
      oper_status: 2,
      outcome: "accepted",
      reason: "link_down",
      security_name: "u2",
    },
  ],
  total: 2,
  limit: 15,
  offset: 0,
}

function statsBody() {
  return {
    published: {
      packets_seen: 12, decoded_ok: 12, rejected: 0,
      counts: { accepted: 2, ignored_type: 3 },
      counted: 12,
      published_at: new Date().toISOString(),
      registration: { registered: { device: 77 }, skipped: {}, failed: 0 },
      ignored_by_source: { "192.127.241.21": 3 },
      ignored_by_oid: { "1.3.6.1.4.1.2011.5.25.191.3.1": { count: 2, sources: { "192.127.241.21": 2 } } },
      reconcile: { ok: true, gaps: [] },
    },
    counts: [], window_hours: 24, last_ingest: null,
    device_side_suppression: "not_implemented",
  }
}

async function mount(errors) {
  const dom = new JSDOM(html, {
    url: "http://localhost/", runScripts: "outside-only", pretendToBeVisual: true,
    virtualConsole: new VirtualConsole(),
  })
  const { window } = dom
  // 签好的会话：不设 token 会停在登录页，断言就只是在读登录页文案。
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
    if (u.includes("/api/v1/trap/events")) return ok(EVENTS)
    if (u.includes("/api/v1/trap/stats")) return ok(statsBody())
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
    fs.writeSync(1, (ok ? "OK   " : "FAIL ") + name + (extra ? " — " + extra : "") + "\n")
  }

  const item = [...doc.querySelectorAll(".el-menu-item")]
    .find((el) => el.textContent.trim() === "trap 事件")
  if (item) {
    item.dispatchEvent(new window.MouseEvent("click", { bubbles: true }))
    await tick(800)
  }
  return { dom, doc, check, results, has: (s) => doc.body.textContent.includes(s) }
}

function tags(doc, text) {
  return [...doc.querySelectorAll(".el-tag")].filter((el) => el.textContent.includes(text))
}

const errors = []
const ctx = await mount(errors)
try {
  const { doc, check, has } = ctx

  check("0 渲染期异常", errors.length === 0, errors.slice(0, 2).join(" | "))

  const faultTags = tags(doc, "设备告警")
  check("设备告警有一行自己的标签", faultTags.length === 1,
    "拿到 " + faultTags.length + " 个")
  check("设备告警用的是 danger 配色（不是灰的「其他」）",
    !!faultTags[0] && faultTags[0].className.includes("danger"),
    faultTags[0] ? faultTags[0].className : "no tag")

  const resumeTags = tags(doc, "告警恢复")
  check("告警恢复是另一种标签（不并进「设备告警」）",
    !!resumeTags[0] ? resumeTags[0].className.includes("success") : true,
    "本场景没有 resume 行时不断言配色")

  check("没有任何一行落进「其他」", tags(doc, "其他").length === 0)
  check("链路事件标签未受影响", tags(doc, "链路 down").length === 1)
  // 结局列是纯文本（不是 tag），所以按文本查。
  check("这些行都在「结局=已接收」之下", has("已接收"))

  check("实体名落在端口列", has("GigabitEthernet0/0/2"))
  check("原因列是设备原文", has(REASON))
  check("原因列带上了 probable_cause", has("67697"))
  check("页面没有把类型串当原因显示", !has("entity_fault"))

  check("提示里写清 30 分钟去重（否则会以为漏记）", has("30 分钟内只记一行"))
  check("提示里把「非链路事件不落库」与「设备告警落库」分开写",
    has("不落库") && has("设备告警"))

  const failed = ctx.results.filter((r) => !r.ok).length
  fs.writeSync(1, `\n合计 ${ctx.results.length} 项，失败 ${failed} 项\n`)
  process.exitCode = failed === 0 ? 0 : 1
} finally {
  ctx.dom.window.close()   // 关掉 app.js 的自动刷新 setInterval，否则进程不退
}
process.exit(process.exitCode || 0)
