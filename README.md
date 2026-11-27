# Cover Art Picker

A [MusicBrainz Picard 3](https://picard.musicbrainz.org/) plugin to search, compare, and apply high-resolution album cover art from multiple sources in one dialog — no API keys, logins, or third-party dependencies required.

## Features

- **Built-in sources**:
  - **Apple Music** — queries US, CN, TW, and JP stores sequentially, deduplicates across regions, and fetches up to `3000×3000` (falls back to `1200×1200`).
  - **NetEase Cloud Music** — fetches original unresized artwork.
  - **QQ Music** — fetches original unresized masters (`T002M000`), with automatic fallback through `1500 → 1200 → 800 → 500`.
  - **Deezer** — fetches up to `1920×1920` (automatically probing `1500×1500` / `1400×1400` when the CDN downgrades smaller masters).
  - **Bandcamp** — fetches artist-uploaded originals (`_0.jpg`), falling back to `1200×1200` (`_10.jpg`).
- **Picard providers**: queries all enabled cover art providers in Picard's Cover Art settings alongside the built-in sources.
- **Resolution-first sorting**: candidates are sorted from highest decoded resolution to lowest as they arrive.
- **Deduplication**: identical images are merged by SHA-256 with all matching source labels preserved.
- **Native Picard integration**: replaces only the front cover via Picard's `CoverArtSetter`, preserving other artwork types and honoring Picard's embed/save settings.

## Installation

Requires **Picard 3** (Plugin API 3.0).

1. Open Picard 3 → **Options → Options → Plugins → Install from URL** and enter:
   ```text
   https://github.com/icue/picard-plugin-cover-art-picker
   ```
   *(Or clone the repository locally and use **Install from local repository** on the folder containing `MANIFEST.toml`.)*
2. Enable **Cover Art Picker** and restart Picard if the context menu entry does not appear immediately.

CLI alternative:

```bash
picard-cli plugins install https://github.com/icue/picard-plugin-cover-art-picker
```

## Usage

1. Select a loaded album in Picard's right pane.
2. Right-click → **Plugins → Choose cover art from multiple sources…**
3. Optionally adjust the **Artist** or **Album** search fields and click **Search**.
4. Select the cover you want from the resolution-sorted grid, click **Apply selected cover**, and then **Save** the album in Picard.

## Testing

Run the offline unit test suite:

```bash
python -B -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
