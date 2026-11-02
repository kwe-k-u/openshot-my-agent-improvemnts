"""
 @file
 @brief LocalSend worker process: discovery, receiving and sending run here, away from the UI process

 The UI process starts this with:
     <python or exe> [launch.py] --localsend-worker <host> <port>
 and the worker connects back over a local, authenticated multiprocessing connection (like the import worker).
 The service inside uses as many threads as it needs (one per upload, a server thread per incoming request).

 UI -> worker:   ("cmd", id, name, args)        name: start, stop, discover, probe, send, retry, cancel, options
                 ("decision", request_id, accepted)
 worker -> UI:   ("reply", id, ok, value)
                 ("devices", [device, ...])
                 ("update", snapshot)            a transfer was added, changed state or moved forward
                 ("file", uid, path)             a received file is complete
                 ("finished", snapshot, error)   exactly once per transfer
                 ("request", request_id, snapshot)  an incoming offer; the UI answers with ("decision", ...)

 This module must not import Qt.
"""

import os
import sys
import threading

KEY_ENV = "OPENSHOT_LOCALSEND_KEY"


def worker_main(argv):
    """Entry point for `--localsend-worker <host> <port>`."""
    if len(argv) < 2:
        return 2
    host, port = argv[0], int(argv[1])
    try:
        authkey = bytes.fromhex(os.environ.pop(KEY_ENV, ""))
    except ValueError:
        return 2

    from multiprocessing.connection import Client
    try:
        conn = Client((host, port), authkey=authkey)
    except OSError:
        return 3

    from classes.localsend import DECISION_TIMEOUT, LocalSendService

    send_lock = threading.Lock()
    transfers = {}                  # uid -> Transfer, for cancel and retry
    waiting = {}                    # request id -> {"event", "accepted"}
    service = LocalSendService()

    def post(*message):
        with send_lock:
            try:
                conn.send(message)
            except (OSError, ValueError):
                os._exit(0)         # the UI process is gone

    def on_update(transfer):
        transfers[transfer.uid] = transfer
        post("update", transfer.snapshot())

    def on_request(transfer):
        transfers[transfer.uid] = transfer
        holder = {"event": threading.Event(), "accepted": False}
        request_id = transfer.uid
        waiting[request_id] = holder
        post("request", request_id, transfer.snapshot())
        holder["event"].wait(DECISION_TIMEOUT + 5)
        waiting.pop(request_id, None)
        return holder["accepted"]

    service.on_update = on_update
    service.on_request = on_request
    service.on_file = lambda transfer, path: post("file", transfer.uid, path)
    service.on_finished = lambda transfer, error: post("finished", transfer.snapshot(), error or "")
    service.on_devices = lambda devices: post("devices", devices)

    def run(name, args):
        if name == "start":
            alias, receive_dir = args
            if alias:
                service.alias = alias
            service.receive_dir = receive_dir
            service.start()
            return {"fingerprint": service.fingerprint, "alias": service.alias}
        if name == "stop":
            service.stop()
            return None
        if name == "discover":
            service.discover()
            return None
        if name == "probe":
            service._probe(args[0])
            return None
        if name == "options":
            options = args[0]
            service.parallel_files = max(1, int(options.get("parallel_files", service.parallel_files)))
            if options.get("receive_dir"):
                service.receive_dir = options["receive_dir"]
            return None
        if name == "send":
            device, paths = args
            from classes.localsend import certificate_fingerprint, ensure_certificate
            if not service.fingerprint:
                ensure_certificate()
                service.fingerprint = certificate_fingerprint()
            return service.start_send(device, paths).snapshot()
        if name == "retry":
            old = transfers.get(args[0])
            return service.retry(old).snapshot() if old is not None else None
        if name == "cancel":
            old = transfers.get(args[0])
            if old is not None:
                service.cancel(old)
            return None
        raise ValueError("unknown command " + name)

    def handle(cid, name, args):
        try:
            value = run(name, args)
            post("reply", cid, True, value)
        except Exception as ex:    # pylint: disable=broad-except
            post("reply", cid, False, "%s: %s" % (ex.__class__.__name__, ex))

    try:
        while True:
            message = conn.recv()
            kind = message[0]
            if kind == "cmd":
                # each command on its own thread: starting, scanning and offering can all take a while
                threading.Thread(target=handle, args=message[1:], daemon=True, name="localsend-cmd").start()
            elif kind == "decision":
                holder = waiting.get(message[1])
                if holder is not None:
                    holder["accepted"] = bool(message[2])
                    holder["event"].set()
    except (EOFError, OSError):
        pass                        # the UI process went away
    finally:
        try:
            service.stop()
        except Exception:    # pylint: disable=broad-except
            pass
        try:
            conn.close()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(worker_main(sys.argv[1:]))
