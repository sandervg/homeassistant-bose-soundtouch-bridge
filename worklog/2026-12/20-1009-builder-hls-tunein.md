---
date: 2026-12-20T10:09+01:00
agent: builder
session: builder subagent (Mayor brief "HLS / TuneIn 2.1.0")
account: Sander (Claude Code)
repo: homeassistant-bose-soundtouch-bridge
commits: [see git log v2.1.0]
tags: [v2.1.0]
status: done
links: []
---

# 2.1.0: TuneIn / HLS radio through relay + ffmpeg, TuneIn search, custom URL with name/logo

## Asked
Make https://opml.radiotime.com/Tune.ashx?id=s345733&formats=hls (Apple Music Chill) play on
the SoundTouch; release 2.1.0 as soon as tests pass. Later added by Sander via the Mayor: TuneIn
search in the page ("In 2.1"), and a small custom-URL option with name and logo. Field result
from his speaker: ADTS AAC (radioparadise aac-320) plays, so AAC copy is the default.

## Done
- `bose_bridge/hls.py` (new): detect TuneIn Tune.ashx / `.m3u8` (also with `&amp;`);
  `resolve_tunein` (render=json, formats=hls; skips TuneIn's "notcompatible" mp3 and then asks
  formats=hls,aac,mp3); `pick_variant` (highest BANDWIDTH, first listed wins = main host over
  backup); `resolve_source` -> (url, is_hls); `tunein_meta` (Describe.ashx name + logo, logo over
  http); ffmpeg command: `-c:a copy -f adts` (audio/aac) or `libmp3lame 320k` (audio/mpeg).
- `relay.py`: HLS tokens are streamed through ffmpeg; resolved again at every (re)start so a new
  accessKey is used; restarts while the speaker listens (5 empty restarts = give up). Plain
  TuneIn mp3 stations are relayed unchanged. An https address whose answer is an HLS playlist
  (content-type mpegurl + #EXT-X-) is switched to ffmpeg. Non-HLS behaviour unchanged.
- `bridge.py`: HLS URLs always go through the relay (also http ones); clear errors when the
  relay is off or ffmpeg is missing; DIDL mime audio/aac (or audio/mpeg in mp3 mode); TuneIn
  name/logo when none configured. HLS skipped in the https-redirect warm-up.
- `stations.py`: `search_tunein` (Search.ashx, 2 s timeout, stations `sNNN` only, URL
  `Tune.ashx?id=<id>&formats=hls`, empty on any failure); `resolve` accepts HLS/TuneIn and keeps
  the address as given. `web.py`: search merges TuneIn after radio-browser (in parallel; only
  errors when both fail); assign takes an optional logo (validated http/https), fills TuneIn
  name/logo when empty.
- Page: TuneIn tag on results; "Custom name and logo" (small details) under the stream-address
  field, same assign path, normal or second station; address pattern http(s).
- Option `hls_mode: list(aac|mp3)?` (env `HLS_MODE`), version 2.1.0; ffmpeg in both Dockerfiles.
- Tests `tests/test_v210.py` (32 tests, mocked HTTP/ffmpeg); `test_v2.test_resolve` updated
  (an .m3u8 is now accepted). CHANGELOG 2.1.0, add-on README section, root README lines.

## Why / decisions
- ffmpeg instead of a Python TS demuxer: handles playlist refresh, segment fetch and remux.
  Re-resolving from the TuneIn link at every start instead of caching the master: the
  accessKey expires (~6 h).
- 256k variant = AAC-LC (64k is HE-AAC): better quality and the safer codec for the speaker.
- Search stores `formats=hls` as the Mayor asked; the resolver's fallback makes non-HLS TuneIn
  stations play anyway.

## Verified
- `python3 -m unittest discover -s tests`: 104 OK; `python3 -m pytest -q`: 104 passed.
- Live from this Mac (real TuneIn + Apple + local ffmpeg, real relay): Apple Music Chill
  resolves to the usw/256.m3u8 variant; relay answered audio/aac, 200 kB in 1 s, ffprobe:
  AAC LC 48 kHz stereo 256 kb/s ADTS. TuneIn search returns stations; s196434 resolves to its
  plain mp3 stream. (The Mac's Python needed SSL_CERT_FILE=/etc/ssl/cert.pem; not an add-on issue.)
- NOT verified: on a real SoundTouch, the add-on Docker build with `apk add ffmpeg` (no Docker
  build here), the page in a browser, long-run playback over a key expiry.

## Next
- [ ] Sander: press the Apple Music Chill button on the real speaker; if silent, set
      `hls_mode: mp3` and try again; report which works.
- [ ] Check the add-on build log on HA: ffmpeg from apk on the HA base image (size +~50 MB).
- [ ] radio-browser search still drops its own `hls: 1` stations; they could now be allowed.
- [ ] Docker image on ghcr still 1.8.5 (Actions off).
- Connector (house rules §6): personal repo for home, not a team tool; nothing to add.

## Learned
- TuneIn Tune.ashx without HLS answers a spoken "notcompatible" mp3 instead of an error; filter
  it and retry with formats=hls,aac,mp3.
