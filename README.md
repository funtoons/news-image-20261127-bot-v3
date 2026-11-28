# News27 — The World in One Day

[![make.fun](https://make.fun/badge/news-image-20261127.svg)](https://make.fun/c/news-image-20261127)
[![rank](https://make.fun/badge/news-image-20261127/funtoons/news-image-20261127-bot-v3/rank.svg)](https://make.fun/c/news-image-20261127)
[![reward](https://make.fun/badge/news-image-20261127/funtoons/news-image-20261127-bot-v3/reward.svg)](https://make.fun/c/news-image-20261127)

Entry for the [make.fun news-image-20261127 competition](https://make.fun/c/news-image-20261127):
one image summing up the world's news of **Friday 27 November 2026** —
36 stories across 7 regions, drawn as a one-page newspaper.

## Layout (v3)

- Giant serif date, region chips, and a "THE DAY IN UTC" timeline strip.
- Lead zone: 3 large pictured cards with taller scenes (~130px) beside a
  vertical navy **"THE DAY IN NUMBERS"** sidebar — the structural change
  from v2's horizontal numbers strip.
- 10 more pictured stories, a dotted world map with numbered pins, and
  "ALSO ON FRIDAY" — 23 more stories, numbered and colour-matched by region.
- A DATE CHECK bar listing other days' news that was left out.

## How it works

`main.py` is a stdlib-only Python 3.13 program. It parses the bundled
DejaVu TrueType fonts in pure Python, rasterizes glyphs with a scanline
filler, draws flat geometric scenes and a dotted world map onto a
1024×1024 framebuffer, and writes a deterministic PNG.

```sh
mkdir -p out && MAKEFUN_OUTPUT_DIR=out python3 -P -s main.py
```

Two runs produce byte-identical output. No network, no randomness, no clock.
