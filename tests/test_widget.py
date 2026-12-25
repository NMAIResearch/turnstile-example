#!/usr/bin/env python3
"""Tests for widget/turnstile-widget.py.

What matters: nothing secret reaches the screen (keys, tokens, passwords, addresses, folders, in a job's command, its
owner, the hold's note, a program on the card or a line on the agents' board), whether the command is known word by word
or only as a joined text; text from the board cannot format, start or steer anything; the widget only reads (the state
folder, the board and the program's folder are the same before and after); it works without a graphics card, without
turnstile.py, without a board, without any agent and with all of them missing; no nvidia-smi is left behind, also when it
hangs; the agent that started a job is the nearest one among its parents, by its program's name, and an editor is none;
the job's own programs are not listed beside it; what is not listed is counted; every line fits the box; damaged records,
names that are no text and odd answers of nvidia-smi leave the other lines standing, and no text makes it slow.

Made-up process lists stand in for /proc (TURNSTILE_WIDGET_PROC), a script for nvidia-smi (TURNSTILE_SMI), a folder for
an AMD card (TURNSTILE_WIDGET_DRM) and a file for the board (AGENTBOARD_DIR). The jobs' processes are real ones that only
sleep, as Turnstile asks the system whether they live.
"""
from __future__ import annotations

import ast
import concurrent.futures
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
WIDGET = HERE.parent / "widget" / "turnstile-widget.py"
spec = importlib.util.spec_from_file_location("turnstile_widget", WIDGET)
widget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(widget)

# Put together here, so that no scanner takes this file for one that holds keys.
SECRETS = {"openai": "sk-" + "proj-4fT7Kq2mZx9LwB3n", "github": "ghp" + "_a1B2c3D4e5F6g7H8i9J0k1L2", "aws": "AKIA" + "Q3EXAMPLE7PLANT2",
           "google": "AIza" + "SyD3planted0example9key4value", "jwt": "eyJ" + "hbGciOiJIUzI1NiJ9planted", "hex": "9f86d081884c7d659a2feaa0c55ad015",
           "password": "hunter2correcthorse", "word": "swordfish", "mail": "alice" + "@example.org", "host": "vault.internal.example",
           "ip": "203.0.113.77", "folder": "PrivateDiary", "client": "acme-merger", "home": "/data/alice",
           "uuid": "a1b2c3d4-e5f6-" + "7890-abcd-ef1234567890", "licence": "7QX4-" + "M2KD-93TF-B6WP", "letters": "sk-" + "abcdefghijklmnop"}
S = SECRETS
# Each command holds secrets; what the widget may say of it, known word by word, and known only as a joined text.
PLANTED = [
    (["python3", "/data/alice/PrivateDiary/train.py", "--api-key", S["openai"]], "train.py", "train.py"),
    (["python3", "train.py", "--password=" + S["password"], S["word"]], "train.py", "train.py"),
    (["env", "OPENAI_API_KEY=" + S["openai"], "TOKEN=" + S["word"], "python3", "-u", "eval.py"], "eval.py", "a program"),
    (["OPENAI_API_KEY=" + S["openai"], "python3", "eval.py"], "eval.py", "a program"),
    (["PASSPHRASE=correct " + S["word"], "python3", "eval.py"], "eval.py", "a program"),  # joined, it looks like two words
    (["env", "PASSPHRASE=correct " + S["word"], "python3", "eval.py"], "eval.py", "a program"),
    (["env", "-C", "/data/alice/My " + S["word"], "python3", "eval.py"], "eval.py", "env"),
    (["env", "--chdir=/data/alice/My " + S["word"], "python3", "eval.py"], "eval.py", "env"),
    (["python3", "-u", "/data/alice/My " + S["word"], "eval.py"], "python3", "python3"),
    ([S["word"] + "=1"], "a program", "a program"),
    (["env", "-u", S["word"], "-i", "-C", S["folder"], "python3", "eval.py"], "eval.py", "env"),
    (["env", "-u", S["word"]], "env", "env"),
    (["env", "-S", S["word"], "python3", "eval.py"], "env", "env"),
    (["time", "-o", S["word"], "python3", "eval.py"], "time", "time"),
    (["bash", "-c", "curl -H 'Authorization: Bearer " + S["jwt"] + "' https://" + S["host"] + "/x"], "bash", "bash"),
    (["bash", "-lc", S["word"] + ".sh"], "bash", "bash"),
    (["python3", "-c", S["word"]], "python3", "python3"),
    (["python3", "-c", S["client"] + ".py"], "python3", "python3"),
    (["node", "--require", S["client"] + ".js", "app.js"], "node", "node"),
    (["python3", "-m", "http.server", S["ip"]], "http.server", "http.server"),
    (["python3", "-m", S["hex"]], "python3", "python3"),
    (["python3", "-m", S["github"]], "python3", "python3"),
    (["vault", S["word"]], "vault", "vault"),
    (["mysql", "-u", "root", "-p" + S["password"], S["word"]], "mysql", "mysql"),
    (["sshpass", "-p", S["word"], "ssh", S["mail"]], "sshpass", "sshpass"),
    (["curl", "-u", "alice:" + S["password"], "https://" + S["host"]], "curl", "curl"),
    (["git", "clone", "https://" + S["github"] + "@github.com/acme/x"], "git clone", "git clone"),
    (["git", "-c", "http.extraHeader=" + S["jwt"], "fetch"], "git", "git"),
    (["docker", "login", "-u", "alice", "-p", S["word"]], "docker", "docker"),
    (["npm", S["github"]], "npm", "npm"),
    (["make", "KEY=" + S["word"]], "make", "make"),
    (["/data/alice/PrivateDiary/" + S["openai"]], "a program", "a program"),
    (["python3", "/tmp/" + S["hex"] + ".py"], "python3", "python3"),
    (["python3", "/tmp/" + S["google"]], "python3", "python3"),
    (["/data/alice/" + S["word"] + " Files/render", "--key", S["aws"]], "render", "a program"),
    (["python3", "/data/alice/" + S["word"] + " Files/train.py"], "train.py", "python3"),
    (["timeout", "60", "nice", "-n", "5", "python3", "bench.py", S["ip"]], "bench.py", "bench.py"),
    (["taskset", "-c", "0-7", "./render.sh", S["folder"]], "render.sh", "render.sh"),
    (["--token", S["word"]], "a program", "a program"),
    ([S["mail"]], "a program", "a program"),
    (["C:\\Users\\alice\\" + S["folder"] + "\\tool.exe", S["word"]], "tool.exe", "a program"),
    # options of a shell or an interpreter, folders with a space, and names that hold a secret
    (["bash", "-s", S["password"]], "bash", "bash"),
    (["bash", "-s", "-m", S["password"]], "bash", "bash"),
    (["bash", "-s", S["word"] + ".sh"], "bash", "bash"),
    (["bash", "-m", S["word"]], "bash", "bash"),
    (["ruby", "-I", S["word"] + ".rb", "app.rb"], "ruby", "ruby"),
    (["ruby", "-I", "/data/alice/" + S["folder"], "app.rb"], "ruby", "ruby"),
    (["perl", "-I", "/data/alice/" + S["folder"], "app.pl"], "perl", "perl"),
    (["julia", "-E", S["password"]], "julia", "julia"),
    (["/data/alice/exp=1/vault", S["password"]], "vault", "a program"),
    (["env", "-S", "FOO=bar vault", S["password"]], "env", "env"),
    (["nice", "--adjustment=" + S["word"], S["password"]], "nice", "nice"),
    (["C:\\Users\\alice\\" + S["folder"] + " Notes\\tool.exe"], "tool.exe", "a program"),
    (["/opt/" + S["folder"] + " Notes/tool"], "tool", "a program"),
    (["python3", "/data/alice/" + S["folder"]], "python3", "python3"),
    (["env", "-i", "https://" + S["host"] + "/" + S["word"]], "a program", "a program"),
    (["python3", "/tmp/" + S["ip"] + ".py"], "python3", "python3"),
    (["python3", "/tmp/" + S["password"] + ".py"], "python3", "python3"),
    (["make", S["client"]], "make", "make"),
    (["yarn", S["client"]], "yarn", "yarn"),
    # programs that start another, with values of their own
    (["time", "-f", "0 " + S["word"], "python3", "train.py"], "time", "time"),
    (["timeout", "60", "time", "-o", "5 " + S["word"], "python3", "train.py"], "time", "time"),
    (["/data/alice/time " + S["client"] + " project/run.sh"], "run.sh", "a program"),
    (["nohup", "/data/alice/env " + S["client"]], "a program", "a program"),
    (["nohup", "5 " + S["word"]], "a program", "5"),
    (["timeout", S["word"], "python3", "train.py"], "timeout", "timeout"),  # no time, so what stands there is not known
    (["grep", "-F", "--", S["password"], "file.txt"], "grep", "grep"),
    (["python3", "/tmp/" + S["uuid"] + ".py"], "python3", "python3"),
    (["python3", "/tmp/" + S["licence"] + ".py"], "python3", "python3"),
    (["/data/alice/" + S["letters"]], "a program", "a program"),
]
# A line on the board that holds a secret is not shown at all.
TOLD = [f"use {S['openai']} for this", f"the password is {S['word']}", f"Password: {S['word']}", f"token={S['word']}", f"my API key: {S['word']}",
        f"https://alice:{S['word']}@{S['host']}/x", f"Authorization: Bearer {S['word']}", f"digest {S['hex']}", f"{S['aws']} and {S['github']}", S["jwt"],
        f"Authorization: Basic {S['word']}", f"the secret is {S['word']}", f"the token is {S['word']}", f"DB_PASSWORD={S['word']}", f"clientSecret: {S['word']}",
        f"SIGNING_KEY={S['word']}", f"mysql --password {S['word']}", f"tool --api-key {S['word']}", f"id {S['uuid']}", f"code {S['licence']}", f"with {S['letters']}",
        # a password after a name that only ends in PASS, and logins as curl takes them
        f"DB_PASS={S['word']}", f"SMTP_PASS: {S['word']}", f"smtp-pass: {S['word']}", f"curl -u alice:{S['word']} https://example.org", f"curl -ualice:{S['word']} x",
        f"curl -su 'alice:{S['word']}' x", f"curl --user alice:{S['word']} x", f"curl --user=alice:{S['word']} x", f"curl --proxy-user alice:{S['word']} x"]
SMI = """#!/bin/sh
case "$1" in
  *--query-gpu*) cat "$(dirname "$0")/gpu" ;;
  *) cat "$(dirname "$0")/apps" ;;
esac
"""


class Words(unittest.TestCase):
    """What of a command is shown."""

    def test_no_planted_secret_is_shown_and_the_program_still_is(self):
        for words, exact, joined in PLANTED:
            with self.subTest(words[0]):
                self.assertEqual(widget.program(words, exact=True), exact)
                self.assertEqual(widget.program(" ".join(words).split(), exact=False), joined)

    def test_every_planted_secret_is_really_planted(self):
        text = json.dumps(PLANTED)
        for name in SECRETS:
            self.assertIn(json.dumps(SECRETS[name])[1:-1], text, name)

    def test_ordinary_commands_keep_a_name_that_helps(self):
        for text, shown in (("python3 -u train.py --epochs 3", "train.py"), ("/usr/bin/blender -b scene.blend", "blender"), ("npm run build", "npm run"), ("yarn install", "yarn install"), ("vault run", "vault"), ("deno run -A x.ts", "deno"), ("nice -n 5 make all", "make"),
                            ("timeout -k 5 60 python3 fit.py", "fit.py"), ("stdbuf -oL ./render.sh", "render.sh"),
                            ("python3 -m pytest -q", "pytest"), ("bash run.sh", "run.sh"), ("./render.sh", "render.sh"), ("cargo test", "cargo test"),
                            ("node server.js", "server.js"), ("ollama run some-model", "ollama run"), ("python3.14 fit.py", "fit.py"),
                            ("nice -5 make", "make"), ("nice -n -5 make", "make"), ("ionice -c 2 -n 7 make", "make"), ("ionice -c3 make", "make"), ("chrt -f 50 make", "make"), ("chrt 50 make", "make"),
                            ("taskset 0xff make", "make"), ("taskset -c 0,2-7 make", "make"), ("timeout --foreground 1.5h make", "make"), ("stdbuf -oL -e0 make", "make"),
                            ("/usr/bin/time python3 fit.py", "fit.py"), ("/usr/bin/env python3 fit.py", "fit.py"), ("nohup setsid make", "make")):
            self.assertEqual(widget.program(text.split(), exact=False), shown)

    def test_an_owner_that_could_be_a_secret_is_not_shown(self):
        for name in ("openai", "github", "aws", "google", "jwt", "hex", "password", "mail", "host", "ip", "home", "uuid", "licence", "letters"):
            self.assertEqual(widget.owner({"owner": S[name]}), "someone", name)
        for text in (S["home"] + "/x", "xai-" + "a1b2c3d4e5f6g7h8", "hf" + "_AbCdEfGhIjKlMnOpQrStUvWx", "", None, "a\nb", "<b>x</b>", ["x"], "o" * 65, f"password is {S['word']}",
                     f"pwd is {S['word']}", f"token is {S['word']}", f"--password {S['word']}"):
            self.assertEqual(widget.owner({"owner": text}), "someone", text)
        for text in ("claude-1", "gpt-6.3", "alice and bob", "night_run+2"):
            self.assertEqual(widget.owner({"owner": text}), text)
        self.assertEqual(len(widget.owner({"owner": "o" * 60})), 32)

    def test_a_line_of_the_board_that_may_hold_a_secret_is_not_shown(self):
        for text in TOLD:
            self.assertEqual(widget.told(text), "(not shown: it may hold a key)", text)
        for text in ("Reading the tokens: 500 so far", "task-runner-version-2026-12 is done", "the key idea is simple", "the first pass is done", "the token has expired", "max tokens: 500", "bypass: done", "compass: north", "python3 -u train.py: done", "sort -u names, then: read", "--user-agent x: y", "the user: alice", "alice:bob", "re-use: yes", "-input:5", "a monkey: brown", "READY-WHEN-DONE-NOTE", "WFO-2026-1225-02", "tool --keys x", "commit 9761a8e, port 7152", "see https://example.org/a@b"):
            self.assertEqual(widget.told(text), text)

    def test_text_from_the_board_cannot_format_start_or_steer_anything(self):
        self.assertEqual(widget.told("a\x1b[31mred\x07 b\r\nc\u202ed\u200b\x9b"), "a[31mred b cd")
        shown = widget.told("<img src='http://x/y'> | bash='rm x' terminal=false")
        self.assertNotRegex(shown, "[<|]")
        for odd in (None, 5, ["x"], {}):
            self.assertEqual(widget.told(odd), "")

    def test_the_home_folder_is_a_tilde_in_both_its_spellings(self):
        with tempfile.TemporaryDirectory() as folder:
            real, link = pathlib.Path(folder, "var", "home", "zoe"), pathlib.Path(folder, "home")
            real.mkdir(parents=True)
            link.symlink_to(real.parent)
            with mock.patch.object(widget, "HOME", str(link / "zoe")):
                for home in (os.path.realpath(real), link / "zoe"):
                    self.assertEqual(widget.told(f"{home}/a, {home} and {home}2"), f"~/a, ~ and {home}2")

    def test_no_text_makes_it_slow(self):
        start = time.monotonic()
        for text in ("a" * 500_000, "a1" * 250_000, "sk-" * 170_000, "=" * 500_000, "a=1 " * 100_000, "A1B2-" * 100_000, "ABCD-" * 100_000,
                     "--" * 250_000, "-u " * 160_000, "-u" * 250_000, "--user=" * 70_000, "password " * 60_000, "timeout -k 5 " * 40_000, "ionice " + "-c 3 " * 100_000, "nice " * 100_000):
            widget.owner({"owner": text})
            widget.told(text)
            widget.program(text.split(" "), exact=True)
            widget.program(text.split(" "), exact=False)
            widget.command_given(["python3", "cap", *text.split(" ")])
        self.assertLess(time.monotonic() - start, 3)

    def test_a_time_of_another_day_names_the_day(self):
        now = dt.datetime.now().astimezone()
        self.assertEqual(widget.clock(now.isoformat()), now.strftime("%H:%M"))
        old = now - dt.timedelta(days=2)
        self.assertEqual(widget.clock(old.isoformat()), old.strftime("%a %H:%M"))
        for odd in (None, 5, "soon", ""):
            self.assertIsNone(widget.clock(odd))

    def test_it_can_open_no_connection(self):
        tree = ast.parse(WIDGET.read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {
            n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(names, {"__future__", "argparse", "collections", "datetime", "html", "importlib.util", "json", "os", "pathlib", "re", "subprocess",
                                 "sys", "time"})


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.state, self.proc, self.drm, self.bin, self.board = (self.dir / n for n in ("state", "proc", "drm", "smi here", "board"))
        for folder in (self.state, self.proc, self.drm, self.bin, self.board):
            folder.mkdir()
        (self.dir / "meminfo").write_text("MemTotal: 65011712 kB\nMemFree: 1 kB\nMemAvailable: 22020096 kB\n")
        self.smi = self.bin / "nvidia-smi"
        self.env = {**os.environ, "TURNSTILE_STATE": str(self.state), "TURNSTILE_WIDGET_PROC": str(self.proc), "TURNSTILE_SMI": str(self.smi),
                    "TURNSTILE_WIDGET_DRM": str(self.drm), "TURNSTILE_MEMINFO": str(self.dir / "meminfo"),
                    "AGENTBOARD_DIR": str(self.board), "TZ": "UTC"}
        self.env.pop("TURNSTILE_CONFIG", None)

    def card(self, gpu="87, 14541, 16376\n", apps="", script=SMI):
        self.smi.write_text(script)
        self.smi.chmod(0o755)
        (self.bin / "gpu").write_text(gpu)
        (self.bin / "apps").write_text(apps)

    def lives(self) -> int:
        p = subprocess.Popen(["sleep", "120"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p.pid

    def process(self, pid, parent, *words, comm="x"):
        folder = self.proc / str(pid)
        folder.mkdir()
        (folder / "cmdline").write_bytes("\0".join(words).encode() + b"\0")
        (folder / "stat").write_text(f"{pid} ({comm}) S {parent} 1 1 0")
        (folder / "comm").write_text(comm + "\n")

    def record(self, place, owner="alice", command="python3 train.py", **more) -> dict:
        """A record as Turnstile writes it, for a process that lives; words= gives its launcher in the made-up /proc."""
        pid = self.lives()
        self.count = getattr(self, "count", 0) + 1
        jid = f"{self.count:04}-{pid}"
        now = dt.datetime.now(dt.timezone.utc)
        words, parent = more.pop("words", None), more.pop("parent", 1)
        if words and command == "python3 train.py":
            command = " ".join(words)[:200]  # as much of it as Turnstile keeps
        record = {"id": jid, "owner": owner, "pid": pid, "command": command, "class": "other", "project": None, "mem_mib": 100, "max_minutes": 60,
                  "ram_gib": 8, "enqueued_at": now.isoformat(), "started_at": now.isoformat(),
                  "expected_finish": (now + dt.timedelta(minutes=60)).isoformat(), **more}
        if words is not None:
            self.process(pid, parent, "python3", "turnstile.py", "cap", "--owner", owner, "--", *words)
        path = self.state / place.replace("*", jid)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(record))
        return record

    def event(self, minutes, by, kind, **more) -> int:
        """One line on the board, so many minutes from now (below 0: ago)."""
        self.events = getattr(self, "events", 0) + 1
        moment = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)
        with open(self.board / "board.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": self.events, "ts": moment.isoformat(), "from": by, "type": kind, **more}) + "\n")
        return self.events

    def tree(self, *folders):
        return {str(p): p.read_bytes() if p.is_file() else None for f in folders for p in sorted(f.rglob("*"))}

    def show(self, *args, tool=WIDGET, cwd=None, **env) -> str:
        r = subprocess.run([sys.executable, str(tool), *args], cwd=cwd, env={**self.env, **env}, capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout

    def small(self, **more) -> str:
        return self.show("--short", **more)


@unittest.skipUnless(sys.platform.startswith("linux"), "the made-up /proc and the fake nvidia-smi are for Linux")
class OnScreen(Case):
    """The small box (--short), started as a desktop starts it, and what both boxes share."""

    def test_a_job_on_the_card_with_its_agent_the_queue_and_the_memory(self):
        self.process(900, 1, "claude", comm="claude")
        self.process(901, 900, "/bin/bash", "-c", "x", comm="bash")
        self.process(950, 1, "node", "/usr/bin/codex", comm="node")
        self.record("holder.json", words=["python3", "train.py"], parent=901)
        self.record("queue/*.json", "bob", words=["python3", "eval.py"], parent=950)
        self.record("capped/*.json", "carol", words=["./render.sh"])
        self.card(apps="4242, /usr/bin/blender, 2048\n")
        self.process(4242, 1, "/usr/bin/blender", comm="blender")
        lines = self.small().splitlines()
        self.assertEqual(lines[0], "Graphics card: 87% busy, 14.2 of 16.0 GiB used")
        self.assertEqual(lines[1], "  alice: train.py, from Claude Code")
        self.assertRegex(lines[2], r"^    since \d\d:\d\d, due by (\w+ )?\d\d:\d\d$")
        self.assertEqual(lines[3], "  Also on it: blender 2.0 GiB")
        self.assertEqual(lines[4], "Waiting: 1 for the card")
        self.assertRegex(lines[5], r"^  bob: eval.py, from Codex, since \d\d:\d\d$")
        self.assertEqual(lines[6:9], ["Other jobs: 1", "  carol: render.sh", "Memory free: 21 of 62 GiB"])
        self.assertRegex(lines[9], r"^Updated \d\d:\d\d:\d\d$")
        self.assertEqual(len(lines), 10)

    @staticmethod
    def planted_outputs(words) -> list[str]:
        """What the widget prints when these words stand everywhere they could: in a folder of its own, so that many can
        run at the same time."""
        case = Case()
        case.setUp()
        try:
            text = " ".join(words)
            (case.state / "hold.json").write_text(json.dumps({"since": "x", "note": S["word"]}))
            case.process(77, 1, "claude", "--key", S["openai"], S["folder"], comm=S["word"][:15])
            case.process(5000, 77, *words, comm="python3")
            case.record("holder.json", S["mail"], text, words=words, parent=77)
            q = case.record("queue/*.json", S["openai"], text)
            case.record("capped/*.json", S["home"], text, words=words)
            case.record("slots/normal-1.json", S["ip"], text)
            case.record("slots/normal-2.json", S["password"], text)
            (case.state / "waiting").mkdir()
            (case.state / "waiting" / f"{q['id']}.wait").write_text(json.dumps(
                {**q, "kind": "gpu", "waiting_for": f"the GPU holder record cannot be read ({S['home']}/{S['folder']}/holder.json)"}))
            case.card(apps=f"5000, {text}, 300\n5001, {text}, 200\n")
            for n, line in enumerate(TOLD):
                case.event(-9, f"agent{n}", "status", text=line)
                case.event(-8, f"agent{n}", "claim", path=f"/data/{S['openai']}/{n}")
                case.event(-7, f"agent{n}", "msg", to=S["hex"], text=line)
            return [case.show(), case.show("--waybar", "--short")]  # both boxes; the other forms print the same lines
        finally:
            case.doCleanups()

    def test_no_planted_secret_reaches_the_screen(self):
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            shown = list(pool.map(self.planted_outputs, [words for words, _exact, _joined in PLANTED]))
        for (words, _exact, _joined), outputs in zip(PLANTED, shown):
            for out in outputs:
                with self.subTest(words[0]):
                    self.assertIn("from Claude Code", out)
                    for name, secret in SECRETS.items():
                        self.assertNotIn(secret.lower(), out.lower(), name)
                    self.assertNotIn("alice", out)

    def test_it_only_reads(self):
        self.record("holder.json", words=["python3", "train.py"])
        for place in ("queue/*.json", "capped/*.json", "slots/normal-1.json"):
            self.record(place)
        self.event(-3, "alice", "status", text="At work")
        gone = {**self.record("queue/*.json"), "pid": 2 ** 31 - 2}
        (self.state / "queue" / "gone.json").write_text(json.dumps(gone))
        self.card()
        own = self.dir / "own" / "widget"  # a copy that has never run, so that a __pycache__ folder would be new
        own.mkdir(parents=True)
        shutil.copy(WIDGET, own)
        shutil.copy(HERE.parent / "turnstile.py", own.parent)
        before = self.tree(self.state, self.board, own.parent)
        self.assertIn("Waiting: 2 for the card", self.small(tool=own / WIDGET.name))
        self.assertIn("Does  alice: At work", self.show(tool=own / WIDGET.name))
        self.show("--waybar", tool=own / WIDGET.name)
        self.assertEqual(self.tree(self.state, self.board, own.parent), before)

    def test_a_state_folder_that_is_not_there_is_not_made(self):
        self.card()
        out = self.small(TURNSTILE_STATE=str(self.dir / "none"))
        self.assertIn("Waiting: none\nOther jobs: none\n", out)
        self.assertFalse((self.dir / "none").exists())

    def test_without_a_card_the_queue_and_the_memory_remain(self):
        self.record("queue/*.json")
        self.assertRegex(self.small(), r"^Waiting: 1 for the card\n  alice: train.py, since \d\d:\d\d\nOther jobs: none\nMemory free: 21 of 62 GiB\nUpdated ")

    def test_without_a_card_a_running_job_is_still_named(self):
        self.record("holder.json")
        self.assertRegex(self.small(), r"^Graphics card\n  alice: train.py\n    since")

    def test_without_turnstile_the_card_and_the_memory_remain(self):
        alone = self.dir / "alone" / "deeper"
        alone.mkdir(parents=True)
        shutil.copy(WIDGET, alone)
        self.card(apps="4242, /usr/bin/blender, 2048\n")
        out = self.small(tool=alone / WIDGET.name)
        self.assertRegex(out, r"^Graphics card: 87% busy, 14.2 of 16.0 GiB used\n  On it: blender 2.0 GiB\nMemory free: 21 of 62 GiB\nUpdated \S+\n$".replace("^", "^Queue: no turnstile.py in the folder above this widget\n"))

    def test_with_no_card_no_turnstile_and_no_agent_the_memory_remains(self):
        alone = self.dir / "alone" / "deeper"
        alone.mkdir(parents=True)
        shutil.copy(WIDGET, alone)
        self.assertRegex(self.small(tool=alone / WIDGET.name), r"^Queue: no turnstile.py in the folder above this widget\nMemory free: 21 of 62 GiB\nUpdated \S+\n$")

    def test_a_turnstile_that_cannot_be_loaded_leaves_the_rest(self):
        alone = self.dir / "alone"
        alone.mkdir()
        shutil.copy(WIDGET, alone)
        (alone / "turnstile.py").write_text("this is no program")
        self.card()
        out = self.small(tool=alone / WIDGET.name)
        self.assertRegex(out, r"^Queue: turnstile.py could not be loaded\nGraphics card: 87% busy.*\nMemory free")

    def test_an_amd_card_is_read_from_its_files(self):
        device = self.drm / "card1" / "device"
        device.mkdir(parents=True)
        for name, text in (("gpu_busy_percent", "41\n"), ("mem_info_vram_used", f"{3 << 30}\n"), ("mem_info_vram_total", f"{12 << 30}\n")):
            (device / name).write_text(text)
        self.assertTrue(self.small().startswith("Graphics card: 41% busy, 3.0 of 12.0 GiB used\n"))
        (device / "mem_info_vram_used").unlink()
        self.assertNotIn("Graphics", self.small())

    def test_odd_answers_of_nvidia_smi(self):
        for gpu, first in (("[N/A], [N/A], [N/A]\n", "Waiting"), ("12, [N/A], [N/A]\n", "Graphics card: 12% busy"), ("[N/A], 1024, 2048\n", "Graphics card: 1.0 of 2.0"),
                           ("No devices were found\n", "Waiting"), ("", "Waiting"), ("1, 1024, 2048\n2, 1024, 2048\n3, 0, 0\n", "Graphics card 1: 1% busy")):
            with self.subTest(gpu):
                self.card(gpu, apps="junk\n, , \n12, a, b, [N/A]\n")
                out = self.small()
                self.assertTrue(out.startswith(first), out)
                self.assertEqual("  and 1 more card\n" in out, gpu.count("\n") == 3)
                self.assertNotIn("Graphics card 3", out)
        self.card(script="#!/bin/sh\necho 5, 1024, 2048\nexit 9\n")
        self.assertTrue(self.small().startswith("Waiting"))

    def test_the_jobs_own_program_is_not_listed_beside_it(self):
        job = self.record("holder.json")
        self.card(apps=f"{job['pid']}, python3, 900\n4242, blender, 100\n")
        out = self.small()
        self.assertIn("  Also on it: blender 0.1 GiB\n", out)
        self.assertNotIn("python3", out)

    def test_programs_on_the_card_by_size_and_the_rest_counted(self):
        self.card(apps="1001, /opt/a/one, 10\n1002, two -x a, 5, b, 3072\n1003, three, 1024\n1004, four, 5\n")
        self.assertIn("  On it: a program 3.0 GiB, three 1.0 GiB, and 2 more\n", self.small())

    def test_a_browser_that_writes_its_command_as_one_word_has_its_short_name(self):
        self.process(1001, 1, "/app/brave/brave --type=gpu-process --user-data-dir=/data/alice/x", comm="brave")
        self.card(apps="1001, /app/brave/brave --type=gpu-process, 100\n")
        self.assertIn("  On it: brave 0.1 GiB\n", self.small())

    def test_a_program_whose_name_is_no_text_does_not_end_the_widget(self):
        self.process(1001, 1, "one-word")
        (self.proc / "1001" / "comm").write_bytes(b"\xff\xfe\x80\n")
        self.card(apps="1001, x, 100\n")
        for out in (self.small(), self.show()):
            self.assertRegex(out, "(?i)on it: a program 0.1 GiB\\n")

    def test_a_folder_in_a_programs_name_is_not_shown(self):
        self.card(apps="1001, /data/alice/PrivateDiary - Copy/app, 100\n1002, /data/alice/PrivateDiary/one, 90\n")
        self.assertIn("  On it: a program 0.1 GiB, one 0.1 GiB\n", self.small())

    def test_a_script_named_like_an_agent_is_no_agent(self):
        self.process(1001, 1, "python3", "/x/pi.py")
        self.card(apps="1001, python3, 100\n")
        self.assertIn("  On it: pi.py 0.1 GiB\n", self.small())

    def test_an_agents_own_program_on_the_card_names_the_agent(self):
        self.process(77, 1, "/data/x/.local/bin/codex", comm="codex")
        self.process(1001, 77, "python3", "loose.py")
        self.card(apps="1001, python3, 2048\n")
        self.assertIn("  On it: loose.py 2.0 GiB (from Codex)\n", self.small())

    def test_a_crowd_stays_within_the_lines_and_is_counted(self):
        self.record("holder.json")
        for n in range(6):
            self.record("queue/*.json", f"q{n}-" + "long" * 9, "python3 " + "very_long_name_" * 2 + ".py")
            self.record("capped/*.json", f"c{n}")
        self.record("slots/normal-1.json", "worker")
        self.card(apps="1001, one, 10\n1002, two, 3072\n1003, three, 1\n")
        lines = self.small().splitlines()
        self.assertEqual(len(lines), 14)
        self.assertLessEqual(max(map(len, lines)), 72)
        self.assertIn("Waiting: 6 for the card (the first 3:)", lines)
        self.assertIn("Other jobs: 7 (the first 3:)", lines)

    def test_why_a_job_waits_and_the_owners_hold(self):
        (self.state / "hold.json").write_text(json.dumps({"since": "x", "note": "a game"}))
        (self.state / "waiting").mkdir()
        for reason, shown in (("needs 900 MiB plus margin, 100 MiB free", ", waits for card memory"), ("needs 8 GiB of RAM beside a 12 GiB reserve", ", waits for memory"),
                              ("reserved window nightly (05:55 to 06:45)", ", waits for a reserved time"), ("the owner holds the GPU", ", waits: the owner's hold"),
                              ("2 job(s) ahead", ""), (None, ""), (5, "")):
            shutil.rmtree(self.state / "queue", ignore_errors=True)
            q = self.record("queue/*.json")
            (self.state / "waiting" / f"{q['id']}.wait").write_text(json.dumps({**q, "kind": "gpu", "waiting_for": reason}))
            out = self.small()
            self.assertRegex(out, rf"  alice: train.py, since \d\d:\d\d{shown}\n")
            self.assertIn("Waiting: 1 for the card; the owner holds the card\n", out)
            self.assertNotIn("a game", out)
            (self.state / "waiting" / f"{q['id']}.wait").unlink()

    def test_a_job_that_waits_without_the_card_is_counted_apart(self):
        r = self.record("waiting/*.wait", "carol", None, kind="cap", waiting_for="needs 8 GiB of RAM beside a 12 GiB reserve")
        self.assertRegex(self.small(), r"Waiting: 1 for memory or a slot\n  carol, since \d\d:\d\d, waits for memory\n")
        self.process(r["pid"], 1, "python3", "turnstile.py", "cap", "--", "./render.sh", S["word"])
        self.assertIn("  carol: render.sh, since", self.small())

    def test_a_job_past_its_time_says_so(self):
        self.record("holder.json", expected_finish="2026-01-01T00:00:00+00:00")
        self.assertIn(", over its time\n", self.small())

    def test_damaged_records_leave_the_other_lines(self):
        self.card()
        (self.state / "holder.json").write_text("{")
        (self.state / "queue").mkdir()
        (self.state / "queue" / "x.json").write_text("[]")
        self.record("capped/*.json", command=["not", "text"], owner={"a": 1}, started_at=5)
        out = self.small()
        self.assertIn("used\n  the running job's record cannot be read, see turnstile.py status\n", out)
        self.assertIn("Waiting: none\nOther jobs: 1\n  someone\nMemory free", out)

    def test_a_job_whose_processes_have_gone_is_not_shown(self):
        self.record("holder.json", pid=2 ** 31 - 2)
        self.record("capped/*.json", pid=2 ** 31 - 2)
        self.card()
        out = self.small()
        self.assertNotIn("alice", out)
        self.assertIn("Other jobs: none", out)

    def test_a_state_folder_that_depends_on_the_working_folder_is_refused(self):
        self.assertTrue(self.small(TURNSTILE_STATE="here").startswith("Queue: TURNSTILE_STATE must be a whole path\n"))

    def test_waybar_gets_one_line_of_json(self):
        self.record("queue/*.json")
        self.card(apps="1001, a&b<c>, 100\n")
        out = self.show("--waybar")
        self.assertEqual(out.count("\n"), 1)
        found = json.loads(out)
        self.assertEqual(found["text"], "GPU 87%, waiting 1 for the card")
        self.assertIn("GiB\r      on it: a program 0.1 GiB\rQueue 1 waiting", found["tooltip"])
        self.smi.unlink()
        (self.state / "queue").rename(self.dir / "away")
        self.assertEqual(json.loads(self.show("--waybar"))["text"], "queue empty")
        (self.state / "hold.json").write_text("{}")
        self.assertEqual(json.loads(self.show("--waybar", "--short"))["text"], "card held")


@unittest.skipUnless(sys.platform.startswith("linux"), "the made-up /proc and the fake nvidia-smi are for Linux")
class FullBox(Case):
    """The whole box: the same blocks with a label in front, and what the agents' board adds."""

    def lines(self, start: str, out: str) -> list[str]:
        return [line for line in out.splitlines() if line.startswith(start)]

    def test_everything_in_its_order(self):
        self.process(900, 1, "claude")
        self.process(950, 1, "node", "/usr/bin/codex")
        self.record("holder.json", words=["python3", "train.py"], parent=900)
        self.record("queue/*.json", "bob", words=["python3", "eval.py"], parent=950)
        self.record("waiting/*.wait", "carol", None, kind="cap", waiting_for="needs 8 GiB of RAM beside a 12 GiB reserve")
        self.record("slots/normal-1.json", "dave")
        self.record("slots/normal-2.json", "dave")
        self.record("slots/short-1.json", "erin")
        self.record("capped/*.json", "dave", words=["./render.sh"])
        self.card(apps="4242, /usr/bin/blender, 2048\n")
        (self.proc / "stat").write_text("cpu 1 1 1 1 1 1 1 1 0 0\n")
        self.event(-30, "alice", "claim", path="~/songs")
        self.event(-20, "alice", "status", text="Training")
        self.event(-10, "bob", "status", text="Waiting for the card")
        self.event(-5, "bob", "msg", to="alice", text="Nearly?")
        out = self.show()
        expected = [r"GPU   busy: alice, from Claude Code", r"      train\.py", r"      87% load, VRAM 14\.2 of 16\.0 GiB", r"      since \d\d:\d\d, due by (\w+ )?\d\d:\d\d",
                    r"      also on it: blender 2\.0 GiB", r"Queue 1 waiting for the GPU, the owner's hold is off", r"      1\. bob: eval\.py, from Codex, since \d\d:\d\d",
                    r"Wait  1 without the GPU", r"      carol, since \d\d:\d\d, waits for memory", r"Workers 2 of 6: dave 2", r"Short runs 1 of 2: erin", r"CPU   load [\d.]+ of \d+ threads?",
                    r"Tasks 2 agents active in the last hour, 1 waiting", r"Waits bob: Waiting for the card", r"Does  alice: Training", r"Capped 1 running without the GPU",
                    r"      dave: render\.sh", r"RAM   21 of 62 GiB free", r"Msg   \d\d:\d\d bob > alice: Nearly\?", r"Owns  alice: ~/songs", r"Updated \d\d:\d\d:\d\d"]
        found = out.splitlines()
        self.assertEqual(len(found), len(expected), out)
        for line, pattern in zip(found, expected):
            self.assertRegex(line, f"^{pattern}$")

    def test_without_a_board_one_quiet_line_says_so(self):
        out = self.show()
        self.assertEqual(self.lines("Tasks", out), ["Tasks no agent board found, the README says how to add one"])
        self.assertEqual(self.lines("Msg", out) + self.lines("Owns", out), [])
        self.event(-1, "alice", "status", text="here")
        self.assertIn("Does  alice: here\n", self.show())
        self.assertIn("no agent board found", self.show(AGENTBOARD_DIR="board", cwd=self.dir))  # there is one, but it would depend on the working folder

    def test_with_the_board_alone(self):
        alone = self.dir / "alone" / "deeper"
        alone.mkdir(parents=True)
        shutil.copy(WIDGET, alone)
        self.event(-1, "alice", "status", text="here")
        out = self.show(tool=alone / WIDGET.name)
        self.assertRegex(out, r"^Queue: no turnstile\.py in the folder above this widget\nCPU   [^\n]+\nTasks 1 agent active in the last hour, 0 waiting\nDoes  alice: here\n"
                              r"RAM   21 of 62 GiB free\nMsg   none found\nUpdated ")

    def test_with_nothing_at_all(self):
        alone = self.dir / "alone" / "deeper"
        alone.mkdir(parents=True)
        shutil.copy(WIDGET, alone)
        out = self.show(tool=alone / WIDGET.name, TURNSTILE_MEMINFO=str(self.dir / "none"))
        self.assertRegex(out, r"^Queue: no turnstile\.py [^\n]+\nCPU   [^\n]+\nTasks no agent board [^\n]+\nUpdated \S+\n$")

    def test_the_owners_hold_is_said(self):
        (self.state / "hold.json").write_text(json.dumps({"since": "x", "note": "a game"}))
        out = self.show()
        self.assertIn("Queue 0 waiting for the GPU, the owner's hold is on\n", out)
        self.assertNotIn("a game", out)

    def test_an_empty_card_names_no_job(self):
        self.card()
        self.assertTrue(self.show().startswith("GPU   no job, 87% load, VRAM 14.2 of 16.0 GiB\nQueue 0 waiting"))
        self.card("1, 1024, 2048\n2, 1024, 2048\n3, 0, 0\n")
        self.assertTrue(self.show().startswith("GPU   no job, card 1: 1% load, VRAM 1.0 of 2.0 GiB\n      card 2: 2% load, VRAM 1.0 of 2.0 GiB\n      and 1 more card\nQueue"))
        (self.state / "holder.json").write_text("{")
        self.assertTrue(self.show().startswith("GPU   the running job's record cannot be read, see turnstile.py status\n      card 1:"))

    def test_who_was_active_in_the_last_hour_and_who_waits(self):
        self.event(-500, "early", "status", text="Long ago")
        self.event(-300, "alice", "status", text="Writing")
        self.event(-90, "gone", "status", text="Bye")
        self.event(-61, "late", "msg", to="all", text="x")
        self.event(-55, "back", "status", text="An older line")
        self.event(-50, "alice", "msg", to="all", text="Still at it")
        self.event(-40, "new", "claim", path="~/x")
        self.event(-30, "left", "status", text="Done")
        self.event(-29, "left", "retire", name="left")
        self.event(-28, "back", "retire", name="back")
        self.event(-27, "back", "status", text="Blocked by the review")
        self.event(-26, "lead", "retire", name="gone")
        self.event(-25, "lead", "status", text="")
        for _ in range(3):  # enough messages, so that only the older status lines are still looked for
            self.event(-24, "lead", "msg", to="all", text="Hello")
        out = self.show()
        self.assertIn("Tasks 4 agents active in the last hour, 1 waiting\nWaits back: Blocked by the review\nDoes  alice: Writing\nDoes  lead: no status found\nDoes  new: no status found\n", out)

    def test_a_crowd_on_the_board_is_counted_and_every_line_fits(self):
        for n in range(11):
            self.event(-30 + n, f"agent{n:02}" + "-long" * 6 * (n == 0), "status", text="word " * 60 if n % 2 else "I wait for " + "x" * 300)
            self.event(-30 + n, f"agent{n:02}", "claim", path="/data/" + "deep/" * 40)
            self.event(-30 + n, f"agent{n:02}", "msg", to="all", text=f"message {n} " + "word " * 60)
        for n in range(6):
            self.record("queue/*.json", f"q{n}")
            self.record("capped/*.json", f"c{n}")
            self.record(f"slots/normal-{n}.json", "worker-with-a-long-name-" + "abcdef"[n])
            self.record("waiting/*.wait", f"w{n}", None, kind="cap", waiting_for="needs 8 GiB")
        out = self.show()
        self.assertLessEqual(max(map(len, out.splitlines())), 72)
        self.assertEqual(len(self.lines("Waits", out)) + len(self.lines("Does", out)), 8)
        self.assertEqual([line[:12] for line in self.lines("Waits", out)][:2], ["Waits agent0"] * 2)
        self.assertEqual(self.lines("      and", out), ["      and 2 more", "      and 3 more", "      and 4 more", "      and 3 more"])
        self.assertEqual([line[12:39] for line in self.lines("Msg", out)], ["agent10 > all: message 10 w", "agent09 > all: message 9 wo", "agent08 > all: message 8 wo"])
        self.assertEqual(self.lines("Owns", out)[-1], "Owns  and 8 more folders")
        self.assertEqual(len(self.lines("Owns", out)), 4)

    def test_folders_given_back_are_gone_and_old_ones_are_counted(self):
        first = self.event(-5000, "alice", "claim", path="~/old")
        self.event(-4000, "bob", "claim", path="~/older-too")
        back = self.event(-100, "carol", "claim", path="~/back")
        self.event(-90, "dave", "claim", path="~/kept")
        self.event(-80, "carol", "release", claim=back)
        self.assertEqual(self.lines("Owns", self.show()), ["Owns  dave: ~/kept", "Owns  2 claims older than a day"])
        self.event(-70, "alice", "release", claim=first)
        self.assertEqual(self.lines("Owns", self.show()), ["Owns  dave: ~/kept", "Owns  1 claim older than a day"])

    def test_damaged_lines_of_the_board_are_passed_over(self):
        self.event(-9, "alice", "status", text="Fine")
        now = dt.datetime.now(dt.timezone.utc).isoformat().encode()
        with open(self.board / "board.jsonl", "ab") as f:
            for line in (b"{", b"[]", b"5", b"\xff\xfe", b'{"type": "status"}', b'{"type": "claim", "from": "x", "ts": "%s", "id": [1], "path": 5}' % now,
                         b'{"type": "retire", "from": "x", "ts": "%s", "name": ["alice"]}' % now, b'{"type": "status", "from": "x", "ts": "soon", "text": "a"}',
                         b"[" * 100_000, b"[" * 50_000,
                         json.dumps({"type": "status", "from": "x", "ts": dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(), "text": "no zone"}).encode()):
                f.write(line + b"\n")
        self.event(-8, "bob", "msg", to=None, text=7)
        with open(self.board / "board.jsonl", "ab") as f:
            f.write(json.dumps({"id": 99, "type": "status", "from": "half", "ts": dt.datetime.now(dt.timezone.utc).isoformat(), "text": "no end yet"}).encode())
        out = self.show()
        self.assertIn("Tasks 2 agents active in the last hour, 0 waiting\nDoes  alice: Fine\nDoes  bob: no status found\n", out)
        self.assertRegex(out, r"\nMsg   \d\d:\d\d bob > : \nUpdated")

    def raw(self, *lines: bytes):
        with open(self.board / "board.jsonl", "ab") as f:
            f.write(b"".join(line + b"\n" for line in lines))

    def test_a_line_with_a_wrong_time_changes_nothing_for_the_others(self):
        self.event(-9, "alice", "status", text="Fine")
        self.event(4, "bob", "status", text="A clock a little ahead")
        self.event(60 * 24 * 300, "carol", "status", text="From next year")
        for ts in ("2020-01-01T00:00:00+00:00", "0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"):
            self.raw(json.dumps({"id": 90, "ts": ts, "from": "dave", "type": "status", "text": "x"}).encode())
        for ts in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"):
            self.raw(json.dumps({"id": 91, "ts": ts, "from": "dave", "type": "msg", "to": "all", "text": "x"}).encode())
        self.assertIn("Tasks 2 agents active in the last hour, 0 waiting\nDoes  alice: Fine\nDoes  bob: A clock a little ahead\nCapped 0 running without the GPU\n"
                      "RAM   21 of 62 GiB free\nMsg   none found\n", self.show())

    def test_a_claim_is_given_back_by_its_number_only(self):
        self.assertEqual(self.event(-9, "alice", "claim", path="~/songs"), 1)
        self.event(-8, "bob", "release", claim=True)  # Python takes True for 1
        self.assertEqual(self.lines("Owns", self.show()), ["Owns  alice: ~/songs"])

    def test_of_a_large_board_only_the_end_is_read_and_the_box_says_at_least(self):
        self.event(-5000, "alice", "claim", path="~/beyond-the-part-that-is-read")
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=4000)).isoformat()
        self.raw(*[json.dumps({"id": 5, "ts": old, "from": "bob", "type": "msg", "to": "all", "text": "x" * 900}).encode()] * 4600)
        self.event(-3000, "bob", "claim", path="~/old")
        self.event(-9, "carol", "status", text="Fine")
        self.assertGreater((self.board / "board.jsonl").stat().st_size, widget.BOARD_BYTES)
        out = self.show()
        self.assertIn("Tasks 1 agent active in the last hour, 0 waiting\nDoes  carol: Fine\n", out)
        self.assertEqual(self.lines("Owns", out), ["Owns  at least 1 claim older than a day"])

    def test_a_part_that_begins_within_the_hour_or_the_day_says_at_least(self):
        for n in range(40):
            self.event(-200 + n, "alice", "claim", path=f"~/{n:03}")
        for n in range(40):
            self.event(-50 + n, "bob", "claim", path=f"~/{n:03}")
        now = dt.datetime.now(dt.timezone.utc)
        with mock.patch.dict(os.environ, self.env):
            for size, tasks, owns in ((widget.BOARD_BYTES, "Tasks 1 agent", "Owns  and 77 more"), (6500, "Tasks 1 agent", "Owns  and at least"), (2500, "Tasks at least 1 agent", "Owns  and at least")):
                with mock.patch.object(widget, "BOARD_BYTES", size):
                    board = widget.read_board(now)
                    self.assertTrue(widget.tasks_block(board, now)[0].startswith(tasks), size)
                    self.assertTrue(widget.board_block(board, now)[3].startswith(owns), size)
            with mock.patch.object(widget, "BOARD_BYTES", 50):  # not one whole line
                self.assertEqual(widget.tasks_block(widget.read_board(now), now), ["Tasks at least 0 agents active in the last hour"])

    def test_a_line_that_is_far_too_long_is_passed_over(self):
        self.event(-9, "alice", "status", text="Fine")
        self.event(-8, "bob", "status", text="x" * 1000 + " waiting")
        self.event(-7, "carol", "status", text="x" * 70_000)
        out = self.show()
        self.assertIn("Tasks 2 agents active in the last hour, 0 waiting\n", out)
        self.assertNotIn("carol", out)

    def test_a_pipe_in_the_place_of_the_board_does_not_hold_the_widget_up(self):
        os.mkfifo(self.board / "board.jsonl")
        self.assertIn("Tasks no agent board found", self.show())

    def test_what_the_board_says_cannot_format_or_start_anything(self):
        self.event(-3, "a<b>|x", "status", text="<b>bold</b> | bash='true'\x1b[2J")
        self.event(-2, "bob", "msg", to="all|x", text="<img src='http://203.0.113.77/x.png'>")
        self.event(-1, "bob", "claim", path="~/a|b<c>\n")
        out = self.show()
        self.assertNotRegex(out, "[<|\x1b]")
        self.assertEqual(len(self.lines("Does", out)), 2)

    def test_slots_and_the_reserved_window_follow_the_settings(self):
        settings = json.loads((HERE.parent / "turnstile.json").read_text(encoding="utf-8"))
        now = dt.datetime.now(dt.timezone.utc)
        at = lambda minutes: (now + dt.timedelta(minutes=minutes)).strftime("%H:%M")  # noqa: E731
        path = self.dir / "own settings.json"
        for start, end, shown in ((90, 120, f"Next reserved {at(90)} to {at(120)}"), (-30, 30, f"Reserved until {at(30)}, no other GPU job starts")):
            path.write_text(json.dumps({**settings, "normal_slots": 3, "windows": [{"name": S["word"], "start": at(start), "end": at(end)}]}))
            out = self.show(TURNSTILE_CONFIG=str(path))
            self.assertIn("Workers 0 of 3\n", out)
            self.assertRegex(re.sub(r"(reserved|until|to) [A-Z][a-z]{2} ", r"\1 ", out), f"\n{shown}\n")  # over midnight the day is named
            self.assertNotIn(S["word"], out)
        self.assertNotIn("eserved", self.show())
        path.write_text("{")
        out = self.show(TURNSTILE_CONFIG=str(path))
        self.assertIn("Workers 0 of 6\n", out)

    def test_the_busy_share_leaves_out_what_the_widget_used_itself(self):
        with mock.patch.object(widget, "ticks", return_value=(10, 200, 140, 15)), mock.patch.object(widget.time, "sleep"):
            self.assertRegex(widget.processor_line((0, 100, 80, 5)), r"^CPU   30% busy, load ")
            self.assertRegex(widget.processor_line((0, 200, 140, 15)), r"^CPU   load ")
            self.assertRegex(widget.processor_line((0, 199, 140, 5)), r"^CPU   0% busy, ")
        self.assertRegex(widget.processor_line(None), r"^CPU   load [\d.]+ of \d+ threads?$")
        with mock.patch.object(widget, "PROC", self.proc):
            self.assertIsNone(widget.ticks())
            (self.proc / "stat").write_text("cpu  100 0 100 700 100 0 0 0 5 5\n")
            self.assertEqual(widget.ticks()[1:3], (1000 / os.sysconf("SC_CLK_TCK"), 800 / os.sysconf("SC_CLK_TCK")))

    def test_one_part_that_fails_leaves_the_others(self):
        class Odd:
            STATE = self.state
            def __getattr__(self, name):  # noqa: E301
                raise RuntimeError("synthetic")
        self.record("capped/*.json")
        with mock.patch.object(widget, "load_turnstile", return_value=Odd()), mock.patch.object(widget, "SMI", str(self.smi)), mock.patch.object(widget, "DRM", self.drm):
            for short in (True, False):
                text = "\n".join(widget.report(short)[0])
                self.assertIn("Queue: cannot be read, see turnstile.py status\nJobs: the folder capped cannot be read, see turnstile.py status\n", text)
                self.assertRegex(text, r"(Memory free|RAM)")


@unittest.skipUnless(sys.platform.startswith("linux"), "the made-up /proc and the fake nvidia-smi are for Linux")
class Parts(Case):
    """Pieces that a whole run shows badly."""

    def setUp(self):
        super().setUp()
        for name, value in (("PROC", self.proc), ("SMI", str(self.smi)), ("DRM", self.drm)):
            patch = mock.patch.object(widget, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_each_agent_is_known_by_its_program(self):
        for n, (name, shown) in enumerate(widget.AGENTS.items()):
            for k, words in enumerate(([name], [f"/data/x/bin/{name}", "--flag"], ["node", f"/usr/bin/{name}"], ["node", "--no-warnings", f"/x/{name}.js"], [f"/x/python3.14", "-I", f"/x/bin/{name}"], ["python3", f"/x/{name}"])):
                pid = 10_000 + 10 * n + k
                self.process(pid, 1, *words)
                self.process(pid + 5_000, pid, "sh")
                self.assertEqual(widget.started_by(pid + 5_000), shown, words)

    def test_the_nearest_agent_counts_and_the_process_itself_does_not(self):
        self.process(10, 1, "claude")
        self.process(11, 10, "codex")
        self.process(12, 11, "bash")
        self.process(13, 12, "gemini")
        self.assertEqual(widget.started_by(13), "Codex")

    def test_editors_shells_and_files_that_only_mention_an_agent_are_none(self):
        for n, words in enumerate((["/usr/share/code/code", "--type=extensionHost"], ["cursor"], ["vim", "claude"], ["bash", "-c", "claude"], ["bash", "/x/claude"], ["python3", "-c", "claude"], ["node", "-e", "codex"], ["node"], ["node", "server.js", "codex"],
                                   ["tail", "-f", "/x/codex"], ["claude-desktop"], ["python3", "/x/pi.py"], ["python3", "/x/claude/run.py"], [""], [])):
            self.process(20 + 2 * n, 1, *words)
            self.process(21 + 2 * n, 20 + 2 * n, "sh")
            self.assertIsNone(widget.started_by(21 + 2 * n), words)

    def test_a_circle_or_a_hole_in_the_process_list_ends(self):
        self.process(30, 31, "a")
        self.process(31, 30, "b")
        self.process(32, 33, "c")
        self.assertIsNone(widget.started_by(30))
        self.assertIsNone(widget.started_by(32))
        self.assertIsNone(widget.started_by(None))

    def test_only_a_number_leads_into_the_process_list(self):
        trap = self.dir / "trap"
        trap.mkdir()
        os.mkfifo(trap / "cmdline")  # to open it would wait without end
        (trap / "stat").write_text("1 (x) S 5 1")
        for pid in (str(trap), f"../trap", "5", "1\0", True, -5, 0, 2.5, None, [5]):
            self.assertEqual((widget.argv(pid), widget.parent(pid)), ([], 0), pid)

    def test_an_endless_command_line_is_read_only_at_its_start(self):
        self.process(50, 1, "python3", "x" * 300_000)
        self.assertLess(sum(map(len, widget.argv(50))), 70_000)

    def test_a_name_with_brackets_and_spaces_in_stat(self):
        self.process(41, 1, "claude")
        self.process(42, 41, "x", comm="a) S 1 (b")
        self.assertEqual(widget.started_by(42), "Claude Code")

    def test_waybars_texts_are_safe_as_markup(self):
        with mock.patch.object(widget, "report", return_value=(["a<b>", "c&d"], "<e>")), contextlib.redirect_stdout(io.StringIO()) as out:
            widget.main(["--waybar"])
        self.assertEqual(json.loads(out.getvalue()), {"text": "&lt;e&gt;", "tooltip": "<tt>a&lt;b&gt;\rc&amp;d</tt>"})

    def test_argos_gets_a_few_words_then_a_menu_of_plain_text(self):
        with mock.patch.object(widget, "report", return_value=(["GPU   a", "      b"], "GPU 87%")), contextlib.redirect_stdout(io.StringIO()) as out:
            widget.main(["--argos"])
        plain = "useMarkup=false emojize=false ansi=false unescape=false"
        self.assertEqual(out.getvalue(), f"GPU 87% | dropdown=false {plain}\n---\nGPU   a | font=monospace trim=false {plain}\n      b | font=monospace trim=false {plain}\n")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            widget.main(["--argos", "--waybar"])

    def test_the_command_begins_where_turnstiles_own_options_end(self):
        starts = (["--max", "5", "--owner", "run"], ["--flatpak", "--max", "5", "--owner=alice"], ["--flat", "--ram", "8"], ["--max", "5", "--"], ["--flatpak", "--"], ["--owner", "--x", "--"])
        jobs = ((["grep", "-F", "--", S["word"], "x.txt"], "grep"), (["vault", "run", "--", S["word"]], "vault"), (["python3", "train.py"], "train.py"),
                (["/data/alice/My Files/render", "x" * 300], "render"))  # its record is cut, and as a joined text it would be "a program"
        for n, (start, (words, shown)) in enumerate(((s, j) for s in starts for j in jobs), start=60):
            self.process(n, 1, "python3", "-B", "turnstile.py", "cap", *start, *words)
            for record in ({"pid": n}, {"pid": n, "command": " ".join(words)[:200]}):
                self.assertEqual(widget.job_parts(record)[1], shown, (start, record))

    def test_a_process_that_says_something_else_than_the_record_is_not_believed(self):
        self.process(60, 1, "python3", "turnstile.py", "cap", "--owner", "alice", S["word"])
        self.assertEqual(widget.job_parts({"pid": 60, "command": "python3 train.py"})[1], "train.py")
        self.process(61, 1, "python3", "other.py", "--", S["word"])
        self.assertIsNone(widget.job_parts({"pid": 61})[1])

    def test_an_nvidia_smi_that_hangs_is_ended_with_nothing_left(self):
        self.card(script=f"#!/bin/sh\necho $$ >> '{self.dir}/pids'\nexec sleep 60\n")
        with mock.patch.object(widget, "SMI_SECONDS", 0.4):
            start = time.monotonic()
            self.assertEqual(widget.smi("a", "b"), [[], []])
        self.assertLess(time.monotonic() - start, 5)
        pids = (self.dir / "pids").read_text().split()
        self.assertEqual(len(pids), 2)
        for pid in pids:
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(pid), 0)
                self.fail("nvidia-smi was left behind")


if __name__ == "__main__":
    unittest.main()
