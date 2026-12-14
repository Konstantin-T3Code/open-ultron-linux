"""Loopback-only HTTP interface to the same Markdown board as the MCP tools."""

import json
import logging
import shutil
import subprocess
import threading
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import settings
from .tools_common import EditConflict, InvalidBoardPath
from .tools_kanban import board_snapshot, change_board, migrate_board

HOST = "127.0.0.1"
MAX_BODY = 16 * 1024
PAGE = Path(__file__).with_name("board.html")
logger = logging.getLogger(__name__)


class BoardHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass  # Avoid logging every poll and any user-supplied URLs.

    def _send(self, status, data=None, *, etag=None):
        html = isinstance(data, bytes)
        body = data if html else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Ultron-Board", "1")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
                         "form-action 'none'; base-uri 'none'")
        if etag:
            self.send_header("ETag", etag)
        if status != 304:
            self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/json")
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if status != 304:
            self.wfile.write(body)

    def parse_request(self):
        if not super().parse_request():
            return False
        port = self.server.server_port
        host = self.headers.get("Host")
        if self.headers.get_all("Host") != [host] or host not in (f"{HOST}:{port}", f"localhost:{port}"):
            self._send(403)
            return False
        return True

    def _request(self):
        if self.command == "GET":
            if self.path == "/":
                return self._send(200, PAGE.read_bytes())
            if self.path == "/api/board":
                board = board_snapshot(self.headers.get("If-None-Match"))
                if board is None:
                    return self._send(304)
                return self._send(200, board, etag=f'"{board["revision"]}"')
            return self._send(404)

        host = self.headers["Host"]
        if (self.headers.get_all("Origin", []) not in ([], [f"http://{host}"])
                or self.headers.get_all("X-Ultron") != ["1"]):
            return self._send(403)
        if len(self.headers.get_all("Content-Type", [])) != 1 or self.headers.get_content_type() != "application/json":
            return self._send(415)
        lengths = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                or not lengths[0].isascii() or not lengths[0].isdigit()):
            return self._send(400)
        size = int(lengths[0])
        if size > MAX_BODY:
            return self._send(413)
        if self.path not in ("/api/add", "/api/move", "/api/edit", "/api/delete", "/api/done"):
            return self._send(404)
        raw = self.rfile.read(size)
        if len(raw) != size:
            return self._send(400)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return self._send(400)
        change_board(self.path.removeprefix("/api/"), data)
        self._send(200, {"ok": True})

    def _dispatch(self):
        try:
            self._request()
        except EditConflict:
            self._send(409, {"error": "Das Board wurde geändert. Bitte erneut versuchen."})
        except (json.JSONDecodeError, UnicodeError, RecursionError):
            self._send(400, {"error": "Ungültige Daten."})
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
        except (InvalidBoardPath, OSError):
            self._send(500, {"error": "Board nicht verfügbar. Bitte Dateipfad prüfen."})

    do_GET = do_POST = _dispatch


def create_server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((HOST, port), BoardHandler)


def start_board():
    try:
        server = create_server(settings["board_port"])
    except OSError as exc:
        logger.warning("Cannot serve Ultron Board on port %s: %s", settings["board_port"], exc)
        return
    try:
        migrate_board()
    except (InvalidBoardPath, EditConflict, OSError, ValueError) as exc:
        logger.warning("Cannot prepare Ultron Board: %s", exc)
    threading.Thread(target=server.serve_forever, name="ultron-board", daemon=True).start()
    return server


def _reachable(port):
    connection = HTTPConnection(HOST, port, timeout=1)
    try:
        connection.request("GET", "/")
        response = connection.getresponse()
        return response.status == 200 and response.getheader("X-Ultron-Board") == "1"
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def _launch(url):
    launcher = shutil.which("omarchy-launch-webapp") or "xdg-open"
    subprocess.Popen([launcher, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def open_board(*, foreground=False) -> str:
    port = settings["board_port"]
    url = f"http://{HOST}:{port}/"
    try:
        if _reachable(port):
            _launch(url)
            return "Ultron Board geöffnet."
        if not foreground:
            return "Das Ultron Board ist nicht erreichbar. Bitte den Ultron-Dienst starten."
        with create_server(port) as server:
            _launch(url)
            print(f"Ultron Board läuft auf {url} (Strg+C zum Beenden).", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return "Ultron Board beendet."
    except OSError as exc:
        return f"Ultron Board konnte nicht geöffnet werden: {exc}"
