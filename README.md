# mcode-opendesign

> 让 **OpenDesign** 用上 **MiniMax Code CLI（mcode）** 的官方认证额度，而不是裸 API Key。

## 为什么不要直接填 API Key

OpenDesign 本身支持填 MiniMax API Key。但那条路有两个硬伤：

|  | API Key 接入 | 本方案（走 mcode） |
|---|---|---|
| 鉴权方式 | 自己填 Key，单独计费 | `mcode login` 官方登录 |
| 每日签到积分 | **用不到** | **可用** |
| M Plan 5 小时限额跑满 | **直接返回 429** | 用签到积分**续杯**，照样能用 |

也就是说：API 接入在 5 小时窗口用满的那一刻就断了；走 mcode 接入则可以用每日签到拿到的免费积分继续跑。

![mcode 用量面板：5 小时限额已用 100%，周限额只用 25%，积分还有 4,688](docs/images/usage-quota-and-credits.png)

*`mcode` 的用量面板：5 小时限额已用 100%（2 小时 7 分后重置），但周限额只用了 25%，积分还有 4,688 ——
这份额度就是 API 接入拿不到、而走 mcode 能续上的部分。*

## 跑起来长什么样

装好之后，**mcode 会把 OpenDesign 识别成自己支持的 CLI**（`模型与提供商` → `你的 CLI`），MiniMax Code CLI 高亮可用：

![mcode 的模型与提供商设置页，OpenDesign 在「你的 CLI」列表中](docs/images/mcode-cli-provider-list.png)

OpenDesign 里选 `MiniMax Code CLI` 这个 agent，模型列表出的是 MiniMax 模型，任务正常跑：

![OpenDesign 中调用 MiniMax Code CLI](docs/images/opendesign-running-mcode.png)

*同一个 OpenDesign 会话里，agent 是 `MiniMax Code CLI`、模型是 `MiniMax-M3.1-Flash`，跑在 MiniMax Code 终端里。*

## 它是怎么做到的

OpenDesign 的 daemon 支持从本地 JSON 读自定义 agent 包装（**零改源码**）。本仓库提供一个 Skill，
把 mcode 注册进去：写入 `~/.open-design/agents.local.json` 的 profile、在 daemon 一定能搜到的目录放一个
转发脚本、实测 ACP 握手并把真实模型列表写进 profile。

```
mcode (官方登录)  ──ACP──▶  OpenDesign daemon  ──▶  UI 里可选的 "MiniMax Code CLI"
```

另外可选：把 agent 列表里那个兜底的首字母图标换成正式图标。

## 快速开始

```bash
cd skills/mcode-opendesign

# 1. 注册 agent（同时建 ~/.local/bin/mcode 转发脚本，并实测 ACP 握手）
python3 scripts/setup_mcode_agent.py

# 2. 换正式图标（同步可写副本 + 打补丁 + 设环境变量 + 装 LaunchAgent + 清缓存 + 重启）
python3 scripts/patch_agent_icon.py --restart

# 3. 验证（用 OpenDesign 自己发布的 daemon 代码）
node scripts/verify_with_shipped_code.mjs
node scripts/verify_with_shipped_code.mjs --attach   # 再跑一轮真实 prompt（会消耗 token）
```

验证完重启 OpenDesign（⌘Q 后重开），在 agent 选择器里选 "MiniMax Code CLI"。

## 安装 Skill

把 `skills/mcode-opendesign/` 整个目录复制到你的 skills 根目录：

```bash
cp -R skills/mcode-opendesign ~/.minimax/skills/
```

装好后 AI 助手会自动发现它。触发说法例如「让 OpenDesign 支持 mcode」「OpenDesign 里
mcode 的图标只有一个 M 字母」「OpenDesign 接 MiniMax API Key 报 429」。

## 目录结构

```
skills/mcode-opendesign/          ← Skill 本体，复制到 skills 根目录即可用
├── SKILL.md                      执行规约（触发条件 / 步骤 / 输出约束 / 排障）
├── scripts/
│   ├── setup_mcode_agent.py      注册 agent profile + 建 ~/.local/bin/mcode 转发脚本 + 实测 ACP 握手
│   ├── patch_agent_icon.py       换图标（可写副本 + OD_WEB_STANDALONE_ROOT）
│   └── verify_with_shipped_code.mjs  用 OpenDesign 自己发布的 daemon 代码做端到端验证
├── references/
│   ├── opendesign-internals.md   逆向出来的内部机制：profile 白名单、搜索目录、图标表、运行时覆盖点
│   └── troubleshooting.md        症状 → 原因 → 处理
└── assets/
    ├── mcode-brand.svg           MiniMax 品牌标（默认图标）
    └── mcode-mascot.png          MiniMax Code 客户端吉祥物（备选图标）

docs/
├── images/                       README 用到的截图
├── integration-guide.md          完整调研与踩坑长文（三套方案对比）
├── mcode-runtime-def.ts          源码级 runtime def（方案 B）
└── agents.local.json.example     profile 示例
```

## 三层做法

| 层 | 做法 | 风险 | 适用 |
|---|---|---|---|
| 1 | 本地 agent profile（零改源码） | 低 | 默认先用它验证可行性 |
| 2 | 改前端图标 | 低 | 用户嫌兜底首字母难看 |
| 3 | 源码级 runtime def，重新构建 OpenDesign | 中 | 要给上游提 PR / 长期维护 |

第 2 层的实现走的是「可写副本 + `OD_WEB_STANDALONE_ROOT`」：**不碰签名的 App bundle**，
因为 macOS 会拒绝对已签名 bundle 内部的写入（`EPERM`）。

## 几个反直觉的点

1. **profile 里的 `bin` 只能是裸命令名**。daemon 做 `path.join(dir, bin)`，写绝对路径必失败。
2. **Dock 启动的 OpenDesign PATH 极短**，`~/.minimax-code/bin` 不在 daemon 搜索目录里 →
   必须往 `~/.local/bin` 放转发脚本，且**不能用软链**（mcode wrapper 用 `dirname $0` 定位安装根）。
3. **模型 ID 是 `m:<providerId>:<modelId>:v:<variant>`**，`:u` 结尾不被接受。
4. **profile 里写 `icon` 会被静默丢弃**——daemon 的 `RuntimeAgentDef` 没有这个字段。
5. **图标映射硬编码在前端**，且只存在于一个客户端 chunk；服务端 bundle 没有副本。
6. **改完必须清 Chromium 缓存**：`/_next/static/chunks/*` 带 `immutable` 一年缓存。
7. **OpenDesign 升级后要重跑图标脚本**，副本是按版本固定的。

完整机制与证据见 [docs/integration-guide.md](docs/integration-guide.md)。

## 关于

- **这是什么**：一个可复用 Skill 的源码仓库。把 MiniMax Code CLI（mcode）接进 OpenDesign，
  让它走 mcode 的官方登录认证而不是裸 API Key，从而用得上每日签到积分、5 小时限额满后仍可续杯。
- **适配目标版本**：OpenDesign v0.27.2（macOS arm64）、MiniMax Code CLI 0.8.0。
  OpenDesign 升级后图标补丁需要重跑（脚本会自动检测版本）。
- **改动范围**：默认方案只写 `~/.open-design/`、`~/.local/bin/` 和 `~/.open-design/web-standalone/`，
  **不改** `/Applications/Open Design.app`（macOS 对已签名 bundle 有写保护，改了会破坏签名）。
- **许可证**：尚未声明。你若要正式分发，建议补一个 MIT / Apache-2.0 的 `LICENSE` 文件。
- **反馈**：发现机制有变（OpenDesign 升级后 chunk 结构、profile 字段白名单变化等），
  提 issue 或直接改 `skills/mcode-opendesign/references/` 里的对应条目。

## 资料来源

- OpenDesign 适配层契约：<https://github.com/nexu-io/open-design/blob/main/docs/agent-adapters.md>
- OpenDesign ACP runtime 规范：<https://github.com/nexu-io/open-design/blob/main/docs/new-agent-runtime-acp.md>
- MCode CLI ACP 集成：<https://agent.minimaxi.com/docs/cli/integrations.md>
