# -*- coding: utf-8 -*-
"""Chillquarium V7 存档模型：解析、编辑、校验、备份与原子写入。

设计要点：
- 每个文件按行保存原始文本，只有被修改的行才会重新序列化；
- 未识别的字段/行原样保留，避免破坏游戏新增内容；
- 保存前备份所有可编辑的 V7 文件，写入使用临时文件 + os.replace，失败自动回滚；
- 写后回读并逐行解析校验；
- 检测 Chillquarium.exe 是否运行，运行中拒绝写入。
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import math
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import storage
from storage import SaveError, SaveConflictError, TANK_RE

MAX_MONEY = 921639280084223898  # 以元计，仅作为“拉满”预填值
MONEY_VALIDATE_MAX = 10 ** 30  # 存档里已存在的数值可能超过建议上限，保存时只做宽松校验

STATS_META_KEYS = {"filename", "fish_alt_colors", "food_level", "parent", "path"}
GLOBALS_INDEX = 0
STATS_INDEX = 1
MISC_INDEX = 2

HEX_RE = re.compile(r"^[0-9a-fA-F]{8}$")


class ValidationError(SaveError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


def default_save_dir() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if appdata:
        p = Path(appdata) / "Godot" / "app_userdata" / "Chillquarium" / "V7"
        if p.is_dir():
            return p
    home = Path.home()
    p = home / "AppData" / "Roaming" / "Godot" / "app_userdata" / "Chillquarium" / "V7"
    return p if p.is_dir() else None


def is_game_running() -> bool | None:
    """检测失败保留未知状态，避免把权限或编码问题误判为已退出。"""
    if os.name != "nt":
        return None
    try:
        tasklist = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
        proc = subprocess.run(
            [str(tasklist), "/FI", "IMAGENAME eq Chillquarium.exe", "/FO", "CSV", "/NH"],
            capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode or not proc.stdout.strip() or proc.stderr.strip():
            return None
        return b'"chillquarium.exe"' in proc.stdout.lower()
    except (OSError, KeyError, subprocess.SubprocessError):
        return None


def require_closed():
    running = is_game_running()
    if running is None:
        raise SaveError("无法确认游戏状态，请检查系统权限并重新读取。")
    if running:
        raise SaveError("请完全退出 Chillquarium.exe 后再操作。")


def _finite(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _reject_constant(token):
    raise SaveError("非标准 JSON 数值：" + token)


def _parse_float(token):
    value = float(token)
    if not math.isfinite(value):
        raise SaveError("数值超出范围")
    return value


class FileDoc:
    """一个 NDJSON 文件，保持行级原文。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.raw_lines: list[str] = []
        self.objs: list[dict] = []
        self.dirty: set[int] = set()
        self.structural = False
        self.newline = "\n"
        self.bom = False
        self.trailing_newline = True
        self.reload()

    def reload(self) -> None:
        self.original = data = self.path.read_bytes()
        self.bom = data.startswith(b"\xef\xbb\xbf")
        text = data.decode("utf-8-sig")
        self.newline = "\r\n" if "\r\n" in text else "\n"
        if self.newline == "\r\n":
            text = text.replace("\r\n", "\n")
        self.trailing_newline = text.endswith("\n")
        body = text[:-1] if self.trailing_newline else text
        self.raw_lines = body.split("\n") if body != "" else []
        if body == "" and text != "":
            self.raw_lines = [""]
        self.objs = []
        for i, line in enumerate(self.raw_lines):
            if line.strip() == "":
                raise SaveError("%s 第 %d 行为空，无法解析" % (self.path.name, i + 1))
            try:
                obj = json.loads(line, parse_constant=_reject_constant, parse_float=_parse_float)
            except json.JSONDecodeError as exc:
                raise SaveError("%s 第 %d 行不是合法 JSON：%s" % (self.path.name, i + 1, exc))
            if not isinstance(obj, dict):
                raise SaveError("%s 第 %d 行不是 JSON 对象" % (self.path.name, i + 1))
            self.objs.append(obj)
        self.dirty.clear()
        self.structural = False

    def set_obj(self, index: int, obj: dict) -> None:
        if index < 0 or index >= len(self.objs):
            raise SaveError("行号越界：%d" % index)
        if self.objs[index] != obj:
            self.objs[index] = obj
            self.dirty.add(index)

    def insert_obj(self, index: int, obj: dict) -> None:
        self.structural = True
        self.objs.insert(index, obj)
        self.raw_lines.insert(index, "")
        # 后续行号偏移后，原 dirty 行号需要顺延
        self.dirty = {i + 1 if i >= index else i for i in self.dirty}
        self.dirty.add(index)

    def delete_obj(self, index: int) -> None:
        self.structural = True
        del self.objs[index]
        del self.raw_lines[index]
        self.dirty = {i - 1 if i > index else i for i in self.dirty if i != index}

    def _render_lines(self) -> list[str]:
        out = []
        for i, obj in enumerate(self.objs):
            if i in self.dirty or i >= len(self.raw_lines):
                out.append(json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                      separators=(",", ":")))
            else:
                out.append(self.raw_lines[i])
        return out

    def render_bytes(self) -> bytes:
        text = self.newline.join(self._render_lines())
        if self.trailing_newline:
            text += self.newline
        data = text.encode("utf-8")
        if self.bom:
            data = b"\xef\xbb\xbf" + data
        return data

@dataclass
class FishRef:
    doc: FileDoc
    index: int
    tank: int

    @property
    def obj(self) -> dict:
        return self.doc.objs[self.index]

    def update(self, **changes: Any) -> None:
        obj = copy.deepcopy(self.obj)
        obj.update(changes)
        self.doc.set_obj(self.index, obj)


class SaveFile:
    def __init__(self, save_dir: str | Path, backup_root: str | Path | None = None,
                 check_game: bool = True):
        self.dir = Path(save_dir)
        self.backup_root = Path(backup_root) if backup_root else Path(__file__).resolve().parent / "backups"
        self.check_game = check_game
        self.globals_doc: FileDoc | None = None
        self.tank_docs: dict[int, FileDoc] = {}
        self.backups = storage.Backups(self.backup_root, self.dir)
        self.reload()

    # ---------- 加载 ----------
    def reload(self) -> None:
        observed = storage.snapshot(self.dir)
        gpath = self.dir / "globals.save"
        if not gpath.is_file():
            raise SaveError("找不到 globals.save：%s" % gpath)
        self.globals_doc = FileDoc(gpath)
        if len(self.globals_doc.objs) < 3:
            raise SaveError("globals.save 行数异常：%d" % len(self.globals_doc.objs))
        g0 = self.globals_doc.objs[GLOBALS_INDEX]
        if not str(g0.get("filename", "")).endswith("Globals.tscn"):
            raise SaveError("globals.save 第 1 行不是 Globals 数据")
        if not isinstance(g0.get("tank_nicknames", {}), dict):
            raise SaveError("鱼缸昵称格式异常")
        if not isinstance(self.misc.get("unlocked_cosmetics", []), list):
            raise SaveError("装饰品列表格式异常")
        self.tank_docs = {}
        for p in self.dir.iterdir():
            m = TANK_RE.match(p.name)
            if m and p.is_file():
                n = int(m.group(1))
                if n in self.tank_docs:
                    raise SaveError("鱼缸编号重复")
                doc = FileDoc(p)
                if not doc.objs or not str(doc.objs[0].get("filename", "")).endswith("Tank.tscn"):
                    raise SaveError("%s 第 1 行不是 Tank 数据" % p.name)
                self.tank_docs[n] = doc
        if not self.tank_docs:
            raise SaveError("没有找到 tank_*_objects.save")

        self.original = {doc.path.name: doc.original for doc in [self.globals_doc, *self.tank_docs.values()]}
        if self.original != observed:
            raise SaveConflictError("读取期间存档发生变化，请重试。")
        self.revision = storage.version(self.dir, self.original)

    # ---------- 基础访问 ----------
    @property
    def globals(self) -> dict:
        assert self.globals_doc is not None
        return self.globals_doc.objs[GLOBALS_INDEX]

    @property
    def stats(self) -> dict:
        assert self.globals_doc is not None
        return self.globals_doc.objs[STATS_INDEX]

    @property
    def misc(self) -> dict:
        assert self.globals_doc is not None
        return self.globals_doc.objs[MISC_INDEX]

    def update_globals(self, **changes: Any) -> None:
        assert self.globals_doc is not None
        obj = copy.deepcopy(self.globals)
        obj.update(changes)
        self.globals_doc.set_obj(GLOBALS_INDEX, obj)

    def update_stats_meta(self, **changes: Any) -> None:
        assert self.globals_doc is not None
        obj = copy.deepcopy(self.stats)
        obj.update(changes)
        self.globals_doc.set_obj(STATS_INDEX, obj)

    def update_misc(self, **changes: Any) -> None:
        assert self.globals_doc is not None
        obj = copy.deepcopy(self.misc)
        obj.update(changes)
        self.globals_doc.set_obj(MISC_INDEX, obj)

    def stats_species(self) -> dict[str, list[int]]:
        return {k: v for k, v in self.stats.items() if k not in STATS_META_KEYS}

    def tank_numbers(self) -> list[int]:
        return sorted(self.tank_docs)

    def tank_obj(self, tank: int) -> dict:
        return self.tank_docs[tank].objs[0]

    def update_tank(self, tank: int, **changes: Any) -> None:
        doc = self.tank_docs[tank]
        obj = copy.deepcopy(doc.objs[0])
        obj.update(changes)
        doc.set_obj(0, obj)

    def tank_nickname(self, tank: int) -> str:
        return str(self.globals.get("tank_nicknames", {}).get(str(tank), ""))

    def set_tank_nickname(self, tank: int, nickname: str) -> None:
        nick = dict(self.globals.get("tank_nicknames", {}))
        nick[str(tank)] = nickname
        self.update_globals(tank_nicknames=nick)

    # ---------- 鱼 ----------
    def iter_fish(self) -> list[FishRef]:
        refs: list[FishRef] = []
        for tank in self.tank_numbers():
            doc = self.tank_docs[tank]
            for i, obj in enumerate(doc.objs):
                if str(obj.get("filename", "")).startswith("res://Fish/"):
                    refs.append(FishRef(doc, i, tank))
        return refs

    def fish_count(self, tank: int | None = None) -> int:
        if tank is None:
            return sum(1 for _ in self.iter_fish())
        doc = self.tank_docs[tank]
        return sum(1 for o in doc.objs if str(o.get("filename", "")).startswith("res://Fish/"))

    def painted_alt_index(self, file_base: str) -> int:
        """返回该物种彩色变体的 alt 索引；没有多配色变体时返回 -1（单一彩色外观）。

        说明：游戏里每个鱼种都有 Rare/ 彩色贴图，color=1 恒可用；
        alt_painted_color 只在「该鱼种有 Alt1..AltN 多配色」时才有意义，
        存档中多数彩色鱼的该字段就是 -1。
        """
        alt = self.stats.get("fish_alt_colors", {})
        values = alt.get(file_base)
        if not values:
            # 兜底：统计该物种已有彩色鱼的 alt_painted_color
            values = sorted({
                int(float(r.obj.get("alt_painted_color", -1)))
                for r in self.iter_fish()
                if Path(str(r.obj.get("filename", ""))).stem == file_base
                and int(float(r.obj.get("alt_painted_color", -1))) >= 0
            })
        if not values:
            return -1
        try:
            return int(values[0])
        except Exception:
            return -1

    def add_fish(self, tank: int, species: dict, color: int, count: int = 1,
                 level: int = 1, xp: int = 0, nickname: str = "",
                 register_stats: bool = True) -> int:
        if tank not in self.tank_docs:
            raise SaveError("鱼缸 %s 不存在" % tank)
        if count < 1 or count > 100:
            raise SaveError("数量应在 1-100 之间")
        alt = -1
        if color == 1:
            alt = self.painted_alt_index(species["file_base"])
        doc = self.tank_docs[tank]
        now = time.time()
        insert_at = len(doc.objs)
        for _ in range(count):
            obj = {
                "alt_painted_color": float(alt),
                "birth_time": now,
                "color": int(color),
                "current_time": now,
                "filename": "res://Fish/%s.tscn" % species["file_base"],
                "fish_set": int(species["set"]),
                "level": int(level),
                "locked": False,
                "nickname": nickname,
                "parent": "/root/Main/Tank/Fishes",
                "passive_income": 0.0,
                "rarity": int(species["rarity"]),
                "xp": int(xp),
            }
            doc.insert_obj(insert_at, obj)
            insert_at += 1
        if register_stats and species["name_en"] not in self.stats:
            self.set_variants(species["name_en"], [-1, 0, 1, 2, 3])
        return count

    def delete_fish(self, refs: Iterable[FishRef]) -> int:
        by_doc: dict[int, list[int]] = {}
        for r in refs:
            by_doc.setdefault(id(r.doc), []).append(r.index)
        count = 0
        for doc_id, indices in by_doc.items():
            doc = self._doc_by_id(doc_id)
            for idx in sorted(set(indices), reverse=True):
                doc.delete_obj(idx)
                count += 1
        return count

    def _doc_by_id(self, doc_id: int) -> FileDoc:
        docs = [self.globals_doc] + list(self.tank_docs.values())
        for d in docs:
            if id(d) == doc_id:
                return d  # type: ignore[return-value]
        raise SaveError("内部错误：找不到文件对象")

    def move_fish(self, refs: Iterable[FishRef], target_tank: int) -> int:
        if target_tank not in self.tank_docs:
            raise SaveError("鱼缸 %s 不存在" % target_tank)
        target = self.tank_docs[target_tank]
        moved = 0
        # 只移动不在目标缸的鱼；先复制对象，再按原文档倒序删除
        moving = [r for r in refs if r.tank != target_tank]
        moves = [copy.deepcopy(r.obj) for r in moving]
        self.delete_fish(moving)
        for obj in moves:
            target.insert_obj(len(target.objs), obj)
            moved += 1
        return moved

    # ---------- 图鉴 / 解锁 ----------
    def set_variants(self, species_name: str, values: Iterable[int]) -> None:
        obj = copy.deepcopy(self.stats)
        obj[species_name] = sorted(set(int(v) for v in values))
        self.globals_doc.set_obj(STATS_INDEX, obj)

    def get_variants(self, species_name: str) -> list[int]:
        return list(self.stats.get(species_name, []))

    def remove_variants(self, species_name: str) -> bool:
        """把物种整个键从图鉴里删掉（回到「未收录」）。"""
        obj = copy.deepcopy(self.stats)
        if species_name not in obj:
            return False
        obj.pop(species_name)
        self.globals_doc.set_obj(STATS_INDEX, obj)
        return True

    def unlock_all_variants(self, names: Iterable[str] | None = None) -> int:
        names = list(self.stats_species()) if names is None else list(names)
        obj = copy.deepcopy(self.stats)
        for name in names:
            obj[name] = [-1, 0, 1, 2, 3]
        self.globals_doc.set_obj(STATS_INDEX, obj)
        return len(names)

    def get_cosmetics(self) -> list[str]:
        return list(self.misc.get("unlocked_cosmetics", []))

    def set_food_level(self, level: int) -> None:
        if not 1 <= int(level) <= 5:
            raise SaveError("食物等级应为 1-5")
        self.update_stats_meta(food_level=int(level))
        self.update_misc(food_level=int(level))

    # ---------- 校验 ----------
    def validate(self) -> list[str]:
        errs: list[str] = []
        g = self.globals

        def check_money(key: str, label: str) -> None:
            v = g.get(key)
            if not _finite(v):
                errs.append("%s 不是数字" % label)
                return
            if v < 0 or v > MONEY_VALIDATE_MAX:
                errs.append("%s 超出合理范围（0 - 1e30）" % label)

        check_money("money", "金钱")
        check_money("max_money_seen", "最大金钱记录")
        pi = g.get("passive_income", 0)
        if not _finite(pi) or pi < 0:
            errs.append("被动收入必须是非负数字")
        for key in ("num_packs_opened",):
            if key in g and (type(g[key]) is not int or g[key] < 0):
                errs.append(key + " 必须是非负整数")
        for key, label in [
            ("mercy_timer", "金币保底计时"),
            ("mythic_mercy_timer", "神话保底计时"),
            ("painted_mythic_mercy_timer", "彩色神话保底计时"),
            ("rainbow_mercy_timer", "彩虹保底计时"),
        ]:
            v = g.get(key)
            if type(v) is not int or v < 0:
                errs.append("%s 必须是非负整数" % label)

        for tank in self.tank_numbers():
            t = self.tank_obj(tank)
            mf = t.get("max_num_fishes")
            if t.get("water_type", 0) not in (0, 1):
                errs.append("水体类型无效")
            if not _finite(mf) or not 1 <= mf <= 10000 or int(mf) != mf:
                errs.append("鱼缸 %s 容量非法" % tank)
            elif float(mf) < self.fish_count(tank):
                errs.append("鱼缸 %s 容量 %s 小于现有鱼数 %d" % (tank, mf, self.fish_count(tank)))
            lc = str(t.get("lamp_color", "ffffffff"))
            if not HEX_RE.match(lc):
                errs.append("鱼缸 %s 灯光颜色必须是 8 位十六进制（如 ffffffff）" % tank)

        for ref in self.iter_fish():
            o = ref.obj
            label = "%s（鱼缸 %s 第 %d 行）" % (
                Path(str(o.get("filename", "?"))).stem, ref.tank, ref.index + 1)
            if not isinstance(o.get("color"), int) or not 0 <= o["color"] <= 3:
                errs.append("%s 颜色非法" % label)
            if not isinstance(o.get("level"), int) or not 1 <= o["level"] <= 99:
                errs.append("%s 等级非法（1-99）" % label)
            xp = o.get("xp")
            if not isinstance(xp, int) or xp < 0 or xp > 1_000_000_000:
                errs.append("%s XP 非法" % label)
            rarity = o.get("rarity")
            if not isinstance(rarity, int) or not 0 <= rarity <= 4:
                errs.append("%s 稀有度非法" % label)
        return errs

    # ---------- 备份 / 保存 ----------
    def create_backup(self):
        with storage.writer(self.dir):
            if self.check_game:
                require_closed()
            storage.check_current(self.dir, self.original)
            path = self.backups.create(self.original)
            self.backups.rotate(protect={path.name})
            return path

    def list_backups(self):
        return self.backups.list()

    def is_dirty(self):
        return any(d.dirty or d.structural for d in [self.globals_doc, *self.tank_docs.values()])

    def save(self, create_backup=True):
        if self.check_game and not create_backup:
            raise SaveError("不能关闭自动备份。")
        errs = self.validate()
        if errs:
            raise ValidationError(errs)
        after = {d.path.name: d.render_bytes() if d.dirty or d.structural else d.original
                 for d in [self.globals_doc, *self.tank_docs.values()]}
        with storage.writer(self.dir):
            if self.check_game:
                require_closed()
            storage.check_current(self.dir, self.original)
            backup = self.backups.create(self.original) if create_backup else None
            storage.commit(self.dir, self.original, after, self.reload)
            if backup:
                self.backups.rotate(protect={backup.name})
            return backup

    def restore_backup(self, backup_dir):
        path = Path(backup_dir)
        if path != self.backups.resolve(path.name):
            raise SaveError("备份路径不属于当前存档。")
        restore(self.dir, self.backup_root, path.name, self.revision, self.check_game)
        self.reload()


def restore(folder, root, name, revision, check_game=True):
    # 独立入口允许在当前存档无法解析时恢复。
    backups = storage.Backups(root, folder)
    with storage.writer(folder):
        if check_game:
            require_closed()
        before = storage.snapshot(folder)
        if revision != storage.version(folder, before):
            raise SaveConflictError("存档已变化，请重新读取。")
        after = backups.read(name, before)
        with tempfile.TemporaryDirectory() as tmp:
            for filename, data in after.items():
                (Path(tmp) / filename).write_bytes(data)
            candidate = SaveFile(tmp, root, check_game=False)
            errors = candidate.validate()
            if errors:
                raise ValidationError(errors)
        rollback = backups.create(before)
        storage.commit(folder, before, after, lambda: SaveFile(folder, root, check_game=False))
        backups.rotate(protect={rollback.name, name})
        return rollback
