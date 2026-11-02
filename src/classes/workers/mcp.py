"""
 @file
 @brief MCP worker: the HTTP side of the MCP server, in its own process

 It listens on 127.0.0.1, reads each request completely, and asks the editor process for the answer (permissions,
 agents and tools all stay there). Only requests small enough to be reasonable are passed on.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

THREADS = 32
MAX_BODY = 4 * 1024 * 1024

_state = {"httpd": None, "job": None}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, payload=None, headers=None):
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        self._send(405, {"error": "This server speaks MCP over POST only."}, {"Allow": "POST"})

    def do_DELETE(self):
        self._send(405, None, {"Allow": "POST"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self.close_connection = True
            self._send(413, {"error": "Request too large"}, {"Connection": "close"})
            return
        body = self.rfile.read(length) if length else b""
        try:
            status, payload, extra = _state["job"].ask("http", self.path, dict(self.headers), body)
        except Exception as ex:    # pylint: disable=broad-except
            status, payload, extra = 503, {"error": "The editor did not answer: %s" % ex}, {}
        self._send(status, payload, extra)


def serve(job, port):
    """Start listening near `port`; returns the port used. The server keeps running after this call returns."""
    _state["job"] = job
    last = None
    for candidate in range(int(port), int(port) + 10):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate), _Handler)
        except OSError as ex:
            last = ex
            continue
        httpd.daemon_threads = True
        _state["httpd"] = httpd
        threading.Thread(target=httpd.serve_forever, name="mcp-http", daemon=True).start()
        return candidate
    raise OSError("no free port near %s: %s" % (port, last))


def stop(job):
    httpd, _state["httpd"] = _state["httpd"], None
    if httpd is not None:
        httpd.shutdown()
        httpd.server_close()


HANDLERS = {"serve": serve, "stop": stop}
