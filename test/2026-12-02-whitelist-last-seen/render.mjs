// 白名单「最后看到」列界面验收（jsdom，2026-12-02）。
//
// 这一列看着只是一个时间，实际有三处会静默错：
//   ① 取错字段：把「授权/配置」时刻画上来，值看着像但其实和「最后一次发现它
//      工作」无关——必须来自 `device_ledger.last_seen`；
//   ② 空值被补成 0 或「未知」：从没被采集看到的行必须显示 `—`（空白是答案）；
//   ③ 排序按显示文本比：`fmtTime` 只到秒、不带年份，字符串序跨年就乱，
//      空值也会混在中间。这里断言按时刻比、空值聚在一端。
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

// 三行覆盖三种情况：刚看到、很久以前看到、从没看到（`last_seen` 为 null）。
// id 故意与时间顺序相反，这样「按 id 兜底」的实现骗不过排序断言。
const WHITELISTS = [
  {
    id: 3, mac_address: "aa:bb:cc:dd:ee:03", ip_address: "10.0.0.3",
    device_name: "前台 PC", device_type: "PC", location: "1F",
    authorized_vlan: 321, vlan_source: "observed", vlan_initialized_at: null,
    vlan_observed_at: null, current_vlan: 321, current_vlan_known: true,
    current_vlan_stale: false, current_vlan_observed_at: "2026-12-01T02:00:00Z",
    last_switch_ip: "10.0.0.7", last_switch_port: "GE0/0/8",
    last_seen: "2026-12-02T03:10:00Z",
    status: "active", source: "manual", created_at: "2026-11-01T00:00:00Z",
  },
  {
    id: 2, mac_address: "aa:bb:cc:dd:ee:02", ip_address: null,
    device_name: "打印机", device_type: "打印机", location: "2F",
    authorized_vlan: null, vlan_source: null, vlan_initialized_at: null,
    vlan_observed_at: null, current_vlan: null, current_vlan_known: false,
    current_vlan_stale: false, current_vlan_observed_at: null,
    last_switch_ip: "10.0.0.8", last_switch_port: "GE0/0/9",
    last_seen: "2026-11-20T01:00:00Z",
    status: "active", source: "manual", created_at: "2026-11-01T00:00:00Z",
  },
  {
    id: 1, mac_address: "aa:bb:cc:dd:ee:01", ip_address: null,
    device_name: "会议室投影", device_type: "投影", location: "3F",
    authorized_vlan: null, vlan_source: null, vlan_initialized_at: null,
    vlan_observed_at: null, current_vlan: null, current_vlan_known: false,
    current_vlan_stale: false, current_vlan_observed_at: null,
    last_switch_ip: null, last_switch_port: null,
    last_seen: null,
    status: "active", source: "manual", created_at: "2026-11-01T00:00:00Z",
  },
]

async function mount() {
  const dom = new JSDOM(html, {
    url: "http://localhost/", runScripts: "outside-only", pretendToBeVisual: true,
    virtualConsole: new VirtualConsole(),
  })
  const { window } = dom
  const errors = []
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

  window.fetch = async (url, options = {}) => {
    const u = String(url)
    const ok = (data) => ({ ok: true, status: 200,
      json: async () => ({ code: 0, message: "ok", data }) })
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
  const menu = [...doc.querySelectorAll(".el-menu-item")]
    .find((el) => (el.textContent || "").trim() === "白名单")
  if (menu) {
    menu.dispatchEvent(new window.MouseEvent("click", { bubbles: true }))
    await tick(700)
  }
  return { dom, window, doc, errors, check, results, tick }
}

const all = []
const errorsAll = []

const ctx = await mount()
try {
  const { doc, window } = ctx

  // —— 表头 ——
  // 用表头文本定位列号而不是写死 nth-child：左边还有 #/MAC/IP 等列，
  // 写死序号的话以后插一列就测错列了。
  const headCells = [...doc.querySelectorAll(".el-table__header th")]
    .map((th) => (th.textContent || "").trim())
  const colIndex = headCells.indexOf("最后看到")
  ctx.check("表头有「最后看到」列", colIndex >= 0, JSON.stringify(headCells))

  const portIndex = headCells.indexOf("所在端口")
  ctx.check("「最后看到」紧跟在位置列之后（在哪 / 何时同批采集）",
    colIndex >= 0 && portIndex >= 0 && colIndex === portIndex + 1,
    "port=" + portIndex + " seen=" + colIndex)

  // —— 单元格内容 ——
  const bodyRows = () => [...doc.querySelectorAll(".el-table__body-wrapper tbody tr")]
    .filter((tr) => tr.querySelectorAll("td").length > 1)
  const cellText = (tr) => {
    const td = tr.querySelectorAll("td")[colIndex]
    return td ? (td.textContent || "").trim() : ""
  }
  const rows = bodyRows()
  ctx.check("渲染出 3 行数据", rows.length === 3, String(rows.length))

  const texts = rows.map(cellText)
  ctx.check("有值的行渲染成「月-日 时:分:秒」",
    texts.filter((t) => /^\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(t)).length === 2,
    JSON.stringify(texts))
  ctx.check("从没看到过的行显示 —（不补 0 / 不写未知）",
    texts.filter((t) => t === "—").length === 1, JSON.stringify(texts))
  ctx.check("不把授权或配置时刻当成「最后看到」",
    texts.every((t) => !t.includes("2026-12-01")), JSON.stringify(texts))

  // —— 排序：升序空值聚最前，降序空值沉最后 ——
  const macOf = (tr) => (tr.querySelectorAll("td")[headCells.indexOf("MAC")]?.textContent || "").trim()
  const th = [...doc.querySelectorAll(".el-table__header th")][colIndex]
  const clickSort = async () => {
    th.dispatchEvent(new window.MouseEvent("click", { bubbles: true }))
    await ctx.tick(400)
  }
  await clickSort()
  const asc = bodyRows().map(macOf)
  ctx.check("升序：从没看到过的排最前", asc[0] === "aa:bb:cc:dd:ee:01", JSON.stringify(asc))
  ctx.check("升序：早的在前、近的在后",
    asc[1] === "aa:bb:cc:dd:ee:02" && asc[2] === "aa:bb:cc:dd:ee:03", JSON.stringify(asc))
  await clickSort()
  const desc = bodyRows().map(macOf)
  ctx.check("降序：最近的排最前", desc[0] === "aa:bb:cc:dd:ee:03", JSON.stringify(desc))
  ctx.check("降序：从没看到过的沉最后", desc[2] === "aa:bb:cc:dd:ee:01", JSON.stringify(desc))
} finally {
  errorsAll.push(...ctx.errors)
  ctx.check("渲染期无异常", ctx.errors.length === 0, ctx.errors.slice(0, 2).join(" | "))
  all.push(...ctx.results)
  ctx.dom.window.close()
}

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, "\n" + (all.length - failed.length) + "/" + all.length
  + " 通过，渲染期异常 " + errorsAll.length + " 条\n")
process.exit(failed.length ? 1 : 0)
