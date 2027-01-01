#!/usr/bin/env python3
"""ClipPreflight: local technical checks for short video files."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from fractions import Fraction

__version__ = "0.1.1"
BLACK = re.compile(r"black_start:([\d.\-]+)\s+black_end:([\d.\-]+)\s+black_duration:([\d.\-]+)")
SILENCE_START = re.compile(r"silence_start:\s*([\d.\-]+)")
SILENCE_END = re.compile(r"silence_end:\s*([\d.\-]+)\s*\|\s*silence_duration:\s*([\d.\-]+)")


class UsageError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def finite(value):
    try:
        f = float(value)
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None


def ratio(value):
    try:
        r = float(Fraction(str(value).replace(":", "/")))
        return r if math.isfinite(r) and r > 0 else None
    except (ValueError, ZeroDivisionError, TypeError):
        return None


def positive(value):
    number = finite(value)
    if number is None or number <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return number


def aspect_arg(value):
    if ratio(value) is None:
        raise argparse.ArgumentTypeError("use a positive aspect ratio, e.g. 9:16")
    return value


def executable(explicit, directory, name):
    candidate = explicit or (str(Path(directory).expanduser() / (name + (".exe" if os.name == "nt" else ""))) if directory else name)
    found = shutil.which(candidate)
    if not found and explicit and Path(candidate).is_file():
        found = str(Path(candidate).resolve())
    if not found:
        raise UsageError(f"{name} not found: {candidate}. Install FFmpeg or specify --ffmpeg-dir.")
    return found


def run(cmd, timeout):
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          shell=False, check=False)


def parser():
    p = Parser(description=__doc__)
    p.add_argument("files", nargs="+", help="one or more local video paths")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--json", action="store_true", help="machine-readable report to stdout")
    p.add_argument("--ffmpeg-dir", help="directory containing ffmpeg and ffprobe")
    p.add_argument("--ffmpeg", help="explicit ffmpeg executable path")
    p.add_argument("--ffprobe", help="explicit ffprobe executable path")
    p.add_argument("--aspect", type=aspect_arg, default="9:16")
    p.add_argument("--aspect-tolerance", type=positive, default=0.04,
                   help="maximum relative aspect difference (default 0.04 = 4%%)")
    p.add_argument("--min-width", type=int, default=720)
    p.add_argument("--min-height", type=int, default=1280)
    p.add_argument("--min-duration", type=positive, default=1.0)
    p.add_argument("--max-duration", type=positive, default=90.0)
    p.add_argument("--min-fps", type=positive, default=20.0)
    p.add_argument("--max-fps", type=positive, default=60.0)
    p.add_argument("--black-duration", type=positive, default=0.35)
    p.add_argument("--black-pixel-threshold", type=float, default=0.10)
    p.add_argument("--black-picture-ratio", type=float, default=0.98)
    p.add_argument("--silence-duration", type=positive, default=0.8)
    p.add_argument("--silence-db", type=float, default=-45.0)
    p.add_argument("--allow-no-audio", action="store_true", help="do not warn on video without an audio stream")
    p.add_argument("--timeout", type=positive, default=300.0, help="seconds per subprocess")
    return p


def validate(a):
    if a.min_width < 1 or a.min_height < 1:
        raise UsageError("minimum dimensions must be positive integers")
    if a.min_duration > a.max_duration or a.min_fps > a.max_fps:
        raise UsageError("minimum must not exceed maximum")
    if not all(math.isfinite(v) and 0 <= v <= 1 for v in (a.black_pixel_threshold, a.black_picture_ratio)):
        raise UsageError("black thresholds must be between 0 and 1")
    if not math.isfinite(a.silence_db) or a.silence_db > 0:
        raise UsageError("--silence-db must be finite and at most 0")


def issue(report, severity, code, message, **data):
    report["issues"].append({"severity": severity, "code": code, "message": message, **data})


def detect_segments(log, duration, black_min, silence_min):
    black = [{"start": float(s), "end": float(e), "duration": float(d)} for s,e,d in BLACK.findall(log)]
    silence = []
    start = None
    for line in log.splitlines():
        m = SILENCE_START.search(line)
        if m:
            start = float(m.group(1))
        m = SILENCE_END.search(line)
        if m:
            end, elapsed = map(float, m.groups())
            silence.append({"start": start if start is not None else end-elapsed,
                            "end": end, "duration": elapsed})
            start = None
    if start is not None and duration is not None and duration - start >= silence_min:
        silence.append({"start": start, "end": duration, "duration": duration-start})
    return ([x for x in black if x["duration"] + 1e-6 >= black_min],
            [x for x in silence if x["duration"] + 1e-6 >= silence_min])


def duration_of(stream, container):
    d = finite(stream.get("duration"))
    if d is not None and d > 0:
        return d
    d = finite(container.get("duration"))
    return d if d is not None and d > 0 else None


def dimensions(video):
    width, height = video.get("width"), video.get("height")
    if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
        return None, None, None, None, None
    rotation = video.get("tags", {}).get("rotate", 0)
    for side in video.get("side_data_list", []):
        if "rotation" in side:
            rotation = side["rotation"]
            break
    rotation = finite(rotation) or 0
    sar = ratio(video.get("sample_aspect_ratio")) or 1.0
    dar = width * sar / height
    w, h = (height, width) if round(rotation) % 180 == 90 else (width, height)
    if round(rotation) % 180 == 90:
        dar = 1.0 / dar
    return w, h, dar, sar, rotation


def inspect(path, a, ffmpeg, ffprobe):
    report = {"file": str(path), "metadata": {}, "black_segments": [], "silence_segments": [],
              "issues": [], "decode_checked": False}
    if not path.is_file():
        issue(report, "error", "FILE_NOT_FOUND", "File does not exist or is not a regular file.")
        return report
    try:
        p = run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], a.timeout)
        if p.returncode:
            issue(report, "error", "PROBE_FAILED", p.stderr.strip()[-1000:] or "ffprobe failed.")
            return report
        info = json.loads(p.stdout)
    except subprocess.TimeoutExpired:
        issue(report, "error", "PROBE_TIMEOUT", "ffprobe timed out.")
        return report
    except (OSError, ValueError) as e:
        issue(report, "error", "PROBE_FAILED", str(e))
        return report
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        issue(report, "error", "NO_VIDEO", "No playable video stream.")
        return report
    container = info.get("format", {})
    w,h,dar,sar,rotation = dimensions(video)
    duration = duration_of(video, container)
    average_fps = ratio(video.get("avg_frame_rate"))
    fps = average_fps or ratio(video.get("r_frame_rate"))
    report["metadata"] = {"width": w, "height": h, "coded_width": video.get("width"),
                          "coded_height": video.get("height"), "display_aspect": dar,
                          "sample_aspect_ratio": sar, "rotation": rotation,
                          "duration_seconds": duration, "avg_fps": fps,
                          "fps_source": "avg_frame_rate" if average_fps else "r_frame_rate" if fps else None,
                          "video_codec": video.get("codec_name"),
                          "audio_present": audio is not None,
                          "audio_codec": audio.get("codec_name") if audio else None,
                          "audio_streams": sum(s.get("codec_type") == "audio" for s in streams)}
    if w is None or h is None:
        issue(report, "error", "DIMENSIONS_UNKNOWN", "Cannot determine dimensions.")
    elif w < a.min_width or h < a.min_height:
        issue(report, "warning", "LOW_RESOLUTION", f"Display-oriented dimensions {w}x{h} below {a.min_width}x{a.min_height}.")
    if dar is not None and abs(dar / ratio(a.aspect) - 1) > a.aspect_tolerance:
        issue(report, "warning", "ASPECT_MISMATCH", f"Display ratio {dar:.4f} differs from {a.aspect}.")
    if sar is not None and abs(sar - 1) > 0.001:
        issue(report, "warning", "NON_SQUARE_PIXELS", "Video uses non-square pixels.")
    if duration is None:
        issue(report, "warning", "DURATION_UNKNOWN", "Duration missing from ffprobe metadata.")
    elif not a.min_duration <= duration <= a.max_duration:
        issue(report, "warning", "DURATION_OUT_OF_RANGE", f"Video duration {duration:.2f}s outside {a.min_duration}–{a.max_duration}s.")
    if fps is None:
        issue(report, "warning", "FPS_UNKNOWN", "Could not determine frame rate from metadata.")
    elif not a.min_fps <= fps <= a.max_fps:
        issue(report, "warning", "FPS_OUT_OF_RANGE", f"Reported frame rate {fps:.2f} outside {a.min_fps}–{a.max_fps}.")
    if not audio and not a.allow_no_audio:
        issue(report, "warning", "NO_AUDIO", "No audio stream.")
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-loglevel", "info",
           "-xerror", "-i", str(path), "-map", f"0:{video['index']}",
           "-vf", f"blackdetect=d={a.black_duration}:pix_th={a.black_pixel_threshold}:pic_th={a.black_picture_ratio}"]
    if audio:
        cmd += ["-map", f"0:{audio['index']}", "-af",
                f"silencedetect=n={a.silence_db}dB:d={a.silence_duration}"]
    cmd += ["-f", "null", "-"]
    try:
        result = run(cmd, a.timeout)
        if result.returncode:
            issue(report, "error", "DECODE_FAILED", result.stderr.strip()[-1000:] or "FFmpeg decoding failed.")
        else:
            report["decode_checked"] = True
        report["black_segments"], report["silence_segments"] = detect_segments(
            result.stderr, duration_of(audio, container) if audio else duration, a.black_duration, a.silence_duration)
        for seg in report["black_segments"]:
            issue(report, "warning", "BLACK_SEGMENT", f"Black frames {seg['start']:.2f}–{seg['end']:.2f}s.", **seg)
        for seg in report["silence_segments"]:
            issue(report, "warning", "SILENCE_SEGMENT", f"Quiet audio {seg['start']:.2f}–{seg['end']:.2f}s.", **seg)
    except subprocess.TimeoutExpired:
        issue(report, "error", "DECODE_TIMEOUT", "FFmpeg decoding timed out; result is incomplete.")
    except OSError as e:
        issue(report, "error", "DECODE_FAILED", str(e))
    return report


def print_text(reports):
    for r in reports:
        m = r["metadata"]
        print(f"\n{r['file']}")
        if m:
            print(f"  {m['width']}x{m['height']}  {m['duration_seconds']}s  {m['avg_fps']} fps  audio: {'yes' if m['audio_present'] else 'no'}")
        print(f"  Decode: {'OK (selected video/audio)' if r['decode_checked'] else 'not verified'}")
        for i in r["issues"]:
            print(f"  {i['severity'].upper()} [{i['code']}] {i['message']}")
        if not r["issues"]:
            print("  PASS: no configured technical issues found.")
    print("\nTechnical preflight only. Review faces, story, speech, music rights and visual continuity yourself.")


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        validate(a)
        ffmpeg = executable(a.ffmpeg, a.ffmpeg_dir, "ffmpeg")
        ffprobe = executable(a.ffprobe, a.ffmpeg_dir, "ffprobe")
        reports = [inspect(Path(p).expanduser().resolve(), a, ffmpeg, ffprobe) for p in a.files]
    except (UsageError, OSError) as exc:
        if a.json:
            print(json.dumps({"schema_version": 1, "tool_error": str(exc)}, ensure_ascii=True))
        else:
            print(f"Tool error: {exc}", file=sys.stderr)
        return 3
    levels = {i["severity"] for r in reports for i in r["issues"]}
    code = 2 if "error" in levels else 1 if "warning" in levels else 0
    if a.json:
        print(json.dumps({"schema_version": 1, "tool_version": __version__, "exit_code": code,
                          "reports": reports}, indent=2, ensure_ascii=True, allow_nan=False))
    else:
        print_text(reports)
    return code


def configure_console_encoding():
    """Always emit UTF-8 so Unicode paths survive redirected Windows output."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


if __name__ == "__main__":
    configure_console_encoding()
    sys.exit(main())
