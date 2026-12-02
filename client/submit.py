"""Standalone snapshot submitter. Install a copy under each skill's scripts directory."""
import argparse
from contextlib import contextmanager
from ipaddress import ip_address, ip_network
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

TASKS = {
    "walmart-search-snapshot": "natural-search",
    "walmart-sponsored-search-snapshot": "sponsored-search",
    "walmart-competitor-rank-snapshot": "competitor-rank",
    "walmart-competitor-snapshot": "competitor-item",
    "walmart-inventory-snapshot": "inventory",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(json.dumps(value, ensure_ascii=False).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        finally:
            stream.close()
            try:
                if sys.exc_info()[0] is None:
                    tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)


@contextmanager
def exclusive(state):
    state.mkdir(parents=True, exist_ok=True)
    with (state / ".lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def call(base, path, payload=None, key=None):
    headers = {}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers.update({"Content-Type": "application/json", "Idempotency-Key": key})
    request = Request(base + path, data=data, headers=headers)
    try:
        with build_opener(NoRedirect()).open(request, timeout=60) as response:
            return json.load(response)
    except HTTPError as exc:
        exc.add_note(exc.read(2048).decode("utf-8", errors="replace"))
        raise


def allows_http(host):
    if host == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    private_networks = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
    return address.is_loopback or any(address in ip_network(network) for network in private_networks)


def run(task, action, state, payload_path=None):
    base = os.environ["SNAPSHOT_API_URL"].rstrip("/")
    url = urlsplit(base)
    if url.scheme != "https" and not (url.scheme == "http" and allows_http(url.hostname)):
        raise ValueError("Use HTTPS or an intranet IP address for HTTP")
    if action == "health":
        return call(base, "/health")
    if state is None:
        raise ValueError("Provide --state with a unique local directory for this execution")
    with exclusive(state):
        pending = state / "pending" / "request.json"
        last = state / "receipt.json"
        if action == "resume":
            if not pending.exists():
                if not last.exists():
                    raise ValueError("No pending request or saved receipt in this execution")
                return json.loads(last.read_text(encoding="utf-8"))["response"]
            record = json.loads(pending.read_text(encoding="utf-8"))
        else:
            if pending.exists():
                raise ValueError("Pending request exists. Run resume before sending new data")
            if action == "start" and last.exists():
                raise ValueError("Use a new execution directory for a new run")
            raw = payload_path.read_bytes() if payload_path else sys.stdin.buffer.read()
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("Request must be a JSON object")
            record = dict(task=task, base=base, action=action, key=str(uuid4()), payload=payload)
            write_json(pending, record)
        if (record["task"], record["base"]) != (task, base):
            raise ValueError("Pending request belongs to a different task or server")
        prefix = "/v1/" + task
        result = None
        if action == "resume":
            try:
                result = call(base, prefix + "/receipts/" + record["key"])
            except HTTPError as exc:
                if exc.code != 404:
                    raise
        if result is None:
            result = call(base, prefix + "/" + record["action"], record["payload"], record["key"])
        if result.get("success") is not True or (record["action"] == "submit" and result.get("verified") is not True):
            raise ValueError("Unconfirmed response. Pending JSON retained")
        write_json(last, {"key": record["key"], "operation": record["action"], "response": result})
        pending.unlink()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["health", "start", "submit", "fail", "finish", "resume"])
    parser.add_argument("--state", type=Path)
    parser.add_argument("--input", type=Path, help="UTF-8 JSON file (defaults to stdin)")
    args = parser.parse_args()
    task = TASKS[Path(__file__).resolve().parents[1].name]
    try:
        result = run(task, args.action, args.state, args.input)
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"success": False, "error": str(exc), "detail": getattr(exc, "__notes__", [])}), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
