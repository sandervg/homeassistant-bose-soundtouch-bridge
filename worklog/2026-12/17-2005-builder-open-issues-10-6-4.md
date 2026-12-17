---
date: 2026-12-17T20:05+01:00
agent: builder
session: side session started by local_6bd6e6cf-ac11-43b5-a11c-7fb26f6a1b48 (Town)
account: sandervangampelaere@gmail.com
repo: homeassistant-bose-soundtouch-bridge
commits: [243a07f, 0a2ee8c, 953368e, 2629b02, 2f358c3]
tags: [v1.8.6]
status: done
links:
  - https://github.com/sandervg/homeassistant-bose-soundtouch-bridge/issues/10
  - https://github.com/sandervg/homeassistant-bose-soundtouch-bridge/issues/6
  - https://github.com/sandervg/homeassistant-bose-soundtouch-bridge/issues/4
  - https://github.com/sandervg/homeassistant-bose-soundtouch-bridge/releases/tag/v1.8.6
  - https://github.com/sandervg/homeassistant-bose-soundtouch-bridge/issues/6#issuecomment-7817535222
  - https://github.com/sandervg/homeassistant-bose-soundtouch-bridge/issues/4#issuecomment-7817535695
---

# Worked through the three open issues: #10 fixed and closed, #6 and #4 improved, still open

## Asked
Sander: "can you work through all of these issues". Brief from the Mayor: fix each on a branch, test
locally, merge when the checks pass, close only what is verified, leave Paul's HA alone.

## Done
- **#10** (Last Preset Time always `unknown`): timestamp now has a UTC offset (`helpers.now_timestamp`).
  Added the MQTT event entity the reporter suggested (`event.bose_<id>_preset_pressed`, `preset_1..6`,
  published non-retained so HA does not replay a press). Merged 243a07f, issue closed by `Fixes #10`.
- **#6** (presets do nothing with Music Assistant): likely root cause is that the firmware sends no
  WebSocket event for an EMPTY preset button, and the bridge never stores anything for blank-URL presets.
  Startup now logs which blank-URL buttons are empty; new opt-in `fill_empty_presets` (add-on option,
  per speaker, env `FILL_EMPTY_PRESETS`, default off) stores a placeholder on empty buttons only. Merged
  0a2ee8c (`Refs #6`, issue left open).
- **#4** (ST-10 description URL 404): 1.8.4 already had an SSDP fallback; added a step before it that
  tries the same path with the speaker's other MAC addresses from `/info` (works without multicast).
  Merged 953368e (`Refs #4`, issue left open).
- Docs: add-on README (event entity, empty buttons), README env list, docker-compose example,
  CHANGELOG "Unreleased (next: 1.8.6)".

## Why / decisions
- No version bump and no tag: a bump in `config.yaml` is what makes HA offer the update, including on
  Paul's HA (auto-update would install it). Release waits for Sander's OK.
- `fill_empty_presets` is opt-in because it writes to the speaker and is not hardware-verified.
- Event entity is extra, existing sensors unchanged, so nobody's automation breaks.

## Verified
- `python3 -m unittest discover -s tests` on the Mac after each rebase: 33, 38, 40 tests OK.
- NOT verified on a speaker or HA: that HA accepts the new timestamp (it is standard ISO 8601 with
  offset), that a placeholder preset fires `nowSelectionUpdated`, that an ST-10's UUID uses another MAC.
- No GitHub Actions used.

## Release (later the same evening, Sander's OK via the Mayor: "release 1.8.6, post the #6 comment, ask on #4")
- Released 1.8.6: config.yaml bump + CHANGELOG heading (2f358c3), annotated tag v1.8.6 (tag object 2648f2a),
  `push --follow-tags`, GitHub release created. Actions confirmed off before; no new workflow run after.
  The update will show on Paul's HA (auto-update would install it).
- Posted the #6 comment (draft as written) and a #4 comment asking the reporter to test 1.8.6. Both stay open.

## Next
- [ ] Wait for reporter replies on #6 and #4; close each once someone confirms it works.
- [ ] Remote branches fix/6-…, fix/4-… are pre-rebase copies (content is on main); delete after Sander's OK.
- [ ] Small bug seen, not fixed: in `main()` HA discovery is published before `run()` loads the preset
      map, so button names never show the station label.

## Learned
- Empty SoundTouch preset buttons send no WebSocket event at all; blank-URL presets need something stored.
- MQTT event payloads must be published with retain=False.
