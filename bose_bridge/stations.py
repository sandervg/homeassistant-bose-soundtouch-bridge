"""Station search (radio-browser.info) and checking a stream URL."""
import json
import re
import urllib.parse
import urllib.request

from bose_bridge.constants import RADIO_BROWSER_BASES
from bose_bridge import hls
from bose_bridge.relay import USER_AGENT, open_upstream

PLAYABLE_CODECS = {"MP3", "AAC", "AAC+"}
PLAYLIST_TYPES = ("mpegurl", "scpls", "x-pls")


class StreamError(ValueError):
    """The URL is not something a SoundTouch can play."""


def search(query: str = "", country: str = "", limit: int = 40) -> list[dict]:
    """Stations a SoundTouch can play, most popular first."""
    params = {"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": str(limit * 2)}
    if query:
        params["name"] = query
    if re.fullmatch(r"[A-Za-z]{2}", country or ""):
        params["countrycode"] = country.upper()
    error: Exception | None = None
    for base in RADIO_BROWSER_BASES:
        try:
            req = urllib.request.Request(
                f"{base}/json/stations/search?{urllib.parse.urlencode(params)}",
                headers={"User-Agent": USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=6) as r:
                found = json.load(r)
            break
        except Exception as e:
            error = e
    else:
        raise ConnectionError(f"radio-browser.info is not reachable: {error}")

    res, seen = [], set()
    for s in found:
        url = (s.get("url_resolved") or s.get("url") or "").strip()
        if s.get("hls") or s.get("codec") not in PLAYABLE_CODECS or url in seen:
            continue
        if not url.startswith(("http://", "https://")):
            continue
        seen.add(url)
        res.append({
            "name": (s.get("name") or "").strip(), "url": url, "favicon": s.get("favicon") or "",
            "country": s.get("countrycode") or "", "codec": s["codec"], "bitrate": s.get("bitrate") or 0,
        })
    return res[:limit]


TUNEIN_SEARCH = "https://opml.radiotime.com/Search.ashx"


def search_tunein(query: str, limit: int = 20, timeout: float = 2) -> list[dict]:
    """Stations on TuneIn (free, no key, unofficial API). Empty on any failure:
    TuneIn only adds to the radio-browser results."""
    if not query:
        return []
    try:
        req = urllib.request.Request(
            f"{TUNEIN_SEARCH}?{urllib.parse.urlencode({'query': query, 'render': 'json'})}",
            headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            items = json.load(r).get("body") or []
    except Exception as e:
        print(f"[stations] TuneIn search skipped: {e}")
        return []
    res = []
    for s in items:
        gid = str(s.get("guide_id") or "") if isinstance(s, dict) else ""
        if s.get("item") != "station" or not re.fullmatch(r"s\d+", gid):
            continue  # shows, podcasts, links
        res.append({
            "name": (s.get("text") or "").strip(), "source": "tunein",
            "url": f"https://opml.radiotime.com/Tune.ashx?id={gid}&formats=hls",
            "favicon": s.get("image") or "", "country": "",
            "codec": (s.get("formats") or "").upper(), "bitrate": int(s.get("bitrate") or 0)
            if str(s.get("bitrate") or "").isdigit() else 0,
        })
    return res[:limit]


def resolve(url: str, depth: int = 3, given: str | None = None) -> str:
    """Check that this is an audio stream; take the stream out of a .m3u/.pls
    playlist. Raises StreamError when the speaker could not play it.

    HLS stations (TuneIn links, .m3u8) are kept as given: the relay resolves
    them again at every play, because their links expire."""
    if not re.match(r"https?://[^/\s]+", url or ""):
        raise StreamError("Enter a full address that starts with http:// or https://")
    given = given or url
    if hls.is_hls(url):
        try:
            hls.resolve(url)
        except hls.HlsError as e:
            raise StreamError(str(e))
        return hls._unescape(given)
    try:
        with open_upstream(url, timeout=8) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            final = r.geturl()
            playlist = any(t in ctype for t in PLAYLIST_TYPES) or re.search(
                r"\.(m3u8?|pls)$", urllib.parse.urlparse(final).path, re.I)
            body = r.read(65536).decode(errors="ignore") if playlist else ""
    except Exception as e:
        raise StreamError(f"The station does not answer ({e})")
    if playlist:
        if "#EXT-X-" in body:
            return url  # HLS behind a playlist: the relay handles it
        m = re.search(r"^(?:File\d+=)?(https?://\S+)", body, re.M | re.I)
        if not m or depth <= 0:
            raise StreamError("No stream found in this playlist")
        return resolve(m.group(1), depth - 1, given)
    if ctype.startswith(("text/", "application/json", "image/", "video/")):
        raise StreamError("This address is a web page, not an audio stream")
    # Redirects are followed again at every play: their targets often carry a
    # short-lived token, so keep the address as given.
    return url
