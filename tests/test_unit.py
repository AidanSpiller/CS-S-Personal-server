"""python3 -m unittest discover -s tests   (no server needed)"""
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from surfkit import backup, config, issues, maps, mods, ops, selfupdate, server  # noqa: E402
from surfkit.util import SurfError, sha256  # noqa: E402


def cfg(tmp, **kw):
    c = config.Config({"ROOT": f"{tmp}/root", "STATE": f"{tmp}/state", "RCON_PASSWORD": "x", "JOIN_PASSWORD": "y", **kw})
    for p in (c.state, c.maps, c.sm / "logs", c.sm / "data", c.sm / "configs", c.game / "cfg"):
        p.mkdir(parents=True, exist_ok=True)
    return c


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.c = cfg(t.name)


class Settings(Base):
    def test_round_trip_keeps_comments_and_odd_characters(self):
        with mock.patch.object(config, "CONF", Path(self.c.state) / "surf.conf"):
            config.CONF.write_text("# note\nHOSTNAME='A'\nPORT=27016\n")
            config.Config.load().set(HOSTNAME="It's $HOME \"x\" #1", NEW="1")
            c = config.Config.load()
            self.assertEqual(c["HOSTNAME"], "It's $HOME \"x\" #1")
            self.assertEqual(c.port, 27016)
            self.assertIn("# note", config.CONF.read_text())

    def test_hostname_cannot_inject_console_commands(self):
        c = config.Config({**self.c.values, "HOSTNAME": 'x"; quit\nrcon_password hacked'})
        (c.maps / "surf_beginner.bsp").touch()
        server.prepare(c)
        lines = (c.game / "cfg/server.cfg").read_text().splitlines()
        self.assertIn('hostname "x quitrcon_password hacked"', lines)

    def test_password(self):
        h = ops.hash_password("correct horse")
        self.assertTrue(ops.check_password("correct horse", h))
        self.assertFalse(ops.check_password("wrong", h))
        self.assertFalse(ops.check_password("x", "garbage"))


class StartMap(Base):
    def setUp(self):
        super().setUp()
        for m in ("surf_beginner", "surf_bad"):
            (self.c.maps / f"{m}.bsp").touch()
        (self.c.sm / "data/surf_lastmap.txt").write_text("surf_bad\n")

    def test_returns_to_last_map(self):
        server.event(self.c, "crash", map="surf_bad")
        self.assertEqual(server.prepare(self.c), "surf_bad")

    def test_gives_up_on_a_map_after_three_crashes(self):
        for _ in range(3):
            server.event(self.c, "crash", map="surf_bad")
        self.assertEqual(server.prepare(self.c), "surf_beginner")

    def test_crash_before_the_log_exists_still_counts_for_the_map(self):
        with mock.patch.dict("os.environ", {"SERVICE_RESULT": "signal", "EXIT_CODE": "killed", "EXIT_STATUS": "SEGV"}):
            server.exited(self.c)
        self.assertEqual(server.recent_crashes(self.c, "surf_bad"), 1)

    def test_requested_stop_is_not_a_crash(self):
        with mock.patch.dict("os.environ", {"SERVICE_RESULT": "signal", "MAINPID": ""}), \
                mock.patch.object(server, "rcon", side_effect=server.RconError("down")):
            server.quit_server(self.c)
            server.exited(self.c)
        self.assertEqual(server.events(self.c, 0), [])

    def test_old_crashes_do_not_count(self):
        with mock.patch("time.time", return_value=time.time() - 3600):
            for _ in range(5):
                server.event(self.c, "crash", map="surf_bad")
        self.assertEqual(server.prepare(self.c), "surf_bad")


class Zones(Base):
    COLS = "`map`, `type`, `track`, `data`"

    def setUp(self):
        super().setUp()
        import sqlite3
        self.c.db.parent.mkdir(parents=True)
        db = sqlite3.connect(self.c.db)
        db.execute("CREATE TABLE mapzones (map TEXT, type INT, corner1_x, corner1_y, corner1_z, corner2_x, corner2_y, corner2_z, "
                   "destination_x, destination_y, destination_z, track INT, flags, data INT, speedlimit, form, target)")
        db.execute("CREATE TABLE maptiers (map TEXT, tier INT)")
        db.execute("INSERT INTO mapzones (map, type, track, data) VALUES ('surf_mine', 0, 0, 0)")
        db.commit()
        db.close()
        rows = [("surf_new", 0), ("surf_new", 1), ("surf_mine", 0), ("surf_mine", 1), ("surf_mesa", 0)]
        (self.c.state / "surfzones.sql").write_text("".join(
            f"INSERT INTO `mapzones` ({self.COLS}) VALUES ('{m}', {t}, 0, 0);\n" for m, t in rows))
        (self.c.maps / "surf_new.bsp").touch()

    def rows(self, name):
        import sqlite3
        db = sqlite3.connect(self.c.db)
        try:
            return db.execute("SELECT COUNT(*) FROM mapzones WHERE map=?", (name,)).fetchone()[0]
        finally:
            db.close()

    def test_start_adds_bundled_zones_and_keeps_your_own(self):
        server.prepare(self.c)
        self.assertTrue(maps.zone_info(self.c)["surf_new"]["zoned"])
        self.assertEqual(self.rows("surf_mine"), 1)
        server.prepare(self.c)
        self.assertEqual(self.rows("surf_new"), 2)

    def test_a_map_comes_from_one_file_only(self):
        maps.import_zones(self.c)
        extra = sum(l.startswith("INSERT") and "'surf_mesa'" in l for l in (maps.APP / "server/zones/extra_zones.sql").read_text().splitlines())
        self.assertEqual(self.rows("surf_mesa"), extra)
        self.assertIn("surf_new", maps.bundled(self.c))

    def test_a_broken_database_does_not_stop_the_start(self):
        self.c.db.write_bytes(b"not a database" * 100)
        self.assertEqual(server.prepare(self.c), "surf_new")
        self.assertEqual([e["kind"] for e in server.events(self.c, 0)], ["zones-failed"])
        self.assertIn("Bundled timer zones could not be added at start", [i["title"] for i in issues.collect(self.c, None, {})])


class Deploy(Base):
    def stage(self, files):
        d = Path(tempfile.mkdtemp(dir=self.c.state))
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text)
        return d

    def read(self, rel):
        return (self.c.game / rel).read_text()

    def test_edited_configs_survive_and_plugins_are_replaced(self):
        conf, plug, ours = "addons/sourcemod/configs/a.cfg", "addons/sourcemod/plugins/p.smx", "cfg/surf/overrides.cfg"
        mods.deploy(self.c, self.stage({conf: "v1", plug: "v1", ours: "v1", "addons/old.txt": "x"}))
        for rel in (conf, plug, ours):
            (self.c.game / rel).write_text("mine")
        mods.deploy(self.c, self.stage({conf: "v2", plug: "v2", ours: "v2"}))
        self.assertEqual([self.read(conf), self.read(conf + ".new"), self.read(plug), self.read(ours)], ["mine", "v2", "v2", "v2"])
        self.assertFalse((self.c.game / "addons/old.txt").exists())

    def test_untouched_config_is_updated(self):
        rel = "addons/sourcemod/configs/a.cfg"
        mods.deploy(self.c, self.stage({rel: "v1"}))
        mods.deploy(self.c, self.stage({rel: "v2"}))
        self.assertEqual(self.read(rel), "v2")

    def test_vendored_files_match_their_checksums(self):
        for v in mods.versions().values():
            if "vendor" in v:
                self.assertEqual(sha256(config.APP / "vendor" / v["vendor"]), v["sha256"])

    def test_our_gamedata_replaces_the_timers_whole_file(self):
        """server/gamedata overwrites the timer's file, so it must keep every key the timer looks up."""
        import re
        import tarfile
        keys = lambda text: set(re.findall(r'^\s*"([^"]+)"\s*$', text, re.M))
        with tarfile.open(config.APP / "vendor" / mods.versions()["surftimer"]["vendor"]) as t:
            for ours in (config.APP / "server/gamedata").glob("*.txt"):
                member = next(m for m in t.getmembers() if m.name.endswith("/addons/sourcemod/gamedata/" + ours.name))
                text = ours.read_text()
                self.assertEqual(text.count("{"), text.count("}"), ours.name)
                self.assertEqual(keys(text), keys(t.extractfile(member).read().decode()), ours.name)


class Problems(Base):
    def log(self, *lines):
        at = datetime.now().strftime("%m/%d/%Y - %H:%M:%S")
        return "\n".join(f"L {at}: {l}" for l in lines)

    def test_groups_repeats_and_names_the_plugin(self):
        found = issues.sourcemod_errors(self.log(
            "SourceMod error session started", 'Info (map "surf_x") (file "y")',
            "[SM] Exception reported: Client 4 is not in game", "[SM] Blaming: foo.smx", "[SM] Call stack trace:", "[SM]   [0] GetClientName",
            "[SM] Exception reported: Client 9 is not in game", "[SM] Blaming: foo.smx",
            "[bar.smx] Failed to get address for X"))
        self.assertEqual([(i["title"], i["count"]) for i in found], [("foo.smx reported an error", 2), ("bar.smx reported an error", 1)])
        self.assertIn("GetClientName", found[0]["where"])
        self.assertIn("update", found[1]["hint"].lower())

    def test_dismissed_problem_returns_only_if_it_happens_again(self):
        f = self.c.sm / "logs/errors_1.log"
        f.write_text(self.log("[bar.smx] broke"))
        with mock.patch.object(issues, "live", return_value=[]):
            first = issues.collect(self.c, None, {})
            issues.dismiss(self.c, first[0]["id"])
            self.assertEqual(issues.collect(self.c, None, {}), [])
            with mock.patch.object(issues, "from_logs", return_value=[{**first[0], "last": time.time() + 5}]):
                self.assertEqual(len(issues.collect(self.c, None, {})), 1)

    def live(self, remote, **st):
        base = {"map": "surf_a", "plugin": True, "timer": True, "start": True, "end": True, "uptime": 60, "timelimit": 0, "broken": ""}
        with mock.patch.object(issues, "_cached", side_effect=lambda key, seconds, fn: remote if key == "fastdl" else None):
            return [i["title"] for i in issues.live(self.c, {**base, **st}, {"ActiveState": "active"})]

    def test_restart_is_not_a_problem_but_a_hang_is(self):
        def titles(state, seconds_ago):
            started = str(int((time.monotonic() - seconds_ago) * 1e6))
            with mock.patch.object(issues, "_cached", return_value=None), mock.patch.object(issues, "_last_answer", 0.0):
                return [i["title"] for i in issues.live(self.c, None, {"ActiveState": state, "ActiveEnterTimestampMonotonic": started})]
        self.assertEqual(titles("deactivating", 500), [])
        self.assertEqual(titles("active", 20), [])
        self.assertEqual(titles("active", 90), ["The server is not answering"])
        self.assertEqual(titles("failed", 5), ["The server is stopped"])
        self.assertEqual(titles("inactive", 5), ["The server is stopped"])

    def test_unreachable_internet_does_not_hold_up_the_panel(self):
        def slow():
            time.sleep(0.5)
            raise OSError("offline")
        with mock.patch.object(issues, "BACKGROUND", True), mock.patch.dict(issues._slow, clear=True):
            t = time.time()
            self.assertIsNone(issues._cached("k", 60, slow))
            self.assertIsNone(issues._cached("k", 60, slow))
            self.assertLess(time.time() - t, 0.3)
            time.sleep(0.8)
            self.assertIsInstance(issues._cached("k", 60, slow), OSError)
        self.assertEqual(self.live(OSError("offline")), ["Could not check the FastDL repo"])

    def test_live_checks(self):
        self.assertEqual(self.live({"surf_a": 1}), [])
        self.assertEqual(self.live({}), ["surf_a is not on FastDL"])
        self.assertEqual(self.live({"surf_A": 1}), ["Map name differs from FastDL"])
        self.assertEqual(self.live({"surf_a": 1}, start=False), ["surf_a has no timer zones"])
        self.assertEqual(self.live({"surf_a": 1}, start=False, uptime=3), [])
        self.assertEqual(self.live({"surf_a": 1}, broken="x.smx"), ["Some plugins failed to load"])
        self.assertEqual(self.live({"surf_a": 1}, timelimit=30), ["A time limit is active"])


class Console(Base):
    STATUS = ('hostname: x\nversion : 11003710/24 11003710 secure\nudp/ip  : ?.?.?.?:?  (public IP from Steam: 1.2.3.4)\nsteamid : [A:1:1:1] (9)\n'
              'map     : surf_a at: 0 x, 0 y, 0 z\ntags    : alltalk\nplayers : 0 humans, 1 bots (24 max)\nedicts  : 342 used of 2048 max\n'
              '# userid name                uniqueid\n#      2 "!replay"           BOT\n\nrcon from "127.0.0.1:5": command "status"\n')

    def test_hides_our_own_checks_only(self):
        keep = 'Client "a" connected (1.2.3.4:27005).\nrcon from "127.0.0.1:5": command "sm_settier 2"\nmap change\n'
        self.c.console.write_text(keep + self.STATUS + '{"t":"map","map":"surf_a"}\nrcon from "127.0.0.1:5": command "surf_status"\n')
        text, position, reset = server.console_since(self.c, -1)
        self.assertEqual(text.strip(), keep.strip())
        self.assertEqual((position, reset), (self.c.console.stat().st_size, True))

    def test_half_written_lines_wait(self):
        self.c.console.write_text('one\nrcon from "127.0.0')
        text, position, _ = server.console_since(self.c, 0)
        self.assertEqual((text, position), ("one\n", 4))
        self.c.console.write_text('one\nrcon from "127.0.0.1:5": command "surf_status"\ntwo\n')
        self.assertEqual(server.console_since(self.c, position)[0], "two\n")

    def test_starts_over_when_the_log_was_replaced(self):
        self.c.console.write_text("new\n")
        self.assertEqual(server.console_since(self.c, 5000), ("new\n", 4, True))


class Names(Base):
    def test_steam_ids(self):
        for text in ("STEAM_1:1:23", "[U:1:47]", "76561197960265775", "https://steamcommunity.com/profiles/76561197960265775/"):
            self.assertEqual(ops.steam2(text), "STEAM_0:1:23")
        with self.assertRaises(SurfError):
            ops.steam2('x" "99:z')

    def test_bad_map_names_never_reach_the_network(self):
        for bad in ("../x", "a b", "", "x;quit", "/etc/passwd"):
            with self.assertRaises(SurfError), mock.patch.object(maps, "open_url", side_effect=AssertionError):
                maps.install(self.c, bad)

    def test_restore_rejects_paths(self):
        with self.assertRaises(SurfError):
            backup.restore(self.c, "../data-x.tar.gz")


class FastDL(Base):
    def setUp(self):
        super().setUp()
        maps._tree.update(at=0, key=None, files=None)

    def respond(self, answers):
        """open_url stand-in: answers[url] is a dict (sent as JSON) or an HTTP error code."""
        import io
        import json
        import urllib.error

        def fake(url, *a, **kw):
            got = answers.get(url, 404)
            if isinstance(got, int):
                raise urllib.error.HTTPError(url, got, "x", {}, None)
            return io.BytesIO(json.dumps(got).encode())
        return mock.patch.object(maps, "open_url", side_effect=fake)

    def test_reads_the_index(self):
        url = self.c["FASTDL_URL"] + "/index.json"
        with self.respond({url: {"files": {"maps/surf_a.bsp.bz2": 5, "sound/x.wav.bz2": 1}}}):
            self.assertEqual(maps.fastdl_maps(self.c), {"surf_a": 5})

    def test_falls_back_to_github_until_the_index_exists(self):
        api = f"https://api.github.com/repos/{self.c['FASTDL_REPO']}/git/trees/HEAD?recursive=1"
        with self.respond({api: {"tree": [{"type": "blob", "path": "cstrike/maps/surf_b.bsp.bz2", "size": 7}]}}):
            self.assertEqual(maps.fastdl_maps(self.c), {"surf_b": 7})

    def test_no_repo_and_no_index_is_an_error(self):
        c = config.Config({**self.c.values, "FASTDL_REPO": "", "FASTDL_URL": "https://example.com/fastdl"})
        with self.respond({}), self.assertRaises(SurfError):
            maps.fastdl_maps(c)

    def test_other_errors_do_not_fall_back(self):
        with self.respond({self.c["FASTDL_URL"] + "/index.json": 500}), self.assertRaises(SurfError):
            maps.fastdl_maps(self.c)

    def test_writing_the_index(self):
        import json
        root = Path(self.c.state) / "repo"
        (root / "cstrike/maps").mkdir(parents=True)
        (root / "cstrike/maps/surf_a.bsp.bz2").write_bytes(b"abc")
        (root / "cstrike/.hidden").write_bytes(b"x")
        ops.fastdl_index(root)
        data = json.loads((root / "cstrike/index.json").read_text())
        self.assertEqual(data, {"files": {"maps/surf_a.bsp.bz2": 3}})
        ops.fastdl_index(root)      # does not list itself
        self.assertEqual(json.loads((root / "cstrike/index.json").read_text()), data)


class SelfUpdate(Base):
    OLD, NEW = "a" * 40, "b" * 40

    def setUp(self):
        super().setUp()
        self.app = Path(self.c.state) / "app"
        self.app.mkdir()
        self.c.root.mkdir(parents=True, exist_ok=True)
        patch = mock.patch.object(selfupdate, "HOME", self.c.root)
        patch.start()
        self.addCleanup(patch.stop)

    def installed(self, **v):
        import json
        (self.app / "version.json").write_text(json.dumps(v))

    def github(self, head=NEW, status="ahead"):
        """GitHub stand-in: head of main, and how it compares with OLD. None = not found."""
        import urllib.error

        def fake(url):
            if url.endswith("/commits/main"):
                return {"sha": head, "commit": {"message": "Add a thing\n\nmore", "committer": {"date": "2026-12-16"}}}
            if status is None:
                raise urllib.error.HTTPError(url, 404, "x", {}, None)
            return {"status": status, "ahead_by": 3}
        return mock.patch.object(selfupdate, "_get", side_effect=fake)

    def test_states(self):
        self.assertEqual(selfupdate.check(self.app)["state"], "unknown")
        self.installed(commit=self.OLD, local_changes=True)
        self.assertEqual(selfupdate.check(self.app)["state"], "local")
        self.installed(commit=self.OLD)
        with self.github(head=self.OLD):
            self.assertEqual(selfupdate.check(self.app)["state"], "current")
        with self.github():
            info = selfupdate.check(self.app)
            self.assertEqual((info["state"], info["latest"], info["behind"], info["title"]), ("available", self.NEW, 3, "Add a thing"))
        for status in ("behind", "diverged", None):     # a newer or other branch, or commits that never reached GitHub
            with self.github(status=status):
                self.assertEqual(selfupdate.check(self.app)["state"], "local")

    def test_needs_root(self):
        with mock.patch("os.geteuid", return_value=1000), self.assertRaises(SurfError):
            selfupdate.run(self.c)

    def run_update(self, players=0, install_code=0, force=False):
        import io
        import tarfile
        archive = Path(self.c.state) / "src.tar.gz"
        with tarfile.open(archive, "w:gz") as t:
            data = b"#!/bin/bash\n"
            info = tarfile.TarInfo("CS-S-Personal-server-x/install.sh")
            info.size, info.mode = len(data), 0o755
            t.addfile(info, io.BytesIO(data))
        calls = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw["env"].get("SURF_COMMIT")))
            return mock.Mock(returncode=install_code)
        with self.github(), mock.patch("os.geteuid", return_value=0), \
                mock.patch.object(selfupdate, "installed", return_value={"commit": self.OLD}), \
                mock.patch.object(selfupdate, "_players", return_value=players), \
                mock.patch.object(selfupdate, "download", side_effect=lambda url, dest, **kw: __import__("shutil").copy(archive, dest)), \
                mock.patch.object(selfupdate.subprocess, "run", side_effect=fake_run):
            try:
                selfupdate.run(self.c, force=force)
            except SurfError:
                pass
        self.assertFalse((self.c.root / "update-work").exists())
        return selfupdate.last(), calls

    def test_installs_the_newest_version(self):
        done, calls = self.run_update()
        self.assertEqual((done["state"], done["commit"]), ("updated", self.NEW))
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][0][1].endswith("install.sh"))
        self.assertEqual(calls[0][1], self.NEW)

    def test_waits_for_players(self):
        done, calls = self.run_update(players=2)
        self.assertEqual((done["state"], calls), ("postponed", []))
        done, calls = self.run_update(players=2, force=True)
        self.assertEqual(done["state"], "updated")

    def test_a_failed_install_is_reported(self):
        done, _ = self.run_update(install_code=1)
        self.assertEqual(done["state"], "failed")
        self.assertIn("install.sh", done["message"])
        titles = [i["title"] for i in issues.live(self.c, None, {"ActiveState": "inactive"})]
        self.assertIn("The automatic update did not work", titles)


if __name__ == "__main__":
    unittest.main()
