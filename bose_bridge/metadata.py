import json 
import urllib.parse
import urllib.request

from bose_bridge.constants import RADIO_BROWSER_BASES


_cache: dict[str, dict[str, str]] = {}


def lookup_station(url: str) -> dict[str, str]:
    """Return {'name': str, 'favicon': str} or empty dict if not found.

    Answers are remembered, so only the first press waits for the lookup."""
    if url in _cache:
        return _cache[url]
    body = urllib.parse.urlencode({"url": url}).encode()
    for base in RADIO_BROWSER_BASES:
        try:
            req = urllib.request.Request(
                f"{base}/json/stations/byurl",
                data=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "User-Agent": "homeassistant-bose-soundtouch-bridge",
                },
            )
            with urllib.request.urlopen(req, timeout=4) as r:
                stations = json.load(r)
            if stations:
                s = stations[0]
                _cache[url] = {"name": s.get("name", ""), "favicon": s.get("favicon", "")}
            else:
                _cache[url] = {}
            return _cache[url]
        except Exception as e:
            print(f"[meta] {base} failed: {e}")
            continue
    return {}


def known_station(url: str) -> dict[str, str]:
    """What an earlier lookup found, without going online."""
    return _cache.get(url, {})
