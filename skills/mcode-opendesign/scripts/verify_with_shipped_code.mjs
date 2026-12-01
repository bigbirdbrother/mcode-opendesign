// 用 OpenDesign 自己发布的 daemon 代码验证 mcode agent 接入是否真的可用。
//
// 为什么不用自造的 mock：mock 通过只说明"我的模拟器能跑"，不代表 OpenDesign 能跑。
// 这里直接 import daemon 打包产物里的 resolveAgentLaunch / detectAcpModels /
// attachAcpSession —— 也就是 daemon 真正用来解析二进制、发现模型、跑任务的那几个函数。
//
// 用法：
//   node scripts/verify_with_shipped_code.mjs            # 解析 + 模型发现 + 兜底 ID 交叉校验
//   node scripts/verify_with_shipped_code.mjs --attach   # 再跑一次真实 prompt（走 attachAcpSession）
//   node scripts/verify_with_shipped_code.mjs --app "/path/to/Open Design.app"
//   node scripts/verify_with_shipped_code.mjs --profile ~/.open-design/agents.local.json
//
// 退出码：0 = 通过；1 = 失败。输出里会明确区分「测到了」和「没测到」。

import { execFileSync } from "node:child_process";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const argv = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = argv.indexOf(name);
  return i >= 0 && argv[i + 1] ? argv[i + 1] : fallback;
};
const has = (name) => argv.includes(name);

const APP = opt("--app", "/Applications/Open Design.app");
const PROFILE = opt("--profile", join(homedir(), ".open-design", "agents.local.json"));
const AGENT_ID = opt("--agent", "mcode");
// OpenDesign 从 Dock 启动时继承的 launchd 默认 PATH：必须用它测，否则会高估可解析性
const GUI_PATH = "/usr/bin:/bin:/usr/sbin:/sbin";

process.env.PATH = GUI_PATH;

const fail = (msg) => {
  console.error(`\nFAILED: ${msg}`);
  process.exit(1);
};

// --------------------------------------------------------------------------
// 定位 daemon 打包 chunk（文件名随版本变，按导出符号反查）
// --------------------------------------------------------------------------
async function findChunk(symbol) {
  const dir = join(APP, "Contents/Resources/app/prebundled/daemon/chunks");
  let files;
  try {
    files = readdirSync(dir).filter((f) => f.endsWith(".mjs"));
  } catch {
    fail(`找不到 daemon chunk 目录：${dir}（--app 指对了吗？）`);
  }
  const candidates = files.filter((f) => readFileSync(join(dir, f), "utf8").includes(symbol));
  for (const f of candidates) {
    const full = join(dir, f);
    try {
      const mod = await import(pathToFileURL(full).href);
      if (typeof mod[symbol] === "function") return { fn: mod[symbol], file: full };
    } catch {
      /* 某些 chunk 有副作用，import 失败就跳过 */
    }
  }
  return null;
}

console.log("== OpenDesign × mcode 端到端验证（使用 daemon 自带代码）==");
console.log("app    :", APP);
console.log("profile:", PROFILE);
console.log("PATH   :", GUI_PATH, "(模拟 Dock 启动环境)");
console.log();

const [launcher, detector, attacher] = await Promise.all([
  findChunk("resolveAgentLaunch"),
  findChunk("detectAcpModels"),
  has("--attach") ? findChunk("attachAcpSession") : Promise.resolve(null),
]);
if (!launcher) fail("daemon chunk 里找不到 resolveAgentLaunch");
if (!detector) fail("daemon chunk 里找不到 detectAcpModels");
console.log("resolveAgentLaunch :", launcher.file.split("/").pop());
console.log("detectAcpModels    :", detector.file.split("/").pop());
if (has("--attach")) {
  if (!attacher) fail("daemon chunk 里找不到 attachAcpSession");
  console.log("attachAcpSession   :", attacher.file.split("/").pop());
}
console.log();

// --------------------------------------------------------------------------
// 1. 读 profile
// --------------------------------------------------------------------------
let profile;
try {
  profile = JSON.parse(readFileSync(PROFILE, "utf8"));
} catch (err) {
  fail(`读不到 profile ${PROFILE}：${err.message}`);
}
const agents = Array.isArray(profile) ? profile : profile.agents || [];
const entry = agents.find((a) => a && a.id === AGENT_ID);
if (!entry) fail(`profile 里没有 id=${AGENT_ID} 的 agent`);

console.log("=== 1. profile 条目 ===");
console.log(JSON.stringify(entry, null, 2));
if (typeof entry.bin === "string" && entry.bin.includes("/")) {
  fail('profile 的 bin 必须是裸命令名（daemon 会做 path.join(dir, bin)），当前是绝对路径');
}
console.log();

// 复刻 daemon 的 createLocalAgentDef：kimi 基座 + profile 覆盖字段
const kimiBase = {
  id: "kimi",
  name: "Kimi CLI",
  bin: "kimi",
  versionArgs: ["--version"],
  buildArgs: () => ["acp"],
  streamFormat: "acp-json-rpc",
  mcpDiscovery: "mature-acp",
  externalMcpInjection: "acp-merge",
  acpStdioMcpRemovedInVersion: "0.37.0",
};
const def = {
  ...kimiBase,
  id: entry.id,
  name: entry.name,
  bin: entry.bin,
  versionArgs: entry.versionArgs || ["--version"],
  fallbackModels: [
    { id: "default", label: "Default (CLI config)" },
    ...(entry.models || []).map((m) => ({ id: m, label: m })),
  ],
};

// --------------------------------------------------------------------------
// 2. daemon 能否解析二进制
// --------------------------------------------------------------------------
console.log("=== 2. resolveAgentLaunch()（daemon 自己的解析器）===");
const launch = launcher.fn(def, {});
console.log("  selectedPath:", launch.selectedPath ?? "NULL  <-- 解析失败");
console.log("  launchPath  :", launch.launchPath ?? "NULL  <-- 解析失败");
console.log("  launchKind  :", launch.launchKind);
if (!launch.launchPath) {
  fail("daemon 解析不到 mcode。检查 ~/.local/bin/mcode 转发脚本是否存在且可执行");
}
console.log();

// --------------------------------------------------------------------------
// 3. 模型发现
// --------------------------------------------------------------------------
console.log("=== 3. detectAcpModels()（daemon 自己的模型发现）===");
let models;
try {
  models = await detector.fn({
    bin: launch.launchPath,
    args: def.buildArgs(),
    env: { PATH: GUI_PATH },
    timeoutMs: 20000,
  });
} catch (err) {
  fail(`detectAcpModels 抛错：${err.message}`);
}
console.log(JSON.stringify(models, null, 2));
console.log();

const advertised = (models || []).filter((m) => m.id !== "default").map((m) => m.id);
const fallbacks = (entry.models || []).filter((m) => m !== "default");
const bogus = fallbacks.filter((id) => !advertised.includes(id));
console.log("  mcode advertise :", advertised.join(", ") || "(none)");
console.log("  profile 兜底列表 :", fallbacks.join(", ") || "(none)");
console.log("  对不上的兜底值   :", bogus.length ? bogus.join(", ") : "none  <-- OK");
if (bogus.length) {
  fail("profile 里有 mcode 不认识的模型 ID（切模型会报 Model selection is not advertised.）");
}
console.log();

// --------------------------------------------------------------------------
// 4.（可选）真实 prompt
// --------------------------------------------------------------------------
if (has("--attach")) {
  console.log("=== 4. attachAcpSession() 跑真实 prompt ===");
  const cwd = mkdtempSync(join(tmpdir(), "od-acp-"));
  const child = spawn(launch.launchPath, def.buildArgs(), {
    cwd,
    stdio: ["pipe", "pipe", "pipe"],
    env: { ...process.env },
  });
  child.stderr.setEncoding("utf8");
  let stderr = "";
  child.stderr.on("data", (c) => {
    stderr += c;
  });

  const events = [];
  let failure = null;
  const model = advertised[0];
  attacher.fn({
    child,
    prompt: "Reply with exactly: OD_ACP_OK",
    cwd,
    model,
    mcpServers: [],
    envFormat: "array",
    stdioMcpRemovedInVersion: def.acpStdioMcpRemovedInVersion,
    send: (channel, payload) => {
      events.push({ channel, payload });
      if (channel === "agent" && payload?.type === "text_delta") process.stdout.write(payload.delta ?? "");
      if (channel === "error") failure = payload;
      if (channel === "agent" && payload?.type === "status" && payload?.label === "model") {
        console.log("  [model status] ->", payload.model);
      }
    },
    onTerminal: (kind) => console.log("  [terminal]", kind),
  });

  const started = Date.now();
  await new Promise((resolve) => {
    const iv = setInterval(() => {
      if (Date.now() - started > 180000) {
        clearInterval(iv);
        resolve();
      }
    }, 250);
  });
  child.stdin.end();
  child.kill("SIGTERM");

  console.log("\n  events       :", events.length);
  console.log("  failure      :", failure ? JSON.stringify(failure) : "none");
  console.log("  stderr tail  :", stderr.slice(-300) || "(empty)");
  if (failure) fail("attachAcpSession 报错");
  if (!events.length) fail("没有收到任何事件");
  console.log("  PASS: OpenDesign 自己的 attachAcpSession 成功驱动 mcode 跑完一轮。");
  console.log();
}

// --------------------------------------------------------------------------
// 5. 图标端点（如果 OpenDesign 在跑）
// --------------------------------------------------------------------------
console.log("=== 5. 图标端点检查 ===");
let ports = [];
try {
  const out = execFileSync("lsof", ["-nP", "-iTCP", "-sTCP:LISTEN"], { encoding: "utf8" });
  for (const line of out.split("\n")) {
    if (!line.includes("Open")) continue;
    const m = line.match(/127\.0\.0\.1:(\d+)/);
    if (m) ports.push(Number(m[1]));
  }
} catch {
  /* lsof 不可用就跳过 */
}
ports = [...new Set(ports)];
if (!ports.length) {
  console.log("  OpenDesign 未在运行，跳过（启动后再跑一次可验证图标）");
} else {
  let checked = 0;
  for (const port of ports) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/agent-icons/${AGENT_ID}.svg`, {
        signal: AbortSignal.timeout(5000),
      });
      const ct = res.headers.get("content-type") || "";
      if (!ct.includes("text/html") && res.ok) {
        console.log(`  port ${port}: ${res.status} ${ct}  <-- 图标可用`);
        checked++;
      } else if (ct.includes("text/html")) {
        console.log(`  port ${port}: ${res.status} ${ct}  <-- 该端点没提供图标文件（daemon 端口属正常；web 端口说明补丁没生效）`);
      }
    } catch {
      /* 该端口不是 web 服务 */
    }
  }
  console.log(checked ? "  PASS: 图标端点返回真实 SVG。" : "  没有可用的图标端点（若未打图标补丁则属正常）。");
}

console.log("\n== 完成 ==");
console.log("未覆盖：UI 上的实际渲染效果需要用户在 agent 选择器里目视确认。");
