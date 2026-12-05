"""Run on the GAMING PC, not on the backend server.

python tools/local_telemetry.py --backend https://your-backend --once
Token is read from MONIKA_TELEMETRY_TOKEN or --token-file, never printed.
"""
import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


class NoTelemetryRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward pairing credentials or private titles to a redirect.
        raise ValueError("Telemetry endpoint must not redirect")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.perception.window_monitor import sample
from backend.tools.system_observer import get_system_info

log = logging.getLogger("local_telemetry")


def collect():
    raw = sample()
    window = raw.get("window")
    media = raw.get("media")
    system = get_system_info()
    # Deliberately omit executable paths, cwd, hostnames, screen pixels.
    return {
        "window": {k: window.get(k) for k in ("title", "process", "pid")} if window else None,
        "media": {k: media.get(k) for k in ("title", "artist")} if media else None,
        "system": {k: system.get(k) for k in (
            "cpu_percent", "memory_used_percent", "battery_percent", "on_ac_power")},
    }


def send_snapshot(backend, token, snapshot, timeout=10):
    url = urlsplit(backend)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
        raise ValueError("Use an HTTP(S) backend URL without credentials")
    if url.query or url.fragment:
        raise ValueError("Backend URL must not contain a query or fragment")
    if len(token) < 32:
        raise ValueError("Pairing token must contain at least 32 characters")
    if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
        import ipaddress
        is_private = False
        try:
            is_private = ipaddress.ip_address(url.hostname).is_private
        except ValueError:
            pass
        if not is_private:
            raise ValueError("Remote telemetry requires HTTPS (or an SSH tunnel to localhost)")
    request = Request(
        backend.rstrip("/") + "/api/perception/sample",
        data=json.dumps(snapshot, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method="POST",
    )
    # Do not send a private LAN/tunnel token through system proxy settings.
    with build_opener(ProxyHandler({}), NoTelemetryRedirects()).open(request, timeout=timeout) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description="Gaming PC telemetry; no screenshots or input control")
    parser.add_argument("--backend", required=True)
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--interval", type=float, default=15)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    token = args.token_file.read_text(encoding="utf-8").strip() if args.token_file else os.getenv("MONIKA_TELEMETRY_TOKEN", "")
    if len(token) < 32:
        parser.error("Pair first: provide MONIKA_TELEMETRY_TOKEN or --token-file (at least 32 characters)")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    log.info("Collector started; no screenshots. Window titles are sent to the selected backend.")
    try:
        while True:
            try:
                result = send_snapshot(args.backend, token, collect())
                log.info("Accepted=%s activity=%s", result.get("accepted"), result.get("kind"))
            except Exception as exc:
                # No payload/title/token in logs. Retry on the next interval,
                # keeping no offline history of private window titles.
                log.warning("Delivery failed (%s); retry next interval", type(exc).__name__)
                if args.once:
                    return 1
            if args.once:
                return 0
            time.sleep(max(5, args.interval))
    except KeyboardInterrupt:
        log.info("Collector stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
