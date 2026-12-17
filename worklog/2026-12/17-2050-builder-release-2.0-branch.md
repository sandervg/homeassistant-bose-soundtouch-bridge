---
date: 2026-12-17T20:50+01:00
agent: builder
session: side session started by local_6bd6e6cf-ac11-43b5-a11c-7fb26f6a1b48 (Town), asked by Sander directly
account: sandervangampelaere@gmail.com
repo: homeassistant-bose-soundtouch-bridge
commits: [see branch release/2.0]
tags: []
status: partial
links:
  - ~/Town/home/bose-bridge/announce/ha-community-2.0.md (forum draft, not posted)
---

# 2.0 built on branch release/2.0: station page, https relay, double press. Not released.

## Asked
Sander: "what big release ... would give this bose work a real spotlight?! check what others that build the same
have done and implement. don't break any existing configs. can you see how many users are using this", then
"or release 2 even if you do your best".

## Usage (17 Dec 2026)
- Home Assistant analytics (only people who share add-on statistics): 142 installs of this add-on, all 1.8.5,
  53 with auto-update; 19 more on forks. Closest rival add-on there, Bose SoundTouch Hybrid: 36 (+6 on forks).
- GitHub: 28 stars, 9 forks, 75 unique cloners and 55 unique visitors in 14 days; most visitors from the HA forum.
- The built-in Home Assistant `soundtouch` integration: 5,338 installs. That is the audience still to reach.

## What others do
STR (184 stars, runs on the speaker), gesellix toolkit (266), soundcork (184), Hybrid (101), SixBack (88, ESP32),
OpenCloudTouch (83), AustrianApps presets. All leaders have a page with station search; most have multiroom; STR and
Hybrid have a second row by double press. Most change the speaker (SSH, redirected cloud address). We do not.
Our own forum thread: https stations asked or hit by 4 people, beginners stuck on YAML.

## Done (branch release/2.0)
- `web.py` + `page/index.html`: page through HA ingress; standalone only with WEB_PORT.
- `relay.py`: https to http for the speaker; only for stations in use.
- Second station per button by double press; new event types `preset_N_double`.
- `store.py`: page choices in /data/ui_presets.json, configuration never changed.
- Fixes: refused Stop cancelled the station; a speaker that was off at start was never retried; http stations that
  redirect to https (VRT Radio 1: 2 of 6 requests) stayed silent; dead radio-browser servers; late MQTT.

## Verified
- 60 unit tests, including a guard on every 1.8.6 option.
- 1.8.6 and 2.0 run with the same old-style configuration and presses against a fake speaker: same presets stored.
- A real https station (WQXR) and VRT Radio 1 (6 of 6) delivered audio to the fake speaker.
- Real Mosquitto broker: states, events, commands, discovery. Both Docker images build and start (arm64).
- Page in the browser: desktop, phone, dark, light.
- NOT verified: a real speaker, the page inside a real Home Assistant (ingress), whether a real speaker sends a second
  event for a double press. The real SoundTouch 20 was only read (info, presets, volume), nothing played or changed.

## Next
- [ ] Test on a real speaker with Sander's OK: https station, double press, quick presses.
- [ ] Test in a real HA: add the repository as `https://github.com/sandervg/homeassistant-bose-soundtouch-bridge#release/2.0`.
- [ ] Then merge to main, tag v2.0.0, GitHub release.
- [ ] Docker image: still 1.8.5. Actions are off, so 1.8.6 never reached Docker users. Build amd64 + arm64 on the Mac
      with buildx and push to ghcr (needs a login with write:packages).
- [ ] Post the forum draft after Sander's OK.
- [ ] 2.1 idea: speaker groups (multiroom); needs two real speakers to test.

## Learned
- analytics.home-assistant.io/addons.json lists custom add-ons too: key `66834ea7_bose_bridge`.
- A version bump on main is a release: 53 of 142 installs update by themselves.
