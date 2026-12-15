"""长文是从哪个 Slack thread 导入的（2026-12-15）：Slack 页点「翻译长文」时记一笔。

记录放在主项目的 artifacts/slack_source.json（同 sent.json，不放 meta.json，免得后台翻译拿旧快照存 meta 时冲掉）：
{"channel_id", "thread_ts", "channel_name", "at"}。只记第一次：同一篇被几个 thread 要过时，留最早那个。
工作台据此显示「来自 Slack」并跳回原 thread。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from src.core.project import ProjectManager

_CHANNEL = re.compile(r"[A-Z0-9]{8,12}")
_TS = re.compile(r"\d{9,11}\.\d{1,6}")


def _path(pm: ProjectManager, main_id: str) -> Path:
    return pm._project_dir(main_id) / "artifacts" / "slack_source.json"


def valid(channel_id: str, thread_ts: str) -> bool:
    return bool(_CHANNEL.fullmatch(channel_id or "") and _TS.fullmatch(thread_ts or ""))


def read(pm: ProjectManager, main_id: str) -> Optional[Dict[str, str]]:
    try:
        record = pm._read_json(_path(pm, main_id))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or not valid(record.get("channel_id", ""), record.get("thread_ts", "")):
        return None
    return {key: str(record[key]) for key in ("channel_id", "thread_ts", "channel_name", "at") if record.get(key)}


def remember(pm: ProjectManager, main_id: str, channel_id: str, thread_ts: str,
             channel_name: str = "") -> Dict[str, str]:
    """第一次从 Slack 导入时记下来；已经有记录就原样返回。"""
    existing = read(pm, main_id)
    if existing is not None:
        return existing
    if not valid(channel_id, thread_ts):
        raise ValueError("Slack 会话或 thread 不对")
    record = {
        "channel_id": channel_id,
        "thread_ts": thread_ts,
        "channel_name": (channel_name or "")[:80],
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    pm._write_json(_path(pm, main_id), record)
    return record
