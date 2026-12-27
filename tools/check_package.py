"""对发布 EXE 做离线归档检查，无需运行程序或安装游戏。"""
from hashlib import sha256
from pathlib import Path
import sys

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]
STATIC = {
    "web/static/app.js", "web/static/index.html", "web/static/style.css",
    "web/static/img/greatwave.webp", "web/static/img/clownfish.png",
}


def verify(path):
    exe = CArchiveReader(str(path))
    entries = {name.replace("\\", "/"): name for name in exe.toc}
    for name in entries:
        lower = name.lower()
        if lower.endswith((".save", ".pck", ".vdf", ".ctex", ".bin", "config.json",
                           "variants.json", "fish.zip")) or "/thumbs/" in lower:
            raise ValueError(f"Unexpected data: {name}")
        if lower.endswith((".webp", ".png", ".jpg", ".jpeg")) and name not in STATIC:
            raise ValueError(f"Unexpected image: {name}")
    if {name for name in entries if name.startswith("web/static/")} != STATIC:
        raise ValueError("Unexpected static files")
    for name in STATIC:
        if exe.extract(entries[name]) != (ROOT / name).read_bytes():
            raise ValueError(f"Static file does not match source: {name}")
    modules = exe.open_embedded_archive("PYZ.pyz").toc
    for name in ("web.server", "species_data", "fish_art", "storage", "local_names", "save_model"):
        if name not in modules:
            raise ValueError(f"Missing module: {name}")
    print(sha256(path.read_bytes()).hexdigest(), path.name)


if __name__ == "__main__":
    verify(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "release/Chillquarium存档修改器.exe")
