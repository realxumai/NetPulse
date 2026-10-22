// W1 终验：阻断记录页（列表/筛选/解除文案/误判文案）+ 策略页（选交换机→选端口）。
//
// 跑法：先在库里建好 `w1-ui-tmp` 临时用户（口令见下方常量，跑完必须删），
// 再起 `chrome --headless=new --remote-debugging-port=9222`。
// 临时用户口令只是这次验证用的常量，**不是产品账号口令**。
const http = require("http");
const BASE = "http://127.0.0.1:8080";
const TEMP_USER = "w1-ui-tmp";
const TEMP_PASSWORD = "W1-ui-1a2b3c";

function req(path, options, body) {
  return new Promise((resolve, reject) => {
    const url = new URL(path, BASE);
    const data = body === undefined ? null : Buffer.from(JSON.stringify(body));
    const r = http.request({
      hostname: url.hostname, port: url.port, path: url.pathname + url.search,
      method: options.method || "GET",
      headers: { ...(options.headers || {}), ...(data ? { "Content-Type": "application/json", "Content-Length": data.length } : {}) },
    }, (resp) => {
      let s = "";
      resp.on("data", (c) => (s += c));
      resp.on("end", () => resolve({ status: resp.statusCode, body: s }));
    });
    r.on("error", reject);
    if (data) r.write(data);
    r.end();
  });
}

let seq = 0;
function cdp(ws, method, params) {
  return new Promise((resolve, reject) => {
    const id = ++seq;
    const onMessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.id !== id) return;
      ws.removeEventListener("message", onMessage);
      if (msg.error) reject(new Error(method + ": " + msg.error.message));
      else resolve(msg.result);
    };
    ws.addEventListener("message", onMessage);
    ws.send(JSON.stringify({ id, method, params: params || {} }));
  });
}

(async () => {
  const login = await req("/api/v1/session", { method: "POST" },
    { username: TEMP_USER, password: TEMP_PASSWORD });
  if (login.status !== 200) throw new Error("登录失败 " + login.status);
  const token = JSON.parse(login.body).token;

  const list = JSON.parse(await new Promise((resolve, reject) => {
    http.get("http://127.0.0.1:9222/json/list", (resp) => {
      let s = ""; resp.on("data", (c) => (s += c)); resp.on("end", () => resolve(s));
    }).on("error", reject);
  }));
  const target = list.find((t) => t.type === "page");
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => { ws.addEventListener("open", r); });
  await cdp(ws, "Page.enable");
  await cdp(ws, "Runtime.enable");

  const evaluate = async (expression) => {
    const out = await cdp(ws, "Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (out.exceptionDetails) throw new Error(JSON.stringify(out.exceptionDetails.text || out.exceptionDetails));
    return out.result.value;
  };

  await cdp(ws, "Page.navigate", { url: BASE + "/?v=w1f" });
  await new Promise((r) => setTimeout(r, 1200));
  await cdp(ws, "Runtime.evaluate", {
    expression: `sessionStorage.setItem("netpulse_token", ${JSON.stringify(token)});
                 sessionStorage.setItem("netpulse_user", ${JSON.stringify(TEMP_USER)});`,
  });
  await cdp(ws, "Page.navigate", { url: BASE + "/?v=w1g#blocks" });
  await new Promise((r) => setTimeout(r, 3500));

  const scoped = `(title) => {
    const main = document.querySelector(".el-main");
    const sections = [...main.querySelectorAll(":scope > section")].filter((s) => s.style.display !== "none");
    return sections.find((s) => [...s.querySelectorAll(".el-card__header")].some(
      (h) => h.innerText.trim().startsWith(title))) || null;
  }`;

  const page = await evaluate(`(() => {
    const s = (${scoped})("阻断记录");
    if (!s) return { found: false };
    const headers = [...s.querySelectorAll(".el-table__header th")].map((th) => th.innerText.trim()).filter(Boolean);
    const rows = [...s.querySelectorAll(".el-table__body-wrapper tbody tr")];
    return { found: true, headers, rows: rows.length, count: s.querySelector(".count")?.innerText.trim() };
  })()`);
  console.log("== 阻断记录页 ==");
  console.log("  表头:", page.headers.join(" | "), "| 行数:", page.rows, "| 计数:", page.count);

  // 点「解除」：这条已释放，应给出中文文案（不是 block_released）
  const release = await evaluate(`(async () => {
    const s = (${scoped})("阻断记录");
    const btn = [...s.querySelectorAll("button")].find((b) => b.innerText.trim() === "解除");
    const ok = window.confirm;
    window.confirm = () => true;
    btn.click();
    await new Promise((r) => setTimeout(r, 2500));
    window.confirm = ok;
    return {
      error: document.querySelector(".page-error")?.innerText.trim() || "",
      dialog: [...document.querySelectorAll(".el-dialog")].filter((d) => d.offsetParent !== null).length,
    };
  })()`);
  console.log("\n== 点「解除」（记录已释放）==");
  console.log("  提示:", release.error || "（无）", "| 结果框:", release.dialog);

  // 误判：真点，看文案（会写库——这是产品自身的动作，dev 库可接受）
  const fp = await evaluate(`(async () => {
    const s = (${scoped})("阻断记录");
    const btn = [...s.querySelectorAll("button")].find((b) => b.innerText.trim() === "标误判");
    if (!btn) return { skipped: "没有可标误判的记录" };
    const ok = window.confirm;
    window.confirm = () => true;
    btn.click();
    await new Promise((r) => setTimeout(r, 2500));
    window.confirm = ok;
    return {
      notice: document.querySelector(".page-error")?.innerText.trim() || "",
      tags: [...s.querySelectorAll(".el-table__body-wrapper tbody tr")].map(
        (tr) => tr.innerText.includes("已标误判")).filter(Boolean).length,
    };
  })()`);
  console.log("\n== 点「标误判」==");
  console.log(" ", JSON.stringify(fp));

  // 策略页：选交换机 → 端口下拉应被填上
  await cdp(ws, "Page.navigate", { url: BASE + "/?v=w1h#policies" });
  await new Promise((r) => setTimeout(r, 3500));
  const policy = await evaluate(`(async () => {
    const s = (${scoped})("新增策略");
    if (!s) return { found: false };
    // 作用域选「端口」
    const scopeSelect = s.querySelectorAll(".el-select")[0];
    scopeSelect.querySelector("input").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 500));
    let items = [...document.querySelectorAll(".el-select-dropdown__item")].filter((i) => i.offsetParent !== null);
    const portOption = items.find((i) => i.innerText.trim() === "端口");
    if (!portOption) return { found: true, step: "找不到端口选项", items: items.map((i) => i.innerText.trim()) };
    portOption.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 800));

    const selects = [...s.querySelectorAll(".el-select")];
    const switchSelect = selects[1];
    switchSelect.querySelector("input").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 800));
    items = [...document.querySelectorAll(".el-select-dropdown__item")].filter((i) => i.offsetParent !== null);
    const firstSwitch = items[0];
    const switchLabel = firstSwitch ? firstSwitch.innerText.trim() : "";
    if (firstSwitch) firstSwitch.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 2000));

    // 再开端口下拉
    const portSelect = [...s.querySelectorAll(".el-select")][2];
    const disabled = portSelect.className.includes("is-disabled") || !!portSelect.querySelector("input")?.disabled;
    portSelect.querySelector("input").dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 800));
    const portItems = [...document.querySelectorAll(".el-select-dropdown__item")].filter((i) => i.offsetParent !== null);
    return {
      found: true,
      switchLabel,
      portDisabled: disabled,
      portOptions: portItems.length,
      firstPorts: portItems.slice(0, 3).map((i) => i.innerText.trim()),
      error: document.querySelector(".page-error")?.innerText.trim() || "",
    };
  })()`);
  console.log("\n== 策略页：选交换机 → 端口 ==");
  console.log(" ", JSON.stringify(policy, null, 2));

  ws.close();
})().catch((err) => {
  console.error("失败:", err.message);
  process.exit(1);
});
