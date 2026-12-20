---
date: 2026-12-20T09:57+01:00
agent: builder
session: builder subagent of the Mayor
account: Sander (Claude Code)
repo: homeassistant-bose-soundtouch-bridge
commits: [see git log v2.0.0..v2.0.1]
tags: [v2.0.1]
status: done
links: []
---

# 2.0.1: double presets in the configuration + music-note default logo

## Asked
Sander: "Add the double presets to the configuration too", later "And how do the
favicons work? Can we setup some default nice music note?" and "Release asap".

## Done
- `bose_bridge/config.yaml`: options `preset_N_double_url/_name/_favicon` (N=1..6), at the
  root and per speaker; version 2.0.1.
- `bridge.py` `_get_preset_map`: those fill slot N+10, the same slot the page's "Six more"
  uses, so `store.merge` precedence is identical to normal presets (page wins until that
  button's config URL changes). `config.py`: env `PRESET_N_DOUBLE_URL/NAME/FAVICON`.
  `helpers._sanitize_cfg_urls` cleans the double URLs too.
- Default logo `bose_bridge/page/note.png` (300px, white beamed notes on an indigo-pink
  circle, made with Pillow). Relay serves it at `http://<bridge-ip>:<relay_port>/note.png`
  (`Relay.note_url`); `_play_url` puts it in the DIDL albumArtURI when config, page and
  radio-browser give no favicon. The page serves `/note.png` and shows it instead of the
  letter. MQTT preset buttons: `entity_picture` = station favicon when there is one, icon
  `mdi:music-note` (was `mdi:radio`) otherwise.
- README (add-on + root), CHANGELOG 2.0.1, `tests/test_v201.py` (12 tests).

## Why / decisions
- Note served from the relay, not the page server: the page is ingress-only, and the
  speaker drops https. Consequence: the relay port now also opens for a station without
  a logo (README says so). With `relay_https: false` there is no default logo on the
  speaker (empty albumArt as before).
- HA entities get the mdi music-note icon rather than the PNG: an http LAN URL as
  entity_picture breaks in an https HA frontend (mixed content).
- No translations folder exists in the add-on, so none added.

## Verified
- `python3 -m pytest -q`: 72 passed; `python3 -m unittest discover -s tests`: OK (72).
- NOT verified: on a real speaker (does the SoundTouch display show the note?), in a real
  HA add-on Configuration tab, or the page in a browser.

## Next
- [ ] Sander: check on the real speaker that the note appears for a station without logo,
      and that `preset_N_double_url` from the Configuration tab plays on a double press.
- [ ] The page's reset button for a second-row slot still says "Remove this station"; with a
      configured double station it now returns to that station. Wording could follow.
- [ ] Docker image on ghcr still 1.8.5 (Actions off).

## Learned
- Double station = slot N+10 everywhere (store, page, bridge); config only had to feed it.
