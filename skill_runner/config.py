"""skill-runner 配置。全部来自环境变量，服务器上写在 ~/.config/skill-runner/env（权限 600）。"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_SKILLS = ("four-step-translate", "video-bilingual-subber", "podcast-cn-dubber")
# 跑任务用的 harness：Claude Code、Codex 和官方 Antigravity CLI
HARNESSES = ("claude", "codex", "antigravity")

# 沙箱里的 Bash 只能连这些域名：Gemini（字幕转写/翻译）、DashScope 与 OSS（播客 ASR/TTS）、
# YouTube（yt-dlp 下载）。新 skill 要连别的域名时，用 SKILL_RUNNER_ALLOWED_DOMAINS 整体覆盖。
DEFAULT_ALLOWED_DOMAINS = (
    "generativelanguage.googleapis.com",
    "dashscope.aliyuncs.com",
    "*.aliyuncs.com",
    "youtube.com",
    "*.youtube.com",
    "youtu.be",
    "*.googlevideo.com",
    "*.ytimg.com",
)

# 这两个变量一旦存在，Claude Code 就改走 API 计费或第三方网关，不再用订阅额度。
BILLING_OVERRIDE_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")


def _split(value: str | None, sep: str) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(sep) if item.strip())


def _flag(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class Config:
    home: Path
    password: str
    session_secret: bytes
    skills: tuple[str, ...] = DEFAULT_SKILLS
    skills_dir: Path = field(default_factory=lambda: Path.home() / ".claude" / "skills")
    agents_file: Path = field(default_factory=lambda: Path(__file__).with_name("agents.json"))
    # 同时活着的 agent 进程上限（重活算 2 个，见 heavy_skills）。2 GB 内存，一个 Claude 进程约 250–400 MB
    max_active: int = 3
    # 一轮结束后进程留多久等下一句（秒）。不常驻：几秒后就关，下次发消息按会话 ID 续接
    idle_timeout_s: float = 5.0
    # 提问挂着超过这么久没回答，先关进程（问题留在页面上，回答时续接），不白占名额和内存
    question_detach_s: float = 300.0
    # 开新进程前系统可用内存低于这个数（MB）就排队，哪怕名额没满
    min_free_mb: int = 350
    # 跑 ffmpeg / 转写的 skill，一个算 2 个名额
    heavy_skills: tuple[str, ...] = ("video-bilingual-subber", "podcast-cn-dubber")
    max_upload_bytes: int = 1024 * 1024 * 1024
    sandbox: bool = True
    extra_write: tuple[Path, ...] = ()
    allowed_domains: tuple[str, ...] = DEFAULT_ALLOWED_DOMAINS
    unsandboxed_commands: tuple[str, ...] = ()
    model: str | None = None
    claude_bin: str | None = None
    # Claude Code 的配置目录（登录令牌 .credentials.json 在这里）：/status 拿它实时查套餐用量
    claude_home: Path = field(default_factory=lambda: Path.home() / ".claude")
    # Codex：服务器上的 codex CLI；模型不填就用它自己清单里最新的那个
    codex_bin: str = "codex"
    codex_model: str | None = None
    codex_home: Path = field(default_factory=lambda: Path.home() / ".codex")
    # Antigravity：官方 agy CLI；不指定模型时保留其账号默认值
    antigravity_bin: str = "agy"
    antigravity_model: str | None = None
    # 各 harness 共用的 skill 目录；~/.claude/skills 里是指向这里的软链接
    shared_skills_dir: Path = field(default_factory=lambda: Path.home() / ".agents" / "skills")
    cookie_secure: bool = True
    host: str = "127.0.0.1"
    port: int = 18090

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = dict(os.environ if env is None else env)
        home = Path(env.get("SKILL_RUNNER_HOME") or Path.home() / "skill-runner").expanduser()
        password = env.get("SKILL_RUNNER_PASSWORD", "")
        # 默认从口令派生签名密钥：改口令即让所有旧 cookie 失效，不用另外维护一个密钥。
        secret_seed = env.get("SKILL_RUNNER_SECRET") or f"skill-runner-session:{password}"
        skills_dir = env.get("SKILL_RUNNER_SKILLS_DIR")
        agents_file = env.get("SKILL_RUNNER_AGENTS_FILE")
        return cls(
            home=home,
            password=password,
            session_secret=hashlib.sha256(secret_seed.encode("utf-8")).digest(),
            skills=_split(env.get("SKILL_RUNNER_SKILLS"), ",") or DEFAULT_SKILLS,
            skills_dir=Path(skills_dir).expanduser() if skills_dir else Path.home() / ".claude" / "skills",
            agents_file=Path(agents_file).expanduser() if agents_file else Path(__file__).with_name("agents.json"),
            max_active=int(env.get("SKILL_RUNNER_MAX_ACTIVE") or 3),
            idle_timeout_s=float(env.get("SKILL_RUNNER_IDLE_TIMEOUT_S") or 5),
            question_detach_s=float(env.get("SKILL_RUNNER_QUESTION_DETACH_S") or 300),
            min_free_mb=int(env.get("SKILL_RUNNER_MIN_FREE_MB") or 350),
            max_upload_bytes=int(env.get("SKILL_RUNNER_MAX_UPLOAD_MB") or 1024) * 1024 * 1024,
            sandbox=_flag(env.get("SKILL_RUNNER_SANDBOX"), True),
            extra_write=tuple(Path(p).expanduser() for p in _split(env.get("SKILL_RUNNER_EXTRA_WRITE"), os.pathsep)),
            allowed_domains=_split(env.get("SKILL_RUNNER_ALLOWED_DOMAINS"), ",") or DEFAULT_ALLOWED_DOMAINS,
            # Bash 规则里本身带空格和逗号，所以用分号分隔
            unsandboxed_commands=_split(env.get("SKILL_RUNNER_UNSANDBOXED_COMMANDS"), ";"),
            model=env.get("SKILL_RUNNER_MODEL") or None,
            claude_bin=env.get("SKILL_RUNNER_CLAUDE_BIN") or None,
            claude_home=Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser(),
            codex_bin=env.get("SKILL_RUNNER_CODEX_BIN") or "codex",
            codex_model=env.get("SKILL_RUNNER_CODEX_MODEL") or None,
            codex_home=Path(env.get("CODEX_HOME") or Path.home() / ".codex").expanduser(),
            antigravity_bin=env.get("SKILL_RUNNER_ANTIGRAVITY_BIN") or "agy",
            antigravity_model=env.get("SKILL_RUNNER_ANTIGRAVITY_MODEL") or None,
            shared_skills_dir=Path(env.get("SKILL_RUNNER_SHARED_SKILLS_DIR") or Path.home() / ".agents" / "skills").expanduser(),
            cookie_secure=_flag(env.get("SKILL_RUNNER_COOKIE_SECURE"), True),
            host=env.get("SKILL_RUNNER_HOST") or "127.0.0.1",
            port=int(env.get("SKILL_RUNNER_PORT") or 18090),
        )
