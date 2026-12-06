"""Claude 页能用的斜杠指令：一份清单，后端分派和页面上「输入 / 弹出的菜单」都读它。

处理方式（route）：
- page：skill-runner 自己回答（不发给模型、不花额度、agent 干活时也立刻回答、不排队）
- cli：原样发给 CLI，由它自己处理（agent 在干活就等这一轮结束）
- skill：派发 skill（只有 Claude Code 能用 /<skill>）

终端交互界面才有的指令（/config、/login……）在这里直接回一句为什么不能用、可以怎么做，不再发给 CLI 白等。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# 第一个词像 /status、/release-notes 才算指令；/home/zxw/x 这种路径不算
COMMAND_RE = re.compile(r"^/[a-z][a-z0-9-]*$")
STATUS_WORDS = {"/status", "/状态"}

# (名字, 说明, 处理方式, 能用的 harness, 是否带参数)
_COMMANDS: list[tuple[str, str, str, tuple[str, ...], bool]] = [
    ("/status", "版本、账号、模型和实时套餐用量", "page", ("claude", "codex", "antigravity"), False),
    ("/usage", "实时套餐用量，以及用量主要花在哪", "page", ("claude",), False),
    ("/cost", "同 /usage", "page", ("claude",), False),
    ("/context", "这个对话的上下文用了多少", "page", ("claude",), False),
    ("/model", "切换模型（整个对话有效）", "page", ("claude", "codex", "antigravity"), True),
    ("/effort", "推理强度（整个对话有效）", "page", ("claude", "codex"), True),
    ("/compact", "压缩上下文（这一轮结束后执行）", "cli", ("claude",), False),
    ("/usage", "Gemini 套餐用量", "page", ("antigravity",), False),
    ("/quota", "Gemini 配额", "page", ("antigravity",), False),
    ("/credits", "Gemini 额度", "page", ("antigravity",), False),
    ("/skills", "Gemini CLI 里装了哪些 skill", "page", ("antigravity",), False),
    ("/agents", "Gemini CLI 里有哪些子代理", "page", ("antigravity",), False),
    ("/changelog", "Gemini CLI 更新记录", "page", ("antigravity",), False),
    ("/help", "列出这里能用的指令", "page", ("claude", "codex", "antigravity"), False),
]

# 终端交互界面才有的指令：为什么不能用、可以怎么做
_ELSEWHERE = {
    "/clear": "要从头开始，点左上角「新对话」开一个新的",
    "/new": "要从头开始，点左上角「新对话」开一个新的",
    "/resume": "在左侧对话列表点开旧对话，发消息就是接着聊",
    "/exit": "不用退出；要让这一轮停下，点输入框右边的「停止」",
    "/quit": "不用退出；要让这一轮停下，点输入框右边的「停止」",
    "/login": "账号在服务器上登录，页面里管不了",
    "/logout": "账号在服务器上登录，页面里管不了",
    "/upgrade": "账号在服务器上登录，页面里管不了",
    "/config": "设置在服务器上改；模型和推理强度用 /model、/effort",
    "/permissions": "权限在服务器上配置",
    "/approvals": "权限在服务器上配置",
    "/hooks": "设置在服务器上改",
    "/mcp": "设置在服务器上改",
    "/memory": "记忆文件在服务器上",
    "/doctor": "运行环境在 Agent 页的「运行工具」里检查和更新",
    "/release-notes": "运行环境在 Agent 页的「运行工具」里检查和更新",
}
_TERMINAL_ONLY = {"/add-dir", "/bashes", "/bug", "/export", "/ide", "/output-style", "/plugin", "/privacy-settings",
                  "/rewind", "/sandbox", "/statusline", "/terminal-setup", "/theme", "/vim", "/undo", "/diff", "/mention"}


def first_word(text: str) -> str:
    return text.strip().split(maxsplit=1)[0].lower() if text.strip() else ""


def find(harness: str, name: str) -> dict[str, Any] | None:
    """这个 harness 的这条指令（名字已小写）；/状态 算 /status。"""
    name = "/status" if name in STATUS_WORDS else name
    for command, description, route, harnesses, takes_arg in _COMMANDS:
        if command == name and harness in harnesses:
            return {"name": command, "description": description, "route": route, "takes_arg": takes_arg}
    return None


def elsewhere(harness: str, name: str, skills: set[str]) -> str | None:
    """终端交互界面才有的指令：返回给用户看的说明；不是这类指令返回 None。"""
    if not COMMAND_RE.match(name) or find(harness, name) or name.lstrip("/") in skills:
        return None
    if name in _ELSEWHERE:
        return _ELSEWHERE[name]
    if name in _TERMINAL_ONLY:
        return "这条只在终端的交互界面里有用"
    return None


def catalog(harness: str, skills: list[dict[str, str]]) -> list[dict[str, Any]]:
    """页面菜单用：这个 harness 能用的指令，Claude 再加上可派发的 skill。"""
    items = [{"name": command, "description": description, "route": route, "takes_arg": takes_arg}
             for command, description, route, harnesses, takes_arg in _COMMANDS if harness in harnesses]
    if harness == "claude":
        items += [{"name": f"/{skill['name']}", "description": skill["description"], "route": "skill", "takes_arg": True}
                  for skill in skills]
    return items


def help_lines(harness: str, skills: list[dict[str, str]]) -> list[str]:
    lines = [f"{item['name']}  {item['description']}" for item in catalog(harness, [])]
    if harness == "claude" and skills:
        lines.append("skill：" + "、".join(f"/{skill['name']}" for skill in skills))
    lines.append("输入框里打 / 会弹出这份清单。终端界面才有的指令（/config、/login 等）这里用不了。")
    return lines


def list_skills(skills_dir: Path) -> list[dict[str, str]]:
    """skills 目录下有 SKILL.md 的：名字和 description 第一句（菜单里一行放得下）。"""
    found = []
    try:
        entries = sorted(skills_dir.iterdir())
    except OSError:
        return []
    for entry in entries:
        skill_md = entry / "SKILL.md"
        if entry.name.startswith(".") or not skill_md.is_file():
            continue
        description = ""
        try:
            head = skill_md.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            head = ""
        match = re.search(r"^description:\s*(.+)$", head, re.MULTILINE)
        if match:
            # 第一句：中文句号后面没有空格，英文句号要跟空格（免得把 v1.2 切开）
            description = re.split(r"(?<=[。！？])|(?<=[.!?])\s", match.group(1).strip().strip("\"'"), maxsplit=1)[0]
            description = description if len(description) <= 80 else description[:79] + "…"
        found.append({"name": entry.name, "description": description})
    return found


def markdown_lines(text: str) -> list[str]:
    """CLI 回的 Markdown（/context 的表格等）换成状态卡里一行一行的纯文字。"""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or re.fullmatch(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?", line):
            continue
        if line.startswith("|"):
            line = " · ".join(cell.strip() for cell in line.strip("|").split("|"))
        line = re.sub(r"^#+\s*", "", line).replace("**", "")
        lines.append(line)
    return lines
