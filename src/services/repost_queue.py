"""「待搬运」清单（2026-12-15）：搬运频道里每个新帖都先在后台翻好，Slack 页逐条「发 / 跳过」。

起因：中国运营组要求 Felix 不只看 @我 的，频道（默认 #social-media-posts-and-media）里大部分内容都要搬到
微信、小红书等平台。后台循环（post_drafts.auto_translate_loop）每分钟看一遍：新帖发出 SETTLE_S 之后
（等作者把各段、配图贴完）还没有翻译稿的，跑一遍「提取 → 翻译 → 标题」，每轮最多 MAX_AUTO_PER_TICK 个。

状态只是把已有的东西拼起来：翻译稿（post_drafts，含「已发送」）+ 正在跑 + 这里记的「跳过」。
跳过记在 slack_cache_dir/repost_skips.json：{"<channel>:<thread_ts>": 时间}，30 天后清掉。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

DEFAULT_CHANNELS = ("C07BZ1KFT29",)  # #social-media-posts-and-media
QUEUE_DAYS = 3
SETTLE_S = 15 * 60
MAX_AUTO_PER_TICK = 3
SKIP_KEEP_S = 30 * 86400
VERDICTS = ("post", "english", "skip")

_KEY = re.compile(r"[A-Z0-9]{8,12}:\d{9,11}\.\d{1,6}")
_lock = threading.Lock()


class RepostError(ValueError):
    pass


def queue_key(channel_id: str, thread_ts: str) -> str:
    key = f"{channel_id}:{thread_ts}"
    if not _KEY.fullmatch(key):
        raise RepostError("Slack 会话或 thread 不对")
    return key


def load_skips(path: Path) -> Dict[str, float]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))}


def set_skipped(path: Path, channel_id: str, thread_ts: str, skipped: bool, now: Optional[float] = None) -> bool:
    key = queue_key(channel_id, thread_ts)
    now = time.time() if now is None else now
    path = Path(path)
    with _lock:
        data = {k: v for k, v in load_skips(path).items() if now - v < SKIP_KEEP_S}
        if skipped:
            data[key] = now
        else:
            data.pop(key, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    return skipped


def parse_suggestion(value: Any) -> Optional[Dict[str, str]]:
    """提取结果里的 repost：{"verdict": post|english|skip, "reason": "一句中文"}；不认识的丢掉。"""
    if not isinstance(value, dict) or value.get("verdict") not in VERDICTS:
        return None
    return {"verdict": value["verdict"], "reason": str(value.get("reason") or "").strip()[:200]}


def item_state(draft: Optional[Dict[str, Any]], *, running: bool, skipped: bool, settled: bool) -> str:
    """skipped 跳过 / sent 已发 / no_post 没有要发的 / running 正在翻 / ready 翻好了 /
    failed 提取了但没翻出来 / waiting 等作者贴完或排队中。"""
    if skipped:
        return "skipped"
    if draft and draft.get("sent"):
        return "sent"
    if running:
        return "running"
    if draft and draft.get("no_post"):
        return "no_post"
    if draft:
        return "ready" if draft.get("versions") else "failed"
    return "waiting" if not settled else "queued"


DONE_STATES = frozenset({"skipped", "sent", "no_post"})


def build_queue(posts: Iterable[Dict[str, Any]], index: Dict[str, Dict[str, Any]], running: Set[str],
                skips: Dict[str, float], now: float) -> List[Dict[str, Any]]:
    """posts：inbox.channel_posts 的结果；index：PostDraftStore.slack_index()；running：正在跑的 key。"""
    out = []
    for post in posts:
        key = f"{post['channel_id']}:{post['thread_ts']}"
        draft = index.get(key)
        state = item_state(draft, running=key in running, skipped=key in skips,
                           settled=now - float(post["thread_ts"]) >= SETTLE_S)
        out.append({
            **post,
            "state": state,
            # 只有视频 / 音频、没有文字的帖子（短视频）模型会判「没有要发的」，但还要做字幕，留在待处理里
            "done": state in DONE_STATES and not (state == "no_post" and post.get("media_links")),
            "draft": draft,
            "suggestion": (draft or {}).get("repost"),
        })
    return out


def auto_candidates(posts: Iterable[Dict[str, Any]], has_draft: Iterable[str], skips: Dict[str, float],
                    now: float) -> List[Tuple[str, str]]:
    """该后台自动翻的：发出超过 SETTLE_S、没有翻译稿、没被跳过；旧的先翻。"""
    exists = set(has_draft)
    out = []
    for post in posts:
        key = f"{post['channel_id']}:{post['thread_ts']}"
        if key in exists or key in skips or now - float(post["thread_ts"]) < SETTLE_S:
            continue
        out.append((post["channel_id"], post["thread_ts"]))
    out.sort(key=lambda ct: float(ct[1]))
    return out
