"""/status 的原生信息：Claude 套餐用量的记录与显示、Codex app-server 查询、agy 本地指令（全用假的 CLI）。"""

import json
import sys
import time

from skill_runner.native import Natives

from skill_runner_fakes import make_config


def _script(path, body):
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


FAKE_CLAUDE = r'''
import json, sys
if "--version" in sys.argv:
    print("2.1.310 (Claude Code)")
elif sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro",
                      "orgName": "Me's Organization", "email": "me@example.com"}))
'''
SESSION = {"session_id": "sess-1", "cwd": "/runs/r1", "model": "claude-opus-5-5"}


async def test_claude_status_mirrors_the_interactive_fields_and_remembers_usage(tmp_path):
    config = make_config(tmp_path, claude_bin=str(_script(tmp_path / "claude", FAKE_CLAUDE)))
    natives = Natives(config)
    lines = await natives.status_lines("claude", SESSION)
    # 没有登录令牌：实时查不了，退回快照并说明
    assert lines == ["Version: 2.1.310", "Session ID: sess-1", "cwd: /runs/r1", "Login method: Claude Pro Account",
                     "Organization: Me's Organization", "Email: me@example.com", "Model: claude-opus-5-5",
                     "(live usage unavailable: not logged in with a Claude account; showing the last recorded numbers)",
                     "Usage: no data yet (appears after the first turn)"]

    reset = time.time() + 3600
    natives.observe("claude", {"type": "limits", "windows": {
        "five_hour": {"utilization": 0.28, "resetsAt": reset}, "seven_day": {"utilization": 0.43, "resetsAt": reset}}})
    natives.observe("codex", {"type": "limits", "windows": {"five_hour": {"utilization": 0.99}}})  # 别的 harness 不记
    lines = (await Natives(config).status_lines("claude"))[-3:]  # 重启后也读得到
    assert lines[0].startswith("Current session: 28% used · resets ")
    assert lines[1].startswith("Current week (all models): 43% used")
    assert lines[2].startswith("(usage as of the last turn")


class _UsageServer:
    """假的 /api/oauth/usage：记下请求头，按 status 回答。"""

    def __init__(self, monkeypatch, status=200, body=None):
        import http.server
        import threading

        # 本机假服务不走代理（跑测试的 shell 可能带 HTTP_PROXY）
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.delenv(name, raising=False)
        outer = self
        self.headers = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.headers.append({k.lower(): v for k, v in self.headers.items()})
                payload = json.dumps(body or {}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/oauth/usage"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _login(config, expires_in_s=3600):
    config.claude_home.mkdir(parents=True, exist_ok=True)
    (config.claude_home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
        "accessToken": "tok-123", "refreshToken": "r", "expiresAt": int((time.time() + expires_in_s) * 1000)}}))


LIVE_BODY = {
    "five_hour": {"utilization": 8.0, "utilization_precise": 7.8, "resets_at": "2026-12-06T22:29:59.830800+00:00"},
    "seven_day": {"utilization": 29.0, "resets_at": "2026-12-08T20:59:59+00:00"},
    "seven_day_opus": None, "extra_usage": {"is_enabled": False},
}


async def test_claude_usage_is_live_like_the_interactive_status(tmp_path, monkeypatch):
    config = make_config(tmp_path, claude_bin=str(_script(tmp_path / "claude", FAKE_CLAUDE)))
    _login(config)
    server = _UsageServer(monkeypatch, body=LIVE_BODY)
    monkeypatch.setattr("skill_runner.native.CLAUDE_USAGE_URL", server.url)
    try:
        natives = Natives(config)
        natives.observe("claude", {"type": "limits", "windows": {"five_hour": {"utilization": 0.05}}})  # 旧快照
        lines = (await natives.status_lines("claude", SESSION))[-2:]
    finally:
        server.close()
    assert lines[0].startswith("Current session: 8% used · resets ")
    assert lines[1].startswith("Current week (all models): 29% used · resets ")
    assert server.headers[0]["authorization"] == "Bearer tok-123"
    assert server.headers[0]["anthropic-beta"] == "oauth-2025-04-20"
    # 实时数顺手写进快照，之后查不到时退回的也是它
    saved = json.loads(natives.limits_file.read_text())["windows"]
    assert round(saved["five_hour"]["utilization"], 3) == 0.078 and "seven_day" in saved


async def test_claude_usage_falls_back_to_snapshot_without_leaking_the_token(tmp_path, monkeypatch):
    config = make_config(tmp_path, claude_bin=str(_script(tmp_path / "claude", FAKE_CLAUDE)))
    _login(config)
    server = _UsageServer(monkeypatch, status=401, body={"error": "nope"})
    monkeypatch.setattr("skill_runner.native.CLAUDE_USAGE_URL", server.url)
    try:
        natives = Natives(config)
        natives.observe("claude", {"type": "limits", "windows": {"five_hour": {"utilization": 0.05}}})
        lines = await natives.status_lines("claude", SESSION)
    finally:
        server.close()
    assert "(live usage unavailable: HTTP 401; showing the last recorded numbers)" in lines
    assert any(line.startswith("Current session: 5% used") for line in lines)
    assert not any("tok-123" in line for line in lines)


async def test_claude_usage_skips_the_request_when_the_token_expired(tmp_path, monkeypatch):
    config = make_config(tmp_path, claude_bin=str(_script(tmp_path / "claude", FAKE_CLAUDE)))
    _login(config, expires_in_s=-60)
    server = _UsageServer(monkeypatch, body=LIVE_BODY)
    monkeypatch.setattr("skill_runner.native.CLAUDE_USAGE_URL", server.url)
    try:
        lines = await Natives(config).status_lines("claude", SESSION)
    finally:
        server.close()
    assert server.headers == []
    assert lines[-2].startswith("(live usage unavailable: login token expired")


async def test_codex_account_and_limits_come_from_app_server(tmp_path):
    fake = _script(tmp_path / "codex", r'''
import json, sys
answers = {
    "initialize": {"userAgent": "skill-runner/0.164.0 (Ubuntu)"},
    "account/read": {"account": {"type": "chatgpt", "planType": "pro"}},
    "account/rateLimits/read": {"rateLimits": {
        "primary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": None},
        "secondary": {"usedPercent": 99, "windowDurationMins": 10080, "resetsAt": None},
        "credits": {"hasCredits": True, "unlimited": False, "balance": "2237.8921960000"}}},
}
for line in sys.stdin:
    message = json.loads(line)
    if "id" in message:
        print(json.dumps({"id": message["id"], "result": answers[message["method"]]}), flush=True)
''')
    lines = await Natives(make_config(tmp_path, codex_bin=str(fake))).status_lines("codex", SESSION)
    assert lines == ["Version: 0.164.0", "Model: claude-opus-5-5", "Directory: /runs/r1", "Account: ChatGPT (Plan: Pro)",
                     "Session: sess-1", "5h limit: 12% used", "Weekly limit: 99% used", "Credits: 2237.89"]


async def test_agy_local_command_output_and_errors(tmp_path):
    response = "Gemini Models\tWeekly Limit Remaining\t99%\t2026-11-29T10:51:11Z\n"
    fake = _script(tmp_path / "agy", f'''
import json, sys
if "--version" in sys.argv:
    print("1.5.9")
elif any(a == "-p=/usage" for a in sys.argv):
    print(json.dumps({{"status": "SUCCESS", "response": {response!r}}}))
else:
    print(json.dumps({{"status": "ERROR", "response": "", "error": "unknown command"}}))
''')
    natives = Natives(make_config(tmp_path, antigravity_bin=str(fake)))
    assert natives.is_local("antigravity", " /usage ") and not natives.is_local("claude", "/usage")
    assert not natives.is_local("antigravity", "/status") and not natives.is_local("antigravity", "翻译这篇")
    [line] = await natives.agy_local(tmp_path, "/usage")
    assert line.startswith("Gemini Models Weekly Limit Remaining 99% ") and line.endswith(" 重置")
    assert await natives.agy_local(tmp_path, "/credits") == ["unknown command"]
    status = await natives.status_lines("antigravity")
    assert status[0] == "Version: 1.5.9" and status[-1].startswith("Gemini Models")


async def test_a_broken_cli_does_not_break_status(tmp_path):
    lines = await Natives(make_config(tmp_path, codex_bin=str(tmp_path / "missing"))).status_lines("codex")
    assert lines[0].startswith("原生信息读不到")
    assert json.dumps(lines)  # 能放进事件


FAKE_CLAUDE_PRINT = r'''
import json, sys, pathlib
args = sys.argv[1:]
if "--version" in args:
    print("2.1.334 (Claude Code)")
elif args[:1] == ["-p"]:
    pathlib.Path("args.json").write_text(json.dumps(args))
    if "--fork-session" in args:
        home = pathlib.Path(__import__("os").environ["FAKE_CLAUDE_HOME"])
        slug = "".join(c if c.isalnum() else "-" for c in str(pathlib.Path.cwd()))
        (home / "projects" / slug).mkdir(parents=True, exist_ok=True)
        (home / "projects" / slug / "forked-1.jsonl").write_text("{}")
        print(json.dumps({"num_turns": 0, "session_id": "forked-1",
                          "result": "## Context Usage\n\n**Tokens:** 10k / 1m (1%)\n\n| Category | Tokens |\n|---|---|\n| Messages | 5k |"}))
    else:
        print(json.dumps({"num_turns": 0, "session_id": "x", "result": "Last 24h · 137 requests"}))
'''


async def test_claude_context_asks_a_forked_copy_and_cleans_it_up(tmp_path, monkeypatch):
    config = make_config(tmp_path, claude_bin=str(_script(tmp_path / "claude", FAKE_CLAUDE_PRINT)))
    monkeypatch.setenv("FAKE_CLAUDE_HOME", str(config.claude_home))
    run_dir = tmp_path / "runs" / "r1"
    run_dir.mkdir(parents=True)
    natives = Natives(config)
    assert await natives.claude_context(run_dir, None) == ["对话还没开始，还没有上下文"]
    lines = await natives.claude_context(run_dir, "sess-1", "claude-opus-5-5")
    assert lines == ["Context Usage", "Tokens: 10k / 1m (1%)", "Category · Tokens", "Messages · 5k"]
    args = json.loads((run_dir / "args.json").read_text())
    assert args[:2] == ["-p", "/context"] and args[args.index("--resume") + 1] == "sess-1"
    assert "--fork-session" in args and args[args.index("--model") + 1] == "claude-opus-5-5"
    assert list((config.claude_home / "projects").rglob("*.jsonl")) == []  # 复制出来的会话删掉了


async def test_claude_usage_combines_live_numbers_with_the_cli_breakdown(tmp_path):
    config = make_config(tmp_path, claude_bin=str(_script(tmp_path / "claude", FAKE_CLAUDE_PRINT)))
    config.home.mkdir(parents=True)
    lines = await Natives(config).claude_usage()
    assert lines[0].startswith("(live usage unavailable: not logged in")
    assert lines[-2:] == ["", "Last 24h · 137 requests"]
