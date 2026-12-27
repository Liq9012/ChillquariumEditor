import http.client
import json
import os
import re
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import save_model as sm
import storage
from fish_art import FishArt
from sample import sample
from web import server


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = sample(self.root / "V7")
        self.backups = self.root / "backups"
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=tmp.name))
        self.enterContext(patch.multiple(
            server, CONFIG_PATH=self.root / "config.json", BACKUP_ROOT=self.backups,
            ART=FishArt(self.root / "fish.zip"), resolve_game_path=lambda: None,
        ))
        self.enterContext(patch.object(sm, "default_save_dir", return_value=self.folder))
        self.running = self.enterContext(patch.object(sm, "is_game_running", return_value=False))
        self.sf = sm.SaveFile(self.folder, self.backups)
        self.rev = self.sf.revision

    def act(self, action, **params):
        return server.perform_action({"action": action, "revision": self.rev, **params})

    def test_stale_delete_and_directory_change(self):
        self.assertTrue(self.act("fish.delete", ids=["0:1"])["ok"])
        self.assertFalse(self.act("fish.delete", ids=["0:2"])["ok"])
        self.assertEqual([x["nickname"] for x in server.build_state()["fish"][:2]], ["B", "C"])
        other = sample(self.root / "other")
        self.assertTrue(self.act("config.save", save_dir=str(other))["ok"])
        self.assertFalse(self.act("fish.delete", ids=["0:2"])["ok"])
        self.assertEqual(storage.snapshot(other), self.sf.original)

    def test_stale_same_size_and_modified_timestamp_restored(self):
        p = self.folder / "globals.save"
        st = p.stat()
        p.write_bytes(p.read_bytes().replace(b"12345", b"54321"))
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertFalse(server.apply_changes(dict(revision=self.rev, mercy_timer=6))["ok"])

    def test_reject_broken_and_unowned(self):
        dest = self.sf.create_backup()
        (dest / "tank_0_objects.save").unlink()
        for name in (dest.name, ".", "not-a-backup"):
            self.assertFalse(self.act("backup.restore", name=name)["ok"])
            self.assertFalse(self.act("backup.delete", name=name)["ok"])
        self.assertEqual(self.sf.original, storage.snapshot(self.folder))

    def test_integrity_and_legacy(self):
        dest = self.sf.create_backup()
        (dest / "globals.save").write_bytes(b"{}")
        self.assertFalse(self.act("backup.restore", name=dest.name)["ok"])
        legacy = self.backups / "20260101_120000"
        shutil.copytree(self.folder, legacy)
        self.assertTrue(self.act("backup.restore", name=legacy.name)["ok"])
        self.assertFalse(self.act("backup.delete", name=legacy.name)["ok"])
        (legacy / "tank_1_objects.save").unlink()
        self.assertFalse(self.act("backup.restore", name=legacy.name)["ok"])
        self.assertEqual(storage.snapshot(self.folder), self.sf.original)

    def test_restore_oldest_at_limit(self):
        store = self.sf.backups
        oldest = store.create(self.sf.original)
        other = store.home / "000-personal"
        other.mkdir()
        for _ in range(49):
            store.create(self.sf.original)
        self.assertTrue(self.act("backup.restore", name=oldest.name)["ok"])
        self.assertTrue(other.exists())
        self.assertTrue(oldest.exists())
        self.assertEqual(len(store.list()), 50)

    def test_restore_when_save_cannot_load(self):
        backup = self.sf.create_backup()
        (self.folder / "globals.save").write_bytes(b"{")
        state = server.build_state()
        self.assertFalse(state["ok"])
        self.assertEqual(state["backups"], 1)
        self.rev = state["revision"]
        self.assertTrue(self.act("backup.restore", name=backup.name)["ok"])
        self.assertEqual(storage.snapshot(self.folder), self.sf.original)

    def test_rollback_on_partial_restore(self):
        backup = self.sf.create_backup()
        self.sf.update_globals(money=99)
        self.sf.update_tank(0, max_num_fishes=42)
        self.sf.save()
        before = storage.snapshot(self.folder)
        atomic = storage.atomic

        def fail_tank(path, data):
            if path.name.startswith("tank_"):
                raise OSError("test")
            return atomic(path, data)

        with patch.object(storage, "atomic", fail_tank), self.assertRaises(OSError):
            self.sf.restore_backup(backup)
        self.assertEqual(storage.snapshot(self.folder), before)

    def test_game_guard(self):
        backup = self.sf.create_backup()
        for state in (True, None):
            self.running.return_value = state
            self.assertFalse(self.act("backup.restore", name=backup.name)["ok"])
            self.assertFalse(self.act("fish.delete", ids=["0:1"])["ok"])
            self.assertFalse(server.apply_changes(dict(revision=self.rev, money="7"))["ok"])
        self.assertEqual(storage.snapshot(self.folder), self.sf.original)

    def test_numeric_limits(self):
        for key, value in (("passive_income", "1e999"), ("money", "NaN"),
                           ("num_packs_opened", "-1"), ("mercy_timer", "-1")):
            self.assertFalse(server.apply_changes({"revision": self.rev, key: value})["ok"])
        for fields in ({"max_num_fishes": "5.5"}, {"water_type": 3}, {"water_type": 1}):
            self.assertFalse(self.act("tank.update", tank=0, fields=fields)["ok"])
        self.assertFalse(self.act("species.set", names=["filename"], mode="remove")["ok"])
        self.assertEqual(storage.snapshot(self.folder), self.sf.original)
        r = server.apply_changes(dict(revision=self.rev, mercy_timer="99"))
        self.assertEqual(r["overview"]["money"], "12345")
        r = server.apply_changes(dict(revision=r["revision"], money="1234567890123456789.01"))
        self.assertEqual(r["overview"]["money"], "123456789012345678901")

    def test_actions(self):
        for action, fields in (
            ("fish.add", dict(base="Betta", tank=0, color=1, count=2)),
            ("fish.batch", dict(ids=["0:1"], fields=dict(color=3))),
            ("fish.adult", dict(ids=["0:2"])),
            ("fish.update", dict(id="0:2", fields=dict(nickname="Test"))),
            ("fish.move", dict(ids=["0:2"], tank=1)),
            ("tank.update", dict(tank=1, fields=dict(nickname="Tank"))),
            ("tank.expand_all", dict(delta=5)),
            ("species.set", dict(names=["Betta"], mode="clear")),
            ("species.unlock_all", {}),
        ):
            result = self.act(action, **fields)
            self.assertTrue(result["ok"], result.get("error"))
            self.rev = result["revision"]
        self.assertEqual(result["meta"]["species_unlocked"], 182)
        self.assertEqual(result["meta"]["fish"], 14)

    def test_http(self):
        httpd, port = server.make_server(0)
        self.addCleanup(httpd.server_close)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(client.close)
        client.request("GET", "/")
        token = re.search(b'editor-token" content="([^"]+)', client.getresponse().read())[1].decode()
        headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}",
                   "X-Editor-Token": token}
        for extra, expected in (({"Host": "invalid"}, 403), ({"Origin": "null"}, 403),
                                ({"X-Editor-Token": ""}, 403), ({"Content-Type": "text/plain"}, 415),
                                ({}, 200)):
            client.request("POST", "/api/apply", json.dumps(dict(revision=self.rev, money="0.01")),
                           headers | extra)
            response = client.getresponse()
            self.assertEqual(response.status, expected)
            response.read()
        self.sf.reload()
        self.assertEqual(self.sf.globals["money"], 1)

    def test_missing_or_invalid_game(self):
        art = server.ART
        art.start(None)
        self.assertEqual(art.info()["images"], {})
        (self.root / "Chillquarium.pck").write_bytes(b"invalid")
        art.start(self.root / "Chillquarium.exe")
        self.assertFalse(art.info()["loading"])
        self.assertFalse(art.image("0_normal.webp"))
        self.assertTrue(server.build_state()["ok"])
