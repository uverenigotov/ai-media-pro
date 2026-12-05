import io
import unittest

from PIL import Image, ImageChops

from branding import apply_brand_watermark, load_brand_logo, overlay_brand_logo


class BrandWatermarkTests(unittest.TestCase):
    def test_video_overlay_is_confined_to_bottom_right(self):
        frame = Image.new("RGB", (800, 450), (255, 255, 255))
        result = overlay_brand_logo(frame, load_brand_logo())

        self.assertEqual(result.size, frame.size)
        top_left = ImageChops.difference(
            frame.crop((0, 0, 120, 80)),
            result.crop((0, 0, 120, 80)),
        )
        bottom_right = ImageChops.difference(
            frame.crop((560, 300, 800, 450)),
            result.crop((560, 300, 800, 450)),
        )
        self.assertIsNone(top_left.getbbox())
        self.assertIsNotNone(bottom_right.getbbox())

    def test_image_watermark_preserves_dimensions(self):
        source = io.BytesIO()
        Image.new("RGB", (800, 450), (255, 255, 255)).save(source, format="JPEG")
        result_bytes = apply_brand_watermark(source.getvalue())

        with Image.open(io.BytesIO(result_bytes)) as result:
            self.assertEqual(result.size, (800, 450))
            self.assertEqual(result.format, "JPEG")


if __name__ == "__main__":
    unittest.main()
