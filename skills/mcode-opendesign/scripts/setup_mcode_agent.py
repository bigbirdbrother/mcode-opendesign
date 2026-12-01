#!/usr/bin/env python3
"""
为 OpenDesign 接入 MiniMax Code CLI（mcode）。

做的事：
  1. 检查 mcode 是否已安装、是否可用；
  2. 确保 OpenDesign 能找到 mcode（GUI 启动的 PATH 很短，需要 shim）；
  3. 把 mcode agent profile 合并进 ~/.open-design/agents.local.json（保留已有条目）；
  4. 实测 ACP 握手：initialize + session/new，读取真实可用模型。

用法：
    python3 setup_mcode_open_design.py

可选参数：
    --dry-run          只做检查与握手测试，不写入文件
    --data-dir <dir>   指定 OpenDesign agent profile 目录（默认 ~/.open-design）
    --no-shim          不创建 ~/.local/bin/mcode 软链（默认会按需创建）
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import queue
import time

PROFILE_ID = "mcode"
PROFILE_NAME = "MiniMax Code CLI"

# MiniMax Code 的托管 provider id 与模型 id。
#   m:<providerId>:<modelId>:v:<variant>   带 variant（variant 可为空串）
# 真实列表以 ACP 握手结果为准，这里只是兜底。
FALLBACK_MODELS = [
    "m:minimax:MiniMax-M3.1-Flash:v:",
    "m:minimax:MiniMax-M3.1-Flash:v:thinking",
    "m:minimax:MiniMax-M3:v:",
    "m:minimax:MiniMax-M3:v:thinking",
]

# OpenDesign daemon 解析 agent 二进制时的搜索目录（见 daemon 的
# wellKnownUserToolchainBins）。GUI 启动时 PATH 极短，必须覆盖这些目录。
DAEMON_SEARCH_SUBDIRS = [
    ".local/bin",
    ".npm-global/bin",
    ".npm-packages/bin",
    ".bun/bin",
    ".volta/bin",
    ".kimi-code/bin",
    ".opencode/bin",
    ".grok/bin",
    ".asdf/shims",
    ".deno/bin",
    ".cargo/bin",
    ".pyenv/shims",
    "go/bin",
    ".vite-plus/bin",
    "Library/pnpm",
    ".nix-profile/bin",
]

INITIALIZE_REQUEST = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": 1,
        "clientCapabilities": {"terminal": False},
        "clientInfo": {"name": "open-design", "version": "runtime-adapter"},
    },
}


def log(msg):
    print(msg, flush=True)


# --------------------------------------------------------------------------
# 1. 找到 mcode
# --------------------------------------------------------------------------

def daemon_well_known_dirs():
    """
    daemon 一定会搜索的用户级工具链目录（daemon 的 wellKnownUserToolchainBins）。

    这里刻意 **不** 用当前 shell 的 PATH：OpenDesign 从 Dock/Finder 启动时，
    继承的是 launchd 的默认 PATH（/usr/bin:/bin:/usr/sbin:/sbin），
    并不包含用户 zshrc 里 export 的路径。用 shell 的 PATH 判断会得出
    “已经能解析”的错误结论。
    """
    home = os.path.expanduser("~")
    dirs = []
    for sub in DAEMON_SEARCH_SUBDIRS:
        dirs.append(os.path.join(home, sub))
    return dirs


def find_mcode():
    """在 PATH 里找 mcode；找不到再查常见安装位置。"""
    path = shutil.which("mcode")
    if path:
        return path
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, ".minimax-code", "bin", "mcode"),
        os.path.join(home, ".local", "bin", "mcode"),
        "/usr/local/bin/mcode",
        "/opt/homebrew/bin/mcode",
    ]
    for c in candidates:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def mcode_visible_to_daemon(mcode):
    """daemon 能否在它的 well-known 目录里找到可执行的 `mcode`。"""
    name = os.path.basename(mcode)
    for d in daemon_well_known_dirs():
        candidate = os.path.join(d, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def shim_body(mcode):
    """
    生成转发脚本内容。

    daemon 用 `path.join(dir, bin)` 逐个目录查找，所以 profile 里写绝对路径
    会被拼成 `/usr/bin/绝对路径` —— 无效。profile 里只能写裸命令名 `mcode`。
    因此需要在 daemon 一定会搜索的目录（~/.local/bin）放一个转发脚本。

    这里不能用软链：mcode 的 wrapper 用 `dirname $0` 定位自己的安装根，
    软链会让它去找错的位置并报 `No such file or directory`。
    """
    return (
        "#!/bin/sh\n"
        "# 由 setup_mcode_open_design.py 生成：让 OpenDesign（从 Dock 启动时\n"
        "# PATH 很短）也能找到 MiniMax Code CLI。\n"
        'exec "%s" "$@"\n' % mcode
    )


def run_version(mcode):
    try:
        out = subprocess.run(
            [mcode, "--version"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return (out.stdout or out.stderr).strip()
    except Exception as exc:  # noqa: BLE001
        return "(无法执行 --version: %s)" % exc


# --------------------------------------------------------------------------
# 2. ACP 握手（单进程：initialize 与 session/new 必须在同一个连接里）
# --------------------------------------------------------------------------

class AcpClient:
    """mcode acp 的最小 ACP 客户端。整个握手复用同一个子进程。"""

    def __init__(self, mcode):
        self.proc = subprocess.Popen(
            [mcode, "acp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.q = queue.Queue()
        self.errbuf = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if line:
                    self.q.put(line)
        except Exception:  # noqa: BLE001
            pass
        self.q.put(None)

    def _read_stderr(self):
        try:
            for line in self.proc.stderr:
                self.errbuf.append(line)
        except Exception:  # noqa: BLE001
            pass

    def request(self, req_id, method, params, timeout=45.0):
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
            ensure_ascii=False,
        )
        self.proc.stdin.write(payload + "\n")
        self.proc.stdin.flush()

        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                line = self.q.get(timeout=1.0)
            except queue.Empty:
                continue
            if line is None:
                return None, {"message": "mcode acp 进程提前退出"}
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == req_id:
                return msg.get("result"), msg.get("error")
        return None, {"message": "等待 %s 响应超时" % method}

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.proc.terminate()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def stderr_tail(self):
        return "".join(self.errbuf)[-1500:].strip()


def models_from_session_result(result):
    """从 session/new 的返回里抽取模型 id（与 daemon 的 findModelConfigOption 一致）。"""
    models = []
    seen = set()
    for opt in result.get("configOptions") or []:
        if not isinstance(opt, dict):
            continue
        category = (opt.get("category") or "").strip().lower()
        config_id = (opt.get("id") or "").strip().lower()
        if category != "model" and config_id != "model":
            continue
        for option in opt.get("options") or []:
            value = (option or {}).get("value")
            if value and value not in seen:
                seen.add(value)
                models.append(value)
    if models:
        return models

    # 兼容只回 result.models 的 ACP 实现
    raw = result.get("models")
    if isinstance(raw, dict):
        for m in raw.get("availableModels") or []:
            mid = (m or {}).get("modelId")
            if mid and mid not in seen:
                seen.add(mid)
                models.append(mid)
    return models


def check_acp(mcode):
    """实测 ACP 握手，返回 (ok, info)。"""
    log("\n[3/4] 实测 ACP 握手（mcode acp）…")
    client = AcpClient(mcode)
    try:
        result, error = client.request(1, "initialize", INITIALIZE_REQUEST["params"])
        if error or not result:
            return False, {
                "stage": "initialize",
                "error": (error or {}).get("message", "未知错误"),
                "stderr": client.stderr_tail(),
            }
        log("      ✓ initialize 成功，protocolVersion=%s" % result.get("protocolVersion"))
        agent_info = result.get("agentInfo") or {}
        log("      ✓ agentInfo=%s" % json.dumps(agent_info, ensure_ascii=False))

        cwd = tempfile.mkdtemp(prefix="mcode-acp-check-")
        result, error = client.request(
            2, "session/new", {"cwd": cwd, "mcpServers": []}
        )
        if error or not result:
            return False, {
                "stage": "session/new",
                "error": (error or {}).get("message", "未知错误"),
                "stderr": client.stderr_tail(),
            }
        log("      ✓ session/new 成功，sessionId=%s" % result.get("sessionId"))

        models = models_from_session_result(result)
        return True, {
            "protocolVersion": result.get("protocolVersion"),
            "agentInfo": agent_info,
            "models": models,
            "capabilities": result.get("agentCapabilities"),
        }
    finally:
        client.close()


# --------------------------------------------------------------------------
# 3. 合并 profile
# --------------------------------------------------------------------------

def merge_profile(profile_path, models):
    """把 mcode profile 合并进 agents.local.json，保留其他 agent。"""
    existing = {"agents": []}
    if os.path.exists(profile_path):
        try:
            with open(profile_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, list):
                existing = {"agents": loaded}
            elif isinstance(loaded, dict) and isinstance(loaded.get("agents"), list):
                existing = loaded
        except Exception as exc:  # noqa: BLE001
            print(
                "      ! 现有文件解析失败 (%s)，将备份原文件后写入新配置" % exc,
                flush=True,
            )

    profile = {
        "id": PROFILE_ID,
        "name": PROFILE_NAME,
        "baseAgent": "kimi",
        "bin": "mcode",
        "versionArgs": ["--version"],
        "models": models or FALLBACK_MODELS,
    }

    agents = existing.get("agents") or []
    replaced = False
    for idx, agent in enumerate(agents):
        if isinstance(agent, dict) and agent.get("id") == PROFILE_ID:
            agents[idx] = profile
            replaced = True
            break
    if not replaced:
        agents.append(profile)
    existing["agents"] = agents

    return existing


# --------------------------------------------------------------------------

def main():
    dry_run = "--dry-run" in sys.argv
    no_shim = "--no-shim" in sys.argv
    data_dir = os.path.expanduser("~/.open-design")
    if "--data-dir" in sys.argv:
        idx = sys.argv.index("--data-dir")
        if idx + 1 < len(sys.argv):
            data_dir = os.path.expanduser(sys.argv[idx + 1])

    log("== OpenDesign × MiniMax Code CLI 接入 ==")

    # 1. 预检
    log("\n[1/4] 检查 mcode…")
    mcode = find_mcode()
    if not mcode:
        log("      ✗ 未找到 mcode。请先安装：")
        log("        curl -fsSL https://filecdn.minimax.chat/public/install.sh | bash")
        return 1
    log("      ✓ %s" % mcode)
    log("      ✓ 版本 %s" % run_version(mcode))

    # 2. 让 daemon 能找到 mcode
    log("\n[2/4] 检查 OpenDesign 能否定位 mcode…")
    created_shim = None
    if no_shim:
        found = mcode_visible_to_daemon(mcode)
        if found:
            log("      ✓ daemon 可直接解析：%s" % found)
        else:
            log("      ! daemon 解析不到 mcode（--no-shim 已指定，不会创建转发脚本）")
    else:
        found = mcode_visible_to_daemon(mcode)
        if found:
            log("      ✓ daemon 可直接解析：%s" % found)
        else:
            shim_path = os.path.join(
                os.path.expanduser("~"), ".local", "bin", "mcode"
            )
            log("      ! mcode 不在 OpenDesign 的搜索目录中")
            log("        （从 Dock 启动时 PATH 只有 /usr/bin:/bin 等）")
            log("      → 将创建转发脚本：%s" % shim_path)
            if dry_run:
                log("        (dry-run，不实际写入)")
            else:
                os.makedirs(os.path.dirname(shim_path), exist_ok=True)
                with open(shim_path, "w", encoding="utf-8") as fh:
                    fh.write(shim_body(mcode))
                os.chmod(shim_path, 0o755)
                created_shim = shim_path
                log("        ✓ 已创建")

    # 3. ACP 握手
    ok, info = check_acp(mcode)

    # 4. 写配置
    log("\n[4/4] 写入 agent profile：%s" %
        os.path.join(data_dir, "agents.local.json"))
    models = info.get("models") or [] if ok else []
    profile_path = os.path.join(data_dir, "agents.local.json")
    if dry_run:
        log("      (dry-run，跳过写入)")
    else:
        os.makedirs(data_dir, exist_ok=True)
        if os.path.exists(profile_path):
            stamp = time.strftime("%Y%m%d-%H%M%S")
            backup = "%s.bak-%s" % (profile_path, stamp)
            shutil.copy2(profile_path, backup)
            log("      ✓ 已备份原文件 %s" % backup)
        merged = merge_profile(profile_path, models)
        tmp = profile_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(merged, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, profile_path)
        log("      ✓ 已写入，共 %d 个 agent" % len(merged["agents"]))

    # 5. 结论
    log("\n== 结果 ==")
    if ok:
        if models:
            log("      ✓ ACP 握手通过，真实模型列表：")
            for m in models:
                log("        - %s" % m)
        else:
            log("      ✓ ACP 握手通过（未返回模型选项，已写入兜底列表）")
        log("")
        log("下一步：")
        log("  1. 重启 OpenDesign（桌面端和 daemon 都要重启，agent 列表是启动时读的）")
        log("  2. 在 agent 选择器里选择 “%s”" % PROFILE_NAME)
        log("  3. 确认模型列表显示的是 MiniMax 模型，而不是 kimi 的模型")
        if created_shim:
            log("  4. 已创建转发脚本 %s（mcode 升级后路径变化，重跑本脚本即可）" % created_shim)
        if dry_run:
            log("")
            log("dry-run 模式：未写入文件。去掉 --dry-run 再运行即可真正安装。")
        return 0

    log("      ✗ 握手失败（阶段：%s）" % info.get("stage"))
    log("      %s" % info.get("error"))
    if info.get("stderr"):
        log("      stderr: %s" % info["stderr"])
    log("")
    log("排查建议：")
    log("  1. 确认已登录：mcode login（已登录会提示 Already signed in with MiniMax.）")
    log("  2. 单独启动一次：mcode acp，确认它没有报错退出")
    log("  3. 检查版本：mcode --version")
    return 1


if __name__ == "__main__":
    sys.exit(main())
