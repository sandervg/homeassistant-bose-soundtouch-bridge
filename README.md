# Home Assistant: Bose SoundTouch Bridge

**Pick a station in Home Assistant, press the button on your Bose.** The six
preset buttons work again, without the Bose cloud and **without changing
anything inside the speaker**: no USB stick, no SSH, no firmware, no account.

![The page in Home Assistant: a speaker with its preset buttons](docs/page.png)

- **Station search with logos.** Find a station, put it on a button. No
  addresses to look up, no YAML.
- **https stations play too.** The speaker cannot do https itself, so the
  bridge passes the stream on. Also helps with stations that only sometimes
  redirect to https.
- **TuneIn and HLS stations (Apple Music radio) play too.** Search finds TuneIn
  stations; `.m3u8` and TuneIn links are turned into a plain stream (2.1).
- **Any address of your own:** paste a stream URL, with a name and logo if you like.
- **Twelve stations on six buttons.** Press a button twice for the second one.
- **All your speakers in one place**, found automatically. Put a station on one
  speaker or on all of them.
- **Made for automations.** Every press reaches Home Assistant, so a button can
  also start Music Assistant, switch lights, anything.

Already using 1.x? Your configuration keeps working exactly as it is.

Full documentation: [`bose_bridge/README.md`](bose_bridge/README.md) ·
[What changed](bose_bridge/CHANGELOG.md)

## Install paths

Two install paths depending on how you run Home Assistant:

### Home Assistant OS or Supervised (Supervisor present) — recommended

1. **Settings → Add-ons → App Store → ⋮ → Repositories**
2. Paste this repository's URL and click **Add**
3. The "Bose SoundTouch Bridge" add-on appears in the App Store —
   **Install** → **Start** → **Open Web UI**.
4. Your speakers appear by themselves. Press **+** on a button and choose a station.

MQTT credentials are auto-wired by the Supervisor when you have the
Mosquitto Broker add-on installed and the MQTT integration set up in
HA Core.

### Home Assistant Container / plain Docker / NAS / Pi (no Supervisor)

Run the standalone Docker image alongside your HA instance.

```bash
curl -O https://raw.githubusercontent.com/sandervg/homeassistant-bose-soundtouch-bridge/main/docker-compose.example.yml
mv docker-compose.example.yml docker-compose.yml
docker compose up -d
```

Then open `http://<address of this machine>:8766`. The page has no login, so
keep it inside your home network, or leave `WEB_PORT` empty to switch it off.

The image is published as `ghcr.io/sandervg/bose-soundtouch-bridge:latest`
(multi-arch: amd64 + arm64).

Config is via environment variables — same options as the add-on, in
UPPER_SNAKE form: `BOSE_HOST`, `PRESET_1_URL` … `PRESET_6_URL`,
`PRESET_1_DOUBLE_URL` … `PRESET_6_DOUBLE_URL` (second station, press twice),
`SYNC_PRESETS_ON_STARTUP`, `FILL_EMPTY_PRESETS`, `RELAY_HTTPS`,
`RELAY_PORT`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, `MQTT_PASSWORD`.
Docker only: `WEB_PORT` (the page) and the `/data` volume, which keeps the
stations you pick in the page.

Multi-speaker in standalone mode is available via `SPEAKERS_JSON` (a JSON
array of speaker objects containing `host`, `preset_1_url`…`preset_6_url`,
etc.):

```yaml
SPEAKERS_JSON: '[{"host":"192.168.1.20","preset_1_url":"http://stream.example/one.mp3"},{"host":"192.168.1.21"}]'
```

`network_mode: host` is required so the bridge can receive SSDP
multicast and reach the speaker's UPnP port.

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fsandervg%2Fhomeassistant-bose-soundtouch-bridge)

## What works / what doesn't

| Source | Status after Bose cloud retirement | This add-on |
|---|---|---|
| Spotify Connect | ✅ still works | not needed |
| AUX in | ✅ still works | not needed |
| TuneIn presets | ❌ broken | ✅ replaced by URL push |
| SoundTouch app `LOCAL_INTERNET_RADIO` | ❌ broken | ✅ replaced |
| http MP3/AAC streams | ✅ via local UPnP | ✅ used |
| https MP3/AAC streams | ❌ | ✅ since 2.0, through the relay |
| HLS streams (`.m3u8`), TuneIn / Apple Music radio | ❌ | ✅ since 2.1, through the relay + ffmpeg |
| Token-protected streams (some commercial radios) | ❌ | ⚠️ needs your own proxy |

## Contributors

- [@sandervg](https://github.com/sandervg) — original author and maintainer.
- [@kom101](https://github.com/kom101) — multi-speaker support, manual
  metadata overrides, Home Assistant MQTT status sensors, and the modular
  package refactor ([#2](https://github.com/sandervg/homeassistant-bose-soundtouch-bridge/pull/2)).

Contributions welcome — open an issue or PR.

## License

MIT — see [`LICENSE`](LICENSE).
