"""Bounded local processing of Leaf media, on the project's dialogue clock."""

from __future__ import annotations

import array
import json
import math
import re
import subprocess
import time
import unicodedata
import zipfile

FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,mp3,aac,flac,ogg,avi,mpeg,mpegts,asf,aiff"


def command(args, *, cwd=None, cancelled=lambda: False, limit=7200):
    with subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        deadline = time.monotonic() + limit
        while True:
            try:
                data, _ = process.communicate(timeout=1)
                if process.returncode:
                    raise ValueError(f"{args[0]} 无法读取或处理该文件，请检查格式和剩余空间")
                return data
            except subprocess.TimeoutExpired:
                if cancelled() or time.monotonic() > deadline:
                    process.kill()
                    process.communicate()
                    raise ValueError("已取消或处理超时")


def ff(*args, **kwargs):
    return command(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "1",
            "-protocol_whitelist",
            "file,pipe",
            "-format_whitelist",
            FORMATS,
            *map(str, args),
        ],
        **kwargs,
    )


def probe(path):
    info = json.loads(
        command(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-format_whitelist",
                FORMATS,
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ],
            limit=40,
        )
    )
    streams = info["streams"]
    video = next(
        (s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")),
        {},
    )
    duration = float(video.get("duration") or info["format"].get("duration", 0))
    if not 0 < duration <= 12 * 3600:
        raise ValueError("无法确定时长或超过 12 小时")
    return dict(
        duration=duration,
        width=video.get("width", 0),
        height=video.get("height", 0),
        audio=any(s["codec_type"] == "audio" for s in streams),
    )


def decode(path, cancelled=lambda: False):
    meta = probe(path)
    if path.suffix.lower() == ".mp4" and not meta["width"]:
        raise ValueError("视频缺少画面")
    if path.suffix.lower() == ".mp3" and not meta["audio"]:
        raise ValueError("音频缺少音轨")
    ff("-i", path, "-map", "0:v?", "-map", "0:a?", "-f", "null", "-", cancelled=cancelled)
    return meta


def envelope(path, start, length):
    # 20 ms RMS windows. Decode small windows instead of loading a whole episode.
    raw = ff("-ss", max(0, start), "-t", length, "-i", path, "-vn", "-ac", 1, "-ar", 2000, "-f", "s16le", "-")
    audio = array.array("h", raw)
    return [math.sqrt(sum(v * v for v in audio[i : i + 40]) / 40) for i in range(0, len(audio) - 39, 40)]


def waveform(path, duration):
    # Keep memory bounded even for multi-hour episodes. One value per 100 ms
    # via ffmpeg astats would still be large, so use a fixed-width image.
    raw = ff(
        "-i",
        path,
        "-filter_complex",
        "[0:a:0]aresample=2000,aformat=channel_layouts=mono,showwavespic=s=220x64:colors=white:scale=sqrt:filter=peak,format=gray[pic]",
        "-map",
        "[pic]",
        "-frames:v",
        1,
        "-f",
        "rawvideo",
        "-",
    )
    return [sum(v > 0 for v in raw[i::220]) for i in range(220)]


def align(ref, target, duration, other_duration):
    """Three independent correlations. Never apply a global shift on conflicting anchors."""
    # Use the overlap window when the later upload omits an intro.
    trim = max(0, duration - other_duration) if duration - other_duration > 0.15 else 0
    length = min(7, min(duration, other_duration) / 3)
    points = []
    for start in (trim, (duration + trim - length) / 2, duration - length):
        start = round(start, 2)
        base = max(0, start - 60)
        x = envelope(ref, start, length)
        y = envelope(target, base, min(120 + length, other_duration - base)) if base < other_duration else []
        n = len(x)
        if n < 25 or len(y) < n - 2 or max(x) < 60:
            points.append(dict(at=start, offset=None, score=0))
            continue
        y.extend([0, 0])
        avg = sum(x) / n
        x = [v - avg for v in x]
        xx = sum(v * v for v in x)

        def score(j):
            window = y[j : j + n]
            yy = sum(v * v for v in window) - sum(window) ** 2 / n
            return sum(a * b for a, b in zip(x, window)) / math.sqrt(max(1, xx * yy))

        scores = [(score(j), j) for j in range(len(y) - n + 1)]
        best, j = max(scores)
        rival = max((s for s, k in scores if abs(j - k) > 10), default=0)
        offset = round(base + j / 50 - start, 2) if best >= 0.82 and best - rival >= 0.055 else None
        points.append(dict(at=start, offset=offset, score=round(best, 3)))
    shifts = [p["offset"] for p in points if p["offset"] is not None]
    ok = len(shifts) == 3 and max(shifts) - min(shifts) <= 0.06
    return dict(points=points, offset=sorted(shifts)[1] if ok else None)


def check(rows, duration, offset=0):
    if not rows:
        raise ValueError("没有可用台词，请确认是否需要翻译画面文字")
    end = 0
    for index, row in enumerate(rows, 1):
        a, b = row["start"] + offset, row["end"] + offset
        if not (round(end, 3) <= round(a, 3) < round(b, 3) <= round(duration, 3)):
            raise ValueError(f"第 {index} 句时间重叠或越界，请校时")
        if not row["zh"].strip():
            raise ValueError(f"第 {index} 句缺译文")
        end = b


def stamp(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def verify_srt(path, duration):
    last = 0
    if path.stat().st_size > 10000000:
        raise ValueError("字幕过大")
    blocks = re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip())
    for i, block in enumerate(blocks, 1):
        match = re.fullmatch(
            r"\d+\s+(\d{2}):([0-5]\d):([0-5]\d)[,.](\d{3}) --> (\d{2}):([0-5]\d):([0-5]\d)[,.](\d{3})\n(.+)",
            block,
            re.S,
        )
        if not match or not match[9].strip():
            raise ValueError(f"字幕第 {i} 条格式错误")

        def seconds(j):
            return sum(int(match[j + k]) * unit for k, unit in enumerate((3600, 60, 1, 0.001)))

        a, b = seconds(1), seconds(5)
        if not last <= a < b <= duration + 0.0005:
            raise ValueError(f"字幕第 {i} 条时间重叠或越界")
        last = b


def display(row):
    text = (row.get("screen") or row["zh"]).strip()
    if re.search(r"[{}<>\\]", text):
        raise ValueError("上屏文字含字幕控制字符，请改用全角")
    if row.get("screen"):
        protected = re.compile(r"[A-Za-z]+(?: [A-Za-z0-9]+)*|\d+(?:[.,]\d+)*[％%]?")
        if protected.findall(row["zh"]) != protected.findall(text):
            raise ValueError("上屏稿的型号、数字或单位与全文不一致")
    lines = text.splitlines()
    if len(lines) > 2 or any(
        sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in line) > 46 for line in lines
    ):
        raise ValueError(f"{stamp(row['start'])} 字幕过长，请断行、拆句或填写上屏稿，全文会保留")
    return text


def render(folder, src, rows, options, cancelled=lambda: False, dialogue=None):
    folder.mkdir(exist_ok=True, parents=True)
    start, end, offset = (options[k] for k in ("start", "end", "offset"))
    length = round(end - start, 3)
    selected = [
        dict(r, start=max(0, r["start"] - start), end=min(length, r["end"] - start))
        for r in rows
        if r["start"] < end and r["end"] > start
    ]
    check(selected, length)
    srt = folder / "中文.srt"
    srt.write_text(
        "\n\n".join(
            f"{i}\n{stamp(r['start'])} --> {stamp(r['end'])}\n{display(r)}" for i, r in enumerate(selected, 1)
        )
        + "\n",
        encoding="utf-8",
    )
    verify_srt(srt, length)
    for name, bilingual in [("中英稿.txt", True), ("录制稿.txt", False)]:
        (folder / name).write_text(
            "\n\n".join(
                f"{stamp(r['start'])} {r.get('speaker', '')}\n"
                + (r.get("en", "") + "\n" if bilingual else "")
                + r["zh"]
                for r in selected
            ),
            encoding="utf-8",
        )
    (folder / "文案.txt").write_text(options["title"] + "\n" + options["body"], encoding="utf-8")
    files = ["中文.srt", "中英稿.txt", "录制稿.txt", "文案.txt"]
    kind = options["kind"]
    if kind in ("audio", "video"):
        out = "片段.mp3" if kind == "audio" else "字幕.mp4"
        args = (
            ["-vn", "-c:a", "libmp3lame"]
            if kind == "audio"
            else [
                "-vf",
                f"subtitles=中文.srt:force_style='Fontsize={options['font']},MarginV={options['margin']},Outline=1,Alignment=2'",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
            ]
        )
        ff(
            "-y",
            "-ss",
            start + offset,
            "-i",
            src.resolve(),
            *(
                [
                    "-ss",
                    start,
                    "-protocol_whitelist",
                    "file,pipe",
                    "-format_whitelist",
                    FORMATS,
                    "-i",
                    dialogue.resolve(),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                ]
                if dialogue
                else []
            ),
            "-t",
            length,
            *args,
            out,
            cwd=folder,
            cancelled=cancelled,
        )
        info = decode(folder / out, cancelled)
        verify_srt(srt, info["duration"])
        if abs(info["duration"] - length) > 0.25:
            raise ValueError("导出片段时长不符")
        files.append(out)
    return files


def bundle(folder, files):
    with zipfile.ZipFile(folder / "成品.zip", "w") as package:
        for f in files:
            if not (folder / f).stat().st_size:
                raise ValueError("缺少成品 " + f)
            package.write(folder / f, f)
    return files + ["成品.zip"]
