// 「一键备份」页面级验收（2026-11-09，V7 §30.10）。
//
// 分两段，都跑真浏览器 / 真 Vue：
//   A. **不拦截**：打开配置备份页，抓渲染期异常，确认真端点 /current 返回了
//      真实在线集合（这一发是只读的，不连设备）。
//   B. **拦截批次三个端点**：用合成快照驱动 startBatchBackup → batchPoll →
//      终态，以及 F5 后的 /current 接回进度，验证进度条 / 计数 / 逐台结果 /
//      「只看失败」全链路。
//
// 为什么不真点一次全网备份：那会对现场 76 台设备同时发 SSH，是**运维动作**，
// 不是实现验证。功能做完了由运维自己点；这里只证明界面与状态机接得上。
//
// 用法：
//   cd /opt/test/NetPulse/backend && .venv/bin/python -c "
//   from datetime import datetime, timezone
//   from netpulse.main import load_master
//   from netpulse.auth import issue_session
//   print(issue_session('admin', load_master(), datetime.now(timezone.utc)))" > /tmp/np_batch_token.txt
//   NODE_PATH=/home/xumai/.workbuddy/binaries/node/workspace/node_modules \
//     /home/xumai/.workbuddy/binaries/node/versions/22.22.2/bin/node smoke.mjs

// ESM 不认 NODE_PATH，用 createRequire 从受管工作区装载 CJS 版本的 puppeteer-core。
import { createRequire } from "node:module"
const require = createRequire(import.meta.url)
const puppeteer = require(
  process.env.NP_PUPPETEER
  || "/home/xumai/.workbuddy/binaries/node/workspace/node_modules/puppeteer-core")
import fs from "node:fs"

const token = fs.readFileSync("/tmp/np_batch_token.txt", "utf8").trim()
const BASE = process.env.NP_BASE || "http://127.0.0.1:8080"
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

const browser = await puppeteer.launch({
  executablePath: process.env.NP_CHROME || "/usr/local/bin/google-chrome",
  headless: "new",
  args: ["--no-sandbox", "--disable-dev-shm-usage", "--window-size=1800,1100"],
})
const page = await browser.newPage()
await page.setViewport({ width: 1800, height: 1100 })
let errors = []
page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()) })
page.on("pageerror", (e) => errors.push("pageerror: " + e.message))

const failures = []
const check = (label, ok, extra = "") => {
  console.log((ok ? "OK   " : "FAIL ") + label + (extra ? " — " + extra : ""))
  if (!ok) failures.push(label + (extra ? " — " + extra : ""))
}

const gotoBackups = async () => {
  await page.evaluate(() => { location.hash = "#backups" })
  await sleep(1400)
}

// ---- A：真实页面 + 真实只读端点 ----
await page.goto(BASE + "/", { waitUntil: "networkidle2" })
await page.evaluate((t) => {
  sessionStorage.setItem("netpulse_token", t)
  sessionStorage.setItem("netpulse_user", "admin")
}, token)
await page.reload({ waitUntil: "networkidle2" })
errors = []
await gotoBackups()

const real = await page.evaluate(async () => {
  const res = await fetch("/api/v1/config-backups:batch/current",
    { headers: { Authorization: "Bearer " + sessionStorage.getItem("netpulse_token") } })
  const body = await res.json()
  const main = document.querySelector(".el-main") || document.body
  return {
    status: res.status,
    scope: body.data && body.data.scope,
    task: body.data && body.data.task,
    text: main.innerText,
    inputNumber: !!document.querySelector(".batch-control .el-input-number"),
    button: [...document.querySelectorAll(".batch-control button")]
      .some((b) => b.innerText.includes("一键备份")),
  }
})
check("A /current 返回 200", real.status === 200, String(real.status))
check("A 真实在线快照有台数", !!real.scope && Number.isFinite(real.scope.online),
  real.scope ? JSON.stringify(real.scope) : "null")
check("A 一键备份卡片渲染", real.text.includes("一键备份（全部在线交换机）"))
check("A 并发数控件存在", real.inputNumber)
check("A 一键备份按钮存在", real.button)
check("A 跳过原因文案渲染",
  real.text.includes("状态未知") && real.text.includes("非华为或已停用"))
check("A 无渲染期异常", errors.length === 0, errors.join(" | "))

// ---- B：合成快照驱动完整过程状态 ----
const scope = {
  in_register: 77, online: 4, skipped: 73,
  excluded: { offline: 1, status_unknown: 0, paused: 0, inactive_or_non_huawei: 72 },
  threshold_sec: 300,
}
const item = (sid, state, code = "", name = "SW-" + sid) => ({
  switch_id: sid, name, state, code, message: "",
  size_bytes: state === "stored" ? 12345 : null,
  checksum: state === "stored" ? "abcdef" : null,
  started_at: "2026-11-09T03:10:00Z", finished_at: "2026-11-09T03:10:02Z",
  duration_sec: 2.2,
})
const base = (over) => ({
  batch_id: "batch-smoke-01", state: "running", operator: "admin",
  started_at: "2026-11-09T03:10:00Z", finished_at: null, elapsed_sec: 2.0,
  concurrency: 4, active: 2, peak: 3, total: 4, done: 2,
  stored: 1, unchanged: 1, failed: 0, scope,
  items: [item(1, "stored"), item(2, "unchanged"),
    item(3, "running"), item(4, "pending")],
  ...over,
})
const finished = base({
  state: "finished", finished_at: "2026-11-09T03:10:06Z", elapsed_sec: 6.0,
  active: 0, done: 4, stored: 2, unchanged: 1, failed: 1,
  items: [item(1, "stored"), item(2, "unchanged"),
    item(3, "failed", "device_unreachable"), item(4, "stored")],
})

let phase = "resume"       // resume -> clicked -> running -> finished
let pollCount = 0
const json = (body, status = 200) => ({
  status, contentType: "application/json",
  headers: { "access-control-allow-origin": "*" },
  body: JSON.stringify({ code: 0, message: "ok", data: body }),
})

await page.setRequestInterception(true)
page.on("request", (req) => {
  const url = req.url()
  if (url.includes("/api/v1/config-backups:batch/current")) {
    // 模拟 F5 后接回一个**已结束**的批次（按钮可点，逐台结果可见）。
    return req.respond(json({ task: finished, scope }))
  }
  if (url.includes("/api/v1/config-backups:batch/") && req.method() === "GET") {
    pollCount += 1
    // 第一次轮询给 running（验证进度条在动），之后给 finished（验证终态收口）。
    return req.respond(json(pollCount === 1 ? base() : finished))
  }
  if (url.includes("/api/v1/config-backups:batch") && req.method() === "POST") {
    phase = "clicked"
    return req.respond(json(base({ done: 0, active: 0, peak: 0, stored: 0,
      unchanged: 0, failed: 0,
      items: [item(1, "pending"), item(2, "pending"),
        item(3, "pending"), item(4, "pending")] }), 202))
  }
  return req.continue()
})

errors = []
await page.reload({ waitUntil: "networkidle2" })
await gotoBackups()
const resumed = await page.evaluate(() => {
  const main = document.querySelector(".el-main") || document.body
  return {
    text: main.innerText,
    rows: document.querySelectorAll(".batch-results .el-table__body tr").length,
    percent: document.querySelector(".batch-progress .el-progress__text")
      ? document.querySelector(".batch-progress .el-progress__text").innerText : "",
  }
})
check("B F5 接回最近批次", resumed.text.includes("已完成：新存 2 台"))
check("B 进度条到 100%", resumed.percent.includes("100"), resumed.percent)
check("B 并发反馈（上限/峰值）",
  resumed.text.includes("上限 4") && resumed.text.includes("峰值并发"))
check("B 逐台结果 4 行", resumed.rows === 4, String(resumed.rows))
check("B 失败原因有人话",
  resumed.text.includes("SNMP 与 SSH 都进不去这台设备"))

const onlyFailed = await page.$(".batch-results .el-checkbox")
await onlyFailed.click()
await sleep(300)
const filtered = await page.evaluate(() =>
  document.querySelectorAll(".batch-results .el-table__body tr").length)
check("B 只看失败筛出 1 行", filtered === 1, String(filtered))
await onlyFailed.click()
await sleep(300)

// 点按钮：POST 202 -> 轮询 running -> finished
await page.evaluate(() => {
  const btn = [...document.querySelectorAll(".batch-control button")]
    .find((b) => b.innerText.includes("一键备份"))
  btn.click()
})
await sleep(150)
const during = await page.evaluate(() => {
  const main = document.querySelector(".el-main") || document.body
  const btn = [...document.querySelectorAll(".batch-control button")]
    .find((b) => b.innerText.includes("一键备份"))
  return { text: main.innerText, disabled: btn.disabled }
})
check("B 点击后按钮禁用（防重复提交）", during.disabled === true,
  "disabled=" + during.disabled)
check("B 过程状态显示「正在备份」", during.text.includes("正在备份在线设备"))
await sleep(2600)
const after = await page.evaluate(() => {
  const main = document.querySelector(".el-main") || document.body
  return {
    text: main.innerText,
    rows: document.querySelectorAll(".batch-results .el-table__body tr").length,
    notice: (document.querySelector(".el-alert") || {}).innerText || "",
  }
})
check("B 终态回到「已完成」", after.text.includes("已完成：新存 2 台"))
check("B 轮询跑过多次", pollCount >= 2, "polls=" + pollCount)
check("B 终态逐台结果 4 行", after.rows === 4, String(after.rows))
check("B 无渲染期异常", errors.length === 0, errors.join(" | "))

console.log("\n" + (failures.length
  ? "失败 " + failures.length + " 条:\n" + failures.join("\n")
  : "全部通过（A 段真端点只读；B 段合成快照，未连任何设备）"))
await browser.close()
process.exit(failures.length ? 1 : 0)
