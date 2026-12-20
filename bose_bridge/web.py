"""The web page: see the speakers, find stations, put them on the buttons.

In the add-on it is reached through Home Assistant (ingress), so Home
Assistant does the login; anyone else connecting to the port is refused.
Standalone Docker: off unless WEB_PORT is set, and then without a login.
"""
import json
import os
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from bose_bridge import hls, speaker_api, stations
from bose_bridge.config import get_version
from bose_bridge.constants import SUPERVISOR_TOKEN, SUPERVISOR_URL
from bose_bridge.metadata import known_station
from bose_bridge.store import ALL_SLOTS

INGRESS_CLIENTS = {"172.30.32.2", "127.0.0.1"}
PAGE = os.path.join(os.path.dirname(__file__), "page", "index.html")
NOTE = os.path.join(os.path.dirname(__file__), "page", "note.png")
KEYS = {"POWER", "MUTE"}
MAX_BODY = 16384


class UserError(Exception):
    """Shown to the user as is."""


def ingress_port() -> int | None:
    """The port the Supervisor picked for this add-on, None outside it."""
    if not SUPERVISOR_TOKEN:
        return None
    try:
        req = urllib.request.Request(
            f"{SUPERVISOR_URL}/addons/self/info", headers={"Authorization": f"Bearer {SUPERVISOR_TOKEN}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return int(json.load(r)["data"]["ingress_port"]) or None
    except Exception as e:
        print(f"[web] no ingress port from the Supervisor: {e}")
        return None


class Api:
    def __init__(self, speakers: dict):
        self.speakers = speakers  # host -> SpeakerBridge, shared with main()

    def _speaker(self, data: dict):
        for sb in list(self.speakers.values()):
            if sb.device_id and sb.device_id == data.get("speaker"):
                return sb
        raise UserError("This speaker is not connected")

    @staticmethod
    def _slot(data: dict) -> int:
        if data.get("slot") not in ALL_SLOTS:
            raise UserError("Unknown preset button")
        return data["slot"]

    @staticmethod
    def _describe(sb) -> dict:
        res = {
            "id": sb.device_id, "host": sb.host, "name": sb.friendly, "model": sb.model,
            "online": False, "presets": {
                str(n): {k: p.get(k) or known_station(p["url"]).get(k) or ""
                         for k in ("url", "name", "favicon", "origin")}
                for n, p in sb.presets.items()
            },
        }
        if sb.device_id:
            try:
                res.update(now=speaker_api.now_playing(sb.host), **speaker_api.volume(sb.host), online=True)
            except Exception:
                pass
        return res

    def state(self, _query=None) -> dict:
        speakers = list(self.speakers.values())
        with ThreadPoolExecutor(max_workers=8) as pool:
            return {"version": get_version(), "speakers": list(pool.map(self._describe, speakers))}

    def search(self, query: dict) -> dict:
        name = query.get("q", "").strip()
        with ThreadPoolExecutor(max_workers=1) as pool:
            # TuneIn (Apple Music radio and more) next to radio-browser; it
            # never holds up or breaks the search.
            tunein = pool.submit(stations.search_tunein, name) if name else None
            error = None
            try:
                found = stations.search(name, query.get("country", ""))
                if name and not found and query.get("country"):
                    found = stations.search(name)  # not in this country: look everywhere
            except ConnectionError as e:
                found, error = [], e
            more = tunein.result() if tunein else []
        if error and not more:
            raise UserError(str(error))
        return {"stations": found + more}

    def play(self, data: dict):
        sb, slot = self._speaker(data), self._slot(data)
        if slot not in sb.presets:
            raise UserError("There is no station on this button")
        self._started(sb._play_slot(slot))

    def try_station(self, data: dict):
        sb = self._speaker(data)
        url = self._resolve(data)
        self._started(sb.play_url(url, {"name": data.get("name"), "favicon": data.get("favicon")}))

    @staticmethod
    def _started(error: str | None):
        if error:
            raise UserError(error)

    @staticmethod
    def _resolve(data: dict) -> str:
        try:
            return stations.resolve(str(data.get("url") or "").strip())
        except stations.StreamError as e:
            raise UserError(str(e))

    def assign(self, data: dict):
        sb, slot = self._speaker(data), self._slot(data)
        url = self._resolve(data)
        name = str(data.get("name") or "").strip()[:100]
        favicon = str(data.get("favicon") or "").strip()
        if favicon and not favicon.startswith(("http://", "https://")):
            raise UserError("The logo address must start with http:// or https://")
        if hls.is_tunein(url) and not (name and favicon):
            found = hls.tunein_meta(url)
            name, favicon = name or found.get("name", "")[:100], favicon or found.get("favicon", "")
        name = name or f"Preset {slot % 10}"
        targets = [s for s in self.speakers.values() if s.device_id] if data.get("all") else [sb]
        failed = []
        for target in targets:
            if not target.assign(slot, url, name, favicon):
                failed.append(target.friendly)
        if failed:
            raise UserError(f"Saved, but not yet stored on: {', '.join(failed)}. It is retried when the bridge restarts.")

    def reset(self, data: dict):
        self._speaker(data).reset(self._slot(data))

    def volume(self, data: dict):
        if type(data.get("value")) is not int:
            raise UserError("Volume must be a number")
        speaker_api.set_volume(self._speaker(data).host, data["value"])

    def key(self, data: dict):
        if data.get("key") not in KEYS:
            raise UserError("Unknown key")
        speaker_api.press_key(self._speaker(data).host, data["key"])


GET_ROUTES = {"/api/state": "state", "/api/search": "search"}
POST_ROUTES = {
    "/api/play": "play", "/api/try": "try_station", "/api/assign": "assign",
    "/api/reset": "reset", "/api/volume": "volume", "/api/key": "key",
}


def make_server(api: Api, port: int, allowed_clients: set[str] | None) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *args):
            pass

        def _allowed(self) -> bool:
            if allowed_clients is None or self.client_address[0] in allowed_clients:
                return True
            self.send_error(403)
            return False

        def _send(self, status: int, body: bytes, ctype: str):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _call(self, name: str, arg):
            try:
                status, res = 200, getattr(api, name)(arg) or {"ok": True}
            except UserError as e:
                status, res = 400, {"error": str(e)}
            except Exception as e:
                print(f"[web] {name} failed: {e}")
                status, res = 502, {"error": "The speaker did not accept this. Is it switched on?"}
            self._send(status, json.dumps(res).encode(), "application/json")

        def do_GET(self):
            if not self._allowed():
                return
            url = urlsplit(self.path)
            path = "/" + url.path.lstrip("/")
            if path in GET_ROUTES:
                self._call(GET_ROUTES[path], {k: v[0] for k, v in parse_qs(url.query).items()})
            elif path == "/note.png":
                with open(NOTE, "rb") as f:
                    self._send(200, f.read(), "image/png")
            elif path in ("/", "/index.html"):
                with open(PAGE, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            else:
                self.send_error(404)

        def do_POST(self):
            if not self._allowed():
                return
            path = "/" + urlsplit(self.path).path.lstrip("/")
            # The custom header cannot be sent by another website without a
            # CORS preflight, which is never granted here.
            if path not in POST_ROUTES or not self.headers.get("X-Bose-Bridge"):
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= MAX_BODY:
                    raise ValueError
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                self.send_error(400)
                return
            self._call(POST_ROUTES[path], data)

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    return server


def start(speakers: dict):
    """Start the page when there is a port for it. Never stops the bridge."""
    if SUPERVISOR_TOKEN:
        port, clients = ingress_port(), INGRESS_CLIENTS
    else:
        raw = os.environ.get("WEB_PORT", "").strip()
        port, clients = (int(raw) if raw.isdigit() else None), None
    if not port:
        return None
    try:
        server = make_server(Api(speakers), port, clients)
    except OSError as e:
        print(f"[web] cannot open port {port}: {e} — the page is off, the buttons keep working")
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"[web] page ready ({'Open Web UI in Home Assistant' if clients else f'port {port}'})")
    return server
