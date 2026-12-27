# -*- coding: utf-8 -*-
import collections
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import species_data as sd


class SpeciesDataTests(unittest.TestCase):
    def test_species_count_and_sets(self):
        self.assertEqual(len(sd.SPECIES), 182)
        sets = collections.Counter(s["set"] for s in sd.SPECIES)
        self.assertEqual(sorted(sets), list(range(7)))
        self.assertTrue(all(n == 26 for n in sets.values()), sets)

    def test_rarity_and_color_tables(self):
        self.assertEqual(sd.RARITY_ZH, ["普通", "稀有", "史诗", "传说", "神话"])
        self.assertEqual(len(sd.COLOR_ZH), 4)
        self.assertTrue(all(0 <= s["rarity"] <= 4 for s in sd.SPECIES))

    def test_names_and_file_bases_unique(self):
        zh = [s["name_zh"] for s in sd.SPECIES]
        en = [s["name_en"] for s in sd.SPECIES]
        base = [s["file_base"] for s in sd.SPECIES]
        self.assertEqual(len(zh), len(set(zh)))
        self.assertEqual(len(en), len(set(en)))
        self.assertEqual(len(base), len(set(base)))

    def test_known_species(self):
        by_en = {s["name_en"]: s for s in sd.SPECIES}
        self.assertIn("Betta", by_en)
        self.assertIn("Goldfish", by_en)
        self.assertIn("Blue Grass Guppy", by_en)
        self.assertEqual(by_en["Betta"]["set"], 0)


if __name__ == "__main__":
    unittest.main()
