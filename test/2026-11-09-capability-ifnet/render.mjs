// §30.12 真 Vue 渲染 / 交互验收（jsdom + 仓库自带 Vue / Element Plus）。
//
// 这一轮要盯的不是文案，是**交互**：
//   ①  capability 页点缺项 → 抽屉里能直接发起下发，不再有「去交换机页」；
//   ②  点按钮后 `location.hash` 不变、下发对话框仍真的出现在 DOM 里
//       （`append-to-body` 生效，没有被隐藏 section 的 display:none 吃掉）；
//   ③  白名单外的台是「只读走查」，确认下发按钮被禁用。
//
// 沙箱 chrome 在 4GB `ulimit -v` 下 core dump，真浏览器跑不了；这里是
// 真编译 + 真挂载，能抓渲染期 TypeError 与 Teleport 落点，不连设备、不连库。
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

const NOW = "2026-11-09T03:35:57Z"
const trapDetail = (missing, push) => ({
  target_hosts: ["192.127.32.11"],
  notify_view: "HWview",
  view_covers_trap: true,
  global_switch: "enable",
  ifnet_feature_on: false,
  feature_lines: [],
  missing,
  receive_address: "192.127.32.11",
  receive_address_configured: true,
  push,
})
const cap = (code, state, summary, extra = {}) => ({
  code, state, pushable: false, summary,
  detail: { missing: [] }, cause: null, remediation: null, ...extra,
})
const row = (sid, name, trapCap) => ({
  switch_id: sid, name,
  ip_address: sid === 3172 ? "192.127.241.27" : "192.127.241.26",
  firmware: sid === 3172 ? "V200R024C00SPC500" : "V200R010C00SPC600",
  online: true, reach: "online", status_fresh: true,
  status_at: NOW, status_age_sec: 12, last_collect_at: NOW,
  backup_at: NOW, verified_at: NOW, evidence_at: NOW,
  evidence_age_days: 0.1, unchanged_verified: true, backup_stale: false,
  capabilities: {
    trap_send: trapCap,
    syslog_center: cap("syslog_center", "ok", "已配"),
    clock_timezone: cap("clock_timezone", "ok", "BJ +08:00"),
    ntp_server: cap("ntp_server", "ok", "已配"),
  },
})

// ① .27：真库形状 —— 三件套齐、只缺 IFNET，R024 不在 snmp-link-trap 白名单
//    ⇒ pushable=false、只开放只读走查。
const dot27 = cap("trap_send", "partial", "缺 IFNET 开关", {
  pushable: false,
  detail: trapDetail(["IFNET 开关"],
    { packs: [], order: [], uncovered: ["IFNET 开关"] }),
  cause: "never",
  remediation: {
    source: "config_templates", profiled: true, executable: false,
    verification_pending: true, undo_note: "撤销形态未逐固件实测前恒存疑。",
    hazards: [], blocking_hazards: [],
    items: [{
      missing: "IFNET 开关",
      command: "snmp-agent trap enable feature-name IFNET",
      undo: null, evidence_level: "live_probe", write_verified: false,
      hazard: "feature 开关族撤销存在已实证的残留风险。",
      source_detail: "固件命令字典（2026-11-07 只读普查）",
    }],
  },
})

// ② .26：缺 notify-view，固件在 snmp-link-trap 白名单 ⇒ pushable=true。
const dot26 = cap("trap_send", "partial", "缺 notify-view、IFNET 开关 等", {
  pushable: true,
  detail: trapDetail(["notify-view", "IFNET 开关"], {
    packs: [{ id: "snmp-link-trap", items: ["IFNET 开关", "notify-view"] }],
    order: ["snmp-link-trap"], uncovered: [],
  }),
})

const capData = {
  receive_address: "192.127.32.11", status_window_sec: 300,
  backup_stale_days: 7,
  summary: {
    total: 2, online: 2, offline: 0, status_unknown: 0,
    stale_backup: 0, pushable: 1,
    trap: { ok: 0, partial: 2, none: 0, no_backup: 0 },
  },
  rows: [row(3172, "test（.27）", dot27), row(111, "R010 试点（.26）", dot26)],
}

window.fetch = async (url, options) => {
  const u = String(url)
  // 走查是本次唯一会发出的 API 调用；返回假 plan，不连设备、不写库。
  if (u.includes("/api/v1/ops/trap-target:dry-run")) {
    return {
      ok: true, status: 200,
      json: async () => ({ code: 0, message: "ok", data: {
        ticket_id: "render-ticket", dry_run_digest: "a".repeat(64),
        op_state: "planned", summary: { planned: 1 }, items: [],
      } }),
    }
  }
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
const bodyText = () => doc.body.textContent
const has = (s) => bodyText().includes(s)
const failures = []
const check = (label, ok, extra = "") => {
  console.log((ok ? "OK   " : "FAIL ") + label + (extra ? " — " + extra : ""))
  if (!ok) failures.push(label + (extra ? " — " + extra : ""))
}
const buttonWith = (text) => [...doc.querySelectorAll("button")]
  .find((b) => b.textContent.includes(text))

check("Vue 挂载在能力自检页", has("设备能力自检"))
check("无渲染期异常 / Vue warn", errors.length === 0, errors.slice(0, 3).join(" | "))
check("列头改为「trap 配置（离线）」", has("trap 配置（离线）"))
check("列表标签标出「未证实」", has("缺 IFNET 开关（未证实）"))
check("导语说明 IFNET 只管链路 up/down", has("它只管链路 up/down"))
check("能力表格 2 行", doc.querySelectorAll(".el-table__body tr").length >= 2)

// —— .27：点缺项 → 抽屉 ——
const b27 = buttonWith("缺 IFNET 开关（未证实）")
check("找到 .27 的缺项按钮", !!b27)
if (b27) {
  b27.click()
  await new Promise((r) => setTimeout(r, 200))
  check("抽屉给出 IFNET 证据边界说明", has("不影响整机 trap 送达") && has("证据不足"))
  check("抽屉给出 trap all Current 列", has("display snmp-agent trap all"))
  check("抽屉不再叫人去「交换机」页", !has("下发入口：交换机") && !has("会切到「交换机」页"))
  check("修复参考先警告别直接补", has("配置未见显式行 ≠ 设备开关没开"))
  check("证据表标签改成「配置里有 IFNET 显式开启行」", has("配置里有 IFNET 显式开启行"))
  check("白名单外只给只读走查按钮", !!buttonWith("在此只读走查（不写设备）"))
  check("白名单外不放行确认下发", has("产品不放行确认下发"))

  // —— 点「在此只读走查」：不跳页 + 对话框真出现 ——
  const go = buttonWith("在此只读走查（不写设备）")
  if (go) {
    go.click()
    await new Promise((r) => setTimeout(r, 250))
    check("点了不跳页（hash 仍是 #capabilities）",
      window.location.hash === "#capabilities", window.location.hash)
    check("下发对话框真的出现在 DOM", has("Trap 下发 ·") && has("走查（只读）"))
    check("对话框带只读警示", has("本次仅做只读走查") && has("一条写命令都不会发"))
    // append-to-body 的关键判据：**下发对话框本身**不能留在隐藏的
    // `v-show="page === 'switches'"` section 里（留在里面在浏览器里看不见）。
    const pushDialog = [...doc.querySelectorAll(".el-overlay, .el-dialog")]
      .find((n) => n.textContent.includes("走查（只读）") && n.textContent.includes("本次仅做只读走查"))
    const hostSection = pushDialog && pushDialog.closest("section")
    const hidden = hostSection && hostSection.style
      && hostSection.style.display === "none"
    check("下发对话框脱离隐藏的 switches section",
      !!pushDialog && !hidden,
      pushDialog ? "host=" + (hostSection ? hostSection.getAttribute("v-show") || "section" : "body 层")
                 : "没找到下发对话框")
    check("确认下发按钮在 form 阶段不出现", !buttonWith("确认下发"))

    // 真的走一次（假 API）到 preview，验证 readonly 护栏把「确认下发」按死。
    const dryRunBtn = buttonWith("走查（只读）")
    if (dryRunBtn) {
      dryRunBtn.click()
      await new Promise((r) => setTimeout(r, 250))
      const applyBtn = buttonWith("确认下发")
      check("走查后进入 preview", !!applyBtn)
      check("readonly 下「确认下发」被禁用",
        !!applyBtn && applyBtn.disabled === true,
        applyBtn ? "disabled=" + applyBtn.disabled : "按钮没渲染")
    } else {
      check("找到「走查（只读）」按钮", false)
    }
    check("抽屉保持打开（上下文不丢）", has("关于「缺 IFNET 开关」"))
  } else {
    check("找到只读走查按钮", false)
  }
}

check("交互后仍无渲染期异常", errors.length === 0, errors.slice(0, 3).join(" | "))

console.log("\n" + (failures.length
  ? "失败 " + failures.length + " 条：\n" + failures.join("\n")
  : "全部通过（jsdom + 真 Vue/Element Plus 挂载，未连设备、未连库）"))
window.close()
process.exit(failures.length ? 1 : 0)
