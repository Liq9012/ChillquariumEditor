"""V7 文件集合的版本、备份和事务写入。只管理编辑器会改动的文件。"""
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

TANK_RE = re.compile(r"^tank_(\d+)_objects\.save$")
MANAGED = re.compile(r"\d{8}_\d{6}_\d{6}_[a-f0-9]{12}")
LEGACY = re.compile(r"\d{8}_\d{6}(?:_\d+)?")
MARKER = ".chillquarium-editor.json"


class SaveError(Exception):
    pass


class SaveConflictError(SaveError):
    pass


def is_doc(name):
    return name == "globals.save" or bool(TANK_RE.fullmatch(name))


def linked(path):
    return path.is_symlink() or path.is_junction()


def snapshot(folder):
    result = {}
    for p in folder.iterdir():
        if is_doc(p.name):
            if linked(p) or not p.is_file():
                raise SaveError(f"拒绝操作链接或异常文件 {p.name}")
            result[p.name] = p.read_bytes()
    return result


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def folder_id(folder):
    return checksum(os.path.normcase(str(folder.resolve())).encode("utf8"))[:24]


def fingerprints(files):
    return {name: checksum(data) for name, data in files.items()}


def version(folder, files):
    value = json.dumps([folder_id(folder), fingerprints(files)], sort_keys=True)
    return checksum(value.encode())


def check_current(folder, previous):
    if snapshot(folder) != previous:
        raise SaveConflictError("存档已变化，请重新读取后再操作。")


@contextmanager
def writer(folder):
    """阻止同机多个编辑器实例同时提交，进程退出时操作系统释放锁。"""
    root = Path(os.getenv("LOCALAPPDATA") or tempfile.gettempdir()) / "ChillquariumEditor"
    root.mkdir(parents=True, exist_ok=True)
    with (root / (folder_id(folder) + ".lock")).open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SaveConflictError("另一实例正在写入，请稍后重新读取。") from exc
        yield


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def commit(folder, before, after, verify):
    """仅回滚本次已替换的文件。校验通过前保留旧内容和独立备份。"""
    check_current(folder, before)
    changed = []
    try:
        for name in sorted(after) + sorted(before.keys() - after.keys()):
            if before.get(name) == after.get(name):
                continue
            p = folder / name
            if linked(p) or (p.read_bytes() if p.exists() else None) != before.get(name):
                raise SaveConflictError("写入期间存档已变化。")
            if name in after:
                atomic(p, after[name])
            else:
                p.unlink()
            changed.append(name)
        check_current(folder, after)
        verify()
    except Exception as exc:
        failures = []
        for name in reversed(changed):
            p = folder / name
            try:
                if linked(p) or (p.read_bytes() if p.exists() else None) != after.get(name):
                    raise SaveConflictError("外部修改")
                if name in before:
                    atomic(p, before[name])
                else:
                    p.unlink()
            except Exception:
                failures.append(name)
        if failures:
            raise SaveError("回滚未完成，请从备份恢复：" + ", ".join(failures)) from exc
        raise


class Backups:
    """新备份按存档路径隔离，旧版时间戳目录只读。"""
    def __init__(self, root, folder):
        self.root = Path(root)
        self.folder = Path(folder)
        self.owner = folder_id(self.folder)
        self.home = self.root / "editor-v2" / self.owner

    def _check(self):
        if any(linked(p) for p in (self.root, self.home.parent, self.home)):
            raise SaveError("备份目录不能是链接。")

    def create(self, files):
        self._check()
        self.home.mkdir(parents=True, exist_ok=True)
        name = datetime.now().strftime("%Y%m%d_%H%M%S_%f_") + uuid4().hex[:12]
        dest = self.home / name
        with tempfile.TemporaryDirectory(dir=self.home) as temp:
            stage = Path(temp) / name
            stage.mkdir()
            for filename, data in files.items():
                if not is_doc(filename):
                    raise SaveError("无效的存档文件名")
                (stage / filename).write_bytes(data)
            meta = {"format": 2, "owner": self.owner, "name": name, "files": fingerprints(files)}
            (stage / MARKER).write_text(json.dumps(meta), encoding="utf8")
            if self._verified(stage) != files:
                raise SaveError("备份写入校验失败。")
            stage.rename(dest)
        return dest

    def _metadata(self, path):
        if not MANAGED.fullmatch(path.name) or linked(path) or not path.is_dir():
            raise SaveError("不是本工具创建的备份。")
        marker = path / MARKER
        if linked(marker) or not marker.is_file():
            raise SaveError("缺少备份清单。")
        meta = json.loads(marker.read_text(encoding="utf8"))
        if not isinstance(meta, dict) or (meta.get("format"), meta.get("owner"), meta.get("name")) != (2, self.owner, path.name):
            raise SaveError("备份归属不符。")
        files = meta.get("files")
        if not isinstance(files, dict) or not all(is_doc(name) for name in files):
            raise SaveError("备份清单异常。")
        if {p.name for p in path.iterdir()} != set(files) | {MARKER}:
            raise SaveError("备份文件集合不完整或包含其他文件。")
        return files

    def _verified(self, path):
        expected = self._metadata(path)
        files = snapshot(path)
        if expected != fingerprints(files):
            raise SaveError("备份内容与校验清单不符。")
        return files

    def resolve(self, name):
        self._check()
        if MANAGED.fullmatch(name):
            return self.home / name
        if LEGACY.fullmatch(name):
            return self.root / name
        raise SaveError("备份名称不合法。")

    def read(self, name, current):
        path = self.resolve(name)
        if path.parent == self.home:
            return self._verified(path)
        if linked(path) or not path.is_dir():
            raise SaveError("无法读取旧备份。")
        files = snapshot(path)
        if files.keys() != current.keys():
            raise SaveError("旧备份没有校验清单，仅支持文件集合相同的存档。")
        return files

    def list(self):
        self._check()
        rows = []
        for parent, pattern in ((self.home, MANAGED), (self.root, LEGACY)):
            if not parent.is_dir():
                continue
            for p in parent.iterdir():
                if not pattern.fullmatch(p.name) or linked(p) or not p.is_dir():
                    continue
                try:
                    old = parent == self.root
                    files = [f for f in p.iterdir() if is_doc(f.name) and not linked(f) and f.is_file()]
                    if old:
                        if not any(f.name == "globals.save" for f in files) or len(files) < 2:
                            continue
                    else:
                        self._metadata(p)
                    rows.append(dict(path=p, name=p.name, legacy=old, files=len(files),
                                     size=sum(f.stat().st_size for f in files),
                                     time=datetime.strptime(p.name[:15], "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M:%S")))
                except (OSError, SaveError, ValueError):
                    continue
        return sorted(rows, key=lambda row: row["name"], reverse=True)

    def delete(self, name):
        path = self.resolve(name)
        if path.parent != self.home:
            raise SaveError("旧备份只读，请在资源管理器中管理。")
        files = self._verified(path)
        for filename in [*files, MARKER]:
            (path / filename).unlink()
        path.rmdir()

    def rotate(self, keep=50, protect=()):
        try:
            managed = [r for r in self.list() if not r["legacy"]]
            excess = len(managed) - max(1, keep)
            for row in reversed(managed):
                if excess <= 0:
                    break
                if row["name"] not in protect:
                    self.delete(row["name"])
                    excess -= 1
        except (OSError, ValueError, SaveError):
            # 清理异常的目录留给用户，不能把已经提交的存档报告为保存失败。
            return
