"""HTTPS relay: fetches an https:// station and serves it as plain http:// on
the local network, because SoundTouch firmware cannot play TLS streams.

Only URLs the bridge registered itself are served (the path is a hash of the
URL), so this is not an open proxy. The port opens when the first https://
station is used, or when a station without a logo needs the default one
(/note.png, a music note the speaker can fetch over plain http).
"""
import hashlib
import os
import socket
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_RELAY_PORT = 8767
USER_AGENT = "homeassistant-bose-soundtouch-bridge"
CHUNK = 8192
MAX_RECONNECTS = 5
NOTE_PATH = os.path.join(os.path.dirname(__file__), "page", "note.png")


def local_ip_for(host: str) -> str:
    """The address of this machine as the speaker sees it."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 8090))  # UDP: selects a route, sends nothing
        return s.getsockname()[0]
    finally:
        s.close()


def open_upstream(url: str, timeout: float = 10):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout
    )


_ends_on_https: set[str] = set()


def redirects_to_https(url: str, tries: int = 1) -> bool:
    """Does this http:// station send listeners to https://?

    Some do so for only part of the requests, so one sighting is remembered.
    No answer counts as no: the speaker then gets the address as it is."""
    hops: list[str] = []

    class Recorder(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            hops.append(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    for _ in range(tries):
        if url in _ends_on_https:
            break
        try:
            urllib.request.build_opener(Recorder).open(
                urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=3).close()
        except Exception:
            pass
        if any(h.startswith("https://") for h in hops):
            _ends_on_https.add(url)
    return url in _ends_on_https


class Relay:
    def __init__(self, port: int = DEFAULT_RELAY_PORT, enabled: bool = True, hls_mode: str = "aac"):
        self.port = port
        self.enabled = enabled
        self.hls_mode = hls_mode if hls_mode in ("aac", "mp3") else "aac"
        self._urls: dict[str, str] = {}
        self._hls: set[str] = set()  # tokens served through ffmpeg
        self._server: ThreadingHTTPServer | None = None
        self._lock = threading.Lock()

    @staticmethod
    def token(url: str) -> str:
        return hashlib.sha256(url.encode()).hexdigest()[:20]

    def lookup(self, token: str) -> str | None:
        return self._urls.get(token)

    def is_hls(self, token: str) -> bool:
        return token in self._hls

    def mark_hls(self, token: str):
        self._hls.add(token)

    def start(self) -> bool:
        with self._lock:
            if self._server:
                return True
            try:
                server = ThreadingHTTPServer(("0.0.0.0", self.port), _handler(self))
            except OSError as e:
                print(f"[relay] cannot open port {self.port}: {e} — set another relay_port")
                return False
            server.daemon_threads = True
            self.port = server.server_address[1]
            self._server = server
            threading.Thread(target=server.serve_forever, daemon=True).start()
            print(f"[relay] relaying https stations on port {self.port}")
            return True

    def stop(self):
        with self._lock:
            if self._server:
                self._server.shutdown()
                self._server.server_close()
                self._server = None

    def note_url(self, speaker_host: str) -> str | None:
        """http URL of the default music-note logo, as the speaker sees it."""
        if not self.enabled or not self.start():
            return None
        try:
            return f"http://{local_ip_for(speaker_host)}:{self.port}/note.png"
        except OSError:
            return None

    def url_for(self, url: str, speaker_host: str, hls: bool = False) -> str | None:
        """Register an https URL (or an HLS station, hls=True); return the
        http URL the speaker can play."""
        if not self.enabled or not self.start():
            return None
        token = self.token(url)
        self._urls[token] = url
        if hls:
            self._hls.add(token)
        return f"http://{local_ip_for(speaker_host)}:{self.port}/relay/{token}"


def _handler(relay: Relay):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"  # no length, stream ends with the connection
        timeout = 30  # a speaker that vanished must not hold a thread forever

        def log_message(self, *args):
            pass

        def _token(self) -> str:
            parts = self.path.split("?")[0].strip("/").split("/")
            return parts[1] if len(parts) == 2 and parts[0] == "relay" else ""

        def _target(self) -> str | None:
            url = relay.lookup(self._token())
            if not url:
                self.send_error(404)
            return url

        def _note(self, body: bool) -> bool:
            if self.path.split("?")[0] != "/note.png":
                return False
            with open(NOTE_PATH, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            if body:
                self.wfile.write(data)
            return True

        def do_HEAD(self):
            if self._note(False):
                return
            if self._target():
                from bose_bridge import hls
                self.send_response(200)
                self.send_header("Content-Type", hls.mime_for(relay.hls_mode)
                                 if relay.is_hls(self._token()) else "audio/mpeg")
                self.end_headers()

        def do_GET(self):
            if self._note(True):
                return
            url = self._target()
            if not url:
                return
            if relay.is_hls(self._token()):
                self._stream_hls(url)
                return
            try:
                upstream = open_upstream(url)
            except Exception as e:
                print(f"[relay] {url}: {e}")
                self.send_error(502, "station not reachable")
                return
            ctype = upstream.headers.get("Content-Type") or "audio/mpeg"
            head = b""
            if "mpegurl" in ctype.lower():
                # A playlist behind an address that does not say so: HLS goes
                # through ffmpeg; anything else is passed on as before.
                from bose_bridge import hls
                head = upstream.read(65536)
                if hls.is_hls_playlist(ctype, head):
                    upstream.close()
                    relay.mark_hls(self._token())
                    self._stream_hls(url)
                    return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache")
            length = upstream.headers.get("Content-Length")
            if length:
                self.send_header("Content-Length", length)
            self.end_headers()
            if head:
                try:
                    self.wfile.write(head)
                except OSError:
                    upstream.close()
                    return
            self._pump(url, upstream, live=not length)

        def _stream_hls(self, url):
            """One continuous stream from an HLS station, via ffmpeg. Resolved
            again at every (re)start: the access key in the links expires."""
            from bose_bridge import hls
            if not hls.ffmpeg_available():
                print("[relay] ffmpeg is missing: HLS stations cannot play")
                self.send_error(502, "ffmpeg missing")
                return
            try:
                src, is_hls = hls.resolve_source(url)
                if not is_hls:
                    # TuneIn gave a plain mp3/aac stream: relay it unchanged.
                    upstream = open_upstream(src)
            except Exception as e:
                print(f"[relay] {url}: {e}")
                self.send_error(502, "station not reachable")
                return
            if not is_hls:
                self.send_response(200)
                self.send_header("Content-Type", upstream.headers.get("Content-Type") or "audio/mpeg")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self._pump(src, upstream, live=True)
                return
            self.send_response(200)
            self.send_header("Content-Type", hls.mime_for(relay.hls_mode))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            failures = 0
            while True:
                proc = hls.start_ffmpeg(src, relay.hls_mode)
                sent = False
                try:
                    while True:
                        data = proc.stdout.read(CHUNK)
                        if not data:
                            break
                        sent = True
                        self.wfile.write(data)
                except OSError:
                    return  # speaker stopped listening
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        pass
                # ffmpeg ended (playlist gone, key expired, network): start over.
                failures = 0 if sent else failures + 1
                if failures >= MAX_RECONNECTS:
                    print(f"[relay] {url}: gave up after {MAX_RECONNECTS} restarts")
                    return
                time.sleep(min(failures * 0.5, 2))
                try:
                    src = hls.resolve_source(url)[0]
                except Exception as e:
                    print(f"[relay] restart {failures}: {e}")

        def _pump(self, url, upstream, live):
            failures = 0
            while True:
                try:
                    while True:
                        try:
                            data = upstream.read1(CHUNK)
                        except Exception:
                            break  # station side dropped
                        if not data:
                            break
                        failures = 0
                        self.wfile.write(data)
                except OSError:
                    return  # speaker stopped listening
                finally:
                    upstream.close()
                if not live:
                    return
                # Live station dropped: reconnect while the speaker still listens.
                while True:
                    failures += 1
                    if failures > MAX_RECONNECTS:
                        print(f"[relay] {url}: gave up after {MAX_RECONNECTS} reconnects")
                        return
                    time.sleep(min(failures * 0.5, 2))
                    try:
                        upstream = open_upstream(url)
                        break
                    except Exception as e:
                        print(f"[relay] reconnect {failures}: {e}")

    return Handler
