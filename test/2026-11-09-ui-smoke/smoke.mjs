// 页面级冒烟：用真浏览器打开每一页，抓 **渲染期异常**（2026-11-09）。
//
// 为什么需要它：能力自检页上线后整页只剩页头一段文字，服务/接口/缓存全正常，
// 真因是模板里引用了 setup 没定义的名字（`capSummary`），Vue 抛
// `TypeError: Cannot read properties of undefined (reading 'total')` 后中断渲染。
// 这种故障 curl 看不出来，静态扫描只能查「名字存不存在」，**渲染有没有炸只有
// 真浏览器知道**。
//
// 用法（不需要拷进仓库依赖）：
//   mkdir -p /tmp/np-verify && cd /tmp/np-verify
//   npm init -y && npm install puppeteer-core
//   # 签发一个临时会话（token 只在本地内存里用，不落盘到仓库）
//   cd backend && .venv/bin/python -c "
//   from datetime import datetime, timezone
//   from netpulse.main import load_master
//   from netpulse.auth import issue_session
//   print(issue_session('admin', load_master(), datetime.now(timezone.utc)))" > /tmp/np_token.txt
//   NODE_PATH=/tmp/np-verify/node_modules node smoke.mjs
//
// 判据：每页 `errors` 为空、正文长度 > 0、表格行数符合预期。

import puppeteer from "puppeteer-core"
import fs from "node:fs"

const token = fs.readFileSync("/tmp/np_token.txt", "utf8").trim()
const BASE = process.env.NP_BASE || "http://127.0.0.1:8080"
const PAGES = ["switches", "ports", "backups", "topology", "status", "whitelists",
  "devices", "events", "trap", "policies", "blocks", "audits", "wizard",
  "credentials", "capabilities"]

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

// 先登录态落 sessionStorage，再 reload —— 只改 hash 不会重新挂载，会停在登录页。
await page.goto(BASE + "/", { waitUntil: "networkidle2" })
await page.evaluate((t) => {
  sessionStorage.setItem("netpulse_token", t)
  sessionStorage.setItem("netpulse_user", "admin")
}, token)
await page.reload({ waitUntil: "networkidle2" })

const report = []
for (const p of PAGES) {
  errors = []
  await page.evaluate((name) => { location.hash = "#" + name }, p)
  await new Promise((r) => setTimeout(r, 1200))
  const stat = await page.evaluate(() => {
    const main = document.querySelector(".el-main") || document.body
    return {
      textLen: main.innerText.length,
      rows: document.querySelectorAll(".el-table__body tr").length,
    }
  })
  report.push({ page: p, ...stat, errors: [...errors] })
}

console.log(JSON.stringify(report, null, 1))
const bad = report.filter((r) => r.errors.length || r.textLen < 200)
console.log(bad.length ? "\n有问题的页面: " + JSON.stringify(bad, null, 1) : "\n全部页面无渲染异常")
await browser.close()
process.exit(bad.length ? 1 : 0)
