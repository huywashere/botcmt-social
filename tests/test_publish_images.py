import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import publish_images


class PublishImageCleanupTests(unittest.TestCase):
    def test_removes_only_generated_capture_files(self):
        with tempfile.TemporaryDirectory() as root, patch.object(publish_images, "PROJECT_ROOT", Path(root)):
            folder = Path(root) / "social_post_images"
            folder.mkdir()
            pc = folder / "hot-film-abc123-pc.webp"
            mobile = folder / "hot-film-abc123-mobile.webp"
            other = folder / "my-photo.webp"
            outside = Path(root) / "outside.webp"
            for file in (pc, mobile, other, outside):
                file.write_bytes(b"image")
            errors = publish_images.remove_generated_images(
                (str(pc), str(mobile), str(other), str(outside)),
                "social_post_images", r"hot-[a-z0-9-]+-(?:pc|mobile)\.webp",
            )
            self.assertEqual(errors, [])
            self.assertFalse(pc.exists())
            self.assertFalse(mobile.exists())
            self.assertTrue(other.exists())
            self.assertTrue(outside.exists())


if __name__ == "__main__":
    unittest.main()
