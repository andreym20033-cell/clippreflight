# ClipPreflight

A small, offline command-line technical preflight for short videos before publishing. Python standard library only, plus locally installed FFmpeg and ffprobe. No uploads, telemetry, account or API. Input files are opened read-only. Nothing is re-encoded to disk.

## Quick start

Requirements: Python 3.10+ and FFmpeg (including ffprobe) on PATH. An FFmpeg build must include the standard blackdetect and silencedetect filters.

```sh
python clippreflight.py "my video.mp4"
python clippreflight.py --json "my video.mp4" > report.json
python clippreflight.py --ffmpeg-dir "C:\Tools\FFmpeg\bin" "my video.mp4"
python clippreflight.py --aspect 16:9 --min-width 1280 --min-height 720 "landscape.mp4"
python clippreflight.py --allow-no-audio --silence-duration 2 --black-duration 0.6 "clip.mp4"
python clippreflight.py --help
```

On macOS/Linux, use `python3` if needed. On Windows, `py -3` also works. Give explicit `--ffmpeg` and `--ffprobe` paths if the binaries are in different folders. Use FFmpeg from https://ffmpeg.org/download.html or a trusted OS package manager.

### Checks and defaults

- Reads metadata for the first playable video stream and the first audio stream, excluding cover-art video streams.
- Decodes those streams end-to-end to a null output. Probe/decode failures, missing video, and timeouts are errors.
- Warns about display aspect ratio (9:16, ±4% relative tolerance), display-oriented dimensions below 720×1280, duration outside 1–90 s, reported FPS outside 20–60, non-square pixels, missing audio, and unknown metadata.
- Warns about black intervals of at least 0.35 s (`blackdetect`, 98% picture, pixel threshold 0.10) and low-level audio at or below -45 dB for at least 0.8 s (`silencedetect`). These are heuristics; intentional dark/silent scenes can trigger them.
- No audio warning can be disabled with `--allow-no-audio`; existing silent audio is still checked.
- Timeout defaults to 300 seconds per subprocess. Use `--timeout` for slower media.

All thresholds can be changed through command-line flags. Use `--json` for a structured report with stable issue codes, per-file metadata, detected intervals and exit code. Text and JSON output use UTF-8, including redirected Windows output with Unicode filenames. JSON is ASCII-escaped and stdout remains parseable. Batch analysis accepts multiple local paths.

| Exit code | Meaning |
|---|---|
| 0 | All inputs passed configured technical checks |
| 1 | At least one warning, no errors |
| 2 | At least one input/probe/decode error |
| 3 | Invalid options or missing tools |

This is **not** a content moderation or copyright tool, a face/identity checker, an AI artifact detector, a lip-sync checker or an editorial QA system. Reported FPS is metadata, not a constant-frame-rate certification. Audio presence does not imply intelligible dialogue; deliberate silence, black frames, and subtitles are editorial decisions. Secondary video/audio tracks are not decoded. Review the full video manually before publishing.

## Быстрый старт на русском

1. Установите Python 3.10+ и FFmpeg с ffprobe. В Windows можно указать папку с программами напрямую.
2. Распакуйте архив и откройте PowerShell/терминал в папке проекта.
3. Проверьте ролик:

```powershell
py -3 clippreflight.py --ffmpeg-dir "D:\GPT\VideoTools\tools\ffmpeg\bin" "D:\Videos\Серия 1.mp4"
py -3 clippreflight.py --json "Серия 1.mp4" > report.json
```

На Linux/macOS вместо `py -3` обычно используется `python3`. Код 0 — технических замечаний нет, 1 — предупреждения, 2 — ошибка файла/декодирования, 3 — неправильные параметры/нет инструментов. Предупреждения о паузах и чёрном экране не доказывают брак: сопоставляйте с замыслом. Проверка не распознаёт лица, сюжет, диалоги, киноляпы, права на музыку. Видео не отправляется в сеть.

## Development

```sh
python -m unittest discover -s tests -v
```

Integration tests generate tiny synthetic color and calibration-tone samples using FFmpeg; no media is bundled. See CONTRIBUTING.md.

License: MIT.
