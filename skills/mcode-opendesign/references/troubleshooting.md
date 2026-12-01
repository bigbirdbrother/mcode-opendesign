# 故障排查：症状 → 原因 → 处理

按症状查。每条都给出**判据**（怎么确认是这个原因）和**处理**。

## A. agent 根本不出现

### A1. daemon 找不到 mcode（最常见）

**症状**：选择器里没有 "MiniMax Code CLI"，或 OpenDesign 启动日志报 "not on PATH"。

**判据**：

```bash
node scripts/verify_with_shipped_code.mjs
# resolveAgentLaunch() → launchPath 为 NULL
```

或直接看 daemon 报错里的 `searchedDirs` 列表。

**原因与处理**：

- profile 里 `bin` 写成了绝对路径 → 改成裸命令名 `"mcode"`。
  daemon 做的是 `path.join(dir, bin)`，绝对路径会被拼成 `/usr/bin//Users/...`。
- mcode 装在 `~/.minimax-code/bin`，而该目录**不在** daemon 的搜索列表里；
  Dock 启动的 OpenDesign 又只有 launchd 默认 PATH → 在 `~/.local/bin` 放转发脚本。
- 转发脚本要用 `exec "<绝对路径>/mcode" "$@"`，**不能是软链**：
  mcode 的 wrapper 用 `dirname $0` 定位安装根，软链会报 `No such file or directory`。

### A2. 改了 profile 没重启

agent 列表是 daemon 启动时读的。⌘Q 退出桌面端再重开（关窗口不算）。

### A3. profile 格式不对

`~/.open-design/agents.local.json` 顶层是 `{"agents": [...]}`（或直接是数组）。
`id` 须匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$`；`baseAgent` 必须是 daemon 认识的 agent 名，
不认识会**整条跳过**且不报错。

被跳过的条目在 daemon 日志里有痕迹（`skipping local profile`）：

```bash
grep -riE 'skipping local profile|not on PATH' \
  "$HOME/Library/Application Support/Open Design/namespaces/release-stable/logs/daemon/" | tail -20
```

## B. 模型列表不对

### B1. 显示的还是 kimi 的模型

ACP 握手没成功（或模型项被清洗掉）。用 `mcode acp` 单独起一次看 stderr；确认 `mcode login` 完成
（已登录会回 `Already signed in with MiniMax.`）。

**精确定位**：看 daemon 报的 `modelsSource`——

```bash
curl -s http://127.0.0.1:50126/api/agents | python3 -c "
import sys,json
for a in json.load(sys.stdin)['agents']:
    if a.get('id')=='mcode':
        print(a.get('modelsSource'), [m['id'] for m in a.get('models',[])])
"
```

`fallback` 说明没走实时发现。回退链路是：
`profile.models` → `normalizeModelOptions`（**有效项 ≤ 1 时返回 null**）→ 落回 base agent 的模型列表
（我们的 baseAgent 是 kimi，所以看到的是 kimi 的 moonshot/kimi-k2 模型）。

### B2. `Model selection is not advertised.`

`session/set_config_option` 返回 `-32602`。原因是 profile 里的兜底模型 ID 格式错了：
必须是 `m:<providerId>:<modelId>:v:<variant>`，例如 `m:minimax:MiniMax-M3.1-Flash:v:`。
旧的 `:u` 结尾（`m:minimax:MiniMax-M3.1-Flash:u`）mcode 不认。

判据：`node scripts/verify_with_shipped_code.mjs` 的"对不上的兜底值"一栏。

### B3. 模型列表为空

`session/new` 返回里没有 model 类别的 configOption。可能是 mcode 版本变了，
用脚本跑一次 `detectAcpModels()` 看它 advertise 什么，再对齐 profile。

### B4. 切模型后 stdio MCP 工具消失

从 kimi 继承的 `acpStdioMcpRemovedInVersion: '0.37.0'` 触发了。
daemon 比较的是 ACP `agentInfo.version`（不是 `--version`）。mcode 版本号越过 0.37.0 后，
OpenDesign 会停止给它发 stdio MCP。只丢 live-artifacts 工具，不影响任务本身。
要彻底解决得走源码级 runtime def（自己写一份不带该字段的 def）。

## C. 图标问题

### C1. 只显示首字母 "M"

id 不在前端 `ICON_EXT` 映射表里，走兜底分支。

**判据**：

```bash
grep -c 'mcode:"svg"' "$APP/Contents/Resources/open-design-web-standalone/apps/web/.next/static/chunks/"*.js
```

**处理**：见 SKILL.md 阶段 5。注意 **daemon 侧没有 icon 入口**，profile 里写 `icon` 会被丢弃。

### C2. 打完补丁还是 M

**先分清是哪种 M**：

| 现象 | 是什么 | 处理 |
|---|---|---|
| 灰底、弱化色、等宽字体的纯文字 "M" | 真兜底渲染，CSS：`.agent-icon-fallback{background:var(--bg-subtle);color:var(--text-muted);font-family:var(--font-mono,monospace);font-weight:600;border-radius:var(--radius-sm)}` | 补丁没生效，走下面的排查 |
| 粉色的圆角笔画 M | **默认素材本身就是 MiniMax 官方 M 字形 logo** | 不是 bug；要"完全不像字母"就 `python3 scripts/patch_agent_icon.py --style mascot --restart` |

然后按顺序排查：

1. **Chromium 缓存**：chunk 带 `immutable, max-age=31536000`。删
   `~/Library/Application Support/Open Design/namespaces/release-stable/user-data/session/Cache`
   和 `.../session/Code Cache`，或用 `scripts/patch_agent_icon.py --restart`。
   判别技巧：先看**服务器返回的** chunk 里有没有 `mcode:"svg"`——
   有就说明服务端没问题，问题在客户端缓存或渲染；再确认渲染进程确实请求了
   `/agent-icons/mcode.svg`（Chromium 缓存目录里能搜到该 URL 的条目）。
2. **环境变量没生效**：`launchctl getenv OD_WEB_STANDALONE_ROOT` 要有值，
   且指向的目录存在；OpenDesign 必须是在设置变量**之后**启动的。
3. **web 进程还在用旧运行时**：看进程的 cwd
   （`lsof -p <pid> | grep cwd`），应是副本目录而不是 App bundle 里的目录。
4. **chunk 定位错了**：脚本会打印定位到的 chunk 名；表只有一个，若定位到别的文件说明上游结构变了。

### C3. 图标端点返回 HTML

```bash
curl -sI http://127.0.0.1:<web端口>/agent-icons/mcode.svg | grep -i content-type
```

`text/html` = 命中软 404（Next 的 `[[...slug]]` 兜底页），说明 `public/agent-icons/mcode.svg`
没被真实创建。`image/svg+xml` = 正常。

注意 daemon 端口（50126）返回 404 是正常的，它不是 web 服务。

### C4. 改了 bundle 直接 EPERM

macOS 保护已签名 App bundle，预期行为。改用副本模式：
`python3 scripts/patch_agent_icon.py`（默认就是 copy 模式）。

### C5. OpenDesign 升级后图标退回 / 界面变旧

副本按版本固定在 `~/.open-design/web-standalone/`。重跑脚本会自动检测版本变化并重建副本：

```bash
python3 scripts/patch_agent_icon.py --restart
```

## D. 装完脚本后环境层面的坑

### D1. `launchctl setenv` 不跨注销保留

脚本装了 LaunchAgent（`~/Library/LaunchAgents/com.open-design.mcode-icon.plist`）在开机时恢复。
若被手动删掉，重跑脚本即可。

### D2. mcode 升级后转发脚本指向旧路径

mcode 的安装路径带版本目录。重跑 `scripts/setup_mcode_agent.py` 会更新转发脚本。

### D3. `python3` 不存在

脚本只用标准库，但需要 Python 3。按 SKILL.md 的步骤手工做即可，步骤是写全的。

## E. 排查用的三条命令

```bash
# 1. daemon 自己的解析结果 + 模型发现 + 兜底交叉校验（最有用）
node scripts/verify_with_shipped_code.mjs

# 2. 完整跑一轮真实任务（会消耗 token，但能证明端到端可用）
node scripts/verify_with_shipped_code.mjs --attach

# 3. 当前 web 端口与图标端点
lsof -nP -iTCP -sTCP:LISTEN | grep Open
curl -sI http://127.0.0.1:<port>/agent-icons/mcode.svg | grep -i content-type
```
