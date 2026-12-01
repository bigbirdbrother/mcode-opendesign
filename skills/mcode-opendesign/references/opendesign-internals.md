# OpenDesign 内部机制速查

逆向自 OpenDesign v0.27.2 桌面端（macOS）。版本升级后行号/文件名会变，但机制基本稳定。
所有路径都按 `APP=/Applications/Open Design.app` 记。

## 关键文件位置

| 用途 | 路径 |
|---|---|
| daemon 打包产物（chunk） | `APP/Contents/Resources/app/prebundled/daemon/chunks/*.mjs` |
| daemon 入口 | `APP/Contents/Resources/app/prebundled/daemon/daemon-sidecar.mjs` |
| web sidecar 入口 | `APP/Contents/Resources/app/prebundled/web-sidecar.mjs` |
| 桌面端启动器 | `APP/Contents/Resources/app/prebundled/packaged-main.mjs` |
| web 运行时（Next.js standalone） | `APP/Contents/Resources/open-design-web-standalone/apps/web` |
| web 图标资源 | `APP/Contents/Resources/open-design-web-standalone/apps/web/public/agent-icons/` |
| 打包配置 | `APP/Contents/Resources/open-design-config.json` |
| 本地 agent profile | `~/.open-design/agents.local.json`（或 `OD_AGENT_PROFILES_CONFIG`） |
| Electron 用户数据 | `~/Library/Application Support/Open Design/namespaces/release-stable/user-data/` |

daemon 里按导出符号反查文件（文件名随版本变，别写死）：

```bash
grep -rl 'resolveAgentLaunch' "$APP/Contents/Resources/app/prebundled/daemon/chunks"
grep -rl 'detectAcpModels'   "$APP/Contents/Resources/app/prebundled/daemon/chunks"
grep -rl 'attachAcpSession'   "$APP/Contents/Resources/app/prebundled/daemon/chunks"
grep -rl '"/api/agents"'      "$APP/Contents/Resources/app/prebundled/daemon/chunks"
```

## profile → agent def 的白名单

daemon 的 `createLocalAgentDef` 只透传这些字段，多写的会被静默丢弃：

`id`（须匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$`）、`name`、`baseAgent`（默认 `claude`，未知则跳过该条目）、
`bin`、`versionArgs`、`helpArgs`、`args`/`prefixArgs`、`env`、`models`/`fallbackModels`、`defaultModel`。

**没有 `icon` 字段** —— profile 里写图标无效。

## daemon 怎么找二进制

`resolvePathDirs()` = `process.env.PATH` + `wellKnownUserToolchainBins()`，
后者是一批用户级目录：`~/.local/bin`、`~/.npm-global/bin`、`~/.npm-packages/bin`、`~/.bun/bin`、
`~/.volta/bin`、`~/.kimi-code/bin`、`~/.opencode/bin`、`~/.grok/bin`、`~/.asdf/shims`、`~/.deno/bin`、
`~/.cargo/bin`、`~/.pyenv/shims`、`go/bin`、`~/.vite-plus/bin`、`~/Library/pnpm`、
`~/.nix-profile/bin`、`/opt/homebrew/bin`、`/usr/local/bin`，以及 nvm/fnm/mise 的 node 目录。

查找方式是 `path.join(dir, bin)` —— 所以 `bin` 必须是裸命令名。

**`~/.minimax-code/bin` 不在其中**；而 Dock/Finder 启动的进程继承 launchd 默认 PATH
（`/usr/bin:/bin:/usr/sbin:/sbin`），不含用户的 shell rc。
`AGENT_BIN_ENV_KEYS` 是硬编码 Map，没有 `mcode` 项 → 没有 `MCODE_BIN` 这类环境变量可用。

## ACP 侧

- 协议版本：`ACP_PROTOCOL_VERSION = 1`，`initialize` 用 `protocolVersion: 1`
- `initialize` 与 `session/new` 必须在**同一个子进程/连接**里（换进程会拿不到 sessionId）
- 模型切换：有 model configOption 时用 `session/set_config_option`（`{sessionId, configId, value}`），
  否则退回 `session/set_model`（mcode 对后者返回 `-32601` 不支持）
- 模型 ID 格式：`m:<providerId>:<modelId>:v:<variant>`（variant 可为空串）
- `acpBuildAcceptsStdioMcp(reportedVersion, removedInVersion)` 比较的是 **ACP initialize 返回的
  `agentInfo.version`**，不是二进制 `--version`；版本号解析不出来时返回 false（会 withheld stdio MCP）

## 图标机制

上游源码 `apps/web/src/components/AgentIcon.tsx`，三个常量：

```ts
const ICON_EXT: Record<string, "svg" | "png"> = { amr:"svg", claude:"svg", codex:"svg", gemini:"svg",
  opencode:"svg", "cursor-agent":"svg", copilot:"svg", qwen:"svg", qoder:"svg", deepseek:"svg",
  reasonix:"svg", mimo:"svg", hermes:"svg", "grok-build":"svg", kimi:"svg", pi:"svg", kiro:"svg",
  kilo:"svg", vibe:"svg", antigravity:"svg", aider:"png", "trae-cli":"png", devin:"png" };
const ICON_ASSET_ID: Record<string, string> = { "deepseek-harness": "deepseek" };
const MONO_ICONS = new Set(["cursor-agent","opencode","hermes","mimo","kilo","grok-build"]);
```

渲染：`ext = ICON_EXT[ICON_ASSET_ID[id] ?? id]`；命中且是 svg 且在 MONO_ICONS 里 → 用 CSS mask
（单色，跟随文字色）；命中 → `<img src="/agent-icons/{id}.{ext}">`；不命中 → 首字母兜底。

编译产物里这张表**只存在于一个客户端 chunk**，服务端 bundle 没有副本（图标是客户端数据驱动渲染的）：

```bash
grep -rl 'amr:"svg"' "$APP/Contents/Resources/open-design-web-standalone/apps/web/.next"
# → .next/static/chunks/<chunk>.js
```

改法：把 `amr:"svg"` 定位到 `{` 之后插入 `mcode:"svg",`，并放
`public/agent-icons/mcode.svg`（SVG 用 `viewBox="0 0 24 24"` 单色路径，和其它 agent 图标同规格）。

静态资源由 `public/` 直接伺服（Next 16 `useFileSystemPublicRoutes: true`），
所以**真实存在的 public 文件会盖过软 404 路由**——不用去删 `.next/server/app/agent-icons/` 下的产物。

## web 运行时的可覆盖点（免签名改前端的唯一入口）

`packaged-main.mjs`：

```js
resolvePackagedWebStandaloneRoot(webOutputMode, value) {
  const configured = resolveOptionalPath(value);
  if (configured != null) return configured;          // 配置优先
  if (webOutputMode !== "standalone") return null;
  return join(packagedResourcesPath(), "open-design-web-standalone");
}
// readPackagedConfig() 里：
allowWebOutputModeOverride
  ? process.env.OD_WEB_STANDALONE_ROOT ?? raw.webStandaloneRoot
  : raw.webStandaloneRoot;
```

→ `OD_WEB_STANDALONE_ROOT` 必须配合 `OD_PACKAGED_ALLOW_WEB_OUTPUT_MODE_OVERRIDE=1` 才会被读。

`web-sidecar.mjs`：

```js
resolveStandaloneServerEntry(webRoot, standaloneRoot) {
  // 依次尝试 <root>/apps/web/server.js、<root>/server.js
}
```

所以：复制 web 运行时 → 在副本上打补丁 → 用环境变量指过去。**不用碰签名的 App bundle。**

## 缓存

- `/_next/static/chunks/*` → `Cache-Control: public, max-age=31536000, immutable`
- `/agent-icons/*.svg` → `Cache-Control: public, max-age=0`
- Electron 的 Chromium 缓存在
  `~/Library/Application Support/Open Design/namespaces/release-stable/user-data/session/Cache`
  与 `.../session/Code Cache`

chunk 的 URL 不变 → 缓存命中 → 前端继续用旧 JS → 图标还是首字母。改完必须清缓存或重启 App。

## 验证方法论

**用 OpenDesign 自己发布的代码验证**，不要自造 mock：

```bash
# 解析二进制 + 模型发现 + 兜底 ID 交叉校验
node scripts/verify_with_shipped_code.mjs
# 再跑一次真实 prompt（走 daemon 的 attachAcpSession，含模型切换）
node scripts/verify_with_shipped_code.mjs --attach
```

脚本会 import daemon chunk 里的 `resolveAgentLaunch` / `detectAcpModels` / `attachAcpSession`，
并把 `process.env.PATH` 设成 launchd 默认 PATH 来复现 Dock 启动环境——
用当前 shell 的 PATH 测会得出"已经能解析"的错误结论。

## macOS 的 App bundle 写保护

对 `/Applications/*.app` 内部文件写入一律 `EPERM`（属主是你、权限 rw-rw-r-- 也没用），
macOS 保护已签名的 bundle 不让别的身份的进程改写。实测 `/Applications` 下抽查的签名 app 全部被保护。

绕过方式只有两条：
1. 在你自己的终端里跑，macOS 弹「xxx 想要更新 Open Design」授权框，点允许；
2. 不改 bundle —— 走上面的「可写副本 + 环境变量」。

另外注意：`codesign --verify` 报 "a sealed resource is missing or invalid" 未必是你改的——
OpenDesign 自己的 Next 运行时会把软 404 产物写进 bundle（`.next/server/app/<path>.*`），
那些文件不在资源封印里。

## 端口与进程

- daemon：监听 50126（`/api/agents` 在这里）
- web 运行时：`next-server (v16.2.6)`，每次启动随机端口（sidecar 传 `PORT=0`）
- 用 `lsof -nP -iTCP -sTCP:LISTEN | grep Open` 找当前端口
