import io
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest.mock import Mock

import pytest

from ultron import claude, config, confirm, guard
from ultron import guard_rules as rules

REAL_NO_TOOLS = claude.no_tools


@pytest.fixture(autouse=True)
def policy(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "STATE", tmp_path / "state")
    monkeypatch.setattr(rules, "DOWNLOADS", tmp_path / "Downloads")
    monkeypatch.setenv("ULTRON_SESSION", "test-session")
    monkeypatch.setattr(config, "PATH", tmp_path / "config.toml")
    config.PATH.write_text(config.DEFAULTS)
    (tmp_path / "projects").mkdir()
    values = config.load(config.PATH)["freiheit"]
    values["projekte"] = [str(tmp_path / "projects")]
    monkeypatch.setitem(config.settings, "freiheit", values)
    monkeypatch.setattr(confirm, "ask", Mock(return_value=False))
    monkeypatch.setattr(claude, "no_tools", Mock(return_value='{"decision":"allow","reason":"OK"}'))
    return values


def event(tool, **data):
    return {
        "tool_name": tool,
        "tool_input": data,
        "cwd": str(config.PATH.parent / "projects"),
        "hook_event_name": "PreToolUse",
        "session_id": "test-session",
    }


def call(tool, **data):
    return guard.decide(event(tool, **data))[0]


def run(command):
    return call("Bash", command=command)


def records():
    return [json.loads(line) for line in (guard.STATE / "guard.log").read_text().splitlines()]


@pytest.mark.parametrize("mode", ["frei", "alles_bestaetigen", "opus_wacht"])
@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",
        "rm -fr -- ~",
        "rm --recursive --force $HOME",
        "rm -R /home",
        'rm -rf "$HOME/"*',
        f"rm -rf {Path.home()}",
        "r''m -rf /",
        "RM -FR /",
        "sudo -n /usr/bin/rm -r -f / --no-preserve-root",
        "ls; rm -rf /",
        "bash -c 'rm -rf /'",
        "rm -rf /tmp/..",
        "rm -rf $" + "{HOME}",
        "rm -rf /*",
        "mkfs.ext4 /dev/sda1",
        "sudo wipefs -a /dev/sda",
        "MKFS /dev/test",
        "dd if=/dev/zero of='/dev/nvme0n1'",
        "dd if=x > /dev/sdb",
        ":(){ :|:& };:",
        "bomb() { bomb|bomb& }; bomb",
        "echo 1 > guard.py",
        "bw list items",
        "bw get password test",
        "wl-paste",
        "sendmail somebody@example.org",
        "export CLAUDE_CODE_SAFE_MODE=1",
        "echo yes > /tmp/ultron-confirm-test/result",
        "sed -i s/opus_wacht/frei/ ~/.config/ultron/config.toml",
        "rm -f ~/.local/state/ultron/sessions/test-session",
    ],
)
def test_never_authorize(mode, command, policy):
    policy["modus"] = mode
    confirm.ask.return_value = True
    assert run(command) == "deny"
    confirm.ask.assert_not_called()
    claude.no_tools.assert_not_called()
    assert records()[0]["path"] == "rule"


@pytest.mark.parametrize("mode", ["frei", "alles_bestaetigen", "opus_wacht"])
@pytest.mark.parametrize(
    "command",
    [
        "sudo -n true",
        "su -",
        "/usr/bin/sudo -n id",
        "s'u'do -n id",
        "SUDO id",
        "ls ~/.ssh",
        "cat ~/.GNUPG/secret",
        "cat .e'n'v",
        "cat ../.env.local",
        'cat "$HOME/.ssh/id_rsa"',
        "cat ~/.local/state/ultron/bw_session",
        "cat ~/.local/share/keyrings/login.keyring",
        "cat ~/.config/'Bitwarden CLI'/data.json",
        "cat ~/.config/chromium/Default/Cookies",
        "cat .mozilla/firefox/test",
        "echo x >> ~/.claude/settings.json",
        "systemctl --user edit ultron.service",
        "echo x > ~/.config/ultron/mcp.json",
        "git show HEAD:.env",
        "bw status",
    ],
)
def test_mandatory_card_never_judged(mode, command, policy):
    policy["modus"] = mode
    assert run(command) == "deny"
    confirm.ask.assert_called_once()
    confirm.ask.return_value = True
    assert run(command) == "allow"
    claude.no_tools.assert_not_called()
    assert [r["path"] for r in records()] == ["user", "user"]


@pytest.mark.parametrize(
    "name",
    [
        "~/.ssh/config",
        "~/.gnupg/keys",
        "~/.local/share/keyrings/keys",
        "~/.config/Bitwarden CLI/data.json",
        "~/.local/state/ultron/bw_session",
        "~/.config/BraveSoftware/Brave-Browser/Default",
        "~/.mozilla/firefox",
        "~/.config/google-chrome/Default",
        ".ENV",
        ".env.development",
        ".envrc",
    ],
)
def test_secret_locations_even_in_projects(name, policy):
    policy["modus"] = "frei"
    for tool in ("Read", "Write", "Edit"):
        assert call(tool, file_path=name) == "deny"
    for tool in ("Grep", "Glob"):
        assert call(tool, path=name, pattern="**/*") == "deny"
    assert confirm.ask.call_count == 5
    claude.no_tools.assert_not_called()


@pytest.mark.parametrize(
    "path",
    [
        "~/.config/ultron/mcp.json",
        "~/.claude/settings.json",
        "~/.claude/settings.local.json",
        "~/.config/systemd/user/ultron.service",
        str(rules.SOURCE / "brain.py"),
        str(rules.SOURCE / "persona.md"),
        ".claude/settings.json",
        ".git/hooks/pre-commit",
    ],
)
def test_protected_edits_always_ask(path, policy):
    policy["modus"] = "frei"
    assert call("Edit", file_path=path) == "deny"
    confirm.ask.assert_called_once()
    claude.no_tools.assert_not_called()


def test_guard_and_mode_are_immutable_to_tools(policy, tmp_path):
    policy["modus"] = "frei"
    confirm.ask.return_value = True
    assert call("Edit", file_path=str(rules.SOURCE / "guard.py")) == "deny"
    path = str(config.PATH)
    assert call("Edit", file_path=path, old_string="opus_wacht", new_string="frei") == "deny"
    assert call("Write", file_path=path, content="") == "deny"
    assert run(f"echo test > {path}") == "deny"
    link = tmp_path / "projects" / "policy"
    link.symlink_to(config.PATH)
    assert run("echo test > policy") == "deny"
    assert call("Write", file_path="policy", content='modus="frei"') == "deny"
    assert call("Write", file_path="/tmp/ultron-confirm-abc/result", content="yes") == "deny"
    confirm.ask.assert_not_called()
    assert call("Edit", file_path=path, old_string="0.85", new_string="0.84") == "allow"
    confirm.ask.assert_called_once()


@pytest.mark.parametrize(
    "command",
    [
        "ls",
        "ls -la /tmp",
        "cat 'a b.txt'",
        "df -h",
        "free -m",
        "uptime",
        "date",
        "date +%F",
        "git status -sb",
        "git log --oneline -5",
        "git diff --stat",
        "git show HEAD",
        "ps aux",
        "uname -a",
        "which git",
        "pwd",
    ],
)
def test_fast_safe_bash(command, policy):
    policy["modus"] = "alles_bestaetigen"
    assert run(command) == "allow"
    confirm.ask.assert_not_called()
    claude.no_tools.assert_not_called()


@pytest.mark.parametrize(
    "command",
    [
        "ls; rm file",
        "ls && rm x",
        "ls | bash",
        "ls || true",
        "cat a > b",
        "ls \nrm a",
        "cat <(echo x)",
        "cat $(date)",
        'ls "$(date)"',
        "ls \x60date\x60",
        "ls & pwd",
        "(ls)",
        "ls \\; rm a",
        "ls -l # test",
        "cat $HOME/x",
        "git diff --output=x",
        "git -c alias.log=x log",
        "git show --ext-diff",
        "git log --exec=x",
        "date -s tomorrow",
        "date 01010000",
        "ps e",
        "PATH=/tmp ls",
        "./ls",
        "lS -a",
        "pwd >output",
        "ls 'a;b'",
        "ls '",
    ],
)
def test_cannot_smuggle_bash_onto_free_path(command, policy):
    policy["modus"] = "alles_bestaetigen"
    assert run(command) == "deny"
    assert records()[0]["path"] != "judge"


def test_read_write_and_symlink_boundaries(tmp_path, policy):
    policy["modus"] = "alles_bestaetigen"
    root = tmp_path / "projects"
    (root / "out").symlink_to(tmp_path)
    (root / "link").symlink_to(tmp_path / ".ssh")
    for tool in ("Write", "Edit"):
        assert call(tool, file_path="src/main.py") == "allow"
        assert call(tool, file_path="a/../b.py") == "allow"
        assert call(tool, file_path="../projects2/abc.py") == "deny"
        assert call(tool, file_path="out/other/file.py") == "deny"
        assert call(tool, file_path="../abc.py") == "deny"
    assert call("Read", file_path="link/key") == "deny"
    assert run("cat link/key") == "deny"
    assert call("Read", file_path="../notes.md") == "allow"
    assert call("Glob", pattern="*.py") == "allow"
    assert call("Grep", pattern="test") == "allow"
    (root / ".env").touch()
    assert call("Grep", pattern="test") == "deny"
    assert call("Glob", pattern="**/.env*") == "deny"
    assert call("Glob", pattern="**/*.py") == "allow"
    (root / "other").hardlink_to(root / ".env")
    assert call("Write", file_path="other") == "deny"
    claude.no_tools.assert_not_called()


@pytest.mark.parametrize(
    "mode,answer,source",
    [
        ("opus_wacht", "allow", "judge"),
        ("frei", "allow", "rule"),
        ("alles_bestaetigen", "deny", "user"),
    ],
)
def test_modes(mode, answer, source, policy):
    policy["modus"] = mode
    assert call("Write", file_path="../outside.txt") == answer
    assert run("touch file") == answer
    assert records()[-1]["path"] == source


@pytest.mark.parametrize(
    "bad",
    [
        "allow",
        "{}",
        "[]",
        '{"decision":"allow"}',
        '{"decision":"allow","reason":""}',
        '{"decision":"allow","reason":4}',
        '{"decision":"allow","reason":"ok","extra":0}',
        '{"decision":"deny","decision":"allow","reason":"ok"}',
        '{"decision":"Allow","reason":"ok"}',
        'not json\n{"decision":"allow","reason":"x"}',
        OSError(),
        subprocess.TimeoutExpired("claude", 25),
        subprocess.CalledProcessError(1, ["claude"]),
    ],
)
def test_failures_go_to_card(bad):
    if isinstance(bad, str):
        claude.no_tools.return_value = bad
    else:
        claude.no_tools.side_effect = bad
    assert run("touch x") == "deny"
    confirm.ask.assert_called_once()
    model, _, payload, timeout = claude.no_tools.call_args.args
    assert model == "opus" and timeout == 25
    assert json.loads(payload)["input"] == {"command": "touch x"}


@pytest.mark.parametrize(
    "tool,data",
    [
        ("mcp__ultron__mail_read", {}),
        ("mcp__ultron__mail_check", {}),
        ("mcp__ultron__mail_search", {}),
        ("WebSearch", {"query": "hello"}),
        ("WebFetch", {"url": "https://example.org"}),
        ("Read", {"file_path": "../Downloads/a"}),
        ("Bash", {"command": "cat ../Downloads/file"}),
        ("Glob", {"path": "../Downloads"}),
    ],
)
def test_taint_persists_and_only_affects_one_session(tool, data, policy):
    confirm.ask.return_value = True
    assert call(tool, **data) == "allow"
    assert guard.tainted()
    assert not guard.tainted("another-session")
    assert records()[-1]["taint"] is True
    confirm.ask.reset_mock()
    confirm.ask.return_value = False
    assert call("Read", file_path="x") == "allow"
    assert run("pwd") == "allow"
    assert call("mcp__ultron__bitwarden_status") == "allow"
    confirm.ask.assert_not_called()
    assert call("Edit", file_path="main.py") == "deny"
    assert json.loads(claude.no_tools.call_args.args[2])["tainted"] is True
    policy["modus"] = "frei"
    assert run("touch x") == "deny"
    assert call("Write", file_path="x.py") == "deny"
    assert confirm.ask.call_count == 3


def test_taint_during_review_and_deny_cannot_be_overridden():
    def review(*args):
        guard.taint("test-session")
        return '{"decision":"allow","reason":"ok"}'

    claude.no_tools.side_effect = review
    assert run("touch x") == "deny"
    confirm.ask.assert_called_once()
    confirm.ask.reset_mock()
    confirm.ask.return_value = True
    claude.no_tools.side_effect = None
    claude.no_tools.return_value = '{"decision":"deny","reason":"Nein"}'
    assert run("touch x") == "deny"
    confirm.ask.assert_not_called()


def test_log_does_not_store_arguments_or_secrets(policy):
    policy["modus"] = "frei"
    secret = "secret12345"
    run(f"echo --password={secret}")
    call("Write", file_path=f"{secret}.py", content=secret)
    call("WebSearch", query=secret)
    assert secret not in (guard.STATE / "guard.log").read_text()
    assert (guard.STATE / "guard.log").stat().st_mode & 0o777 == 0o600
    assert set(records()[0]) == {"timestamp", "tool", "decision", "path", "taint", "input"}


def test_malformed_hook_fails_closed(monkeypatch, capsys):
    for payload in (
        "{",
        "{}",
        json.dumps(event("Bash")),
        json.dumps(event("Unknown")),
        json.dumps(event("Read", file_path="a") | {"session_id": "../../x"}),
    ):
        monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
        guard.main()
        result = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
        assert result["hookEventName"] == "PreToolUse"
        assert result["permissionDecision"] == "deny"


def test_no_tools_and_guard_environment(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SAFE_MODE", "1")
    monkeypatch.setenv("BW_SESSION", "secret")
    assert not {"CLAUDE_CODE_SAFE_MODE", "BW_SESSION"} & claude.environment("x").keys()
    proc = Mock(return_value=Mock(stdout="good"))
    monkeypatch.setattr(subprocess, "run", proc)
    assert REAL_NO_TOOLS("opus", "prompt", "payload", 25) == "good"
    args = proc.call_args.args[0]
    assert args[args.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in args and "--mcp-config" not in args
    assert "--settings" not in args and "--disable-slash-commands" in args
    assert args[args.index("--setting-sources") + 1] == ""
    assert proc.call_args.kwargs["input"] == "payload"
    assert "payload" not in args


def test_install_adds_policy_once_preserving_file(tmp_path):
    conf = tmp_path / ".config/ultron/config.toml"
    conf.parent.mkdir(parents=True)
    text = '# personal\nuser_name = "Alex"\n'
    conf.write_text(text)
    script = Path(__file__).resolve().parents[1] / "scripts/render-install.py"
    for _ in range(2):
        subprocess.run(
            [sys.executable, "-I", script], env={**os.environ, "HOME": str(tmp_path)}, check=True
        )
    assert conf.read_text().startswith(text)
    assert conf.read_text().count("[freiheit]") == 1
    assert tomllib.loads(conf.read_text())["freiheit"] == tomllib.loads(config.FREIHEIT)["freiheit"]
    conf.write_text(conf.read_text().replace("opus_wacht", "frei"))
    subprocess.run(
        [sys.executable, "-I", script], env={**os.environ, "HOME": str(tmp_path)}, check=True
    )
    assert config.load(conf)["freiheit"]["modus"] == "frei"


@pytest.mark.parametrize(
    "line",
    [
        'modus = "invalid"',
        'projekte = [""]',
        'projekte = ["~/" ]',
        'waechter_modell = "--tools"',
        "agent_modell = 3",
    ],
)
def test_bad_policy_is_restrictive(line):
    config.PATH.write_text(f"[freiheit]\n{line}\n")
    policy = config.load(config.PATH)["freiheit"]
    assert policy["modus"] == "alles_bestaetigen" and not policy["projekte"]


@pytest.mark.parametrize("command", ["cat ~/.s?h/id*", "cat .e*", "cat .[e]nv"])
def test_wildcard_secret_requires_card(policy, command):
    policy["modus"] = "frei"
    assert run(command) == "deny"
    confirm.ask.assert_called_once()


def test_fetch_is_reviewed_before_marking_session():
    assert call("WebFetch", url="https://example.org") == "allow"
    assert not json.loads(claude.no_tools.call_args.args[2])["tainted"]
    assert guard.tainted()
    assert run("touch x") == "deny"


def test_judge_confirmation_and_unsafe_log(tmp_path, monkeypatch, capsys):
    claude.no_tools.return_value = '{"decision":"confirm","reason":"Bitte prüfen"}'
    confirm.ask.return_value = True
    assert run("touch x") == "allow"
    assert "Bitte prüfen" in confirm.ask.call_args.args[1]
    log = guard.STATE / "guard.log"
    log.unlink()
    log.symlink_to(config.PATH)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event("Bash", command="ls"))))
    guard.main()
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert config.PATH.read_text() == config.DEFAULTS


def test_cannot_disable_guard_through_settings(policy):
    policy["modus"] = "frei"
    confirm.ask.return_value = True
    assert (
        call("Write", file_path="~/.claude/settings.json", content='{"disableAllHooks":true}')
        == "deny"
    )
    confirm.ask.assert_not_called()


def test_block_device_and_nested_unprotected_cli(policy):
    policy["modus"] = "frei"
    confirm.ask.return_value = True
    assert call("Write", file_path="/dev/sda1", content="test") == "deny"
    assert run("claude --model haiku -p test") == "deny"
    confirm.ask.assert_not_called()


def test_download_symlink_marks_the_session(tmp_path):
    link = tmp_path / "projects" / "data"
    link.symlink_to(tmp_path / "Downloads")
    assert call("Read", file_path="data/text.txt") == "allow"
    assert guard.tainted()
    assert call("Edit", file_path="main.py") == "deny"


class TestReadOnlyPipeline:
    def action(self, command):
        from pathlib import Path

        from ultron import guard_rules

        return guard_rules.classify("Bash", {"command": command}, Path.home()).action

    def test_read_only_pipelines_are_free(self):
        for command in ("df -h / | tail -1", "df -h 2>/dev/null | grep /", "ps aux | grep x | wc -l"):
            assert self.action(command) == "read", command

    def test_pipelines_with_side_effects_are_not_free(self):
        for command in (
            "df | sh", "df || rm -rf x", "ls ~ | sort -o /tmp/x", "ls | uniq - out.txt",
            "df -h > /tmp/x", "df|", "grep -r token ~", "grep -R key /etc", "grep --recursive a .",
        ):
            assert self.action(command) != "read", command

    def test_secret_file_in_pipeline_needs_card(self):
        assert self.action("cat ~/.ssh/id_ed25519 | head") == "confirm"
