# mcode-opendesign

让 **OpenDesign** 桌面端支持 **MiniMax Code CLI (mcode)**：把 mcode 注册成可选 agent、
让模型列表显示 MiniMax 模型，并可把兜底的首字母图标换成正式图标。

本仓库是一个可复用 Skill 的源码 —— 附带把 mcode 跑通所需的脚本与调研文档。

> 核验环境：OpenDesign v0.27.2 (macOS arm64)、MiniMax Code CLI 0.8.0。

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
├── integration-guide.md          完整调研与踩坑长文（三套方案对比）
├── mcode-runtime-def.ts          源码级 runtime def（方案 B）
└── agents.local.json.example     profile 示例
```

## 安装 Skill

把 `skills/mcode-opendesign/` 整个目录复制到你的 skills 根目录：

```bash
# macOS / Linux
cp -R skills/mcode-opendesign ~/.minimax/skills/
```

装好后 MiniMax Code 会自动发现它。触发说法例如「让 OpenDesign 支持 mcode」「OpenDesign 里
mcode 的图标只有一个 M 字母」。

## 快速开始

```bash
cd skills/mcode-opendesign

# 1. 注册 agent（同时会建 ~/.local/bin/mcode 转发脚本，并实测 ACP 握手）
python3 scripts/setup_mcode_agent.py

# 2. 换正式图标（同步可写副本 + 打补丁 + 设环境变量 + 装 LaunchAgent + 清缓存 + 重启）
python3 scripts/patch_agent_icon.py --restart

# 3. 验证（用 OpenDesign 自己发布的 daemon 代码）
node scripts/verify_with_shipped_code.mjs
node scripts/verify_with_shipped_code.mjs --attach   # 再跑一轮真实 prompt
```

验证完重启 OpenDesign（⌘Q 后重开），在 agent 选择器里选 "MiniMax Code CLI"。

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

## 资料来源

- OpenDesign 适配层契约：<https://github.com/nexu-io/open-design/blob/main/docs/agent-adapters.md>
- OpenDesign ACP runtime 规范：<https://github.com/nexu-io/open-design/blob/main/docs/new-agent-runtime-acp.md>
- MCode CLI ACP 集成：<https://agent.minimaxi.com/docs/cli/integrations.md>
