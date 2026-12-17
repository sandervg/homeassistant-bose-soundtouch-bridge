"""Presets chosen in the web page, kept next to (never inside) the user's
configuration.

The add-on configuration / environment stays the base. A station picked in the
web page is stored in a separate file and wins for that one button. It also
remembers what the configuration said at that moment: when the user later
edits that button in the configuration, the configuration wins again.
"""
import json
import os
import threading

DEFAULT_PATH = os.path.join(os.environ.get("DATA_DIR", "/data"), "ui_presets.json")

# Second row: double press of button N plays slot N + 10.
SECOND_ROW = 10
FIRST_ROW_SLOTS = range(1, 7)
ALL_SLOTS = [*range(1, 7), *range(SECOND_ROW + 1, SECOND_ROW + 7)]


class PresetStore:
    def __init__(self, path: str | None = DEFAULT_PATH):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, dict]] = {}
        self._load()

    def _load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            speakers = raw.get("speakers", {})
            self._data = {
                str(dev): {str(n): e for n, e in slots.items() if isinstance(e, dict) and e.get("url")}
                for dev, slots in speakers.items()
                if isinstance(slots, dict)
            }
        except Exception as e:
            print(f"[store] could not read {self.path}: {e} — using the configuration only")

    def _save(self):
        if not self.path:
            return
        tmp = f"{self.path}.tmp"
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "speakers": self._data}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    def assign(self, device_id: str, slot: int, url: str, name: str, favicon: str, config_url: str):
        with self._lock:
            before = json.dumps(self._data)
            self._data.setdefault(device_id, {})[str(slot)] = {
                "url": url, "name": name, "favicon": favicon, "config_url": config_url or "",
            }
            try:
                self._save()
            except OSError:
                self._data = json.loads(before)
                raise

    def remove(self, device_id: str, slot: int):
        with self._lock:
            before = json.dumps(self._data)
            self._data.get(device_id, {}).pop(str(slot), None)
            try:
                self._save()
            except OSError:
                self._data = json.loads(before)
                raise

    def merge(self, device_id: str | None, config_presets: dict[int, dict]) -> dict[int, dict]:
        """Configuration presets with the web page's choices on top."""
        res = {n: {**e, "origin": "config"} for n, e in config_presets.items()}
        with self._lock:
            chosen = dict(self._data.get(device_id or "", {}))
        for key, e in chosen.items():
            if not key.isdigit() or int(key) not in ALL_SLOTS:
                continue
            n = int(key)
            current = (config_presets.get(n) or {}).get("url") or ""
            if current != (e.get("config_url") or ""):
                continue  # button was edited in the configuration afterwards
            res[n] = {
                "url": e["url"], "name": e.get("name") or "",
                "favicon": e.get("favicon") or "", "origin": "page",
            }
        return res
