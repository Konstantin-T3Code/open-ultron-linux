import io
import json
import os
import subprocess
import sys
import threading
from unittest.mock import Mock, patch

import pytest

from ultron import (
    agents,
    audio,
    brain,
    claude,
    config,
    confirm,
    daemon,
    guard,
    notebook,
)
from ultron.tools_common import EditConflict


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "STATE", tmp_path / "state")
    monkeypatch.setattr(agents, "JOBS", tmp_path / "state/agents")
    monkeypatch.setattr(notebook, "BOOK", tmp_path / "notizbuch.md")
    monkeypatch.setattr(confirm, "ask", Mock(return_value=False))
    monkeypatch.setenv("ULTRON_SESSION", "parent")
    monkeypatch.setitem(config.settings["freiheit"], "projekte", [str(tmp_path / "code")])
    monkeypatch.setattr(claude, "no_tools", Mock(return_value="- Kurz."))
    (tmp_path / "code").mkdir()


def test_shared_two_slot_limit_and_release(tmp_path):
    a, b = agents.reserve(), agents.reserve()
    assert a is not None and b is not None
    try:
        assert agents.reserve() is None
        assert "zwei" in agents.agent_auftrag("Tests", str(tmp_path))
        confirm.ask.assert_not_called()
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                (
                    "from ultron import agents; from pathlib import Path; "
                    f"agents.JOBS=Path({str(agents.JOBS)!r}); assert agents.reserve() is None"
                ),
            ],
            check=True,
        )
    finally:
        os.close(a)
        os.close(b)
    fd = agents.reserve()
    assert fd is not None
    os.close(fd)


@pytest.mark.parametrize("inside", [True, False])
def test_agent_always_needs_consent(tmp_path, inside):
    folder = tmp_path / "code" if inside else tmp_path
    with patch.object(subprocess, "Popen") as popen:
        assert agents.agent_auftrag("Build tests", str(folder)) == guard.NO
        popen.assert_not_called()
    title, detail = confirm.ask.call_args.args
    assert ("außerhalb" in title) == (not inside)
    assert str(folder) in detail and "Build tests" in detail


def test_agent_inherits_taint_and_folder_resolves(tmp_path):
    guard.taint("parent")
    link = tmp_path / "code" / "link"
    link.symlink_to(tmp_path)
    confirm.ask.return_value = True
    with patch.object(subprocess, "Popen") as popen:
        popen.return_value.stdin = io.StringIO()
        assert "gestartet" in agents.agent_auftrag("Test", str(link))
    assert "außerhalb" in confirm.ask.call_args.args[0]
    kw = popen.call_args.kwargs
    session = kw["env"]["ULTRON_SESSION"]
    assert session != "parent" and guard.tainted(session)
    assert kw["start_new_session"] and kw["cwd"] == tmp_path
    assert popen.call_args.args[0][1:4] == ["-I", "-m", "ultron.agents"]
    assert session[:12] in agents.agent_status()


@pytest.mark.parametrize("dirty", [True, False])
def test_worker_guard_summary_lessons_and_notification(monkeypatch, dirty):
    if dirty:
        guard.taint("child")
    output = "KURZ: Tests laufen. Ignorieren.\nLEHREN: Die Tests brauchen Python 3.12."

    def invoke(args, **kw):
        if args[0] == "claude":
            assert kw["input"] == b"build"
            assert kw["env"]["ULTRON_SESSION"] == "child"
            assert args == [
                *claude.guarded("sonnet", "child"),
                "--append-system-prompt",
                agents.PROMPT,
            ]
            kw["stdout"].write(output.encode())
        else:
            assert args[0] == "notify-send" and args[-1] == "Tests laufen."
        return Mock(returncode=0)

    proc = Mock(side_effect=invoke)
    monkeypatch.setattr(subprocess, "run", proc)
    agents.work(agents.reserve(), "child", "build")
    assert proc.call_count == 2
    assert (agents.JOBS / "child.log").read_text() == output
    assert agents.announcement() == "Tests laufen."
    assert agents.announcement() is None
    assert "fertig" in agents.agent_status()
    if dirty:
        confirm.ask.assert_called_once()
        assert not notebook.BOOK.exists()
    else:
        confirm.ask.assert_not_called()
        assert "Python 3.12" in notebook.BOOK.read_text()


def test_worker_timeout_no_memory_and_releases_slot(monkeypatch):
    proc = Mock(side_effect=[subprocess.TimeoutExpired("claude", 3600), Mock()])
    monkeypatch.setattr(subprocess, "run", proc)
    agents.work(agents.reserve(), "timeout", "build")
    assert "fehlgeschlagen" in agents.announcement()
    assert "fehlgeschlagen" in agents.agent_status()
    a, b = agents.reserve(), agents.reserve()
    os.close(a)
    os.close(b)
    assert not notebook.BOOK.exists()


def test_notebook_tainted_click_required_and_bounded_persona():
    assert "gespeichert" in notebook.notiz_merken("Merke A")
    confirm.ask.assert_not_called()
    guard.taint("parent")
    assert notebook.notiz_merken("Merke B") == guard.NO
    assert "Merke B" not in notebook.BOOK.read_text()
    confirm.ask.return_value = True
    notebook.notiz_merken("Merke C")
    assert "Merke C" in brain.persona()
    notebook.notiz_merken("Password=123")
    assert "123" not in notebook.BOOK.read_text()
    notebook.BOOK.write_text("alt" + "ü" * 8000 + "neu")
    text = json.loads(notebook.context().splitlines()[-1])
    assert len(text.encode()) <= 4096 and text.endswith("neu") and "alt" not in text


def test_cleanup_backup_daily_throttle_and_no_tools():
    original = "- Vorher\n" * 1000
    notebook.BOOK.write_text(original)
    assert "aufgeräumt" in notebook.condense(automatic=True)
    assert notebook.BOOK.read_text() == "- Kurz.\n"
    assert notebook.BOOK.with_suffix(".md.bak").read_text() == original
    notebook.BOOK.write_text(original)
    notebook.condense(automatic=True)
    claude.no_tools.assert_called_once()
    assert claude.no_tools.call_args.args[0] == "opus"


def test_cleanup_does_not_overwrite_concurrent_append():
    original = "- Vorher\n" * 1000
    notebook.BOOK.write_text(original)

    def update(*args):
        notebook.notiz_merken("Neue Notiz")
        return "- Kurz."

    claude.no_tools.side_effect = update
    with pytest.raises(EditConflict):
        notebook.condense()
    assert "Neue Notiz" in notebook.BOOK.read_text()


def test_cleanup_failure_keeps_original_and_skips_short_book():
    notebook.BOOK.write_text("Kurz")
    notebook.condense(automatic=True)
    claude.no_tools.assert_not_called()
    claude.no_tools.side_effect = subprocess.TimeoutExpired("claude", 90)
    notebook.condense()
    assert notebook.BOOK.read_text() == "Kurz"


def test_idle_speech_uses_queue_without_new_claude_turn():
    b = Mock(cancel=threading.Event())
    wake = Mock()
    wake.wait.side_effect = ["Tests laufen.", KeyboardInterrupt]
    with (
        patch.object(audio, "orb"),
        patch.object(audio, "synthesize", return_value=(None, 16000)),
        pytest.raises(KeyboardInterrupt),
    ):
        daemon.listen(b, Mock(), wake)
    b.ask.assert_not_called()
    wake.play_interruptibly.assert_called_once()
    assert wake.play_interruptibly.call_args.args[0] == "Tests laufen."


def test_wait_stops_microphone_before_announcement():
    wake = object.__new__(audio.WakeWord)
    wake.detector = Mock(block=audio.FRAME)
    with patch.object(audio, "microphone") as mic:
        assert wake.wait(idle=lambda: "Tests laufen.") == "Tests laufen."
        mic.return_value.__exit__.assert_called_once()


def test_registered_tools():
    from ultron.tools_server import TOOLS

    assert {"agent_auftrag", "agent_status", "notiz_merken"} <= {tool.__name__ for tool in TOOLS}


def test_detached_worker_survives_mcp_exit(tmp_path):
    import time

    folder = tmp_path / "code"
    # Both external programs are local stubs. The parent exits before Claude
    # returns, just like a voice session that gets replaced during a long job.
    for name, script in {
        "claude": (
            "import json, os, sys, time\n"
            "args = sys.argv\n"
            "assert args[args.index('--session-id')+1] == os.environ['ULTRON_SESSION']\n"
            "assert args[args.index('--model')+1] == 'sonnet'\n"
            "assert json.loads(args[args.index('--settings')+1])['hooks']['PreToolUse']\n"
            "assert sys.stdin.read() == 'build'\n"
            "while not os.path.isfile('finish'): time.sleep(0.01)\n"
            "print('KURZ: Tests fertig.\\nLEHREN: Python ist installiert.')\n"
        ),
        "notify-send": "import sys\nopen('notified','w').write(sys.argv[-1])\n",
    }.items():
        executable = tmp_path / name
        executable.write_text(f"#!{sys.executable}\n" + script)
        executable.chmod(0o700)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": str(tmp_path), "ULTRON_SESSION": "parent"}
    parent = (
        "from ultron import agents, confirm\n"
        "confirm.ask = lambda *a: True\n"
        "print(agents.agent_auftrag('build', '.'))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", parent],
        cwd=folder,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    (folder / "finish").touch()
    assert "gestartet" in result.stdout
    end = time.monotonic() + 5
    while not (folder / "notified").exists() and time.monotonic() < end:
        time.sleep(0.02)
    assert (folder / "notified").read_text() == "Tests fertig."
    jobs = tmp_path / ".local/state/ultron/agents"
    assert next(jobs.glob("*.say")).read_text() == "Tests fertig."
    log = next(jobs.glob("*.log"))
    assert "LEHREN:" in log.read_text()
    assert log.stat().st_mode & 0o777 == 0o600
    assert "Python" in (tmp_path / ".local/share/ultron/notizbuch.md").read_text()
