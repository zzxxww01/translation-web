"""Source adapters for the Leaf workbench. Only Slack is registered."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .slack_inbox import _is_slack_file_url, media_links, TS_RE
from .send_time import resolve_send_time

MAX_BYTES = 1024**3
RESERVE = 512 * 1024**2


def transfer(client, url, dest: Path, size: int, progress):
    if not _is_slack_file_url(url):
        raise ValueError("仅支持已授权的 Slack 文件")
    if size < 0 or size > MAX_BYTES:
        raise ValueError("超过工作台 1 GiB 上限")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".partial")
    position = tmp.stat().st_size if tmp.exists() else 0
    if size and position == size:
        tmp.replace(dest)
        return
    if shutil.disk_usage(dest.parent).free < (size or MAX_BYTES) + RESERVE:
        raise ValueError("空间不足，请释放磁盘空间后重试")
    headers = dict(client._headers)
    headers["Accept-Encoding"] = "identity"
    if position:
        headers["Range"] = f"bytes={position}-"
    try:
        with client._http.stream("GET", url, headers=headers, follow_redirects=False) as resp:
            if resp.status_code == 206:
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", resp.headers.get("content-range", ""))
                if not match or int(match[1]) != position or (size and size != int(match[3])):
                    raise ValueError("断点或源文件版本不符，请重新选取")
                size = int(match[3])
            elif resp.status_code == 200:
                position = 0
                size = size or int(resp.headers.get("content-length") or 0)
            else:
                raise ValueError(f"Slack 文件失效或无权限（HTTP {resp.status_code}）")
            if resp.headers.get("content-type", "").lower().startswith("text/html"):
                raise ValueError("Slack 返回登录页面，请检查授权")
            if size > MAX_BYTES:
                raise ValueError("超过工作台 1 GiB 上限")
            with tmp.open("ab" if position else "wb") as out:
                for chunk in resp.iter_bytes(1024**2):
                    position += len(chunk)
                    if position > (size or MAX_BYTES) or shutil.disk_usage(dest.parent).free < RESERVE + len(
                        chunk
                    ):
                        raise ValueError("文件超限或磁盘空间不足")
                    out.write(chunk)
                    progress(position)
    except httpx.HTTPError as exc:
        raise ValueError("Slack 下载中断，已保留断点") from exc
    if not position or (size and position != size):
        raise ValueError("文件不完整，已保留断点")
    tmp.replace(dest)


class SlackSource:
    def __init__(self, inbox):
        self.inbox = inbox

    def incoming(self, *, picker=False):
        """Recent channel media including intermediate replies, without fetching files or exposing DM text."""
        channels = {c["id"]: c["name"] for c in self.inbox.conversations() if c["kind"] in ("channel", "private")}
        items = []
        seen = set()
        for msg in reversed(self.inbox.db.messages_in(channels, since=0, limit=3000)):
            cid = msg["channel_id"]
            thread = str(msg.get("thread_ts") or msg.get("ts") or "")
            if cid not in channels or not TS_RE.fullmatch(thread) or not TS_RE.fullmatch(str(msg.get("ts", ""))):
                continue
            if not (msg.get("files") or msg.get("attachments") or "http" in str(msg.get("text")) or
                    "http" in str(msg.get("blocks"))):
                continue
            normalized = self.inbox.normalize_message(cid, msg)
            files = {f["id"]: f for f in normalized["files"]}
            links = media_links([normalized])
            if picker:
                links.extend(dict(file_id=f["id"], kind="script", label=f["name"])
                             for f in files.values() if f["name"].lower().endswith((".srt", ".txt", ".vtt", ".md", ".docx")))
            for link in links:
                target = link.get("file_id") or link["url"]
                version = files.get(target, {}).get("version", target)
                # Search can show the same file in each discussion. The main list
                # shows one row per source revision regardless of reposts.
                key = (cid, thread, target, version) if picker else (target, version)
                if key in seen:
                    continue
                seen.add(key)
                items.append(dict(channel=cid, name=channels[cid], thread=thread, target=target,
                                  label=link["label"], kind=link["kind"], version=version, at=float(msg["ts"])))
        return items

    def list(self, channel, thread):
        # replies checks the conversation against the current user before reading the thread.
        messages = self.inbox.replies(channel, thread)["messages"]
        items = {}
        for m in messages:
            for link in media_links([m]):
                target = link.get("file_id") or link["url"]
                items[target] = dict(link, target=target, size=0, version=target, ts=m["ts"])
            for f in m["files"]:
                key = f["id"]
                if key not in items and f["name"].lower().endswith((".srt", ".txt", ".vtt", ".md", ".docx")):
                    items[key] = dict(target=key, file_id=key, kind="script", label=f["name"], ts=m["ts"])
                if key in items:
                    items[key].update(size=f["size"], version=f["version"])
            for url in [s.get("url", "") for s in m.get("segments", [])] + [
                a.get("title_link", "") for a in m.get("attachments", [])
            ]:
                try:
                    host = urlsplit(url).hostname or ""
                except ValueError:
                    continue
                if url.startswith(("https://", "http://")) and any(
                    host == d or host.endswith("." + d)
                    for d in ("drive.google.com", "1drv.ms", "onedrive.live.com", "sharepoint.com")
                ):
                    items[url] = dict(kind="external", url=url, target=url, label="网盘原址 · 待接入")
        return list(items.values()), messages

    def authorize(self, channel, thread, target, version=None):
        items, messages = self.list(channel, thread)
        item = next((v for v in items if v["target"] == target and v["kind"] != "external"), None)
        if not item or (version and item["version"] != version):
            raise ValueError("原帖没有此素材、版本已变或来源尚未启用")
        return dict(item, source="slack", channel=channel, thread=thread), messages

    def fetch(self, item, dest, progress):
        self.authorize(item["channel"], item["thread"], item["target"], item["version"])
        meta = self.inbox._files.get(item["file_id"])
        if not meta:
            raise ValueError("附件失效，请在 Slack 核实")
        transfer(self.inbox.client(), meta["url"], dest, item["size"], progress)


def notice(message):
    text = message["text"]
    if re.search(
        r"暂停|暂缓|先别发|先不发|不要发|撤回|先别发布|暂时别发|暂时不发|\b(?:hold off|hold (?:this|the post|on posting)|on hold|pause|embargo|stop posting|wait to (?:post|publish)|do not (?:post|publish|send)|don['’]t (?:post|publish|send))\b",
        text,
        re.I,
    ):
        return "暂停发布"
    scheduled = re.search(r"(\d{4}-\d\d-\d\d)\s+(\d{1,2}:\d\d)\s+([A-Za-z_/]+)", text)
    if scheduled:
        data = resolve_send_time(dict(date=scheduled[1], time=scheduled[2], tz=scheduled[3]))
        if data and not data["tz_assumed"]:
            return "北京时间 " + data["shanghai_label"]
    if re.search(r"下周|明天|周[一二三四五六日]|排期|next week|tomorrow|scheduled?", text, re.I):
        return "待确认时间"
    if message["files"] or re.search(r"更正|改成|更换|重要|update|correction|replace|\bv\d+\b", text, re.I):
        return "需要确认"
    return ""


def updates(project, channel, thread, messages):
    for m in messages:
        key = f"{channel}:{thread}:{m['ts']}"
        files = [f"{f['name']} · {f['id']} · {f['version']}" for f in m["files"]]
        history = project["discussion"]
        old = next((e for e in reversed(history) if e["key"] == key), None)
        if old and (old["text"], old["files"]) == (m["text"], files):
            continue
        flag = notice(m)
        if old and not flag and (old["files"] != files or old["text"] != m["text"]):
            flag = "需要确认"
        if m["ts"] == thread and not old and flag == "需要确认":
            flag = ""
        event = dict(
            key=key,
            channel=channel,
            thread=thread,
            ts=m["ts"],
            author=m["user_name"],
            text=m["text"],
            files=files,
            flag=flag,
            link=m["permalink"],
        )
        history.append(event)
        if flag == "暂停发布":
            project["hold"] = event
            if project["publications"]:
                project["correction"] = True
        elif flag:
            project["attention"] = event
