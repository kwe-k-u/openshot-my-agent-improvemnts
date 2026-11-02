"""
 @file
 @brief LocalSend (v2 protocol) receiver and sender, so files can move between the editor and other devices

 LocalSend is an open source app (https://localsend.org) for sending files over the local network. This module speaks
 its open REST protocol: devices find each other with UDP multicast (or a scan of the local subnet), the sender asks
 permission with prepare-upload, then streams each file with upload. Nothing here touches Qt; the UI supplies
 callbacks. Callbacks run on service threads.

 The receiver is off until start() is called, and every incoming transfer needs an explicit accept from the user.
"""

import datetime
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from classes import info
from classes.logger import log

PORT = 53317
MULTICAST_GROUP = "224.0.0.167"
PROTOCOL_VERSION = "2.0"
API = "/api/localsend/v2"
CHUNK = 1024 * 64
SEND_BUFFER = 64 * 1024     # small OS send buffer, so the "sent" counter follows what really left the machine
DEFAULT_PARALLEL_FILES = 2
CONNECT_TIMEOUT = 1.5
DECISION_TIMEOUT = 120      # seconds the receiving user has to accept
STALL_SECONDS = 30          # a transfer with no data for this long is failed and its session freed
PROGRESS_INTERVAL = 0.1     # seconds between progress updates for the UI
SENDER_DECISION_TIMEOUT = DECISION_TIMEOUT + 15
CERT_FILE = os.path.join(info.USER_PATH, "localsend_cert.pem")
KEY_FILE = os.path.join(info.USER_PATH, "localsend_key.pem")

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".wmv", ".flv"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".tif", ".tiff"}
AUDIO_EXT = {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".opus"}


def file_type_for(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    return "text" if ext in (".txt", ".md") else "other"


def safe_file_name(name):
    """Only the last path part, with nothing a filesystem would reject. Never a path that escapes the folder."""
    name = os.path.basename(str(name).replace("\\", "/")).strip().strip(".")
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)
    return name or "file"


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    path, count = os.path.join(folder, name), 1
    while os.path.exists(path):
        path = os.path.join(folder, "%s (%d)%s" % (base, count, ext))
        count += 1
    return path


def local_addresses():
    """IPv4 addresses of this machine on real networks."""
    found = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))     # no packet is sent; this only picks the outgoing interface
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(item[4][0])
    except OSError:
        pass
    return sorted(ip for ip in found if not ip.startswith("127.") and not ip.startswith("169.254."))


def ensure_certificate():
    """A self-signed certificate, created once. LocalSend identifies a device by the SHA-256 of this certificate."""
    if os.path.exists(CERT_FILE) and os.path.exists(KEY_FILE):
        return
    os.makedirs(info.USER_PATH, exist_ok=True)
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        # Not every build ships the cryptography package; the openssl tool does the same job.
        import subprocess
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                        "-subj", "/CN=LocalSend User", "-keyout", KEY_FILE, "-out", CERT_FILE],
                       check=True, capture_output=True, timeout=60)
        return
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "LocalSend User")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650)).sign(key, hashes.SHA256()))
    with open(KEY_FILE, "wb") as handle:
        handle.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                       serialization.NoEncryption()))
    with open(CERT_FILE, "wb") as handle:
        handle.write(cert.public_bytes(serialization.Encoding.PEM))


def certificate_fingerprint():
    with open(CERT_FILE, "rb") as handle:
        der = ssl.PEM_cert_to_DER_cert(handle.read().decode("ascii"))
    return hashlib.sha256(der).hexdigest()


class Transfer:
    """One incoming or outgoing batch of files."""

    def __init__(self, session_id, peer, files, direction):
        self.uid = uuid.uuid4().hex             # stable id, also across the worker process boundary
        self.session_id, self.peer, self.direction = session_id, peer, direction
        self.lock = threading.Lock()
        self.aborting = False                   # one file of a parallel batch failed: stop the others
        self.attempt = 1                        # 2 and up after a retry
        self.files = files                      # {file_id: {"id", "fileName", "size", "fileType"}}
        self.tokens = {}                        # receiving: file_id -> token
        self.paths = {}                         # receiving: file_id -> destination path
        self.done = set()
        self.total = sum(int(f.get("size", 0)) for f in files.values())
        self.sent = 0                           # bytes moved so far, in either direction
        self.cancelled = False
        self.state = "waiting"                  # waiting, active, done, failed or cancelled
        self.error = ""
        self.finished = False
        self.conns = set()                      # the connections in use, so cancel can interrupt them
        self.last_activity = time.monotonic()
        self.last_emit = 0.0
        self.started = None                     # when data first started to move
        self.ended = None
        self.speed = 0.0                        # bytes per second: smoothed while active, the average once finished
        self._sample = None                     # (time, bytes) the speed is measured from

    @property
    def active(self):
        return not self.finished

    def add_bytes(self, count):
        with self.lock:
            self.sent += count

    SNAPSHOT = ("uid", "session_id", "peer", "direction", "total", "sent", "cancelled", "state", "error", "finished",
                "speed", "attempt")

    def snapshot(self):
        """Plain data for the UI process (the service runs in a worker process)."""
        data = {name: getattr(self, name) for name in self.SNAPSHOT}
        data["files"] = self.files
        data["paths"] = self.paths
        data["done"] = sorted(self.done)
        return data

    @classmethod
    def from_snapshot(cls, data):
        transfer = cls(data["session_id"], data["peer"], data["files"], data["direction"])
        transfer.apply(data)
        return transfer

    def apply(self, data):
        for name in self.SNAPSHOT:
            setattr(self, name, data[name])
        self.files, self.paths, self.done = data["files"], data["paths"], set(data["done"])


class LocalSendService:
    """Discovery, receiving and sending.

    Callbacks (all optional, any thread):
      on_devices(list of device dicts)
      on_request(transfer) -> bool            blocks until the user decides
      on_update(transfer)                     new transfer, state change or (throttled) progress
      on_file(transfer, path)                 a received file is complete
      on_finished(transfer, error_or_None)    exactly once per transfer, also for failures and cancels
    """

    def __init__(self, alias=None, receive_dir=None):
        self.alias = alias or ("OpenShot " + socket.gethostname())
        self.receive_dir = receive_dir
        self.on_devices = self.on_request = self.on_update = self.on_file = self.on_finished = None
        self.fingerprint = ""
        self.devices = {}                       # fingerprint -> {"alias", "ip", "port", "protocol", ...}
        self.sessions = {}                      # receiving sessions by id
        self.lock = threading.Lock()
        self.parallel_files = DEFAULT_PARALLEL_FILES
        self.server = None
        self.running = False
        self._stop = threading.Event()
        self._sock = None

    # ---------- identity ----------

    def device_info(self, announce=False):
        return {"alias": self.alias, "version": PROTOCOL_VERSION, "deviceModel": "OpenShot",
                "deviceType": "desktop", "fingerprint": self.fingerprint, "port": PORT, "protocol": "https",
                "download": False, "announce": announce}

    # ---------- lifecycle ----------

    def start(self):
        """Begin receiving and announcing. Raises OSError if the port is taken."""
        if self.running:
            return
        ensure_certificate()
        self.fingerprint = certificate_fingerprint()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(CERT_FILE, KEY_FILE)
        service = self

        class Handler(_Handler):
            owner = service

        self.server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
        self.server.daemon_threads = True
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self._stop.clear()
        self.running = True
        threading.Thread(target=self.server.serve_forever, name="localsend-http", daemon=True).start()
        threading.Thread(target=self._listen, name="localsend-multicast", daemon=True).start()
        threading.Thread(target=self._reap, name="localsend-reaper", daemon=True).start()
        self.discover()
        log.info("LocalSend listening on port %d as %s", PORT, self.alias)

    def stop(self):
        self.running = False
        self._stop.set()
        for transfer in list(self.sessions.values()):
            self.cancel(transfer)
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except OSError:
                pass
            self.server = None
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        self.sessions.clear()

    # ---------- transfer bookkeeping ----------

    def _update(self, transfer, force=True):
        """Tell the UI about a change. Byte progress (force=False) is limited to a few updates a second."""
        now = time.monotonic()
        transfer.last_activity = now
        if transfer.state == "active" and not transfer.finished:
            if transfer.started is None:
                transfer.started, transfer._sample = now, (now, transfer.sent)
            elif now - transfer._sample[0] >= 0.5:
                rate = (transfer.sent - transfer._sample[1]) / (now - transfer._sample[0])
                transfer.speed = rate if not transfer.speed else 0.6 * transfer.speed + 0.4 * rate
                transfer._sample = (now, transfer.sent)
        if self.on_update and (force or now - transfer.last_emit >= PROGRESS_INTERVAL):
            transfer.last_emit = now
            self.on_update(transfer)

    def _finish(self, transfer, error=None):
        """Record the outcome once, free the session and tell the UI. Safe to call from any thread, repeatedly."""
        with self.lock:
            if transfer.finished:
                return
            transfer.finished = True
        self.sessions.pop(transfer.session_id, None)
        transfer.ended = time.monotonic()
        if transfer.started and transfer.ended > transfer.started:
            transfer.speed = transfer.sent / (transfer.ended - transfer.started)
        transfer.error = error or ""
        transfer.state = "done" if not error else ("cancelled" if error.startswith("Cancelled") else "failed")
        if error and transfer.direction == "receive":
            for file_id, path in transfer.paths.items():
                if file_id not in transfer.done:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        if self.on_update:
            self.on_update(transfer)
        if self.on_finished:
            self.on_finished(transfer, error)

    def cancel(self, transfer, error="Cancelled"):
        """Stop a transfer now, whatever it is waiting on."""
        if transfer.finished:
            return
        transfer.cancelled = True
        for conn in list(transfer.conns):
            # shutdown wakes a thread that is blocked reading from the socket; close alone may not
            try:
                if conn.sock is not None:
                    conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        if transfer.direction == "receive":
            self._finish(transfer, error)

    def _reap(self):
        """Fail transfers whose sender went quiet, so they can't block later ones."""
        while not self._stop.wait(3.0):
            now = time.monotonic()
            for transfer in list(self.sessions.values()):
                if now - transfer.last_activity > STALL_SECONDS:
                    self.cancel(transfer, "The other device stopped sending")

    # ---------- discovery ----------

    def _multicast_socket(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", PORT))
        for ip in local_addresses() or ["0.0.0.0"]:
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                struct.pack("4s4s", socket.inet_aton(MULTICAST_GROUP), socket.inet_aton(ip)))
            except OSError:
                pass
        sock.settimeout(1.0)
        return sock

    def _listen(self):
        try:
            self._sock = sock = self._multicast_socket()
        except OSError as ex:
            log.warning("LocalSend multicast unavailable (%s); use Scan Network instead", ex)
            return
        while not self._stop.is_set():
            try:
                data, (ip, _port) = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                peer = json.loads(data.decode("utf-8"))
            except ValueError:
                continue
            if not self._remember(peer, ip):
                continue
            if peer.get("announce"):
                threading.Thread(target=self._answer, args=(peer, ip), daemon=True).start()

    def _answer(self, peer, ip):
        """Reply to an announcement by registering with the sender; fall back to a multicast reply."""
        try:
            self._request(ip, peer.get("port", PORT), peer.get("protocol", "https"), "POST", API + "/register",
                          json.dumps(self.device_info()).encode("utf-8"), timeout=CONNECT_TIMEOUT).close()
        except (OSError, http.client.HTTPException):
            self._announce(False)

    def _announce(self, announce=True):
        data = json.dumps(self.device_info(announce)).encode("utf-8")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            for ip in local_addresses() or ["0.0.0.0"]:
                try:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                    sock.sendto(data, (MULTICAST_GROUP, PORT))
                except OSError:
                    pass

    def discover(self):
        """Announce on multicast and scan the local /24 networks, for networks that block multicast."""
        threading.Thread(target=self._discover, name="localsend-scan", daemon=True).start()

    def _discover(self):
        self._announce(True)
        own = set(local_addresses())
        targets = []
        for ip in own:
            prefix = ip.rsplit(".", 1)[0]
            targets += ["%s.%d" % (prefix, n) for n in range(1, 255) if "%s.%d" % (prefix, n) not in own]
        with ThreadPoolExecutor(max_workers=64) as pool:
            list(pool.map(self._probe, targets))

    def _probe(self, ip):
        if self._stop.is_set():
            return
        for protocol in ("https", "http"):
            try:
                response = self._request(ip, PORT, protocol, "POST", API + "/register",
                                         json.dumps(self.device_info()).encode("utf-8"), timeout=0.6)
                peer = json.loads(response.read().decode("utf-8"))
                response.close()
                self._remember(peer, ip, protocol)
                return
            except (OSError, ValueError, http.client.HTTPException):
                continue

    def _remember(self, peer, ip, protocol=None):
        fingerprint = peer.get("fingerprint")
        if not fingerprint or fingerprint == self.fingerprint or not peer.get("alias"):
            return False
        entry = {"alias": str(peer["alias"]), "ip": ip, "port": int(peer.get("port", PORT)),
                 "protocol": protocol or peer.get("protocol", "https"), "fingerprint": fingerprint,
                 "deviceType": peer.get("deviceType", ""), "deviceModel": peer.get("deviceModel", "")}
        with self.lock:
            changed = self.devices.get(fingerprint) != entry
            self.devices[fingerprint] = entry
        if changed and self.on_devices:
            self.on_devices(self.device_list())
        return True

    def device_list(self):
        with self.lock:
            return sorted(self.devices.values(), key=lambda d: d["alias"].lower())

    # ---------- http client helper ----------

    @staticmethod
    def _connection(ip, port, protocol, timeout):
        if protocol == "https":
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE         # devices use self-signed certificates
            # Current LocalSend apps also ask the sender for its certificate (mutual TLS) and answer a sender that
            # offers none with the TLS alert "certificate required". Present ours.
            try:
                ensure_certificate()
                context.load_cert_chain(CERT_FILE, KEY_FILE)
            except Exception:    # pylint: disable=broad-except
                log.warning("LocalSend: could not load the device certificate for sending", exc_info=True)
            return http.client.HTTPSConnection(ip, port, timeout=timeout, context=context)
        return http.client.HTTPConnection(ip, port, timeout=timeout)

    @classmethod
    def _request(cls, ip, port, protocol, method, path, body=None, timeout=10, headers=None):
        connection = cls._connection(ip, port, protocol, timeout)
        head = {"Content-Type": "application/json"}
        head.update(headers or {})
        connection.request(method, path, body=body, headers=head)
        response = connection.getresponse()
        response._connection = connection               # keep it alive until the response is closed
        return response

    # ---------- sending ----------

    def send(self, device, paths):
        """Offer files to a device and upload them if accepted. Blocks until done and returns the Transfer."""
        return self._run_send(self.prepare_send(device, paths))

    def start_send(self, device, paths):
        """Like send() but on a thread; returns the Transfer at once so it can be cancelled."""
        transfer = self.prepare_send(device, paths)
        threading.Thread(target=self._run_send, args=(transfer,), name="localsend-send", daemon=True).start()
        return transfer

    def retry(self, transfer):
        """Send the same files to the same device again (after a failure or a cancel)."""
        paths = [f["path"] for f in transfer.files.values() if f.get("path") and os.path.isfile(f["path"])]
        if not paths:
            raise OSError("The files of that transfer are no longer there")
        again = self.start_send(transfer.peer, paths)
        again.attempt = transfer.attempt + 1
        return again

    def probe(self, ip):
        return self._probe(ip)

    def prepare_send(self, device, paths):
        files = {}
        for path in paths:
            name = os.path.basename(path)
            file_id = uuid.uuid4().hex
            files[file_id] = {"id": file_id, "fileName": name, "size": os.path.getsize(path),
                              "fileType": file_type_for(name), "path": path}
        transfer = Transfer("", device, files, "send")
        self._update(transfer)
        return transfer

    def _run_send(self, transfer):
        device, files = transfer.peer, transfer.files
        error = None
        try:
            offer = {"info": self.device_info(),
                     "files": {fid: {k: v for k, v in f.items() if k != "path"} for fid, f in files.items()}}
            connection = self._connection(device["ip"], device["port"], device["protocol"], SENDER_DECISION_TIMEOUT)
            transfer.conns.add(connection)
            connection.request("POST", API + "/prepare-upload", body=json.dumps(offer).encode("utf-8"),
                               headers={"Content-Type": "application/json"})
            response = self._get_response(transfer, connection, SENDER_DECISION_TIMEOUT)
            status, payload = response.status, response.read()
            connection.close()
            transfer.conns.discard(connection)
            if status == 403:
                raise PermissionError("The other device declined the transfer")
            if status == 409:
                raise PermissionError("The other device is busy with another transfer")
            if status == 429:
                raise PermissionError("Too many requests, try again shortly")
            if status not in (200, 204):
                raise OSError("Unexpected reply (%d) from the other device" % status)
            reply = json.loads(payload.decode("utf-8")) if status == 200 else {"sessionId": "", "files": {}}
            transfer.session_id = reply.get("sessionId", "")
            transfer.state = "active"
            self._update(transfer)
            jobs = [(files[fid], token) for fid, token in reply.get("files", {}).items() if fid in files]
            workers = max(1, min(int(self.parallel_files or 1), len(jobs) or 1))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="localsend-upload") as pool:
                futures = [pool.submit(self._upload, device, transfer, spec, token) for spec, token in jobs]
                failure = None
                for future in futures:
                    try:
                        future.result()
                    except Exception as ex:    # pylint: disable=broad-except
                        if failure is None or str(failure).startswith("Stopped after"):
                            failure = ex
                        self._abort_connections(transfer)
                if failure is not None:
                    raise failure
        except Exception as ex:    # pylint: disable=broad-except
            # Whatever went wrong, the transfer must end so the UI never shows it stuck.
            if transfer.cancelled:
                error = "Cancelled"
            elif isinstance(ex, (socket.timeout, TimeoutError)):
                error = "The other device did not respond in time"
            elif isinstance(ex, ssl.SSLError) and "CERTIFICATE_REQUIRED" in str(ex).upper():
                error = ("The other device wants proof of who is sending (a client certificate) and did not accept "
                         "ours. Try again; if it keeps failing, delete localsend_cert.pem and localsend_key.pem in "
                         "the OpenShot user folder so a new one is made.")
            elif isinstance(ex, ConnectionRefusedError):
                error = "The other device is not accepting connections (is LocalSend running?)"
            else:
                error = str(ex) or ex.__class__.__name__
            if transfer.session_id:
                self._cancel_remote(device, transfer.session_id)
        self._finish(transfer, error)
        return transfer

    @staticmethod
    def _get_response(transfer, connection, timeout):
        """getresponse(), but noticing a cancel within a fraction of a second while the other user decides.

        A select() on the socket can't be used: TLS data (session tickets) makes it readable before any reply.
        """
        deadline = time.monotonic() + timeout
        while True:
            sock = connection.sock
            if transfer.cancelled or sock is None:
                connection.close()
                raise OSError("Cancelled")
            sock.settimeout(0.25)
            try:
                response = connection.getresponse()
            except socket.timeout:
                if time.monotonic() > deadline:
                    connection.close()
                    raise
                continue
            sock.settimeout(15)
            return response

    @staticmethod
    def _abort_connections(transfer):
        """One file failed: stop the other uploads of the batch at once."""
        transfer.aborting = True
        for conn in list(transfer.conns):
            try:
                if conn.sock is not None:
                    conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _upload(self, device, transfer, spec, token):
        if transfer.cancelled or transfer.aborting:
            raise OSError("Cancelled" if transfer.cancelled else "Stopped after another file failed")
        connection = self._connection(device["ip"], device["port"], device["protocol"], 60)
        transfer.conns.add(connection)
        connection.connect()
        try:
            connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER)
        except OSError:
            pass
        query = "?sessionId=%s&fileId=%s&token=%s" % (transfer.session_id, spec["id"], token)
        connection.putrequest("POST", API + "/upload" + query)
        connection.putheader("Content-Type", "application/octet-stream")
        connection.putheader("Content-Length", str(spec["size"]))
        connection.endheaders()
        with open(spec["path"], "rb") as handle:
            while True:
                if transfer.cancelled or transfer.aborting:
                    connection.close()
                    raise OSError("Cancelled" if transfer.cancelled else "Stopped after another file failed")
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                connection.send(chunk)
                transfer.add_bytes(len(chunk))
                self._update(transfer, False)
        response = connection.getresponse()
        response.read()
        connection.close()
        transfer.conns.discard(connection)
        if response.status != 200:
            raise OSError("%s was not accepted (%d)" % (spec["fileName"], response.status))
        transfer.done.add(spec["id"])
        self._update(transfer)

    def _cancel_remote(self, device, session_id):
        try:
            self._request(device["ip"], device["port"], device["protocol"], "POST",
                          API + "/cancel?sessionId=" + session_id, b"", timeout=CONNECT_TIMEOUT).close()
        except (OSError, http.client.HTTPException):
            pass


class _Handler(BaseHTTPRequestHandler):
    owner = None            # set per server by LocalSendService.start()
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, fmt, *args):
        log.debug("LocalSend: " + fmt, *args)

    def _reply(self, status, payload=None):
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            self.close_connection = True      # the other side already left (cancelled or timed out)

    def _json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 5 * 1024 * 1024:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

    def do_GET(self):
        if urlparse(self.path).path in (API + "/info", "/api/localsend/v1/info"):
            return self._reply(200, self.owner.device_info())
        return self._reply(404, {"message": "Not found"})

    def do_POST(self):
        route = urlparse(self.path)
        try:
            if route.path == API + "/register":
                peer = self._json_body()
                self.owner._remember(peer, self.client_address[0])
                return self._reply(200, self.owner.device_info())
            if route.path == API + "/prepare-upload":
                return self._prepare(self._json_body())
            if route.path == API + "/upload":
                return self._upload(parse_qs(route.query))
            if route.path == API + "/cancel":
                session = self.owner.sessions.get(parse_qs(route.query).get("sessionId", [""])[0])
                if session:
                    self.owner._finish(session, "Cancelled by the sender")
                return self._reply(200)
        except (ValueError, KeyError, TypeError):
            return self._reply(400, {"message": "Invalid request"})
        return self._reply(404, {"message": "Not found"})

    def _prepare(self, body):
        owner = self.owner
        peer = body.get("info") or {}
        raw_files = body.get("files") or {}
        if not raw_files or not isinstance(raw_files, dict):
            return self._reply(400, {"message": "No files"})
        if any(t.active for t in owner.sessions.values()):
            return self._reply(409, {"message": "Blocked by another session"})
        if not owner.receive_dir:
            return self._reply(403, {"message": "Receiving is not set up"})
        files = {}
        for file_id, spec in raw_files.items():
            files[str(file_id)] = {"id": str(file_id), "fileName": safe_file_name(spec.get("fileName", "file")),
                                   "size": max(0, int(spec.get("size", 0))),
                                   "fileType": str(spec.get("fileType", "other"))}
        transfer = Transfer(secrets.token_hex(16), {"alias": str(peer.get("alias", "Unknown")),
                                                    "ip": self.client_address[0]}, files, "receive")
        accepted = bool(owner.on_request and owner.on_request(transfer))
        if not accepted:
            return self._reply(403, {"message": "Declined"})
        os.makedirs(owner.receive_dir, exist_ok=True)
        for file_id, spec in files.items():
            transfer.tokens[file_id] = secrets.token_hex(16)
            transfer.paths[file_id] = unique_path(owner.receive_dir, spec["fileName"])
            open(transfer.paths[file_id], "ab").close()      # reserve the name so parallel offers can't collide
        transfer.state = "active"
        owner.sessions[transfer.session_id] = transfer
        owner._update(transfer)
        return self._reply(200, {"sessionId": transfer.session_id, "files": transfer.tokens})

    def _body_chunks(self):
        """The request body as it arrives: by Content-Length, chunked (what the official app may use), or until close."""
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            while True:
                size = int(self.rfile.readline(1024).split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    while self.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                        pass                    # trailers
                    return
                left = size
                while left:
                    data = self.rfile.read(min(CHUNK, left))
                    if not data:
                        raise OSError("The connection was lost")
                    left -= len(data)
                    yield data
                self.rfile.readline(1024)       # the CRLF after each chunk
        elif self.headers.get("Content-Length") is not None:
            left = int(self.headers["Content-Length"])
            while left:
                data = self.rfile.read(min(CHUNK, left))
                if not data:
                    raise OSError("The connection was lost")
                left -= len(data)
                yield data
        else:
            self.close_connection = True
            while True:
                data = self.rfile.read(CHUNK)
                if not data:
                    return
                yield data

    def _upload(self, query):
        owner = self.owner
        session = owner.sessions.get(query.get("sessionId", [""])[0])
        file_id = query.get("fileId", [""])[0]
        token = query.get("token", [""])[0]
        if not session or session.cancelled or not secrets.compare_digest(session.tokens.get(file_id, ""), token):
            return self._reply(403, {"message": "Invalid session"})
        if self.client_address[0] != session.peer.get("ip"):
            return self._reply(403, {"message": "Wrong sender"})
        handle_for_cancel = _SocketHandle(self.connection)  # lets cancel and the reaper interrupt a blocked read
        session.conns.add(handle_for_cancel)
        path = session.paths[file_id]
        received = 0
        try:
            with open(path, "wb") as handle:
                for chunk in self._body_chunks():
                    if session.cancelled:
                        raise OSError("Cancelled")
                    handle.write(chunk)
                    received += len(chunk)
                    session.add_bytes(len(chunk))
                    owner._update(session, False)
            declared = session.files[file_id]["size"]
            if received != declared:
                # Other LocalSend apps don't insist on it either (the file may have changed after it was offered)
                log.warning("LocalSend: %s arrived as %d bytes, offered as %d",
                            session.files[file_id]["fileName"], received, declared)
        except (OSError, ValueError) as ex:
            owner._finish(session, "Cancelled" if session.cancelled else (str(ex) or "Transfer failed"))
            self.close_connection = True
            return None
        finally:
            session.conns.discard(handle_for_cancel)
        session.done.add(file_id)
        owner._update(session)
        if owner.on_file:
            owner.on_file(session, path)
        self._reply(200)
        if len(session.done) == len(session.files):
            owner._finish(session, None)
        return None


class _SocketHandle:
    """Just enough of an HTTP connection (sock + close) for LocalSendService.cancel() to interrupt a socket."""

    def __init__(self, sock):
        self.sock = sock

    def close(self):
        pass
