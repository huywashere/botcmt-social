import base64
import os
import time
from io import BytesIO
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from PIL import Image

from core import comment_image


class CommentImageTests(unittest.TestCase):
    def test_upload_select_replace_and_clear(self):
        settings = {}
        buffer = BytesIO()
        Image.new("RGB", (40, 30), "blue").save(buffer, format="PNG")
        png = buffer.getvalue()
        data_url = "data:image/png;base64," + base64.b64encode(png).decode()
        with tempfile.TemporaryDirectory() as root, \
             patch.object(comment_image, "IMAGE_DIR", Path(root)), \
             patch.object(comment_image, "get_setting", side_effect=lambda key, default="": settings.get(key, default)), \
             patch.object(comment_image, "set_setting", side_effect=lambda key, value: settings.__setitem__(key, value)):
            result = comment_image.save_comment_image(data_url)
            self.assertTrue(result["enabled"])
            self.assertEqual(Path(comment_image.selected_comment_image()).read_bytes(), png)
            self.assertEqual(comment_image.comment_image_info()["preview"], data_url)
            self.assertEqual(comment_image.save_comment_image(data_url)["size"], len(png))
            active = comment_image.selected_comment_image()
            self.assertNotEqual(active, str(Path(root) / result["name"]))
            self.assertFalse((Path(root) / result["name"]).exists())
            comment_image.clear_comment_image()
            self.assertFalse(Path(active).exists())
            self.assertEqual(comment_image.selected_comment_image(), "")
            settings["comment_image_path"] = str(Path(root).parent / "outside.png")
            with self.assertRaises(ValueError):
                comment_image.selected_comment_image()
            comment_image.clear_comment_image()
            self.assertEqual(comment_image.selected_comment_image(), "")

    def test_rejects_wrong_type_and_oversize(self):
        with patch.object(comment_image, "set_setting") as save:
            for data in ("data:image/png;base64,AAAA", "data:text/plain;base64,AAAA", "invalid"):
                with self.assertRaises(ValueError):
                    comment_image.save_comment_image(data)
            save.assert_not_called()

    def test_prune_removes_only_old_bot_images(self):
        with tempfile.TemporaryDirectory() as root, patch.object(comment_image, "IMAGE_DIR", Path(root)):
            stale = Path(root) / ("comment-" + "a" * 32 + ".png")
            unrelated = Path(root) / "my-picture.png"
            stale.write_bytes(b"old")
            unrelated.write_bytes(b"keep")
            old = time.time() - 7200
            os.utime(stale, (old, old))
            comment_image.prune_comment_images()
            self.assertFalse(stale.exists())
            self.assertTrue(unrelated.exists())

    def test_attach_fails_if_composer_has_no_file_input(self):
        page = MagicMock()
        page.locator.return_value.first.count.return_value = 0
        page.locator.return_value.count.return_value = 0
        with tempfile.TemporaryDirectory() as root:
            image = Path(root) / "image.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n")
            self.assertIn("Không tìm thấy nút tải ảnh", comment_image.attach_comment_image(page, page, str(image), "threads"))


if __name__ == "__main__":
    unittest.main()
