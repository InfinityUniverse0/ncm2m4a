# NetEase Cloud Music NCM → Apple Music

[简体中文](./README.md) · **English**

![Platform: macOS](https://img.shields.io/badge/platform-macOS-333333)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB)
![Output: ALAC M4A](https://img.shields.io/badge/output-ALAC%20M4A-6955B8)

`ncm2m4a` converts local NetEase Cloud Music `.ncm` files to Apple Lossless (ALAC) `.m4a` files for the Music app on macOS. It preserves song tags, artwork, and lyrics.

## Quick start

Run these commands from the project root. Replace `Track.ncm` with the path to your file.

```sh
brew install uv ffmpeg
uv run ncm2m4a.py -o converted 'Track.ncm'
```

On the first run, uv creates a hidden `.venv` directory at the project root and installs the Python dependencies from `uv.lock`. Later runs reuse that environment. [uv project documentation](https://docs.astral.sh/uv/guides/projects/)

Drag the resulting `.m4a` file into the Music window to add it to your library. [Apple import guide](https://support.apple.com/zh-cn/guide/music/mus3081/mac)

## Batch conversion and lyrics

```sh
uv run ncm2m4a.py -o converted ./*.ncm
uv run ncm2m4a.py --lyrics 'Alternate lyrics.lrc' --lyrics-encoding gb18030 -o converted 'Track.ncm'
uv run ncm2m4a.py --help
```

By default, the script writes a matching `.m4a` next to each source file. Use `-o` to set the output directory. If the destination exists, the script reports an error and continues with the remaining inputs.

The script automatically reads a sibling `.lrc` with the same base name as the audio file. For a single track, use `--lyrics` to supply a different LRC or plain-text file. It detects UTF-8 and BOM-marked UTF-16 by default. Use `--lyrics-encoding` for other encodings.

## Lossless verification

The script accepts NCM files containing FLAC, ALAC, or integer PCM. It rejects files containing lossy audio such as MP3 or AAC. The output keeps the source sample rate and channel count, with at least the source bit depth. For integer audio above 24 bits, it uses the macOS tool `afconvert`. The script compares SHA-256 hashes of the decoded PCM and writes the result only when the hashes match.

## Metadata and lyrics

- **Standard Apple tags** retain available fields such as title, artist, album, track number, disc number, year, genre, and composer. The source audio tags take precedence, and NCM metadata fills in missing fields. Embedded JPEG and PNG artwork keeps its original bytes.
- **Custom MP4 tags** preserve the full NCM JSON in `----:com.ncm2m4a:metadata.json`, including track IDs, artist IDs, translated titles, and artwork URLs when present. FLAC Vorbis comments, picture blocks, and CUESHEET data are also preserved when present and can be read with a tool such as Mutagen.
- **Lyrics** are saved as plain text in the `©lyr` tag for viewing as custom lyrics in the Music song info window. The original LRC bytes, including timestamps, are saved in `----:com.ncm2m4a:lyrics.lrc` and can be extracted from the M4A file. [Apple lyrics guide](https://support.apple.com/zh-cn/guide/music/musf438ffc97/mac)
