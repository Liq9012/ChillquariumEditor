"""读取本地游戏的未加密资源。在用户目录原子发布一份可重建的缩略图缓存。"""
from __future__ import annotations

import io
import json
import mmap
import os
import re
import struct
import tempfile
import threading
import zipfile
from pathlib import Path

from PIL import Image

from local_names import translations
from species_data import BY_FILE_BASE

CANVAS, FIT = 150, 136
LANG = "Data/Copy of Chillquarium Localization - Text.zh.translation"
COLORS = ("normal", "painted", "golden", "rainbow")


def u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def read_pck_index(data) -> dict[str, tuple[int, int]]:
    if data[:4] != b"GDPC" or u32(data, 4) != 4 or u32(data, 20) & 1:
        raise ValueError("不支持的游戏资源包")
    file_base = struct.unpack_from("<Q", data, 24)[0]
    dir_offset = struct.unpack_from("<Q", data, 32)[0]
    pos = dir_offset
    count = u32(data, pos)
    pos += 4
    entries: dict[str, tuple[int, int]] = {}
    if count > 200000:
        raise ValueError("资源目录异常")
    for _ in range(count):
        n = u32(data, pos)
        pos += 4
        if n > 4096:
            raise ValueError("路径过长")
        raw = data[pos:pos + n]
        pos += n + (-n) % 4
        off, size = struct.unpack_from("<QQ", data, pos)
        pos += 16 + 16 + 4
        path = raw.rstrip(b"\x00").decode("utf-8", "replace")
        entries[path] = (file_base + off, size)
    return entries


def read_entry(data: bytes, entries: dict[str, tuple[int, int]], path: str) -> bytes:
    off, size = entries[path]
    if size > 16000000 or off + size > len(data):
        raise ValueError("资源长度异常")
    return data[off:off + size]


def load_ctex_webp(blob: bytes) -> Image.Image:
    for marker in (b"RIFF", b"\x89PNG\r\n\x1a\n"):
        idx = blob.find(marker)
        if idx >= 0:
            payload = blob[idx:]
            with Image.open(io.BytesIO(payload), formats=("WEBP", "PNG")) as img:
                if max(img.size) > 2048:
                    raise ValueError("贴图过大")
                return img.convert("RGBA")
    raise ValueError("ctex 内未找到 WebP/PNG 数据")


def norm_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def alpha_bbox(img: Image.Image) -> tuple[int, int, int, int]:
    bbox = img.getchannel("A").getbbox()
    return bbox or (0, 0, img.width, img.height)


def normalize_species(images: dict[str, Image.Image]) -> dict[str, Image.Image]:
    """同一物种的所有变体共用裁切框，保持相对大小与位置。"""
    boxes = [alpha_bbox(img) for img in images.values()]
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    side = max(x1 - x0, y1 - y0, 1)
    side = int(side * 1.10)
    cx = (x0 + x1) / 2
    cy = (y0 + y1) / 2
    left = int(round(cx - side / 2))
    top = int(round(cy - side / 2))
    out: dict[str, Image.Image] = {}
    for key, img in images.items():
        crop = img.crop((left, top, left + side, top + side)).resize(
            (FIT, FIT), Image.Resampling.LANCZOS
        )
        canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
        canvas.paste(crop, ((CANVAS - FIT) // 2, (CANVAS - FIT) // 2), crop)
        out[key] = canvas
    return out


def rainbowize(img: Image.Image) -> Image.Image:
    """用普通贴图的明度做底，叠一层斜向虹彩，模拟游戏内彩虹着色。"""
    import colorsys
    px = img.load()
    out = Image.new("RGBA", img.size)
    dst = out.load()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b, a = px[x, y]
            if a == 0:
                dst[x, y] = (0, 0, 0, 0)
                continue
            lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
            hue = ((x / max(1, img.width - 1)) * 0.88 + (y / max(1, img.height - 1)) * 0.30) % 1.0
            cr, cg, cb = colorsys.hsv_to_rgb(hue, 0.78, 1.0)
            factor = 0.42 + 0.68 * lum
            dst[x, y] = (
                min(255, int((cr * 0.82 + r / 255 * 0.18) * factor * 255)),
                min(255, int((cg * 0.82 + g / 255 * 0.18) * factor * 255)),
                min(255, int((cb * 0.82 + b / 255 * 0.18) * factor * 255)),
                a,
            )
    return out


def _render(data, index, output, stamp):
    folders = {}
    for path in index:
        match = re.fullmatch(r"Sprites/Fish/([^/]+)/Adult\.png\.import", path)
        if match:
            folders[norm_name(match[1])] = match[1]
    images = {}
    for number, base in enumerate(BY_FILE_BASE):
        folder = folders.get(norm_name(base))
        if not folder:
            continue
        variants = {}
        for key, sub in zip(COLORS, ("", "Rare/", "Gold/")):
            path = f"Sprites/Fish/{folder}/{sub}Adult.png.import"
            if path not in index:
                continue
            meta = read_entry(data, index, path).decode("utf-8", "replace")
            match = re.search(r'path="res://([^"]+)"', meta)
            if match and match[1] in index:
                variants[key] = load_ctex_webp(read_entry(data, index, match[1]))
        if "normal" not in variants:
            continue
        variants = normalize_species(variants)
        variants["rainbow"] = rainbowize(variants["normal"])
        files = {}
        for key, image in variants.items():
            name = f"{number}_{key}.webp"
            buf = io.BytesIO()
            image.save(buf, "WEBP", quality=82, method=3)
            output.writestr(name, buf.getvalue())
            files[key] = name
        images[base] = {"files": files}
    if not images:
        raise ValueError("未识别到游戏鱼图")
    result = {"images": images, "stamp": stamp}
    output.writestr("manifest.json", json.dumps(result))
    return result


class FishArt:
    def __init__(self, cache: Path):
        self.cache = cache
        self.lock = threading.RLock()
        self.stamp = None
        self.names = {}
        self.manifest = {"images": {}}
        self.status = "未找到游戏，使用占位图"

    def start(self, game, force=False):
        with self.lock:
            pck = game.with_suffix(".pck") if game else None
            if not pck or not pck.is_file() or pck.is_symlink():
                self.status = "未找到游戏资源包"
                self.stamp, self.names, self.manifest = None, {}, {"images": {}}
                return
            st = pck.stat()
            stamp = f"v1-{st.st_size}-{st.st_mtime_ns}"
            if self.stamp == stamp and (not force or self.status == "正在生成鱼图…"):
                return
            self.stamp, self.names, self.manifest = stamp, {}, {"images": {}}
            try:
                with pck.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    index = read_pck_index(data)
                    try:
                        self.names = translations(read_entry(data, index, LANG), BY_FILE_BASE)
                    except Exception:
                        self.names = {}  # 翻译不兼容时仍可尝试生成缩略图。
                if not force and self._cached(stamp):
                    return
            except Exception:
                self.status = "资源包无法读取，使用占位图"
                return
            self.status = "正在生成鱼图…"
            threading.Thread(target=self._generate, args=(pck, stamp), daemon=True).start()

    def _cached(self, stamp):
        try:
            with zipfile.ZipFile(self.cache) as z:
                result = json.loads(z.read("manifest.json"))
                if result["stamp"] != stamp or z.testzip() is not None:
                    return False
                if not result["images"] or not all(
                    name in z.NameToInfo for item in result["images"].values()
                    for name in item["files"].values()
                ):
                    return False
            self._ready(result)
            return True
        except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile):
            return False

    def _ready(self, result):
        self.manifest = result
        self.status = f"本地鱼图 · {len(result['images'])} 种"

    def _generate(self, pck, stamp):
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.cache.parent) as tmp:
                stage = Path(tmp) / "fish.zip"
                with pck.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    with zipfile.ZipFile(stage, "w") as z:
                        result = _render(data, read_pck_index(data), z, stamp)
                with self.lock:
                    if stamp == self.stamp:
                        os.replace(stage, self.cache)
                        self._ready(result)
        except Exception:
            with self.lock:
                if stamp == self.stamp:
                    self.status = "生成失败，请检查游戏版本和缓存目录"

    def info(self):
        with self.lock:
            return {**self.manifest, "status": self.status,
                    "loading": self.status == "正在生成鱼图…"}

    def image(self, name):
        if not re.fullmatch(r"\d{1,4}_(normal|painted|golden|rainbow)\.webp", name):
            return None
        with self.lock:
            if not self.manifest["images"]:
                return None
            try:
                with zipfile.ZipFile(self.cache) as z:
                    if z.getinfo(name).file_size <= 1024 * 1024:
                        return z.read(name)
            except (OSError, KeyError, zipfile.BadZipFile):
                pass
            return None
