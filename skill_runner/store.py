"""运行目录的磁盘布局：每次运行一个目录，元数据、事件记录、上传文件和 Claude 的产出都在里面。

    runs/<run_id>/meta.json      状态与会话 ID（原子写）
    runs/<run_id>/events.jsonl   页面事件，一行一个，只追加；页面重连时从这里回放
    runs/<run_id>/input/         用户上传的文件
    runs/<run_id>/...            其余都是 Claude 的工作目录内容，页面上可下载
    deleted/<run_id>/            删除的对话原样挪到这里（假删除），deleted/deleted.jsonl 记着删了什么
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import stat
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, Iterable

RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
META_FILE = "meta.json"
EVENTS_FILE = "events.jsonl"
INPUT_DIR = "input"
OUTPUT_DIR = "output"
# 页面文件列表里不展示的根目录条目
INTERNAL_FILES = {META_FILE, EVENTS_FILE}
MAX_LISTED_FILES = 2000
CHUNK = 1024 * 1024
DELETED_LOG = "deleted.jsonl"
# 删除记录里最多列这么多个文件；运行目录里装过虚拟环境时文件会很多
MAX_LOGGED_FILES = 500

logger = logging.getLogger(__name__)


class UploadTooLarge(Exception):
    pass


@dataclass
class RunMeta:
    id: str
    skill: str
    title: str
    status: str
    created_at: float
    updated_at: float
    session_id: str | None = None
    error: str | None = None
    harness: str = "codex"
    model: str | None = None  # 用户选择；None 沿用服务器默认
    actual_model: str | None = None  # 运行工具报告的型号，可能是别名解析后的值
    effort: str | None = None  # 页面上 /effort 设的推理强度；None 沿用 CLI 默认
    pinned_at: float | None = None  # 置顶的时间；None = 没置顶
    # 等用户确认时多久没回复就自动按推荐方案继续（秒，0 = 一直等）
    auto_reply_s: int = 0
    # 上一轮结束时在等用户确认（回复末尾带了等待标记），用户或自动回复后清掉
    awaiting_reply: bool = False
    # 到这个时间（epoch 秒）还没回复就自动继续；没有排上自动回复时为 None
    auto_reply_at: float | None = None
    auto_replies: int = 0
    # 谁替用户开的这个对话：空 = Claude 页；"slack:<会话>[:<thread_ts>]" = 翻译服务 Slack 页给这个会话 / thread 配的 agent
    source: str = ""
    # 排队：名额满了时这条消息先存着，有空位自动发出（服务重启后接着排）
    queued_prompt: str | None = None
    queued_at: float | None = None
    # 提问挂太久时进程已关，问题存在这里（qid → questions），回答时作为新消息续接
    detached_questions: dict[str, Any] = field(default_factory=dict)
    # 挂起的消息：agent 干活时发的话先存着，这一轮正常结束后合成一条一起发（{id, text, files, created_at}）
    held: list[dict[str, Any]] = field(default_factory=list)
    # 这一轮没正常结束（停止、出错、服务重启）：挂起的消息不自动发，等用户点发送或发新消息时一起带上
    held_paused: bool = False
    # 第一条真正的消息（带 skill 派发提示）发出去了没有；新建时 False，旧任务没有这个字段按已开始算
    begun: bool = True
    result_ok: bool | None = None
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def safe_filename(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    base = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", base).strip().lstrip(".")
    if len(base) > 120:
        stem, dot, ext = base.rpartition(".")
        base = (stem[: 120 - len(ext) - 1] + "." + ext) if dot and len(ext) <= 10 else base[:120]
    return base or "file"


class RunStore:
    def __init__(self, runs_dir: Path, deleted_dir: Path | None = None):
        self.runs_dir = runs_dir
        # 和 runs/ 平级，list_meta / run_dir 都找不到这里，删掉的对话自然从页面上消失
        self.deleted_dir = deleted_dir or runs_dir.parent / "deleted"
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    # ---- 目录与元数据 ----

    def run_dir(self, run_id: str) -> Path:
        if not RUN_ID_RE.match(run_id):
            raise KeyError(run_id)
        return self.runs_dir / run_id

    def exists(self, run_id: str) -> bool:
        try:
            return (self.run_dir(run_id) / META_FILE).is_file()
        except KeyError:
            return False

    def create(self, skill: str, title: str, harness: str = "codex", auto_reply_s: int = 0,
               model: str | None = None, source: str = "") -> RunMeta:
        now = time.time()
        while True:
            run_id = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-" + secrets.token_hex(3)
            path = self.runs_dir / run_id
            try:
                path.mkdir()
                break
            except FileExistsError:
                continue
        (path / INPUT_DIR).mkdir()
        meta = RunMeta(
            id=run_id, skill=skill, title=title, status="idle", created_at=now, updated_at=now,
            harness=harness, auto_reply_s=auto_reply_s, model=model, source=source, begun=False,
        )
        self.save_meta(meta)
        return meta

    def save_meta(self, meta: RunMeta) -> None:
        path = self.run_dir(meta.id) / META_FILE
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def load_meta(self, run_id: str) -> RunMeta | None:
        try:
            raw = json.loads((self.run_dir(run_id) / META_FILE).read_text(encoding="utf-8"))
        except (KeyError, OSError, ValueError):
            return None
        # 早期保存的会话全部来自 Claude，不能把旧 session_id 交给 Codex 续跑。
        raw.setdefault("harness", "claude")
        fields = RunMeta.__dataclass_fields__
        return RunMeta(**{k: v for k, v in raw.items() if k in fields})

    def list_meta(self) -> list[RunMeta]:
        metas = []
        for child in self.runs_dir.iterdir():
            if child.is_dir() and RUN_ID_RE.match(child.name):
                meta = self.load_meta(child.name)
                if meta is not None:
                    metas.append(meta)
        return sorted(metas, key=lambda m: m.created_at, reverse=True)

    def archive(self, run_id: str, *, reason: str, client_ip: str | None = None) -> dict[str, Any]:
        """假删除：整个运行目录原样挪到 deleted/，再追加一条删除记录。返回这条记录。

        只是同一文件系统上的改名，不复制、不删除任何文件；要找回就挪回 runs/ 再重启服务。
        """
        source = self.run_dir(run_id)
        meta = self.load_meta(run_id)
        manifest = self._file_manifest(source)
        self.deleted_dir.mkdir(parents=True, exist_ok=True)
        target, n = self.deleted_dir / run_id, 0
        while target.exists():
            n += 1
            target = self.deleted_dir / f"{run_id}-{n}"
        record: dict[str, Any] = {
            "deleted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "reason": reason,
            "run_id": run_id,
            "title": meta.title if meta else None,
            "skill": meta.skill if meta else None,
            "harness": meta.harness if meta else None,
            "model": meta.model if meta else None,
            "actual_model": meta.actual_model if meta else None,
            "created_at": meta.created_at if meta else None,
            "status": meta.status if meta else None,
            **manifest,
            "moved_to": str(target),
            "client_ip": client_ip,
        }
        # 先把记录序列化好再挪目录：非 UTF-8 文件名（lone surrogate）写文件时按 \uXXXX 转义，仍是合法 JSON，
        # 序列化出错就在挪目录之前暴露，不会出现「目录已挪走、记录却丢了」
        line = json.dumps(record, ensure_ascii=False)
        os.rename(source, target)
        try:
            with open(self.deleted_dir / DELETED_LOG, "a", encoding="utf-8", errors="backslashreplace") as fh:
                fh.write(line + "\n")
        except (OSError, ValueError):
            # 目录已经挪走了，删除本身算成功；这时服务日志是唯一的备份，整条记录写进去
            logger.exception("deleted run %s but could not append %s; full record: %s", run_id, DELETED_LOG, line.encode("utf-8", "backslashreplace").decode("utf-8"))
        logger.info(
            "deleted run %s (%s) title=%r files=%s bytes=%s -> %s ip=%s",
            run_id, reason, record["title"], manifest["file_count"], manifest["total_bytes"], target, client_ip,
        )
        return record

    def _file_manifest(self, root: Path) -> dict[str, Any]:
        """删除记录里的文件清单：input/ 下是上传的，其余是产出；meta/events 不列。

        遍历顺序：input/，output/，再是其余非隐藏目录，所以记录名额不够时先丢的是杂项。
        隐藏目录（.venv、.git、.cache 之类）和隐藏文件跳过，和 list_files 一致；只记普通文件，
        符号链接和读不了的文件跳过。
        file_count / total_bytes 是挪走的全部普通文件的真实总数（不含被跳过的隐藏目录、meta/events）；
        条目最多记 MAX_LOGGED_FILES 个，超出的只计数不记录，并标 truncated。
        """
        inputs: list[dict[str, Any]] = []
        outputs: list[dict[str, Any]] = []
        count = total = 0

        def walk(top: Path, skip: tuple[str, ...] = ()) -> Iterable[tuple[str, int]]:
            if os.path.islink(top):  # os.walk 会跟进符号链接的顶层目录
                return
            for dirpath, dirnames, filenames in os.walk(top):
                at_root = Path(dirpath) == root
                dirnames[:] = sorted(
                    d for d in dirnames if not d.startswith(".") and not (at_root and d in skip)
                )
                for name in sorted(filenames):
                    if name.startswith(".") or (at_root and name in INTERNAL_FILES):
                        continue
                    full = Path(dirpath) / name
                    try:
                        st = os.lstat(full)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    yield full.relative_to(root).as_posix(), st.st_size

        passes = (
            (root / INPUT_DIR, (), inputs),
            (root / OUTPUT_DIR, (), outputs),
            (root, (INPUT_DIR, OUTPUT_DIR), outputs),
        )
        for top, skip, bucket in passes:
            for rel, size in walk(top, skip):
                count += 1
                total += size
                if len(inputs) + len(outputs) < MAX_LOGGED_FILES:
                    bucket.append({"path": rel, "bytes": size})
        manifest: dict[str, Any] = {
            "inputs": inputs,
            "outputs": outputs,
            "file_count": count,
            "total_bytes": total,
        }
        if count > len(inputs) + len(outputs):
            manifest["truncated"] = True
        return manifest

    # ---- 事件记录 ----

    def append_event(self, run_id: str, event: dict[str, Any]) -> None:
        line = json.dumps(event, ensure_ascii=False) + "\n"
        with open(self.run_dir(run_id) / EVENTS_FILE, "a", encoding="utf-8") as fh:
            fh.write(line)

    def read_events(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        path = self.run_dir(run_id) / EVENTS_FILE
        if not path.is_file():
            return []
        events = []
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    event = json.loads(line)
                except ValueError:
                    # 进程在写一半时被杀会留下残行，跳过即可，不影响其余事件
                    continue
                if event.get("seq", 0) > after_seq:
                    events.append(event)
        return events

    def last_seq(self, run_id: str) -> int:
        events = self.read_events(run_id)
        return max((e.get("seq", 0) for e in events), default=0)

    # ---- 文件 ----

    def save_upload(self, run_id: str, filename: str, src: BinaryIO, max_bytes: int) -> str:
        input_dir = self.run_dir(run_id) / INPUT_DIR
        input_dir.mkdir(exist_ok=True)
        name = safe_filename(filename)
        target = input_dir / name
        stem, suffix = target.stem, target.suffix
        n = 1
        while target.exists():
            target = input_dir / f"{stem}-{n}{suffix}"
            n += 1
        written = 0
        try:
            with open(target, "wb") as out:
                while chunk := src.read(CHUNK):
                    written += len(chunk)
                    if written > max_bytes:
                        raise UploadTooLarge(name)
                    out.write(chunk)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return f"{INPUT_DIR}/{target.name}"

    def list_files(self, run_id: str) -> list[dict[str, Any]]:
        root = self.run_dir(run_id)
        files: list[dict[str, Any]] = []
        for dirpath, dirnames, filenames in os.walk(root):
            # 隐藏目录（.claude、.cache 之类）是工具的内部状态，不是产出
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            rel_dir = Path(dirpath).relative_to(root)
            for name in sorted(filenames):
                if name.startswith(".") or (rel_dir == Path(".") and name in INTERNAL_FILES):
                    continue
                full = Path(dirpath) / name
                try:
                    stat = full.stat()
                except OSError:
                    continue
                files.append({
                    "path": (rel_dir / name).as_posix(),
                    "size": stat.st_size,
                    "mtime": stat.st_mtime,
                })
                if len(files) >= MAX_LISTED_FILES:
                    break
            if len(files) >= MAX_LISTED_FILES:
                break
        return sorted(files, key=lambda f: f["path"])

    def resolve_file(self, run_id: str, rel_path: str) -> Path | None:
        root = Path(os.path.realpath(self.run_dir(run_id)))
        candidate = Path(os.path.realpath(root / rel_path))
        try:
            rel = candidate.relative_to(root)
        except ValueError:
            return None
        if not rel.parts or rel.parts[0] in INTERNAL_FILES or any(p.startswith(".") for p in rel.parts):
            return None
        return candidate if candidate.is_file() else None


def iter_skill_catalog(skills_dir: Path, names: Iterable[str]) -> list[dict[str, Any]]:
    """读 SKILL.md 的 frontmatter：是否装了、简介。agent 名片缺项时拿它兜底。"""
    catalog = []
    for name in names:
        skill_md = skills_dir / name / "SKILL.md"
        description = ""
        available = skill_md.is_file()
        if available:
            try:
                text = skill_md.read_text(encoding="utf-8")
            except OSError:
                text = ""
            match = re.search(r"^description:\s*(.+)$", text, re.MULTILINE)
            if match:
                description = match.group(1).strip().strip("'\"")
        catalog.append({"name": name, "description": description[:400], "available": available})
    return catalog
