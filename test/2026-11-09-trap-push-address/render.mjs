// §30.13 真 Vue 渲染 / 交互验收（jsdom + 仓库自带 Vue / Element Plus）。
//
// 复现的是用户现场：产品未配置 TRAP_RECEIVE_ADDRESS，在 .26 点「缺项 → 抽屉 →
// 在此下发」预演时，旧版会 400 并在红条里只印出 "target_address"。
//
// 2026-11-29 按 §30.15/§30.25 后文案重写：dry-run 中文名「走查」已改为
// 「只读预演」，「本次没有自动预填接收地址」拆成短句「本次没有自动预填」。
// 改的是断言，不是产品行为。
// 两个独立场景（各自重新挂载，互不污染）：
//   ① .26 / snmp-link-trap：包不需要地址 ⇒ 空地址也必须能走查到 preview；
//   ② 缺 target-host 的台 / trap-target：地址必填 ⇒ 前端先给中文提示、不发请求。
//
// 沙箱 chrome 在 4GB `ulimit -v` 下 core dump，真浏览器跑不了；这里是真编译 +
// 真挂载，能抓渲染期 TypeError。全程不连设备、不连库、不发写命令。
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
const NOW = "2026-11-09T07:00:00Z"

const cap = (code, state, summary, extra = {}) => ({
  code, state, pushable: false, summary,
  detail: { missing: [] }, cause: null, remediation: null, ...extra,
})

function capDataFor(missing, order, packItems) {
  const trapCap = cap("trap_send", "partial", "缺 " + missing.join("、"), {
    pushable: true,
    detail: {
      target_hosts: ["192.127.32.11"],
      notify_view: "HWview",
      view_covers_trap: true,
      global_switch: "enable",
      ifnet_feature_on: false,
      feature_lines: [],
      missing,
      receive_address: null,
      receive_address_configured: false,
      push: {
        packs: [{ id: order[0], items: packItems }],
        order,
        uncovered: [],
      },
    },
  })
  const row = {
    switch_id: 111, name: "R010 试点（.26）", ip_address: "192.127.241.26",
    firmware: "V200R010C00SPC600",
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
  }
  return {
    // 关键现场条件：**没有配置 TRAP_RECEIVE_ADDRESS**。
    receive_address: null, status_window_sec: 300, backup_stale_days: 7,
    summary: {
      total: 1, online: 1, offline: 0, status_unknown: 0,
      stale_backup: 0, pushable: 1,
      trap: { ok: 0, partial: 1, none: 0, no_backup: 0 },
    },
    rows: [row],
  }
}

async function scenario(label, missing, order, packItems, oldApi = false) {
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

  const dryRuns = []
  window.fetch = async (url, options) => {
    const u = String(url)
    if (u.includes("/api/v1/ops/trap-target:dry-run")) {
      dryRuns.push(JSON.parse(options.body))
      if (oldApi) {
        // 线上当前状态：API 还是 14:58:04 那个旧进程，仍强制校验地址。
        return {
          ok: false, status: 400,
          json: async () => ({ code: 400, message: "target_address", data: null }),
        }
      }
      return {
        ok: true, status: 200,
        json: async () => ({ code: 0, message: "ok", data: {
          ticket_id: "render-ticket", dry_run_digest: "a".repeat(64),
          op_state: "planned", summary: { planned: 1 }, items: [],
        } }),
      }
    }
    const data = u.includes("/api/v1/switch-capabilities")
      ? capDataFor(missing, order, packItems) : []
    return { ok: true, status: 200, json: async () => ({ code: 0, message: "ok", data }) }
  }

  for (const file of ["vendor/vue.global.prod.js", "vendor/element-plus.full.min.js",
    "vendor/zh-cn.min.js"]) {
    window.eval(read(file))
  }
  window.eval(read("app.js"))
  await new Promise((r) => setTimeout(r, 900))

  const doc = window.document
  const has = (s) => doc.body.textContent.includes(s)
  const buttonWith = (text) => [...doc.querySelectorAll("button")]
    .find((b) => b.textContent.includes(text))
  // footer 的「只读预演」按钮要精确匹配：抽屉里的「连设备核对（只读预演）」
  // 也含这四个字，includes 会先命中抽屉那个，点了等于重开对话框。
  const dryRunButton = () => [...doc.querySelectorAll("button")]
    .find((b) => b.textContent.trim() === "只读预演")
  const results = []
  const check = (name, ok, extra = "") => {
    results.push({ name, ok, extra })
    // 同步写 stdout：末尾要 process.exit（jsdom 的自动刷新 setInterval 会
    // 让 Node 一直不退出），console.log 走 pipe 时可能来不及 flush。
    fs.writeSync(1, (ok ? "OK   " : "FAIL ") + label + " / " + name
      + (extra ? " — " + extra : "") + "\n")
  }

  check("Vue 挂载、0 渲染期异常", has("设备能力自检") && errors.length === 0,
    errors.slice(0, 2).join(" | "))
  const missingBtn = buttonWith("缺 " + missing.join("、"))
  check("找到缺项按钮", !!missingBtn)
  if (missingBtn) {
    missingBtn.click()
    await new Promise((r) => setTimeout(r, 200))
    const go = buttonWith("在此下发（预填这台）")
    check("抽屉给出「在此下发」", !!go)
    if (go) {
      go.click()
      await new Promise((r) => setTimeout(r, 250))
      check("对话框就地打开、未跳页",
        has("Trap 下发 ·") && window.location.hash === "#capabilities")
      check("抽屉不再谎称「地址预填为 NetPulse 接收地址」",
        !has("地址预填为 NetPulse 接收地址"))
      await yieldChecks(label, order, { doc, has, buttonWith, dryRunButton, check, dryRuns, oldApi })
    }
  }
  // 关掉窗口 = 清掉 app.js 的 status/trap 自动刷新 setInterval，否则第二个
  // 场景与 process.exit 之前会一直挂着 timer。
  dom.window.close()
  return results
}

// 两个场景各自的交互断言；用回调注入是为了复用上面那段挂载骨架。
async function yieldChecks(label, order, ctx) {
  const { doc, has, buttonWith, dryRunButton, check, dryRuns, oldApi } = ctx
  if (order[0] === "snmp-link-trap") {
    check("link-trap 不显示「接收端地址」输入框", !has("接收端地址（本机 NAC 的 IP）"))
    check("link-trap 不弹 TRAP_RECEIVE_ADDRESS 警示", !has("本次没有自动预填"))
    check("link-trap 显示风险确认勾", has("我知道 feature 级开关的撤销"))
    // Element Plus 的 checkbox 是自定义控件；直接点原生 input 才能触发
    // v-model 的 change。点 label 在 jsdom 里不一定激活得到。
    const riskInput = [...doc.querySelectorAll('input[type="checkbox"]')]
      .find((i) => (i.closest("label") || {}).textContent
        && i.closest("label").textContent.includes("feature 级开关的撤销"))
    check("找到风险确认 checkbox", !!riskInput)
    if (riskInput) riskInput.click()
    // v-model 与后续 DOM 更新是异步的，别在 click 的同一 tick 就点走查。
    await new Promise((r) => setTimeout(r, 150))
    const run = dryRunButton()
    check("找到只读预演按钮", !!run)
    if (run) {
      run.click()
      // 走查是 async；留够微任务与 setTimeout 的时间。
      await voidPromise(doc, has, buttonWith, check, dryRuns, oldApi)
    }
  } else {
    check("trap-target 显示接收端地址输入框", has("接收端地址（本机 NAC 的 IP）"))
    check("未配置 env 时给出明确警示", has("本次没有自动预填"))
    const run = dryRunButton()
    if (run) {
      run.click()
      // 本地校验是同步的，但 el-alert 的 v-if 渲染要等 Vue 更新。
      await new Promise((r) => setTimeout(r, 150))
      const redBar = doc.querySelector(".el-alert--error")
        ? doc.querySelector(".el-alert--error").textContent : ""
      check("空地址不发请求（前端先拦）", dryRuns.length === 0,
        "请求数=" + dryRuns.length)
      check("红条说人话、不再露英文字段名",
        has("接收端地址没填或不是合法 IPv4") && !redBar.includes("target_address"),
        "redBar=" + redBar.trim().slice(0, 120))
    }
  }
}

// 场景 ① 的异步收尾：等 fetch 往返完成后再断言。
async function voidPromise(doc, has, buttonWith, check, dryRuns, oldApi) {
  await new Promise((r) => setTimeout(r, 400))
  const redBar = doc.querySelector(".el-alert--error")
    ? doc.querySelector(".el-alert--error").textContent : ""
  if (oldApi) {
    check("旧 API 报 target_address 时点明「要重启」",
      has("旧版 API 仍在强制校验这个参数"),
      "redBar=" + redBar.trim().slice(0, 160))
    check("不叫用户去填界面上不存在的地址框",
      !has("接收端地址没填或不是合法 IPv4"))
    return
  }
  check("预演没有报错红条", redBar.trim() === "", "redBar=" + redBar.trim().slice(0, 160))
  check("link-trap 空地址真的发起预演", dryRuns.length === 1,
    "请求数=" + dryRuns.length)
  if (dryRuns.length) {
    check("请求里 target_address 是空串（后端 §30.13 会接受）",
      dryRuns[0].target_address === "",
      JSON.stringify(dryRuns[0].target_address))
    check("请求里预选包是 snmp-link-trap",
      dryRuns[0].pack === "snmp-link-trap", dryRuns[0].pack)
  }
  check("预演进入 preview（不是 400 红条）", !!buttonWith("确认下发"))
  check("页面没有「target_address」裸码红条",
    !doc.querySelector(".el-alert--error")?.textContent.includes("target_address"))
}

const all = []
all.push(...await scenario("① .26 / link-trap",
  ["IFNET 开关"], ["snmp-link-trap"], ["IFNET 开关"]))
all.push(...await scenario("② 缺 target-host / trap-target",
  ["target-host"], ["trap-target"], ["target-host"]))
all.push(...await scenario("③ .26 / 旧 API 过渡态",
  ["IFNET 开关"], ["snmp-link-trap"], ["IFNET 开关"], true))

const failed = all.filter((r) => !r.ok)
fs.writeSync(1, "\n" + (failed.length
  ? "失败 " + failed.length + " 条：\n" + failed.map((f) => "  - " + f.name).join("\n")
  : "全部通过（" + all.length + " 条，真 Vue/Element Plus 挂载，未连设备/未连库）") + "\n")
process.exit(failed.length ? 1 : 0)
