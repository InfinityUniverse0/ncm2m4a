# 网易云音乐 NCM → Apple Music

**简体中文** · [English](./README.en.md)

![平台：macOS](https://img.shields.io/badge/platform-macOS-333333)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB)
![输出：ALAC M4A](https://img.shields.io/badge/output-ALAC%20M4A-6955B8)

`ncm2m4a` 在 macOS 上将网易云音乐的本地 `.ncm` 文件转换为可导入「音乐」的 Apple Lossless（ALAC）`.m4a`，并保留歌曲标签、封面和歌词。

## 快速开始

在项目根目录运行以下命令。将 `Track.ncm` 换成自己的文件路径。

```sh
brew install uv ffmpeg
uv run ncm2m4a.py -o converted 'Track.ncm'
```

首次运行时，uv 在项目根目录创建隐藏的 `.venv`，并按 `uv.lock` 安装 Python 依赖。之后的 `uv run` 会复用项目环境。[uv 项目文档](https://docs.astral.sh/uv/guides/projects/)

将生成的 `.m4a` 拖入 macOS「音乐」窗口即可添加到资料库。[Apple 导入指南](https://support.apple.com/zh-cn/guide/music/mus3081/mac)

## 批量转换和歌词

```sh
uv run ncm2m4a.py -o converted ./*.ncm
uv run ncm2m4a.py --lyrics '另存的歌词.lrc' --lyrics-encoding gb18030 -o converted 'Track.ncm'
uv run ncm2m4a.py --help
```

默认将同名 M4A 写到源文件旁，可用 `-o` 指定输出目录。遇到同名输出时，脚本会报错，并继续处理其余输入。

脚本自动读取与音频文件同目录、同名的 `.lrc`。转换单曲时，也可用 `--lyrics` 指定 LRC 或纯文本歌词。默认识别 UTF-8 和带 BOM 的 UTF-16，其他编码可通过 `--lyrics-encoding` 指定。

## 无损校验

支持内嵌 FLAC、ALAC 或整数 PCM 的 NCM 文件。内嵌 MP3、AAC 等有损音频时，脚本会报错。输出保留采样率和声道，位深至少与源音轨一致。超过 24 位的整数音频使用 macOS 自带的 `afconvert`。每次转换都会比较源文件和输出文件解码后的 PCM SHA-256，校验通过后才写出结果。

## 元数据和歌词

- **Apple 标准标签**保留源文件中已有的歌名、艺人、专辑、曲序、碟号、年份、流派和作曲等字段。优先采用音轨自带的标签，再用 NCM 字段补齐。内嵌 JPEG 和 PNG 封面以原始字节写入。
- **自定义 MP4 标签**中的 `----:com.ncm2m4a:metadata.json` 保存完整 NCM JSON，包括源文件提供的曲目 ID、艺人 ID、译名和封面 URL。源 FLAC 带有的 Vorbis 评论、图片块和 CUESHEET 也会保存，可用 Mutagen 等工具读取。
- **歌词**正文写入标准标签 `©lyr`，在「音乐」的歌曲信息中显示为普通自定义歌词。带时间戳的原始 LRC 字节保存在 `----:com.ncm2m4a:lyrics.lrc`，可从 M4A 中提取。[Apple 歌词指南](https://support.apple.com/zh-cn/guide/music/musf438ffc97/mac)
