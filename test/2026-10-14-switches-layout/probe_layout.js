// CDP 驱动无头 Chrome，验证交换机页布局调整（2026-10-14）。
//
// 这次改的是**呈现层**：两张登记表单收进对话框，台账表撑满视口，
// 过程状态只在运行中出现、跑完隐藏，跑完的结论收成一行摘要。
//
// **纪律：本探针不连设备、不写库。** 第 8~11 条要驱动一次批量登记，
// 用注入的假 fetch 拦掉 POST /api/v1/switches/batch，其余请求照常走真实接口
// （只有 GET）。一期 `SNMP_PROBE_ENABLED` 默认开着，但这条路径压根不碰设备：
// 真正发包的是后端，前端只是发 HTTP。拦在 fetch 这一层就等于没发生过。
//
// 用法：
//   node probe_layout.js <token> [user]
// 取 token：
//   (Invoke-RestMethod -Uri http://127.0.0.1:8080/api/v1/session -Method Post `
//     -Body '{"username":"admin","password":"admin"}' -ContentType application/json).token
const fs = await import("node:fs");
const path = await import("node:path");

const BASE = "http://127.0.0.1:8080";
const DEBUG = "http://127.0.0.1:9222";
const TOKEN = process.argv[2];
const USER = process.argv[3] || "admin";
const OUT_DIR = path.dirname(new URL(import.meta.url).pathname.replace(/^\//, ""));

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
  const out = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (out.exceptionDetails) {
    // 把出错的那几行原样打出来：只报 "Unexpected token ';'" 根本看不出是哪一句，
    // 而这些表达式都是多行模板字符串，**行号是对着展开后的文本数的**。
    const lines = String(expr).split("\n");
    const ln = out.exceptionDetails.lineNumber;
    throw new Error(JSON.stringify(out.exceptionDetails.exception?.description || out.exceptionDetails.text)
      + "\n出错行附近：" + lines.slice(Math.max(0, ln - 2), ln + 2).map((l, i) => `${Math.max(0, ln - 2) + i + 1}| ${l}`).join("\n"));
  }
  return out.result.value;
}

const results = [];
function step(label, ok, extra = "") {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${extra ? " | " + extra : ""}`);
}

// **真实鼠标事件，不是 el.click()。** Element Plus 的下拉挂在 teleport 出去的
// 弹层上，开合由真实的 mousedown/mouseup 驱动；`element.click()` 这种合成事件
// 不带坐标、也不走完整的指针序列，实测**点不开下拉**——于是「选了档案」这步
// 静默失败，后面 batchRegister 被「SNMP 档案必选」提前挡回来，
// 现象是「点了提交但什么都没发生」，很容易被误判成界面坏了。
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

// 台账表按表头认，不靠位置 —— 布局一改位置就变了，靠位置认的断言会变成测布局而不是测功能
const LOCATE_SW_TABLE = `
  const tables = [...document.querySelectorAll(".el-table")];
  return tables.find(t => {
    const hs = [...t.querySelectorAll("thead th")].map(x => x.innerText.trim());
    return hs.some(h => h.includes("厂商")) && hs.some(h => h.includes("IP")) && hs.some(h => h.includes("MAC 来源"));
  })`;

// **只数看得见的表。** 其余页面是 v-show 隐藏而不是 v-if 移除的，
// document.querySelectorAll(".el-table") 会把「凭证档案」「白名单」那些
// 一起数进来——早先就因为这个把「首屏只有一张表」判成了 FAIL。
//
// 用 getBoundingClientRect 而不是 offsetParent：对话框是 position: fixed，
// 它内部每个元素的 offsetParent 都是 null，拿 offsetParent 判可见性会全判成不可见。
const VISIBLE_TABLES = `
  [...document.querySelectorAll(".el-table")].filter(t => t.getBoundingClientRect().height > 0).length`;
// el-tabs 是懒激活的，两个页签的表单在切过去之后仍然留在 DOM 里。
// 按 label 数字段必须先圈定**当前可见的那个页签**，否则永远数出 8 个。
const ACTIVE_PANE = `
  (() => { const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    if (!d) return null;
    return [...d.querySelectorAll(".el-tab-pane")].find(p => p.getBoundingClientRect().height > 0) || null; })()`;

(async () => {
  const tab = await openTab();
  const send = await connect(tab.webSocketDebuggerUrl);
  await send("Page.enable");
  await send("Runtime.enable");
  // 固定一个桌面尺寸，别让断言跟着开发机的屏幕大小变
  await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });

  for (let i = 0; i < 40; i++) {
    if (await evaluate(send, `!!document.querySelector("#app[data-v-app]")`)) break;
    await sleep(250);
  }
  // **先设 sessionStorage 再 reload**：片段导航不重载文档，
  // 早先在这里翻过车（见 CHANGELOG 09:07:12 那条）。
  await evaluate(send, `sessionStorage.setItem("netpulse_token", ${JSON.stringify(TOKEN)});
                        sessionStorage.setItem("netpulse_user", ${JSON.stringify(USER)});`);
  await send("Page.reload", { ignoreCache: true });
  await sleep(3500);
  await evaluate(send, `location.hash = "#switches"`);
  await sleep(2500);

  // ---------- 1. 首屏只剩一张表 ----------
  const first = JSON.parse(await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_SW_TABLE} })();
    const card = [...document.querySelectorAll(".el-card")].find(c =>
      c.querySelector(".el-card__header")?.innerText.includes("已登记"));
    const headers = [...document.querySelectorAll(".el-card__header")].map(h => h.innerText.trim());
    return JSON.stringify({
      found: !!t,
      visibleTables: (() => (${VISIBLE_TABLES}))(),
      cardHeaders: headers,
      hasRegisterCard: headers.some(h => h === "登记交换机"),
      hasBatchCard: headers.some(h => h === "批量登记"),
      hasProbeResultCard: headers.some(h => h.includes("批量探测结果")),
      actions: [...document.querySelectorAll(".sw-actions button")].map(b => b.innerText.trim()),
      progress: !!document.querySelector(".sw-progress"),
      summary: !!document.querySelector(".sw-summary"),
      toolsSelects: card ? card.querySelectorAll(".table-tools .el-select").length : -1,
      toolsInputs: card ? [...card.querySelectorAll(".table-tools input")].map(i => i.placeholder || "") : [],
      // 对话框默认不在 DOM 里（Element Plus 懒挂载，关着就没有这些输入框）
      dialogInputs: [...document.querySelectorAll(".el-dialog input")].length,
      sysNamePlaceholder: document.querySelectorAll('input[placeholder*="sysName"]').length,
      rows: t ? t.querySelectorAll("tbody tr").length : -1,
    });
  })()`));

  step("找到交换机台账表", first.found, `可见表数 ${first.visibleTables}`);
  step("首屏只有台账这一张表", first.visibleTables === 1, `可见表数 ${first.visibleTables}`);
  step("「登记交换机」不再是卡片", first.hasRegisterCard === false, JSON.stringify(first.cardHeaders));
  step("「批量登记」不再是卡片", first.hasBatchCard === false);
  step("「批量探测结果」不再是独立卡片", first.hasProbeResultCard === false);
  step("动作条上有两个登记入口", first.actions.length === 2, JSON.stringify(first.actions));
  step("空闲时没有过程条", first.progress === false);
  step("空闲时没有结果摘要行", first.summary === false);
  step("筛选行仍留在台账卡片内（3 个下拉）", first.toolsSelects === 3, `${first.toolsSelects} 个`);
  step("搜索框仍在台账卡片内", first.toolsInputs.some((p) => p.includes("搜")), JSON.stringify(first.toolsInputs));
  step("登记表单不在 DOM 里（对话框懒挂载）", first.dialogInputs === 0 && first.sysNamePlaceholder === 0,
       `对话框输入框 ${first.dialogInputs} / sysName 占位 ${first.sysNamePlaceholder}`);

  // 首屏截图单独存一份：跑完那一张是对话框开着的样子，看不出默认版面
  {
    const shot0 = await send("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(path.join(OUT_DIR, "ui-layout-default.png"), Buffer.from(shot0.data, "base64"));
    console.log("截图已保存 ui-layout-default.png");
  }

  // ---------- 2. 台账撑满视口，整页不滚动 ----------
  const fill = JSON.parse(await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_SW_TABLE} })();
    const rect = t.getBoundingClientRect();
    // 表格上方每一段各占多少 —— 失败时靠它定位是哪一段在长，不靠猜。
    const seg = {};
    for (const sel of [".page-head", ".sw-actions", ".sw-ledger .el-card__header", ".sw-ledger .table-tools"]) {
      const n = document.querySelector(sel);
      seg[sel] = n ? Math.round(n.getBoundingClientRect().height) : -1;
    }
    seg[".el-main padding-top"] = Math.round(parseFloat(getComputedStyle(document.querySelector(".el-main")).paddingTop));
    return JSON.stringify({
      tableH: Math.round(rect.height),
      tableTop: Math.round(rect.top),
      innerH: window.innerHeight,
      scrollH: document.documentElement.scrollHeight,
      inlineHeight: t.style.height || "",
      seg,
    });
  })()`));
  console.log("  表格上方各段高度（px）：" + JSON.stringify(fill.seg));
  step("台账表占了视口一半以上", fill.tableH >= fill.innerH * 0.5, `${fill.tableH} / ${fill.innerH}`);
  step("台账上方没有大块表单（不足视口 40%）", fill.tableTop < fill.innerH * 0.4, `top=${fill.tableTop} / ${fill.innerH}`);
  // 真正的判据是「整页不滚动」：表格撑到哪儿是手段，页面不滚才是目的。
  // 只断言高度占比的话，把 40% 的头部再加高一点也能蒙混过关。
  step("整页不滚动（内部滚动）", fill.scrollH <= fill.innerH + 2, `scrollH=${fill.scrollH} innerH=${fill.innerH}`);
  step("表格高度是算出来的（不是写死的 calc）", fill.inlineHeight.endsWith("px"), fill.inlineHeight);

  // ---------- 3. 单台登记对话框 ----------
  await evaluate(send, `(() => {
    const b = [...document.querySelectorAll(".sw-actions button")].find(x => x.innerText.includes("登记交换机"));
    b.click(); return !!b;
  })()`);
  await sleep(1200);
  const single = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    if (!d) return JSON.stringify({ found: false });
    const pane = (${ACTIVE_PANE});
    const style = window.getComputedStyle(d.closest(".el-dialog__wrapper") || d);
    return JSON.stringify({
      found: true,
      visible: style.display !== "none" && !!d.offsetParent,
      tabs: [...d.querySelectorAll(".el-tabs__item")].map(x => x.innerText.trim()),
      labels: pane ? [...pane.querySelectorAll(".el-form-item__label")].map(x => x.innerText.trim()) : [],
      hasSnmpHint: d.innerText.includes("SNMP 档案必选"),
      hasProbeHint: d.innerText.includes("登记前会先探测一次"),
      placeholders: pane ? [...pane.querySelectorAll("input")].map(i => i.placeholder || "") : [],
    });
  })()`));
  step("点「＋ 登记交换机」打开对话框", single.found && single.visible === true);
  step("对话框有两个页签（单台 / 批量）", (single.tabs || []).length === 2, JSON.stringify(single.tabs));
  step("单台页签有 5 个字段", (single.labels || []).length === 5, JSON.stringify(single.labels));
  step("两条提示原样保留", single.hasSnmpHint === true && single.hasProbeHint === true);
  step("名称占位仍是「留空则用设备 sysName」", (single.placeholders || []).some((p) => p.includes("sysName")),
       JSON.stringify(single.placeholders));

  // ---------- 4. 批量登记页签与实时提示 ----------
  await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const t = [...d.querySelectorAll(".el-tabs__item")].find(x => x.innerText.trim() === "批量登记");
    t.click(); return !!t;
  })()`);
  await sleep(900);
  const batch = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const input = d.querySelector('input[placeholder*="10.1.1.1-10.1.1.60"]');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, "10.1.1.1-10.1.1.6");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    const pane = (${ACTIVE_PANE});
    return JSON.stringify({ labels: pane ? [...pane.querySelectorAll(".el-form-item__label")].map(x => x.innerText.trim()) : [] });
  })()`));
  await sleep(900);
  const batchAfter = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    return JSON.stringify({ text: d.innerText.replace(/\\s+/g, " ").slice(0, 400) });
  })()`));
  step("批量页签有 3 个字段", (batch.labels || []).length === 3, JSON.stringify(batch.labels));
  step("输入地址范围后立刻显示「将探测 6 个地址」", /将探测 6 个地址/.test(batchAfter.text || ""), batchAfter.text);

  // ---------- 5. 关闭对话框后回到台账 ----------
  await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const btn = [...d.querySelectorAll("button")].find(b => b.innerText.trim() === "取消");
    btn.click(); return !!btn;
  })()`);
  await sleep(1200);
  const closed = JSON.parse(await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_SW_TABLE} })();
    return JSON.stringify({
      tableVisible: !!t && !!t.offsetParent,
      rows: t ? t.querySelectorAll("tbody tr").length : -1,
      visibleDialogs: [...document.querySelectorAll(".el-dialog__wrapper")]
        .filter(w => w.style.display !== "none").length,
      tableH: t ? Math.round(t.getBoundingClientRect().height) : 0,
    });
  })()`));
  step("关掉对话框后台账完好", closed.tableVisible === true && closed.rows > 0, `${closed.rows} 行`);
  step("关闭后对话框不再占版面", closed.visibleDialogs === 0, `${closed.visibleDialogs} 个可见`);

  // ---------- 6. 窄屏退回整页滚动 ----------
  // **显式派发 resize**：Emulation.setDeviceMetricsOverride 不保证触发 window 的
  // resize 事件（实测就没触发），只改尺寸的话监听器不会跑，断言量到的是旧高度。
  // 这里补一刀，是为了让「监听器 → 重算 → 高度留空」这条链真的被验到。
  await send("Emulation.setDeviceMetricsOverride", { width: 900, height: 700, deviceScaleFactor: 1, mobile: false });
  await sleep(1000);
  await evaluate(send, `window.dispatchEvent(new Event("resize")); true`);
  await sleep(1500);
  const narrow = JSON.parse(await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_SW_TABLE} })();
    return JSON.stringify({
      innerW: window.innerWidth,
      inlineHeight: t ? (t.style.height || "") : "",
      scrollH: document.documentElement.scrollHeight,
      innerH: window.innerHeight,
      docWidth: document.documentElement.scrollWidth,
    });
  })()`));
  step("窄屏不再撑满（高度留空）", narrow.inlineHeight === "", JSON.stringify(narrow));
  step("窄屏允许整页滚动", narrow.scrollH > narrow.innerH, `${narrow.scrollH} / ${narrow.innerH}`);
  step("窄屏无横向溢出", narrow.docWidth <= narrow.innerW + 1, `${narrow.docWidth} / ${narrow.innerW}`);
  await send("Emulation.setDeviceMetricsOverride", { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });
  await sleep(1000);
  await evaluate(send, `window.dispatchEvent(new Event("resize")); true`);
  await sleep(1500);

  // ---------- 7~11. 过程状态：出现、跑完消失、结论留下一行 ----------
  // **假 fetch**：只拦 POST /api/v1/switches/batch，回一份捏造的结果。
  // 这是关键的安全阀 —— 真发出去就是真的逐台探测并写库，界面测试不该碰设备与账。
  //
  // **每段故意慢 700ms**：假响应要是瞬间返回，整个循环在断言跑到之前就结束了，
  // 于是「过程条出现」这条永远验不到——不是功能没做，是**快到没法观察**。
  //
  // 下面这段注入里**一个反引号都不能有**：整段是 Node 的模板字符串，
  // 注释里写 `code` 会当场把字符串截断，报出来的是
  // 「missing ) after argument list」，位置却指向下一段 evaluate —— 差了十万八千里。
  // 同理**别在这里写带反斜杠的正则**：反斜杠会被吃掉一层。
  await evaluate(send, `(() => {
    window.__npFakeBatchCalls = [];
    const real = window.fetch.bind(window);
    window.fetch = async (url, opts) => {
      const u = String(url);
      const method = (opts && opts.method || "GET").toUpperCase();
      if (method === "POST" && u.includes("/api/v1/switches/batch")) {
        window.__npFakeBatchCalls.push(JSON.parse(opts.body));
        await new Promise(r => setTimeout(r, 700));
        return new Response(JSON.stringify({ data: {
          total: 6, registered: 4, skipped: 1, failed: 1,
          results: [
            { ip_address: "10.1.1.1", registered: true, name: "三楼汇聚", model: "S5735S-L", is_huawei: true, mac_source: "snmp_l2mam" },
            { ip_address: "10.1.1.2", registered: true, name: "二楼汇聚", model: "S5735S-L", is_huawei: true, mac_source: "snmp" },
            { ip_address: "10.1.1.3", skipped: true, name: "既有设备", reason: "already_registered" },
            { ip_address: "10.1.1.4", registered: true, name: "四楼汇聚", model: "S5720", is_huawei: true, mac_source: "snmp_l2mam" },
            { ip_address: "10.1.1.5", registered: true, name: "五楼汇聚", model: "S5720", is_huawei: true, mac_source: "cli" },
            { ip_address: "10.1.1.6", registered: false, reason: "device_unreachable" },
          ],
        } }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      // 单台登记同样拦住：它会真的写台账，界面测试不该往库里塞设备。
      // 用 endsWith 而不是正则：正则要写反斜杠，在模板字符串里会被吃掉一层。
      if (method === "POST" && u.endsWith("/api/v1/switches")) {
        await new Promise(r => setTimeout(r, 200));
        return new Response(JSON.stringify({ data: {
          id: 999999, name: "探针假设备", name_from: "sysname", model: "S5735S-L",
          probed: true, mac_source: "snmp_l2mam", is_huawei: true,
        } }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return real(url, opts);
    };
    return true;
  })()`);

  // 打开批量登记页签，填一个会拆成两段的范围（10 个地址 → BATCH_CHUNK 个一段）
  await evaluate(send, `(() => {
    [...document.querySelectorAll(".sw-actions button")].find(x => x.innerText.trim() === "批量登记").click();
    return true;
  })()`);
  await sleep(1000);
  await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const input = d.querySelector('input[placeholder*="10.1.1.1-10.1.1.60"]');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, "10.1.1.1-10.1.1.12");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  })()`);
  await sleep(900);
  // el-select 的下拉是弹层渲染的，点第一个可见 option。
  // 选完必须回读标签：**选不上就会在 batchRegister 里被「SNMP 档案必选」挡回来**，
  // 而那个提前 return 既不发请求也不置 progress，现象是「提交了但什么都没发生」。
  const picked = await clickAt(send, `(() => { const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const pane = (${ACTIVE_PANE}); return pane ? pane.querySelector(".el-select") : null; })()`);
  await sleep(900);
  const chosen = await evaluate(send, `(() => {
    const opts = [...document.querySelectorAll(".el-select-dropdown__item")].filter(x => x.offsetParent);
    if (!opts.length) return JSON.stringify({ count: 0, label: "" });
    opts[0].click();
    return JSON.stringify({ count: opts.length, label: opts[0].innerText.trim() });
  })()`);
  await sleep(800);
  const selLabel = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const pane = (${ACTIVE_PANE});
    const items = [...pane.querySelectorAll(".el-select")].map(s => s.innerText.trim());
    return JSON.stringify(items);
  })()`));
  step("批量页签的 SNMP 档案能选上", picked === true && !/选择一个启用的/.test((selLabel || []).join("|")),
       `${JSON.stringify(chosen)} → ${JSON.stringify(selLabel)}`);
  const submitted = await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const btn = [...d.querySelectorAll("button")].find(b => b.innerText.trim() === "批量登记");
    if (!btn) return false;
    btn.click();
    return true;
  })()`);
  step("能提交批量登记", submitted === true);

  // 提交后立刻应当出现过程条、且对话框已经关掉
  await sleep(300);
  const during = JSON.parse(await evaluate(send, `(() => {
    const p = document.querySelector(".sw-progress");
    return JSON.stringify({
      progress: !!p,
      text: p ? p.innerText.replace(/\\s+/g, " ").slice(0, 200) : "",
      barWidth: p ? Math.round(p.querySelector(".el-progress-bar__inner")?.getBoundingClientRect().width || 0) : 0,
      barFull: p ? Math.round(p.querySelector(".el-progress")?.getBoundingClientRect().width || 0) : 0,
      dialogOpen: [...document.querySelectorAll(".el-dialog__wrapper")].some(w => w.style.display !== "none"),
      calls: (window.__npFakeBatchCalls || []).length,
    });
  })()`));
  step("提交后对话框自动关闭（让页面露出进度）", during.dialogOpen === false);
  step("运行中出现过程条", during.progress === true, `${during.text} 已发 ${during.calls} 段`);
  step("过程条带一条真在走的进度", during.barWidth > 0 && during.barWidth < during.barFull,
       `${during.barWidth} / ${during.barFull}`);

  // 等它跑完（每段 700ms，段数由地址数与 BATCH_CHUNK 决定）
  for (let i = 0; i < 40; i++) {
    if (await evaluate(send, `!document.querySelector(".sw-progress")`)) break;
    await sleep(300);
  }
  await sleep(800);
  const after = JSON.parse(await evaluate(send, `(() => {
    const s = document.querySelector(".sw-summary");
    const t = (() => { ${LOCATE_SW_TABLE} })();
    return JSON.stringify({
      progress: !!document.querySelector(".sw-progress"),
      summary: s ? s.innerText.replace(/\\s+/g, " ").slice(0, 300) : "",
      detailTables: document.querySelectorAll(".sw-summary-detail .el-table").length,
      tableCount: (() => (${VISIBLE_TABLES}))(),
      calls: (window.__npFakeBatchCalls || []).length,
      tableH: t ? Math.round(t.getBoundingClientRect().height) : 0,
      innerH: window.innerHeight,
      scrollH: document.documentElement.scrollHeight,
    });
  })()`));
  // 期望值按实际发出的段数算，不写死：**写死就会在分段参数一改时集体报错**，
  // 而真正该盯的是「摘要里的数字等于各段累加出来的数字」。
  const seg = after.calls;
  step("真的分了多段提交（12 个地址按 BATCH_CHUNK 拆开）", seg >= 2, `${seg} 段`);
  step("跑完之后过程条消失", after.progress === false);
  step("结论收成一行摘要", new RegExp(`登记 ${seg * 4}`).test(after.summary) && new RegExp(`未登记 ${seg}`).test(after.summary),
       after.summary);
  step("摘要出现后整页仍不滚动（摘要行被算进预留）", after.scrollH <= after.innerH + 2,
       `scrollH=${after.scrollH} innerH=${after.innerH} tableH=${after.tableH}`);
  step("明细默认不展开", after.detailTables === 0, `${after.detailTables} 张`);
  step("默认态仍然只有台账一张表", after.tableCount === 1, `${after.tableCount} 张`);

  // 展开明细：V7 §4.3.6 的三色与 §4.3.7 的逐台可见靠它
  await evaluate(send, `(() => {
    const b = [...document.querySelectorAll(".sw-summary-ops button")].find(x => x.innerText.includes("查看明细"));
    if (b) b.click();
    return !!b;
  })()`);
  await sleep(1000);
  const detail = JSON.parse(await evaluate(send, `(() => {
    const boxes = [...document.querySelectorAll(".sw-summary-detail")];
    const tags = [...document.querySelectorAll(".sw-summary-detail .el-tag")].map(t => t.innerText.trim());
    const t = (() => { ${LOCATE_SW_TABLE} })();
    return JSON.stringify({
      detailTables: boxes.length,
      detailRows: boxes.length ? boxes[0].querySelectorAll("tbody tr").length : 0,
      tags: [...new Set(tags)],
      threeColors: new Set(tags).size >= 3,
      tableCount: (() => (${VISIBLE_TABLES}))(),
      tableH: t ? Math.round(t.getBoundingClientRect().height) : 0,
      innerH: window.innerHeight,
    });
  })()`));
  step("点「查看明细」摊开批量登记结果", detail.detailTables === 1 && detail.detailRows === seg * 6,
       `${detail.detailTables} 张 / ${detail.detailRows} 行 / 期望 ${seg * 6} 行`);
  step("三类结果仍是三种标签（V7 §4.3.6）", detail.threeColors === true, JSON.stringify(detail.tags));
  step("明细展开时页面允许滚动", detail.tableH < detail.innerH, `${detail.tableH} / ${detail.innerH}`);

  // 清空
  await evaluate(send, `(() => {
    const b = [...document.querySelectorAll(".sw-summary-ops button")].find(x => x.innerText.trim() === "清空");
    if (b) b.click();
    return !!b;
  })()`);
  await sleep(900);
  const cleared = JSON.parse(await evaluate(send, `(() => {
    return JSON.stringify({
      summary: !!document.querySelector(".sw-summary"),
      detailTables: document.querySelectorAll(".sw-summary-detail").length,
      tableCount: (() => (${VISIBLE_TABLES}))(),
    });
  })()`));
  step("「清空」把摘要与明细一起收走", cleared.summary === false && cleared.detailTables === 0);
  step("清空后只剩台账一张表", cleared.tableCount === 1, `${cleared.tableCount} 张`);

  // ---------- 12. 单台登记：提交后对话框不关，只清可清的字段 ----------
  // 这是本次特意改的行为：机房是连着敲十几台的，每台重开一次对话框、
  // 每台重选一次档案纯属折磨。**档案选择不清是有意的**——
  // 换档案是有后果的动作，不该顺手带进下一台。
  await evaluate(send, `[...document.querySelectorAll(".sw-actions button")].find(x => x.innerText.includes("登记交换机")).click(); true`);
  await sleep(1200);
  await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    const ip = [...d.querySelectorAll("input")].find(i => i.placeholder === "");
    const name = [...d.querySelectorAll("input")].find(i => i.placeholder.includes("sysName"));
    setter.call(ip, "10.99.99.99"); ip.dispatchEvent(new Event("input", { bubbles: true }));
    setter.call(name, "三楼汇聚"); name.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  })()`);
  await clickAt(send, `(() => { const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const pane = (${ACTIVE_PANE}); return pane ? pane.querySelector(".el-select") : null; })()`);
  await sleep(900);
  await evaluate(send, `(() => {
    const opts = [...document.querySelectorAll(".el-select-dropdown__item")].filter(x => x.offsetParent);
    if (opts.length) opts[0].click();
    return !!opts.length;
  })()`);
  await sleep(700);
  await clickAt(send, `(() => { const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const pane = (${ACTIVE_PANE}); if (!pane) return null;
    return [...pane.querySelectorAll("button")].find(b => b.innerText.trim() === "登记") || null; })()`);
  await sleep(1500);
  const singleAfter = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("登记交换机"));
    const pane = (${ACTIVE_PANE});
    if (!d || !pane) return JSON.stringify({ open: false });
    const inputs = [...pane.querySelectorAll("input")];
    const ip = inputs.find(i => i.placeholder === "");
    const name = inputs.find(i => i.placeholder.includes("sysName"));
    const selText = [...pane.querySelectorAll(".el-select")].map(s => s.innerText.trim())[0] || "";
    return JSON.stringify({
      open: d.getBoundingClientRect().height > 0,
      ip: ip ? ip.value : "",
      name: name ? name.value : "",
      selText,
      notice: (document.querySelector(".page-error") || {}).innerText || "",
    });
  })()`));
  step("单台登记成功后对话框仍然开着", singleAfter.open === true);
  step("IP 与名称被清空（便于接着录下一台）", singleAfter.ip === "" && singleAfter.name === "",
       JSON.stringify({ ip: singleAfter.ip, name: singleAfter.name }));
  step("档案选择被保留（换档案是有后果的动作，不该顺手带进下一台）",
       !!singleAfter.selText && !/选择一个启用的/.test(singleAfter.selText), JSON.stringify(singleAfter.selText));
  step("登记结论回到顶部提示条", /探针假设备/.test(singleAfter.notice || ""), (singleAfter.notice || "").slice(0, 80));

  // 还原真 fetch，免得截图与后续步骤被假数据影响
  await evaluate(send, `(() => { if (window.__npRealFetch) window.fetch = window.__npRealFetch; return true; })()`);

  const shot = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(path.join(OUT_DIR, "ui-layout.png"), Buffer.from(shot.data, "base64"));
  console.log("截图已保存 ui-layout.png");

  console.log("-".repeat(60));
  console.log(`合计 ${results.length} 项，通过 ${results.filter(Boolean).length} 项`);
  process.exit(results.every(Boolean) ? 0 : 1);
})().catch((e) => {
  console.error("ERROR:", e.message);
  process.exit(2);
});
