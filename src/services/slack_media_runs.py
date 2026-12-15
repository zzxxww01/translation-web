"""Slack thread 里开过的字幕 / 播客 Agent 任务（2026-12-15）。

Slack 页在 thread 里点「加中英字幕 / 做中文播客 / 双语文稿」时，前端在 Claude 页开一个任务，再把任务 id 记到这里，
下次打开这个 thread 就能显示「进行中 / 已完成 · 打开」。不用 Claude 页自带的 source：那个一个 thread 只能有一个对话，
而且 Slack 来的任务同一时间只许跑一个，是给 Slack 自动回复用的。

存在 slack_cache_dir/media_runs.json：{"<channel>:<thread_ts>": [{"run_id", "action", "target", "label", "at"}]}。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

ACTIONS = ("short", "subtitle", "transcript", "podcast")
MAX_PER_THREAD = 20
_CHANNEL = re.compile(r"[A-Z0-9]{8,12}")
_TS = re.compile(r"\d{9,11}\.\d{1,6}")
_RUN = re.compile(r"[A-Za-z0-9_-]{6,64}")
_lock = threading.Lock()


class MediaRunError(ValueError):
    pass


def _key(channel_id: str, thread_ts: str) -> str:
    if not _CHANNEL.fullmatch(channel_id or "") or not _TS.fullmatch(thread_ts or ""):
        raise MediaRunError("Slack 会话或 thread 不对")
    return f"{channel_id}:{thread_ts}"


def _load(path: Path) -> Dict[str, List[Dict[str, Any]]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def list_runs(path: Path, channel_id: str, thread_ts: str) -> List[Dict[str, Any]]:
    runs = _load(path).get(_key(channel_id, thread_ts)) or []
    return [r for r in runs if isinstance(r, dict) and r.get("run_id")]


def add_run(path: Path, channel_id: str, thread_ts: str, *, run_id: str, action: str,
            target: str, label: str = "") -> List[Dict[str, Any]]:
    """记一个任务；同一个任务 id 重复记只留一条。返回这个 thread 的全部记录。"""
    key = _key(channel_id, thread_ts)
    if not _RUN.fullmatch(run_id or ""):
        raise MediaRunError("任务 id 不对")
    if action not in ACTIONS:
        raise MediaRunError(f"action 只能是：{', '.join(ACTIONS)}")
    record = {"run_id": run_id, "action": action, "target": (target or "")[:500],
              "label": (label or "")[:120], "at": int(time.time())}
    with _lock:
        data = _load(path)
        runs = [r for r in data.get(key) or [] if isinstance(r, dict) and r.get("run_id") != run_id]
        runs.append(record)
        data[key] = runs[-MAX_PER_THREAD:]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    return data[key]
