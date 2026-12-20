# Bose SoundTouch Bridge — Modular Package

This directory contains the core logic for the Bose SoundTouch Bridge. Starting with version 1.8.0, the project has been refactored into a modular structure.

## Project Structure

- `bridge.py` — Main entry point. Manages `SpeakerBridge` threads and central MQTT communication.
- `config.py` — Handles configuration loading from Home Assistant Supervisor (`options.json`) or environment variables.
- `constants.py` — Centralized constants (timeouts, SSDP addresses, XML namespaces, etc.).
- `discovery.py` — SSDP-based speaker discovery and `/info` metadata retrieval.
- `helpers.py` — URL sanitization, XML parsing, and UPnP DIDL-Lite metadata generation.
- `metadata.py` — Station name and favicon lookup via [radio-browser.info](https://radio-browser.info).
- `mqtt.py` — MQTT connectivity and Home Assistant discovery configuration.
- `preset_sync.py` — Logic for writing stream URLs directly to speaker preset slots.
- `error_handler.py` — Global exception handling and logging.

## Core Components

### SpeakerBridge
Each speaker is managed by an instance of `SpeakerBridge`. This class:
1. Connects to the speaker's local WebSocket (`ws://<host>:8080`).
2. Listens for `nowSelectionUpdated` events (physical button presses).
3. Triggers playback via UPnP (`AVTransport:SetAVTransportURI`).
4. Updates Home Assistant sensors via MQTT.

### Configuration
The bridge can be configured in two ways:
1. **Home Assistant Add-on**: Via the `Configuration` tab in the HA UI.
2. **Standalone Docker**: Using environment variables like `BOSE_HOST`, `PRESET_1_URL`, etc.

#### The page

**Open Web UI** on the add-on shows your speakers. Press a button to play it,
the pencil to change its station. Turn on **Show in sidebar** to keep it at hand.

A station picked in the page wins over the configuration for that one button.
Your configuration itself is never changed. Edit that button in the
configuration later and the configuration wins again. *Back to the station from
the configuration* undoes the choice.

#### Second station: press twice

Open **Six more** in the page to put a second station on a button. The first
press starts the normal station at once, a second press within 1.5 seconds
switches to the other one. Buttons without a second station work as before.
Home Assistant gets `preset_1_double` … `preset_6_double` from the Preset
Pressed event entity.
You can also set the second station in the configuration:
`preset_1_double_url` … `preset_6_double_url` (with `_name` and `_favicon`),
at the top or per speaker, just like `preset_N_url`.

A station without a logo shows a music note on the speaker and in the page.

#### https stations

SoundTouch firmware cannot play `https://`. The bridge fetches those stations
and passes them to the speaker over your own network, on port 8767. That port
only opens when one of your stations needs it (an https station, or the
music-note logo), and only serves those stations and that logo.

- `relay_port`: another port, when 8767 is taken.
- `relay_https: false`: switch it off.

#### HLS and TuneIn (Apple Music radio)

Since 2.1.0 a TuneIn link (`https://opml.radiotime.com/Tune.ashx?id=s345733&formats=hls`,
Apple Music Chill) or any `.m3u8` stream plays too. The search in the page also
finds TuneIn stations (tag "TuneIn"). At every play the bridge asks TuneIn for a
fresh link, picks the best quality and lets ffmpeg turn it into one plain http
stream on the relay port: AAC as it is (default) or MP3 320k.

- `hls_mode: mp3`: the MP3 fallback, if a speaker does not play the AAC stream.
- Needs `relay_https` on (the default).

Not supported: streams that need a login.

#### Preset buttons that do nothing (empty slots)

A SoundTouch only reports a preset press when that button holds something.
Press an **empty** preset button and the firmware sends no event at all, so
neither the bridge nor a Home Assistant / Music Assistant automation can
react; the add-on log then shows no `physical preset button N detected`.

- Buttons with a `preset_N_url` are filled by the bridge on startup
  (`sync_presets_on_startup`).
- For buttons you leave blank (HA or Music Assistant plays), the log warns at
  startup which ones are empty on the speaker. Turn on `fill_empty_presets`
  (env `FILL_EMPTY_PRESETS=true`) and the bridge stores a placeholder on
  those buttons only, so they report the press to HA. Buttons that already
  hold something (a stream, Spotify, …) are never overwritten.

#### MQTT broker (optional)

MQTT enables the Home Assistant button entities and status sensors.

- **Mosquitto add-on**: leave the `mqtt_*` options blank. The add-on
  auto-discovers the broker from the Supervisor's MQTT service.
- **External broker (e.g. EMQX)**: set `mqtt_host` (and `mqtt_port`,
  `mqtt_username`, `mqtt_password` as needed) in the add-on Configuration
  tab. Explicit settings take precedence over the Supervisor service.
- **Standalone Docker**: use the `MQTT_HOST`, `MQTT_PORT`,
  `MQTT_USERNAME`, `MQTT_PASSWORD` environment variables.

## Usage & Integrations

### Using Presets as Generic Triggers (Simple Example)
Since version 1.8.1, the bridge always reports button presses to Home Assistant, even if no `preset_N_url` is configured. This allows you to use physical buttons on your Bose speaker to trigger any automation.

**Example: Play Music Assistant Playlist on Preset 1**
1. Leave `preset_1_url` empty in the Add-on configuration.
2. Create an automation in Home Assistant:

```yaml
alias: "Bose Button 1 -> Music Assistant"
trigger:
  - platform: state
    entity_id: sensor.bose_soundtouch_last_preset # Adjust to your sensor entity
    to: "1"
action:
  - service: music_assistant.play_media # Use music_assistant.play_media for stable MA versions
    target:
      entity_id: media_player.bose_soundtouch_ma # Your speaker in Music Assistant
    data:
      media_id: "library://playlist/12"
      media_type: playlist
```

**Alternative: the Preset Pressed event entity (1.8.6+)**
The bridge also creates an MQTT event entity, `event.bose_<id>_preset_pressed`,
with event types `preset_1` … `preset_6`. It fires on every press (also the
same button twice in a row) and keeps the last press and its time, so it does
not flip back to `unknown` like the Last Preset sensor does:

```yaml
trigger:
  - platform: state
    entity_id: event.bose_soundtouch_preset_pressed # Adjust to your entity
    attribute: event_type
condition:
  - condition: template
    value_template: "{{ trigger.to_state.attributes.event_type == 'preset_1' }}"
```

### Advanced Usage: Full Bose Preset Control with Music Assistant
For more complex setups where you want to use all 6 preset buttons for different actions, see our complete example automation:

See [`sample_automation_ha.yaml`](sample_automation_ha.yaml) for a full example that demonstrates how to:
- Use presets 1-3 for different radio stations
- Use preset 4 for Play/Pause toggle
- Use preset 5 for Next Track
- Use preset 6 for playing a playlist with shuffle

This example requires Bose SoundTouch Bridge v1.8+ and shows how to completely control Music Assistant using physical preset buttons without configuring any stream URLs in the bridge.

## Developer Info

### Running Tests
Unit tests use the standard `unittest` library. Run them from the project root:
```bash
python -m unittest discover -s tests
```

### Local Development
To run the bridge locally (requires environment variables):
```bash
export BOSE_HOST="192.168.1.x"
python bridge.py
```
