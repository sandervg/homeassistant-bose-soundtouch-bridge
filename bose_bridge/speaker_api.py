"""Small client for the speaker's local HTTP API (port 8090)."""
import html
import urllib.request

from bose_bridge.helpers import _parse_xml


def _get(host: str, path: str, timeout: float = 2.5) -> str:
    with urllib.request.urlopen(f"http://{host}:8090/{path}", timeout=timeout) as r:
        return r.read().decode(errors="ignore")


def _post(host: str, path: str, body: str, timeout: float = 4):
    req = urllib.request.Request(
        f"http://{host}:8090/{path}", data=body.encode(),
        headers={"Content-Type": "application/xml"}, method="POST",
    )
    urllib.request.urlopen(req, timeout=timeout).read()


def _text(root, tag: str) -> str:
    for e in root.iter():
        if e.tag.split("}")[-1] == tag:
            return (e.text or "").strip()
    return ""


def now_playing(host: str) -> dict:
    root = _parse_xml(_get(host, "now_playing"))
    if root is None:
        raise ValueError("unreadable now_playing")
    source = root.get("source") or ""
    return {
        "source": source,
        "standby": source == "STANDBY",
        "playing": _text(root, "playStatus") in ("PLAY_STATE", "BUFFERING_STATE"),
        "title": _text(root, "track") or _text(root, "itemName") or _text(root, "stationName"),
        "artist": _text(root, "artist"),
    }


def volume(host: str) -> dict:
    root = _parse_xml(_get(host, "volume"))
    if root is None:
        raise ValueError("unreadable volume")
    return {"volume": int(_text(root, "actualvolume") or 0), "muted": _text(root, "muteenabled") == "true"}


def set_volume(host: str, value: int):
    _post(host, "volume", f"<volume>{max(0, min(100, int(value)))}</volume>")


def press_key(host: str, key: str):
    for state in ("press", "release"):
        _post(host, "key", f'<key state="{state}" sender="Gabbo">{html.escape(key)}</key>')
