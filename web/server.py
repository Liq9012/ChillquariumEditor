#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Chillquarium 存档修改器 · 网页版后端

本地 HTTP 服务：静态页面 + JSON API。
存档读写完全复用 save_model.py（原子写入、自动备份、写后校验、冲突检测），
网页前端只负责界面与背景，不直接碰存档文件。

仅监听 127.0.0.1，不对外暴露。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

if getattr(sys, "frozen", False):
    # 打包后：代码与静态资源在 _MEIPASS 内，配置与备份放在 exe 旁边（可写）
    _MEIPASS = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    BASE = _MEIPASS / "web"
    ROOT = _MEIPASS
    APP_DIR = Path(sys.executable).resolve().parent
else:
    BASE = Path(__file__).resolve().parent      # .../ChillquariumEditor/web
    ROOT = BASE.parent                          # .../ChillquariumEditor
    APP_DIR = ROOT

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import storage
from fish_art import FishArt
import save_model as sm  # noqa: E402
import species_data as sd  # noqa: E402

STATIC = BASE / "static"
ART = FishArt(Path(os.getenv("LOCALAPPDATA") or Path.home()) / "ChillquariumEditor" / "fish.zip")
CONFIG_PATH = APP_DIR / "config.json"
BACKUP_ROOT = APP_DIR / "backups"

# 网页版允许写入的 globals 字段
WRITE_FIELDS = (
    "money",
    "max_money_seen",
    "passive_income",
    "num_packs_opened",
    "num_ads_seen",
    "mercy_timer",
    "mythic_mercy_timer",
    "painted_mythic_mercy_timer",
    "rainbow_mercy_timer",
)

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".webp": "image/webp",
}

_WRITE_LOCK = threading.RLock()

# 启动游戏：先采用用户选择的路径，再查 Steam 库
GAME_EXE_NAME = "Chillquarium.exe"
GAME_DEFAULT_PATH = Path(os.getenv("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam" / "steamapps" / "common" / "Chillquarium" / GAME_EXE_NAME


# ----------------------------------------------------------------- 工具
def _read_config() -> dict:
    try:
        if CONFIG_PATH.is_file():
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                return cfg
    except Exception:
        pass
    return {}


def _write_config(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    storage.atomic(CONFIG_PATH, json.dumps(cfg, ensure_ascii=False, indent=2).encode())


def resolve_save_dir() -> Path | None:
    """优先用 config.json 里记录的目录，其次用游戏默认目录。"""
    p = _read_config().get("save_dir")
    if p:
        if not isinstance(p, str) or not Path(p).is_absolute() or p.startswith("\\\\"):
            return None
        return Path(p) if Path(p).is_dir() else None
    return sm.default_save_dir()


def _steam_game_candidates() -> list[Path]:
    """从 Steam 注册表 / libraryfolders.vdf 里找 Chillquarium.exe。"""
    if os.name != "nt":
        return []
    import winreg
    roots = [GAME_DEFAULT_PATH.parents[3]]
    for hive, key, value in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Valve\Steam", "InstallPath"),
    ):
        try:
            with winreg.OpenKey(hive, key) as handle:
                roots.append(Path(winreg.QueryValueEx(handle, value)[0]))
        except OSError:
            continue
    for steam_root in set(roots):
        try:
            vdf = steam_root / "steamapps" / "libraryfolders.vdf"
            data = vdf.read_text(encoding="utf-8", errors="replace")
            for path in re.findall(r'"path"\s+"([^"]+)"', data):
                roots.append(Path(path.replace("\\\\", "\\")))
        except OSError:
            continue
    out: list[Path] = []
    for root in roots:
        out.append(root / "steamapps" / "common" / "Chillquarium" / GAME_EXE_NAME)
    return out


def candidate_game_paths() -> list[Path]:
    cfg = _read_config()
    raw = str(cfg.get("game_path") or "").strip().strip('"')
    out: list[Path] = []
    if raw:
        out.append(Path(raw))
    out.append(GAME_DEFAULT_PATH)
    out.extend(_steam_game_candidates())
    seen: set[str] = set()
    uniq: list[Path] = []
    for p in out:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def resolve_game_path() -> Path | None:
    for p in candidate_game_paths():
        if p.is_absolute() and not str(p).startswith("\\\\") and p.name.lower() == GAME_EXE_NAME.lower() and p.is_file() and not storage.linked(p):
            return p
    return None


def _money_to_cents(value) -> int:
    """游戏里的金钱按「分」存（显示值 ×100），界面输入的是显示值。"""
    txt = str(value).replace(",", "").replace("\u00a0", " ").strip()
    if not txt:
        raise ValueError("金钱不能为空。")
    try:
        d = Decimal(txt)
    except InvalidOperation:
        raise ValueError("金钱格式不正确：%s" % txt)
    if not d.is_finite() or d < 0 or d > Decimal("1e28"):
        raise ValueError("金钱超出允许范围。")
    with localcontext() as ctx:
        ctx.prec = 35
        cents = (d * 100).to_integral_value(rounding=ROUND_HALF_UP)
    return int(cents)


def _num_to_text(v) -> str:
    """把存档里的数值转成字符串，避免 JSON 数字在浏览器里丢精度。"""
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return repr(v)
    return str(v)


def _parse_int(value, label: str) -> int:
    s = str(value).strip().replace(",", "").replace("，", "")
    if not s:
        raise ValueError("%s不能为空" % label)
    try:
        f = Decimal(s)
    except InvalidOperation:
        raise ValueError("%s必须是整数：%s" % (label, value))
    if not f.is_finite() or f.copy_abs() > 10 ** 30 or int(f) != f:
        raise ValueError("%s必须是整数：%s" % (label, value))
    return int(f)


def _parse_float(value, label: str) -> float:
    s = str(value).strip().replace(",", "").replace("，", "")
    if not s:
        raise ValueError("%s不能为空" % label)
    try:
        value = float(s)
        if not math.isfinite(value):
            raise ValueError
        return value
    except ValueError:
        raise ValueError("%s必须是数字：%s" % (label, value))


def _parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "是")


def _base_of(obj: dict) -> str:
    return Path(str(obj.get("filename", "?"))).stem


def _backup_rows(backups) -> list[dict]:
    rows = []
    for b in backups.list():
        rows.append({
            "name": b["name"],
            "legacy": b["legacy"],
            "time": b["time"],
            "files": b["files"],
            "size": b["size"],
        })
    return rows


def _fish_row(ref: sm.FishRef) -> dict:
    obj = ref.obj
    base = _base_of(obj)
    sp = sd.BY_FILE_BASE.get(base)
    return {
        "id": "%d:%d" % (ref.tank, ref.index),
        "tank": ref.tank,
        "index": ref.index,
        "base": base,
        "zh": ART.names.get(sp["file_base"], sp["name_zh"]) if sp else base,
        "en": sp["name_en"] if sp else base,
        "set": int(sp["set"]) if sp else 0,
        "pack": sd.pack_name_zh(sp["set"]) if sp else "未知鱼苗包",
        "rarity": int(obj.get("rarity", 0) if isinstance(obj.get("rarity"), int) else 0),
        "color": int(obj.get("color", 0) if isinstance(obj.get("color"), int) else 0),
        "level": int(obj.get("level", 1) if isinstance(obj.get("level"), int) else 1),
        "xp": int(obj.get("xp", 0) if isinstance(obj.get("xp"), int) else 0),
        "stage": "成年" if int(obj.get("level", 1) if isinstance(obj.get("level"), int) else 1) >= 2 else "未成年",
        "locked": bool(obj.get("locked", False)),
        "nickname": str(obj.get("nickname", "")),
    }


def _tank_row(sf: sm.SaveFile, tank: int) -> dict:
    t = sf.tank_obj(tank)
    return {
        "n": tank,
        "nickname": sf.tank_nickname(tank),
        "fish": sf.fish_count(tank),
        "cap": _num_to_text(t.get("max_num_fishes", 0)),
        "pebbles": str(t.get("pebbles", "")),
        "water_type": _num_to_text(t.get("water_type", 0)),
        "lamp_color": str(t.get("lamp_color", "ffffffff")),
        "lamp_energy": _num_to_text(t.get("lamp_energy", 1)),
        "lamp_rainbow": bool(t.get("lamp_rainbow", False)),
    }


# 鱼苗包（set）→ 水域：0=淡水，1=海水。依据现有存档里 8 个鱼缸的实证配对。
WATER_BY_SET = {0: 0, 1: 0, 5: 0, 2: 1, 3: 1, 4: 1, 6: 1}
WATER_NAMES = {0: "淡水", 1: "海水"}
VARIANT_SCORE = {0: 1, 1: 10, 2: 100, 3: 1000}


def species_water(sp: dict) -> int:
    return WATER_BY_SET.get(int(sp.get("set", 0)), 0)


def tank_water(sf: sm.SaveFile, tank: int) -> int:
    return _parse_int(sf.tank_obj(tank).get("water_type", 0), "水体类型")


def _species_rows(sf: sm.SaveFile) -> list[dict]:
    stats = sf.stats_species()
    rows = []
    for sp in sd.SPECIES:
        vals = []
        in_stats = sp["name_en"] in stats
        if in_stats:
            vals = sorted(int(v) for v in sf.get_variants(sp["name_en"]))
        real = [v for v in vals if v >= 0]
        score = sum(VARIANT_SCORE.get(v, 0) for v in real)
        if not score:
            score = 0.5 if in_stats else 0   # 未养成=0.5，未收录=0
        rows.append({
            "base": sp["file_base"],
            "zh": ART.names.get(sp["file_base"], sp["name_zh"]),
            "en": sp["name_en"],
            "set": int(sp["set"]),
            "pack": sd.pack_name_zh(sp["set"]),
            "water": species_water(sp),
            "rarity": int(sp["rarity"]),
            "variants": vals,
            "found": any(v >= 0 for v in vals),
            "in_stats": in_stats,
            "score": score,
        })
    return rows


# ----------------------------------------------------------------- 状态
def build_state() -> dict:
    save_dir = resolve_save_dir()
    game_path = resolve_game_path()
    ART.start(game_path)
    state = {
        "ok": True,
        "revision": None,
        "save_dir": str(save_dir) if save_dir else None,
        "game_running": sm.is_game_running(),
        "game": {
            "path": str(game_path) if game_path else "",
            "found": bool(game_path),
            "default": str(_read_config().get("game_path") or GAME_DEFAULT_PATH),
        },
        "has_save": False,
        "overview": {},
        "meta": {
            "fish": 0,
            "tanks": 0,
            "species_unlocked": 0,
            "species_total": len(sd.SPECIES),
            "max_money": str(sm.MAX_MONEY),
        },
        "tanks": [],
        "tanks_detail": [],
        "fish": [],
        "species": [],
        "cosmetics": [],
        "backup_list": [],
        "backups": 0,
    }
    if not save_dir:
        state["ok"] = False
        state["error"] = "没找到存档目录。请在下方指定 Chillquarium 的 V7 存档目录。"
        return state
    try:
        state["backup_list"] = _backup_rows(storage.Backups(BACKUP_ROOT, save_dir))
        state["backups"] = len(state["backup_list"])
        state["revision"] = storage.version(save_dir, storage.snapshot(save_dir))
        sf = sm.SaveFile(save_dir, backup_root=BACKUP_ROOT, check_game=False)
        state["revision"] = sf.revision
    except Exception as exc:  # noqa: BLE001
        state["ok"] = False
        state["error"] = str(exc)
        return state

    try:
        return _populate(state, sf)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        state.update(ok=False, has_save=False, tanks=[], tanks_detail=[], fish=[], species=[],
                     error=f"无法读取部分存档字段，可在存档页还原备份。{exc}")
        return state


def _populate(state, sf):
    g = sf.globals
    state["has_save"] = True
    state["overview"] = {k: _num_to_text(g.get(k, 0)) for k in WRITE_FIELDS}
    state["cosmetics"] = sf.get_cosmetics()

    stats = sf.stats_species()
    unlocked = sum(1 for v in stats.values() if isinstance(v, list) and any(isinstance(x, (float, int)) and x >= 0 for x in v))
    state["meta"].update({
        "fish": sf.fish_count(),
        "tanks": len(sf.tank_numbers()),
        "species_unlocked": unlocked,
        "species_total": len(sd.SPECIES),
    })
    for n in sf.tank_numbers():
        t = sf.tank_obj(n)
        state["tanks"].append({
            "n": n,
            "fish": sf.fish_count(n),
            "cap": _num_to_text(t.get("max_num_fishes", 0)),
            "nickname": sf.tank_nickname(n),
            "water_type": _num_to_text(t.get("water_type", 0)),
        })
        state["tanks_detail"].append(_tank_row(sf, n))
    state["fish"] = [_fish_row(r) for r in sf.iter_fish()]
    state["species"] = _species_rows(sf)
    return state


def _finish(sf: sm.SaveFile, message: str) -> dict:
    """校验并保存（带备份），返回最新的整页状态。"""
    try:
        backup = sf.save()
    except sm.ValidationError as exc:
        return {"ok": False, "error": "校验未通过：" + "；".join(exc.errors)}
    state = build_state()
    if not state.get("ok"):
        return state
    state["message"] = message
    state["backup_name"] = backup.name if backup else None
    return state


# ----------------------------------------------------------------- 鱼
def _refs_by_ids(sf: sm.SaveFile, ids) -> list[sm.FishRef]:
    wanted = {str(x) for x in (ids or [])}
    if not wanted:
        raise ValueError("没有选中任何鱼。")
    refs = []
    for ref in sf.iter_fish():
        if ("%d:%d" % (ref.tank, ref.index)) in wanted:
            refs.append(ref)
    if len(refs) != len(wanted):
        raise ValueError("部分鱼的位置已经变化，请刷新后再试。")
    return refs


def _fish_fields(sf: sm.SaveFile, target: dict, fields: dict) -> dict:
    changes: dict = {}
    if "level" in fields:
        level = _parse_int(fields["level"], "等级")
        if not 1 <= level <= 99:
            raise ValueError("等级应在 1-99 之间。")
        changes["level"] = level
    if "xp" in fields:
        xp = _parse_int(fields["xp"], "经验")
        if not 0 <= xp <= 1_000_000_000:
            raise ValueError("经验应在 0 - 10 亿之间。")
        changes["xp"] = xp
    if "rarity" in fields:
        rarity = _parse_int(fields["rarity"], "稀有度")
        if not 0 <= rarity <= 4:
            raise ValueError("稀有度应在 0-4 之间。")
        changes["rarity"] = rarity
    if "nickname" in fields:
        changes["nickname"] = str(fields["nickname"])
    if "locked" in fields:
        changes["locked"] = _parse_bool(fields["locked"])
    if "color" in fields:
        color = _parse_int(fields["color"], "颜色")
        if not 0 <= color <= 3:
            raise ValueError("颜色应在 0-3 之间。")
        changes["color"] = color
        if color == target.get("color"):
            return changes
        if color == 1:
            # 每个鱼种都有彩色贴图；没有多配色变体时 alt 为 -1，属正常值
            changes["alt_painted_color"] = float(sf.painted_alt_index(_base_of(target)))
        else:
            changes["alt_painted_color"] = -1.0
    return changes


def _capacity_room(sf: sm.SaveFile, tank: int) -> float:
    t = sf.tank_obj(tank)
    cap = float(t.get("max_num_fishes", 0) or 0)
    return cap - sf.fish_count(tank)


def _fish_update(sf: sm.SaveFile, body: dict) -> dict:
    ref = _refs_by_ids(sf, [body.get("id")])[0]
    fields = body.get("fields") or {}
    changes = _fish_fields(sf, ref.obj, fields)
    if not changes:
        raise ValueError("没有检测到需要修改的鱼字段。")
    ref.update(**changes)
    return _finish(sf, "已更新 1 条鱼")


def _fish_batch(sf: sm.SaveFile, body: dict) -> dict:
    refs = _refs_by_ids(sf, body.get("ids"))
    fields = body.get("fields") or {}
    # 先全部算完再落盘：彩色变体按每条鱼的鱼种单独取值，避免改到一半报错。
    planned = [_fish_fields(sf, ref.obj, fields) for ref in refs]
    if not any(planned):
        raise ValueError("没有检测到需要修改的鱼字段。")
    for ref, changes in zip(refs, planned):
        ref.update(**changes)
    return _finish(sf, "已批量修改 %d 条鱼" % len(refs))


def _fish_adult(sf: sm.SaveFile, body: dict) -> dict:
    refs = _refs_by_ids(sf, body.get("ids"))
    for ref in refs:
        obj = ref.obj
        level = max(2, int(obj.get("level", 1) or 1))
        xp = max(1_000_000, int(obj.get("xp", 0) or 0))
        ref.update(level=level, xp=min(xp, 1_000_000_000))
    return _finish(sf, "已将 %d 条鱼设为成年" % len(refs))


def _fish_delete(sf: sm.SaveFile, body: dict) -> dict:
    refs = _refs_by_ids(sf, body.get("ids"))
    n = sf.delete_fish(refs)
    return _finish(sf, "已删除 %d 条鱼" % n)


def _fish_move(sf: sm.SaveFile, body: dict) -> dict:
    tank = _parse_int(body.get("tank"), "目标鱼缸")
    if tank not in sf.tank_numbers():
        raise ValueError("鱼缸 %d 不存在。" % tank)
    refs = _refs_by_ids(sf, body.get("ids"))
    moving = [r for r in refs if r.tank != tank]
    if not moving:
        raise ValueError("选中的鱼已经在目标鱼缸里。")
    waters = set()
    for r in moving:
        base = str(r.obj.get("filename", "")).rsplit("/", 1)[-1].split(".")[0]
        sp = sd.BY_FILE_BASE.get(base)
        waters.add(species_water(sp) if sp else -1)
    if len(waters) > 1:
        raise ValueError("选中的鱼分属淡水/海水，请分开移动。")
    if waters and next(iter(waters)) not in (tank_water(sf, tank), -1):
        raise ValueError("目标鱼缸是%s缸，装不了选中的%s鱼。" % (
            WATER_NAMES[tank_water(sf, tank)], WATER_NAMES[next(iter(waters))]))
    room = _capacity_room(sf, tank)
    if len(moving) > room:
        raise ValueError("目标鱼缸剩余容量不足：还需 %d 个位置，建议先扩容。" % len(moving))
    n = sf.move_fish(refs, tank)
    return _finish(sf, "已移动 %d 条鱼到鱼缸 %d" % (n, tank))


def _fish_add(sf: sm.SaveFile, body: dict) -> dict:
    base = str(body.get("base") or "")
    sp = sd.BY_FILE_BASE.get(base)
    if not sp:
        raise ValueError("未找到鱼种：%s" % base)
    tank = _parse_int(body.get("tank"), "鱼缸")
    if tank not in sf.tank_numbers():
        raise ValueError("鱼缸 %d 不存在。" % tank)
    count = _parse_int(body.get("count", 1), "数量")
    if not 1 <= count <= 100:
        raise ValueError("数量应在 1-100 之间。")
    level = _parse_int(body.get("level", 1), "等级")
    if not 1 <= level <= 99:
        raise ValueError("等级应在 1-99 之间。")
    xp = _parse_int(body.get("xp", 0), "经验")
    if not 0 <= xp <= 1_000_000_000:
        raise ValueError("经验应在 0 - 10 亿之间。")
    color = _parse_int(body.get("color", 0), "颜色")
    if not 0 <= color <= 3:
        raise ValueError("颜色应在 0-3 之间。")
    if species_water(sp) != tank_water(sf, tank):
        raise ValueError("%s 是%s鱼，不能放进%s鱼缸。" % (
            ART.names.get(sp["file_base"], sp["name_zh"]), WATER_NAMES[species_water(sp)], WATER_NAMES[tank_water(sf, tank)]))
    if count > _capacity_room(sf, tank):
        raise ValueError("鱼缸 %d 剩余容量不足，请先在鱼缸页扩容。" % tank)
    sf.add_fish(tank, sp, color=color, count=count, level=level, xp=xp,
                nickname=str(body.get("nickname") or ""))
    return _finish(sf, "已向鱼缸 %d 添加 %d 条%s" % (tank, count, ART.names.get(sp["file_base"], sp["name_zh"])))


# ----------------------------------------------------------------- 鱼缸
def _tank_update(sf: sm.SaveFile, body: dict) -> dict:
    tank = _parse_int(body.get("tank"), "鱼缸")
    if tank not in sf.tank_numbers():
        raise ValueError("鱼缸 %d 不存在。" % tank)
    fields = body.get("fields") or {}
    changes: dict = {}
    nickname = None
    if "nickname" in fields:
        nickname = str(fields["nickname"])
    if "max_num_fishes" in fields:
        cap = _parse_int(fields["max_num_fishes"], "容量")
        if not 0 < cap <= 10000:
            raise ValueError("容量应在 1 - 10000 之间。")
        if cap < sf.fish_count(tank):
            raise ValueError("容量不能小于当前鱼数 %d。" % sf.fish_count(tank))
        changes["max_num_fishes"] = float(cap)
    if "pebbles" in fields:
        changes["pebbles"] = str(fields["pebbles"])
    if "water_type" in fields:
        water = _parse_int(fields["water_type"], "水体类型")
        if water not in WATER_NAMES:
            raise ValueError("水体类型无效。")
        if water != tank_water(sf, tank) and sf.fish_count(tank):
            raise ValueError("请先移出缸内的鱼，再切换水体类型。")
        changes["water_type"] = float(water)
    if "lamp_color" in fields:
        color = str(fields["lamp_color"]).strip().lstrip("#").lower()
        if not sm.HEX_RE.match(color):
            raise ValueError("灯光颜色必须是 8 位十六进制，例如 ffffffff。")
        changes["lamp_color"] = color
    if "lamp_energy" in fields:
        energy = _parse_float(fields["lamp_energy"], "灯光强度")
        if not 0 <= energy <= 2:
            raise ValueError("灯光强度应在 0 - 2 之间。")
        changes["lamp_energy"] = energy
    if "lamp_rainbow" in fields:
        changes["lamp_rainbow"] = _parse_bool(fields["lamp_rainbow"])
    if changes:
        sf.update_tank(tank, **changes)
    if nickname is not None:
        sf.set_tank_nickname(tank, nickname)
    if not changes and nickname is None:
        raise ValueError("没有检测到需要修改的鱼缸字段。")
    return _finish(sf, "已更新鱼缸 %d" % tank)


def _tank_expand_all(sf: sm.SaveFile, body: dict) -> dict:
    delta = _parse_int(body.get("delta", 50), "扩容数量")
    if not 0 < delta <= 5000:
        raise ValueError("扩容数量应在 1 - 5000 之间。")
    for tank in sf.tank_numbers():
        t = sf.tank_obj(tank)
        cap = float(t.get("max_num_fishes", 0) or 0)
        new_cap = min(10000.0, cap + delta)
        if new_cap < sf.fish_count(tank):
            new_cap = float(sf.fish_count(tank))
        sf.update_tank(tank, max_num_fishes=new_cap)
    return _finish(sf, "所有鱼缸容量已增加 %s" % _num_to_text(delta))


# ----------------------------------------------------------------- 图鉴
def _species_set(sf: sm.SaveFile, body: dict) -> dict:
    names = [str(x) for x in (body.get("names") or [])]
    if not names:
        raise ValueError("没有选中任何物种。")
    if any(n not in sd.BY_NAME_EN for n in names):
        raise ValueError("鱼种名称无效。")
    mode = str(body.get("mode") or "set")
    if mode == "remove":
        removed = 0
        missing = 0
        for name in names:
            if sf.remove_variants(name):
                removed += 1
            else:
                missing += 1
        if not removed:
            raise ValueError("所选物种本来就不在图鉴里（已经是未收录）。")
        msg = "已把 %d 个物种设为未收录" % removed
        if missing:
            msg += "，跳过 %d 个本来就不在图鉴里的物种" % missing
        return _finish(sf, msg)
    if mode == "clear":
        values = [-1]
    elif mode == "unlock":
        values = [-1, 0, 1, 2, 3]
    else:
        raw = body.get("values") or []
        values = sorted({_parse_int(v, "变体") for v in raw})
        if not values or any(v not in (-1, 0, 1, 2, 3) for v in values):
            raise ValueError("变体只能是 -1/0/1/2/3 的组合。")
    stats = sf.stats_species()
    changed = 0
    skipped = 0
    for name in names:
        if name not in stats and mode == "clear":
            skipped += 1
            continue
        sf.set_variants(name, values)
        changed += 1
    if not changed:
        raise ValueError("所选物种都不在当前存档图鉴中，未做修改。")
    msg = "已更新 %d 个物种的图鉴" % changed
    if skipped:
        msg += "，跳过 %d 个存档未收录物种" % skipped
    return _finish(sf, msg)


def _species_unlock_all(sf: sm.SaveFile, body: dict) -> dict:
    # 182 个物种全部写入，存档里尚未收录的新物种也一并建立图鉴条目。
    names = [s["name_en"] for s in sd.SPECIES]
    n = sf.unlock_all_variants(names)
    return _finish(sf, "已解锁全部 %d 个图鉴物种" % n)


# ----------------------------------------------------------------- 备份 / 目录
def _backup_create(sf: sm.SaveFile, body: dict) -> dict:
    path = sf.create_backup()
    state = build_state()
    state["message"] = "已创建备份 %s" % path.name
    state["backup_name"] = path.name
    return state


def _game_launch(body: dict) -> dict:
    """启动 Chillquarium.exe；找不到路径时让前端弹窗选。"""
    running = sm.is_game_running()
    if running is None:
        raise ValueError("无法确认游戏状态。")
    if running:
        return {"ok": True, "already": True, "message": "Chillquarium 已经在运行。"}
    path = resolve_game_path()
    if not path or not path.with_suffix(".pck").is_file():
        cfg = _read_config()
        hint = str(cfg.get("game_path") or GAME_DEFAULT_PATH)
        return {
            "ok": False,
            "need_path": True,
            "error": "没找到 Chillquarium.exe，请指定游戏路径。",
            "hint": hint,
        }
    subprocess.Popen([str(path)], cwd=str(path.parent), close_fds=True)
    return {"ok": True, "message": "已启动游戏：%s" % path.name, "path": str(path)}


def _game_set_path(body: dict) -> dict:
    raw = str(body.get("path") or "").strip().strip('"')
    if not raw:
        raise ValueError("游戏路径不能为空。")
    p = Path(os.path.expandvars(raw)).expanduser()
    if not p.is_absolute() or str(p).startswith("\\\\") or storage.linked(p):
        raise ValueError("请选择本地游戏的绝对路径。")
    if p.is_dir():
        p = p / GAME_EXE_NAME
    if not p.is_file() or storage.linked(p):
        raise ValueError("找不到文件：%s" % p)
    if p.name.lower() != GAME_EXE_NAME.lower():
        raise ValueError("请选择 %s（当前文件名是 %s）。" % (GAME_EXE_NAME, p.name))
    if not p.with_suffix(".pck").is_file():
        raise ValueError("此目录中未找到 Chillquarium.pck。")
    cfg = _read_config()
    cfg["game_path"] = str(p)
    _write_config(cfg)
    ART.start(p, force=True)
    return {"ok": True, "path": str(p), "message": "已记住游戏路径：%s" % p}


def _game_pick_path(body: dict) -> dict:
    """用 Windows 原生「打开」对话框选 exe，返回绝对路径。"""
    if os.name != "nt":
        raise ValueError("当前系统不支持文件选择对话框，请手动填写路径。")
    import ctypes
    from ctypes import wintypes

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    title = "选择 Chillquarium.exe"
    start = str(body.get("start") or "")
    if not start:
        start = str(resolve_game_path() or GAME_DEFAULT_PATH)
    buf = ctypes.create_unicode_buffer(1024)
    if start:
        buf.value = start
    filt = "\x00".join([GAME_EXE_NAME, GAME_EXE_NAME, "可执行文件 (*.exe)", "*.exe", ""]) + "\x00"
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = ctypes.windll.user32.GetForegroundWindow()
    ofn.lpstrFilter = filt
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = 1024
    ofn.lpstrTitle = title
    ofn.lpstrDefExt = "exe"
    # OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_EXPLORER
    ofn.Flags = 0x00001000 | 0x00000800 | 0x00000008 | 0x00080000

    def _raise_later() -> None:
        time.sleep(0.35)
        try:
            hwnd = ctypes.windll.user32.FindWindowW("#32770", title)
            if hwnd:
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    threading.Thread(target=_raise_later, daemon=True).start()
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0)
    except Exception:
        pass
    try:
        ok = ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn))
    finally:
        try:
            ctypes.windll.ole32.CoUninitialize()
        except Exception:
            pass
    picked = buf.value.strip()
    if not ok or not picked:
        return {"ok": True, "cancelled": True, "path": ""}
    return {"ok": True, "path": picked}


def _open_dir(folder: Path, body: dict) -> dict:
    which = str(body.get("which") or "save")
    target = BACKUP_ROOT if which == "backups" else folder
    if not target.is_dir():
        raise ValueError("目录尚未创建。")
    if not hasattr(os, "startfile"):
        raise ValueError("当前系统不支持在资源管理器中打开目录。")
    os.startfile(str(target))  # type: ignore[attr-defined]
    return {"ok": True, "message": "已在资源管理器中打开：%s" % target}


def _config_save(body: dict) -> dict:
    raw = str(body.get("save_dir") or "").strip()
    if not raw:
        raise ValueError("存档目录不能为空。")
    p = Path(raw)
    if not p.is_absolute() or str(p).startswith("\\\\") or storage.linked(p):
        raise ValueError("请选择本地存档目录的绝对路径。")
    if not p.is_dir():
        raise ValueError("目录不存在：%s" % raw)
    if not storage.Backups(BACKUP_ROOT, p).home.is_dir():
        if not (p / "globals.save").is_file():
            raise ValueError("该目录里没有 globals.save，可能不是 Chillquarium V7 存档目录。")
        sm.SaveFile(p, BACKUP_ROOT, check_game=False)
    cfg = _read_config()
    cfg["save_dir"] = str(p)
    _write_config(cfg)
    state = build_state()
    state["message"] = "已切换存档目录"
    return state


# ----------------------------------------------------------------- 写入入口
def apply_changes(body: dict) -> dict:
    with _WRITE_LOCK:
        try:
            folder = resolve_save_dir()
            if not folder:
                return {"ok": False, "error": "没找到存档目录。"}
            sf = sm.SaveFile(folder, BACKUP_ROOT)
            _current(sf, body)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        changes: dict = {}
        try:
            if "money" in body:
                changes["money"] = _money_to_cents(body["money"])
            if "max_money_seen" in body:
                changes["max_money_seen"] = _money_to_cents(body["max_money_seen"])
            if "passive_income" in body:
                changes["passive_income"] = _parse_float(body["passive_income"], "每秒被动收入")
            if "num_packs_opened" in body:
                changes["num_packs_opened"] = _parse_int(body["num_packs_opened"], "已开鱼苗包")
            if "num_ads_seen" in body:
                changes["num_ads_seen"] = _parse_int(body["num_ads_seen"], "广告观看数")
                if changes["num_ads_seen"] < 0:
                    raise ValueError("广告观看数不能为负数。")
            for key, label in (
                ("mercy_timer", "普通保底"),
                ("mythic_mercy_timer", "神话保底"),
                ("painted_mythic_mercy_timer", "彩色神话保底"),
                ("rainbow_mercy_timer", "彩虹保底"),
            ):
                if key in body:
                    changes[key] = _parse_int(body[key], label)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        if not changes:
            return {"ok": False, "error": "没有检测到需要修改的字段。"}

        try:
            sf.update_globals(**changes)
            result = _finish(sf, "已保存 %d 个字段" % len(changes))
            result["changed"] = list(changes.keys())
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}


HANDLERS = {
    "fish.update": _fish_update,
    "fish.batch": _fish_batch,
    "fish.adult": _fish_adult,
    "fish.delete": _fish_delete,
    "fish.move": _fish_move,
    "fish.add": _fish_add,
    "tank.update": _tank_update,
    "tank.expand_all": _tank_expand_all,
    "species.set": _species_set,
    "species.unlock_all": _species_unlock_all,
    "backup.create": _backup_create,
}


def _current(sf, body):
    if sf.revision != body.get("revision"):
        raise sm.SaveConflictError("存档或目录已变化，请重新读取并重新选择。")


def perform_action(body: dict) -> dict:
    action = str(body.get("action") or "")
    with _WRITE_LOCK:
        try:
            if action == "config.save":
                return _config_save(body)
            folder = resolve_save_dir()
            if not folder:
                raise ValueError("没找到存档目录。")
            if action == "open_dir":
                return _open_dir(folder, body)
            if action == "backup.restore":
                sm.restore(folder, BACKUP_ROOT, str(body.get("name")), body.get("revision"))
                return dict(build_state(), message="已还原备份并重新读取。")
            sf = sm.SaveFile(folder, BACKUP_ROOT)
            _current(sf, body)
            if action == "backup.delete":
                with storage.writer(sf.dir):
                    sf.backups.delete(str(body.get("name")))
                return dict(build_state(), message="已删除备份。")
            if action not in HANDLERS:
                raise ValueError("未知操作。")
            return HANDLERS[action](sf, body)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


# ----------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "ChillquariumWeb/1.1"

    def log_message(self, fmt, *args):
        pass

    def _respond(self, data, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; object-src 'none'; "
                         "base-uri 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, obj, status=200):
        self._respond(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode(),
                      MIME[".json"], status)

    def _allowed(self, write=False):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get_all("Host") != [host]:
            return False
        if "Origin" in self.headers and self.headers.get_all("Origin") != ["http://" + host]:
            return False
        if write:
            return ("Origin" in self.headers and
                    self.headers.get("X-Editor-Token") == self.server.token)
        return True

    def do_GET(self):
        if not self._allowed():
            return self.send_error(403)
        path = urlparse(self.path).path
        if path == "/api/state":
            try:
                with _WRITE_LOCK:
                    return self._send_json(build_state())
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 400)
        if path == "/api/health":
            return self._send_json({"ok": True})
        if path == "/img/variants.json":
            return self._send_json(ART.info())
        if path.startswith("/img/thumbs/"):
            data = ART.image(path.removeprefix("/img/thumbs/"))
            if data:
                return self._respond(data, MIME[".webp"])
            return self.send_error(404)
        if path == "/":
            path = "/index.html"
        if path not in {"/index.html", "/app.js", "/style.css",
                        "/img/greatwave.webp", "/img/clownfish.png"}:
            return self.send_error(404)
        file = STATIC / path[1:]
        data = file.read_bytes()
        if path == "/index.html":
            data = data.replace(b"__EDITOR_TOKEN__", self.server.token.encode())
        self._respond(data, MIME[file.suffix])

    def do_POST(self):
        if not self._allowed(write=True):
            return self.send_error(403)
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415)
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1:
            return self.send_error(400)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 1024 * 1024:
                return self.send_error(413)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._send_json({"ok": False, "error": "请求格式错误"}, 400)
        route = {"/api/apply": apply_changes, "/api/action": perform_action,
                 "/api/game/launch": _game_launch, "/api/game/path": _game_set_path,
                 "/api/game/pick": _game_pick_path}.get(urlparse(self.path).path)
        if not route:
            return self.send_error(404)
        try:
            if route == _game_pick_path:
                result = route(body)
            else:
                with _WRITE_LOCK:
                    result = route(body)
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        self._send_json(result, 200 if result.get("ok") else 400)


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = False

    def server_bind(self):
        self.token = secrets.token_urlsafe(32)
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(15)
        return sock, addr


def make_server(preferred_port: int = 8765, tries: int = 20):
    """在 127.0.0.1 上绑定端口，返回 (httpd, port)。全部占用时抛 OSError。"""
    for candidate in range(preferred_port, preferred_port + tries):
        try:
            httpd = LocalServer(("127.0.0.1", candidate), Handler)
            return httpd, httpd.server_port
        except OSError:
            continue
    raise OSError("无法绑定本地端口 127.0.0.1:%d 起。" % preferred_port)


def main() -> None:
    parser = argparse.ArgumentParser(description="Chillquarium 存档修改器 · 网页版")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    try:
        httpd, port = make_server(args.port)
    except OSError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)

    url = "http://127.0.0.1:%d/" % port
    print("=" * 56)
    print("  Chillquarium 存档修改器 · 网页版")
    print("  地址：%s" % url)
    print("  存档：%s" % (resolve_save_dir() or "（未找到）"))
    print("  关闭此窗口即停止服务。")
    print("=" * 56)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()