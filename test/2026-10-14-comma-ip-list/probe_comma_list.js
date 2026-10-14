// 端到端确认：界面上真填 `10.51.6.62,192.127.8.2`，看**提交出去的 payload 是什么**。
//
// `check_split.js` 验的是函数，`verify_against_iprange.py` 验的是两端一致，
// 这一条补上「函数到界面」这一段：中间隔着 `batchRegister`、对话框、
// 实时提示，任何一环把文本改回去，红灯都不会亮。
//
// **不连设备、不写库**：POST /api/v1/switches/batch 用注入的假 fetch 拦掉。
// 真发出去就是真的逐台 SNMP/SSH 探测，界面回归不该碰设备。
//
// 用法：node probe_comma_list.js <token> [user]
const fs = await import("node:fs");
const path = await import("node:path");

const BASE = "http://127.0.0.1:8080";
const DEBUG = "http://127.0.0.1:9222";
const TOKEN = process.argv[2];
const USER = process.argv[3] || "admin";
const OUT_DIR = path.dirname(new URL(import.meta.url).pathname.replace(/^\//, ""));

// **用户报的那一例，原样照抄。** 换成自己编的例子就验不出这个 bug 了。
const TYPED = "10.51.6.62,192.127.8.2";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function openTab() {
  const res = await fetch(`${DEBUG}/json/new?${encodeURIComponent(BASE + "/")}`, { method: "PUT" });
  return res.json();
}
function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const pending = new Map();
    let id = 0;
    ws.onopen = () => {
      const send = (method, params = {}) => new Promise((res, rej) => {
        const mid = ++id; pending.set(mid, { res, rej });
        ws.send(JSON.stringify({ id: mid, method, params }));
      });
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.id && pending.has(msg.id)) {
          const { res, rej } = pending.get(msg.id); pending.delete(msg.id);
          msg.error ? rej(new Error(msg.error.message)) : res(msg.result);
        }
      };
      resolve(send);
    };
    ws.onerror = reject;
  });
}
async function evaluate(send, expr) {
  const out = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (out.exceptionDetails) {
    const lines = String(expr).split("\n");
    const ln = out.exceptionDetails.lineNumber;
    throw new Error(JSON.stringify(out.exceptionDetails.exception?.description || out.exceptionDetails.text)
      + "\n出错行附近：" + lines.slice(Math.max(0, ln - 2), ln + 2).join("\n"));
  }
  return out.result.value;
}

const results = [];
function step(label, ok, extra = "") {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${extra ? " | " + extra : ""}`);
}

// 对话框是 position: fixed，里面每个元素的 offsetParent 都是 null，
// 判可见性一律用 getBoundingClientRect 的高度。
const ACTIVE_PANE = `
  (() => { const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    if (!d) return null;
    return [...d.querySelectorAll(".el-tab-pane")].find(p => p.getBoundingClientRect().height > 0) || null; })()`;

async function clickAt(send, pickExpr) {
  const box = JSON.parse(await evaluate(send, `(() => { const el = (${pickExpr}); if (!el) return JSON.stringify(null);
    const r = el.getBoundingClientRect();
    return JSON.stringify({ x: r.left + r.width / 2, y: r.top + r.height / 2 }); })()`));
  if (!box) return false;
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
    await send("Input.dispatchMouseEvent", {
      type, x: box.x, y: box.y, button: "left", clickCount: 1, buttons: type === "mousePressed" ? 1 : 0,
    });
  }
  return true;
}

(async () => {
  const tab = await openTab();
  const send = await connect(tab.webSocketDebuggerUrl);
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });
  for (let i = 0; i < 40; i++) {
    if (await evaluate(send, `!!document.querySelector("#app[data-v-app]")`)) break;
    await sleep(250);
  }
  await evaluate(send, `sessionStorage.setItem("netpulse_token", ${JSON.stringify(TOKEN)});
                        sessionStorage.setItem("netpulse_user", ${JSON.stringify(USER)});`);
  await send("Page.reload", { ignoreCache: true });
  await sleep(3500);
  await evaluate(send, `location.hash = "#switches"`);
  await sleep(2500);

  // 拦掉批量登记。**下面这段是模板字符串，里面不能出现反引号。**
  await evaluate(send, `(() => {
    window.__npCalls = [];
    const real = window.fetch.bind(window);
    window.fetch = async (url, opts) => {
      const u = String(url);
      const method = (opts && opts.method || "GET").toUpperCase();
      if (method === "POST" && u.includes("/api/v1/switches/batch")) {
        window.__npCalls.push(JSON.parse(opts.body));
        await new Promise(r => setTimeout(r, 300));
        return new Response(JSON.stringify({ data: { total: 2, registered: 2, skipped: 0, failed: 0, results: [
          { ip_address: "10.51.6.62", registered: true, name: "探针假设备", model: "S5735S-L", is_huawei: true, mac_source: "snmp" },
          { ip_address: "192.127.8.2", registered: true, name: "探针假设备2", model: "S5735S-L", is_huawei: true, mac_source: "snmp" },
        ] } }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return real(url, opts);
    };
    return true;
  })()`);

  // 打开对话框 → 批量登记页签
  await clickAt(send, `[...document.querySelectorAll(".sw-actions button")].find(x => x.innerText.trim() === "批量登记")`);
  await sleep(1200);

  // 原样填用户报的那一串
  await evaluate(send, `(() => {
    const input = document.querySelector('input[placeholder*="10.1.1.1-10.1.1.60"]');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, ${JSON.stringify(TYPED)});
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  })()`);
  await sleep(900);

  const hint = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    return JSON.stringify({ text: d.innerText.replace(/\\s+/g, " ").slice(0, 300) });
  })()`));
  step("实时提示说的是 2 个地址", /将探测 2 个地址/.test(hint.text || ""), (hint.text || "").slice(0, 120));

  // SNMP 档案必选
  await clickAt(send, `(() => { const pane = (${ACTIVE_PANE}); return pane ? pane.querySelector(".el-select") : null; })()`);
  await sleep(900);
  await evaluate(send, `(() => {
    const opts = [...document.querySelectorAll(".el-select-dropdown__item")].filter(x => x.offsetParent);
    if (opts.length) opts[0].click();
    return !!opts.length;
  })()`);
  await sleep(700);

  await clickAt(send, `(() => { const pane = (${ACTIVE_PANE}); if (!pane) return null;
    return [...pane.querySelectorAll("button")].find(b => b.innerText.trim() === "批量登记") || null; })()`);
  await sleep(2000);

  const sent = JSON.parse(await evaluate(send, `JSON.stringify({
    calls: window.__npCalls || [],
    err: (document.querySelector(".page-error") || {}).innerText || "",
    notice: (document.querySelector(".page-error") + "" || "").slice(0, 0),
    summary: (document.querySelector(".sw-summary") || {}).innerText || "",
  })`));

  const ranges = sent.calls.map((c) => c.ip_range);
  step("提交了一次请求", sent.calls.length === 1, JSON.stringify(ranges));
  step("提交出去的就是用户写的那一串（没被改写）",
       JSON.stringify(ranges) === JSON.stringify([TYPED]), JSON.stringify(ranges));
  step("没有出现 3058434501 那句拒绝", !/3058434501|个地址，单次请求最多/.test(sent.err || ""), (sent.err || "").slice(0, 120));
  step("跑完收成一行摘要", /登记 2/.test(sent.summary || ""), (sent.summary || "").slice(0, 120));

  // 结论里出现的 IP 必须就是用户点名的两个
  const rows = JSON.parse(await evaluate(send, `(() => {
    const btn = [...document.querySelectorAll(".sw-summary-ops button")].find(x => x.innerText.includes("查看明细"));
    if (btn) btn.click();
    return JSON.stringify(true);
  })()`));
  await sleep(1000);
  const ips = JSON.parse(await evaluate(send, `(() => {
    const box = document.querySelector(".sw-summary-detail");
    if (!box) return JSON.stringify([]);
    return JSON.stringify([...box.querySelectorAll("tbody tr")]
      .map(tr => (tr.querySelectorAll("td")[0] || {}).innerText || "").map(s => s.trim()));
  })()`));
  step("明细里的 IP 就是用户点名的两个（没有多探出来的）",
       JSON.stringify(ips) === JSON.stringify(["10.51.6.62", "192.127.8.2"]), JSON.stringify(ips));

  const shot = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(path.join(OUT_DIR, "ui-comma-list.png"), Buffer.from(shot.data, "base64"));
  console.log("截图已保存 ui-comma-list.png");

  console.log("-".repeat(60));
  console.log(`合计 ${results.length} 项，通过 ${results.filter(Boolean).length} 项`);
  process.exit(results.every(Boolean) ? 0 : 1);
})().catch((e) => { console.error("ERROR:", e.message); process.exit(2); });
