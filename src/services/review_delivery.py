"""Version-aware hand-off. The source, a human edition and the user's posting decision are independent."""

from __future__ import annotations

import hashlib
import io
import re
import stat
import time
import zipfile
import zlib
from collections import Counter, defaultdict
from datetime import datetime

from src.core.file_utils import read_json, write_json_atomic
from src.services import proof_state, social_intake
from src.services.post_drafts import DRAFT_ID_RE, FILE_ID_RE, current_translation, slack_draft_id
from src.services.proof_guard import defects, urls
from src.services.review_actions import Conflict
from src.services.social_intake import digest
from src.services.social_reports import ZONE

_NUMBERING = re.compile(r"(?m)^[ \t]*[（(*]?\d{1,2}/(?:\d{1,2})?[.)*）:]?[ \t]+")
_MIRROR = re.compile(
    r"""(?<![\w@./-])(?P<label>(?:https?://)?[A-Za-z0-9._%+@-]+\.[A-Za-z]{2,}(?:[/?#][^\s<>()（），“”。！？]*)?)"""
    r"[ \t]+[（(](?P<url>(?:https?://|mailto:)[^\s<>()（）]+)[)）]"
)
_MONTHS = "january february march april may june july august september october november december".split()
_NEXT = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(?:of\s+)?next year\b", re.I)
_TOKEN = re.compile(r"https?://[^\s<>()（），“”。！？]+|(?<![\w.-])\d+(?:[.,]\d+)*(?!\w|\.\d)")


def clean(source, body, ts):
    """Only collapse identical labels. Never shorten a query string or infer a year from today's date."""
    def replace(m):
        label, url = m["label"], m["url"]
        if url.startswith("mailto:"):
            return label if label == url[7:] else m[0]
        return url if label in (url, url.split("://", 1)[1]) else m[0]

    text = _MIRROR.sub(replace, body)
    months = _NEXT.findall(source)
    if len(months) == 1 and text.count("明年") == 1:
        month = _MONTHS.index(months[0].lower()) + 1
        year = datetime.fromtimestamp(float(ts), ZONE).year + 1
        text = re.sub(rf" *明年\s*0?{month}\s*月", f" {year} 年 {month} 月", text).lstrip()
    return text


def literal_change(old, source):
    """Apply a unique literal correction in place. Leave semantic rewrites to the translator."""
    if (not old.get("body") or old.get("state") not in ("ready", "done") or old.get("suggestion")
            or old.get("revising") or old.get("revision") or not old.get("source") or not source
            or proof_state.status(old) in ("pending", "error", "decision")):
        return None
    before = old["source"]
    def template(text):
        return _TOKEN.sub(lambda m: "{url}" if "://" in m[0] else "{n}", text)

    body, title = old["body"], old["title"]
    if template(before) != template(source):
        # A removed standalone URL must not be reintroduced by the old saved draft.
        removed = list((Counter(urls(before)) - Counter(urls(source))).elements())
        if (len(removed) != 1 or before.count(removed[0]) != 1 or body.count(removed[0]) != 1 or
                " ".join(before.replace(removed[0], "").split()) != " ".join(source.split())):
            return None
        target = re.escape(removed[0])
        body = re.sub(rf"[ \t]*[（(]{target}[)）]|[ \t]*{target}", "", body)
        body = re.sub(r"\n{3,}", "\n\n", body).strip()
        if not body or removed[0] in title:
            return None
        return title, body
    edits = [(a, b) for a, b in zip(_TOKEN.findall(before), _TOKEN.findall(source), strict=True) if a != b]
    if not edits or len(edits) > 8:
        return None
    for a, b in edits:
        if _TOKEN.findall(before).count(a) != 1 or b in _TOKEN.findall(before):
            return None
        if a.startswith(("https://", "http://")):
            if urls(body).count(a) != 1 or a in title or body.count(a) != 1:
                return None
            body = body.replace(a, b)
        else:
            # Do not rewrite digits inside product names, other amounts, dates in links or handles.
            pattern = r"(?<![0-9a-zA-Z_.])(?<!\d,)" + re.escape(a) + r"(?![0-9a-zA-Z_]|[.,]\d)"
            if (len(re.findall(pattern, body)) != 1 or len(re.findall(pattern, title)) > 1
                    or any(a in url for url in urls(body + " " + title))):
                return None
            body, title = (re.sub(pattern, lambda _: b, text) for text in (body, title))
    return title, body


def remember(desk, old, new):
    """Preserve the exact earlier copy, including deliberate deletions, independently of proof undo."""
    if not old.get("body") or not (old.get("social") or {}).get("completeOnly"):
        return
    if not old.get("manual") and new.get("manual") and old.get("state") in ("ready", "done"):
        new["manualBase"] = dict(source=old["source"], body=old["body"])
    if all(new.get(k) == old.get(k) for k in ("title", "body")):
        return
    if not old.get("manual") and old.get("state") not in ("ready", "done"):
        return
    version = {k: old.get(k) for k in ("id", "title", "body", "source", "manual", "version", "draft_id")}
    folder = desk.path / "editions" / old["id"]
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    file = folder / (digest(version) + ".json")
    if not file.exists():
        write_json_atomic(file, version, indent=None)
    new["previousEdition"] = {k: version[k] for k in ("title", "body", "manual")}
    new["aliases"] = list(dict.fromkeys([old["title"], *old.get("aliases", [])]))[:12]


def merge_paragraphs(row, translated):
    """Only lift a changed paragraph if the human left that exact paragraph untouched."""
    base = row.get("manualBase")
    if not base or not row.get("manual") or row.get("revision") or not row.get("social", {}).get("completeOnly"):
        return
    split = lambda text: [p.strip() for p in re.split(r"\n\s*\n", text.strip())]
    prior, source = split(base["source"]), split(row["source"])
    original, latest = split(base["body"]), split(translated)
    count = len(prior)
    if count < 2 or any(len(parts) != count or len(set(parts)) != count for parts in (prior, source, original, latest)):
        return
    if set(prior) & {p for i, p in enumerate(source) if p != prior[i]}:
        return
    paragraphs = re.split(r"(\n\s*\n)", row["body"])
    lines = paragraphs[::2]
    if len(lines) < count or any(not p.lstrip().startswith("#") for p in lines[count:]):
        return
    fixes = []
    for i in range(count):
        if prior[i] == source[i]:
            continue
        if lines[i].strip() != original[i] or original[i] == latest[i]:
            return
        fixes.append(i)
    if not fixes or count == len(fixes):
        return
    for i in fixes:
        paragraphs[2 * i] = latest[i]
        original[i] = latest[i]
    merged = "".join(paragraphs)
    if defects(row["source"], translated, merged, row["title"]):
        return
    return dict(body=merged, manualBase=dict(source=row["source"], body="\n\n".join(original)),
                formattingNote="已按 Slack 更新第 " + "、".join(str(i + 1) for i in fixes) + " 段，保留你的其他修改")


def _normalized(text):
    return " ".join(_NUMBERING.sub("", text).split())


def _candidate(doc):
    s = doc.get("state") or {}
    original = s.get("originalText")
    current = next((v for v in s.get("versions") or [] if isinstance(v, dict) and
                    v.get("id") == s.get("currentVersionId")), None)
    if (not current or not isinstance(original, str) or not original.strip()
            or doc.get("status") in ("completed", "done") or doc.get("sent_at")
            or (doc.get("extraction") or {}).get("has_post") is False):
        return None
    body = current_translation(s).strip()
    title = s.get("selectedTitle") or ""
    if not body or not isinstance(title, str):
        return None
    title_only = bool(doc.get("auto") and current.get("type") != "manual")
    if title_only:
        if not title.strip() or s.get("pickedTitle") != title:
            return None
        body = ""
    return dict(id=doc["id"], source=_normalized(original), title=title.strip(), body=body, titleOnly=title_only,
                stamp=digest([doc["id"], original, body, title]), at=doc.get("updated_at") or 0)


def _index(desk):
    """Refresh only changed draft files. No Slack reparse, model call or mutation of the post library."""
    root = getattr(desk.drafts, "root", None)
    cache, docs, independent = {}, {}, defaultdict(list)
    for p in root.glob("*.json") if root else ():
        if not DRAFT_ID_RE.fullmatch(p.stem) or p.is_symlink():
            continue
        try:
            info = p.stat()
            stamp = info.st_ino, info.st_size, info.st_mtime_ns
            old = desk.post_cache.get(p.stem)
            if old and old[0] == stamp:
                entry = old[1]
            else:
                doc = read_json(p)
                entry = _candidate(doc) if doc.get("id") == p.stem else None
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            continue
        cache[p.stem] = stamp, entry
        if entry:
            docs[p.stem] = entry
            if p.stem.startswith("m_"):
                independent[entry["source"]].append(entry)
    desk.post_cache = cache
    return docs, independent


def screens(desk, row):
    current = desk.inbox.db.social_current(row["cid"], row["ts"]) or {}
    return current.get("screensByOwner", [])


def _verified(desk, row, records):
    """Optional, scoped receipt transcription. Never infer publication or a title from candidate order."""
    receipt = records.get(row["id"])
    if (not receipt or receipt.get("source") != digest(row["source"])
            or receipt.get("file") not in {x["id"] for x in screens(desk, row)}):
        return {}
    return receipt


def sync(desk, allowed, only=None):
    """Import an unambiguous selected post once, including edits made while Slack stayed unchanged."""
    if not desk.complete_only:
        return
    with desk.lock:
        rows = [r for r in desk.rows.values() if r["cid"] in allowed and (r.get("social") or {}).get("completeOnly")]
        if not rows:
            return
        docs, independent = _index(desk)
        unique = Counter(_normalized(r["source"]) for r in rows if r.get("source"))
        file = desk.path / "delivery" / "verified.json"
        records = read_json(file) if file.is_file() else {}
        for r in rows:
            if (only and only != r["id"] or r["state"] not in ("ready", "done", "working")
                    or r.get("blocked") or not r.get("source") or r.get("suggestion")
                    or r.get("revision") or r.get("revising") or r.get("failed") or r.get("extract")):
                continue
            original = _normalized(r["source"])
            verified = _verified(desk, r, records)
            exact = slack_draft_id(r["cid"], r["ts"])
            doc = docs.get(exact)
            if doc and doc["source"] != original:
                doc = None
            if not doc and verified.get("draft"):
                ref = docs.get(verified["draft"])
                if (ref and ref["id"].startswith("m_") and digest(ref["source"]) == verified.get("draftSource")):
                    doc = ref
            if not doc and len(original) >= 80 and unique[original] == 1 and len(independent[original]) == 1:
                doc = independent[original][0]
            if not doc and verified.get("body"):
                doc = dict(id="", body=verified["body"], title=verified["title"], stamp=digest(verified), at=0)
            previous = r.get("postEdition") or {}
            fields = {}
            if doc and previous.get("stamp") != doc["stamp"]:
                if doc.get("titleOnly") and (not r.get("body") or r["state"] not in ("ready", "done")
                        or proof_state.status(r) in ("pending", "error", "decision")):
                    continue
                # Only re-import edits to a bound edition if the saved Slack source is still current.
                if ((not previous and not r.get("manual")) or
                        (previous and previous["id"] == doc["id"] and previous["source"] == digest(r["source"])
                         and doc["at"] > r.get("deskEditedAt", 0) and doc["at"] >= previous["at"])):
                    if not desk.inbox.db.social_current(r["cid"], r["ts"]):
                        continue
                    # A post save writes the whole document even when only one field changed.
                    # Compare its raw fields with the last imported post, not the rendered copy.
                    fingerprints = {k: digest(doc[k]) for k in ("title", "body")}
                    last = previous.get("fields", {})
                    title = doc["title"] or verified.get("title") or r["title"]
                    body = doc["body"] or r["body"]
                    if fingerprints["title"] == last.get("title"):
                        title = r["title"]
                    if fingerprints["body"] == last.get("body"):
                        body = r["body"]
                    combined = (bool(doc["title"]) and title != doc["title"]) or (
                        body != clean(r["source"], doc["body"], r["ts"]) and body != doc["body"])
                    fields = proof_state.reset_by_user() | dict(
                        title=title, body=body, draft_id=doc["id"], manual=True,
                        postEdition=dict(stamp=doc["stamp"], source=digest(r["source"]), id=doc["id"],
                                         at=doc["at"], receipt=verified.get("file", ""), fields=fingerprints),
                        reason="已对齐帖子页保存稿" if doc["id"] else "已按回图核对文案",
                        progress="保留编辑稿", state="ready", copied_at=None, warnings=[],
                        deliveryOrigin="已选标题 · 保留正文" if doc.get("titleOnly") else "合并两处手改" if combined else "",
                        formattingNote="",
                    )
            text = fields.get("body", r.get("body", ""))
            if text and (fields or r["state"] in ("ready", "done") and proof_state.status(r) != "pending"):
                corrected = clean(r["source"], text, r["ts"])
                if corrected != text:
                    fields.update(body=corrected, formattingNote="已按原文校正日期或合并重复地址")
            if fields:
                desk._save(r, **fields)


def pack_stamp(row):
    """A reviewed media package can survive a caption edit, but not a source replacement."""
    s = row["social"]
    return digest([row["source"], s.get("material"), s.get("mediaStamp"), s.get("asset"),
                   s.get("imageIds"), s.get("videoIds")])


def _pack(row, *, detail=False):
    data = row.get("deliveryPack")
    social = row["social"]
    if (not data or not social.get("historyOnly") or social.get("missingFiles") or row.get("blocked")
            or data.get("source") != pack_stamp(row) or not re.fullmatch(r"[a-f0-9]{64}", data.get("sha", ""))
            or data.get("kind") not in ("subtitle", "pictures")
            or not isinstance(data.get("count"), int) or not 1 <= data["count"] <= 100):
        return None
    result = {k: data[k] for k in ("sha", "kind", "count")}
    if data["kind"] == "pictures":
        # Only explicit, complete groups can pair individual pictures to copy.
        # Older archives still support the original whole-package download.
        counts = data.get("pictureCounts")
        if (isinstance(counts, list) and counts and all(type(n) is int and n > 0 for n in counts)
                and sum(counts) == data["count"]):
            positions = iter(map(str, range(1, data["count"] + 1)))
            result["sets"] = [[next(positions) for _ in range(n)] for n in counts]
        return result
    sets = data.get("sets")
    if sets and all(isinstance(group, list) and group for group in sets):
        clips = [fid for group in sets for fid in group]
        if (len(clips) == data["count"] and len(set(clips)) == len(clips)
                and set(clips) == set(social.get("videoIds") or [social.get("asset")])):
            result["sets"] = sets
            cuts = data.get("cuts") or {}
            if detail and cuts:
                result["cuts"] = {fid: cuts[fid] for fid in clips if fid in cuts and FILE_ID_RE.fullmatch(fid)}
            if clips and all(fid in cuts for fid in clips):
                result["readyClips"] = len(clips)
    return result


def _pack_file(desk, sha, suffix):
    if not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise ValueError("invalid package")
    root = desk.path.resolve(strict=True)
    path = root / "delivery" / "packs" / (sha + suffix)
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("invalid path")
    return path


def _mp4_digest(path):
    """Verify the bytes on each request, including a seek to an existing clip.

    A same-length replacement can share both file timestamps with the previous
    rendition. Streaming bounds memory without trusting a stale digest.
    """
    h = hashlib.sha256()
    with path.open("rb") as stream:
        if stream.read(8)[4:] != b"ftyp":
            raise ValueError("invalid video")
        stream.seek(0)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def clip_path(desk, sha, size):
    path = _pack_file(desk, sha, ".mp4")
    st = path.stat()
    if not 0 < st.st_size <= 300 * 1024 ** 2 or st.st_size != size:
        raise ValueError("invalid video size")
    if _mp4_digest(path) != sha:
        raise ValueError("inconsistent video")
    return path


def pack_bytes(desk, sha):
    path = _pack_file(desk, sha, ".zip")
    limit = 40 * 1024 * 1024
    if path.stat().st_size > limit:
        raise ValueError("too large")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit or not data.startswith(b"PK\x03\x04") or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("inconsistent package")
    return data


def pack_picture(desk, pack, position):
    """Read one numbered image in the verified archive's order, without extracting any paths."""
    if (pack.get("kind") != "pictures" or not pack.get("sets")
            or not 1 <= position <= pack["count"]):
        raise ValueError("unmatched picture")
    data = pack_bytes(desk, pack["sha"])
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) != pack["count"] or len(set(archive.namelist())) != len(members):
                raise ValueError("wrong picture count")
            entry = members[position - 1]
            if (not re.fullmatch(r"[^/\\:\x00-\x1f]+\.(?:png|jpg|jpeg)", entry.filename, re.I)
                    or stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or not 0 < entry.file_size <= 16 * 1024 ** 2):
                raise ValueError("invalid picture entry")
            image = archive.read(entry)
    except (zipfile.BadZipFile, EOFError, zlib.error) as exc:
        raise ValueError("damaged archive") from exc
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return image, "image/png"
    if image.startswith(b"\xff\xd8\xff"):
        return image, "image/jpeg"
    raise ValueError("invalid picture format")


def info(row, shots, *, detail=False):
    source = row["source"]
    post = row.get("postEdition") or {}
    pack = _pack(row, detail=detail)
    return dict(screens=shots, imageCount=len(row["social"].get("imageIds", [])),
                **({"collection": "social"} if row["social"].get("historyOnly") and row["social"].get("mediaPicks") else {}),
                **({"pack": pack} if pack else {}),
                titleStamp=digest(row["title"]), bodyStamp=digest(row["body"]),
                mediaStamp=row["social"].get("mediaStamp", ""),
                origin=row.get("deliveryOrigin") or ("帖子页保存稿" if post.get("id") else
                    "回图核对稿" if post.get("receipt") else "手改稿" if row.get("manual") else "已润色"),
                note=row.get("formattingNote", ""), aliases=row.get("aliases", []),
                original=source[:600], changedAt=row.get("deskEditedAt") or post.get("at"),
                extraLinks=[url for url in urls(source) if url not in urls(row["body"])] if row.get("manual") else [])


def workspace(desk, allowed):
    """Screenshots are evidence in a separate view, never a posting flag or part of a copy version."""
    with desk.lock:
        rows = [r for r in desk.rows.values() if r["cid"] in allowed and (r.get("social") or {}).get("completeOnly")
                and r.get("parked") != "内部讨论，无需翻译为帖子"]
    active = {c: desk.inbox.db.social_active(c) for c in {r["cid"] for r in rows}}
    folder = desk.path / "delivery"
    def supplement(name, default):
        path = folder / (name + ".json")
        return read_json(path) if path.is_file() else default

    return dict(owner=digest(desk.path.name), supplements=supplement("article-supplements", []),
                headings=supplement("article-titles", {}), posts={
        r["id"]: info(r, active[r["cid"]].get(r["ts"], {}).get("screensByOwner", [])) for r in rows
    })


def returned(raw, owner):
    return [dict(id=f["id"], at=float(m["ts"])) for m in raw if owner and m.get("user") == owner
            for f in social_intake.files(m) if FILE_ID_RE.fullmatch(f["id"])
            and (f.get("mimetype") or "").startswith("image/") and f.get("mode") != "tombstone"
            and f.get("file_access") not in ("deleted", "file_not_found", "check_file_info")][-12:]


def usage(desk, keys):
    with desk.lock:
        path = desk.path / "delivery" / "usage.json"
        progress = read_json(path) if path.is_file() else {}
        return {k: v for k, v in progress.items() if k in keys}


def record(desk, keys, *, owner, key, platform, step, stamp):
    """A private checklist. Never mutate the draft, posting decision or Slack conversation."""
    if owner != digest(desk.path.name):
        raise Conflict("工作台账号已切换，请刷新后重试")
    if key not in keys:
        raise KeyError(key)
    with desk.lock:
        path = desk.path / "delivery" / "usage.json"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        progress = read_json(path) if path.is_file() else {}
        steps = progress.setdefault(key, {}).setdefault(platform, {})
        if stamp:
            steps[step] = dict(stamp=stamp, at=time.time())
        else:
            steps.pop(step, None)
        write_json_atomic(path, progress, indent=None)
        return progress[key]
