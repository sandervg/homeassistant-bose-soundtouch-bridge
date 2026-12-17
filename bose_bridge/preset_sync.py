import html
import re
import time
import urllib.request
from functools import wraps

from bose_bridge.helpers import _clean_url, _parse_xml


def _retry(max_attempts: int = 3, backoff_sec: float = 0.5):
    """Decorator for retrying operations with exponential backoff."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            for attempt in range(max_attempts):
                try:
                    return fn(*args, **kwargs)
                except Exception as e:
                    if attempt == max_attempts - 1:
                        raise
                    wait = backoff_sec * (2 ** attempt)
                    print(f"[retry] {fn.__name__} attempt {attempt + 1} failed: {e}; retrying in {wait}s")
                    time.sleep(wait)
        return wrapper
    return decorator


def _store_preset(host: str, n: int, url: str, name: str | None) -> bool:
    url = _clean_url(url)
    if not url:
        return False
    label = (name or "").strip() or f"Preset {n}"
    body = (
        '<?xml version="1.0" encoding="UTF-8" ?>'
        f'<preset id="{n}">'
        f'<ContentItem source="UPNP" location="{html.escape(url, quote=True)}" '
        'sourceAccount="UPnPUserName" isPresetable="true">'
        f"<itemName>{html.escape(label)}</itemName>"
        "</ContentItem>"
        "</preset>"
    ).encode("utf-8")
    req = urllib.request.Request(
        f"http://{host}:8090/storePreset",
        data=body,
        headers={"Content-Type": "application/xml"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=5).read()
        return True
    except Exception as e:
        print(f"[sync] failed to store preset {n} on {host}: {e}")
        return False


@_retry(max_attempts=3, backoff_sec=0.5)
def _current_preset_url(host: str, n: int) -> str | None:
    try:
        with urllib.request.urlopen(f"http://{host}:8090/presets", timeout=5) as r:
            xml = r.read().decode()
    except Exception:
        return None
    root = _parse_xml(xml)
    if root is not None:
        preset_el = next(
            (p for p in root.iter() if p.tag.split("}")[-1] == "preset" and p.get("id") == str(n)),
            None,
        )
        if preset_el is None:
            return None
        content_el = next(
            (e for e in preset_el.iter() if e.tag.split("}")[-1].lower() == "contentitem" and e.get("location")),
            None,
        )
        if content_el is not None:
            return content_el.get("location")
        if preset_el.get("location"):
            return preset_el.get("location")

    m = re.search(rf'<preset id="{n}"[^>]*>(.*?)</preset>', xml, re.DOTALL)
    if not m:
        return None
    loc = re.search(r'location="([^"]+)"', m.group(1))
    return loc.group(1) if loc else None


def sync_presets(host: str, presets: dict):
    """Save each configured preset onto the speaker so physical button presses
    fire the WebSocket event the bridge listens for. Skips slots already in
    the right state."""
    targets = {n: {"url": _clean_url(e["url"]), "name": e.get("name")} for n, e in presets.items() if e.get("url")}
    needed: dict[int, dict] = {}
    for n, entry in targets.items():
        u = entry["url"]
        current_raw = _current_preset_url(host, n)
        if current_raw is None:
            needed[n] = entry
            continue
        current_clean = _clean_url(current_raw)
        if current_clean != u:
            needed[n] = entry
            continue
        if current_raw != current_clean:
            needed[n] = entry
    if not needed:
        print("[sync] all configured presets already match the device — skipping")
        return
    print(f"[sync] {len(needed)}/{len(targets)} presets need writing: {sorted(needed)}")

    for n, entry in needed.items():
        url = entry["url"]
        name = entry.get("name")
        ok = _store_preset(host, n, url, name)
        time.sleep(0.2)
        stored = _current_preset_url(host, n)
        stored_clean = _clean_url(stored) if stored is not None else None
        if ok and stored_clean == url:
            print(f"[sync]  preset {n} -> {url}")
        else:
            print(f"[sync]  preset {n} did not stick (now: {stored})")


PLACEHOLDER_URL = "http://127.0.0.1/bose-bridge/preset-{n}"


def fetch_preset_slots(host: str) -> set[int] | None:
    """Return the preset numbers (1-6) that hold anything on the speaker,
    or None when /presets could not be read."""
    try:
        with urllib.request.urlopen(f"http://{host}:8090/presets", timeout=5) as r:
            xml = r.read().decode()
    except Exception as e:
        print(f"[presets] could not read presets from {host}: {e}")
        return None
    slots: set[int] = set()
    root = _parse_xml(xml)
    if root is not None:
        for p in root.iter():
            if p.tag.split("}")[-1] == "preset" and (p.get("id") or "").isdigit():
                slots.add(int(p.get("id")))
    else:
        slots = {int(m) for m in re.findall(r'<preset id="([1-6])"', xml)}
    return {n for n in slots if 1 <= n <= 6}


def check_empty_presets(host: str, presets: dict, fill: bool = False) -> list[int]:
    """Warn about preset buttons that are empty on the speaker (#6).

    The firmware sends no WebSocket event at all when an empty preset button
    is pressed, so neither the bridge nor a Home Assistant / Music Assistant
    automation can react to it. Slots with a configured URL are handled by
    sync_presets(); this covers the "leave the URL blank and let HA play"
    setup. With ``fill`` the empty slots get a placeholder so the button fires
    an event; slots that already hold something are never touched.

    Returns the preset numbers that are (still) empty.
    """
    slots = fetch_preset_slots(host)
    if slots is None:
        return []
    empty = [n for n in range(1, 7) if n not in slots and not (presets.get(n) or {}).get("url")]
    if not empty:
        return []
    if not fill:
        print(
            f"[presets] preset button(s) {empty} are empty on the speaker: pressing them "
            f"sends no event, so Home Assistant cannot react. Set a preset_N_url, or turn "
            f"on fill_empty_presets to store a placeholder on those buttons."
        )
        return empty
    still_empty = []
    for n in empty:
        ok = _store_preset(host, n, PLACEHOLDER_URL.format(n=n), f"HA preset {n}")
        time.sleep(0.2)
        if ok and _current_preset_url(host, n):
            print(f"[presets] preset {n} was empty — stored a placeholder so the button reports to HA")
        else:
            print(f"[presets] preset {n} is empty and the placeholder did not stick")
            still_empty.append(n)
    return still_empty
