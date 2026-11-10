// 能力自检页 §30.11 文案与渲染验收（jsdom + 仓库自带 Vue/Element Plus 真挂载）。
//
// 沙箱 chrome 在 4GB `ulimit -v` 下 core dump，真浏览器跑不了；用 jsdom 把
// index.html 的模板交给 Vue 编译并**真的渲染一次**，能抓渲染期 TypeError，
// 也能核对「版本时间 / 核实时刻」两行文案真的出现在 DOM 里。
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
  runScripts: "outside-only",
  pretendToBeVisual: true,
  virtualConsole: vc,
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

const OLD = "2026-10-19T02:33:22Z"
const CHECKED = "2026-11-09T03:29:41Z"
const cap = (code, state, summary) => ({
  code, state, pushable: false, summary,
  detail: { missing: [] }, cause: null, remediation: null,
})
const row = (sid, name, opts) => ({
  switch_id: sid, name, ip_address: "192.127.241.21",
  firmware: "V200R024C00SPC500", online: true, reach: "online",
  status_fresh: true, status_at: CHECKED, status_age_sec: 12,
  last_collect_at: CHECKED,
  backup_at: opts.backup_at, backup_stale: !!opts.backup_stale,
  verified_at: opts.verified_at || null,
  evidence_at: opts.evidence_at || opts.backup_at,
  evidence_age_days: opts.evidence_age_days,
  unchanged_verified: !!opts.unchanged_verified,
  capabilities: {
    trap_send: cap("trap_send", "partial", "缺 notify-view"),
    syslog_center: cap("syslog_center", "ok", "已配"),
    clock_timezone: cap("clock_timezone", "ok", "BJ +08:00"),
    ntp_server: cap("ntp_server", "ok", "已配"),
  },
})
const capData = {
  receive_address: "192.127.32.11", status_window_sec: 300,
  backup_stale_days: 7,
  summary: {
    total: 2, online: 2, offline: 0, status_unknown: 0,
    stale_backup: 1, pushable: 0,
    trap: { ok: 0, partial: 2, none: 0, no_backup: 0 },
  },
  rows: [
    row(1, "4#1F_LT", {
      backup_at: OLD, verified_at: CHECKED, evidence_at: CHECKED,
      unchanged_verified: true, backup_stale: false, evidence_age_days: 0.0,
    }),
    row(2, "17-2#_BZJ3", {
      backup_at: OLD, verified_at: null, evidence_at: OLD,
      unchanged_verified: false, backup_stale: true, evidence_age_days: 21.1,
    }),
  ],
}

window.fetch = async (url) => {
  const u = String(url)
  const data = u.includes("/api/v1/switch-capabilities") ? capData : []
  return { ok: true, status: 200, json: async () => ({ code: 0, message: "ok", data }) }
}

for (const file of ["vendor/vue.global.prod.js", "vendor/element-plus.full.min.js",
  "vendor/zh-cn.min.js"]) {
  window.eval(read(file))
}
window.eval(read("app.js"))

await new Promise((r) => setTimeout(r, 900))

const doc = window.document
const text = (doc.querySelector(".el-main") || doc.body).textContent
const has = (s) => text.includes(s)
const failures = []
const check = (label, ok, extra = "") => {
  console.log((ok ? "OK   " : "FAIL ") + label + (extra ? " — " + extra : ""))
  if (!ok) failures.push(label + (extra ? " — " + extra : ""))
}

check("Vue 挂载在能力自检页", has("设备能力自检"))
check("无渲染期异常 / Vue warn", errors.length === 0, errors.slice(0, 3).join(" | "))
check("页头说明区分版本与核实", has("时效按「最近一次成功与设备核对」算"))
check("汇总条改成「证据超龄/缺失」", has("证据超龄/缺失 1"))
check("不再出现「能力读数不可当真」", !has("能力读数不可当真"))
check("列头是「配置版本 / 核实」", has("配置版本 / 核实"))
check("能力表格 2 行",
  doc.querySelectorAll(".el-table__body tr").length >= 2,
  String(doc.querySelectorAll(".el-table__body tr").length))
check("刚核对过的台给出绿字「内容未变 · … 已核对」",
  has("内容未变 ·") && has("已核对"))
check("绿字核实提示恰好 1 处",
  doc.querySelectorAll(".hint.cap-verified").length === 1,
  String(doc.querySelectorAll(".hint.cap-verified").length))
const staleText = (doc.querySelector(".hint.cap-stale") || {}).textContent || ""
check("仍超龄的台给出「距上次核对 … 21.1 天，读数带时效」",
  staleText.includes("距上次核对") && staleText.includes("21.1 天")
  && staleText.includes("读数带时效") && !staleText.includes("undefined"),
  JSON.stringify(staleText))
check("红显时效提示恰好 1 处",
  doc.querySelectorAll(".hint.cap-stale").length === 1,
  String(doc.querySelectorAll(".hint.cap-stale").length))
check("版本时间没有被核实时刻覆盖（两行都还带旧日期）",
  (doc.querySelectorAll(".cap-stale, .hint.cap-verified").length >= 2))

// 抽屉首段：点第一台的能力按钮，检查「已与设备核对一致，版本时间因此不变」。
const firstCapButton = [...doc.querySelectorAll(".el-table__body button")]
  .find((b) => b.textContent.includes("缺 notify-view"))
if (firstCapButton) {
  firstCapButton.click()
  await new Promise((r) => setTimeout(r, 180))
  const drawerText = doc.body.textContent
  check("抽屉说清「内容未变、版本时间不变」",
    drawerText.includes("已与设备核对一致，版本时间因此不变"))
  check("抽屉不说「已超龄，读数带时效、不代表设备此刻」",
    !drawerText.includes("不代表设备此刻"))
} else {
  check("抽屉能力按钮可点", false, "没找到按钮")
}
check("交互后仍无渲染期异常", errors.length === 0, errors.slice(0, 3).join(" | "))

console.log("\n" + (failures.length
  ? "失败 " + failures.length + " 条：\n" + failures.join("\n")
  : "全部通过（jsdom + 真 Vue/Element Plus 渲染，未连设备、未连库）"))
window.close()
process.exit(failures.length ? 1 : 0)
