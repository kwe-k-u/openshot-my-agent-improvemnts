"""
 @file
 @brief The HTTP side of the MCP server (Streamable HTTP transport, JSON responses)

 Listens on 127.0.0.1 only. Every request needs "Authorization: Bearer <agent token>", and a request
 that carries an Origin header from anywhere but this computer is refused (protects against web pages
 trying to reach the server). Tool calls are handed to the Gateway, which checks permissions and runs
 them on the editor's UI thread. No Qt here.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from classes.logger import log

SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "This server controls the OpenShot-based video and thumbnail editor running on the user's computer. "
    "Call openshot_project_info first, then openshot_list_timeline / openshot_get_frame to see the edit. "
    "Times are in seconds, layers are track numbers (higher = on top). What you may do depends on the access "
    "level the user gave this agent; tools you may not use are not listed. Some actions ask the user first.")


def origin_ok(origin):
    if not origin:
        return True
    return (urlparse(origin).hostname or "") in ("localhost", "127.0.0.1", "::1")


def respond(gateway, path, headers, body):
    """The MCP request logic, independent of where the HTTP server runs. `headers` is a dict (any case).
    Returns (status, payload or None, extra headers)."""
    headers = {k.lower(): v for k, v in headers.items()}
    if urlparse(path).path.rstrip("/") not in ("/mcp", ""):
        return 404, {"error": "Use /mcp"}, {}
    if not origin_ok(headers.get("origin")):
        return 403, {"error": "Origin not allowed"}, {}
    auth = headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    agent = gateway.store.authenticate(token)
    if agent is None:
        gateway.audit.add(None, "(connect)", "rejected: missing or unknown token", "denied")
        return 401, {"error": "Invalid or missing token"}, {"WWW-Authenticate": 'Bearer realm="openshot-mcp"'}
    if gateway.store.data.get("paused"):
        return 503, {"jsonrpc": "2.0", "id": None,
                     "error": {"code": -32000, "message": "The user has paused all agent access in the editor."}}, {}
    try:
        message = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return 400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, {}
    if isinstance(message, list):
        replies = [r for r in (handle_message(gateway, agent, m) for m in message) if r is not None]
        return (200, replies, {}) if replies else (202, None, {})
    reply = handle_message(gateway, agent, message)
    return (202, None, {}) if reply is None else (200, reply, {})


def handle_message(gateway, agent, message):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    method, ident, params = message.get("method"), message.get("id"), message.get("params") or {}
    if ident is None:    # a notification: no reply
        return None
    try:
        if method == "initialize":
            wanted = params.get("protocolVersion")
            result = {"protocolVersion": wanted if wanted in SUPPORTED else SUPPORTED[1],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "openshot-editor", "version": "1.0"},
                      "instructions": INSTRUCTIONS}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": gateway.list_tools(agent)}
        elif method == "tools/call":
            result = gateway.call_tool(agent, params.get("name"), params.get("arguments") or {})
        else:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Method not found: %s" % method}}
        return {"jsonrpc": "2.0", "id": ident, "result": result}
    except Exception as ex:    # pylint: disable=broad-except
        log.warning("mcp request failed", exc_info=True)
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": str(ex)}}


class _Handler(BaseHTTPRequestHandler):
    gateway = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log.debug("mcp http: " + fmt, *args)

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
        # Read the body first, even for requests we refuse: unread data on a kept-alive connection breaks the reply
        length = int(self.headers.get("Content-Length") or 0)
        if length > 4 * 1024 * 1024:
            self.close_connection = True
            self._send(413, {"error": "Request too large"}, {"Connection": "close"})
            return
        body = self.rfile.read(length) if length else b""
        status, payload, extra = respond(self.gateway, self.path, dict(self.headers), body)
        self._send(status, payload, extra)


class RemoteMcpServer:
    """The same server, but its HTTP side runs in the MCP worker process (accepting connections, reading and
    parsing requests). Each request is handed to this process, where the Gateway checks permissions and runs the
    tool on the UI thread, exactly as before."""

    def __init__(self, gateway):
        from classes.worker_process import get_worker
        self.gateway = gateway
        self.worker = get_worker("mcp")
        self.worker.on_request = self._request
        self.port = None
        self.running = False
        self._job = []

    def _request(self, method, args):
        if method != "http":
            raise ValueError("unknown request " + method)
        path, headers, body = args
        return respond(self.gateway, path, headers, body)

    def start(self, port):
        from classes.worker_process import WorkerError
        try:
            self.port = self.worker.call("serve", int(port), timeout=30)
        except WorkerError as ex:
            raise OSError(str(ex)) from ex
        except RuntimeError as ex:
            raise OSError(str(ex).splitlines()[0]) from ex
        self.running = True
        log.info("MCP server (worker process %s) listening on http://127.0.0.1:%s/mcp", self.worker.pid, self.port)

    def stop(self):
        if self.running:
            try:
                self.worker.call("stop", timeout=10)
            except Exception:    # pylint: disable=broad-except
                pass
            self.running, self.port = False, None
            log.info("MCP server stopped")

    @property
    def url(self):
        return "http://127.0.0.1:%s/mcp" % self.port if self.port else ""


class McpServer:
    def __init__(self, gateway):
        self.gateway = gateway
        self.httpd = None
        self.thread = None
        self.port = None

    @property
    def running(self):
        return self.httpd is not None

    def start(self, port):
        handler = type("Handler", (_Handler,), {"gateway": self.gateway})
        last = None
        for candidate in range(int(port), int(port) + 10):
            try:
                self.httpd = ThreadingHTTPServer(("127.0.0.1", candidate), handler)
                self.port = candidate
                break
            except OSError as ex:
                last = ex
        if self.httpd is None:
            raise OSError("no free port near %s: %s" % (port, last))
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="mcp-http", daemon=True)
        self.thread.start()
        log.info("MCP server listening on http://127.0.0.1:%s/mcp", self.port)

    def stop(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
            self.port = None
            log.info("MCP server stopped")

    @property
    def url(self):
        return "http://127.0.0.1:%s/mcp" % self.port if self.port else ""
