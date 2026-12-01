#!/usr/bin/env python3
"""给 OpenDesign 里的 "MiniMax Code CLI" agent 换正式图标。

为什么前端要打补丁
------------------
OpenDesign 前端把 agent 图标的「文件后缀」硬编码在一张表里（上游源码
apps/web/src/components/AgentIcon.tsx 的 ICON_EXT 常量），编译后只存在于 web
运行时的一个 chunk 中：

    let k4={amr:"svg",claude:"svg",...,kimi:"svg",pi:"svg",...}

渲染逻辑（压缩后）：

    let i = k6[id] ?? id, r = k4[i];
    if (r) { ... <img src={`/agent-icons/${i}.${r}`}> ... }
    let o = (id.match(/[a-z]/i)?.[0] ?? "?").toUpperCase();   // 兜底：首字母

我们的本地 agent id 是 `mcode`，不在这张表里 → 走兜底分支 → 只显示字母 "M"。

daemon 侧（RuntimeAgentDef / local-profiles.ts）根本没有 icon 字段，profile 里
写 icon 会被丢弃，所以唯一入口就是改前端这张表 + 放一个图标文件。

两种落地方式
------------
copy（默认）
    把 web 运行时复制一份到 ~/.open-design/web-standalone/，在副本上打补丁，
    再用 OD_WEB_STANDALONE_ROOT 指向副本。
    · 官方签名 / quarantine / Gatekeeper / 自动更新 全部不受影响
    · 缺点：OpenDesign 升级后要重跑一次本脚本（脚本会自动检测版本并重建副本）

in-place
    直接改 /Applications/Open Design.app 里的文件。
    · 缺点：macOS 对已签名 App bundle 有写保护，未授予「App 管理」权限时
      会直接 EPERM 失败；改写也会让 bundle 的 resource seal 失效
    · 适合在终端里直接运行、由你在系统弹窗里点「允许」的情况

用法
----
    python3 patch_mcode_icon.py --dry-run          # 只看会做什么
    python3 patch_mcode_icon.py                    # 打补丁 + 指向副本
    python3 patch_mcode_icon.py --style mascot     # 换成 MiniMax Code 客户端吉祥物
    python3 patch_mcode_icon.py --restart          # 顺带清缓存并重启 OpenDesign
    python3 patch_mcode_icon.py --restore          # 还原（删副本、清环境变量）
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

APP_DEFAULT = "/Applications/Open Design.app"
AGENT_ID = "mcode"
ASSET_DIR = Path(__file__).resolve().parent.parent / "assets"
COPY_DIR = Path.home() / ".open-design" / "web-standalone"
BACKUP_DIR = Path.home() / ".open-design" / "icon-patch-backup"
LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / "com.open-design.mcode-icon.plist"

# ICON_EXT 表里用于定位那张映射的字面量（压缩产物里稳定存在）
ICON_MAP_ANCHOR = 'amr:"svg"'

ENV_ROOT = "OD_WEB_STANDALONE_ROOT"
ENV_OVERRIDE = "OD_PACKAGED_ALLOW_WEB_OUTPUT_MODE_OVERRIDE"

STYLES = {
    "brand": ("mcode-brand.svg", "svg"),
    "mascot": ("mcode-mascot.png", "png"),
}


def log(msg: str = "") -> None:
    print(msg, flush=True)


def die(msg: str) -> None:
    print(f"错误：{msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# --------------------------------------------------------------------------
# 定位
# --------------------------------------------------------------------------
def web_root(app: Path) -> Path:
    root = app / "Contents" / "Resources" / "open-design-web-standalone" / "apps" / "web"
    if not root.is_dir():
        die(f"找不到 web 运行时目录：{root}")
    return root


def standalone_root(app: Path) -> Path:
    root = app / "Contents" / "Resources" / "open-design-web-standalone"
    if not root.is_dir():
        die(f"找不到 web standalone 目录：{root}")
    return root


def find_icon_chunk(root: Path) -> Path:
    """在静态 chunk 里定位唯一含 ICON_EXT 映射的那个文件。"""
    chunks = root / ".next" / "static" / "chunks"
    if not chunks.is_dir():
        die(f"找不到 chunk 目录：{chunks}")
    hits = []
    for f in chunks.glob("*.js"):
        try:
            data = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ICON_MAP_ANCHOR in data:
            hits.append(f)
    if not hits:
        die("没找到含 ICON_EXT 映射的 chunk（OpenDesign 版本结构可能变了）")
    if len(hits) > 1:
        die("找到多个候选 chunk：\n  " + "\n  ".join(p.name for p in hits))
    return hits[0]


def app_version(app: Path) -> str:
    info = app / "Contents" / "Info.plist"
    try:
        with info.open("rb") as fh:
            data = plistlib.load(fh)
        return str(data.get("CFBundleShortVersionString") or data.get("CFBundleVersion") or "?")
    except Exception:
        return "?"


def user_data_dir() -> Path:
    return (
        Path.home()
        / "Library"
        / "Application Support"
        / "Open Design"
        / "namespaces"
        / "release-stable"
        / "user-data"
    )


def app_running() -> bool:
    code, _ = run(["pgrep", "-f", "/Applications/Open Design.app/Contents/MacOS/Open Design"])
    return code == 0


# --------------------------------------------------------------------------
# 补丁本身
# --------------------------------------------------------------------------
def patch_chunk(chunk: Path, ext: str, dry_run: bool) -> str:
    """把 `mcode:"<ext>"` 插进 ICON_EXT 映射。"""
    src = chunk.read_text(encoding="utf-8", errors="replace")
    entry = f'{AGENT_ID}:"{ext}"'

    # 风格切换：已有不同后缀的条目时原地替换
    other = f'{AGENT_ID}:"png"' if ext == "svg" else f'{AGENT_ID}:"svg"'
    if other in src:
        if dry_run:
            return f"将把 {other} 改为 {entry}"
        src = src.replace(other, entry)
        chunk.write_text(src, encoding="utf-8")
        return f"已把 {other} 改为 {entry}"

    if entry in src:
        return f"已存在 {entry}，无需改动"

    if src.count(ICON_MAP_ANCHOR) != 1:
        die(f"Icon 映射定位失败：{ICON_MAP_ANCHOR} 出现 {src.count(ICON_MAP_ANCHOR)} 次")

    idx = src.index(ICON_MAP_ANCHOR)
    brace = src.rfind("{", 0, idx)
    if brace < 0 or src[brace:idx] != "{":
        die("Icon 映射定位失败：找不到映射对象字面量的左花括号")

    patched = src[: brace + 1] + entry + "," + src[brace + 1 :]
    if dry_run:
        return f"将把 {entry} 写入 {chunk.name}"
    chunk.write_text(patched, encoding="utf-8")
    return f"已写入 {entry} → {chunk.name}"


def write_icon(root: Path, ext: str, dry_run: bool) -> str:
    asset = ASSET_DIR / ("mcode-brand.svg" if ext == "svg" else "mcode-mascot.png")
    if not asset.is_file():
        die(f"缺少图标素材：{asset}")
    dest_dir = root / "public" / "agent-icons"
    dest = dest_dir / f"{AGENT_ID}.{ext}"
    stale = dest_dir / f"{AGENT_ID}.{'png' if ext == 'svg' else 'svg'}"
    msgs = []
    if dest.exists() and dest.read_bytes() == asset.read_bytes():
        msgs.append(f"图标已是最新：{dest.relative_to(root)}")
    else:
        if dry_run:
            msgs.append(f"将写入 {dest.relative_to(root)}")
        else:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(asset, dest)
            msgs.append(f"已写入 {dest.relative_to(root)}")
    # 切换风格时清掉旧后缀的图标文件
    if stale.exists():
        if dry_run:
            msgs.append(f"将删除 {stale.relative_to(root)}")
        else:
            stale.unlink()
            msgs.append(f"已删除 {stale.relative_to(root)}")
    return "；".join(msgs)


# --------------------------------------------------------------------------
# 副本管理
# --------------------------------------------------------------------------
def sync_copy(src: Path, dst: Path, dry_run: bool) -> str:
    """把 web standalone 同步到可写副本。"""
    meta = dst / ".mcode-icon-meta.json"
    version = ""
    if meta.is_file():
        try:
            version = json.loads(meta.read_text(encoding="utf-8")).get("version", "")
        except Exception:
            version = ""
    if dst.is_dir() and version and version == CURRENT_VERSION:
        return f"副本已是 v{CURRENT_VERSION}，直接复用"
    if dry_run:
        return f"将把 {src} 同步到 {dst}（当前 App v{CURRENT_VERSION}）"
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    code, out = run(["rsync", "-a", "--delete", f"{src}/", f"{dst}/"])
    if code != 0:
        shutil.copytree(src, dst, symlinks=True)
    meta.write_text(
        json.dumps({"version": CURRENT_VERSION, "src": str(src)}, indent=2), encoding="utf-8"
    )
    return f"已同步副本 → {dst}（v{CURRENT_VERSION}）"


# --------------------------------------------------------------------------
# 环境变量 / LaunchAgent
# --------------------------------------------------------------------------
def set_env(root: Path, dry_run: bool) -> str:
    if dry_run:
        return f"将设置 {ENV_ROOT}={root} 与 {ENV_OVERRIDE}=1"
    code, out = run(["launchctl", "setenv", ENV_ROOT, str(root)])
    if code != 0:
        die(f"launchctl setenv 失败：{out.strip()}")
    run(["launchctl", "setenv", ENV_OVERRIDE, "1"])
    return f"已设置 {ENV_ROOT}={root}、{ENV_OVERRIDE}=1"


def unset_env(dry_run: bool) -> str:
    if dry_run:
        return f"将清除 {ENV_ROOT} / {ENV_OVERRIDE}"
    run(["launchctl", "unsetenv", ENV_ROOT])
    run(["launchctl", "unsetenv", ENV_OVERRIDE])
    return f"已清除 {ENV_ROOT} / {ENV_OVERRIDE}"


def install_launch_agent(root: Path, dry_run: bool) -> str:
    """开机自启时把环境变量设回来（launchctl setenv 不会跨注销保留）。"""
    script = Path.home() / ".open-design" / "set-mcode-icon-env.sh"
    plist_body = {
        "Label": "com.open-design.mcode-icon",
        "ProgramArguments": ["/bin/launchctl", "setenv", ENV_ROOT, str(root)],
        "RunAtLoad": True,
        "StandardOutPath": str(Path.home() / ".open-design" / "mcode-icon-launchagent.log"),
        "StandardErrorPath": str(Path.home() / ".open-design" / "mcode-icon-launchagent.log"),
    }
    if dry_run:
        return f"将写入 LaunchAgent {LAUNCH_AGENT}"
    script.parent.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENT.parent.mkdir(parents=True, exist_ok=True)
    with LAUNCH_AGENT.open("wb") as fh:
        plistlib.dump(plist_body, fh)
    run(["launchctl", "unload", str(LAUNCH_AGENT)])
    run(["launchctl", "load", str(LAUNCH_AGENT)])
    return f"已安装 LaunchAgent {LAUNCH_AGENT.name}（开机自动恢复环境变量）"


def remove_launch_agent(dry_run: bool) -> str:
    if not LAUNCH_AGENT.exists():
        return "LaunchAgent 不存在，无需处理"
    if dry_run:
        return f"将删除 {LAUNCH_AGENT}"
    run(["launchctl", "unload", str(LAUNCH_AGENT)])
    LAUNCH_AGENT.unlink()
    return f"已删除 {LAUNCH_AGENT}"


# --------------------------------------------------------------------------
# 缓存 / 重启
# --------------------------------------------------------------------------
def clear_cache(dry_run: bool) -> str:
    ud = user_data_dir()
    targets = [ud / "session" / "Cache", ud / "session" / "Code Cache"]
    existing = [t for t in targets if t.is_dir()]
    if not existing:
        return "Chromium 缓存目录不存在，无需清理"
    if dry_run:
        return "将清理：" + ", ".join(str(t) for t in existing)
    for t in existing:
        for child in t.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    return "已清理 Chromium 缓存"


def quit_app() -> str:
    run(["osascript", "-e", 'quit app "Open Design"'])
    if app_running():
        run(["pkill", "-f", "/Applications/Open Design.app/Contents/MacOS/Open Design"])
    for _ in range(40):
        if not app_running():
            return "OpenDesign 已退出"
        time.sleep(0.5)
    return "警告：OpenDesign 似乎没有退出"


def relaunch_app() -> str:
    code, out = run(["open", "-a", "Open Design"])
    if code != 0:
        return f"启动失败：{out.strip()}"
    return "已重新启动 OpenDesign"


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
CURRENT_VERSION = "?"


def apply_copy(args) -> None:
    app = Path(args.app)
    src = standalone_root(app)
    dst = COPY_DIR

    log(f"OpenDesign : {app}  (v{CURRENT_VERSION})")
    log(f"web 运行时 : {src}")
    log(f"可写副本   : {dst}")
    log(f"图标风格   : {args.style}")
    log()

    log(sync_copy(src, dst, args.dry_run))
    # 副本还不存在时（首次 dry-run），按源目录定位 chunk
    root = dst / "apps" / "web" if (dst / "apps" / "web").is_dir() else src / "apps" / "web"
    chunk = find_icon_chunk(root)
    log(patch_chunk(chunk, STYLES[args.style][1], args.dry_run))
    log(write_icon(root, STYLES[args.style][1], args.dry_run))
    log(set_env(dst, args.dry_run))
    log(install_launch_agent(dst, args.dry_run))

    if args.dry_run:
        log("\n（dry-run，未做任何改动）")
        return

    log()
    if not args.no_cache_clear:
        if app_running():
            log("OpenDesign 正在运行，缓存将在退出后清理。")
        else:
            log(clear_cache(False))

    if args.restart:
        log()
        log(quit_app())
        log(clear_cache(False))
        log(relaunch_app())
        log("\n完成：在 OpenDesign 的 agent 选择器里应能看到新图标。")
    else:
        log("\n下一步：完全退出并重开 OpenDesign（⌘Q → 打开），环境变量才会生效。")
        log(f"  或直接运行：python3 {Path(__file__).name} --restart")


def apply_inplace(args) -> None:
    app = Path(args.app)
    root = web_root(app)
    chunk = find_icon_chunk(root)
    log(f"OpenDesign : {app}")
    log(f"图标 chunk : {chunk}")
    log(f"图标风格   : {args.style}")
    log()

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup = BACKUP_DIR / "chunk.orig"
    if not backup.exists():
        if args.dry_run:
            log(f"将备份原始 chunk → {backup}")
        else:
            shutil.copy2(chunk, backup)
            log(f"已备份原始 chunk → {backup}")

    log(patch_chunk(chunk, STYLES[args.style][1], args.dry_run))
    log(write_icon(root, STYLES[args.style][1], args.dry_run))

    if args.restart:
        log()
        log(quit_app())
        log(clear_cache(False))
        log(relaunch_app())


def restore(args) -> None:
    if COPY_DIR.exists():
        if args.dry_run:
            log(f"将删除副本 {COPY_DIR}")
        else:
            shutil.rmtree(COPY_DIR)
            log(f"已删除副本 {COPY_DIR}")
    log(unset_env(args.dry_run))
    log(remove_launch_agent(args.dry_run))
    log("\n重启 OpenDesign 后会回到原始状态（图标显示首字母 M）。")


def main() -> None:
    global CURRENT_VERSION

    ap = argparse.ArgumentParser(description="给 OpenDesign 的 MiniMax Code CLI agent 换图标")
    ap.add_argument("--app", default=APP_DEFAULT, help="OpenDesign.app 路径")
    ap.add_argument("--mode", choices=("copy", "in-place"), default="copy", help="落地方式")
    ap.add_argument("--style", choices=sorted(STYLES), default="brand", help="图标风格")
    ap.add_argument("--dry-run", action="store_true", help="只打印将要做的改动")
    ap.add_argument("--restore", action="store_true", help="还原")
    ap.add_argument("--no-cache-clear", action="store_true", help="不清理 Chromium 缓存")
    ap.add_argument("--restart", action="store_true", help="清缓存并重启 OpenDesign")
    args = ap.parse_args()

    app = Path(args.app)
    if not app.is_dir():
        die(f"找不到应用：{app}")
    CURRENT_VERSION = app_version(app)

    if args.restore:
        restore(args)
        return

    if args.mode == "in-place":
        try:
            apply_inplace(args)
        except PermissionError as exc:
            die(
                f"macOS 拒绝写入已签名 App bundle（App 管理权限未授予）：{exc}\n"
                "改用默认的 copy 模式：python3 " + Path(__file__).name
            )
    else:
        apply_copy(args)


if __name__ == "__main__":
    main()
