# -*- coding: utf-8 -*-
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import save_model as sm
import species_data as sd

from sample import sample


class SaveModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="chillquarium_test_")
        self.addCleanup(self.tmp.cleanup)
        self.copy_dir = Path(self.tmp.name) / "V7"
        sample(self.copy_dir)
        self.backup_dir = Path(self.tmp.name) / "backups"
        self.sf = self.open()

    def open(self):
        return sm.SaveFile(self.copy_dir, backup_root=self.backup_dir, check_game=False)

    def species(self, name_en):
        return next(s for s in sd.SPECIES if s["name_en"] == name_en)

    def test_load_shape(self):
        self.assertIn(0, self.sf.tank_numbers())
        self.assertGreaterEqual(len(self.sf.tank_numbers()), 7)
        self.assertGreater(self.sf.fish_count(), 0)
        self.assertIsInstance(self.sf.globals["money"], (int, float))
        self.assertIn("Betta", self.sf.stats_species())
        self.assertFalse(self.sf.is_dirty())

    def test_untouched_files_are_byte_identical(self):
        for name in ("globals.save", "tank_0_objects.save"):
            original = (self.copy_dir / name).read_bytes()
            doc = self.sf.globals_doc if name == "globals.save" else self.sf.tank_docs[0]
            self.assertEqual(doc.render_bytes(), original)

    def test_edit_globals(self):
        self.sf.update_globals(money=123456789.0, passive_income=999.5,
                               mercy_timer=20000, rainbow_mercy_timer=20000)
        self.assertTrue(self.sf.is_dirty())
        self.sf.save(create_backup=False)
        self.sf = self.open()
        self.assertEqual(self.sf.globals["money"], 123456789.0)
        self.assertEqual(self.sf.globals["passive_income"], 999.5)
        self.assertEqual(self.sf.globals["mercy_timer"], 20000)
        self.assertEqual(self.sf.globals["rainbow_mercy_timer"], 20000)

    def test_add_move_delete_fish(self):
        n0 = self.sf.fish_count(0)
        n2 = self.sf.fish_count(2)
        betta = self.species("Betta")
        self.sf.update_tank(0, max_num_fishes=float(n0 + 10))
        self.sf.add_fish(0, betta, color=0, count=5, level=1, xp=0, nickname="批量测试")
        self.assertEqual(self.sf.fish_count(0), n0 + 5)
        self.sf.save(create_backup=False)

        self.sf = self.open()
        refs = [r for r in self.sf.iter_fish() if r.tank == 0][:2]
        self.sf.update_tank(2, max_num_fishes=float(n2 + 2))
        self.assertEqual(self.sf.move_fish(refs, 2), 2)
        self.sf.save(create_backup=False)

        self.sf = self.open()
        self.assertEqual(self.sf.fish_count(0), n0 + 3)
        self.assertEqual(self.sf.fish_count(2), n2 + 2)
        victims = [r for r in self.sf.iter_fish() if r.tank == 2][:3]
        self.assertEqual(self.sf.delete_fish(victims), 3)
        self.sf.save(create_backup=False)

        self.sf = self.open()
        self.assertEqual(self.sf.fish_count(2), n2 - 1)

    def test_edit_fish_fields(self):
        ref = self.sf.iter_fish()[0]
        ref.update(level=2, xp=1000000, nickname="测试鱼_唯一", color=3,
                   alt_painted_color=-1.0)
        self.sf.save(create_backup=False)
        self.sf = self.open()
        found = [r for r in self.sf.iter_fish() if r.obj.get("nickname") == "测试鱼_唯一"]
        self.assertEqual(len(found), 1)
        obj = found[0].obj
        self.assertEqual(obj["level"], 2)
        self.assertEqual(obj["xp"], 1000000)
        self.assertEqual(obj["color"], 3)

    def test_variants_and_missing_species_registration(self):
        self.sf.set_variants("Betta", [-1, 0, 1, 2, 3])
        self.sf.save(create_backup=False)
        self.sf = self.open()
        self.assertEqual(self.sf.get_variants("Betta"), [-1, 0, 1, 2, 3])

        n0 = self.sf.fish_count(0)
        self.sf.update_tank(0, max_num_fishes=float(n0 + 1))
        arapaima = self.species("Arapaima")
        self.assertNotIn("Arapaima", self.sf.stats_species())
        self.sf.add_fish(0, arapaima, color=0, count=1)
        self.sf.save(create_backup=False)
        self.sf = self.open()
        self.assertIn("Arapaima", self.sf.stats_species())
        self.assertEqual(self.sf.get_variants("Arapaima"), [-1, 0, 1, 2, 3])

    def test_tank_and_food_settings(self):
        self.sf.set_tank_nickname(0, "测试缸")
        self.sf.update_tank(0, pebbles="Gold", lamp_color="11223344",
                            lamp_energy=2.5, water_type=1.0, lamp_rainbow=True)
        self.sf.set_food_level(3)
        self.sf.save(create_backup=False)
        self.sf = self.open()
        self.assertEqual(self.sf.tank_nickname(0), "测试缸")
        tank = self.sf.tank_obj(0)
        self.assertEqual(tank["pebbles"], "Gold")
        self.assertEqual(tank["lamp_color"], "11223344")
        self.assertEqual(tank["lamp_energy"], 2.5)
        self.assertEqual(tank["water_type"], 1.0)
        self.assertTrue(tank["lamp_rainbow"])
        self.assertEqual(self.sf.stats["food_level"], 3)
        self.assertEqual(self.sf.misc["food_level"], 3)

    def test_backup_and_restore(self):
        original = self.sf.globals["money"]
        backup = self.sf.create_backup()
        self.assertTrue(backup.is_dir())
        self.sf.update_globals(money=42.0)
        self.sf.save(create_backup=False)
        self.assertEqual(self.sf.globals["money"], 42.0)
        self.sf.restore_backup(backup)
        self.assertEqual(self.sf.globals["money"], original)
        self.assertGreaterEqual(len(self.sf.list_backups()), 1)

    def test_validation_and_conflict(self):
        ref = self.sf.iter_fish()[0]
        ref.update(color=9, level=0, xp=-1)
        errs = self.sf.validate()
        self.assertTrue(any("颜色" in e for e in errs))
        self.assertTrue(any("等级" in e for e in errs))
        self.assertTrue(any("XP" in e for e in errs))
        with self.assertRaises(sm.ValidationError):
            self.sf.save()

        self.sf = self.open()
        self.sf.update_globals(money=1.0)
        with open(self.copy_dir / "globals.save", "ab") as f:
            f.write(b"\n")
        with self.assertRaises(sm.SaveConflictError):
            self.sf.save(create_backup=False)


if __name__ == "__main__":
    unittest.main()
