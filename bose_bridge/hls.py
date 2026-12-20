"""HLS radio (Apple Music radio via TuneIn, any .m3u8 stream) for SoundTouch.

The speaker plays only one continuous plain-http audio stream; it cannot read
an HLS playlist. The relay therefore resolves the station at every play (a
TuneIn link -> Apple master playlist -> highest-bandwidth variant; the
accessKey in those links expires after some hours) and lets ffmpeg turn the
segments into one stream: AAC copied into ADTS (default) or MP3 320k.
"""
import json
import re
import shutil
import subprocess
import urllib.parse

from bose_bridge.relay import USER_AGENT, open_upstream

TUNEIN_HOSTS = ("opml.radiotime.com", "opml.tunein.com")
HLS_TYPES = ("mpegurl",)  # application/vnd.apple.mpegurl, audio/x-mpegurl, ...
MODES = {
    "aac": (["-c:a", "copy", "-f", "adts"], "audio/aac"),
    "mp3": (["-c:a", "libmp3lame", "-b:a", "320k", "-f", "mp3"], "audio/mpeg"),
}


class HlsError(Exception):
    """The HLS station could not be resolved."""


def _unescape(url: str) -> str:
    # A link copied from a web page often carries "&amp;" for "&".
    return (url or "").strip().replace("&amp;", "&")


def is_tunein(url: str) -> bool:
    p = urllib.parse.urlparse(_unescape(url))
    return p.hostname in TUNEIN_HOSTS and p.path.lower().endswith("/tune.ashx")


def is_hls(url: str) -> bool:
    """Recognisable by its address: a TuneIn Tune.ashx link or an .m3u8 playlist."""
    if is_tunein(url):
        return True
    return urllib.parse.urlparse(_unescape(url)).path.lower().endswith(".m3u8")


def is_hls_playlist(content_type: str, body: bytes | str) -> bool:
    """Recognisable by content: an mpegurl answer with HLS tags."""
    if isinstance(body, bytes):
        body = body.decode(errors="ignore")
    return any(t in (content_type or "").lower() for t in HLS_TYPES) and "#EXT-X-" in body


def mime_for(mode: str) -> str:
    return MODES.get(mode, MODES["aac"])[1]


def _tunein_query(url: str, **extra: str) -> str:
    p = urllib.parse.urlparse(_unescape(url))
    q = dict(urllib.parse.parse_qsl(p.query, keep_blank_values=True))
    q.setdefault("formats", "hls")  # without it TuneIn answers a "notcompatible" mp3
    q.update(extra)
    return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(q)))


def _get(url: str, timeout: float = 8) -> tuple[str, str, str]:
    """(final url, content type, body) of a small text answer."""
    with open_upstream(url, timeout=timeout) as r:
        return r.geturl(), (r.headers.get("Content-Type") or ""), r.read(262144).decode(errors="ignore")


def _tunein_streams(url: str, **extra: str) -> list[dict]:
    try:
        _, _, body = _get(_tunein_query(url, render="json", **extra))
        items = json.loads(body).get("body") or []
    except Exception as e:
        raise HlsError(f"TuneIn does not answer ({e})")
    # "notcompatible" is a short spoken mp3 TuneIn gives for a format it lacks.
    return [i for i in items if isinstance(i, dict) and i.get("url") and "notcompatible" not in i["url"]]


def resolve_tunein(url: str) -> str:
    """The stream URL TuneIn gives for this station right now: HLS when there
    is one, else the station's plain mp3/aac stream."""
    urls = _tunein_streams(url)
    if not urls:
        urls = _tunein_streams(url, formats="hls,aac,mp3")
    if not urls:
        raise HlsError("TuneIn gives no stream for this station")
    hls = [i for i in urls if i.get("media_type") == "hls" or ".m3u8" in i["url"]]
    return (hls or urls)[0]["url"]


def pick_variant(master: str, base_url: str) -> str | None:
    """Highest-bandwidth variant of a master playlist; None for a media playlist.

    On equal bandwidth the first one listed wins (Apple lists the main host
    before the backup)."""
    best: tuple[int, str] | None = None
    lines = [line.strip() for line in master.splitlines()]
    for i, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        m = re.search(r"[:,]BANDWIDTH=(\d+)", line)
        bw = int(m.group(1)) if m else 0
        uri = next((u for u in lines[i + 1:] if u and not u.startswith("#")), None)
        if uri and (best is None or bw > best[0]):
            best = (bw, urllib.parse.urljoin(base_url, uri))
    return best[1] if best else None


def resolve_source(url: str) -> tuple[str, bool]:
    """(address, is_hls), freshly resolved: the media playlist to hand to
    ffmpeg, or a plain stream (a TuneIn station without HLS) to relay as is."""
    src = resolve_tunein(url) if is_tunein(url) else _unescape(url)
    if not urllib.parse.urlparse(src).path.lower().endswith(".m3u8"):
        # Possibly a plain audio stream: do not read its body.
        try:
            with open_upstream(src, timeout=8) as r:
                ctype = (r.headers.get("Content-Type") or "").lower()
                if not any(t in ctype for t in HLS_TYPES):
                    return src, False
        except Exception as e:
            raise HlsError(f"The station does not answer ({e})")
    try:
        final, ctype, body = _get(src)
    except Exception as e:
        raise HlsError(f"The station does not answer ({e})")
    if "#EXT-X-" not in body:
        return src, False
    return pick_variant(body, final) or final, True


def resolve(url: str) -> str:
    return resolve_source(url)[0]


def tunein_meta(url: str) -> dict[str, str]:
    """Station name and logo from TuneIn; empty when it does not answer."""
    p = urllib.parse.urlparse(_unescape(url))
    sid = dict(urllib.parse.parse_qsl(p.query)).get("id")
    if not sid:
        return {}
    try:
        _, _, body = _get(f"https://opml.radiotime.com/Describe.ashx?"
                          f"{urllib.parse.urlencode({'id': sid, 'render': 'json'})}", timeout=4)
        st = (json.loads(body).get("body") or [{}])[0]
    except Exception:
        return {}
    logo = st.get("logo") or ""
    # The speaker fetches artwork over plain http; TuneIn's CDN serves both.
    if logo.startswith("https://cdn-profiles.tunein.com/"):
        logo = "http://" + logo[len("https://"):]
    return {"name": st.get("name") or "", "favicon": logo}


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def ffmpeg_cmd(src: str, mode: str = "aac") -> list[str]:
    codec = MODES.get(mode, MODES["aac"])[0]
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-user_agent", USER_AGENT, "-i", src,
            "-map", "0:a:0", "-vn", *codec, "pipe:1"]


def start_ffmpeg(src: str, mode: str = "aac") -> subprocess.Popen:
    return subprocess.Popen(ffmpeg_cmd(src, mode), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, bufsize=0)
