from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from publishing.video_transform import VIDEO_FORMATS, extract_video_thumbnail, transform_video


class PublishingVideoTransformTests(unittest.TestCase):
    def test_preset_dimensions_and_order_match_video_studio(self):
        presets = list(VIDEO_FORMATS.values())
        self.assertEqual(len(presets), 10)
        self.assertEqual((presets[0]["width"], presets[0]["height"]), (1080, 1920))
        self.assertIn((1080, 1350), [(p["width"], p["height"]) for p in presets])
        self.assertIn((1080, 1080), [(p["width"], p["height"]) for p in presets])
        self.assertIn((1920, 1080), [(p["width"], p["height"]) for p in presets])

    def test_extract_video_thumbnail_creates_small_jpeg_poster(self):
        try:
            import imageio_ffmpeg
        except ImportError:
            self.skipTest("imageio-ffmpeg is not installed")
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source, poster = root / "source.mp4", root / "poster.jpg"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i",
                 "testsrc2=size=320x180:rate=12:duration=1",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)],
                check=True, capture_output=True, text=True,
            )
            extract_video_thumbnail(source, poster)
            self.assertTrue(poster.is_file())
            self.assertGreater(poster.stat().st_size, 0)
            from PIL import Image
            with Image.open(poster) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertLessEqual(max(image.size), 640)
            self.assertLess(poster.stat().st_size, source.stat().st_size)

    def test_transform_creates_mp4_with_exact_dimensions(self):
        try:
            import imageio_ffmpeg
        except ImportError:
            self.skipTest("imageio-ffmpeg is not installed")
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source, output = root / "source.mp4", root / "output.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i",
                 "testsrc2=size=320x180:rate=12:duration=1",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)],
                check=True, capture_output=True, text=True,
            )
            transform_video(source, output, {"width": 360, "height": 640, "slug": "test"})
            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 0)
            probe = subprocess.run(
                [ffmpeg, "-i", str(output), "-f", "null", "-"],
                capture_output=True, text=True,
            )
            self.assertIn("360x640", probe.stderr)


if __name__ == "__main__":
    unittest.main()
