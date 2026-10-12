// 临时探针：用 CDP 驱动无头 Chrome，预置会话 Token 后验证登录后的主界面。用后即删。
// 用法: node probe_ui.js <token>
const TOKEN = process.argv[2];
const BASE = "http://127.0.0.1:8080";
const DEBUG = "http://127.0.0.1:9222";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function openTab() {
  const res = await fetch(`${DEBUG}/json/new?${encodeURIComponent(BASE + "/")}`, {
    method: "PUT",
  });
  return res.json();
}

function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const pending = new Map();
    let id = 0;
    ws.onopen = () => {
      const send = (method, params = {}) =>
        new Promise((res, rej) => {
          const mid = ++id;
          pending.set(mid, { res, rej });
          ws.send(JSON.stringify({ id: mid, method, params }));
        });
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.id && pending.has(msg.id)) {
          const { res, rej } = pending.get(msg.id);
          pending.delete(msg.id);
          msg.error ? rej(new Error(msg.error.message)) : res(msg.result);
        }
      };
      resolve(send);
    };
    ws.onerror = reject;
  });
}

async function evaluate(send, expr) {
  const out = await send("Runtime.evaluate", {
    expression: expr,
    returnByValue: true,
    awaitPromise: true,
  });
  if (out.exceptionDetails) throw new Error(JSON.stringify(out.exceptionDetails));
  return out.result.value;
}

const results = [];
function step(label, ok, extra = "") {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${extra ? " | " + extra : ""}`);
}

(async () => {
  const tab = await openTab();
  const send = await connect(tab.webSocketDebuggerUrl);
  await send("Page.enable");
  await send("Runtime.enable");

  // 等首屏（登录页）渲染
  for (let i = 0; i < 40; i++) {
    const mounted = await evaluate(send, `!!document.querySelector("#app[data-v-app]")`);
    if (mounted) break;
    await sleep(250);
  }

  // 写入会话并刷新，模拟已登录状态
  await evaluate(
    send,
    `sessionStorage.setItem("netpulse_token", ${JSON.stringify(TOKEN)});
     sessionStorage.setItem("netpulse_user", "admin");`
  );
  await send("Page.reload", { ignoreCache: true });
  await sleep(3500);

  const info = await evaluate(
    send,
    `JSON.stringify({
       mounted: !!document.querySelector("#app[data-v-app]"),
       hasLoginForm: !!document.querySelector("form.login-form"),
       user: sessionStorage.getItem("netpulse_user"),
       tokenSet: !!sessionStorage.getItem("netpulse_token"),
       menus: [...document.querySelectorAll("aside a, .side a, nav a")].map(a => a.textContent.trim()),
       heading: (document.querySelector("h1,h2") || {}).textContent || "",
       text: document.body.innerText.slice(0, 1200),
       vueErrors: window.__errors || []
     })`
  );
  const page = JSON.parse(info);

  step("Vue 挂载", page.mounted);
  step("已登录不再显示登录表单", !page.hasLoginForm, `hasLoginForm=${page.hasLoginForm}`);
  step("会话已写入", page.tokenSet && page.user === "admin", `user=${page.user}`);
  step("侧栏菜单出现", page.menus.length > 0, `menus=${JSON.stringify(page.menus)}`);

  const wantMenus = ["交换机", "端口角色", "白名单", "终端台账", "告警", "审计", "采集副本"];
  const missing = wantMenus.filter((m) => !page.menus.some((x) => x.includes(m)));
  step("一期 7 个菜单齐全", missing.length === 0, missing.length ? `缺=${missing}` : "");

  // 逐页切换，确认每页都能渲染出列表骨架
  const pages = ["switches", "ports", "whitelists", "devices", "events", "audits", "wizard"];
  for (const p of pages) {
    await evaluate(send, `location.hash = "#${p}"`);
    await sleep(1500);
    const txt = await evaluate(send, `document.body.innerText.slice(0, 400)`);
    const hasTable =
      (await evaluate(send, `!!document.querySelector("table, .el-table, .empty, .el-empty")`)) ||
      txt.includes("暂无") ||
      txt.length > 50;
    step(`页面 #${p} 渲染`, hasTable, `textLen=${txt.length}`);
  }

  // 断言阻断/拓扑等二期入口不应出现
  const full = await evaluate(send, `document.body.innerText`);
  const banned = ["阻断", "解除阻断", "拓扑", "上联 VLAN", "实时阻断"];
  const found = banned.filter((b) => full.includes(b));
  step("不出现二期阻断/拓扑入口", found.length === 0, found.length ? `出现=${found}` : "");

  // 屏幕截图留档
  const shot = await send("Page.captureScreenshot", { format: "png" });
  const fs = await import("node:fs");
  fs.writeFileSync(
    "D:/test/NetPulse/test/2026-10-12-env-check/ui-after-login.png",
    Buffer.from(shot.data, "base64")
  );
  console.log("截图已保存 ui-after-login.png");

  console.log("-".repeat(60));
  console.log(`合计 ${results.length} 项，通过 ${results.filter(Boolean).length} 项`);
  process.exit(results.every(Boolean) ? 0 : 1);
})().catch((e) => {
  console.error("ERROR:", e.message);
  process.exit(2);
});
