"""Open a finished build here or on another computer. Real rsync, with stand-ins for SSH and systemd."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]

# "ssh DEVICE COMMAND" runs the command here, with the other computer's home folder.
SSH = """#!/bin/sh
while [ "${1#-}" != "$1" ]; do [ "$1" = -l ] || [ "$1" = -o ] && shift; shift; done
[ "$1" = asleep ] && { echo "ssh: connect to host asleep port 22: No route to host" >&2; exit 255; }
shift
echo "Welcome to the other computer"  >&2
HOME="$OTHER_HOME" exec sh -c "$*"
"""

SYSTEMD_RUN = (
    """#!PYTHON
import json, os, subprocess, sys
own, command = sys.argv[1:sys.argv.index("--")], sys.argv[sys.argv.index("--") + 1:]
get = lambda key: next(a.split("=", 1)[1] for a in own if a.startswith(key + "="))
env = dict(os.environ, **dict(a.split("=", 2)[1:] for a in own if a.startswith("--setenv=")))
log = next(a for a in own if a.startswith("--property=StandardOutput=")).split("truncate:")[1]
with open(log, "wb") as out:
    game = subprocess.Popen(command[:1] + [c.replace("$$", "$") for c in command[1:]], cwd=get("--working-directory"),
                            env=env, stdout=out, stderr=out, start_new_session=True)
os.makedirs(os.environ["UNITS"], exist_ok=True)
code = None
try:
    code = game.wait(0.2)
except subprocess.TimeoutExpired:
    pass
with open(os.environ["UNITS"] + "/" + get("--unit"), "w") as file:
    json.dump({"pid": game.pid, "code": code}, file)
"""
).replace("PYTHON", sys.executable)

SYSTEMCTL = (
    """#!PYTHON
import json, os, signal, sys
args = sys.argv[2:]
if args == ["--version"]:
    print("systemd 263")
elif args == ["show-environment"]:
    print("PATH=/usr/bin" if os.environ.get("NO_DESKTOP") else "WAYLAND_DISPLAY=wayland-1")
else:
    path = os.environ["UNITS"] + "/" + args[1]
    unit = json.load(open(path)) if os.path.exists(path) else {"pid": 0, "code": 0}
    if args[0] == "show":
        try:
            alive = unit["code"] is None and open("/proc/%d/stat" % unit["pid"]).read().split()[2] != "Z"
        except OSError:
            alive = False
        print("ActiveState=" + ("active" if alive else "failed" if unit["code"] else "inactive"))
        print("ExecMainStatus=%d" % (unit["code"] or 0))
    elif args[0] == "stop" and unit["pid"]:
        os.kill(unit["pid"], signal.SIGTERM)
        import time; time.sleep(0.2)
        json.dump({"pid": 0, "code": 143}, open(path, "w"))  # As Unreal does when asked to close.
    elif args[0] == "reset-failed" and os.path.exists(path):
        os.unlink(path)
"""
).replace("PYTHON", sys.executable)


@unittest.skipUnless(sys.platform == "linux" and shutil.which("rsync"), "Linux with rsync")
class Play(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        tools = self.tmp / "tools"
        tools.mkdir()
        for name, text in {"ssh": SSH, "systemd-run": SYSTEMD_RUN, "systemctl": SYSTEMCTL}.items():
            (tools / name).write_text(text)
            (tools / name).chmod(0o700)
        for name in ("here", "there"):
            (self.tmp / name).mkdir()
        self.env = {
            **os.environ,
            "HOME": str(self.tmp / "here"),
            "OTHER_HOME": str(self.tmp / "there"),
            "UNITS": str(self.tmp / "units"),
            "PATH": f"{tools}:{os.environ['PATH']}",
        }
        self.build = self.tmp / "out" / "My Game"
        (self.build / "data").mkdir(parents=True)
        self.program("sleep 30")
        (self.build / "data/level one.pak").write_text("one")
        self.addCleanup(self.close)
        self.there = self.tmp / "there/.local/share/playrelay/builds/game"

    def close(self):
        for args in (("--stop", "game"), ("--stop", "game", "--on", "sofa")):
            self.run_cli("builds", *args)

    def program(self, does):
        path = self.build / "Game.sh"
        path.write_text(f'#!/bin/sh\necho "$PWD|$MODE|$*" > played\n{does}\n')
        path.chmod(0o755)

    def run_cli(self, *args, **env):
        run = subprocess.run(
            [sys.executable, "-B", "-m", "playrelay", *map(str, args)],
            cwd=ROOT,
            env={**self.env, **env},
            capture_output=True,
            text=True,
            timeout=60,
        )
        return run.returncode, json.loads(run.stdout) if run.stdout else json.loads(
            run.stderr.splitlines()[-1]
        )

    def opened(self, *args, **env):
        code, result = self.run_cli("play", self.build, "--wait", 1, *args, **env)
        self.assertEqual((code, result.get("state")), (0, "open"), result)
        return result

    def refused(self, code, *args, **env):
        status, result = self.run_cli(*args, **env)
        self.assertEqual((status, result.get("error", {}).get("code")), (1, code), result)
        return result["error"]

    def test_opens_in_place_with_the_users_own_choices(self):
        result = self.opened("--env", "MODE=dark", "--", "-ResX=1920", "$HOME and spaces")
        self.assertEqual(result["root"], str(self.build))
        played = (self.build / "played").read_text().strip()
        self.assertEqual(played, f"{self.build}|dark|-ResX=1920 $HOME and spaces")
        self.refused("already_open", "play", self.build)
        self.assertEqual(self.run_cli("builds", "--stop", "game")[1]["state"], "closed")
        self.assertEqual(self.run_cli("builds")[1]["builds"][0]["copied"], False)
        self.run_cli("builds", "--remove", "game")
        self.assertTrue((self.build / "Game.sh").exists(), "removed a build it never copied")

    def test_sends_a_build_and_keeps_what_the_player_made(self):
        result = self.opened("--on", "sofa")
        self.assertEqual((result["device"], result["root"]), ("sofa", str(self.there)))
        self.assertEqual((self.there / "played").read_text().split("|")[0], str(self.there))
        self.refused("already_open", "play", self.build, "--on", "sofa")
        self.run_cli("builds", "--on", "sofa", "--stop", "game")
        # The player saves, changes a setting that came with the build, and the next build drops a file.
        (self.there / "data/save.dat").write_text("level 7")
        (self.there / "data/settings.ini").write_text("volume=1")
        (self.build / "data/settings.ini").write_text("volume=10")
        (self.build / "data/level one.pak").unlink()
        (self.build / "data/level two.pak").write_text("two")
        result = self.opened("--on", "sofa")
        self.assertEqual(result["kept_from_player"], ["data/settings.ini"])
        self.assertEqual((self.there / "data/save.dat").read_text(), "level 7")
        self.assertEqual((self.there / "data/settings.ini").read_text(), "volume=1")
        self.assertFalse((self.there / "data/level one.pak").exists(), "an old file could still be loaded")
        self.assertEqual((self.there / "data/level two.pak").read_text(), "two")
        self.run_cli("builds", "--on", "sofa", "--stop", "game")
        code, removed = self.run_cli("builds", "--on", "sofa", "--remove", "game")
        self.assertGreaterEqual(removed["player_files_kept"], 2)
        self.assertEqual((self.there / "data/save.dat").read_text(), "level 7")
        self.assertFalse((self.there / "Game.sh").exists())
        self.assertEqual(self.run_cli("builds", "--on", "sofa")[1]["builds"], [])

    def test_an_interrupted_copy_is_repaired_not_mistaken_for_the_players_work(self):
        self.opened("--on", "sofa")
        self.run_cli("builds", "--on", "sofa", "--stop", "game")
        time.sleep(1.1)
        (self.build / "data/level one.pak").write_text("newer")
        broken = self.tmp / "tools/rsync"
        real = shutil.which("rsync")
        broken.write_text(f'#!/bin/sh\n{real} "$@"\nexit 12\n')
        broken.chmod(0o700)
        self.refused("copy_failed", "play", self.build, "--on", "sofa")
        broken.unlink()
        (self.build / "data/level one.pak").write_text("newest!")
        self.assertNotIn("kept_from_player", self.opened("--on", "sofa"))
        self.assertEqual((self.there / "data/level one.pak").read_text(), "newest!")

    def test_says_why_a_game_closed(self):
        self.program("echo cannot find libFancy.so >&2; exit 3")
        for where in ((), ("--on", "sofa")):
            code, result = self.run_cli("play", self.build, *where)
            self.assertEqual((code, result["state"], result["exit_code"]), (1, "failed", 3))
            self.assertIn("cannot find libFancy.so", result["output"])

    def test_refuses_before_copying(self):
        self.refused("unreachable", "play", self.build, "--on", "asleep")
        self.refused("no_desktop", "play", self.build, "--on", "sofa", NO_DESKTOP="1")
        self.refused("invalid_arguments", "play", self.build, "--on=-oProxyCommand=evil")
        self.assertFalse(self.there.exists())

    def test_never_sends_a_project_or_a_home_folder(self):
        (self.build / ".git").mkdir()
        self.refused("not_a_build", "play", self.build, "--on", "sofa")
        self.refused("not_a_build", "play", self.tmp / "here", "--on", "sofa")
        (self.build / ".git").rmdir()
        (self.build / "secret").symlink_to(self.tmp)
        self.refused("not_a_build", "play", self.build, "--on", "sofa")
        self.assertFalse(self.there.exists())

    def test_asks_which_program_when_it_is_not_clear(self):
        shutil.copy2(self.build / "Game.sh", self.build / "Editor.sh")
        error = self.refused("choose_start", "play", self.build)
        self.assertEqual(error["details"]["programs"], ["Editor.sh", "Game.sh"])
        self.opened("--start", "Game.sh")

    def test_a_launcher_is_not_sent_without_its_game(self):
        self.refused("invalid_arguments", "play", self.build / "Game.sh", "--on", "sofa")
        alone = self.tmp / "alone"
        alone.mkdir()
        shutil.copy2(self.build / "Game.sh", alone)
        code, result = self.run_cli("play", alone / "Game.sh", "--on", "sofa", "--wait", 1)
        self.assertEqual((code, result["state"]), (0, "open"), result)

    def test_an_agents_own_saves_can_stay_behind(self):
        for folder in ("Saved", "Deep/Saved", "Deep/Kept"):
            (self.build / folder).mkdir(parents=True)
            (self.build / folder / "agent.sav").write_text("not yours")
        self.opened("--on", "sofa", "--exclude", "Saved", "--exclude", "/Kept")
        left = sorted(str(p.relative_to(self.there)) for p in self.there.rglob("*.sav"))
        self.assertEqual(left, ["Deep/Kept/agent.sav"])

    def test_a_second_sender_cannot_touch_an_open_game(self):
        """The first copy is slow. Meanwhile somebody else sends, opens and plays the same game."""
        real, held = shutil.which("rsync"), self.tmp / "held"
        slow = self.tmp / "tools/rsync"
        slow.write_text(
            f'#!/bin/sh\nif [ -n "$SLOW" ] && [ "$1" != --server ]; then touch {held}; sleep 6; fi\nexec {real} "$@"\n'
        )
        slow.chmod(0o700)
        command = [
            sys.executable,
            "-B",
            "-m",
            "playrelay",
            "play",
            str(self.build),
            "--on",
            "sofa",
            "--wait",
            "1",
        ]
        first = subprocess.Popen(
            command, cwd=ROOT, env={**self.env, "SLOW": "1"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        while not held.exists():
            time.sleep(0.05)
        self.opened("--on", "sofa")
        (self.there / "data/level one.pak").write_text("the player's")
        _, error = first.communicate(timeout=40)
        self.assertEqual(first.returncode, 1)
        self.assertIn(b"already_open", error)
        self.assertEqual((self.there / "data/level one.pak").read_text(), "the player's")
        # What the first sender left behind is visible and can be removed, even without a record.
        self.assertGreater(
            self.run_cli("builds", "--on", "sofa")[1]["builds"][0]["unfinished_copy_bytes"], 0
        )
        self.run_cli("builds", "--on", "sofa", "--stop", "game")
        self.there.with_name("game.json").unlink()
        self.assertTrue(self.run_cli("builds", "--on", "sofa", "--remove", "game")[1]["removed"])
        self.assertFalse(self.there.with_name("game.incoming").exists())

    def test_only_one_copy_at_a_time(self):
        import fcntl

        self.there.parent.mkdir(parents=True)
        with self.there.with_name("game.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.refused("busy", "play", self.build, "--on", "sofa")
            # A copy that was just cut off lets go after a moment. That is not a reason to refuse.
            threading.Timer(2, fcntl.flock, (lock, fcntl.LOCK_UN)).start()
            self.opened("--on", "sofa")

    def test_a_copy_that_meets_another_one_says_so(self):
        """The other sender takes the lock after this one was told it may copy."""
        real, lock = shutil.which("rsync"), self.there.with_name("game.lock")
        late = self.tmp / "tools/rsync"
        late.write_text(
            f'#!/bin/sh\n[ "$1" = --server ] || {{ flock {lock} sleep 14 >/dev/null 2>&1 & sleep 0.5; }}\nexec {real} "$@"\n'
        )
        late.chmod(0o700)
        self.refused("busy", "play", self.build, "--on", "sofa")

    def test_the_same_game_from_another_folder_is_told_what_to_do(self):
        self.opened("--on", "sofa")
        self.run_cli("builds", "--on", "sofa", "--stop", "game")
        error = self.refused("name_taken", "play", self.build.parent, "--on", "sofa")
        for part in ("My Game/Game.sh", str(self.build), "--name"):
            self.assertIn(part, error["message"])
        self.assertTrue((self.there / "Game.sh").exists())
        # A first copy that was cut off has no folder to name yet.
        record = self.there.with_name("game.json")
        record.write_text(json.dumps({**json.loads(record.read_text()), "folder": None}))
        error = self.refused("name_taken", "play", self.build.parent, "--on", "sofa")
        self.assertNotIn("None", error["message"])

    def test_odd_file_names_arrive(self):
        for name in ("#hash", ";semi", "-dash", "new\nline", "$HOME"):
            (self.build / name).write_text(name)
        self.opened("--on", "sofa")
        for name in ("#hash", ";semi", "-dash", "new\nline", "$HOME"):
            self.assertEqual((self.there / name).read_text(), name)


if __name__ == "__main__":
    unittest.main()
