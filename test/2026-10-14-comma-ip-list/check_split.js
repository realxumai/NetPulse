// 回归：`splitRangeIntoBatches` 不得把用户写的点列表合成区间。
//
// 起因（2026-10-14，用户实测）：批量登记填 `10.51.6.62,192.127.8.2` 报
// 「这一段有 3058434501 个地址」。根因是前端把每一段无条件写成 `首-尾` 闭区间，
// 两个点于是变成 `10.51.6.62-192.127.8.2`，后端一算就是 30 亿个地址。
//
// 这个脚本**不连设备、不写库、不需要服务**：它从 app.js 里按名字取出三个纯函数
// （`splitRangeIntoBatches` / `ipToInt` / `intToIp`）在 Node 里跑断言。
// 为什么用「抽出来跑」而不是在浏览器里点：这段逻辑是纯计算，
// **测它不需要页面，更不需要真发一次批量登记去碰真设备**。
//
// 顺带把 `verify_against_iprange.py` 要用的输入也一并打印出来做交叉验证。
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// 2026-11-04：路径原写死 `D:/test/NetPulse`（Windows 时代），仓库迁到 Linux 后
// 这个脚本一跑就 ENOENT——**校验脚本自己坏了，而它报的错与它要守的规则无关**，
// 于是「批量登记不能把点列表合成区间」这条规则实际上已经没人守了。
// 改成按脚本位置反推仓库根（本文件是 ESM，没有 `__dirname`）。
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

const APP = path.join(ROOT, "frontend", "static", "app.js");
const src = fs.readFileSync(APP, "utf8");

// 按名字取函数源码。取不到就让脚本失败——**静默跳过等于没测**。
function takeFunction(name) {
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`app.js 里找不到 function ${name}`);
  let depth = 0;
  let seen = false;
  for (let i = src.indexOf("{", start); i < src.length; i++) {
    const ch = src[i];
    if (ch === "{") { depth++; seen = true; }
    else if (ch === "}") {
      depth--;
      if (seen && depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`function ${name} 的花括号没配平`);
}

const body = [
  takeFunction("ipToInt"),
  takeFunction("intToIp"),
  takeFunction("chunkToIpText"),
  takeFunction("splitRangeIntoBatches"),
].join("\n\n");

const splitRangeIntoBatches = new Function(
  "ipToInt", "intToIp", "chunkToIpText",
  body + "\nreturn splitRangeIntoBatches;"
)(new Function("return " + takeFunction("ipToInt"))(),
  new Function("return " + takeFunction("intToIp"))(),
  new Function("return " + takeFunction("chunkToIpText"))());

const BATCH_CHUNK = 3; // 与 app.js 的 BATCH_CHUNK 同值（45×4÷60）

// 每段在字符串层面能数出的地址数。**这一条比断言具体文本更根本**：
// 它直接盯住「不能比用户写的多」，而文本长相只是顺带。
function addressCount(text) {
  let n = 0;
  for (const seg of text.split(",")) {
    if (!seg) continue;
    if (seg.includes("-")) {
      const [a, b] = seg.split("-");
      n += Math.abs(toInt(b) - toInt(a)) + 1;
    } else {
      n += 1;
    }
  }
  return n;
}
function toInt(text) {
  return text.trim().split(".").reduce((acc, o) => acc * 256 + Number(o), 0);
}

const results = [];
function step(label, ok, extra = "") {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"} ${label}${extra ? " | " + extra : ""}`);
}

// ---- 1. 用户报的那一例：跨网段的两个点 ----
const crossSubnet = splitRangeIntoBatches("10.51.6.62,192.127.8.2", BATCH_CHUNK);
step("跨网段两个点：只发一段",
     Array.isArray(crossSubnet) && crossSubnet.length === 1, JSON.stringify(crossSubnet));
step("跨网段两个点：地址数仍是 2，不是 30 亿",
     Array.isArray(crossSubnet) && crossSubnet.reduce((s, t) => s + addressCount(t), 0) === 2,
     JSON.stringify(crossSubnet));
step("跨网段两个点：不会被合成闭区间",
     Array.isArray(crossSubnet) && !crossSubnet.some((t) => /^[^,]+-[^,]+$/.test(t)),
     JSON.stringify(crossSubnet));

// ---- 2. 同网段的两个点：**这条比报错更危险，因为原来不报错** ----
const sameSubnet = splitRangeIntoBatches("10.1.1.5,10.1.1.9", BATCH_CHUNK);
step("同网段两个点：地址数是 2 而不是 5",
     Array.isArray(sameSubnet) && sameSubnet.reduce((s, t) => s + addressCount(t), 0) === 2,
     JSON.stringify(sameSubnet));

// ---- 3. 邻近的点仍然压成闭区间（可读性不该丢） ----
const mixed = splitRangeIntoBatches("10.1.1.5,10.1.1.6,10.1.1.9", BATCH_CHUNK);
step("邻近点压成闭区间、不连续点单列",
     JSON.stringify(mixed) === JSON.stringify(["10.1.1.5-10.1.1.6,10.1.1.9"]), JSON.stringify(mixed));

// ---- 4. 区间与 CIDR 的原有行为不能退化 ----
const range = splitRangeIntoBatches("10.1.1.1-10.1.1.6", BATCH_CHUNK);
step("闭区间按时间预算切成多段",
     JSON.stringify(range) === JSON.stringify(["10.1.1.1-10.1.1.3", "10.1.1.4-10.1.1.6"]), JSON.stringify(range));
// /30 是 **4** 个地址，按每段 3 个就该切两段。
// 期望值一律**从地址数推导**，不写死段数——写死了在分段参数一改时就集体报错，
// 而真正该盯的是「每段不超过 BATCH_CHUNK、且合起来不多不少」。
const cidr = splitRangeIntoBatches("10.0.0.0/30", BATCH_CHUNK);
step("CIDR 切成两段且段长不超过 BATCH_CHUNK",
     Array.isArray(cidr) && cidr.length === Math.ceil(4 / BATCH_CHUNK)
     && cidr.every((t) => addressCount(t) <= BATCH_CHUNK),
     JSON.stringify(cidr));
step("CIDR 合起来正好 4 个地址", addressCount(cidr.join(",")) === 4, JSON.stringify(cidr));
const reverse = splitRangeIntoBatches("10.1.1.60-10.1.1.1", BATCH_CHUNK);
step("反写区间被纠正成升序（地址数不变）", addressCount(reverse.join(",")) === 60, JSON.stringify(reverse));
step("反写区间纠正后首段起于 10.1.1.1、末段止于 10.1.1.60",
     reverse[0].startsWith("10.1.1.1") && reverse[reverse.length - 1].endsWith("10.1.1.60"),
     `${reverse[0]} … ${reverse[reverse.length - 1]}`);

// ---- 5. 分隔符与混写 ----
const seps = splitRangeIntoBatches("10.1.1.5、10.1.1.9，10.1.1.20;10.1.1.21", BATCH_CHUNK);
step("顿号 / 中文逗号 / 分号都收",
     Array.isArray(seps) && seps.reduce((s, t) => s + addressCount(t), 0) === 4, JSON.stringify(seps));
const mixedWrite = splitRangeIntoBatches("10.1.1.0/29,10.1.1.20", BATCH_CHUNK);
step("CIDR 与单点混写不越界",
     Array.isArray(mixedWrite) && mixedWrite.reduce((s, t) => s + addressCount(t), 0) === 9, JSON.stringify(mixedWrite));

// ---- 6. 护栏与空输入 ----
step("展开上限护栏仍在（/8 太大直接放弃）", splitRangeIntoBatches("10.0.0.0/8", BATCH_CHUNK) === null);
step("空输入返回 null", splitRangeIntoBatches("", BATCH_CHUNK) === null);
step("全是非法片段返回 null", splitRangeIntoBatches("abc,def", BATCH_CHUNK) === null);

// ---- 7. 不变式：任何输入，提交出去的地址集合都不比用户写的多 ----
// 这条是本次缺陷的**一般形式**。上面的例子都是它的一次次具体表现。
const samples = [
  "10.51.6.62,192.127.8.2",
  "10.1.1.5,10.1.1.9",
  "10.1.1.5,10.1.1.6,10.1.1.9",
  "10.1.1.1-10.1.1.6",
  "10.0.0.0/30",
  "10.0.0.0/29,10.1.1.20",
  "10.1.1.1-10.1.1.60、10.1.1.0/24",
];
const overflow = [];
for (const text of samples) {
  const out = splitRangeIntoBatches(text, BATCH_CHUNK);
  if (!Array.isArray(out)) continue;
  const submitted = out.reduce((s, t) => s + addressCount(t), 0);
  const expected = countAsUserMeant(text);
  if (submitted !== expected) overflow.push(`${text}: 提交 ${submitted} / 用户写了 ${expected}`);
}
step("不变式：提交出去的地址数与用户写的一致（不多探）",
     overflow.length === 0, overflow.join("; "));

// 用户写法的计数口径：区间算区间、CIDR 算 CIDR、单点算 1，去重。
function countAsUserMeant(text) {
  const pts = [];
  for (const seg of text.split(/[,，、;；\s]+/).filter(Boolean)) {
    if (seg.includes("-")) {
      const [a, b] = seg.split("-").map((s) => s.trim());
      const lo = Math.min(toInt(a), toInt(b)), hi = Math.max(toInt(a), toInt(b));
      for (let v = lo; v <= hi; v++) pts.push(v);
    } else if (seg.includes("/")) {
      const [base, bits] = seg.split("/");
      const n = 2 ** (32 - Number(bits));
      for (let i = 0; i < n; i++) pts.push(toInt(base) + i);
    } else {
      pts.push(toInt(seg));
    }
  }
  return new Set(pts).size;
}

console.log("-".repeat(60));
console.log(`合计 ${results.length} 项，通过 ${results.filter(Boolean).length} 项`);

// 给 verify_against_iprange.py 用的机器可读输出
console.log("JSON " + JSON.stringify(Object.fromEntries(
  samples.map((t) => [t, splitRangeIntoBatches(t, BATCH_CHUNK)]))));
process.exit(results.every(Boolean) ? 0 : 1);
