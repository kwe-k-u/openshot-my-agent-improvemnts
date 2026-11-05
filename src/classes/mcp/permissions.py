"""
 @file
 @brief Who may do what: agents, permission categories and levels, folder scope, rate limit and audit log

 No Qt in here, so the rules can be tested on their own. Tokens are never stored: only their SHA-256 hash.
 Each agent has, per category, "allow", "ask" (the user is asked every time) or "deny", plus a list of folders
 that file paths in tool calls must stay inside, and a calls-per-minute limit.
"""

import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections import deque

CATEGORIES = [
    ("observe", "See", "Read the project, media, timeline and rendered frames"),
    ("edit", "Edit timeline", "Add, change and remove clips, text, effects and transitions; undo and redo"),
    ("import", "Import media", "Bring media files into the project (from the allowed folders)"),
    ("audio", "Audio tools", "Auto captions, noise removal, voice clean-up, silence cutting, beat-sync, music ducking"),
    ("thumbnail", "Thumbnail editor", "Create and change thumbnail / collage designs"),
    ("swap", "Swap media only", "Replace the pictures and videos inside a finished design (frames and clips) without moving, resizing or editing anything else"),
    ("export", "Export and save", "Write files: export videos and pictures, save projects (to the allowed folders)"),
    ("project", "Project control", "Open or replace projects and control the editor session"),
    ("raw", "Raw commands", "Run any editor command directly with the generic command tool"),
]
CATEGORY_IDS = [c[0] for c in CATEGORIES]

LEVELS = {
    "observer": ("Observer (read only)", {"observe": "allow"}),
    "swapper": ("Media swapper (replace pictures and videos, export)", {"observe": "allow", "swap": "allow", "import": "allow",
                                                                         "export": "allow"}),
    "editor": ("Editor", {"observe": "allow", "edit": "allow", "import": "allow", "audio": "allow", "thumbnail": "allow"}),
    "producer": ("Producer (editor + export)", {"observe": "allow", "edit": "allow", "import": "allow", "audio": "allow",
                                                 "thumbnail": "allow", "export": "ask"}),
    "admin": ("Full access", {c: "allow" for c in CATEGORY_IDS}),
}
MODES = ("allow", "ask", "deny")
DEFAULT_RATE = 120    # tool calls per minute


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AgentStore:
    """Settings of the MCP server and its agents, kept in one JSON file."""

    def __init__(self, path):
        self.path = path
        self.data = {"enabled": False, "port": 8765, "paused": False, "agents": []}
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            for key in self.data:
                if key in loaded:
                    self.data[key] = loaded[key]
        except (OSError, ValueError):
            pass
        for agent in self.data["agents"]:    # full access covers categories added after the agent was made
            if agent.get("level") == "admin":
                agent["categories"] = {c: agent["categories"].get(c, "allow") for c in CATEGORY_IDS}

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        temp = self.path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, indent=1)
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, self.path)

    # ---- agents
    @property
    def agents(self):
        return self.data["agents"]

    def get(self, agent_id):
        return next((a for a in self.agents if a["id"] == agent_id), None)

    def add_agent(self, name, level="observer"):
        """Create an agent. Returns (agent, token): the token is shown to the user once and cannot be recovered."""
        token = "osmcp_" + secrets.token_urlsafe(32)
        agent = {"id": uuid.uuid4().hex[:10], "name": name.strip() or "Agent", "token_hash": hash_token(token),
                 "level": level, "categories": dict(LEVELS[level][1]), "folders": [], "rate": DEFAULT_RATE,
                 "created": time.time(), "last_used": None, "calls": 0}
        self.agents.append(agent)
        self.save()
        return agent, token

    def new_token(self, agent_id):
        agent = self.get(agent_id)
        token = "osmcp_" + secrets.token_urlsafe(32)
        agent["token_hash"] = hash_token(token)
        self.save()
        return token

    def remove_agent(self, agent_id):
        self.data["agents"] = [a for a in self.agents if a["id"] != agent_id]
        self.save()

    def set_level(self, agent_id, level):
        agent = self.get(agent_id)
        agent["level"] = level
        agent["categories"] = dict(LEVELS[level][1])
        self.save()

    def authenticate(self, token):
        """The agent that owns this token, or None."""
        if not token:
            return None
        digest = hash_token(token)
        for agent in self.agents:
            if hmac.compare_digest(agent["token_hash"], digest):
                return agent
        return None

    def mode(self, agent, category):
        if category not in agent["categories"] and agent.get("level") == "admin":
            return "allow"    # full access also covers categories added after the agent was made
        return agent["categories"].get(category, "deny")


def within(path, folders):
    """True when `path` is inside one of `folders` (symlinks and .. resolved)."""
    try:
        real = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    except (OSError, ValueError):
        return False
    for folder in folders:
        try:
            root = os.path.realpath(os.path.abspath(os.path.expanduser(folder)))
            if os.path.commonpath([real, root]) == root:
                return True
        except (OSError, ValueError):
            continue
    return False


class RateLimiter:
    def __init__(self):
        self.calls = {}

    def allow(self, agent):
        now = time.monotonic()
        window = self.calls.setdefault(agent["id"], deque())
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= int(agent.get("rate") or DEFAULT_RATE):
            return False
        window.append(now)
        return True


class AuditLog:
    """The most recent tool calls, in memory and appended to a file."""

    def __init__(self, path=None, size=500):
        self.path = path
        self.entries = deque(maxlen=size)
        self.listeners = []

    def add(self, agent, tool, summary, outcome):
        entry = {"time": time.time(), "agent": agent["name"] if agent else "?", "tool": tool,
                 "summary": summary[:300], "outcome": outcome}
        self.entries.append(entry)
        if self.path:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry) + "\n")
            except OSError:
                pass
        for callback in list(self.listeners):
            try:
                callback(entry)
            except RuntimeError:
                self.listeners.remove(callback)
        return entry


# ---- which category an editor command belongs to
OBSERVE_SUFFIXES = (".get", ".list", ".properties", ".types", ".describe", ".status", ".overview", ".view",
                    ".strip", ".thumbnail", ".preview", ".capabilities", ".fonts", ".match", ".validate")
EXPORT_METHODS = {"export.start", "export.cancel", "project.save"}
PROJECT_METHODS = {"project.open", "session.show", "session.stop"}
IMPORT_METHODS = {"file.import"}
PATH_PARAMS = ("path", "output", "from_file", "mask")


def classify_method(method, params=None):
    """Category needed to run one editor command, e.g. "clip.set" -> "edit"."""
    if method in EXPORT_METHODS:
        return "export"
    if method in PROJECT_METHODS:
        return "project"
    if method in IMPORT_METHODS:
        return "import"
    if method.startswith(("export.", "operation.", "session.", "profile.")) or method.endswith(OBSERVE_SUFFIXES):
        return "observe"
    if method == "project.profile.get":
        return "observe"
    return "edit"


def command_needs(method, params):
    """All categories a command (or every command of a batch) needs: a set of category ids."""
    params = params or {}
    if method in ("edit.apply", "edit.bulk"):
        needed = {"edit"}
        for entry in params.get("commands", []) if isinstance(params.get("commands"), list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("method"), str):
                needed.add(classify_method(entry["method"].replace("effects.", "effect.", 1)))
        return needed
    return {classify_method(method)}


def command_paths(method, params):
    """File paths a command reads or writes, for folder checks."""
    found = []
    params = params or {}
    stack = [params]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if key in PATH_PARAMS and isinstance(value, str):
                    found.append(value)
                elif isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)
    return found
