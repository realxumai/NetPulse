// 无 Chrome 时的 Vue 真渲染检查（2026-11-09，V7 §30.10）。
//
// 沙箱 `ulimit -v=4GB` 让 chrome 连 data: 页都 core dump，puppeteer 走不通。
// 退而求其次：jsdom + 仓库自带的 Vue 3 / Element Plus UMD 包，**真的挂载一次
// 配置备份页**，把 index.html 的模板交给 Vue 编译并渲染。这能抓到
// 「模板引用了未定义/未导出的名字 ⇒ TypeError 中断渲染」这一类事故
// （§30.8），比静态扫描更接近浏览器。
//
// 用法：
//   NODE_PATH=/home/xumai/.workbuddy/binaries/node/workspace/node_modules \
//     /home/xumai/.workbuddy/binaries/node/versions/22.22.2/bin/node render.mjs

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
  // Vue 的 [Vue warn] 也要当失败：模板解析不了 / 组件没注册都走这里。
  if (text.includes("[Vue warn]")) errors.push("console.warn: " + text)
})

const dom = new JSDOM(html, {
  url: "http://127.0.0.1:8080/#backups",
  runScripts: "outside-only",
  pretendToBeVisual: true,
  virtualConsole: vc,
})
const { window } = dom
window.sessionStorage.setItem("netpulse_token", "render-check-token")
window.sessionStorage.setItem("netpulse_user", "admin")
window.requestAnimationFrame = (cb) => setTimeout(() => cb(Date.now()), 0)
window.cancelAnimationFrame = (id) => clearTimeout(id)
if (!window.matchMedia) {
  // Element Plus / VueUse 会调 addEventListener('change', …)；只给 addListener
  // 的旧式桩会抛 "e.addEventListener is not a function"（jsdom 环境噪声）。
  window.matchMedia = () => ({
    matches: false, media: "", onchange: null,
    addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false },
  })
}

// 用合成数据把「一键备份」的过程状态卡撑起来：F5 接回的最近批次 + 只读在线快照。
const scope = {
  in_register: 77, online: 3, skipped: 74,
  excluded: { offline: 1, status_unknown: 0, paused: 0, inactive_or_non_huawei: 73 },
  threshold_sec: 300,
}
const item = (sid, state, code = "") => ({
  switch_id: sid, name: "SW-" + sid, state, code, message: "",
  size_bytes: state === "stored" ? 12345 : null, checksum: null,
  started_at: "2026-11-09T03:10:00Z", finished_at: "2026-11-09T03:10:02Z",
  duration_sec: 2.2,
})
const task = {
  batch_id: "render-check-01", state: "finished", operator: "admin",
  started_at: "2026-11-09T03:10:00Z", finished_at: "2026-11-09T03:10:06Z",
  elapsed_sec: 6, concurrency: 4, active: 0, peak: 3,
  total: 3, done: 3, stored: 1, unchanged: 1, failed: 1, scope,
  items: [item(1, "stored"), item(2, "unchanged"),
    item(3, "failed", "device_unreachable")],
}
window.fetch = async (url) => {
  let data = {}
  if (String(url).includes("/config-backups:batch/current")) {
    data = { task, scope }
  } else if (/\/switches$|\/config-backups\?|\/credential-profiles$|\/ports$/
    .test(String(url))) {
    data = []
  }
  return { ok: true, status: 200, json: async () => ({ code: 0, message: "ok", data }) }
}

// 顺序与 index.html 一致：Vue → Element Plus → 中文语言包 → app.js。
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

check("Vue 挂载后仍在配置备份页", has("一键备份（全部在线交换机）"))
check("无渲染期异常 / Vue warn", errors.length === 0, errors.slice(0, 3).join(" | "))
check("并发数控件渲染", !!doc.querySelector(".batch-control .el-input-number"))
check("一键备份按钮渲染",
  [...doc.querySelectorAll(".batch-control button")]
    .some((b) => b.textContent.includes("一键备份")))
check("在线快照文案渲染", has("在册 77 台") && has("在线 3 台") && has("状态未知"))
check("过程状态结论渲染", has("已完成：新存 1 台") && has("失败 1 台"))
check("并发反馈渲染", has("上限 4") && has("峰值并发"))
check("进度条到 100%",
  (doc.querySelector(".batch-progress .el-progress__text") || {}).textContent?.includes("100")
  || (doc.querySelector(".batch-progress .el-progress") || {}).getAttribute?.("aria-valuenow") === "100",
  (doc.querySelector(".batch-progress .el-progress__text") || {}).textContent || "")
check("逐台结果 3 行",
  doc.querySelectorAll(".batch-results .el-table__body tr").length === 3,
  String(doc.querySelectorAll(".batch-results .el-table__body tr").length))
check("失败原因有人话", has("SNMP 与 SSH 都进不去这台设备"))

// —— 交互段：点按钮 → POST 202 → 每秒轮询 → 终态收口 ——
// 全在**同一个已经挂载的 Vue 实例**上跑，验证 startBatchBackup / batchPoll
// 真的接上了，不是只把静态快照印出来。
const running4 = {
  ...task, batch_id: "render-check-02", state: "running",
  finished_at: null, elapsed_sec: 1, active: 2, peak: 2,
  total: 4, done: 2, stored: 1, unchanged: 1, failed: 0,
  items: [item(1, "stored"), item(2, "unchanged"),
    item(3, "running"), item(4, "pending")],
}
const finished4 = {
  ...running4, state: "finished", finished_at: "2026-11-09T03:11:00Z",
  elapsed_sec: 4, active: 0, done: 4, stored: 2, unchanged: 1, failed: 1,
  items: [item(1, "stored"), item(2, "unchanged"),
    item(3, "failed", "device_unreachable"), item(4, "stored")],
}
let polls = 0
let posted = false
window.fetch = async (url, options) => {
  const u = String(url)
  if (u.includes("/config-backups:batch/current")) {
    return { ok: true, status: 200, json: async () => ({ code: 0, data: { task: null, scope } }) }
  }
  if (u.includes("/config-backups:batch") && options && options.method === "POST") {
    posted = true
    return { ok: true, status: 202, json: async () => ({ code: 0, data: {
      ...running4, done: 0, active: 0, peak: 0, stored: 0, unchanged: 0,
      items: [item(1, "pending"), item(2, "pending"),
        item(3, "pending"), item(4, "pending")] } }) }
  }
  if (u.includes("/config-backups:batch/")) {
    polls += 1
    return { ok: true, status: 200,
      json: async () => ({ code: 0, data: polls === 1 ? running4 : finished4 }) }
  }
  return { ok: true, status: 200, json: async () => ({ code: 0, data: [] }) }
}

const button = [...doc.querySelectorAll(".batch-control button")]
  .find((b) => b.textContent.includes("一键备份"))
button.click()
await new Promise((r) => setTimeout(r, 120))
const text2 = (doc.querySelector(".el-main") || doc.body).textContent
check("点击发起了 POST", posted)
check("过程中按钮禁用（防重复提交）", button.disabled === true,
  "disabled=" + button.disabled)
check("过程状态显示「正在备份」", text2.includes("正在备份在线设备"))
check("过程状态显示 2 / 4", text2.includes("2 / 4"))
await new Promise((r) => setTimeout(r, 2400))
const text3 = (doc.querySelector(".el-main") || doc.body).textContent
check("轮询次数 >= 2", polls >= 2, "polls=" + polls)
check("终态回到「已完成」", text3.includes("已完成：新存 2 台"))
check("终态逐台结果 4 行",
  doc.querySelectorAll(".batch-results .el-table__body tr").length === 4,
  String(doc.querySelectorAll(".batch-results .el-table__body tr").length))
check("按钮重新可用", button.disabled === false, "disabled=" + button.disabled)
check("交互段无渲染期异常", errors.length === 0, errors.slice(0, 3).join(" | "))

console.log("\n" + (failures.length
  ? "失败 " + failures.length + " 条：\n" + failures.join("\n")
  : "全部通过（jsdom + 真 Vue/Element Plus 渲染，未连设备、未连库）"))
window.close()
process.exit(failures.length ? 1 : 0)
