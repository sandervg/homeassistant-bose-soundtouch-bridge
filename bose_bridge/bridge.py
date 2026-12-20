import json
import threading
import time

try:
    import websocket
except ImportError:
    websocket = None

from bose_bridge import web
from bose_bridge.config import get_version, load_options
from bose_bridge.constants import *
from bose_bridge.discovery import (
    discover_soundtouch_all,
    fetch_speaker_info,
    get_upnp_services,
)
from bose_bridge.helpers import (
    _parse_ws_preset_id,
    build_didl,
    now_timestamp,
)
from bose_bridge.metadata import lookup_station
from bose_bridge.mqtt import MqttPublisher, fetch_mqtt_creds, publish_discovery
from bose_bridge.preset_sync import _store_preset, check_empty_presets, sync_presets
from bose_bridge import hls
from bose_bridge.relay import DEFAULT_RELAY_PORT, Relay, redirects_to_https
from bose_bridge.store import FIRST_ROW_SLOTS, SECOND_ROW, PresetStore

# Two presses of the same button within this time are a double press. Closer
# together than the minimum is one press the speaker reported twice.
DOUBLE_PRESS_MIN = 0.15
DOUBLE_PRESS_MAX = 1.5
REDISCOVER_SECONDS = 300
RETRY_SECONDS = 30


class SpeakerBridge:
    def __init__(self, host: str, config: dict, mqtt_pub: MqttPublisher,
                 store: PresetStore | None = None, relay: Relay | None = None):
        self.host = host
        self.config = config
        self.mqtt_pub = mqtt_pub
        self.store = store or PresetStore(None)
        self.relay = relay
        self.device_id = None
        self.friendly = "SoundTouch"
        self.model = "SoundTouch"
        self.av = None
        self.rc = None
        self.presets = {}
        self.ws = None
        self.active = True
        self._last_press = (0, 0.0)
        self._play_lock = threading.Lock()
        self._wanted = 0  # number of the newest physical press

    def refresh_presets(self):
        """Configuration presets plus the stations picked in the web page."""
        self.presets = self.store.merge(self.device_id, self._get_preset_map())

    def publish_discovery(self):
        client = self.mqtt_pub._client
        if client and self.device_id:
            publish_discovery(client, self.device_id, self.friendly, self.model, self.presets,
                              f"bose_bridge/{self.device_id}/availability")

    def _apply_preset(self, slot: int) -> bool:
        """After a change in the page: update HA and the speaker's own memory."""
        self.refresh_presets()
        self.publish_discovery()
        entry = self.presets.get(slot)
        if slot not in FIRST_ROW_SLOTS or not entry:
            return True
        return _store_preset(self.host, slot, entry["url"], entry.get("name"))

    def assign(self, slot: int, url: str, name: str, favicon: str) -> bool:
        config_url = (self._get_preset_map().get(slot) or {}).get("url") or ""
        self.store.assign(self.device_id, slot, url, name, favicon, config_url)
        return self._apply_preset(slot)

    def reset(self, slot: int) -> bool:
        self.store.remove(self.device_id, slot)
        return self._apply_preset(slot)

    def _get_preset_map(self) -> dict:
        """Build a map of preset_id -> {url, name, favicon} for this speaker."""
        res = {}
        for n in range(1, 7):
            # preset_N_* is the button, preset_N_double_* its second station
            # (slot N + 10), the same slots the page's "Six more" uses.
            for slot, key in ((n, f"preset_{n}"), (n + SECOND_ROW, f"preset_{n}_double")):
                url = self.config.get(f"{key}_url")
                if url:
                    res[slot] = {
                        "url": url,
                        "name": self.config.get(f"{key}_name"),
                        "favicon": self.config.get(f"{key}_favicon"),
                    }
        return res

    def _update_ha_status(self, key: str, value: str, retain: bool = True):
        if not self.device_id:
            return
        topic = f"bose_bridge/{self.device_id}/{key}"
        self.mqtt_pub.publish(topic, value, retain=retain)
        
        # If it's a preset button, publish an empty value shortly after 
        # to ensure the next press of the same button triggers HA again.
        if key == "last_preset" and value != "":
            def reset_preset():
                time.sleep(1)
                self.mqtt_pub.publish(topic, "")
            threading.Thread(target=reset_preset, daemon=True).start()

    def _report_press(self, n: int):
        """Always tell HA, also for buttons without a station (generic triggers)."""
        print(f"[{self.host}] reporting preset {n} to Home Assistant")
        self._update_ha_status("last_preset", str(n))
        self._update_ha_status("last_preset_time", now_timestamp())
        # Event entity: keeps the last press + its time and fires on every
        # press, so automations don't depend on the 1 s reset of last_preset.
        self._publish_event(f"preset_{n}")

    def _publish_event(self, event: str):
        # Never retained: a retained event would replay as a fresh press each
        # time Home Assistant (re)subscribes.
        self._update_ha_status("preset_event", json.dumps({"event_type": event}), retain=False)

    def _play_preset(self, n: int) -> str | None:
        self._report_press(n)
        return self._play_slot(n)

    def _play_slot(self, n: int) -> str | None:
        """Play the station on a slot. Returns an error text, None when fine."""
        entry = self.presets.get(n)
        if not entry:
            print(f"[{self.host}] no local URL for preset {n} — HA automation should handle this")
            return None
        meta = {k: entry.get(k) or "" for k in ("name", "favicon")}
        return self.play_url(entry["url"], meta, label=f"preset {n}")

    def play_url(self, url: str, meta: dict | None = None, label: str = "station") -> str | None:
        with self._play_lock:
            return self._play_url(url, meta or {}, label)

    def _play_url(self, url: str, meta: dict, label: str) -> str | None:
        try:
            # Some http:// stations redirect to https:// (VRT does so for part of
            # the requests), which the speaker cannot follow: relay those. All
            # other http:// stations reach the speaker exactly as configured.
            play_url = url
            mime = None
            if hls.is_hls(url):
                # HLS (TuneIn / Apple Music radio, .m3u8): the speaker cannot
                # read a playlist, so the relay turns it into one http stream.
                err = None
                if not self.relay or not self.relay.enabled:
                    err = (f"{label} is an HLS stream (TuneIn or .m3u8), which only plays through the "
                           f"relay. Turn on relay_https.")
                elif not hls.ffmpeg_available():
                    err = f"{label} is an HLS stream, which needs ffmpeg; it is missing in this install."
                else:
                    play_url = self.relay.url_for(url, self.host, hls=True)
                    mime = hls.mime_for(self.relay.hls_mode)
                    if not play_url:
                        err = f"{label} is an HLS stream and the relay could not start."
                if err:
                    print(f"[{self.host}] WARNING: {err}")
                    self._update_ha_status("last_error", err)
                    return err
                if hls.is_tunein(url) and not (meta.get("name") and meta.get("favicon")):
                    found = hls.tunein_meta(url)
                    meta = {k: meta.get(k) or found.get(k) or "" for k in ("name", "favicon")}
            elif self.relay and url.lower().startswith("http://") and redirects_to_https(url):
                play_url = self.relay.url_for(url, self.host) or url
            if url.lower().startswith("https://") and play_url == url:
                # SoundTouch firmware cannot play TLS streams: it silently drops
                # an https:// URI and Play() fails with "402 No URI supplied".
                play_url = self.relay.url_for(url, self.host) if self.relay else None
                if not play_url:
                    err = (f"{label} uses an https:// URL, which SoundTouch firmware does not support, "
                           f"and the relay is off. Turn on relay_https or use the plain http:// URL.")
                    print(f"[{self.host}] WARNING: {err}")
                    self._update_ha_status("last_error", err)
                    return err

            print(f"[{self.host}] playing {label}: {url}")
            if not (meta.get("name") and meta.get("favicon")):
                found = lookup_station(url)
                meta = {k: meta.get(k) or found.get(k) or "" for k in ("name", "favicon")}
            if not meta.get("favicon") and self.relay:
                # No logo anywhere: our own music note, over plain http.
                meta = {**meta, "favicon": self.relay.note_url(self.host) or ""}
            didl = build_didl(url, meta, play_url, mime)

            if not self.av:
                self.av, self.rc = get_upnp_services(self.host, self.device_id)
            try:
                self.av.Stop(InstanceID=0)
            except Exception as e:
                # Refused when there is nothing to stop; that must not cancel
                # the station the user just asked for.
                print(f"[{self.host}] stop refused ({e}) — continuing")
            self.av.SetAVTransportURI(InstanceID=0, CurrentURI=play_url, CurrentURIMetaData=didl)
            self.av.Play(InstanceID=0, Speed="1")
            print(f"[{self.host}] UPnP play command sent")
            return None
        except Exception as e:
            err = f"play error: {e}"
            if "No URI supplied" in str(e):
                err += " — the speaker rejected the stream URL. Check it is a direct audio stream."
            print(f"[{self.host}] {err}")
            self._update_ha_status("last_error", err)
            return err

    def _on_message(self, ws, message):
        preset_id = _parse_ws_preset_id(message)
        if preset_id:
            print(f"[{self.host}] physical preset button {preset_id} detected")
            self._on_button(preset_id, time.monotonic())

    def _on_button(self, n: int, now: float):
        last_n, last_time = self._last_press
        self._last_press = (n, now)
        second = n + SECOND_ROW
        if (second in self.presets and n == last_n
                and DOUBLE_PRESS_MIN <= now - last_time <= DOUBLE_PRESS_MAX):
            self._last_press = (0, 0.0)  # a third press starts over
            print(f"[{self.host}] double press on button {n}")
            self._publish_event(f"preset_{n}_double")
            slot = second
        else:
            self._report_press(n)
            slot = n
        # Play in the background: the socket stays free to see the next press,
        # and after quick presses only the newest one still plays.
        self._wanted += 1
        threading.Thread(target=self._play_if_newest, args=(slot, self._wanted), daemon=True).start()

    def _play_if_newest(self, slot: int, press: int):
        entry = self.presets.get(slot)
        with self._play_lock:
            if press != self._wanted:
                return
            if entry:
                meta = {k: entry.get(k) or "" for k in ("name", "favicon")}
                self._play_url(entry["url"], meta, f"preset {slot}")
            else:
                print(f"[{self.host}] no local URL for preset {slot} — HA automation should handle this")

    def _on_error(self, ws, error):
        print(f"[{self.host}] ws error: {error}")

    def _on_close(self, ws, close_status_code, close_msg):
        print(f"[{self.host}] ws closed")
        self._update_ha_status("ws", "offline")

    def _on_open(self, ws):
        print(f"[{self.host}] ws connected")
        self._update_ha_status("ws", "online")

    def _warm_up(self):
        for entry in list(self.presets.values()):
            if self.relay and entry["url"].lower().startswith("http://") and not hls.is_hls(entry["url"]):
                redirects_to_https(entry["url"], tries=4)
            if not (entry.get("name") and entry.get("favicon")):
                lookup_station(entry["url"])

    def stop(self):
        self.active = False
        if self.ws:
            self.ws.close()

    def announce(self):
        self.publish_discovery()
        if self.device_id:
            self.mqtt_pub.publish(f"bose_bridge/{self.device_id}/availability", "online")

    def run(self):
        print(f"[{self.host}] starting bridge thread")
        
        # 1. Info & UPnP setup. A speaker that is off now is retried, so it
        #    comes back without restarting the bridge.
        waiting = False
        while self.active:
            try:
                self.device_id, self.friendly, self.model = fetch_speaker_info(self.host)
                break
            except Exception as e:
                if not waiting:
                    print(f"[{self.host}] speaker not reachable ({e}) — trying every {RETRY_SECONDS}s")
                waiting = True
                time.sleep(RETRY_SECONDS)
        print(f"[{self.host}] device: {self.friendly} ({self.model}, ID: {self.device_id})")
        try:
            self.av, self.rc = get_upnp_services(self.host, self.device_id)
        except Exception as e:
            # Button presses still reach Home Assistant; playing retries this.
            print(f"[{self.host}] no UPnP yet: {e}")

        # 2. Preset Sync
        self.refresh_presets()
        if self.config.get("sync_presets_on_startup", True):
            sync_presets(self.host, {n: p for n, p in self.presets.items() if n in FIRST_ROW_SLOTS})
        check_empty_presets(
            self.host, self.presets, fill=bool(self.config.get("fill_empty_presets", False))
        )

        # 3. MQTT Discovery (repeated by on_connect when MQTT connects later)
        self.announce()

        # Look up stations now, so the first press does not wait for it.
        threading.Thread(target=self._warm_up, daemon=True).start()

        # 4. WebSocket Loop
        ws_url = f"ws://{self.host}:8080"
        while self.active:
            try:
                self.ws = websocket.WebSocketApp(
                    ws_url,
                    subprotocols=["gabbo"],
                    on_open=self._on_open,
                    on_message=self._on_message,
                    on_error=self._on_error,
                    on_close=self._on_close,
                )
                self.ws.run_forever(ping_interval=10, ping_timeout=5)
            except Exception as e:
                print(f"[{self.host}] ws loop crashed: {e}")
            
            if self.active:
                print(f"[{self.host}] ws reconnecting in 5s...")
                time.sleep(5)


def main():
    print(f"--- Bose SoundTouch Bridge (v{get_version()}) ---")
    cfg = load_options()
    
    # Speaker Instances
    speaker_instances: dict[str, SpeakerBridge] = {}
    store = PresetStore()
    relay = Relay(int(cfg.get("relay_port") or DEFAULT_RELAY_PORT), cfg.get("relay_https", True) is not False,
                  str(cfg.get("hls_mode") or "aac"))
    
    # MQTT Setup
    mqtt_pub = MqttPublisher()
    creds = fetch_mqtt_creds(cfg)
    if creds and websocket:
        import paho.mqtt.client as mqtt
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if creds.get("username"):
            client.username_pw_set(creds["username"], creds["password"])
        
        def on_connect(client, userdata, flags, rc, properties=None):
            print(f"[mqtt] connected to {creds['host']}")
            mqtt_pub.set_client(client)
            # Subscribe to all bridge commands
            client.subscribe("bose_bridge/+/preset/+/command")
            for sb in list(speaker_instances.values()):
                sb.announce()

        def on_message(client, userdata, msg):
            # Topic: bose_bridge/<device_id>/preset/<n>/command
            parts = msg.topic.split("/")
            if len(parts) == 5 and parts[0] == "bose_bridge" and parts[2] == "preset":
                dev_id = parts[1]
                try:
                    p_id = int(parts[3])
                    # Find speaker instance by device_id
                    for sb in list(speaker_instances.values()):
                        if sb.device_id == dev_id:
                            sb._play_preset(p_id)
                            break
                except Exception: pass

        client.on_connect = on_connect
        client.on_message = on_message
        
        # Start MQTT thread
        def mqtt_thread():
            try:
                client.connect(creds["host"], creds["port"], 60)
                client.loop_forever()
            except Exception as e:
                print(f"[mqtt] loop failed: {e}")
        
        threading.Thread(target=mqtt_thread, daemon=True).start()
    else:
        print("[mqtt] broker not configured or paho-mqtt missing — MQTT features disabled")

    def add_speaker(host: str):
        # Merge root config with speaker-specific overrides if any
        speaker_cfg = cfg.copy()
        override = next((s for s in cfg.get("speakers") or [] if s.get("host") == host), None)
        if override:
            speaker_cfg.update(override)
        sb = SpeakerBridge(host, speaker_cfg, mqtt_pub, store, relay)
        speaker_instances[host] = sb
        threading.Thread(target=sb.run, daemon=True).start()

    web.start(speaker_instances)

    # Speaker Discovery
    hosts = []
    if cfg.get("bose_host"):
        hosts.append(cfg["bose_host"])
    for s in cfg.get("speakers") or []:
        if s.get("host") and s["host"] not in hosts:
            hosts.append(s["host"])
    automatic = not hosts
    if automatic:
        print("[disco] no hosts in config — searching via SSDP...")
        hosts = discover_soundtouch_all()
        if not hosts:
            print("[disco] no speakers found yet — still searching. You can also set bose_host.")

    print(f"[main] managing {len(hosts)} speakers: {hosts}")
    for host in hosts:
        add_speaker(host)

    # Keep main thread alive; without configured hosts, keep looking for speakers
    try:
        while True:
            time.sleep(REDISCOVER_SECONDS if speaker_instances else RETRY_SECONDS)
            if automatic:
                known = {sb.device_id for sb in speaker_instances.values()}
                for host in discover_soundtouch_all():
                    if host in speaker_instances:
                        continue
                    try:
                        device_id = fetch_speaker_info(host)[0]
                    except Exception:
                        continue
                    if device_id in known:
                        # Same speaker on a new address: follow it.
                        old = next(h for h, sb in speaker_instances.items() if sb.device_id == device_id)
                        print(f"[disco] {old} moved to {host}")
                        speaker_instances.pop(old).stop()
                    print(f"[disco] new speaker: {host}")
                    add_speaker(host)
    except KeyboardInterrupt:
        print("[main] shutting down...")


if __name__ == "__main__":
    main()
