"""用原创图标作为模拟纹理，测试首次加载，不需要安装游戏。"""
import json
import struct
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fish_art import FishArt


def sample_pck(pck):
    icon = Path(__file__).resolve().parents[1] / "web/static/img/clownfish.png"
    texture = "mock.ctex"
    entries = {texture: b"header" + icon.read_bytes()}
    for sub in ("", "Rare/", "Gold/"):
        entries[f"Sprites/Fish/Betta/{sub}Adult.png.import"] = b'path="res://mock.ctex"'
    data = bytearray(64)
    directory = bytearray(struct.pack("<I", len(entries)))
    for name, blob in entries.items():
        raw = name.encode()
        directory += struct.pack("<I", len(raw)) + raw + bytes(-len(raw) % 4)
        directory += struct.pack("<QQ", len(data), len(blob)) + bytes(20)
        data += blob
    struct.pack_into("<4sI", data, 0, b"GDPC", 4)
    struct.pack_into("<Q", data, 32, len(data))
    pck.write_bytes(data + directory)


class FishArtTests(unittest.TestCase):
    def load(self, cache, game):
        art = FishArt(cache)
        art.start(game)
        for _ in range(200):
            if not art.info()["loading"]:
                break
            time.sleep(.03)
        self.assertIn("Betta", art.info()["images"])
        return art

    def test_first_run_cache_and_corrupt_rebuild(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            game = base / "Chillquarium.exe"
            pck = game.with_suffix(".pck")
            sample_pck(pck)
            original = pck.read_bytes()
            cache = base / "fish.zip"
            art = self.load(cache, game)
            files = art.info()["images"]["Betta"]["files"]
            self.assertEqual(len(files), 4)
            for name in files.values():
                self.assertEqual(art.image(name)[8:12], b"WEBP")
            with patch.object(FishArt, "_generate") as mock:
                self.load(cache, game)
                mock.assert_not_called()
            cache.write_bytes(b"broken")
            self.load(cache, game)
            with zipfile.ZipFile(cache) as z:
                first = json.loads(z.read("manifest.json"))["stamp"]
            pck.write_bytes(original + b"\x00")
            rebuilt = self.load(cache, game)
            self.assertNotEqual(rebuilt.info()["stamp"], first)
            self.assertEqual(pck.read_bytes(), original + b"\x00")
            self.assertFalse(rebuilt.image("../manifest.json"))
