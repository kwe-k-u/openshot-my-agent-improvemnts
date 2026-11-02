"""
 @file
 @brief Ties the MCP server to the editor: permission checks, running tools on the UI thread, asking the user

 HTTP requests arrive on server threads. The Gateway checks the agent's permissions, rate limit and folder scope
 there; the tool itself (and any "ask me first" prompt) then runs on the UI thread through the Bridge, because
 the editor's data and widgets may only be touched from there.
"""

import json
import os
import threading
import time

from qt_api import QtCore, QtWidgets, QObject, pyqtSignal, pyqtSlot

from classes import info
from classes.logger import log
from classes.mcp import permissions
from classes.mcp.server import McpServer, RemoteMcpServer
from classes.mcp.tools import Context, Deferred, Image, ToolError, build_tools

WAIT_SECONDS = 3600    # longest a tool call may take (speech to text can be slow)


class _Job:
    def __init__(self, fn):
        self.fn, self.event, self.result, self.error = fn, threading.Event(), None, None

    def run(self):
        try:
            self.result = self.fn()
        except BaseException as ex:    # pylint: disable=broad-except
            self.error = ex
        self.event.set()


class Bridge(QObject):
    request = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.request.connect(self._run, QtCore.Qt.QueuedConnection)

    @pyqtSlot(object)
    def _run(self, job):
        job.run()

    def call(self, fn):
        """Run fn on the UI thread and return its result (or raise its error)."""
        job = _Job(fn)
        if threading.current_thread() is threading.main_thread():
            job.run()
        else:
            self.request.emit(job)
            if not job.event.wait(WAIT_SECONDS):
                raise TimeoutError("the editor did not answer in time")
        if job.error is not None:
            raise job.error
        return job.result


class Gateway:
    def __init__(self, app, store, audit, bridge):
        self.store, self.audit, self.bridge = store, audit, bridge
        self.rate = permissions.RateLimiter()
        self.tools = build_tools()
        self.ctx = Context(app)
        self._saved = 0.0

    # ---- listing
    def list_tools(self, agent):
        listed = []
        for tool in self.tools.values():
            if self.store.mode(agent, tool.category) == "deny":
                continue
            listed.append({"name": tool.name, "description": tool.description, "inputSchema": tool.schema,
                           "annotations": {"readOnlyHint": tool.category == "observe", "openWorldHint": False}})
        return listed

    # ---- calling
    @staticmethod
    def _result(data, error=False):
        if isinstance(data, Image):
            import base64
            content = [{"type": "image", "data": base64.b64encode(data.png).decode("ascii"), "mimeType": "image/png"}]
            if data.text:
                content.append({"type": "text", "text": data.text})
            return {"content": content, "isError": False}
        text = data if isinstance(data, str) else json.dumps(data, default=str)
        return {"content": [{"type": "text", "text": text}], "isError": bool(error)}

    def _deny(self, agent, name, args, message, outcome="denied"):
        self.audit.add(agent, name, self._summary(args), outcome + ": " + message)
        return self._result(message, error=True)

    @staticmethod
    def _summary(args):
        try:
            return json.dumps(args, default=str)
        except (TypeError, ValueError):
            return str(args)

    def call_tool(self, agent, name, args):
        tool = self.tools.get(name)
        if tool is None or not isinstance(args, dict):
            return self._deny(agent, str(name), args, "Unknown tool or bad arguments.", "error")
        if not self.rate.allow(agent):
            return self._deny(agent, name, args, "Too many calls: this agent is limited to %s per minute." % agent.get("rate"), "rate-limited")
        try:
            needs = tool.needs(args)
        except Exception:    # pylint: disable=broad-except
            return self._deny(agent, name, args, "Bad arguments.", "error")
        modes = {c: self.store.mode(agent, c) for c in needs}
        blocked = sorted(c for c, m in modes.items() if m == "deny")
        if blocked:
            names = {c[0]: c[1] for c in permissions.CATEGORIES}
            return self._deny(agent, name, args, "Not permitted: this agent has no access to '%s'. The user can change this in the editor (File > AI Agents)." %
                              "', '".join(names[c] for c in blocked))
        folders = agent.get("folders") or []
        for path in tool.paths(args):
            if path and not permissions.within(path, folders):
                where = ("allowed folders: " + ", ".join(folders)) if folders else "no folders are allowed for this agent"
                return self._deny(agent, name, args, "Path not allowed (%s): %s" % (where, path))
        ask = sorted(c for c, m in modes.items() if m == "ask")

        activity = self.ctx.activity

        def run_here():
            if ask and not self.approve(agent, tool, args, ask):
                return ("denied", None)
            step = activity.begin(self.ctx, agent, tool, args)
            activity.focus(self.ctx, tool, args)
            call_args = dict(args, _agent_id=agent.get("id", "")) if name == "openshot_agent_undo" else args
            try:
                result = tool.handler(self.ctx, call_args)
            except BaseException:
                activity.end(step)
                raise
            activity.end(step, isinstance(result, Deferred))
            return ("ok", result)

        try:
            state, data = self.bridge.call(run_here)
            if state == "denied":
                return self._deny(agent, name, args, "The user declined this action.")
            if isinstance(data, Deferred):
                if not data.event.wait(WAIT_SECONDS):
                    raise TimeoutError("timed out")
                if data.error:
                    raise ToolError(str(data.error))
                data = data.result
            agent["calls"] = agent.get("calls", 0) + 1
            agent["last_used"] = time.time()
            if time.time() - self._saved > 10:
                self._saved = time.time()
                self.store.save()
            self.audit.add(agent, name, self._summary(args), "ok")
            return self._result(data)
        except ToolError as ex:
            self.audit.add(agent, name, self._summary(args), "error: %s" % ex)
            return self._result(str(ex), error=True)
        except Exception as ex:    # pylint: disable=broad-except
            log.warning("MCP tool %s failed", name, exc_info=True)
            self.audit.add(agent, name, self._summary(args), "error: %s" % ex)
            return self._result("%s: %s" % (type(ex).__name__, ex), error=True)

    # ---- asking the user (UI thread)
    def approve(self, agent, tool, args, categories):
        box = QtWidgets.QMessageBox(self.ctx.window)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle("AI agent request")
        box.setText("%s wants to run '%s'." % (agent["name"], tool.name))
        detail = self._summary(args)
        box.setInformativeText("%s\n\nThis needs your OK (%s)." % (detail[:600], ", ".join(categories)))
        once = box.addButton("Allow once", QtWidgets.QMessageBox.AcceptRole)
        always = box.addButton("Always allow this", QtWidgets.QMessageBox.YesRole)
        deny = box.addButton("Deny", QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(deny)
        box.exec_()
        chosen = box.clickedButton()
        if chosen is always:
            for category in categories:
                agent["categories"][category] = "allow"
            self.store.save()
            return True
        return chosen is once


class McpManager(QObject):
    """Owns the settings, the server and the gateway for one running editor."""

    def __init__(self, window):
        super().__init__(window)
        from classes.app import get_app
        self.window = window
        path = os.environ.get("OPENSHOT_MCP_SETTINGS") or os.path.join(info.USER_PATH, "mcp_agents.json")
        self.store = permissions.AgentStore(path)
        self.audit = permissions.AuditLog(os.path.join(os.path.dirname(path), "mcp_audit.log"))
        self.bridge = Bridge()
        self.gateway = Gateway(get_app(), self.store, self.audit, self.bridge)
        self.server = RemoteMcpServer(self.gateway)
        self.error = ""
        self.apply()

    def apply(self):
        """Start or stop the server to match the settings."""
        self.error = ""
        try:
            if self.store.data["enabled"] and not self.server.running:
                try:
                    self.server.start(self.store.data["port"])
                except OSError as ex:
                    if isinstance(self.server, McpServer):
                        raise
                    log.warning("MCP worker process unavailable (%s); serving from the editor process", ex)
                    self.server = McpServer(self.gateway)
                    self.server.start(self.store.data["port"])
            elif not self.store.data["enabled"] and self.server.running:
                self.server.stop()
        except OSError as ex:
            self.error = str(ex)
            log.warning("MCP server could not start: %s", ex)

    def shutdown(self):
        self.server.stop()

    def show_settings(self):
        from windows.mcp_settings import McpSettingsDialog
        dialog = McpSettingsDialog(self, self.window)
        dialog.exec_()
