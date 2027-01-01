import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import clippreflight as cp

CLI = Path(__file__).resolve().parents[1] / "clippreflight.py"


def call(*args, json_output=True, env=None):
    return subprocess.run([sys.executable, str(CLI), *(["--json"] if json_output else []), *map(str,args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env)


def codes(result):
    return {i["code"] for r in json.loads(result.stdout)["reports"] for i in r["issues"]}


class UnitTests(unittest.TestCase):
    def test_aspect_and_rate(self):
        self.assertAlmostEqual(cp.ratio("9:16"), 9/16)
        self.assertAlmostEqual(cp.ratio("30000/1001"), 29.97002997)
        self.assertIsNone(cp.ratio("0/0"))
        self.assertIsNone(cp.ratio("NaN"))

    def test_rotation_and_aspect(self):
        self.assertEqual(cp.dimensions({"width":1280,"height":720,
                                       "sample_aspect_ratio":"1:1",
                                       "side_data_list":[{"rotation":-90}]}),
                         (720,1280,9/16,1.0,-90))

    def test_parse_segments(self):
        log = "black_start:0 black_end:1 black_duration:1\nsilence_start: 0.2\nsilence_end: 1.2 | silence_duration: 1\nsilence_start: 2"
        black, silent = cp.detect_segments(log, 3, 0.35, 0.8)
        self.assertEqual(len(black), 1)
        self.assertEqual(len(silent), 2)
        self.assertEqual(silent[-1]["duration"], 1)

    def test_cli_invalid(self):
        self.assertEqual(call("--min-fps", "70", "video.mp4").returncode, 3)
        self.assertEqual(call("--black-picture-ratio", "2", "video.mp4").returncode, 3)
        self.assertEqual(call("--aspect", "0:0", "video.mp4").returncode, 3)

    def test_missing_tool(self):
        result = call("--ffmpeg", "not-a-real-ffmpeg-66e4", "x.mp4")
        self.assertEqual(result.returncode, 3)
        self.assertIn("tool_error", json.loads(result.stdout))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="clip check ")
        cls.root = Path(cls.temp.name)
        cls.ok = cls.root / "Synthetic тест clip with spaces.mp4"
        cls.silent = cls.root / "black silent.mp4"
        cls.no_audio = cls.root / "No audio.mp4"
        cls.bad = cls.root / "bad.mp4"
        cls.landscape = cls.root / "Landscape.mp4"
        cls.audio_only = cls.root / "audio only.wav"
        cls.corrupt = cls.root / "corrupt packet.mp4"
        def make(dest, *inputs):
            subprocess.run(["ffmpeg","-v","error","-nostdin","-y",*inputs,
                            "-t","2","-c:v","mpeg4","-q:v","5","-c:a","aac",str(dest)],
                           check=True,timeout=60)
        make(cls.ok, "-f","lavfi","-i","color=c=white:s=720x1280:r=24",
             "-f","lavfi","-i","sine=frequency=1000:sample_rate=48000")
        make(cls.silent, "-f","lavfi","-i","color=c=black:s=720x1280:r=24",
             "-f","lavfi","-i","anullsrc=r=48000:cl=mono")
        make(cls.no_audio,"-f","lavfi","-i","color=c=white:s=720x1280:r=24")
        make(cls.landscape,"-f","lavfi","-i","color=c=white:s=1280x720:r=15")
        subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","anullsrc=r=16000:cl=mono","-t","2", str(cls.audio_only)],check=True)
        cls.bad.write_bytes(b"not media")
        # Keep the container and stream table intact, but destroy one encoded
        # video packet. The probe must still identify the media.
        packets = subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0",
                                            "-show_packets","-show_entries","packet=pos,size",
                                            "-of","json",str(cls.ok)])
        packet = json.loads(packets)["packets"][0]
        offset, size = int(packet["pos"]), int(packet["size"])
        content = bytearray(cls.ok.read_bytes())
        content[offset:offset+size] = b"\x00" * size
        cls.corrupt.write_bytes(content)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_pass(self):
        r = call(self.ok)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)["reports"][0]
        self.assertTrue(data["decode_checked"])
        self.assertTrue(data["metadata"]["audio_present"])
        self.assertEqual(data["metadata"]["width"], 720)

    def test_explicit_tools(self):
        r = call("--ffmpeg", shutil.which("ffmpeg"), "--ffprobe", shutil.which("ffprobe"), self.ok)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_black_and_silence(self):
        r = call(self.silent)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BLACK_SEGMENT", codes(r))
        self.assertIn("SILENCE_SEGMENT", codes(r))

    def test_no_audio(self):
        r = call(self.no_audio)
        self.assertEqual(r.returncode, 1)
        self.assertIn("NO_AUDIO", codes(r))
        self.assertEqual(call("--allow-no-audio", self.no_audio).returncode, 0)

    def test_layout_and_fps(self):
        r = call(self.landscape)
        self.assertEqual(r.returncode, 1)
        self.assertTrue({"ASPECT_MISMATCH","LOW_RESOLUTION","FPS_OUT_OF_RANGE"}.issubset(codes(r)))
        self.assertEqual(call("--aspect","16:9","--min-width","1280","--min-height","720",
                              "--min-fps","15","--allow-no-audio",self.landscape).returncode,0)

    def test_failure_and_batch(self):
        r = call(self.ok, self.bad, self.root/"missing.mp4")
        self.assertEqual(r.returncode, 2)
        self.assertTrue({"PROBE_FAILED","FILE_NOT_FOUND"}.issubset(codes(r)))
        self.assertEqual(len(json.loads(r.stdout)["reports"]),3)

    def test_decode_corruption(self):
        r = call(self.corrupt)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("DECODE_FAILED", codes(r))
        self.assertFalse(json.loads(r.stdout)["reports"][0]["decode_checked"])

    def test_audio_only(self):
        r = call(self.audio_only)
        self.assertEqual(r.returncode, 2)
        self.assertIn("NO_VIDEO", codes(r))

    def test_text_entrypoint(self):
        r = call(self.ok, json_output=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PASS",r.stdout)
        self.assertIn("Technical preflight only",r.stdout)

    def test_text_unicode_legacy_windows_encoding(self):
        # Reproduces the original Windows failure even on Linux.
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        r = call(self.ok, json_output=False, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Synthetic тест clip with spaces.mp4", r.stdout)
        self.assertIn("PASS", r.stdout)

    def test_custom_duration(self):
        result = call("--max-duration","1.5", self.ok)
        self.assertEqual(result.returncode,1)
        self.assertIn("DURATION_OUT_OF_RANGE",codes(result))


if __name__ == "__main__":
    unittest.main()
