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

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = urlparse(origin).hostname or ""
        return host in ("localhost", "127.0.0.1", "::1")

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
        if urlparse(self.path).path.rstrip("/") not in ("/mcp", ""):
            self._send(404, {"error": "Use /mcp"})
            return
        if not self._origin_ok():
            self._send(403, {"error": "Origin not allowed"})
            return
        auth = self.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        agent = self.gateway.store.authenticate(token)
        if agent is None:
            self.gateway.audit.add(None, "(connect)", "rejected: missing or unknown token", "denied")
            self._send(401, {"error": "Invalid or missing token"}, {"WWW-Authenticate": 'Bearer realm="openshot-mcp"'})
            return
        if self.gateway.store.data.get("paused"):
            self._send(503, {"jsonrpc": "2.0", "id": None,
                             "error": {"code": -32000, "message": "The user has paused all agent access in the editor."}})
            return
        try:
            message = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            return
        if isinstance(message, list):
            replies = [r for r in (self._handle(agent, m) for m in message) if r is not None]
            if replies:
                self._send(200, replies)
            else:
                self._send(202)
            return
        reply = self._handle(agent, message)
        if reply is None:
            self._send(202)
        else:
            self._send(200, reply)

    def _handle(self, agent, message):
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
                result = {"tools": self.gateway.list_tools(agent)}
            elif method == "tools/call":
                result = self.gateway.call_tool(agent, params.get("name"), params.get("arguments") or {})
            else:
                return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Method not found: %s" % method}}
            return {"jsonrpc": "2.0", "id": ident, "result": result}
        except Exception as ex:    # pylint: disable=broad-except
            log.warning("mcp request failed", exc_info=True)
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": str(ex)}}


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
