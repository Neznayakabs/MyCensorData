"""Use only synthetic byte strings. Tests never read the owner's tracks."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import build_library as lib


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=lib.ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tracks = self.root / "tracks"
        self.tracks.mkdir()

    def add(self, name, contents=b"fixture"):
        path = self.tracks / name
        path.write_bytes(contents)
        return path

    def read(self, name="list_v2.json"):
        return json.loads((self.root / name).read_bytes())

    def test_empty(self):
        self.add(".gitkeep", b"")
        self.assertEqual(lib.generate(self.root), 0)
        self.assertEqual(self.read("library.json"), {"version": 1, "tracks": []})
        self.assertEqual(self.read()["libraryVersion"], 1)
        self.assertEqual(self.read()["sources"][0]["tracksStorages"][0]["tracks"], {})
        lib.generate(self.root, check=True, repository="owner/repo")

    def test_hosted(self):
        self.add("77.mp3")
        self.add("76__Автор - Тема.M4A")
        self.add("Группа - Демо - 2.flac")
        lib.generate(self.root, repository="owner/repo")
        data = self.read()
        source = data["sources"][0]
        self.assertEqual(source["tracks"]["77"], {})
        self.assertEqual(source["tracks"]["76"], {"title":"Тема", "artists":[{"name":"Автор"}]})
        storage = source["tracksStorages"][0]
        self.assertEqual(storage["trackIds"], [])
        self.assertEqual(storage["urlTemplate"].split("/")[-1], "%%.mp3")
        item = storage["tracks"]["76"]
        self.assertEqual(item["file"], "tracks/76__Автор - Тема.M4A")
        self.assertTrue(item["url"].startswith("https://raw.githubusercontent.com/owner/repo/refs/heads/main/tracks/76__%D0"))
        self.assertIn("%20-%20", item["url"])
        self.assertEqual(item["v"], hashlib.sha256(b"fixture").hexdigest())
        self.assertEqual(data["namedTracks"][0]["title"], "Демо - 2")
        self.assertEqual(self.read("library.json")["tracks"][-1], data["namedTracks"][0])
        self.assertIn("Автор", (self.root / "TRACKS.md").read_text(encoding="utf-8"))

    def test_local_update_and_delete(self):
        item = self.add("123.wav")
        lib.generate(self.root)
        def entry():
            return self.read()["sources"][0]["tracksStorages"][0]["tracks"]["123"]
        self.assertEqual(entry()["url"], "tracks/123.wav")
        old = entry()["v"]
        item.write_bytes(b"second")
        with self.assertRaises(ValueError):
            lib.generate(self.root, check=True)
        self.assertEqual(entry()["v"], old)
        lib.generate(self.root)
        self.assertNotEqual(entry()["v"], old)
        item.unlink()
        self.assertEqual(lib.generate(self.root), 0)

    def test_bad_filenames(self):
        for name in ("bad.wav", "012.mp3", "0.flac", "file.m3u", "123.txt", "foo__a - b.aac",
                     "11__a - .aac", "23__A - b?.mp3", "../ab - cd.wav", "A - x#1.wav",
                     "A - file%20.wav", "A - file\n2.wav", ".1 - track.mp3"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                lib.describe(name)

    def test_duplicate_number(self):
        self.add("7.wav")
        self.add("7__A - B.mp3")
        with self.assertRaises(ValueError):
            lib.generate(self.root)

    def test_duplicate_name(self):
        self.add("A - B.mp3")
        self.add("a - b.wav")
        with self.assertRaises(ValueError):
            lib.generate(self.root)

    def test_no_links_and_no_subdirectories(self):
        (self.tracks / "1.wav").symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            lib.generate(self.root)
        (self.tracks / "1.wav").unlink()
        (self.tracks / "sub").mkdir()
        with self.assertRaises(ValueError):
            lib.generate(self.root)

    def test_reject_empty_and_lfs(self):
        for contents in (b"", lib.LFS_PREFIX + b"v1"):
            self.add("1.mp3", contents)
            with self.assertRaises(ValueError):
                lib.generate(self.root)

    def test_limits_and_old_files(self):
        lib.generate(self.root)
        state = self.read()
        self.add("12.aiff")
        for field in ("MAX_TRACKS","MAX_ITEM","MAX_JSON"):
            with patch.object(lib, field, 0), self.assertRaises(ValueError):
                lib.generate(self.root)
            self.assertEqual(state, self.read())

    def test_reject_repository_url(self):
        with self.assertRaises(ValueError):
            lib.generate(self.root, repository="https://example.invalid")


if __name__ == "__main__":
    unittest.main()
