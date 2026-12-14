import json
import logging
import os
import re
import select
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import claude, notebook
from .config import PATH, settings

logger = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
MCP_CONFIG = PATH.with_name("mcp.json")
IDLE = 600
TIMEOUT = 125

# Don't split German ordinals, dates or decimals at a token boundary.
END = re.compile(r'(?:[!?]+|(?<!\d)\.)(?:[”"»])?(?=\s|$)')


ABBREVIATION = re.compile(
    r"\b(?:[^\W\d_]|usw|bzw|ca|nr|dr|hr|fr|inkl|etc|mr|mrs)\.$", re.IGNORECASE
)


class Sentences:
    def __init__(self, emit):
        self.emit = emit
        self.pending = ""

    def feed(self, text):
        self.pending += text
        start = 0
        for match in END.finditer(self.pending):
            sentence = self.pending[start : match.end()].strip()
            # Initials also cover each component of z. B., d. h. and e.g.
            if ABBREVIATION.search(sentence):
                continue
            self.emit(sentence)
            start = match.end()
        self.pending = self.pending[start:]

    def finish(self):
        if self.pending.strip():
            self.emit(self.pending.strip())
        self.pending = ""


def persona(config=None):
    config = settings if config is None else config
    return (HERE / "persona.md").read_text().format(
        assistant=config["assistant_name"],
        user=f'Your user is {config["user_name"]}.' if config["user_name"] else "",
        address=f'Address the user as {config["address"]}.' if config["address"] else "",
        languages=" or ".join(config["languages"]),
    ) + notebook.context()


class Brain:
    def __init__(self):
        self.cancel = threading.Event()
        self.proc = None
        self.last = None
        self.lock = threading.Lock()
        self.closed = threading.Event()

    def __enter__(self):
        self._ensure()
        self.monitor = threading.Thread(target=self._maintain, daemon=True)
        self.monitor.start()
        return self

    def __exit__(self, *args):
        self.closed.set()
        self.monitor.join()
        self._stop()

    def _maintain(self):
        while not self.closed.wait(2):
            with self.lock:
                try:
                    self._ensure()
                except OSError as exc:
                    logger.warning("Cannot start Claude: %s", exc)
                    self.closed.wait(5)

    def _ensure(self):
        if self.proc and self.proc.poll() is None:
            if self.last is None or time.monotonic() - self.last < IDLE:
                return
            logger.info("Starting fresh conversation after idle timeout")
        elif self.proc:
            logger.warning("Claude exited (%s), restarting", self.proc.returncode)
        self._stop()
        session = str(uuid.uuid4())
        self.proc = subprocess.Popen(
            [
                *claude.guarded("haiku", session),
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--include-partial-messages",
                "--mcp-config",
                str(MCP_CONFIG),
                "--allowedTools",
                "mcp__ultron__*",
                "--append-system-prompt",
                persona()
                + "\nEach message includes the current local time. Use it for clock questions. "
                "Give the answer immediately, without narrating tool calls.",
            ],
            env=claude.environment(session),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        self.last = None
        self.buffer = bytearray()

    def _stop(self):
        proc, self.proc = self.proc, None
        if proc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            try:
                proc.stdin.close()
            except BrokenPipeError:
                # A failed flush can leave bytes buffered on a dead pipe.
                pass
            proc.stdout.close()

    def _events(self):
        deadline = time.monotonic() + TIMEOUT
        stream = self.proc.stdout
        while True:
            if self.cancel.is_set():
                raise InterruptedError
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Claude response timed out")
            end = self.buffer.find(b"\n")
            if end < 0:
                if not select.select([stream], [], [], min(0.1, remaining))[0]:
                    continue
                data = os.read(stream.fileno(), 65536)
                if not data:
                    raise RuntimeError("Claude closed stdout")
                self.buffer.extend(data)
                continue
            line = self.buffer[:end]
            del self.buffer[: end + 1]
            if line.strip():
                item = json.loads(line)
                if item.get("type") in ("assistant", "user"):
                    # Each tool can spend 25s in review plus the card timeout.
                    deadline = time.monotonic() + TIMEOUT
                yield item

    def ask(self, text, lang, emit, mark):
        with self.lock:
            try:
                self._ensure()
                now = datetime.now().astimezone()
                message = {
                    "role": "user",
                    "content": f"[{now:%Y-%m-%d %H:%M %Z}] {text}",
                }
                payload = json.dumps({"type": "user", "message": message})
                self.proc.stdin.write((payload + "\n").encode())
                self.proc.stdin.flush()
                sentences = Sentences(emit)
                streamed = False
                for item in self._events():
                    if item["type"] == "stream_event":
                        event = item["event"]
                        if event.get("content_block", {}).get("type") == "tool_use":
                            mark("tool_start")
                        delta = event.get("delta", {})
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            if not streamed:
                                mark("brain_first_text")
                                streamed = True
                            sentences.feed(delta["text"])
                        elif event["type"] == "content_block_stop":
                            sentences.finish()
                    elif item["type"] == "result":
                        mark("brain_done")
                        answer = (item.get("result") or "").strip()
                        if item.get("is_error") or not answer:
                            raise RuntimeError("Claude returned no answer")
                        if not streamed:
                            sentences.feed(answer)
                        sentences.finish()
                        self.last = time.monotonic()
                        return answer
            except InterruptedError:
                self._stop()
                return ""
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError) as exc:
                # A tool may already have run. Never replay a failed request.
                mark("brain_failed")
                logger.warning("Brain failed: %s", type(exc).__name__)
                self._stop()
                address = f', {settings["address"]}' if settings["address"] else ""
                answer = (
                    f"Entschuldigung{address}. Ich konnte die Anfrage nicht beantworten."
                    if lang == "de"
                    else f"Sorry{address}. I couldn't answer that request."
                )
                emit(answer)
                return answer
