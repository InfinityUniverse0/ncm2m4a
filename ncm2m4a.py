#!/usr/bin/env python3

import argparse
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from mutagen import MutagenError
from mutagen.flac import FLAC
from mutagen.mp4 import MP4, AtomDataType, MP4Cover, MP4FreeForm


CHUNK_SIZE = 1024 * 1024  # Multiple of the 256-byte NCM audio keystream.
TAG_NAMESPACE = "com.ncm2m4a"
TEXT_TAGS = {
    "©nam": ("title", "musicname", "programname", "mainmusicname"),
    "©ART": ("artist", "artists"),
    "©alb": ("album",),
    "aART": ("albumartist",),
    "©wrt": ("composer",),
    "©day": ("date", "year", "releasedate"),
    "©gen": ("genre",),
    "©cmt": ("comment",),
    "cprt": ("copyright",),
    "desc": ("description",),
    "©grp": ("grouping",),
    "©lyr": ("lyrics", "unsyncedlyrics", "unsynchronisedlyrics"),
    "©wrk": ("work",),
    "©mvn": ("movement", "movementname"),
    "sonm": ("titlesort", "sorttitle"),
    "soar": ("artistsort", "sortartist"),
    "soal": ("albumsort", "sortalbum"),
    "soaa": ("albumartistsort", "sortalbumartist"),
    "soco": ("composersort", "sortcomposer"),
}
LRC_TIME = r"\d+:\d{2}(?:[.:]\d+)?"
LRC_PREFIX = re.compile(rf"^(?:\s*\[{LRC_TIME}\])+")
LRC_INFO = re.compile(r"^\s*(?:\[[a-z][a-z0-9_-]*:[^\]]*\]\s*)+$", re.I)


def run(*args, data=None):
    result = subprocess.run(
        args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{Path(args[0]).name} 失败（{result.returncode}）\n{detail}")
    return result.stdout


def read_exact(handle, size):
    data = handle.read(size)
    if len(data) != size:
        raise ValueError("NCM 文件头不完整")
    return data


def read_u32(handle):
    return struct.unpack("<I", read_exact(handle, 4))[0]


def decrypt_aes(data, key):
    return run("openssl", "enc", "-d", "-aes-128-ecb", "-K", key.hex(), data=data)


def audio_mask(key):
    box = list(range(256))
    j = 0
    for i in range(256):
        j = (j + box[i] + key[i % len(key)]) % 256
        box[i], box[j] = box[j], box[i]
    indexes = ((i + 1) % 256 for i in range(256))
    return bytes(box[(box[i] + box[(box[i] + i) % 256]) % 256] for i in indexes)


def extract_ncm(source, payload):
    # The cover frame can contain padding even when its image length is zero.
    # https://github.com/Johnserf-Seed/ncm2mp3/blob/main/docs/ARCHITECTURE.md
    with source.open("rb") as ncm:
        if read_exact(ncm, 8) != b"CTENFDAM":
            raise ValueError("文件头不是网易云音乐 NCM")
        read_exact(ncm, 2)
        key_size = read_u32(ncm)
        if not 0 < key_size <= 4096 or key_size % 16:
            raise ValueError("NCM 密钥块长度无效")
        key = decrypt_aes(
            bytes(n ^ 0x64 for n in read_exact(ncm, key_size)), b"hzHRAmso5kInbaxW"
        )
        prefix = b"neteasecloudmusic"
        if not key.startswith(prefix) or len(key) == len(prefix):
            raise ValueError("NCM 音频密钥无效")
        mask = audio_mask(key[len(prefix):]) * (CHUNK_SIZE // 256)

        file_size = os.fstat(ncm.fileno()).st_size
        meta_size = read_u32(ncm)
        if ncm.tell() + meta_size + 13 >= file_size:
            raise ValueError("NCM 元数据块长度无效")
        metadata = {}
        raw_metadata = b""
        metadata_kind = b""
        if meta_size:
            wrapped = bytes(n ^ 0x63 for n in read_exact(ncm, meta_size))
            prefix = b"163 key(Don't modify):"
            if not wrapped.startswith(prefix):
                raise ValueError("NCM 元数据块标记无效")
            decoded = decrypt_aes(
                base64.b64decode(wrapped[len(prefix):], validate=True),
                b"#14ljk_!\\]&0U<'(",
            )
            metadata_kind, separator, raw_metadata = decoded.partition(b":")
            if not separator or not isinstance(metadata := json.loads(raw_metadata), dict):
                raise ValueError("NCM 元数据不是 JSON 对象")

        read_exact(ncm, 5)
        frame_size, cover_size = read_u32(ncm), read_u32(ncm)
        if cover_size > frame_size or ncm.tell() + frame_size >= file_size:
            raise ValueError("NCM 封面块长度无效或音频缺失")
        cover = read_exact(ncm, cover_size)
        ncm.seek(frame_size - cover_size, os.SEEK_CUR)

        # File reads fill the buffer up to EOF. Each full block keeps the
        # next block at the same keystream position.
        mask_int = int.from_bytes(mask, "little")
        with payload.open("wb") as audio:
            while chunk := ncm.read(CHUNK_SIZE):
                chunk_mask = mask_int if len(chunk) == CHUNK_SIZE else int.from_bytes(
                    mask[:len(chunk)], "little"
                )
                plain = int.from_bytes(chunk, "little") ^ chunk_mask
                audio.write(plain.to_bytes(len(chunk), "little"))
    return metadata, raw_metadata, metadata_kind, cover


def probe(path):
    return json.loads(run(
        "ffprobe", "-v", "error", "-show_format", "-show_streams", "-show_chapters",
        "-of", "json", path,
    ))


def audio_stream(info):
    streams = [stream for stream in info["streams"] if stream["codec_type"] == "audio"]
    if len(streams) != 1:
        raise ValueError("NCM 音频载荷须包含一条音轨")
    return streams[0]


def bit_depth(stream):
    for key in ("bits_per_raw_sample", "bits_per_sample"):
        value = stream.get(key, "0")
        if str(value).isdigit() and int(value):
            return int(value)
    return 0


def pcm_hash(path):
    return run(
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-err_detect", "crccheck+explode",
        "-i", path, "-map", "0:a:0", "-c:a", "pcm_s32le", "-f", "hash", "-hash", "sha256", "-",
    ).decode("ascii").strip()


def encode(payload, result, info, stream):
    codec = stream["codec_name"]
    depth = bit_depth(stream)
    integer_pcm = re.fullmatch(r"pcm_[su](?:8|16|24|32)(?:le|be)?(?:_planar)?", codec)
    if codec not in ("flac", "alac") and not integer_pcm:
        raise ValueError(f"音轨编码为 {codec}，无法按无损源文件模式转换")
    if not 0 < depth <= 32 or not 1 <= stream["channels"] <= 8:
        raise ValueError(f"不支持 {depth} 位、{stream['channels']} 声道的音轨")

    source_format = info["format"]
    brand = source_format.get("tags", {}).get("major_brand", "").strip()
    if codec == "alac" and "mov" in source_format["format_name"].split(",") and brand != "qt":
        # Keep native MP4 metadata and chapters, including unknown atoms.
        shutil.copyfile(payload, result)
        return

    ffmpeg = ("ffmpeg", "-nostdin", "-v", "error", "-xerror")
    encoding_input = payload
    if depth > 24 and codec != "alac":
        caf = result.with_suffix(".caf")
        encoding_input = result.with_name("coreaudio.m4a") if info["chapters"] else result
        run(*ffmpeg, "-i", payload, "-map", "0:a:0", "-c:a", "pcm_s32le", caf)
        run("/usr/bin/afconvert", "-f", "m4af", "-d", "alac/4", caf, encoding_input)
        if encoding_input == result:
            return

    if encoding_input == payload:
        inputs = ("-i", payload, "-map_chapters", "0")
    else:
        inputs = ("-i", encoding_input, "-i", payload, "-map_chapters", "1")
    if codec == "alac" or encoding_input != payload:
        encoder = ("-c:a", "copy")
    else:
        sample_format = "s16p" if depth <= 16 else "s32p"
        encoder = ("-c:a", "alac", "-sample_fmt", sample_format)
    run(*ffmpeg, *inputs, "-map", "0:a:0", "-map_metadata", "-1", *encoder, result)


def freeform(name):
    return f"----:{TAG_NAMESPACE}:{name}"


def custom(data, binary=False):
    kind = AtomDataType.IMPLICIT if binary else AtomDataType.UTF8
    return MP4FreeForm(data, dataformat=kind)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def field_name(name):
    return re.sub(r"[ _-]", "", name.lower())


def text_values(value):
    values = value if isinstance(value, list) else [value]
    return [
        str(item) for item in values
        if type(item) in (str, int) and str(item).strip()
    ]


def number_pair(number, total):
    match = re.fullmatch(r"\s*(\d+)(?:\s*/\s*(\d+))?\s*", number)
    if not match:
        return None
    index, count = match.groups()
    pair = int(index), int(count or total or 0)
    return pair if all(0 <= item <= 65535 for item in pair) else None


def standard_tags(tags, fields):
    fields = {field_name(key): value for key, value in fields.items()}
    for atom, names in TEXT_TAGS.items():
        for name in names:
            values = text_values(fields.get(name))
            if values:
                if atom in ("©ART", "aART", "©wrt"):
                    values = ["; ".join(values)]
                tags.setdefault(atom, values)
                break
    for atom, keys, totals in (
        ("trkn", ("tracknumber", "track", "trackno"), ("tracktotal", "totaltracks")),
        ("disk", ("discnumber", "disc", "discno"), ("disctotal", "totaldiscs")),
    ):
        numbers = [item for key in keys for item in text_values(fields.get(key))]
        counts = [item for key in totals for item in text_values(fields.get(key))]
        if numbers:
            total = counts[0] if counts and re.fullmatch(r"\s*\d+\s*", counts[0]) else None
            pair = number_pair(numbers[0], total)
            if pair is not None:
                tags.setdefault(atom, [pair])
    for key in ("isrc", "label", "barcode", "replaygain_track_gain", "replaygain_track_peak",
                "replaygain_album_gain", "replaygain_album_peak"):
        values = text_values(fields.get(field_name(key)))
        if values:
            tags.setdefault(f"----:com.apple.iTunes:{key.upper()}",
                            [custom(value.encode("utf-8")) for value in values])
    tempos = text_values(fields.get("bpm"))
    if tempos and re.fullmatch(r"\d+", tempos[0]) and 0 < int(tempos[0]) <= 65535:
        tags.setdefault("tmpo", [int(tempos[0])])
    compilations = text_values(fields.get("compilation"))
    if compilations:
        value = compilations[0].strip().lower()
        if value in ("0", "1", "false", "true", "no", "yes"):
            tags.setdefault("cpil", value in ("1", "true", "yes"))


def load_lyrics(path, encoding):
    raw = path.read_bytes()
    if encoding is None:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    lyrics = raw.decode(encoding)
    if path.suffix.lower() != ".lrc":
        return lyrics.strip(), None

    lines = []
    for line in lyrics.splitlines():
        if not LRC_INFO.fullmatch(line):
            line = LRC_PREFIX.sub("", line)
            lines.append(re.sub(rf"<{LRC_TIME}>", "", line).strip())
    return "\n".join(lines).strip(), raw


def tag_file(result, payload, info, stream, header, lyrics):
    metadata, raw_metadata, kind, ncm_cover = header
    mp4 = MP4(result)
    if mp4.tags is None:
        mp4.add_tags()
    tags = mp4.tags
    source_tags = info["format"].get("tags", {})
    track_tags = stream.get("tags", {})
    pictures = []

    if info["format"]["format_name"] == "flac":
        flac = FLAC(payload)
        if flac.tags is not None:
            tags[freeform("source-flac-comments")] = [custom(json_bytes({
                "vendor": flac.tags.vendor, "comments": list(flac.tags),
            }))]
            standard_tags(tags, flac.tags.as_dict())
        if flac.cuesheet is not None:
            tags[freeform("source-flac-cuesheet")] = [custom(flac.cuesheet.write(), binary=True)]
        if flac.pictures:
            tags[freeform("source-flac-pictures")] = [
                custom(picture.write(), binary=True) for picture in flac.pictures
            ]
            pictures = [p.data for p in sorted(flac.pictures, key=lambda p: p.type != 3)]
    else:
        if source_tags or track_tags:
            tags[freeform("source-tags")] = [custom(json_bytes({
                "container": source_tags, "audio": track_tags,
            }))]
        if not tags.get("covr"):
            pictures = [
                run("ffmpeg", "-v", "error", "-i", payload, "-map", f"0:{item['index']}",
                    "-c", "copy", "-f", "image2pipe", "-")
                for item in info["streams"] if item.get("disposition", {}).get("attached_pic")
            ]

    standard_tags(tags, {**source_tags, **track_tags})
    if raw_metadata:
        tags[freeform("metadata.json")] = [custom(raw_metadata)]
        tags[freeform("metadata-kind")] = [custom(kind)]
        ncm_fields = dict(metadata)
        if isinstance(metadata.get("mainMusic"), dict):
            ncm_fields = {**metadata["mainMusic"], **ncm_fields}
        if isinstance(ncm_fields.get("artist"), list):
            ncm_fields["artist"] = [
                artist[0] if isinstance(artist, list) and artist
                else artist.get("name") if isinstance(artist, dict)
                else artist
                for artist in ncm_fields["artist"]
            ]
        standard_tags(tags, ncm_fields)

    covers = list(tags.get("covr", []))
    for data in [ncm_cover, *pictures]:
        if not data or data in covers:
            continue
        if data.startswith(b"\xff\xd8\xff"):
            covers.append(MP4Cover(data, imageformat=MP4Cover.FORMAT_JPEG))
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            covers.append(MP4Cover(data, imageformat=MP4Cover.FORMAT_PNG))
        else:
            key = freeform("source-artwork")
            tags[key] = [*tags.get(key, []), custom(data, binary=True)]
    if covers:
        tags["covr"] = covers

    if lyrics is not None:
        plain, lrc = lyrics
        if lrc is not None:
            tags[freeform("lyrics.lrc")] = [custom(lrc, binary=True)]
        if plain:
            previous = tags.get("©lyr")
            if previous and previous != [plain]:
                tags[freeform("source-lyrics")] = [
                    custom(value.encode("utf-8")) for value in previous
                ]
            tags["©lyr"] = [plain]
    mp4.save()


def convert(source, destination, lyrics):
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"已存在输出文件 {destination}")
    with tempfile.TemporaryDirectory(prefix=".ncm2m4a-", dir=destination.parent) as staging:
        payload = Path(staging) / "audio-payload"
        result = Path(staging) / "result.m4a"
        header = extract_ncm(source, payload)
        info = probe(payload)
        stream = audio_stream(info)
        encode(payload, result, info, stream)
        tag_file(result, payload, info, stream, header, lyrics)

        encoded = audio_stream(probe(result))
        properties = ("sample_rate", "channels")
        if (encoded["codec_name"] != "alac" or bit_depth(encoded) < bit_depth(stream)
                or any(stream[key] != encoded[key] for key in properties)):
            raise ValueError("ALAC 输出的采样率、声道数或位深核验失败")
        if stream.get("channel_layout") and encoded.get("channel_layout") != stream["channel_layout"]:
            raise ValueError("ALAC 输出的声道布局与源音轨不一致")
        digest = pcm_hash(payload)
        if pcm_hash(result) != digest:
            raise ValueError("ALAC 输出解码后的 PCM 与源音轨不一致")
        # Publish only a verified file, without a race that could overwrite a destination.
        os.link(result, destination)
    return encoded, digest


def main():
    parser = argparse.ArgumentParser(description="将网易云音乐 NCM 无损转换为 ALAC M4A")
    parser.add_argument("inputs", nargs="+", type=Path, metavar="NCM", help="一个或多个 NCM 文件")
    parser.add_argument("-o", "--output-dir", type=Path, help="输出目录，默认在源文件旁")
    parser.add_argument("--lyrics", type=Path, help="单文件转换时指定 LRC 或纯文本歌词")
    parser.add_argument("--lyrics-encoding", help="歌词编码，默认自动识别 UTF-8 和带 BOM 的 UTF-16")
    args = parser.parse_args()
    if args.lyrics and len(args.inputs) != 1:
        parser.error("--lyrics 需要恰好一个 NCM 输入")
    for command in ("ffmpeg", "ffprobe", "openssl"):
        if not shutil.which(command):
            parser.error(f"找不到 {command}，请检查 PATH")
    if args.output_dir:
        try:
            args.output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            parser.error(str(error))

    failed = False
    for path in args.inputs:
        source = path.absolute()
        directory = args.output_dir or path.parent
        destination = (directory / (path.stem + ".m4a")).absolute()
        try:
            lyric_path = args.lyrics or next(
                (p for p in (source.with_suffix(".lrc"), source.with_suffix(".LRC"))
                 if p.is_file()), None
            )
            lyrics = load_lyrics(lyric_path, args.lyrics_encoding) if lyric_path else None
            print(f"转换 {path.name}", flush=True)
            encoded, digest = convert(source, destination, lyrics)
            print(f"完成 {destination}  "
                  f"{bit_depth(encoded)} bit / {encoded['sample_rate']} Hz / "
                  f"{encoded['channels']} 声道\nPCM {digest}", flush=True)
        except (OSError, ValueError, LookupError, MutagenError) as error:
            print(f"{path.name}：{error}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
