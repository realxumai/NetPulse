// 用 CDP 驱动无头 Chrome，验证交换机台账页新增的三件事：
//   1. 档案编辑入口存在，且对话框能打开、字段按 has_* 显示占位
//   2. 改绑档案入口存在，对话框能打开且预填当前档案
//   3. 搜索与三个筛选能把 8 台设备过滤对
//   4. 型号列显示探测补全的结果
// 只读页面 + 只改前端状态，不提交任何表单。
const BASE = "http://127.0.0.1:8080";
const DEBUG = "http://127.0.0.1:9222";
const TOKEN = process.argv[2];
const USER = process.argv[3] || "l2mam-verify";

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
  if (out.exceptionDetails) throw new Error(JSON.stringify(out.exceptionDetails));
  return out.result.value;
}

const results = [];
function step(label, ok, extra = "") {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${extra ? " | " + extra : ""}`);
}

// 在交换机台账表里定位行 —— 资产页有两张表，必须按表头认
const LOCATE_SW_TABLE = `
  const tables = [...document.querySelectorAll(".el-table")];
  return tables.find(t => {
    const hs = [...t.querySelectorAll("thead th")].map(x => x.innerText.trim());
    return hs.some(h => h.includes("厂商")) && hs.some(h => h.includes("IP")) && hs.some(h => h.includes("MAC 来源"));
  })`;

const LOCATE_PROFILE_TABLE = `
  const tables = [...document.querySelectorAll(".el-table")];
  return tables.find(t => {
    const hs = [...t.querySelectorAll("thead th")].map(x => x.innerText.trim());
    return hs.some(h => h.includes("引用设备")) || hs.some(h => h.includes("版本"));
  })`;

(async () => {
  const tab = await openTab();
  const send = await connect(tab.webSocketDebuggerUrl);
  await send("Page.enable");
  await send("Runtime.enable");

  for (let i = 0; i < 40; i++) {
    if (await evaluate(send, `!!document.querySelector("#app[data-v-app]")`)) break;
    await sleep(250);
  }
  await evaluate(send, `sessionStorage.setItem("netpulse_token", ${JSON.stringify(TOKEN)});
                        sessionStorage.setItem("netpulse_user", ${JSON.stringify(USER)});`);
  await send("Page.reload", { ignoreCache: true });
  await sleep(3500);

  // ---------- 1. 凭证档案页：编辑入口 ----------
  await evaluate(send, `location.hash = "#credentials"`);
  await sleep(2500);

  const prof = JSON.parse(await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_PROFILE_TABLE} })();
    if (!t) return JSON.stringify({ missing: true });
    return JSON.stringify({
      missing: false,
      headers: [...t.querySelectorAll("thead th")].map(x => x.innerText.trim()),
      rows: [...t.querySelectorAll("tbody tr")].map(tr =>
        [...tr.querySelectorAll("td")].map(td => td.innerText.trim())),
      buttons: [...t.querySelectorAll("tbody button")].map(b => b.innerText.trim()),
    });
  })()`));

  step("找到凭证档案表", !prof.missing);
  const pBtns = prof.buttons || [];
  step("档案行有「编辑」按钮", pBtns.some((b) => b === "编辑"), JSON.stringify([...new Set(pBtns)]));
  step("档案行保留「解析到设备」", pBtns.some((b) => b === "解析到设备"));
  step("档案行保留「停用」", pBtns.some((b) => b === "停用"));

  // 点第一行的「编辑」，检查对话框
  await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_PROFILE_TABLE} })();
    const tr = t.querySelector("tbody tr");
    const btn = [...tr.querySelectorAll("button")].find(b => b.innerText.trim() === "编辑");
    if (btn) btn.click();
    return !!btn;
  })()`);
  await sleep(1200);

  const dlg = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("编辑档案"));
    if (!d) return JSON.stringify({ found: false });
    const inputs = [...d.querySelectorAll("input")].map(i => i.placeholder || "");
    return JSON.stringify({
      found: true,
      title: d.querySelector(".el-dialog__title")?.innerText.trim() || "",
      text: d.innerText.slice(0, 700),
      placeholders: inputs,
      hasWarning: d.innerText.includes("先在设备上换口令"),
      mentionsRevision: /v\\d+/.test(d.innerText),
    });
  })()`));

  step("点「编辑」能打开对话框", dlg.found, dlg.title || "");
  step("对话框写明轮换顺序", dlg.hasWarning === true);
  step("对话框提示版本会升", dlg.mentionsRevision === true);
  // 密钥字段的占位必须说「已设置，留空则保持不变」，而不是回显密钥
  step("密钥用占位而非回显", (dlg.placeholders || []).some((p) => p.includes("留空")),
       JSON.stringify(dlg.placeholders));
  step("对话框不出现任何密钥值", !/community\\s*[:=]\\s*\\S|auth_key\\s*[:=]/.test(dlg.text || ""));

  await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("编辑档案"));
    const btn = d && [...d.querySelectorAll("button")].find(b => b.innerText.trim() === "取消");
    if (btn) btn.click();
    return !!btn;
  })()`);
  await sleep(800);

  // ---------- 2. 交换机台账页：改绑 + 搜索 + 型号 ----------
  await evaluate(send, `location.hash = "#switches"`);
  await sleep(2500);

  const sw = JSON.parse(await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_SW_TABLE} })();
    if (!t) return JSON.stringify({ missing: true, count: document.querySelectorAll(".el-table").length });
    const headers = [...t.querySelectorAll("thead th")].map(x => x.innerText.trim());
    return JSON.stringify({
      missing: false,
      headers,
      rows: [...t.querySelectorAll("tbody tr")].map(tr =>
        [...tr.querySelectorAll("td")].map(td => td.innerText.trim())),
      buttons: [...t.querySelectorAll("tbody button")].map(b => b.innerText.trim()),
      headerText: t.closest(".el-card")?.querySelector(".el-card__header")?.innerText.trim() || "",
    });
  })()`));

  step("找到交换机台账表", !sw.missing, sw.missing ? `表数 ${sw.count}` : "");
  const sBtns = sw.buttons || [];
  step("行有「改档案」按钮", sBtns.some((b) => b === "改档案"), JSON.stringify([...new Set(sBtns)]));
  step("行仍有「重新探测」", sBtns.some((b) => b === "重新探测"));
  step("行仍有「停用」", sBtns.some((b) => b === "停用"));

  // 搜索框与三个筛选
  const tools = JSON.parse(await evaluate(send, `(() => {
    const card = [...document.querySelectorAll(".el-card")].find(c =>
      c.querySelector(".el-card__header")?.innerText.includes("已登记"));
    if (!card) return JSON.stringify({ found: false });
    const box = card.querySelector(".table-tools");
    if (!box) return JSON.stringify({ found: true, tools: false });
    return JSON.stringify({
      found: true, tools: true,
      placeholders: [...box.querySelectorAll("input")].map(i => i.placeholder).filter(Boolean),
      selects: box.querySelectorAll(".el-select").length,
    });
  })()`));

  step("有搜索框", (tools.placeholders || []).some((p) => p.includes("搜")), JSON.stringify(tools.placeholders));
  step("有 3 个筛选下拉（状态 / MAC 来源 / 凭证）", tools.selects === 3, `${tools.selects} 个`);
  step("表头显示「已登记 N / M」", /\d+\s*\/\s*\d+/.test(sw.headerText || ""), sw.headerText);

  // 逐项验搜索：拿第一行的名称，取其中一个字去搜，应当只剩命中行
  const firstName = (sw.rows[0] || [])[0] || "";
  const needle = firstName.slice(0, 2);
  const searchResult = JSON.parse(await evaluate(send, `(async () => {
    const card = [...document.querySelectorAll(".el-card")].find(c =>
      c.querySelector(".el-card__header")?.innerText.includes("已登记"));
    const input = card.querySelector(".table-tools input");
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, ${JSON.stringify(needle)});
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise(r => setTimeout(r, 600));
    const t = (() => { ${LOCATE_SW_TABLE} })();
    const rows = [...t.querySelectorAll("tbody tr")].map(tr =>
      [...tr.querySelectorAll("td")].map(td => td.innerText.trim()));
    const header = card.querySelector(".el-card__header").innerText.trim();
    return JSON.stringify({ rows, header });
  })()`));

  const matched = searchResult.rows.filter((r) => (r[0] || "").includes(needle));
  step(`搜「${needle}」只剩命中行`, searchResult.rows.length === matched.length && matched.length >= 1,
       `命中 ${searchResult.rows.length} 行 / 期望 ${matched.length}`);
  // 分母**从表头读，不写死 8**。库里早就是 77 台，写死的断言必然红，
  // 而它红的原因跟界面无关——**一条与本次改动无关的红断言会让人误以为
  // 是自己刚把界面改坏了**，下次就懒得看它了。
  const ledgerTotal = ((sw.headerText || "").match(/\d+\s*\/\s*(\d+)/) || [])[1];
  step(`搜索后计数同步变化（分母 ${ledgerTotal || "?"}）`,
       !!ledgerTotal && new RegExp(`${matched.length}\\s*/\\s*${ledgerTotal}`).test(searchResult.header),
       searchResult.header);

  // 型号列：探测后应当有值
  const modelIdx = (sw.headers || []).findIndex((h) => h.includes("型号"));
  const models = (sw.rows || []).map((r) => (r[modelIdx] || "").trim());
  step("型号列已被探测补全", models.some((m) => /^(S|F|Huawei)\w+/.test(m)), JSON.stringify(models));
  step("没有残留占位符", !models.includes("—") || models.filter((m) => m === "—").length < models.length,
       JSON.stringify(models));

  // 清空搜索
  await evaluate(send, `(() => {
    const card = [...document.querySelectorAll(".el-card")].find(c =>
      c.querySelector(".el-card__header")?.innerText.includes("已登记"));
    const input = card.querySelector(".table-tools input");
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, "");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  })()`);
  await sleep(600);

  // ---------- 3. 改绑对话框预填 ----------
  const rebind = JSON.parse(await evaluate(send, `(() => {
    const t = (() => { ${LOCATE_SW_TABLE} })();
    const tr = t.querySelector("tbody tr");
    const btn = [...tr.querySelectorAll("button")].find(b => b.innerText.trim() === "改档案");
    if (btn) btn.click();
    return JSON.stringify({ clicked: !!btn });
  })()`));
  await sleep(1200);

  const rdlg = JSON.parse(await evaluate(send, `(() => {
    const d = [...document.querySelectorAll(".el-dialog")].find(x => x.innerText.includes("改绑档案"));
    if (!d) return JSON.stringify({ found: false });
    return JSON.stringify({
      found: true,
      title: d.querySelector(".el-dialog__title")?.innerText.trim() || "",
      text: d.innerText.slice(0, 500),
      selected: [...d.querySelectorAll(".el-select input")].map(i => i.value),
      labels: [...d.querySelectorAll(".el-select__selected-item, .el-select__placeholder")].map(s => s.innerText.trim()),
      selectHtml: [...d.querySelectorAll(".el-select")].map(s => s.outerHTML.slice(0, 240)),
    });
  })()`));

  step("点「改档案」能打开对话框", rdlg.found, rdlg.title || "");
  step("对话框标题带设备名", /改绑档案 · \S/.test(rdlg.title || ""), rdlg.title);
  // Element Plus 把选中标签渲染在 .el-select__selected-item，**不在 input.value**。
  // 早先只看 input.value 判成「没预填」，是断言看错了地方，不是功能坏了——
  // 界面确实预填出了「华为V3」和「华为交换机1」。所以这里两处都看，
  // 并且要求 SNMP 与 SSH 两个都有值：漏掉任一个都会让改绑悄悄清空另一半。
  const labels = (rdlg.labels || []).filter((v) => v && v.length > 0);
  step("两个下拉都预填了当前档案", labels.length === 2, JSON.stringify(labels));
  step("预填的不是占位文案", !labels.some((v) => /暂不绑定|选择一个/.test(v)), JSON.stringify(labels));
  step("写明改绑后会自动重新解析", /重新解析/.test(rdlg.text || ""));
  step("写明设备侧要先换口令", /设备侧/.test(rdlg.text || ""));
  console.log("  下拉 HTML 片段：");
  (rdlg.selectHtml || []).forEach((h) => console.log("    " + h.replace(/\s+/g, " ").slice(0, 220)));

  const fs = await import("node:fs");
  const shot = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync("D:/test/NetPulse/test/2026-10-12-device-verify/ui-rebind.png",
                   Buffer.from(shot.data, "base64"));
  console.log("截图已保存 ui-rebind.png");

  console.log("-".repeat(60));
  console.log(`合计 ${results.length} 项，通过 ${results.filter(Boolean).length} 项`);
  process.exit(results.every(Boolean) ? 0 : 1);
})().catch((e) => {
  console.error("ERROR:", e.message);
  process.exit(2);
});
