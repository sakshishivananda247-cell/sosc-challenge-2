#!/usr/bin/env python3
"""Local web server for Open Source Setup Checker.

Run this file with Python, then open http://127.0.0.1:8000 in a browser.
Only Python's standard library is used.
"""

from __future__ import annotations

import json
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

if sys.version_info < (3, 11):
    raise SystemExit(
        "Open Source Setup Checker needs Python 3.11 or newer. "
        "Please install a newer Python from https://www.python.org/downloads/ and try again."
    )

from analyzer import AnalyzerError, analyze_repository

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "static").resolve()
HOST = "127.0.0.1"
DEFAULT_PORT = 8000
MAX_REQUEST_BYTES = 4096

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
}


class AppHandler(BaseHTTPRequestHandler):
    """Serve the page and the small JSON API."""

    server_version = "OpenSourceSetupChecker/1.0"

    def do_GET(self) -> None:
        path = urlparse(self.path).path

        if path == "/":
            self._send_static_file("index.html")
            return

        if path.startswith("/static/"):
            relative_path = path[len("/static/"):]
            self._send_static_file(relative_path)
            return

        self._send_json(404, {"error": "Page not found."})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/api/analyze":
            self._send_json(404, {"error": "API endpoint not found."})
            return

        try:
            length_header = self.headers.get("Content-Length", "0")
            try:
                content_length = int(length_header)
            except ValueError:
                raise AnalyzerError("The request was not valid.", 400)
            if content_length < 0:
                raise AnalyzerError("The request was not valid.", 400)
            if content_length > MAX_REQUEST_BYTES:
                raise AnalyzerError("The request is too large.", 413)

            raw_body = self.rfile.read(content_length)
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise AnalyzerError("The request body must be valid JSON.", 400)

            url = payload.get("url") if isinstance(payload, dict) else None
            if not isinstance(url, str) or not url.strip():
                raise AnalyzerError("Please enter a GitHub repository URL.", 400)

            result = analyze_repository(url.strip())
            self._send_json(200, result)
        except AnalyzerError as error:
            self._send_json(error.status, {"error": str(error)})
        except Exception:
            traceback.print_exc()
            self._send_json(500, {"error": "Something went wrong on the local server. Please try again."})

    def _send_static_file(self, relative_path: str) -> None:
        try:
            file_path = (STATIC_DIR / relative_path).resolve()
            file_path.relative_to(STATIC_DIR)  # Blocks paths that escape the static folder.
        except (OSError, ValueError):
            self._send_json(404, {"error": "Page not found."})
            return

        if not file_path.is_file():
            self._send_json(404, {"error": "Page not found."})
            return

        content_type = CONTENT_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
        try:
            content = file_path.read_bytes()
        except OSError:
            self._send_json(500, {"error": "Could not read the page file."})
            return

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def parse_port(argv: list[str]) -> int:
    if len(argv) <= 1:
        return DEFAULT_PORT
    try:
        port = int(argv[1])
    except ValueError:
        raise SystemExit("Port must be a number between 1 and 65535.")
    if not 1 <= port <= 65535:
        raise SystemExit("Port must be a number between 1 and 65535.")
    return port


def main() -> None:
    port = parse_port(sys.argv)
    try:
        server = ThreadingHTTPServer((HOST, port), AppHandler)
    except OSError as error:
        next_port = port + 1 if port < 65535 else DEFAULT_PORT
        raise SystemExit(
            f"Could not start the server at http://{HOST}:{port} ({error}).\n"
            f"Another program may already be using port {port}. "
            f"Try running the app on another port instead: python app.py {next_port}"
        )

    print(f"Open Source Setup Checker is running at http://{HOST}:{port}", flush=True)
    print("Press Ctrl+C to stop the server.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
