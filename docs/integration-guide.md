# 把 MiniMax Code CLI 接入 OpenDesign

三套方案，按成本从低到高。**方案 A 零改源码，先用这个验证；确认可行后再决定要不要走方案 B。**

---

## 方案 A：本地 agent profile（零改源码）

OpenDesign 支持从本地 JSON 读取自定义 agent 包装，不用改 daemon 源码。

### 落地步骤

**方式一：一条命令（推荐）**

`setup_mcode_open_design.py` 会检查 mcode、确认 OpenDesign 能定位到它、把 profile 合并进 `~/.open-design/agents.local.json`（保留已有 agent，自动备份原文件），并实测 ACP 握手：

```bash
python3 setup_mcode_open_design.py
```

- 需要 Python 3（macOS/Linux 自带；Windows 装 Python 后用 `python setup_mcode_open_design.py`）
- 只想先验证不写文件：`python3 setup_mcode_open_design.py --dry-run`
- 自定义目录：`python3 setup_mcode_open_design.py --data-dir <dir>`
- 不想让它创建转发脚本：`--no-shim`

脚本最后会打印真实可用模型列表。如果握手失败，它会给出具体排查建议。

**方式二：手工放置**

1. 确认 `mcode` 在 PATH 上，且已登录：

   ```bash
   mcode --version
   mcode login          # 已登录会提示 "Already signed in with MiniMax."
   ```

2. **让 OpenDesign 能找到 `mcode`**（见下方「`bin` 必须是裸命令名」一节）。
   最省事的做法是让 `mcode` 出现在 OpenDesign 一定会搜索的目录里，例如
   `~/.local/bin`（该目录在 daemon 的内置搜索列表内）：

   ```bash
   mkdir -p ~/.local/bin
   cat > ~/.local/bin/mcode <<'EOF'
   #!/bin/sh
   exec "/Users/<你的用户名>/.minimax-code/bin/mcode" "$@"
   EOF
   chmod +x ~/.local/bin/mcode
   ```

   > 不要用软链（`ln -s`）：mcode 的 wrapper 用 `dirname $0` 定位自己的安装根，
   > 软链会让它去找错的位置并报 `No such file or directory`。
   > 要用软链的话，请指向 `.minimax-code/releases/<版本>/.mcode-launcher`，不要指向 `bin/mcode`。

3. 把 `agents.local.json` 放到 `~/.open-design/agents.local.json`：

   ```bash
   mkdir -p ~/.open-design
   cp agents.local.json ~/.open-design/agents.local.json
   ```

   也可以用环境变量指定其他路径：`export OD_AGENT_PROFILES_CONFIG=/path/to/agents.local.json`。
   若该文件已存在，直接覆盖会丢失已有的 agent 条目——请手动合并，或用方式一的脚本。

4. 重启 OpenDesign（桌面端与 daemon 都要重启），在 agent 选择器里就能看到 "MiniMax Code CLI"。

### `bin` 必须是裸命令名

daemon 解析 agent 二进制的方式是遍历搜索目录后 `path.join(dir, bin)`：

```js
for (const dir of resolvePathDirs()) {
  const full = path.join(dir, bin);   // 绝对路径会被拼成 /usr/bin//Users/...
}
```

所以 profile 里写 `"bin": "/Users/xxx/.minimax-code/bin/mcode"` **一定解析失败**，
必须写裸命令名 `"bin": "mcode"`，并保证 `mcode` 位于 daemon 的某个搜索目录中。

### OpenDesign 从 Dock 启动时 PATH 很短

GUI 启动的进程继承的是 launchd 的默认 PATH（`/usr/bin:/bin:/usr/sbin:/sbin`），
**不包含** `~/.zshrc` 里 `export PATH=...` 的内容。
daemon 会额外补上一批用户级工具链目录（`~/.local/bin`、`~/.npm-global/bin`、
`~/.bun/bin`、`~/.pyenv/shims` 等），但 `~/.minimax-code/bin` **不在其中**。

结论：只把 `~/.minimax-code/bin` 加进 shell 的 PATH 是不够的，必须额外让
`mcode` 出现在 daemon 的搜索目录里（`~/.local/bin` 最方便）。
`setup_mcode_open_design.py` 会自动检测并创建这个转发脚本。

### 这个 profile 为什么有效

它以 `kimi` 作为基座（baseAgent），继承 kimi 的 ACP 型 def：

| 继承项 | 值 | 作用 |
|---|---|---|
| `buildArgs` | `['acp']` | 最终命令行是 `mcode acp` |
| `streamFormat` | `acp-json-rpc` | 走已有的 ACP 传输，**不需要新引擎文件** |
| `fetchModels` | 探测 `mcode acp` | 通过 ACP 握手读取真实可用模型 |
| `mcpDiscovery` | `mature-acp` | ACP 握手发现 MCP 服务器 |
| `externalMcpInjection` | `acp-merge` | 合并 OpenDesign 自带的 MCP 服务器 |

profile 里只覆盖 `bin`（改成 `mcode`）、`name`、`versionArgs` 和 `models`（替换掉 kimi 的模型列表）。

### 模型 ID 的格式

mcode 的 ACP 模型值格式是：

```
m:<providerId>:<modelId>:v:<variant>
```

`variant` 可以是空串。MCode 0.8.0 实测返回的完整列表：

```
m:minimax:MiniMax-M3.1-Flash:v:
m:minimax:MiniMax-M3.1-Flash:v:thinking
m:minimax:MiniMax-M3:v:
m:minimax:MiniMax-M3:v:thinking
```

> 注意：不要写成 `m:minimax:MiniMax-M3.1-Flash:u`。这种值 mcode 不认，
> `session/set_config_option` 会返回 `-32602 "Model selection is not advertised."`。
> 正常情况下模型列表由 ACP 握手直接给出，`models` 只是兜底，但兜底值写错会在
> 握手失败时把用户带进一个选了必报错的坑。

### 已知脆弱点

从 `kimi` 继承的 `acpStdioMcpRemovedInVersion: '0.37.0'` 会被一并继承。
daemon 用它来决定是否给 ACP agent 传 stdio MCP 服务器，比较的是
**ACP initialize 返回里的 `agentInfo.version`**（不是二进制的 `--version`）。
mcode 0.8.0 上报的 `agentInfo.version` 是 `0.8.0` < `0.37.0`，因此 stdio MCP 照常发送，
当前没问题。

但这个阈值语义上属于 kimi：一旦 mcode 的版本号越过 `0.37.0`（mcode 现在才 0.8.0，
完全可能），OpenDesign 就会停止给它发 stdio MCP，只丢 live-artifacts 工具，不影响任务本身。
**这是方案 A 唯一需要盯住的点**，也是方案 B 更稳妥的原因。

---

## 方案 B：源码级 runtime def（推荐长期使用）

OpenDesign 的适配层是"数据规范"而非类：新增一个 CLI 只需要一个 def 文件 + registry 一行，引擎自动负责检测、启动、流解析。

### 落地步骤

1. 把 `mcode.ts` 放到 `apps/daemon/src/runtimes/defs/mcode.ts`。

2. 修改 `apps/daemon/src/runtimes/registry.ts`：

   ```diff
   + import { mcodeAgentDef } from './defs/mcode.js';

   export const SHIPPED_AGENT_DEFS: RuntimeAgentDef[] = [
     amrAgentDef,
     claudeAgentDef,
     codexAgentDef,
   +  mcodeAgentDef,
   ];
   ```

3. `pnpm install && pnpm build`，然后启动 OpenDesign。

### 与方案 A 的差别

`mcode.ts` 不声明 `acpStdioMcpRemovedInVersion`（MCode 始终支持 stdio MCP），模型列表同样走 ACP 握手，只保留兜底列表。除此以外行为一致。

---

## 方案 C：不改 OpenDesign，让 Claude Code / Codex / OpenCode 用 MiniMax 模型

这是你提到的第二条路。OpenDesign 已经原生支持 `claude`、`codex`、`opencode` 三个 CLI，不需要任何代码改动；只要把它们的模型指向 MiniMax 即可。

### Claude Code + M Plan 订阅 Key

官方文档（https://platform.minimaxi.com/docs/m-plan/claude-code.md）给出的配置：编辑 `~/.claude/settings.json`：

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.minimax.cn/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "<你的订阅 Key>",
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "524288",
    "CLAUDE_CODE_EFFORT_LEVEL": "max",
    "ANTHROPIC_MODEL": "MiniMax-M3.1-Flash[1m]",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "MiniMax-M3.1-Flash[1m]",
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "MiniMax-M3.1-Flash[1m]",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "MiniMax-M3.1-Flash[1m]"
  }
}
```

或者跑一键向导：`npx -y mmx-cli@latest agent setup`，在列表里选 Claude Code。

> 注意：配置前先 `unset ANTHROPIC_AUTH_TOKEN` 和 `unset ANTHROPIC_BASE_URL`，环境变量优先级高于配置文件，会覆盖 MiniMax 设置。

### OpenCode

OpenCode 支持自定义 provider，在其配置里添加 MiniMax（base URL `https://api.minimax.cn/v1`、模型名如 `minimax/MiniMax-M3`），然后 OpenDesign 的 `opencode` def 会通过 `opencode models --verbose` 自动列出该模型。

### 方案 C 与方案 A/B 的本质区别

- **方案 A/B**：OpenDesign 调用 **MCode 这个 agent**，走的是 MCode 自己的 agent 循环（Skills、工具、权限模式、Session 管理）。
- **方案 C**：OpenDesign 调用的是 **Claude Code / Codex / OpenCode 这些 agent**，MiniMax 只是它们背后的模型来源。

如果你要的是"MCode 的 agent 能力"，选 A 或 B；如果只是想让 OpenDesign 用 MiniMax 模型干活，方案 C 零改动。

---

## 自定义 agent 图标（可选）

### 症状与原因

`mcode` 这个 id 不在 OpenDesign 前端的图标映射表里，所以选择器里只显示一个兜底的首字母 **M**。

上游 `apps/web/src/components/AgentIcon.tsx` 把图标后缀硬编码成一张表：

```ts
const ICON_EXT: Record<string, "svg" | "png"> = {
  amr: "svg", claude: "svg", ..., kimi: "svg", pi: "svg", ...
};
```

渲染逻辑是「先查表，查不到就取 id 的首字母」：

```tsx
const assetId = ICON_ASSET_ID[id] ?? id;
const ext = ICON_EXT[assetId];
if (ext) return <img src={`/agent-icons/${assetId}.${ext}`} ... />;
return <span className="agent-icon-fallback">{id[0].toUpperCase()}</span>;
```

**在 `agents.local.json` 里写 `icon` 字段是没用的**：daemon 的 `RuntimeAgentDef` 根本没有 icon 字段，
`createLocalAgentDef` 只白名单传递 id/name/baseAgent/bin/versionArgs/helpArgs/args/env/models/defaultModel，
多写的字段会被直接丢弃。唯一入口就是改前端编译产物。

### 为什么没有直接改 /Applications/Open Design.app

两个原因，都实测过：

1. **macOS 保护已签名的 App bundle**。对 `/Applications/*.app` 内部文件的写入一律 `EPERM`
   （`Operation not permitted`），哪怕文件属主是你、权限是 `rw-rw-r--`。
   在你自己的终端里运行会弹出「xxx 想要更新 Open Design」的授权框，点允许即可。
2. 这个 bundle 还带着 Safari 下载留下的 `com.apple.quarantine` 属性，
   改写后会让 Gatekeeper 重新评估，风险不必要。

### 采用的做法：可写副本 + `OD_WEB_STANDALONE_ROOT`

OpenDesign 的 web 运行时（Next.js standalone）可以从任意目录启动：

- `packaged-main.mjs` 的 `resolvePackagedWebStandaloneRoot()` 优先采用配置里的 `webStandaloneRoot`；
- `web-sidecar.mjs` 的 `resolveStandaloneServerEntry()` 会去找 `<root>/apps/web/server.js`；
- `OD_WEB_STANDALONE_ROOT` 环境变量可以覆盖这个 root（需要同时设 `OD_PACKAGED_ALLOW_WEB_OUTPUT_MODE_OVERRIDE=1`）。

所以：**把 web 运行时复制一份到 `~/.open-design/web-standalone/`，在副本上打补丁，让 OpenDesign 用副本。**
官方的签名、quarantine、Gatekeeper、自动更新全都原样不动。

```bash
python3 patch_mcode_icon.py              # 同步副本 + 打补丁 + 设环境变量 + 装 LaunchAgent
python3 patch_mcode_icon.py --restart    # 顺便清缓存并重启 OpenDesign
python3 patch_mcode_icon.py --style mascot   # 换成 MiniMax Code 客户端的蓝色吉祥物
python3 patch_mcode_icon.py --restore    # 还原：删副本、清环境变量、卸 LaunchAgent
```

脚本做两处改动（都在副本里）：

| 文件 | 改动 |
|---|---|
| `apps/web/.next/static/chunks/<chunk>.js` | 在 ICON_EXT 里补 `mcode:"svg"` |
| `apps/web/public/agent-icons/mcode.svg` | 新增图标文件 |

chunk 的文件名是动态定位的（脚本会在 `.next/static/chunks/` 里找唯一含 `amr:"svg"` 的那个文件），
所以 OpenDesign 升级后换文件名也不会失效。

### 注意事项

- **必须清一次 Chromium 缓存**：`/_next/static/chunks/*` 带 `immutable, max-age=31536000`，
  不清缓存浏览器会继续用旧 JS，界面还是显示 M。脚本的 `--restart` 会自动清
  （`~/Library/Application Support/Open Design/namespaces/release-stable/user-data/session/Cache`）。
- **OpenDesign 升级后要重跑一次脚本**：副本是按版本固定的（`~/.open-design/web-standalone/.mcode-icon-meta.json`），
  脚本会比对版本，版本变了就重新同步副本并重新打补丁。不重跑的话会继续用旧版 web 界面。
- `launchctl setenv` 不会跨注销保留，所以脚本额外装了一个 LaunchAgent
  （`~/Library/LaunchAgents/com.open-design.mcode-icon.plist`）在开机时把环境变量设回来。
- 图标素材有两套：`assets/mcode-brand.svg`（MiniMax 品牌标，矢量，与其它 agent 图标同风格，默认）
  和 `assets/mcode-mascot.png`（MiniMax Code 客户端的蓝色吉祥物）。

### 验证

```bash
curl -sI http://127.0.0.1:<web端口>/agent-icons/mcode.svg | grep -i content-type
# 期望：Content-Type: image/svg+xml（不是 text/html 的软 404）
```

---

## 验证步骤

方案 A/B 生效后，按顺序确认：

1. **检测到 agent**：OpenDesign 的 agent 选择器里出现 "MiniMax Code CLI"。
2. **ACP 握手成功**：`mcode acp` 本身能正常启动并响应 `initialize`；这一步可以用 CLI 文档里的编辑器配置方式自测。
3. **模型列表正确**：模型选择器里出现 MiniMax 模型，而不是 kimi 的模型——这说明 ACP 握手成功、模型发现生效。
4. **真的在跑**：让 OpenDesign 生成一个项目，查看是否产生了文件改动。

如果第 3 步失败，通常是 ACP 握手问题；先确认 `mcode login` 已完成、`mcode acp` 能单独启动。

如果第 1 步就失败（agent 根本没出现），那不是握手问题，而是 daemon 找不到二进制：
看报错里的 `searchedDirs`，确认 `mcode` 是否在其中；`bin` 是不是写成了绝对路径。

---

## 资料来源

- OpenDesign 适配层契约：https://github.com/nexu-io/open-design/blob/main/docs/agent-adapters.md
- OpenDesign ACP runtime 规范：https://github.com/nexu-io/open-design/blob/main/docs/new-agent-runtime-acp.md
- MCode CLI ACP 集成：https://agent.minimaxi.com/docs/cli/integrations.md
- M Plan 对接 Claude Code：https://platform.minimaxi.com/docs/m-plan/claude-code.md

核验时间 2026-12-01。
