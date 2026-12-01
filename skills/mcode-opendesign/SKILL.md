---
name: mcode-opendesign
description: |
  让 OpenDesign 桌面端支持 MiniMax Code CLI (mcode)：把 mcode 注册成可选 agent、让模型列表显示 MiniMax 模型，并可把兜底的首字母图标换成正式图标。
  走 mcode 是走官方登录认证而非裸 API Key，因此能用上 MiniMax Code 的每日签到积分，M Plan 5 小时限额满后仍可续杯。
  Use this skill whenever the user wants OpenDesign to run mcode / MiniMax Code CLI, says
  "让 OpenDesign 支持 mcode"、"给 OpenDesign 接入 MiniMax Code"、"mcode 驱动 OpenDesign"、
  "OpenDesign 里加个 MiniMax agent"、"agent 图标只有一个 M 字母"、"OpenDesign 接 MiniMax API Key 报 429"、
  "M Plan 5 小时限额满了还能用吗"，或要排查 OpenDesign 里 mcode 为什么不出现、模型列表不对。
  Covers ~/.open-design/agents.local.json profiles, the ~/.local/bin/mcode shim, ACP model-ID
  format, and the icon patch via a patched web-runtime copy + OD_WEB_STANDALONE_ROOT.
  Do NOT use it to make Claude Code / Codex / OpenCode run MiniMax models instead (that is a
  different mechanism and needs no OpenDesign change), nor for general mcode CLI usage that has
  nothing to do with OpenDesign.
---

# OpenDesign × MiniMax Code CLI

OpenDesign 是 Electron 桌面端，daemon（Node）+ web 运行时（Next.js standalone）分离。
本文只讲「把 mcode 接进去」和「给这个 agent 换图标」两件事。

## Inputs to collect

问清或从环境里读出这几项，缺一项就按默认值走并在结论里说明：

- **OpenDesign 路径**：默认 `/Applications/Open Design.app`（Windows：`%LOCALAPPDATA%\Programs\Open Design`）
- **OpenDesign 版本**：`CFBundleShortVersionString`。决定 web 运行时结构，升级后补丁会失效
- **mcode 是否安装并登录**：`mcode --version` / `mcode login`（已登录会回 `Already signed in with MiniMax.`）
- **是否要换图标**：用户只说"接入"就不用做；提到"图标是个字母"才做
- **图标风格**：MiniMax 品牌标（矢量，和其它 agent 图标同风格，默认）还是 MiniMax Code 客户端吉祥物（PNG）

**用户描述的症状要先当场复核**：可能是上一步已经修好了、也可能症状其实是另一回事
（例如"图标是个 M 字母"可能是补丁没生效，也可能是默认素材本身就是 M 字形的官方 logo）。
先确认现象还在，再决定做什么——否则会在已经修好的东西上重复动手。

## Procedure

### 阶段 0：先定位请求落在哪一层

OpenDesign 支持 mcode 有三条路，成本与风险递增：

| 层 | 做法 | 适用 |
|---|---|---|
| 1 | 本地 agent profile，零改源码 | 默认。先用它验证可行性 |
| 2 | 改前端图标（与 1 正交，可单独做） | 用户嫌兜底首字母难看 |
| 3 | 源码级 runtime def，重新构建 OpenDesign | 要向上游提 PR / 长期维护 |

判断：用户说"让它出现在选择器里 / 能跑任务" → 1；说"图标是个 M" → 2；说"给上游提 PR" → 3。

**顺带把价值讲清楚**（用户常问"为什么不用直接填 API Key"）：填 API Key 走的是单独的 API 计费，
用不到 MiniMax Code 的每日签到积分，M Plan 的 5 小时窗口一满就直接返回 429；
走 mcode 是走 `mcode login` 的官方登录认证，5 小时限额满后可以用签到积分续杯。

### 阶段 1：注册 agent profile

profile 落在 `~/.open-design/agents.local.json`（可用 `OD_AGENT_PROFILES_CONFIG` 改路径）。

```bash
python3 scripts/setup_mcode_agent.py            # 路径相对本 skill 目录
python3 scripts/setup_mcode_agent.py --dry-run  # 只检查+握手，不写文件
```

脚本会：预检 mcode → 确保 daemon 能找到它 → 合并写入 profile（保留已有 agent，自动备份原文件）→ 实测 ACP 握手并把真实模型列表写进 profile。

手工写 profile 时，结构只有这些字段有效：

```json
{
  "agents": [
    {
      "id": "mcode",
      "name": "MiniMax Code CLI",
      "baseAgent": "kimi",
      "bin": "mcode",
      "versionArgs": ["--version"],
      "models": ["m:minimax:MiniMax-M3.1-Flash:v:"]
    }
  ]
}
```

**坑：`bin` 只能是裸命令名。** daemon 逐目录做 `path.join(dir, bin)` 查找，写绝对路径会被拼成
`/usr/bin//Users/xxx/...` 而解析失败。写 `"mcode"`。

**坑：profile 里的 `icon` 字段会被丢弃。** daemon 的 `RuntimeAgentDef` 没有 icon 字段，
`createLocalAgentDef` 只白名单传递 id/name/baseAgent/bin/versionArgs/helpArgs/args/env/models/defaultModel。
想换图标只能改前端（阶段 5）。

**`baseAgent` 选 `kimi`**：kimi 是 ACP 型 def，白拿 `buildArgs: ['acp']`、`streamFormat: acp-json-rpc`、
`fetchModels`（ACP 握手探模型）、`mcpDiscovery`、`externalMcpInjection`。换别的基座要自己补这些。

### 阶段 2：保证 daemon 真的找得到 mcode

**坑：从 Dock/Finder 启动 OpenDesign 时 PATH 极短**（launchd 默认 `/usr/bin:/bin:/usr/sbin:/sbin`），
不含用户 `~/.zshrc` 里 export 的内容，更不含 `~/.minimax-code/bin`。
daemon 会额外搜一批用户级工具链目录，其中包含 `~/.local/bin`，但**不含** `~/.minimax-code/bin`。

所以必须在 `~/.local/bin` 放一个转发脚本：

```sh
#!/bin/sh
exec "/绝对路径/mcode" "$@"
```

**坑：不能用软链。** mcode 的 wrapper 用 `dirname $0` 定位自己的安装根，软链会让它找错位置并报
`No such file or directory`。要软链就指向 `~/.minimax-code/releases/<版本>/.mcode-launcher`，别指向 `bin/mcode`。

脚本已自动做这件事。mcode 升级后路径会变，重跑脚本即可。

### 阶段 3：确认 ACP 握手与模型发现

握手失败时按阶段定位：`initialize` 失败 = mcode 没起来/没登录；`session/new` 失败 = 协议或 cwd 问题。

**坑：模型 ID 格式是 `m:<providerId>:<modelId>:v:<variant>`**（variant 可为空串）。
mcode 0.8.0 实测 advertise 的值：

```
m:minimax:MiniMax-M3.1-Flash:v:
m:minimax:MiniMax-M3.1-Flash:v:thinking
m:minimax:MiniMax-M3:v:
m:minimax:MiniMax-M3:v:thinking
```

写成 `m:minimax:MiniMax-M3.1-Flash:u`（旧 `:u`）不认，`session/set_config_option` 会回
`-32602 "Model selection is not advertised."`。正常情况下模型列表由 ACP 握手直接给出，
profile 里的 `models` 只是兜底——但兜底写错会在握手失败时把用户带进一个"选了必报错"的坑。

**坑：`acpStdioMcpRemovedInVersion: '0.37.0'` 是从 kimi 继承来的**，语义上属于 kimi。
daemon 比较的是 ACP initialize 返回里的 `agentInfo.version`（不是二进制 `--version`）。
mcode 0.8.0 < 0.37.0，所以 stdio MCP 照常发；一旦 mcode 版本号越过 0.37.0，OpenDesign 会停止给
它发 stdio MCP（只丢 live-artifacts 工具，不影响任务本身）。这是本方案唯一需要长期盯的点。

### 阶段 4：重启并确认

agent 列表是 daemon **启动时**读的文件 → 桌面端和 daemon 都要重启（⌘Q 后重开，不是关窗口）。

确认顺序：选择器里出现 "MiniMax Code CLI" → 模型列表是 MiniMax 模型而不是 kimi 的 → 真跑一个任务看有没有文件改动。

**验证要用 OpenDesign 自己发布的代码**（daemon 的 `resolveAgentLaunch` / `detectAcpModels`、
web 运行时里的同名 chunk），不要自造 mock——mock 通过不代表 OpenDesign 真的能跑。

```bash
node scripts/verify_with_shipped_code.mjs            # 解析 + 模型发现 + 兜底 ID 交叉校验 + 图标端点
node scripts/verify_with_shipped_code.mjs --attach   # 再跑一次真实 prompt（会消耗 token，按需选）
```

具体命令与内部机制见 `references/opendesign-internals.md`。

### 阶段 5（可选）：换正式图标

**坑：图标映射硬编码在前端，且只存在于一个客户端 chunk。** 上游 `apps/web/src/components/AgentIcon.tsx`：

```tsx
const ICON_EXT: Record<string, "svg" | "png"> = { amr: "svg", claude: "svg", ..., kimi: "svg", ... };
const ext = ICON_EXT[ICON_ASSET_ID[id] ?? id];
if (ext) return <img src={`/agent-icons/${id}.${ext}`} ... />;
return <span className="agent-icon-fallback">{id[0].toUpperCase()}</span>;   // 兜底 → "M"
```

`mcode` 不在表里 → 永远兜底。要改两处：chunk 里加 `mcode:"svg"`，以及 `public/agent-icons/mcode.svg` 放图标。

**坑：macOS 保护已签名的 App bundle**，对 `/Applications/*.app` 内部文件写入一律 `EPERM`
（属主是你、权限 rw-rw-r-- 也没用）。自己终端里跑会弹「xxx 想要更新 Open Design」授权框，点允许可绕过，
但这个 bundle 还带 Safari 下载的 quarantine 属性，改写会让 Gatekeeper 重新评估。

**采用的免签名做法：可写副本 + 环境变量。** OpenDesign 的 web 运行时可以从任意目录启动：
`resolvePackagedWebStandaloneRoot()` 优先用配置里的 `webStandaloneRoot`，
`web-sidecar.mjs` 的 `resolveStandaloneServerEntry()` 去找 `<root>/apps/web/server.js`，
`OD_WEB_STANDALONE_ROOT` 可覆盖（需同时设 `OD_PACKAGED_ALLOW_WEB_OUTPUT_MODE_OVERRIDE=1`）。

```bash
python3 scripts/patch_agent_icon.py              # 同步副本 + 打补丁 + 设环境变量 + 装 LaunchAgent
python3 scripts/patch_agent_icon.py --restart    # 顺便清缓存并重启 OpenDesign
python3 scripts/patch_agent_icon.py --style mascot
python3 scripts/patch_agent_icon.py --restore    # 还原：删副本、清环境变量、卸 LaunchAgent
```

**坑：chunk 的 URL 不变 → 缓存命中 → 前端继续用旧 JS → 图标还是首字母。** 缓存目录：
`~/Library/Application Support/Open Design/namespaces/release-stable/user-data/session/Cache`。
清缓存比排查缓存便宜（<1 秒），先清再判断。判别顺序：先看服务器返回的 chunk 里有没有
`mcode:"svg"`（有 → 服务端没问题，问题在客户端缓存或渲染），再看渲染进程有没有真的请求
`/agent-icons/mcode.svg`。Chromium 缓存条目是 brotli/gzip 压缩的，硬解不划算。

**图标看起来"还是像个 M 字母"？先分清是哪种 M：**

| 现象 | 是什么 | 处理 |
|---|---|---|
| 灰底、弱化色、等宽字体的纯文字 "M" | 真兜底渲染（CSS `.agent-icon-fallback`） | 补丁没生效，回到上面几条排查 |
| 粉色的圆角笔画 M | **默认素材本身**——MiniMax 官方品牌标就是 M 字形 | 不是 bug；要"完全不像字母"就 `--style mascot`（蓝色吉祥物） |

**坑：副本按 OpenDesign 版本固定**（`~/.open-design/web-standalone/.mcode-icon-meta.json`）。
OpenDesign 升级后要重跑脚本，否则继续用旧版 web 界面。

**坑：`launchctl setenv` 不跨注销保留** → 脚本额外装了 LaunchAgent
（`~/Library/LaunchAgents/com.open-design.mcode-icon.plist`）在开机时恢复环境变量。

## Output contract

产出与汇报应包含：

- `~/.open-design/agents.local.json` 里 mcode 条目的最终内容（含真实模型列表）
- `~/.local/bin/mcode` 转发脚本是否存在、指向哪个绝对路径
- ACP 握手结果：protocolVersion、agentInfo.version、真实模型列表
- 换图标时：副本路径、chunk 里是否已含 `mcode:"svg"`、`/agent-icons/mcode.svg` 的 HTTP 响应类型
  （必须是 `image/svg+xml`；`text/html` 说明命中了软 404）
- **明确写出未验证项**：例如"UI 上实际渲染效果需要用户在选择器里确认"

## Failure handling

- **mcode 找不到**：先 `mcode --version`；装了但不在 daemon 搜索目录 → 阶段 2 的 shim
- **agent 不出现**：daemon 报错里的 `searchedDirs` 是权威依据；`bin` 必须是裸命令名
- **模型列表是 kimi 的**：ACP 握手没成功，用 `mcode acp` 单独起一次看 stderr
- **切模型报 `Model selection is not advertised.`**：profile 里的兜底模型 ID 格式错了
- **改 bundle 报 EPERM**：预期行为，改用副本模式（`--mode copy`），别去申请 App 管理权限
- **图标还是 M**：多半是 Chromium 缓存没清，其次是 chunk 定位失败（脚本会打印定位到的 chunk 名）
- **改了没生效**：确认 `launchctl getenv OD_WEB_STANDALONE_ROOT` 有值且指向存在的目录，
  以及 OpenDesign 是在设置环境变量**之后**启动的

## Examples

Input: "让 OpenDesign 支持 mcode，我看到 agent 里只有一个 M 字母"
Output: 跑 `scripts/setup_mcode_agent.py` 注册 agent → 跑 `scripts/patch_agent_icon.py --restart`
换图标 → 汇报 profile 内容、握手结果、图标 HTTP 校验结果，并提示"UI 上确认一下"。

Input: "OpenDesign 里选 mcode 报错 Model selection is not advertised"
Output: 不重跑整个安装；读 `~/.open-design/agents.local.json` 的 models 字段，
把 `:u` 结尾的 ID 换成握手 advertise 的 `:v:` 值，重启 OpenDesign。

## Windows (win32) platform notes

- 脚本是 Python 3（仅标准库）。没装 Python 就按本 skill 的阶段手工做，步骤已写全。
- 转发的 `mcode` 脚本要改成 `.cmd` 或 `.bat`（内容 `exec` 换成 `@"<绝对路径>\mcode" %*`），
  放进 daemon 会搜的等价目录（如 `%USERPROFILE%\.local\bin`）。
- 图标补丁的环境变量用 `setx OD_WEB_STANDALONE_ROOT "<路径>"` + `setx OD_PACKAGED_ALLOW_WEB_OUTPUT_MODE_OVERRIDE 1`，
  替换掉 `launchctl setenv` 与 LaunchAgent 两步；OpenDesign 重启后生效。
