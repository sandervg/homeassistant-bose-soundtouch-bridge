import re
import socket
import time
import urllib.request
import xml.etree.ElementTree as _ET

try:
    import upnpclient
except ImportError:  # pragma: no cover
    upnpclient = None

from bose_bridge.constants import *
from bose_bridge.helpers import _find_first_text, _parse_xml


def _retry(max_attempts: int = 3, backoff_sec: float = 1.0):
    """Decorator for retrying operations with exponential backoff."""
    def decorator(fn):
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

def discover_soundtouch_all() -> list[str]:
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDR[0]}:{SSDP_ADDR[1]}\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        f"ST: {SSDP_TARGET}\r\n\r\n"
    ).encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(3)
    try:
        s.sendto(msg, SSDP_ADDR)
    except Exception:
        s.close()
        return []

    found: set[str] = set()
    try:
        while True:
            data, addr = s.recvfrom(2048)
            text = data.decode(errors="ignore")
            loc = next(
                (
                    l.split(": ", 1)[1].strip()
                    for l in text.split("\r\n")
                    if l.lower().startswith("location:")
                ),
                None,
            )
            if not loc:
                continue
            try:
                desc = urllib.request.urlopen(loc, timeout=3).read().decode()
            except Exception:
                continue
            if "SoundTouch" in desc or "Bose" in desc:
                found.add(addr[0])
    except socket.timeout:
        return sorted(found)
    finally:
        s.close()


def discover_soundtouch() -> str | None:
    hosts = discover_soundtouch_all()
    return hosts[0] if hosts else None


@_retry(max_attempts=3, backoff_sec=0.5)
def fetch_speaker_info(host: str) -> tuple[str, str, str]:
    """Return (device_id, friendly_name, model) by hitting /info with retry."""
    try:
        with urllib.request.urlopen(f"http://{host}:8090/info", timeout=5) as r:
            info = r.read().decode()
    except Exception as e:
        raise BoseConnectionError(f"failed to connect to {host}: {e}")

    device_id = None
    friendly = "SoundTouch"
    model = "SoundTouch"

    root = _parse_xml(info)
    if root is not None:
        device_id = root.attrib.get("deviceID") or None
        friendly = _find_first_text(root, "name") or friendly
        model = _find_first_text(root, "type") or model

    if not device_id:
        m = re.search(r'deviceID="([0-9A-F]+)"', info)
        device_id = m.group(1) if m else None

    if not device_id:
        raise BoseError("unable to parse deviceID from /info response")

    return device_id, friendly, model


def discover_description_url(host: str, timeout: float = 3.0) -> str | None:
    """SSDP M-SEARCH for a UPnP MediaRenderer on ``host``, returning the
    description URL that actually exposes AVTransport.

    Fallback for speaker models (e.g. SoundTouch 10) whose description
    document does not live at the conventional
    ``/XD/BO5EBO5E-F00D-F00D-FEED-<deviceID>.xml`` path.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    candidates: list[str] = []
    try:
        for st in (
            "urn:schemas-upnp-org:device:MediaRenderer:1",
            "upnp:rootdevice",
            "ssdp:all",
        ):
            msg = (
                "M-SEARCH * HTTP/1.1\r\n"
                f"HOST: {SSDP_ADDR[0]}:{SSDP_ADDR[1]}\r\n"
                'MAN: "ssdp:discover"\r\n'
                "MX: 2\r\n"
                f"ST: {st}\r\n\r\n"
            ).encode()
            try:
                s.sendto(msg, SSDP_ADDR)
            except Exception:
                continue
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                break
            if addr[0] != host:
                continue
            text = data.decode(errors="ignore")
            loc = next(
                (
                    l.split(": ", 1)[1].strip()
                    for l in text.split("\r\n")
                    if l.lower().startswith("location:")
                ),
                None,
            )
            if loc and loc not in candidates:
                candidates.append(loc)
    finally:
        s.close()

    # Prefer a description that actually exposes AVTransport (the MediaRenderer).
    for url in candidates:
        try:
            desc = urllib.request.urlopen(url, timeout=3).read().decode()
        except Exception:
            continue
        if "AVTransport" in desc:
            return url
    return candidates[0] if candidates else None


def _speaker_macs(host: str) -> list[str]:
    """MAC addresses the speaker lists in /info (Wi-Fi, Ethernet), upper-case,
    without separators. Empty list when /info cannot be read."""
    try:
        with urllib.request.urlopen(f"http://{host}:8090/info", timeout=5) as r:
            info = r.read().decode(errors="ignore")
    except Exception:
        return []
    macs: list[str] = []
    for raw in re.findall(r"<macAddress>\s*([0-9A-Fa-f:\-]+)\s*</macAddress>", info):
        mac = re.sub(r"[^0-9A-Fa-f]", "", raw).upper()
        if len(mac) == 12 and mac not in macs:
            macs.append(mac)
    return macs


def _description_url(host: str, ident: str) -> str:
    return f"http://{host}:8091/XD/BO5EBO5E-F00D-F00D-FEED-{ident}.xml"


def get_upnp_services(host: str, device_id: str):
    """Return (av_transport, rendering_control) for the given speaker.

    Order: the conventional description path with the deviceID; the same path
    with each other MAC address from /info (works without multicast, e.g. in
    Docker without host networking); then SSDP discovery (#4).
    """
    if upnpclient is None:
        raise ImportError("upnpclient is required for UPnP service discovery")
    desc_url = _description_url(host, device_id)
    print(f"[upnp] description: {desc_url}")
    d = None
    try:
        d = upnpclient.Device(desc_url)
    except Exception as e:
        print(f"[upnp] default description URL failed ({e}); trying the speaker's MAC addresses")
        for mac in _speaker_macs(host):
            if mac == device_id.upper():
                continue
            alt = _description_url(host, mac)
            try:
                d = upnpclient.Device(alt)
                print(f"[upnp] found description at {alt}")
                break
            except Exception:
                continue
    if d is None:
        # Some models (e.g. SoundTouch 10) don't serve the description at the
        # conventional path — fall back to locating it over SSDP.
        print("[upnp] trying SSDP discovery")
        found = discover_description_url(host)
        if not found:
            raise BoseError(
                f"could not locate a UPnP MediaRenderer description on {host}; "
                f"the speaker may use a different model layout"
            )
        print(f"[upnp] discovered description via SSDP: {found}")
        d = upnpclient.Device(found)
    av = next(s for s in d.services if "AVTransport" in s.service_id)
    rc = next(s for s in d.services if "RenderingControl" in s.service_id)
    return av, rc
