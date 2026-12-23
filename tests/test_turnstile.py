#!/usr/bin/env python3
"""Tests for turnstile.py.

What matters: one GPU job at a time; the owner's hold stops new starts and status says when the GPU is ready;
registered research with its task goes before other work and each class is first come, first served; nothing starts
into a reserved window, while a reserved run is still going or its state cannot be read (an unknown state included),
without the declared GPU memory free, or before its RAM cap fits beside the reserve, workers included; a short run past
its deadline takes a free normal slot or is stopped, with SIGKILL if it ignores SIGTERM; a short run moved to a normal
slot keeps it after its launcher dies, while a stale slot record or a reused pid does not hold a slot; a waiting worker
that is interrupted exits 130; refusals for bad research claims (including no task), long short-runs and out-of-range
RAM caps; a waiting job clears stale tickets; nvidia-smi output with commas in a process name still parses; a record is
replaced whole, so a reader never sees part of one. Status only reads: it changes and removes nothing, so it never
removes a holder record it read as stale even when a new GPU job has replaced it meanwhile; hold names only a holder
that still runs. The grant is held until every process of the job has ended: also when
writing the job's record fails after it has started; with memory groups off, for the processes the job left behind;
and when Turnstile itself was killed and the job's main process has ended while another of its processes lives (in the
job's session, or its memory group). After a failed record write and a killed Turnstile, the GPU lock stays with every
process that kept the descriptor the job inherited. A slot or GPU holder record that cannot be read keeps its grant
taken, and status says so. At its deadline a short run whose normal-slot record cannot be written is stopped; a failed log or terminal
write never keeps a short run from being stopped, nor ends a wait for a job's processes early. With memory groups (the
MemoryGroups class repeats every test with them on): each job runs in its own group with its cap, outside the caller's;
a job that outgrows its cap is stopped alone, with exit 137 and a logged reason; the GPU lock stays with a job whose
Turnstile process was killed; a group whose state cannot be read keeps the grant; the job's peak memory is recorded.
Temporary paths may contain spaces. A command found on the path that cannot be started is refused with 2 also with
memory groups on (the first read's F03): the exec step in the job's scope reports the failed exec, and a job whose
memory group systemd-run cannot start is refused with 2 too (against a fake systemd-run); through the exec step the
job keeps its own status, output, signals and locale, and holds no descriptor of Turnstile's.
Default caps: each shipped default cap, and the fallback for a missing one, is 8 GiB and fits beside the reserve where
24 does not; an asked-for cap that does not fit still waits. A job that waits says why in status, with its cap and
whether that is the settings' default; its record goes when it starts or is interrupted; a record whose job has gone is
left out by status and removed by the next job that begins to wait; a file that is no such record is left alone; a
record that cannot be written leaves the wait as it is; a GPU job's ticket is never rewritten.
The --flatpak guard (FlatpakGuard, against fakes; FlatpakGuardLive, for real where bwrap, xdg-dbus-proxy and the
standard session bus are there): it is refused before any wait where it cannot work; its bus lets through named keyring
calls and nothing else; the payload starts only once the bus is ready and never without it; the proxy ends after every
process of the job; the lock descriptors reach the job; a job without --flatpak starts as before.
A job that could never start is refused with 2 before it is queued, while a GPU reading that fails for now still waits;
every word reaches the job as written, dollar and percent signs included; one Ctrl+C in a terminal reaches the job once,
and what the terminal does not reach gets it from Turnstile, within the job's own memory group only; the job's own GPU programs are not listed as outside; and two time zones do not turn the queue round.
Not separately tested: the second admission check made while holding the lock (its race window is too narrow).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import io
import json
import os
import pathlib
import pty
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
TOOL = HERE.parent / "turnstile.py"
sys.path.insert(0, str(HERE.parent))

import turnstile  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=1))
WIN = [{"name": "morning", "start": "05:55", "end": "06:45"}]
REG = {"projects": [{"id": "project-a", "lane": "lane1", "status": "published"},
                    {"id": "support-tool", "lane": "support", "status": "active"},
                    {"id": "old-project", "lane": "lane0", "status": "closed"}]}

AVAILABLE = 35.2  # GiB: a cap of 24 GiB does not fit beside the 12 GiB reserve, the shipped default of 8 does
SHIPPED = HERE.parent / "turnstile.json"


def groups_work() -> bool:
    try:
        return subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--collect", "--", "true"],
                              capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def at(h, m, day=11):
    return dt.datetime(2026, 10, day, h, m, tzinfo=TZ)


class Broken(io.StringIO):
    """A terminal that has gone away: every write fails."""

    def write(self, _text):
        raise OSError("synthetic: the terminal has gone")


def press_ctrl_c(test, env, *args):
    """Turnstile with these arguments in a terminal of its own, and one Ctrl+C there once the job says ready: what it
    printed, and its status."""
    ours, theirs = pty.openpty()
    p = subprocess.Popen([sys.executable, str(TOOL), *args], env=env, stdin=theirs, stdout=theirs, stderr=theirs,
                         start_new_session=True, preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
    test.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
    os.close(theirs)
    out, pressed = b"", False
    with contextlib.suppress(OSError):  # the terminal's last program has gone
        while part := os.read(ours, 4096):
            out += part
            if not pressed and b"ready" in out:
                pressed = True
                time.sleep(0.3)
                os.write(ours, b"\x03")
    os.close(ours)
    return out.decode(errors="replace"), p.wait(timeout=30)


# A job that says whether an interrupt reached it, and the ways in which one leaves the terminal's foreground group.
WATCHES = ("import signal, time\nseen = []\nsignal.signal(signal.SIGINT, lambda *_: seen.append(1))\nprint('ready', flush=True)\n"
           "end = time.monotonic() + 8\nwhile not seen and time.monotonic() < end:\n    time.sleep(0.05)\n"
           "print('stopped' if seen else 'never reached')\n")
AWAY = {
    "timeout as the job": ["timeout", "20", sys.executable, "-c", WATCHES],
    "timeout inside a script": ["sh", "-c", 'timeout 20 "$0" -c "$1"; echo script done', sys.executable, WATCHES],
    "a session of its own": [sys.executable, "-c", "import subprocess, sys\np = subprocess.Popen([sys.executable, '-c', sys.argv[1]], "
                             "start_new_session=True)\ntry:\n    p.wait()\nexcept KeyboardInterrupt:\n    pass\n", WATCHES],
}


def catches(pid: int, signum: int) -> bool:
    """Whether the process has installed a handler for the signal (SigCgt in /proc/PID/status)."""
    try:
        for line in pathlib.Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("SigCgt:"):
                return bool(int(line.split()[1], 16) >> (signum - 1) & 1)
    except OSError:
        pass
    return False


class PureFunctions(unittest.TestCase):
    def test_a_waiting_record_that_failed_is_tried_again_and_no_failure_reaches_the_wait(self):
        path = mock.MagicMock()
        for part in ("waiting_jobs", "write_json"):
            for error in (PermissionError("synthetic"), RecursionError("synthetic"), ValueError("synthetic")):
                record = {"id": "a"}
                with self.subTest(part=part, error=error), mock.patch.object(turnstile, "waiting_jobs") as clean, \
                        mock.patch.object(turnstile, "write_json") as write:
                    {"waiting_jobs": clean, "write_json": write}[part].side_effect = [error, None]
                    for _look in range(4):  # the reason stays the same: written until a write succeeds, then no more
                        turnstile.note_wait(path, record, "needs 1 GiB")
                    self.assertEqual(write.call_count, 2 if part == "write_json" else 1)
                    self.assertEqual(record["waiting_for"], "needs 1 GiB")
                    turnstile.note_wait(path, record, "all 6 normal slots in use")
                    self.assertEqual(write.call_args.args[1]["waiting_for"], "all 6 normal slots in use")

    def test_order_classes_then_first_come(self):
        t = [{"id": "a", "class": "other", "enqueued_at": "1"}, {"id": "b", "class": "research", "enqueued_at": "2"},
             {"id": "c", "class": "other", "enqueued_at": "0"}, {"id": "d", "class": "scheduled", "enqueued_at": "3"}]
        self.assertEqual([x["id"] for x in turnstile.order(t)], ["d", "b", "c", "a"])

    def test_window(self):
        self.assertIsNotNone(turnstile.window_block(at(6, 10), WIN, 5, "other"))         # inside the window
        self.assertIsNone(turnstile.window_block(at(5, 0), WIN, 50, "research"))        # ends 05:50, before it opens
        self.assertIsNotNone(turnstile.window_block(at(5, 0), WIN, 60, "research"))     # would run into it
        self.assertIsNone(turnstile.window_block(at(6, 10), WIN, 30, "scheduled"))      # the scheduled runs own it
        self.assertIsNone(turnstile.window_block(at(7, 0), WIN, 30, "other"))
        self.assertIsNotNone(turnstile.window_block(at(23, 0), WIN, 7 * 60, "other"))   # crosses midnight into it
        late = [{"name": "night", "start": "23:30", "end": "00:30"}]
        self.assertIsNotNone(turnstile.window_block(at(0, 10, 12), late, 5, "other"))   # window over midnight

    def test_research_claims(self):
        self.assertTrue(turnstile.research_ok("project-a", REG)[0])
        for bad in (None, "", "support-tool", "old-project", "no-such-project"):
            self.assertFalse(turnstile.research_ok(bad, REG)[0], bad)

    def test_unreadable_reserved_states_block(self):
        windows = [{"name": "sweep", "start": "05:55", "end": "06:45", "units": ["sweep.service"]}]
        unreadable = "the state of the reserved runs cannot be read"
        for stdout, code, expected in (("unknown\n", 1, unreadable), ("maintenance\n", 3, unreadable), ("", 0, unreadable),
                                       ("active\n", 0, "reserved run sweep.service is running"), ("inactive\n", 3, None),
                                       ("failed\n", 3, None)):
            with self.subTest(stdout=stdout):
                done = subprocess.CompletedProcess(["systemctl"], code, stdout, "")
                with mock.patch.object(turnstile.subprocess, "run", return_value=done):
                    self.assertEqual(turnstile.reserved_running(windows), expected)

    def test_an_unreadable_memory_group_keeps_the_grant(self):
        answers = [subprocess.TimeoutExpired(["systemctl"], 20), subprocess.CompletedProcess(["systemctl"], 1, "unknown\n", ""),
                   subprocess.CompletedProcess(["systemctl"], 0, "active\n", ""),
                   subprocess.CompletedProcess(["systemctl"], 3, "inactive\n", "")]
        with mock.patch.object(turnstile.subprocess, "run", side_effect=answers) as run, \
                mock.patch.object(turnstile.time, "sleep"), mock.patch.object(turnstile, "log"), \
                contextlib.redirect_stderr(io.StringIO()):
            turnstile.wait_for_scope("turnstile-test-scope", {"id": "t", "owner": "t"})
        self.assertEqual(run.call_count, 4)  # it returned only once systemd reported the group inactive

    def test_dead_or_reused_pids_do_not_count(self):
        me = os.getpid()
        self.assertTrue(turnstile.job_alive({"pid": me}))
        self.assertTrue(turnstile.job_alive({"pid": me, "pid_started": turnstile.proc_start(me)}))
        self.assertFalse(turnstile.job_alive({"pid": me, "pid_started": "0"}))  # the pid now names another process
        self.assertFalse(turnstile.job_alive({"pid": 999999999, "child_pid": 999999998}))

    def test_records_are_replaced_whole(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "normal-0.json"
            turnstile.write_json(path, {"id": "first", "pid": 1})
            with open(path, encoding="utf-8") as reader:  # opened before the rewrite
                turnstile.write_json(path, {"id": "second", "pid": 2})
                self.assertEqual(json.loads(reader.read())["id"], "first")  # the earlier record stayed whole
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["id"], "second")
            with mock.patch.object(turnstile.os, "replace", side_effect=OSError("synthetic: the rename failed")):
                with self.assertRaises(OSError):
                    turnstile.write_json(path, {"id": "third", "pid": 3})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["id"], "second")
            self.assertEqual([p.name for p in pathlib.Path(folder).iterdir()], ["normal-0.json"])  # no temporary file left

    def test_a_live_session_keeps_a_job_alive(self):
        p = subprocess.Popen(["sleep", "5"], start_new_session=True)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.assertTrue(turnstile.job_alive({"pid": 999999999, "session": p.pid}))
        p.kill()
        p.wait()
        self.assertFalse(turnstile.job_alive({"pid": 999999999, "session": p.pid}))

    def test_a_wait_survives_failed_terminal_and_log_writes(self):
        answers = [subprocess.CompletedProcess(["systemctl"], 1, "unknown\n", ""),
                   subprocess.CompletedProcess(["systemctl"], 0, "active\n", ""),
                   subprocess.CompletedProcess(["systemctl"], 3, "inactive\n", "")]
        with mock.patch.object(turnstile.subprocess, "run", side_effect=answers) as run, \
                mock.patch.object(turnstile.time, "sleep"), \
                mock.patch.object(turnstile, "log", side_effect=OSError("synthetic: the state folder is full")), \
                contextlib.redirect_stderr(Broken()):
            turnstile.wait_for_scope("turnstile-test-scope", {"id": "t", "owner": "t"})
        self.assertEqual(run.call_count, 3)  # it went on waiting until systemd reported the group inactive

    def test_the_shipped_default_caps_fit_beside_the_reserve(self):
        shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
        for key in ("job_ram_gib", "worker_ram_gib"):
            self.assertLessEqual(shipped[key] + shipped["ram_reserve_gib"], AVAILABLE, key)
            self.assertEqual(shipped[key], 8, key)  # the value the README gives

    def test_a_missing_default_falls_back_to_a_cap_that_fits(self):
        for key in ("job_ram_gib", "worker_ram_gib"):
            ram, why = turnstile.ram_cap(argparse.Namespace(ram=None), {"ram_cap_max_gib": 44}, key)
            self.assertEqual(why, "")
            self.assertLessEqual(ram + 12, AVAILABLE, key)
            self.assertEqual(ram, 8, key)  # as in the shipped settings

    def test_no_word_of_the_job_reaches_systemd_run_with_a_dollar_sign(self):
        """systemd-run replaces ${NAME}, $NAME and $$ in the words it is given (with --scope since systemd 258)."""
        for word in ("${X}", "$X", "$$", "a$b", "%24", "%2524"):
            with self.subTest(word=word):
                command = turnstile.with_exec_step(["systemd-run", "--", "job", word], 3)
                self.assertEqual([w for w in command if "$" in w], [])

    def test_a_ctrl_c_is_passed_on_inside_the_job_s_own_memory_group_only(self):
        """Until systemd-run has moved the job's process, it is still in the terminal's memory group, with the person's
        other programs."""
        other = subprocess.Popen(["sleep", "30"], start_new_session=True)
        self.addCleanup(lambda: (other.kill(), other.wait()))
        with tempfile.TemporaryDirectory() as folder:
            for name, sent in (("turnstile-cap-1.scope", [mock.call(other.pid, signal.SIGINT)]), ("app-terminal.scope", [])):
                below = pathlib.Path(folder) / name / "below"
                below.mkdir(parents=True)
                (below.parent / "cgroup.procs").write_text(f"{os.getpid()}\n")
                (below / "cgroup.procs").write_text(f"{other.pid}\n")
                with self.subTest(group=name), mock.patch.object(turnstile, "cgroup_of", return_value=below.parent), \
                        mock.patch.object(turnstile.os, "kill") as kill:
                    turnstile.interrupt_the_rest(os.getpid(), "turnstile-cap-1")
                    self.assertEqual(kill.call_args_list, sent)
        turnstile.interrupt_the_rest(2 ** 22 + 1, "turnstile-cap-1")  # a process that has gone: nothing, and no error

    def test_a_job_that_just_fits_the_card_and_the_machine_is_not_refused(self):
        with mock.patch.object(turnstile, "gpu_memory", return_value={"total": 16376, "free": 0}), \
                mock.patch.object(turnstile, "total_gib", return_value=20.0):
            for ram, mem, starts in ((8, 15864, True), (8, 15865, False), (8.1, 1, False), (8, None, True), (8.1, None, False)):
                with self.subTest(ram=ram, mem=mem):
                    why = turnstile.never_starts({}, ram, "--ram", mem)
                    self.assertEqual(why is None, starts, why)
            with mock.patch.object(turnstile, "SYSTEM", "macos"):  # there --mem counts towards the job's RAM
                self.assertIsNone(turnstile.never_starts({}, 7, "--ram", 1024))
                self.assertIn("--mem", turnstile.never_starts({}, 7, "--ram", 1025))
        with mock.patch.object(turnstile, "total_gib", return_value=None):  # a reading that fails refuses nothing
            self.assertIsNone(turnstile.never_starts({}, 1000, "--ram", None))


class Process(unittest.TestCase):
    groups = False

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.free = self.tmp / "free"
        self.free.write_text("12000")
        smi = self.tmp / "fake-smi"
        smi.write_text("#!/bin/sh\ncase \"$1\" in --query-gpu*) echo \"16376, 1000, $(cat %s)\";;\n"
                       "*) echo '4321, /opt/browser/browser --type=gpu-process --x=a,b,c, 134'; echo '777, ollama, 9000';; esac\n"
                       % shlex.quote(str(self.free)))
        smi.chmod(0o755)
        self.meminfo = self.tmp / "meminfo"
        self.set_available(60)
        self.unit_state = self.tmp / "unit-state"
        self.unit_state.write_text("inactive")
        unitctl = self.tmp / "fake-systemctl"
        unitctl.write_text("#!/bin/sh\nshift 2\nfor u in \"$@\"; do cat %s; echo; done\n" % shlex.quote(str(self.unit_state)))
        unitctl.chmod(0o755)
        self.cfg = self.tmp / "turnstile.json"
        self.write_config()
        reg = self.tmp / "registry.json"
        reg.write_text(json.dumps(REG))
        self.env = {**os.environ, "TURNSTILE_STATE": str(self.tmp / "state"), "TURNSTILE_CONFIG": str(self.cfg),
                    "TURNSTILE_SMI": str(smi), "TURNSTILE_REGISTRY": str(reg), "TURNSTILE_MEMINFO": str(self.meminfo),
                    "TURNSTILE_UNITCTL": str(unitctl)}
        self.events = self.tmp / "events"

    def write_config(self, **changes):
        cfg = {"normal_slots": 1, "short_slots": 1, "short_max_minutes": 15, "poll_seconds": 0.1, "memory_margin_mib": 0,
               "memory_groups": self.groups, "job_ram_gib": 1, "worker_ram_gib": 1, "ram_cap_max_gib": 44,
               "ram_reserve_gib": 12, "swap_cap_gib": 0.25, "windows": []}
        self.cfg.write_text(json.dumps({**cfg, **changes}))

    def set_available(self, gib):
        tmp = self.meminfo.with_suffix(".new")
        tmp.write_text(f"MemTotal:       67108864 kB\nMemAvailable:   {int(gib * 1048576)} kB\n")
        tmp.replace(self.meminfo)

    def reap(self, p):
        if p.poll() is None:
            p.kill()
        p.wait()

    def script(self, name, seconds):
        events = shlex.quote(str(self.events))
        return ["--", "sh", "-c", f"echo start {name} $(date +%s.%N) >> {events}; sleep {seconds}; echo end {name} $(date +%s.%N) >> {events}"]

    def job(self, name, cls="other", project=None, mem=100, seconds=0.6):
        cmd = [sys.executable, str(TOOL), "run", "--class", cls, "--mem", str(mem), "--max", "5", "--owner", name]
        if project:
            cmd += ["--project", project, "--task", "packet-under-test"]
        p = subprocess.Popen(cmd + self.script(name, seconds), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.reap, p)
        return p

    def paused_job(self, function):
        """A GPU job that stops at its first call of the function once it is in the queue, until resume is there; the
        checks before the queue call it too, and pass."""
        ready, resume, finish = self.tmp / "admission-ready", self.tmp / "resume", self.tmp / "finish"
        output = self.tmp / "launcher.txt"
        wrapper = (f"import sys, time\nfrom pathlib import Path\nsys.path.insert(0, {str(TOOL.parent)!r})\n"
                   f"import turnstile as t\noriginal = t.{function}\n"
                   f"def pause(*args):\n    if not Path({str(self.tmp / 'state' / 'queue')!r}).exists(): return original(*args)\n"
                   f"    Path({str(ready)!r}).touch()\n    end = time.monotonic() + 10\n"
                   f"    while not Path({str(resume)!r}).exists():\n"
                   "        if time.monotonic() > end: raise RuntimeError('admission barrier timeout')\n"
                   "        time.sleep(0.01)\n    return original(*args)\n"
                   f"t.{function} = pause\nraise SystemExit(t.main(sys.argv[1:]))\n")
        job = (f"import time\nfrom pathlib import Path\nPath({str(self.events)!r}).touch()\n"
               f"end = time.monotonic() + 10\nwhile not Path({str(finish)!r}).exists():\n"
               "    if time.monotonic() > end: raise RuntimeError('job barrier timeout')\n    time.sleep(0.01)\n")
        with output.open("w") as out:
            p = subprocess.Popen([sys.executable, "-c", wrapper, "run", "--class", "other", "--mem", "1", "--max", "1",
                                  "--owner", "paused", "--", sys.executable, "-c", job],
                                 env=self.env, stdout=out, stderr=subprocess.STDOUT)
        self.addCleanup(self.reap, p)
        self.addCleanup(finish.touch)
        self.addCleanup(resume.touch)
        self.wait_for(ready)
        return p, resume, finish, output

    def worker(self, name, kind, minutes, command):
        cmd = [sys.executable, str(TOOL), "worker", "--kind", kind, "--max", str(minutes), "--owner", name, "--", *command]
        p = subprocess.Popen(cmd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.reap, p)
        return p

    def status(self):
        return subprocess.run([sys.executable, str(TOOL), "status"], env=self.env, capture_output=True, text=True, check=True).stdout

    def cap_job(self, name, seconds=0.3):
        cmd = [sys.executable, str(TOOL), "cap", "--max", "5", "--owner", name] + self.script(name, seconds)
        p = subprocess.Popen(cmd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.reap, p)
        return p

    def wait_for(self, path, seconds=30):
        until = time.time() + seconds
        while not path.exists() and time.time() < until:
            time.sleep(0.05)
        self.assertTrue(path.exists(), path)

    def wait_for_status(self, text, seconds=30):
        """Status as soon as it shows text."""
        until, out = time.time() + seconds, ""
        while time.time() < until:
            out = self.status()
            if text in out:
                return out
            time.sleep(0.1)
        self.fail(f"status never showed {text!r}:\n{out}")

    def read_events(self):
        rows = [line.split() for line in self.events.read_text().splitlines()] if self.events.exists() else []
        return [(r[0], r[1], float(r[2])) for r in rows]

    def log_events(self):
        return [json.loads(line) for line in (self.tmp / "state" / "log.jsonl").read_text().splitlines()]

    def test_one_at_a_time(self):
        procs = [self.job(f"j{i}") for i in range(3)]
        for p in procs:
            self.assertEqual(p.wait(timeout=30), 0)
        ev = sorted(self.read_events(), key=lambda e: e[2])
        running = 0
        for kind, _name, _t in ev:
            running += 1 if kind == "start" else -1
            self.assertLessEqual(running, 1)
        self.assertEqual(len(ev), 6)

    def test_research_goes_before_earlier_other(self):
        first = self.job("first", seconds=1.5)
        time.sleep(0.5)
        other = self.job("other")
        time.sleep(0.3)
        research = self.job("research", cls="research", project="project-a")
        for p in (first, other, research):
            self.assertEqual(p.wait(timeout=30), 0)
        starts = [n for k, n, _t in sorted(self.read_events(), key=lambda e: e[2]) if k == "start"]
        self.assertEqual(starts, ["first", "research", "other"])

    def test_hold_stops_new_starts(self):
        subprocess.run([sys.executable, str(TOOL), "hold", "--note", "game"], env=self.env, check=True, capture_output=True)
        p = self.job("held")
        time.sleep(1.0)
        self.assertFalse(self.events.exists())
        self.assertIn("on since", self.status())
        self.assertIn("ready, no Turnstile job is running", self.status())
        subprocess.run([sys.executable, str(TOOL), "release"], env=self.env, check=True, capture_output=True)
        self.assertEqual(p.wait(timeout=30), 0)
        self.assertTrue(self.events.exists())

    def test_hold_before_final_admission_keeps_the_job_waiting(self):
        p, resume, finish, output = self.paused_job("gpu_memory")
        held = subprocess.run([sys.executable, str(TOOL), "hold"], env=self.env, check=True, capture_output=True, text=True)
        self.assertIn("Nothing is running", held.stdout)
        resume.touch()
        until = time.monotonic() + 5
        while "the owner holds the GPU" not in output.read_text() and time.monotonic() < until:
            time.sleep(0.01)
        self.assertIn("the owner holds the GPU", output.read_text())
        self.assertFalse(self.events.exists())
        self.assertIsNone(p.poll())
        self.assertIn("ready, no Turnstile job is running", self.status())
        subprocess.run([sys.executable, str(TOOL), "release"], env=self.env, check=True, capture_output=True)
        self.wait_for(self.events)
        finish.touch()
        self.assertEqual(p.wait(timeout=30), 0)

    def test_hold_during_final_admission_waits_for_the_holder(self):
        p, resume, finish, _output = self.paused_job("grouped")
        requested = self.tmp / "hold-requested"
        wrapper = (f"import sys\nfrom pathlib import Path\nsys.path.insert(0, {str(TOOL.parent)!r})\n"
                   f"import turnstile\nPath({str(requested)!r}).touch()\nraise SystemExit(turnstile.main(['hold']))\n")
        held = subprocess.Popen([sys.executable, "-c", wrapper], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.reap, held)
        try:
            self.wait_for(requested)
            with self.assertRaises(subprocess.TimeoutExpired):
                held.wait(timeout=0.2)
            resume.touch()
            stdout, stderr = held.communicate(timeout=30)
            self.assertEqual(held.returncode, 0, stderr)
            self.assertIn("Still running: paused", stdout)
            self.assertNotIn("Nothing is running", stdout)
            self.wait_for(self.events)
            self.assertIn("not ready yet, paused is still running", self.status())
            finish.touch()
            self.assertEqual(p.wait(timeout=30), 0)
        finally:
            resume.touch()
            finish.touch()
            if held.poll() is None:
                held.kill()
            held.communicate(timeout=30)

    def test_waits_for_memory(self):
        self.free.write_text("1000")
        p = self.job("big", mem=8000)
        time.sleep(1.0)
        self.assertFalse(self.events.exists())
        self.free.write_text("12000")
        self.assertEqual(p.wait(timeout=30), 0)

    def test_waits_for_ram(self):
        self.set_available(12.5)  # 0.5 GiB beside the 12 GiB reserve; each job's cap is 1 GiB
        gpu, cpu = self.job("gpu"), self.cap_job("cpu")
        time.sleep(1.0)
        self.assertFalse(self.events.exists())
        self.set_available(20)
        self.assertEqual(gpu.wait(timeout=30), 0)
        self.assertEqual(cpu.wait(timeout=30), 0)
        self.assertEqual(sorted(n for k, n, _t in self.read_events() if k == "end"), ["cpu", "gpu"])

    def test_worker_waits_for_ram(self):
        self.set_available(12.5)  # 0.5 GiB beside the 12 GiB reserve; the worker's cap is 1 GiB
        w = self.worker("w", "normal", 5, self.script("w", 0.2)[1:])
        time.sleep(1.0)
        self.assertFalse(self.events.exists())
        self.set_available(20)
        self.assertEqual(w.wait(timeout=30), 0)
        self.assertTrue(self.events.exists())

    def test_reserved_run_blocks_until_it_finishes(self):
        later = dt.datetime.now() + dt.timedelta(hours=12)  # a one-minute clock window that cannot block here
        self.write_config(windows=[{"name": "sweep", "start": later.strftime("%H:%M"),
                                    "end": (later + dt.timedelta(minutes=1)).strftime("%H:%M"), "units": ["sweep.service", "board.service"]}])
        self.unit_state.write_text("active")  # a scheduled run going late or long
        other = self.job("other")
        time.sleep(1.0)
        self.assertFalse(self.events.exists())
        self.assertIn("Reserved runs: reserved run sweep.service is running", self.status())
        scheduled = self.job("scheduled", cls="scheduled")
        self.assertEqual(scheduled.wait(timeout=30), 0)  # the reserved runs' own class is not kept out
        self.unit_state.write_text("")  # unreadable state also blocks
        time.sleep(0.6)
        self.assertNotIn(("start", "other"), {(k, n) for k, n, _t in self.read_events()})
        self.unit_state.write_text("unknown")  # and so does a state systemd does not report as running or ended
        time.sleep(0.6)
        self.assertNotIn(("start", "other"), {(k, n) for k, n, _t in self.read_events()})
        self.assertIn("Reserved runs: the state of the reserved runs cannot be read", self.status())
        self.unit_state.write_text("inactive")
        self.assertEqual(other.wait(timeout=30), 0)

    def test_research_needs_its_task(self):
        r = subprocess.run([sys.executable, str(TOOL), "run", "--class", "research", "--project", "project-a", "--mem", "1",
                            "--max", "1", "--owner", "x", "--", "true"], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--task", r.stderr)
        r = subprocess.run([sys.executable, str(TOOL), "run", "--class", "research", "--project", "project-a", "--task",
                            "packet-under-test", "--mem", "1", "--max", "1", "--owner", "x", "--", "true"],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(any(e["event"] == "enqueued" and e.get("task") == "packet-under-test" for e in self.log_events()))

    def test_short_run_deadline_moves_or_stops(self):
        moved = self.worker("short-a", "short", 0.02, ["sleep", "2.5"])  # deadline 1.2 s, normal slot free
        time.sleep(1.8)
        self.assertIn("Worker slots (normal): 1 of 1 in use", self.status())
        self.assertEqual(moved.wait(timeout=30), 0)
        self.assertTrue(any(e["event"] == "short_run_moved" for e in self.log_events()))
        busy = self.worker("normal-b", "normal", 5, ["sleep", "4"])
        time.sleep(0.5)
        stopped = self.worker("short-c", "short", 0.02, ["sleep", "6"])  # deadline 1.2 s, no normal slot free
        self.assertEqual(stopped.wait(timeout=30), 143)
        self.assertTrue(any(e["event"] == "short_run_stopped" for e in self.log_events()))
        self.assertEqual(busy.wait(timeout=30), 0)

    def test_short_run_that_ignores_sigterm_is_ended_after_the_grace(self):
        self.write_config(stop_grace_seconds=0.5)
        busy = self.worker("busy", "normal", 5, ["sleep", "4"])
        self.wait_for(self.tmp / "state" / "slots" / "normal-0.json")
        survived = self.tmp / "survived"
        stubborn = (f"import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(8)\n"
                    f"open({str(survived)!r}, 'w').close()\n")
        short = self.worker("stubborn", "short", 0.02, [sys.executable, "-c", stubborn])  # deadline 1.2 s, no normal slot free
        self.assertEqual(short.wait(timeout=30), 137)
        self.assertFalse(survived.exists())
        self.assertTrue(any(e["event"] == "short_run_killed" for e in self.log_events()))
        self.assertEqual(busy.wait(timeout=30), 0)

    def test_moved_short_run_keeps_its_normal_slot_after_its_launcher_dies(self):
        short = self.worker("first", "short", 0.01, self.script("first", 3)[1:])  # deadline 0.6 s, normal slot free
        self.wait_for(self.tmp / "state" / "slots" / "normal-0.json")
        short.kill()  # the launcher dies, as with its terminal; its job lives on and still holds normal-0
        short.wait()
        second = self.worker("second", "normal", 5, self.script("second", 0.2)[1:])
        self.assertEqual(second.wait(timeout=60), 0)
        ev = {(k, n): t for k, n, t in self.read_events()}
        self.assertIn(("end", "first"), ev, "the second worker finished while the moved job was still running")
        self.assertGreaterEqual(ev[("start", "second")], ev[("end", "first")])

    def test_stale_slot_record_does_not_hold_the_slot(self):
        slots = self.tmp / "state" / "slots"
        slots.mkdir(parents=True)
        (slots / "normal-0.json").write_text(json.dumps({"id": "normal-0", "owner": "ghost", "pid": 999999999,
                                                          "child_pid": 999999998, "started_at": "2026-10-16T00:00:00+01:00"}))
        w = self.worker("w", "normal", 5, ["true"])
        self.assertEqual(w.wait(timeout=30), 0)

    def test_an_unreadable_slot_record_keeps_its_slot_taken(self):
        slots = self.tmp / "state" / "slots"
        slots.mkdir(parents=True)
        (slots / "normal-0.json").write_text('{"id":')  # a record cut off part-way
        w = self.worker("w", "normal", 5, self.script("w", 0.1)[1:])
        time.sleep(1.0)
        self.assertFalse(self.events.exists())  # the slot stays taken
        self.assertIn("record cannot be read", self.status())
        (slots / "normal-0.json").unlink()
        self.assertEqual(w.wait(timeout=30), 0)
        self.assertTrue(self.events.exists())

    def test_an_unreadable_gpu_holder_record_keeps_gpu_jobs_waiting(self):
        state = self.tmp / "state"
        state.mkdir()
        (state / "holder.json").write_text('{"owner": "cut')
        p = self.job("after")
        time.sleep(1.0)
        self.assertFalse(self.events.exists())
        self.assertIn("holder record cannot be read", self.status())
        (state / "holder.json").unlink()
        self.assertEqual(p.wait(timeout=30), 0)
        self.assertTrue(self.events.exists())

    def orphaned_job_command(self):
        """A job whose main process starts a longer-lived process (holding none of the job's descriptors, as Python's
        subprocess does by default) and ends 0.8 s later; that process records its end 2.5 s after it started. The file
        orphan-started says that the job itself has begun (kill_launcher_after_start)."""
        events = shlex.quote(str(self.events))
        grand = f"sleep 2.5; echo end grand $(date +%s.%N) >> {events}"
        return [sys.executable, "-c", f"import subprocess, time\nopen({str(self.tmp / 'orphan-started')!r}, 'w').close()\n"
                                      f"subprocess.Popen(['sh', '-c', {grand!r}], stdin=subprocess.DEVNULL, "
                                      f"stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\ntime.sleep(0.8)\n"]

    def kill_launcher_after_start(self, launcher, record):
        """Kill Turnstile itself once the job's record names the job's process and the job has begun, as when its terminal
        is closed, and return once that main process has ended too. Killed before the job's start step has reported, on a
        busy machine up to a second after the record, Turnstile takes the job with it: nothing of it ever runs, which is
        not what these tests are about."""
        until, child = time.time() + 30, None
        while child is None and time.time() < until:
            with contextlib.suppress(OSError, ValueError, KeyError):
                child = json.loads(record.read_text())["child_pid"]
            time.sleep(0.05)
        self.assertIsNotNone(child, "the job never started")
        self.wait_for(self.tmp / "orphan-started")
        launcher.kill()
        launcher.wait()
        until = time.time() + 30
        while turnstile.alive(child) and time.time() < until:
            time.sleep(0.05)
        self.assertFalse(turnstile.alive(child))

    def test_a_slot_stays_taken_while_an_orphaned_jobs_process_lives(self):
        first = self.worker("first", "normal", 5, self.orphaned_job_command())
        self.kill_launcher_after_start(first, self.tmp / "state" / "slots" / "normal-0.json")
        second = self.worker("second", "normal", 5, self.script("second", 0.1)[1:])
        self.assertEqual(second.wait(timeout=60), 0)
        ev = {(k, n): t for k, n, t in self.read_events()}
        self.assertIn(("end", "grand"), ev, "the second worker finished while the first job's process was still running")
        self.assertGreaterEqual(ev[("start", "second")], ev[("end", "grand")])

    def test_a_gpu_job_waits_while_an_orphaned_jobs_process_lives(self):
        cmd = [sys.executable, str(TOOL), "run", "--class", "other", "--mem", "100", "--max", "5", "--owner", "first", "--",
               *self.orphaned_job_command()]
        first = subprocess.Popen(cmd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.reap, first)
        self.kill_launcher_after_start(first, self.tmp / "state" / "holder.json")
        second = self.job("second", seconds=0.1)
        self.assertEqual(second.wait(timeout=60), 0)
        ev = {(k, n): t for k, n, t in self.read_events()}
        self.assertIn(("end", "grand"), ev, "the second GPU job finished while the first job's process was still running")
        self.assertGreaterEqual(ev[("start", "second")], ev[("end", "grand")])

    def test_waiting_worker_interrupted_exits_130(self):
        busy = self.worker("busy", "normal", 5, ["sleep", "3"])
        self.wait_for(self.tmp / "state" / "slots" / "normal-0.json")
        waiting = self.worker("waiting", "normal", 5, ["true"])
        until = time.time() + 5
        while not catches(waiting.pid, signal.SIGTERM) and time.time() < until:
            time.sleep(0.05)
        time.sleep(0.2)
        waiting.send_signal(signal.SIGTERM)
        self.assertEqual(waiting.wait(timeout=30), 130)
        self.assertEqual(busy.wait(timeout=30), 0)

    def test_grant_held_until_all_processes_end(self):
        # The straggler lets go of the output pipes, so only Turnstile's own wait can keep this call running.
        events = shlex.quote(str(self.events))
        tail = (f"(sleep 1.5; echo end straggler $(date +%s.%N) >> {events}) </dev/null >/dev/null 2>&1 & "
                f"echo start straggler $(date +%s.%N) >> {events}")
        r = subprocess.run([sys.executable, str(TOOL), "run", "--class", "other", "--mem", "1", "--max", "1", "--owner", "s", "--",
                            "sh", "-c", tail], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(("end", "straggler"), {(k, n) for k, n, _t in self.read_events()})
        self.assertIn("GPU: no Turnstile job running", self.status())

    def test_stopping_a_short_run_reaches_the_processes_it_started(self):
        self.write_config(stop_grace_seconds=0.5)
        busy = self.worker("busy", "normal", 5, ["sleep", "4"])
        self.wait_for(self.tmp / "state" / "slots" / "normal-0.json")
        survived = self.tmp / "survived"
        stubborn = (f"import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(8)\n"
                    f"open({str(survived)!r}, 'w').close()\n")
        short = self.worker("parent", "short", 0.02, ["sh", "-c", f"{shlex.quote(sys.executable)} -c {shlex.quote(stubborn)} & wait"])
        short.wait(timeout=30)
        self.assertFalse(survived.exists())  # the background process was ended too, not only the shell
        self.assertTrue(any(e["event"] == "short_run_killed" for e in self.log_events()))
        self.assertEqual(busy.wait(timeout=30), 0)

    def inproc_patches(self, state):
        """Patches for calling cmd_run in this process: its state under state, fake GPU and RAM readings, no adoption (this
        test process must not adopt other tests' processes), and every subprocess.Popen tracked so the job is reaped. The
        test process's signal handlers are restored afterwards."""
        children, popen = [], subprocess.Popen

        def tracked(*a, **kw):
            p = popen(*a, **kw)
            children.append(p)
            return p

        for signum in (signal.SIGINT, signal.SIGTERM):
            self.addCleanup(signal.signal, signum, signal.getsignal(signum))
        self.addCleanup(lambda: [p.wait(timeout=30) for p in children])
        return [mock.patch.object(turnstile, "STATE", state),
                mock.patch.object(turnstile, "config", return_value=json.loads(self.cfg.read_text())),
                mock.patch.object(turnstile, "gpu_memory", return_value={"total": 16376, "used": 0, "free": 16376, "procs": []}),
                mock.patch.object(turnstile, "available_gib", return_value=60.0),
                mock.patch.object(turnstile, "total_gib", return_value=64.0),
                mock.patch.object(turnstile, "adopt_orphans", return_value=True, create=True),
                mock.patch.object(turnstile.subprocess, "Popen", side_effect=tracked)]

    @staticmethod
    def inproc_args(marker):
        return argparse.Namespace(ram=1, cls="other", project=None, task=None, mem=1, max=1, owner="inproc",
                                  command=["sh", "-c", f"sleep 0.8; echo done > {shlex.quote(str(marker))}"])

    def test_a_failed_record_write_after_the_start_keeps_the_grant(self):
        marker, state, stderr = self.tmp / "job-ended", self.tmp / "inproc-state", io.StringIO()
        write = turnstile.write_json

        def full_disk(path, record):
            if "child_pid" in record:
                raise OSError("synthetic: the state filesystem is full")
            write(path, record)

        with contextlib.ExitStack() as stack:
            for patch in self.inproc_patches(state) + [mock.patch.object(turnstile, "write_json", side_effect=full_disk)]:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stderr(stderr))
            code = turnstile.cmd_run(self.inproc_args(marker))
        self.assertEqual(code, 0)
        self.assertTrue(marker.exists())  # cmd_run returned only after the job had ended
        self.assertIn("its record could not be written", stderr.getvalue())
        with open(state / "gpu.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # and only then was the grant free again

    def test_any_failure_after_the_start_waits_for_the_job(self):
        marker, state = self.tmp / "job-ended", self.tmp / "inproc-state"
        no_thread = mock.patch.object(turnstile.threading, "Timer", side_effect=RuntimeError("can't start new thread"))
        with contextlib.ExitStack() as stack:
            for patch in self.inproc_patches(state) + [no_thread]:
                stack.enter_context(patch)
            with self.assertRaises(RuntimeError):
                turnstile.cmd_run(self.inproc_args(marker))
        self.assertTrue(marker.exists())  # cmd_run raised only after the job had ended
        with open(state / "gpu.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_a_moved_run_whose_record_cannot_be_written_is_stopped(self):
        state, marker = self.tmp / "inproc-state", self.tmp / "ran-to-the-end"
        write = turnstile.write_json

        def full_disk(path, record):
            if path.name == "normal-0.json":
                raise OSError("synthetic: the state filesystem is full")
            write(path, record)

        args = argparse.Namespace(ram=1, kind="short", max=0.01, owner="moved",
                                  command=["sh", "-c", f"sleep 3; echo done > {shlex.quote(str(marker))}"])
        with contextlib.ExitStack() as stack:
            for patch in self.inproc_patches(state) + [mock.patch.object(turnstile, "write_json", side_effect=full_disk)]:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            code = turnstile.cmd_worker(args)
        self.assertEqual(code, 143)  # stopped at its deadline, since its normal-slot record could not be written
        self.assertFalse(marker.exists())
        self.assertFalse((state / "slots" / "normal-0.json").exists())
        with open(state / "slots" / "normal-0.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # and the normal slot it had taken is free again

    def test_a_failed_log_or_terminal_write_still_stops_a_short_run(self):
        self.write_config(stop_grace_seconds=0.3)
        for failing in ("overrun", "short_run_stopped", "short_run_killed", "terminal"):
            with self.subTest(failing=failing):
                state, survived = self.tmp / f"inproc-{failing}", self.tmp / f"survived-{failing}"
                (state / "slots").mkdir(parents=True)
                log = turnstile.log

                def failing_log(event, **fields):
                    if event == failing:
                        raise OSError(f"synthetic: the log write for {event} failed")
                    log(event, **fields)

                stubborn = (f"import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(4)\n"
                            f"open({str(survived)!r}, 'w').close()\n")
                args = argparse.Namespace(ram=1, kind="short", max=0.01, owner="stubborn", command=[sys.executable, "-c", stubborn])
                with open(state / "slots" / "normal-0.lock", "a") as held:
                    fcntl.flock(held, fcntl.LOCK_EX)  # no normal slot is free
                    with contextlib.ExitStack() as stack:
                        for patch in self.inproc_patches(state) + [mock.patch.object(turnstile, "log", side_effect=failing_log)]:
                            stack.enter_context(patch)
                        stack.enter_context(contextlib.redirect_stderr(Broken() if failing == "terminal" else io.StringIO()))
                        code = turnstile.cmd_worker(args)
                self.assertEqual(code, 137)
                self.assertFalse(survived.exists())

    def test_refusals(self):
        r = subprocess.run([sys.executable, str(TOOL), "run", "--class", "research", "--project", "support-tool", "--mem", "1",
                            "--max", "1", "--owner", "x", "--", "true"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        r = subprocess.run([sys.executable, str(TOOL), "worker", "--kind", "short", "--max", "20", "--owner", "x", "--", "true"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        for args in (["cap", "--ram", "100"], ["cap", "--ram", "0"], ["run", "--class", "other", "--mem", "1", "--ram", "45"],
                     ["worker", "--kind", "normal", "--ram", "-1"]):
            r = subprocess.run([sys.executable, str(TOOL), *args, "--max", "1", "--owner", "x", "--", "true"],
                               env=self.env, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("--ram must be", r.stderr)

    def test_F03_a_command_found_that_cannot_be_started_is_refused_with_2(self):
        """With memory groups off (Process) a guard: the version the first read saw refused it with 2 already. With them
        on (MemoryGroups) it fails there."""
        broken = self.tmp / "bad interpreter"
        broken.write_text("#!/no/such/interpreter\necho never\n")
        broken.chmod(0o755)
        for args in (["cap"], ["worker", "--kind", "normal"], ["run", "--class", "other", "--mem", "1"]):
            with self.subTest(command=args[0]):
                r = subprocess.run([sys.executable, str(TOOL), *args, "--ram", "0.25", "--max", "1", "--owner", "x", "--",
                                    str(broken)], env=self.env, capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("cannot be started", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_a_stale_ticket_is_ignored_by_status_and_removed_by_a_waiting_job(self):
        q = self.tmp / "state" / "queue"
        q.mkdir(parents=True)
        ghost = q / "0-999999999.json"
        ghost.write_text(json.dumps({"id": "0-999999999", "class": "other", "pid": 999999999, "enqueued_at": "0",
                                     "owner": "ghost", "mem_mib": 1, "max_minutes": 1}))
        r = subprocess.run([sys.executable, str(TOOL), "status"], env=self.env, capture_output=True, text=True, check=True)
        self.assertIn("Waiting: 0", r.stdout)
        self.assertIn("outside Turnstile: browser 134 MiB, ollama 9000 MiB", r.stdout)
        self.assertIn("RAM: 60.0 GiB available, 12 GiB kept in reserve", r.stdout)
        self.assertTrue(ghost.exists())  # status only reads
        self.assertEqual(self.job("after", seconds=0.1).wait(timeout=60), 0)
        self.assertFalse(ghost.exists())  # a waiting job removes a ticket whose launcher has gone

    def test_a_reused_queue_pid_is_ignored_and_its_ticket_removed(self):
        state = self.tmp / "state"
        queue = state / "queue"
        queue.mkdir(parents=True)
        ghost = queue / "stale.json"
        record = {"id": "stale", "class": "scheduled", "pid": os.getpid(), "pid_started": "0", "enqueued_at": "0",
                  "owner": "ghost", "mem_mib": 1, "max_minutes": 1}
        ghost.write_text(json.dumps(record))
        self.assertTrue(turnstile.alive(record["pid"]))
        self.assertFalse(turnstile.running(record["pid"], record["pid_started"]))
        before = self.snapshot(state)
        self.assertIn("Waiting: 0", self.status())
        self.assertEqual(self.snapshot(state), before)
        self.assertEqual(self.job("after", seconds=0.1).wait(timeout=30), 0)
        self.assertFalse(ghost.exists())
        self.assertTrue(any(e["event"] == "stale_ticket_removed" and e["ticket"] == "stale" for e in self.log_events()))

    def test_live_queue_tickets_keep_their_place_with_or_without_a_saved_start(self):
        state = self.tmp / "state"
        queue = state / "queue"
        queue.mkdir(parents=True)
        live = queue / "live.json"
        started = turnstile.proc_start(os.getpid())
        self.assertIsNotNone(started)
        for identity in ({"pid_started": started}, {}):
            with self.subTest(identity=identity):
                record = {"id": "live", "class": "scheduled", "pid": os.getpid(), "enqueued_at": "0",
                          "owner": "waiting", "mem_mib": 1, "max_minutes": 1, **identity}
                live.write_text(json.dumps(record))
                before = self.snapshot(state)
                self.assertIn("Waiting: 1", self.status())
                with mock.patch.object(turnstile, "STATE", state):
                    self.assertEqual(turnstile.tickets(clean=False), [record])
                    self.assertEqual(turnstile.tickets(), [record])
                    with mock.patch.object(turnstile, "proc_start", return_value=None):
                        self.assertEqual(turnstile.tickets(), [record])
                self.assertEqual(self.snapshot(state), before)

    @staticmethod
    def snapshot(folder):
        return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}

    @staticmethod
    def dead_record(**changes):
        return {"pid": 999999999, "owner": "ghost", "id": "old", "class": "other", "started_at": "2026-10-16T09:00:00+01:00",
                "expected_finish": "2026-10-16T09:05:00+01:00", **changes}

    def test_status_changes_nothing(self):
        """Status only reads: the records of jobs that have ended (a GPU holder, a capped job, a waiting ticket) are left
        as they are, and nothing is logged."""
        state = self.tmp / "state"
        for folder in ("queue", "capped"):
            (state / folder).mkdir(parents=True)
        (state / "holder.json").write_text(json.dumps(self.dead_record()))
        (state / "capped" / "0-999999999.json").write_text(json.dumps(self.dead_record(id="0-999999999")))
        (state / "queue" / "0-999999999.json").write_text(json.dumps({"id": "0-999999999", "class": "other", "pid": 999999999,
                                                                      "enqueued_at": "0", "owner": "ghost", "mem_mib": 1,
                                                                      "max_minutes": 1}))
        before = self.snapshot(state)
        out = self.status()
        self.assertEqual(self.snapshot(state), before)
        self.assertIn("GPU: no Turnstile job running", out)
        self.assertIn("Waiting: 0", out)
        self.assertIn("Capped jobs without GPU: 0", out)

    def test_status_never_removes_a_holder_record_it_read_as_stale(self):
        """Status reads the holder record of a job that has ended; before it acts on that, a new GPU job replaces the
        record. The new record must survive: once the new job's launcher and main process are gone, it is all that keeps a
        second GPU job from starting beside the new job's other processes."""
        state = self.tmp / "inproc-state"
        state.mkdir()
        holder = state / "holder.json"
        turnstile.write_json(holder, self.dead_record())
        new = {"pid": os.getpid(), "pid_started": turnstile.proc_start(os.getpid()), "owner": "new", "id": "new",
               "class": "other", "started_at": "2026-10-16T10:00:00+01:00", "expected_finish": "2026-10-16T10:05:00+01:00"}
        read = turnstile.record_state

        def read_then_replaced(path):
            result = read(path)
            if pathlib.Path(path).name == "holder.json":
                turnstile.write_json(holder, new)
            return result

        with contextlib.ExitStack() as stack:
            for patch in self.inproc_patches(state) + [mock.patch.object(turnstile, "record_state", side_effect=read_then_replaced)]:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertEqual(turnstile.cmd_status(None), 0)
        self.assertTrue(holder.exists(), "status removed the new job's holder record")
        self.assertEqual(json.loads(holder.read_text())["id"], "new")

    def test_hold_names_only_a_holder_that_still_runs(self):
        state = self.tmp / "state"
        state.mkdir()
        (state / "holder.json").write_text(json.dumps(self.dead_record()))
        r = subprocess.run([sys.executable, str(TOOL), "hold", "--note", "test"], env=self.env, capture_output=True,
                           text=True, check=True)
        self.assertIn("Nothing is running", r.stdout)
        self.assertNotIn("ghost", r.stdout)

    def test_after_a_failed_record_write_and_a_killed_launcher_inheriting_processes_hold_the_gpu_lock(self):
        """When the job's record cannot be written after the start and Turnstile is then killed, the GPU lock stays with
        every process that kept the descriptor the job inherited: here a process the job forked, after the job's own
        process has ended."""
        grand_pid, primary_pid, ended = self.tmp / "grand.pid", self.tmp / "primary.pid", self.tmp / "grand.end"
        job = (f"import os, time\nfrom pathlib import Path\nif os.fork() == 0:\n"
               f"    Path({str(grand_pid)!r}).write_text(str(os.getpid()))\n    time.sleep(2.5)\n    Path({str(ended)!r}).touch()\n"
               f"else:\n    Path({str(primary_pid)!r}).write_text(str(os.getpid()))\n    time.sleep(0.5)\n")
        wrapper = (f"import importlib.util, sys\nspec = importlib.util.spec_from_file_location('ts', {str(TOOL)!r})\n"
                   "ts = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(ts)\nwrite = ts.write_json\n\n"
                   "def fail_after_start(path, record):\n    if 'child_pid' in record:\n"
                   "        raise OSError('synthetic: the record cannot be written')\n    write(path, record)\n\n"
                   "ts.write_json = fail_after_start\nraise SystemExit(ts.main(sys.argv[1:]))\n")
        launcher = subprocess.Popen([sys.executable, "-c", wrapper, "run", "--class", "other", "--mem", "100", "--max", "5",
                                     "--owner", "first", "--", sys.executable, "-c", job],
                                    env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.reap, launcher)
        self.wait_for(grand_pid)
        self.wait_for(primary_pid)
        launcher.kill()
        launcher.wait()
        primary, grand = int(primary_pid.read_text()), int(grand_pid.read_text())
        until = time.time() + 30
        while turnstile.alive(primary) and time.time() < until:
            time.sleep(0.05)
        self.assertFalse(turnstile.alive(primary))
        self.assertTrue(turnstile.alive(grand))
        with open(self.tmp / "state" / "gpu.lock", "a") as lock:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.wait_for(ended)
        until = time.time() + 30
        while turnstile.alive(grand) and time.time() < until:
            time.sleep(0.05)
        with open(self.tmp / "state" / "gpu.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # free once that process has ended

    def test_jobs_that_name_no_cap_start_with_the_shipped_defaults(self):
        shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
        self.write_config(**{k: shipped[k] for k in ("job_ram_gib", "worker_ram_gib", "ram_reserve_gib")})
        self.set_available(AVAILABLE)
        procs = [self.job("gpu", seconds=0.1), self.cap_job("cpu", seconds=0.1),
                 self.worker("w", "normal", 5, self.script("w", 0.1)[1:])]
        for p in procs:
            self.assertEqual(p.wait(timeout=30), 0)
        self.assertEqual(sorted(n for k, n, _t in self.read_events() if k == "end"), ["cpu", "gpu", "w"])

    def test_an_asked_for_cap_that_does_not_fit_beside_the_reserve_still_waits(self):
        self.set_available(AVAILABLE)
        cmd = [sys.executable, str(TOOL), "run", "--class", "other", "--mem", "100", "--ram", "24", "--max", "5", "--owner", "big"]
        p = subprocess.Popen(cmd + self.script("big", 0.1), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.reap, p)
        out = self.wait_for_status("waiting: needs 24 GiB of RAM beside a 12 GiB reserve, 35.2 GiB available")
        self.assertFalse(self.events.exists())
        self.assertIn("1. big (other), 100 MiB, 5.0 min", out)
        self.assertIn("RAM cap 24 GiB;", out)  # asked for with --ram, so not the settings default
        self.assertNotIn("settings default", out)
        self.set_available(40)
        self.assertEqual(p.wait(timeout=30), 0)
        self.assertIn("Waiting: 0", self.status())

    def test_status_names_why_a_gpu_job_waits(self):
        self.write_config(job_ram_gib=24)
        self.set_available(AVAILABLE)
        p = self.job("render")
        out = self.wait_for_status("waiting: needs 24 GiB of RAM beside a 12 GiB reserve, 35.2 GiB available")
        self.assertIn("1. render (other)", out)
        self.assertIn("RAM cap 24 GiB (settings default)", out)
        self.assertIn("(the cap is the settings default job_ram_gib; give --ram GIB if the job needs less)", out)
        self.set_available(40)
        self.assertEqual(p.wait(timeout=30), 0)

    def test_status_names_why_a_capped_job_and_a_worker_wait(self):
        self.set_available(12.5)  # 0.5 GiB beside the 12 GiB reserve; each cap is 1 GiB
        cpu, w = self.cap_job("cpu", seconds=0.1), self.worker("w", "normal", 5, self.script("w", 0.1)[1:])
        out = self.wait_for_status("Waiting without GPU: 2")
        self.assertIn("cpu (cap), 5.0 min", out)
        self.assertIn("w (worker, normal), 5.0 min", out)
        self.assertEqual(out.count("waiting: needs 1 GiB of RAM beside a 12 GiB reserve, 12.5 GiB available"), 2)
        self.assertIn("settings default job_ram_gib", out)
        self.assertIn("settings default worker_ram_gib", out)
        self.set_available(20)
        self.assertEqual(cpu.wait(timeout=30), 0)
        self.assertEqual(w.wait(timeout=30), 0)
        self.assertIn("Waiting without GPU: 0", self.status())
        self.assertEqual(list((self.tmp / "state" / "waiting").glob("*.wait")), [])  # each removed its record as it started

    def test_status_names_why_a_worker_waits_for_a_slot(self):
        busy = self.worker("busy", "normal", 5, ["sleep", "3"])
        self.wait_for(self.tmp / "state" / "slots" / "normal-0.json")
        later = self.worker("later", "normal", 5, ["true"])
        out = self.wait_for_status("waiting: all 1 normal slots in use")
        self.assertIn("later (worker, normal)", out)
        self.assertEqual(busy.wait(timeout=30), 0)
        self.assertEqual(later.wait(timeout=30), 0)
        self.assertIn("Waiting without GPU: 0", self.status())

    def test_a_waiting_record_whose_job_has_gone_is_left_out_and_cleared(self):
        waiting = self.tmp / "state" / "waiting"
        waiting.mkdir(parents=True)
        ghost = waiting / "0-999999999.wait"
        ghost.write_text(json.dumps({"id": "0-999999999", "kind": "cap", "owner": "ghost", "pid": 999999999,
                                     "enqueued_at": "2026-11-01T01:18:05", "ram_gib": 24, "waiting_for": "needs 24 GiB"}))
        out = self.status()
        self.assertIn("Waiting without GPU: 0", out)
        self.assertNotIn("ghost", out)
        self.assertTrue(ghost.exists())  # status only reads
        self.set_available(12.5)
        cpu = self.cap_job("cpu", seconds=0.1)
        self.wait_for_status("Waiting without GPU: 1")
        self.assertFalse(ghost.exists())  # the next job that waits removed it
        self.set_available(20)
        self.assertEqual(cpu.wait(timeout=30), 0)

    def test_an_interrupted_waiting_job_removes_its_record(self):
        self.set_available(12.5)
        cpu, w = self.cap_job("cpu"), self.worker("w", "normal", 5, ["true"])
        self.wait_for_status("Waiting without GPU: 2")
        for p in (cpu, w):
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(timeout=30), 130)
        self.assertEqual(list((self.tmp / "state" / "waiting").glob("*.wait")), [])
        self.assertIn("Waiting without GPU: 0", self.status())

    def test_a_waiting_record_that_cannot_be_written_leaves_the_wait_as_it_is(self):
        state = self.tmp / "state"
        state.mkdir()
        (state / "waiting").write_text("not a folder")  # every waiting record write fails
        self.set_available(12.5)
        cpu = subprocess.Popen([sys.executable, str(TOOL), "cap", "--max", "5", "--owner", "cpu"] + self.script("cpu", 0.1),
                               env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.reap, cpu)
        time.sleep(1.0)
        self.assertIsNone(cpu.poll())  # still waiting, not failed
        self.assertIn("Waiting without GPU: 0", self.status())  # status reads on past the damaged entry
        self.set_available(20)
        _out, err = cpu.communicate(timeout=30)
        self.assertEqual(cpu.returncode, 0, err)
        self.assertIn("turnstile: waiting: needs 1 GiB of RAM beside a 12 GiB reserve, 12.5 GiB available", err)
        self.assertEqual(sorted(n for k, n, _t in self.read_events() if k == "end"), ["cpu"])

    def test_status_changes_nothing_while_jobs_wait(self):
        self.write_config(job_ram_gib=24)
        self.set_available(AVAILABLE)
        gpu, cpu = self.job("gpu"), self.cap_job("cpu")
        until = time.time() + 30
        while self.status().count("(settings default); waiting: needs 24 GiB") < 2 and time.time() < until:
            time.sleep(0.1)  # both records now name their reason, which stays the same while memory does
        self.assertEqual(self.status().count("(settings default); waiting: needs 24 GiB"), 2)
        before = self.snapshot(self.tmp / "state")
        self.status()
        self.assertEqual(self.snapshot(self.tmp / "state"), before)
        self.set_available(40)
        self.assertEqual(gpu.wait(timeout=30), 0)
        self.assertEqual(cpu.wait(timeout=30), 0)

    def test_a_ticket_from_before_these_fields_existed_is_still_listed(self):
        queue = self.tmp / "state" / "queue"
        queue.mkdir(parents=True)
        waiter = subprocess.Popen(["sleep", "5"])
        self.addCleanup(self.reap, waiter)
        (queue / f"1-{waiter.pid}.json").write_text(json.dumps({"id": f"1-{waiter.pid}", "class": "other", "pid": waiter.pid,
                                                                 "enqueued_at": "2026-11-01T01:18:05.000000", "owner": "old",
                                                                 "mem_mib": 4000, "max_minutes": 40}))
        out = self.status()
        self.assertIn("Waiting: 1\n  1. old (other), 4000 MiB, 40 min, queued 2026-11-01T01:18:05\n", out)

    def test_a_gpu_job_s_reason_never_touches_its_ticket(self):
        """The order of the queue rests on the ticket, which other waiting jobs read: the reason, which changes while the
        job waits, has a record of its own, removed when the job starts or is interrupted."""
        self.set_available(12.5)
        first, second = self.job("first", seconds=0.1), self.job("second", seconds=0.1)
        self.wait_for_status("waiting: needs 1 GiB of RAM beside a 12 GiB reserve, 12.5 GiB available")
        self.wait_for_status("waiting: 1 job(s) ahead")

        def files():
            return {p.name: (p.stat().st_ino, p.read_bytes()) for p in (self.tmp / "state" / "queue").glob("*.json")}

        before = files()
        self.assertEqual(len(before), 2)
        self.set_available(12.75)
        out = self.wait_for_status("12.8 GiB available")
        self.assertEqual(files(), before)
        self.assertIn("Waiting without GPU: 0", out)  # a GPU job is listed once, in the queue
        second.send_signal(signal.SIGTERM)
        self.assertEqual(second.wait(timeout=30), 130)
        self.set_available(20)
        self.assertEqual(first.wait(timeout=30), 0)
        for folder in ("queue", "waiting"):
            self.assertEqual(list((self.tmp / "state" / folder).iterdir()), [], folder)

    def test_a_waiting_folder_that_is_a_link_to_the_queue_costs_no_ticket(self):
        state = self.tmp / "state"
        (state / "queue").mkdir(parents=True)
        (state / "waiting").symlink_to("queue")
        self.set_available(12.5)
        first = self.job("first", seconds=0.3)
        self.wait_for_status("Waiting: 1")
        second = self.job("second", seconds=0.1)
        out = self.wait_for_status("waiting: 1 job(s) ahead")
        self.assertIn("Waiting: 2\n  1. first (other)", out)
        self.assertEqual([json.loads(p.read_text())["class"] for p in (state / "queue").glob("*.json")], ["other"] * 2)
        self.set_available(20)
        for p in (first, second):
            self.assertEqual(p.wait(timeout=30), 0)
        self.assertEqual([(k, n) for k, n, _t in self.read_events()],
                         [("start", "first"), ("end", "first"), ("start", "second"), ("end", "second")])

    def test_a_waiting_folder_that_cannot_be_searched_leaves_the_wait_as_it_is(self):
        waiting = self.tmp / "state" / "waiting"
        waiting.mkdir(parents=True)
        waiting.chmod(0)
        self.addCleanup(waiting.chmod, 0o755)
        self.set_available(12.5)
        jobs = [self.job("gpu", seconds=0.1), self.cap_job("cpu", seconds=0.1)]
        time.sleep(1.0)
        self.assertEqual([p.poll() for p in jobs], [None, None])
        self.set_available(20)
        self.assertEqual([p.wait(timeout=30) for p in jobs], [0, 0])

    def test_a_job_that_started_is_not_listed_as_waiting_when_its_record_could_not_be_removed(self):
        self.set_available(12.5)
        jobs = [self.cap_job("cpu", seconds=2), self.worker("w", "normal", 5, self.script("w", 2)[1:])]
        self.wait_for_status("Waiting without GPU: 2")
        waiting = self.tmp / "state" / "waiting"
        waiting.chmod(0o555)  # nothing in it can be removed or replaced
        self.addCleanup(waiting.chmod, 0o755)
        self.set_available(20)
        out = self.wait_for_status("Worker slots (normal): 1 of 1")
        while "Capped jobs without GPU: 1" not in out:
            out = self.wait_for_status("Capped jobs without GPU: 1")
        self.assertIn("Waiting without GPU: 0", self.status())  # asked again: the answer above may have caught one starting
        self.assertEqual([p.wait(timeout=30) for p in jobs], [0, 0])

    def test_a_ticket_s_reason_comes_only_from_its_own_launcher_s_record(self):
        self.set_available(12.5)
        gpu = self.job("gpu", seconds=0.1)
        self.wait_for_status("waiting: needs 1 GiB")
        waiting, me = self.tmp / "state" / "waiting", {"pid": os.getpid(), "pid_started": turnstile.proc_start(os.getpid())}
        own = next(waiting.glob("*.wait"))
        other = {**json.loads(own.read_text()), **me, "enqueued_at": "9", "waiting_for": "another job's reason"}
        (waiting / "zz.wait").write_text(json.dumps(other))
        self.assertIn("waiting: needs 1 GiB", self.status())
        own.write_text(json.dumps(other))  # damaged: the right name and id, but another live process
        out = self.status()
        self.assertIn("Waiting: 1\n  1. gpu (other)", out)
        self.assertNotIn("another job's reason", out)
        self.set_available(20)
        self.assertEqual(gpu.wait(timeout=30), 0)

    def test_a_file_in_waiting_that_is_no_such_record_is_left_out_and_left_alone(self):
        waiting = self.tmp / "state" / "waiting"
        waiting.mkdir(parents=True)
        good = {"id": "g", "kind": "cap", "pid": os.getpid(), "pid_started": turnstile.proc_start(os.getpid())}
        bad = {"a": "{", "b": "[1]", "c": json.dumps({**good, "pid": True}), "d": json.dumps({**good, "pid": 10 ** 20}),
               "e": json.dumps({**good, "kind": None}), "f": json.dumps({k: v for k, v in good.items() if k != "id"}),
               "h": json.dumps(good), "i": json.dumps({**good, "id": "i", "kind": "of no kind Turnstile writes"})}
        for name, text in bad.items():
            (waiting / f"{name}.wait").write_text(text)
        (waiting / "g.wait").write_text(json.dumps({**good, "ram_gib": "much", "waiting_for": 7}))
        out = self.status()
        # What the good record lacks, or names as something else, is not shown.
        self.assertIn("Waiting without GPU: 1\n  unknown (cap), unknown min, queued unknown\n", out)
        self.set_available(12.5)
        cpu = self.cap_job("cpu", seconds=0.1)
        self.wait_for_status("Waiting without GPU: 2")
        self.assertEqual("".join(sorted(p.stem for p in waiting.glob("?.wait"))), "abcdefghi")
        self.set_available(20)
        self.assertEqual(cpu.wait(timeout=30), 0)

    ROUTES = {"cap": ["cap"], "run": ["run", "--class", "other", "--mem", "1"], "worker": ["worker", "--kind", "normal"]}

    def tool(self, route, *command, options=(), **env):
        return subprocess.run([sys.executable, str(TOOL), *self.ROUTES[route], *options, "--max", "1", "--owner", "x", "--", *command],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def test_the_job_s_words_arrive_unchanged(self):
        """With memory groups on it fails on the version of 22 December 2026 under systemd 258 and later."""
        words = ["${X}", "$X", "$$", "%24", "%", "%25$", "100%", "a$b", "", "two words", "x" * 100000]
        show = "import json, sys; print(json.dumps(sys.argv[1:]))"
        for route in self.ROUTES:
            for env in ({}, {"X": "one two"}):
                with self.subTest(route=route, env=env):
                    r = self.tool(route, sys.executable, "-c", show, *words, **env)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(json.loads(r.stdout), words)

    def test_a_job_that_can_never_start_is_refused_before_it_is_queued(self):
        missing = {"TURNSTILE_SMI": str(self.tmp / "no-nvidia-smi")}
        cases = [("run", [], missing, "for a job without the GPU use cap"),
                 ("run", ["--mem", "16377"], {}, "are more than the card's 16376 MiB; give a smaller --mem")]
        for route, option in (("cap", "job_ram_gib"), ("run", "job_ram_gib"), ("worker", "worker_ram_gib")):
            cases += [(route, [], {"reserve": 63.5}, option), (route, ["--ram", "2"], {"reserve": 63.5}, "--ram")]
        for route, options, change, says in cases:
            env = {k: v for k, v in change.items() if k != "reserve"}
            self.write_config(ram_reserve_gib=change.get("reserve", 12))
            with self.subTest(route=route, options=options, change=change):
                r = self.tool(route, "true", options=options, **env)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("turnstile: refused: ", r.stderr)
                self.assertIn(says, r.stderr)
                if "reserve" in change:
                    self.assertIn("ram_reserve_gib", r.stderr)
                self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
                self.assertFalse((self.tmp / "state").exists())

    def test_a_gpu_reading_that_fails_with_nvidia_smi_there_still_waits(self):
        smi = pathlib.Path(self.env["TURNSTILE_SMI"])
        good = smi.read_text()
        smi.write_text("#!/bin/sh\nexit 9\n")
        p = self.job("later", seconds=0.1)
        self.wait_for_status("waiting: GPU memory cannot be read")
        self.assertIsNone(p.poll())
        smi.write_text(good)
        self.assertEqual(p.wait(timeout=30), 0)

    def test_the_gpu_processes_of_the_job_are_not_called_outside(self):
        apps, child = self.tmp / "apps", self.tmp / "child"
        smi = pathlib.Path(self.env["TURNSTILE_SMI"])
        smi.write_text("#!/bin/sh\ncase \"$1\" in --query-gpu*) echo '16376, 1000, 12000';; *) cat %s;; esac\n" % shlex.quote(str(apps)))
        apps.write_text("")
        p = subprocess.Popen([sys.executable, str(TOOL), *self.ROUTES["run"], "--max", "1", "--owner", "x", "--", "sh", "-c",
                              f"sleep 6 & echo $! > {shlex.quote(str(child))}.new; mv {shlex.quote(str(child))}.new {shlex.quote(str(child))}; wait"],
                             env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.reap, p)
        self.wait_for(child)
        self.wait_for_status("GPU: running x")
        apps.write_text(f"{child.read_text().strip()}, python3, 8000\n")
        self.assertIn("outside Turnstile: none", self.status())
        apps.write_text(f"{child.read_text().strip()}, python3, 8000\n{os.getpid()}, /usr/bin/other, 70\n")
        self.assertIn("outside Turnstile: other 70 MiB\n", self.status())
        self.assertEqual(p.wait(timeout=30), 0)

    def test_two_time_zones_do_not_turn_the_queue_round(self):
        subprocess.run([sys.executable, str(TOOL), "hold"], env=self.env, capture_output=True, check=True)
        self.env["TZ"] = "EAST-5"
        first = self.job("first", seconds=0.1)
        self.wait_for_status("1. first")
        self.env["TZ"] = "UTC0"
        second = self.job("second", seconds=0.1)
        self.wait_for_status("Waiting: 2")
        self.env["TZ"] = "THREE-3"
        out = self.status()
        self.assertRegex(out, r"1\. first .*\n  2\. second ")
        shown = [dt.datetime.fromisoformat(part.split(",")[0]) for part in out.split("queued ")[1:]]
        here = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).replace(tzinfo=None)
        for when in shown:  # each in the local time of the one who asks
            self.assertLess(abs((here - when).total_seconds()), 60, out)
        subprocess.run([sys.executable, str(TOOL), "release"], env=self.env, capture_output=True, check=True)
        self.assertEqual([first.wait(timeout=30), second.wait(timeout=30)], [0, 0])
        self.assertEqual([n for k, n, _t in self.read_events() if k == "start"], ["first", "second"])

    def ctrl_c(self, *command):
        return press_ctrl_c(self, self.env, "cap", "--max", "1", "--owner", "x", "--", *command)

    def test_one_ctrl_c_reaches_the_job_once(self):
        count = ("import signal, time\nseen = []\nsignal.signal(signal.SIGINT, lambda *_: seen.append(1))\nprint('ready', flush=True)\n"
                 "end = time.monotonic() + 2\nwhile time.monotonic() < end:\n    time.sleep(0.05)\nprint('interrupts:', len(seen))\n")
        out, code = self.ctrl_c(sys.executable, "-c", count)
        self.assertEqual(code, 0, out)
        self.assertIn("interrupts: 1", out)
        save = ("import time\ntry:\n    print('ready', flush=True)\n    time.sleep(20)\nexcept KeyboardInterrupt:\n    time.sleep(1)\n"
                "    print('checkpoint saved')\n")
        out, code = self.ctrl_c(sys.executable, "-c", save)
        self.assertEqual(code, 0, out)
        self.assertIn("checkpoint saved", out)

    def test_a_ctrl_c_still_reaches_what_the_terminal_does_not(self):
        """timeout moves itself out of the terminal's foreground group, as a session of its own does, so only Turnstile can
        pass the Ctrl+C on; timeout then passes on one of its own, so the job may see more than one. A guard: it passes on
        the version of 22 December 2026."""
        for name, command in AWAY.items():
            with self.subTest(job=name):
                out, _code = self.ctrl_c(*command)
                self.assertIn("stopped", out)

    def test_two_gpu_jobs_started_in_two_folders_run_one_after_the_other(self):
        """Fails on the version of 22 December 2026: with ~ in the setting, or an empty one, both ran at once."""
        for number, state in enumerate(("~/queue", "")):
            home, events = self.tmp / f"home{number}", self.tmp / f"events{number}"
            home.mkdir()
            self.events = events
            env = {**self.env, "HOME": str(home), "TURNSTILE_STATE": state}
            jobs = []
            for name in ("one", "two"):
                folder = self.tmp / f"{name}{number}"
                folder.mkdir()
                jobs.append(subprocess.Popen([sys.executable, str(TOOL), "run", "--class", "other", "--mem", "100", "--max", "5",
                                              "--owner", name, *self.script(name, 0.6)], cwd=folder, env=env,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                self.addCleanup(self.reap, jobs[-1])
            with self.subTest(state=state):
                self.assertEqual([p.wait(timeout=60) for p in jobs], [0, 0])
                self.assertEqual([line.split()[0] for line in events.read_text().splitlines()], ["start", "end", "start", "end"])


@unittest.skipUnless(groups_work(), "systemd-run --user --scope does not work here")
class MemoryGroups(Process):
    groups = True

    def test_the_self_test_s_memory_check_ends_in_137_and_leaves_no_failed_group(self):
        """The kernel stops the job at its cap as always, but systemd does not close its group with the result oom-kill,
        which a desktop reports. Fails on the versions before, whose check always did."""
        own = pathlib.Path(tempfile.mkdtemp(prefix=turnstile.SELFTEST_FOLDER))
        self.addCleanup(shutil.rmtree, own, True)
        self.cfg = own / "memory.json"
        self.write_config(**{turnstile.QUIET_CHECK: True})
        grow = "import time\nb = []\nfor i in range(400):\n    b.append(bytearray(8 << 20)); time.sleep(0.01)\nprint('not stopped')"
        r = subprocess.run([sys.executable, str(TOOL), "cap", "--ram", "0.125", "--max", "1", "--owner", "quiet", "--",
                            sys.executable, "-I", "-c", grow], env={**self.env, "TURNSTILE_CONFIG": str(self.cfg)},
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertNotIn("not stopped", r.stdout)
        self.assertNotIn("reached its memory cap", r.stderr)  # which Turnstile says only on systemd's oom-kill

    def test_job_runs_in_its_own_group(self):
        out = shlex.quote(str(self.tmp / "cgroup"))
        probe = f"cat /proc/self/cgroup > {out}; cat /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max >> {out}"
        r = subprocess.run([sys.executable, str(TOOL), "cap", "--max", "1", "--owner", "g", "--", "sh", "-c", probe],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        group, cap = (self.tmp / "cgroup").read_text().splitlines()[:2]
        self.assertIn("turnstile-cap-", group)
        self.assertNotEqual(group, pathlib.Path("/proc/self/cgroup").read_text().strip())
        self.assertEqual(int(cap), 1 << 30)

    # This test makes the kernel stop a capped job on purpose, which the desktop reports as "the system is low on
    # memory". It runs only on request (TURNSTILE_LIVE_OOM_TEST=1), after any change to Turnstile's caps.
    @unittest.skipUnless(os.environ.get("TURNSTILE_LIVE_OOM_TEST") == "1",
                         "opt-in: deliberately OOM-kills a capped job; set TURNSTILE_LIVE_OOM_TEST=1")
    def test_runaway_job_is_stopped_alone(self):
        grow = "import time\nb = []\nfor i in range(400):\n    b.append(bytearray(8 << 20)); time.sleep(0.01)\nprint('not stopped')"
        r = subprocess.run([sys.executable, str(TOOL), "cap", "--ram", "0.125", "--max", "1", "--owner", "runaway", "--",
                            sys.executable, "-I", "-c", grow], env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertNotIn("not stopped", r.stdout)
        self.assertIn("reached its memory cap of 0.125 GiB", r.stderr)
        self.assertTrue(any(e["event"] == "memory_cap_reached" and e["owner"] == "runaway" for e in self.log_events()))

    def test_gpu_lock_stays_with_an_orphaned_job(self):
        first = self.job("orphan", seconds=3)
        deadline = time.time() + 30
        while not self.events.exists() and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
        first.kill()  # Turnstile itself dies, as it would with its terminal; the job lives on in its own group
        first.wait()
        r = subprocess.run([sys.executable, str(TOOL), "status"], env=self.env, capture_output=True, text=True, check=True)
        self.assertIn("GPU: running orphan", r.stdout)
        self.assertIn("Turnstile itself has gone, the job still runs", r.stdout)
        second = self.job("next", seconds=0.2)
        self.assertEqual(second.wait(timeout=60), 0)
        ev = {(k, n): t for k, n, t in self.read_events()}
        self.assertGreaterEqual(ev[("start", "next")], ev[("end", "orphan")])

    def test_peak_recorded(self):
        hold = "import time\nb = bytearray(64 << 20)\nfor i in range(0, len(b), 4096): b[i] = 1\ntime.sleep(1.5)"
        r = subprocess.run([sys.executable, str(TOOL), "cap", "--ram", "1", "--max", "1", "--owner", "peak", "--",
                            sys.executable, "-I", "-c", hold], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        done = [e for e in self.log_events() if e["event"] == "cap_finished" and e["owner"] == "peak"]
        self.assertGreaterEqual(done[0]["peak_gib"], 0.06)


class FlatpakGuard(unittest.TestCase):
    """The --flatpak guard, against fakes: nothing here starts bwrap, a proxy or a Flatpak program."""

    def setUp(self):
        layer = mock.patch.object(turnstile, "LAYER", "linux")  # also when the tests run with TURNSTILE_LAYER set
        layer.start()
        self.addCleanup(layer.stop)

    def test_flatpak_declaration_is_accepted_on_every_launch_route(self):
        for route, options in (("cap", []), ("run", ["--class", "other", "--mem", "0"]),
                               ("worker", ["--kind", "normal"])):
            with self.subTest(route=route), mock.patch.object(turnstile, "cmd_" + route, return_value=0) as launch, \
                    contextlib.redirect_stderr(io.StringIO()):
                try:
                    result = turnstile.main([route, *options, "--flatpak", "--max", "1", "--owner", "fake", "--", "true"])
                except SystemExit as error:
                    result = error.code
                self.assertEqual(result, 0, "--flatpak must be accepted before the payload")
                self.assertTrue(launch.call_args.args[0].flatpak)

    def test_undeclared_grouped_argv_is_byte_for_byte_the_original_path(self):
        payload = ['python3', 'nested turnstile.py', 'cap', '--', 'true']
        cfg = {'memory_groups': True, 'swap_cap_gib': 2}
        # The argv before the processor limit, which is its one addition, just before the payload.
        before_limit = ['systemd-run', '--user', '--scope', '--quiet', '--unit=unit', '-p', 'MemoryMax=1024M',
                        '-p', 'MemorySwapMax=2048M', '-p', 'OOMPolicy=kill', '--', *payload]
        split = before_limit.index('--')
        expected = [*before_limit[:split], '-p', 'CPUQuota=1400%', *before_limit[split:]]
        with mock.patch.object(turnstile, 'machine_threads', return_value=28):
            self.assertEqual(turnstile.grouped(cfg, 'unit', 1, payload), (expected, 'unit'))
        self.assertEqual(turnstile.grouped({'memory_groups': False}, 'unit', 1, payload), (payload, None))

    def test_declared_payload_enters_scope_before_proxy_and_keeps_grant_fds(self):
        command, scope = turnstile.grouped({}, 'unit', 1, ['sh', '-c', 'flatpak run anything'], True, (47, 52))
        self.assertEqual(scope, 'unit')
        split = command.index('--')
        self.assertEqual(command[0], 'systemd-run')
        helper = command[split + 1:]
        self.assertEqual(helper[:3], [sys.executable, '-B', '-I'])
        self.assertIn('_flatpak-job', helper)
        self.assertEqual(helper[helper.index('--unit') + 1], 'unit')
        self.assertEqual(helper[helper.index('--keep-fd'):helper.index('--')], ['--keep-fd', '47', '--keep-fd', '52'])
        self.assertEqual(helper[helper.index('--') + 1:], ['sh', '-c', 'flatpak run anything'])

    def test_filter_is_closed_except_for_named_keyring_methods(self):
        with mock.patch.dict(os.environ, {'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/fake/bus'}):
            argv = turnstile.flatpak_proxy_command(pathlib.Path('/job/bus'), 19)
        self.assertEqual(argv[:6], ['xdg-dbus-proxy', 'unix:path=/fake/bus', '/job/bus', '--fd=19', '--filter', '--log'])
        rules = argv[6:]
        expected = []
        for interface, methods, path in (
            ('org.freedesktop.Secret.Service', ('OpenSession', 'ReadAlias', 'SearchItems', 'Unlock', 'GetSecrets', 'CreateCollection'), ''),
            ('org.freedesktop.Secret.Collection', ('SearchItems', 'CreateItem'), '/*'),
            ('org.freedesktop.Secret.Item', ('GetSecret', 'SetSecret'), '/*'),
            ('org.freedesktop.Secret.Session', ('Close',), '/session/*'),
            ('org.freedesktop.Secret.Prompt', ('Prompt', 'Dismiss'), '/prompt/*'),
            ('org.freedesktop.DBus.Properties', ('Get', 'GetAll'), ''),
            ('org.freedesktop.DBus.Properties', ('Get', 'GetAll'), '/*'),
        ):
            expected.extend(f'--call=org.freedesktop.secrets={interface}.{method}@/org/freedesktop/secrets{path}' for method in methods)
        expected.append('--broadcast=org.freedesktop.secrets=org.freedesktop.Secret.Prompt.Completed@/org/freedesktop/secrets/prompt/*')
        self.assertEqual(rules, expected)
        self.assertFalse(any('portal' in rule or 'systemd1' in rule or rule.startswith(('--talk', '--own', '--see')) for rule in rules))

    def test_wrapper_replaces_the_real_bus_path_and_environment_and_hides_manager(self):
        runtime = f'/run/user/{os.getuid()}'
        argv = turnstile.flatpak_wrap(['flatpak', 'run', 'app'], pathlib.Path('/job/bus'), (47,))
        self.assertEqual(argv[:9], ['bwrap', '--dev-bind', '/', '/', '--tmpfs', runtime + '/systemd', '--bind', '/job/bus', runtime + '/bus'])
        self.assertIn(['--setenv', 'DBUS_SESSION_BUS_ADDRESS', 'unix:path=' + runtime + '/bus'], [argv[i:i+3] for i in range(len(argv))])
        self.assertIn('--unsetenv', argv)
        self.assertIn('DBUS_STARTER_ADDRESS', argv)
        self.assertIn('DBUS_STARTER_BUS_TYPE', argv)
        self.assertIn(['--sync-fd', '47'], [argv[i:i+2] for i in range(len(argv))])
        self.assertNotIn('--die-with-parent', argv)
        self.assertEqual(argv[-4:], ['--', 'flatpak', 'run', 'app'])

    def preflight(self, cfg=None, env=None, binary=None, socket_ok=True, manager_ok=True, probe=None):
        runtime = f'/run/user/{os.getuid()}'
        clean = {'XDG_RUNTIME_DIR': runtime, 'DBUS_SESSION_BUS_ADDRESS': f'unix:path={runtime}/bus'}
        if env:
            clean.update(env)
        if probe is None:
            probe = subprocess.CompletedProcess(['bwrap'], 0, '', '')
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(turnstile, 'STATE', pathlib.Path('/short/state')), \
                mock.patch.object(turnstile.shutil, 'which', side_effect=lambda name: None if name == binary else '/fake/' + name), \
                mock.patch.object(pathlib.Path, 'resolve', lambda path: path), \
                mock.patch.object(pathlib.Path, 'is_dir', return_value=manager_ok), \
                mock.patch.object(pathlib.Path, 'is_symlink', return_value=False), \
                mock.patch.object(pathlib.Path, 'is_socket', return_value=socket_ok), \
                mock.patch.object(turnstile.subprocess, 'run', side_effect=probe if isinstance(probe, Exception) else None,
                                  return_value=probe) as run:
            result = turnstile.flatpak_problem({} if cfg is None else cfg)
        return result, run

    def test_preflight_checks_dependencies_before_any_probe(self):
        for binary in ('bwrap', 'xdg-dbus-proxy'):
            why, run = self.preflight(binary=binary)
            self.assertIn(binary, why)
            run.assert_not_called()
        why, run = self.preflight(cfg={'memory_groups': False})
        self.assertIn('needs memory groups', why)
        run.assert_not_called()

    def test_preflight_rejects_missing_nonstandard_or_alternative_bus(self):
        for env, socket_ok, manager_ok in (({'DBUS_SESSION_BUS_ADDRESS': ''}, True, True),
                ({'DBUS_SESSION_BUS_ADDRESS': 'unix:abstract=fake'}, True, True),
                ({'DBUS_SESSION_BUS_ADDRESS': f'unix:path=/run/user/{os.getuid()}/bus;unix:path=/other'}, True, True),
                ({}, False, True), ({'XDG_RUNTIME_DIR': '/other'}, True, True), ({}, True, False)):
            with self.subTest(env=env, socket=socket_ok, manager=manager_ok):
                why, run = self.preflight(env=env, socket_ok=socket_ok, manager_ok=manager_ok)
                self.assertIsNotNone(why)
                run.assert_not_called()

    def test_preflight_probes_bwrap_and_reports_failure_without_payload(self):
        why, run = self.preflight()
        self.assertIsNone(why)
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], 'bwrap')
        self.assertEqual(argv[argv.index('--') + 1:], [sys.executable, '-I', '-S', '-c', ''])
        self.assertIn('--sync-fd', argv)
        self.assertEqual(len(run.call_args.kwargs['pass_fds']), 1)
        for failure in (OSError('synthetic'), subprocess.TimeoutExpired('bwrap', 30),
                        subprocess.CompletedProcess(['bwrap'], 1, '', 'synthetic')):
            why, _run = self.preflight(probe=failure)
            self.assertIsNotNone(why)

    def test_long_socket_path_is_refused_without_starting_proxy(self):
        runtime = f'/run/user/{os.getuid()}'
        with mock.patch.dict(os.environ, {'DBUS_SESSION_BUS_ADDRESS': f'unix:path={runtime}/bus', 'XDG_RUNTIME_DIR': runtime}), \
                mock.patch.object(turnstile, 'STATE', pathlib.Path('/' + 'a'*105)), \
                mock.patch.object(turnstile.shutil, 'which', return_value='/fake/tool'), \
                mock.patch.object(pathlib.Path, 'resolve', lambda path: path), \
                mock.patch.object(pathlib.Path, 'is_dir', return_value=True), \
                mock.patch.object(pathlib.Path, 'is_socket', return_value=True), \
                mock.patch.object(pathlib.Path, 'is_symlink', return_value=False), \
                mock.patch.object(turnstile.subprocess, 'run') as run:
            self.assertIn('TURNSTILE_STATE', turnstile.flatpak_problem({}))
        run.assert_not_called()

    def test_each_entry_refuses_before_groups_queues_slots_or_payload(self):
        for route, options in (('cap', []), ('run', ['--class', 'other', '--mem', '0']), ('worker', ['--kind', 'normal'])):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(turnstile, 'STATE', pathlib.Path(folder)/'untouched'), \
                    mock.patch.object(turnstile, 'config', return_value={}), \
                    mock.patch.object(turnstile, 'flatpak_problem', return_value='synthetic: xdg-dbus-proxy is missing'), \
                    mock.patch.object(turnstile, 'refuse_without_group') as groups, \
                    mock.patch.object(turnstile, 'run_child') as child, contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(turnstile.main([route, *options, '--flatpak', '--max', '1', '--owner', 'fake', '--', 'true']), 2)
                self.assertIn('xdg-dbus-proxy', err.getvalue())
                self.assertFalse((pathlib.Path(folder)/'untouched').exists())
                groups.assert_not_called()
                child.assert_not_called()

    def test_all_launch_routes_pass_the_declaration_and_their_lock_fds(self):
        for route, options in (('cap', []), ('run', ['--class', 'other', '--mem', '0']), ('worker', ['--kind', 'normal'])):
            for declared in (False, True):
                with self.subTest(route=route, declared=declared), tempfile.TemporaryDirectory() as folder, \
                        mock.patch.object(turnstile, 'STATE', pathlib.Path(folder)), \
                        mock.patch.object(turnstile, 'config', return_value={'windows': [], 'ram_reserve_gib': 0}), \
                        mock.patch.object(turnstile, 'flatpak_problem', return_value=None) as guard, \
                        mock.patch.object(turnstile, 'refuse_without_group', return_value=False), \
                        mock.patch.object(turnstile, 'ram_short', return_value=None), \
                        mock.patch.object(turnstile, 'gpu_memory', return_value={'free': 10000}), \
                        mock.patch.object(turnstile, 'proc_start', return_value='fake'), \
                        mock.patch.object(turnstile, 'run_child', return_value=0) as child:
                    argv = [route, *options, *(['--flatpak'] if declared else []), '--max', '1', '--owner', 'fake', '--', 'true']
                    self.assertEqual(turnstile.main(argv), 0)
                    cmd = child.call_args.args[0]
                    self.assertEqual('_flatpak-job' in cmd, declared)
                    self.assertEqual(guard.call_count, int(declared))
                    if route != 'cap' and declared:
                        self.assertEqual(int(cmd[cmd.index('--keep-fd') + 1]), child.call_args.kwargs['keep'][0])

    def test_internal_dispatch_passes_payload_and_grants(self):
        with mock.patch.object(turnstile, 'flatpak_job', return_value=7) as job:
            self.assertEqual(turnstile.main(['_flatpak-job', '--unit', 'fake', '--keep-fd', '19', '--', 'echo', 'test']), 7)
        job.assert_called_once_with('fake', ['echo', 'test'], (19,))

    def test_scope_wait_tracks_children_subgroups_zombies_and_unreadable_data(self):
        with tempfile.TemporaryDirectory() as folder:
            cg = pathlib.Path(folder)
            (cg/'cgroup.procs').write_text('11\n12\n')
            (cg/'sub').mkdir()
            (cg/'sub/cgroup.procs').write_text('13\n')
            with mock.patch.object(turnstile, 'process_table', return_value={11:(1,'S'), 12:(11,'S'), 13:(999,'S')}):
                self.assertTrue(turnstile.flatpak_scope_busy(cg, {11,12}))
            with mock.patch.object(turnstile, 'process_table', return_value={13:(999,'Z')}):
                self.assertFalse(turnstile.flatpak_scope_busy(cg, {11,12}))
            with mock.patch.object(turnstile, 'process_table', return_value={}):
                self.assertTrue(turnstile.flatpak_scope_busy(cg, {11,12}))
            (cg/'sub/cgroup.procs').write_text('unreadable-number')
            self.assertTrue(turnstile.flatpak_scope_busy(cg, {11,12}))
            with mock.patch.object(pathlib.Path, 'read_text', side_effect=OSError('synthetic')):
                self.assertTrue(turnstile.flatpak_scope_busy(cg, {11,12}))
            with mock.patch.object(turnstile.os, 'walk', side_effect=PermissionError('synthetic subgroup unreadable')):
                self.assertTrue(turnstile.flatpak_scope_busy(cg, {11,12}))
            with mock.patch.object(turnstile.os, 'walk', return_value=[]):
                self.assertTrue(turnstile.flatpak_scope_busy(cg, {11,12}))
            (cg/'sub/cgroup.procs').write_text('')
            with mock.patch.object(turnstile, 'process_table', side_effect=OSError('synthetic: too many open files')):
                self.assertTrue(turnstile.flatpak_scope_busy(cg, {11,12}))

    def run_fake_job(self, *, ready_ok=True, socket_ok=True, proxy_dead=False, spawn_error=None, write_error=False, busy=None,
                     proxy_spawn_error=False, terminate_race=False, proxy_timeout=False, why=None, proxy_dies=False):
        events=[]
        proxy=mock.Mock(pid=201)
        proxy.poll.side_effect=lambda: 1 if (proxy_dead or proxy.terminate.called or proxy.kill.called
                                             or proxy_dies and 'payload_start' in events) else None
        proxy.wait.side_effect=[subprocess.TimeoutExpired('synthetic proxy',5),0] if proxy_timeout else None
        proxy.wait.return_value=0
        payload=mock.Mock(pid=202)
        payload.wait.side_effect=lambda: events.append('payload_end') or 7
        endpoint=mock.Mock()
        endpoint.recv.return_value=b'x'
        peer=mock.Mock()
        peer.fileno.return_value=99
        def spawn(argv, **kwargs):
            if argv[0]=='xdg-dbus-proxy':
                events.append('proxy_start')
                if proxy_spawn_error:
                    raise OSError('synthetic proxy spawn failed')
                return proxy
            events.append('payload_start')
            if spawn_error:
                raise spawn_error
            return payload
        def membership(*_args):
            events.append('membership')
            answer=False if busy is None else busy.pop(0)
            if isinstance(answer,Exception):
                raise answer
            return answer
        def terminate():
            events.append('proxy_stop')
            if terminate_race:
                raise ProcessLookupError('synthetic proxy exit race')
        proxy.terminate.side_effect=terminate
        with tempfile.TemporaryDirectory() as root:
            folder=pathlib.Path(root)/'job'
            with mock.patch.object(turnstile, 'flatpak_folder', return_value=folder), \
                    mock.patch.object(turnstile, 'cgroup_of', return_value=pathlib.Path('/fake/unit.scope')), \
                    mock.patch.object(turnstile.socket, 'socketpair', return_value=(endpoint,peer)), \
                    mock.patch.object(turnstile.select, 'select', return_value=([endpoint] if ready_ok else [],[],[])), \
                    mock.patch.object(pathlib.Path, 'is_socket', return_value=socket_ok), \
                    mock.patch.dict(os.environ, {'DBUS_SESSION_BUS_ADDRESS':'unix:path=/fake/bus'}), \
                    mock.patch.object(turnstile.subprocess, 'Popen', side_effect=spawn) as popen, \
                    mock.patch.object(turnstile, 'flatpak_scope_busy', side_effect=membership), \
                    mock.patch.object(turnstile, 'exec_report', return_value=why), \
                    mock.patch.object(turnstile.time, 'sleep'), contextlib.redirect_stderr(io.StringIO()) as err:
                with mock.patch.object(turnstile, 'write_json', side_effect=OSError('synthetic')) if write_error else contextlib.nullcontext():
                    result=turnstile.flatpak_job('unit',['flatpak','run','app'],(47,))
            self.assertTrue((folder/'proxy.log').is_file())
            self.assertFalse((folder/'bus').exists())
            endpoint.close.assert_called_once()
            self.assertTrue(peer.close.called)
            if proxy_spawn_error:
                proxy.wait.assert_not_called()
            else:
                proxy.wait.assert_called()
            return result,events,popen,err.getvalue()

    def test_proxy_ready_before_payload_and_stops_after_every_scoped_process(self):
        result,events,popen,err=self.run_fake_job(busy=[True,False,False])
        self.assertEqual(result,7,err)
        self.assertLess(events.index('proxy_start'),events.index('payload_start'))
        self.assertLess(events.index('payload_end'),events.index('proxy_stop'))
        self.assertEqual(events.count('membership'),3)
        self.assertEqual(popen.call_args_list[0].kwargs['pass_fds'],(99,))
        self.assertEqual(popen.call_args_list[1].kwargs['pass_fds'][0],47)
        self.assertEqual(len(popen.call_args_list[1].kwargs['pass_fds']),2)  # and the start's report
        self.assertIn('--sync-fd',popen.call_args_list[1].args[0])

    def test_unready_dead_or_missing_proxy_socket_never_starts_payload(self):
        for settings in ({'ready_ok':False},{'socket_ok':False},{'proxy_dead':True},{'write_error':True}):
            with self.subTest(settings=settings):
                result,events,_popen,err=self.run_fake_job(**settings)
                self.assertEqual(result,2)
                self.assertNotIn('payload_start',events)
                self.assertIn('refused',err)
                if not settings.get('proxy_dead'):
                    self.assertIn('proxy_stop',events)

    def test_a_guard_that_fails_once_the_job_has_started_leaves_the_job_s_own_status(self):
        result,_events,_popen,err=self.run_fake_job(proxy_dies=True)
        self.assertEqual(result,7)
        self.assertIn("the exit status is the job's own",err)
        self.assertNotIn('refused',err)
        result,events,_popen,err=self.run_fake_job(busy=[OSError('synthetic'),False])
        self.assertEqual(result,7)
        self.assertIn('failed after the job had started (OSError',err)
        self.assertLess(events.index('payload_end'),events.index('proxy_stop'))

    def test_payload_spawn_failure_still_reaps_only_its_proxy(self):
        result,events,_popen,err=self.run_fake_job(spawn_error=OSError('synthetic'))
        self.assertEqual(result,2)
        self.assertIn('proxy_stop',events)
        self.assertIn('OSError',err)

    def test_a_command_that_cannot_be_started_is_refused_with_2_once_all_has_ended(self):
        result,events,_popen,err=self.run_fake_job(why='synthetic: no such file')
        self.assertEqual(result,2)
        self.assertIn('cannot be started (synthetic: no such file)',err)
        self.assertLess(events.index('membership'),events.index('proxy_stop'))

    def test_proxy_spawn_failure_exit_race_and_timeout_close_endpoints(self):
        result,events,_popen,err=self.run_fake_job(proxy_spawn_error=True)
        self.assertEqual(result,2)
        self.assertNotIn('payload_start',events)
        self.assertIn('OSError',err)
        for option in ({'terminate_race':True},{'proxy_timeout':True}):
            with self.subTest(option=option):
                result,events,_popen,err=self.run_fake_job(**option)
                self.assertEqual(result,7,err)
                self.assertIn('proxy_stop',events)

    def test_internal_supervisor_requires_its_scope_and_preserves_existing_folder(self):
        with mock.patch.object(turnstile, 'cgroup_of', return_value=pathlib.Path('/wrong.scope')), \
                mock.patch.object(turnstile.subprocess, 'Popen') as spawn, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(turnstile.flatpak_job('unit',['true'],()),2)
        spawn.assert_not_called()
        with tempfile.TemporaryDirectory() as root:
            folder=pathlib.Path(root)/'job'
            folder.mkdir()
            (folder/'bus').write_text('another job')
            with mock.patch.object(turnstile, 'cgroup_of', return_value=pathlib.Path('/unit.scope')), \
                    mock.patch.object(turnstile, 'flatpak_folder', return_value=folder), \
                    mock.patch.object(turnstile.subprocess, 'Popen') as spawn, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(turnstile.flatpak_job('unit',['true'],()),2)
            self.assertEqual((folder/'bus').read_text(),'another job')
            spawn.assert_not_called()

    def test_undeclared_worker_can_still_launch_nested_cap(self):
        with tempfile.TemporaryDirectory() as root:
            folder=pathlib.Path(root)
            cfg=folder/'config.json'
            cfg.write_text(json.dumps({'memory_groups':False,'normal_slots':1,'poll_seconds':0.01,'ram_reserve_gib':0}))
            meminfo=folder/'meminfo'
            meminfo.write_text('MemAvailable: 50000000 kB\n')
            env={**os.environ,'TURNSTILE_STATE':str(folder/'state'),'TURNSTILE_CONFIG':str(cfg),'TURNSTILE_MEMINFO':str(meminfo),
                 'PYTHONDONTWRITEBYTECODE':'1'}
            nested=[sys.executable,'-B',str(TOOL),'cap','--ram','1','--max','1','--owner','nested-fake','--',
                    sys.executable,'-I','-c','print("nested cap completed")']
            done=subprocess.run([sys.executable,'-B',str(TOOL),'worker','--kind','normal','--ram','1','--max','1',
                                 '--owner','outer-fake','--',*nested],env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(done.returncode,0,done.stderr)
            self.assertEqual(done.stdout.strip(),'nested cap completed')
            events=[json.loads(line)['event'] for line in (folder/'state/log.jsonl').read_text().splitlines()]
            self.assertIn('slot_taken',events)
            self.assertIn('cap_finished',events)
            self.assertIn('slot_returned',events)


def guard_problem() -> str | None:
    """Why the guard cannot work here (None when it can), as Turnstile finds it with a short state folder, as the live
    tests use one."""
    with mock.patch.object(turnstile, "STATE", pathlib.Path(tempfile.gettempdir())), mock.patch.object(turnstile, "LAYER", "linux"):
        return turnstile.flatpak_problem({}) if groups_work() else "systemd-run --user --scope does not work here"


GUARD_PROBLEM = guard_problem()


@unittest.skipIf(GUARD_PROBLEM, f"the --flatpak guard does not work here: {GUARD_PROBLEM}")
class FlatpakGuardLive(unittest.TestCase):
    """The guard for real, with ordinary commands in place of a Flatpak program: what a Flatpak program would use to
    leave the job is out of its reach, and the job otherwise runs as it does without the guard."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="ts-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        cfg = self.tmp / "turnstile.json"
        cfg.write_text(json.dumps({"normal_slots": 1, "short_slots": 1, "poll_seconds": 0.1, "ram_reserve_gib": 0,
                                   "swap_cap_gib": 0.25, "memory_margin_mib": 0, "windows": []}))
        smi = self.tmp / "fake-smi"
        smi.write_text('#!/bin/sh\ncase "$1" in --query-gpu*) echo "16376, 1000, 12000";; esac\n')
        smi.chmod(0o755)
        self.env = {**os.environ, "TURNSTILE_STATE": str(self.tmp / "s"), "TURNSTILE_CONFIG": str(cfg),
                    "TURNSTILE_SMI": str(smi), "TURNSTILE_LAYER": "linux"}
        self.runtime = f"/run/user/{os.getuid()}"

    def tool(self, route, *command, flatpak=True):
        kind = ["--kind", "normal"] if route == "worker" else []
        return subprocess.run([sys.executable, str(TOOL), route, *kind, *(["--flatpak"] if flatpak else []), "--ram", "0.5",
                               "--max", "1", "--owner", "live", "--", *command], env=self.env, capture_output=True, text=True,
                              timeout=60)

    def test_the_job_keeps_its_output_its_status_and_its_memory_group(self):
        for route in ("cap", "worker"):
            with self.subTest(route=route):
                r = self.tool(route, "sh", "-c", "cat /proc/self/cgroup; exit 7")
                self.assertEqual(r.returncode, 7, r.stderr)
                self.assertRegex(r.stdout, r"/turnstile-(cap|normal)-[0-9-]+\.scope\n$")

    def test_a_ctrl_c_reaches_what_the_terminal_does_not(self):
        """A guard: it passes on the version of 22 December 2026."""
        for name, command in AWAY.items():
            with self.subTest(job=name):
                out, _code = press_ctrl_c(self, self.env, "cap", "--flatpak", "--ram", "0.5", "--max", "1", "--owner", "live",
                                          "--", *command)
                self.assertIn("stopped", out)

    def test_a_command_that_is_found_but_cannot_be_started_is_refused_with_2_as_without_the_guard(self):
        for name, text in (("no-head", "echo ran\n"), ("bad-head", "#!/no/such/interpreter\n")):
            path = self.tmp / name
            path.write_text(text)
            path.chmod(0o755)
            for flatpak in (True, False):
                with self.subTest(name=name, flatpak=flatpak):
                    r = self.tool("cap", str(path), flatpak=flatpak)
                    self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
                    self.assertIn("the job's command cannot be started", r.stderr)

    def test_the_user_manager_is_out_of_reach_only_with_the_guard(self):
        probe = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--", "true"]
        self.assertEqual(self.tool("cap", *probe, flatpak=False).returncode, 0)  # what the guard closes works without it
        self.assertNotEqual(self.tool("cap", *probe).returncode, 0)
        r = self.tool("cap", "ls", "-A", f"{self.runtime}/systemd")
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    @unittest.skipUnless(shutil.which("busctl"), "needs busctl")
    def test_the_bus_answers_for_itself_and_for_no_other_service(self):
        ping = ["org.freedesktop.DBus.Peer", "Ping"]
        own = ["busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetId"]
        self.assertEqual(self.tool("cap", *own).returncode, 0)
        manager = ["busctl", "--user", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1", *ping]
        self.assertEqual(self.tool("cap", *manager, flatpak=False).returncode, 0)
        self.assertNotEqual(self.tool("cap", *manager).returncode, 0)

    def test_the_checks_before_the_wait_run_no_program_found_on_the_path(self):
        marker, strange = self.tmp / "marker", self.tmp / "bin" / "true"
        strange.parent.mkdir()
        strange.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n")
        strange.chmod(0o755)
        self.env["PATH"] = f"{strange.parent}{os.pathsep}{os.environ['PATH']}"
        r = self.tool("cap", "true")  # the job's own command: it runs once, as the job
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(marker.read_text(), "ran\n")

    def test_a_job_whose_bus_ends_early_keeps_its_own_status(self):
        p = subprocess.Popen([sys.executable, str(TOOL), "cap", "--flatpak", "--ram", "0.5", "--max", "1", "--owner", "live", "--",
                              "sh", "-c", "echo up; sleep 1; exit 7"], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True)
        self.addCleanup(p.kill)
        self.assertEqual(p.stdout.readline(), "up\n")
        guard = json.loads(next((self.tmp / "s" / "flatpak").glob("*/guard.json")).read_text())
        os.kill(guard["proxy_pid"], signal.SIGKILL)
        _out, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 7, err)
        self.assertIn("the exit status is the job's own", err)

    def test_a_grant_stays_taken_while_a_process_of_the_job_outlives_the_guard(self):
        """For each grant, the GPU and a worker slot: a process of the job that ignores SIGTERM and has closed every
        descriptor it inherited outlives Turnstile, the supervisor and bubblewrap, all killed at once, or a stop signal to
        the whole job, which ends the supervisor, the proxy and bubblewrap. The next job starts only once it has ended."""
        payload = ("import os, pathlib, signal, sys, time\nplace = pathlib.Path(sys.argv[1])\n"
                   "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nos.closerange(3, 4096)\n"
                   "(place / 'new').write_text(str(os.getpid()))\nos.rename(place / 'new', place / 'alive')\n"
                   "end = time.monotonic() + 40\nwhile not (place / 'finish').exists() and time.monotonic() < end:\n"
                   "    time.sleep(0.02)\n(place / 'ended').touch()\n")
        routes = {"gpu": (["run", "--class", "other", "--mem", "1"], "the GPU is still in use by live's job", "the GPU is running another job"),
                  "slot": (["worker", "--kind", "normal"], "all 1 normal slots in use", "all 1 normal slots in use")}

        def start(route, *command, **options):
            return subprocess.Popen([sys.executable, str(TOOL), *route[:1], *options.pop("flags", ()), *route[1:], "--ram", "0.5", "--max",
                                     "1", "--owner", "live", "--", *command], env=self.env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, text=True, **options)

        def until(what, seconds=20):
            end = time.monotonic() + seconds
            while not what() and time.monotonic() < end:
                time.sleep(0.05)
            self.assertTrue(what())

        for grant, (route, *reasons) in routes.items():
            for how in ("killed", "stopped"):
                with self.subTest(grant=grant, how=how):
                    place = self.tmp / f"{grant}-{how}"
                    place.mkdir()
                    first = start(route, sys.executable, "-c", payload, str(place), flags=["--flatpak"])
                    second = None
                    try:
                        until((place / "alive").exists)
                        pid = int((place / "alive").read_text())
                        group = turnstile.cgroup_of(pid)
                        self.assertRegex(group.name, r"^turnstile-(gpu|normal)-[0-9-]+\.scope$")
                        # Beside the job: at least the supervisor, the proxy and bubblewrap.
                        guards = [int(x) for x in (group / "cgroup.procs").read_text().split() if int(x) != pid]
                        self.assertGreaterEqual(len(guards), 3)
                        if how == "killed":
                            for other in (first.pid, *guards):
                                with contextlib.suppress(ProcessLookupError):
                                    os.kill(other, signal.SIGKILL)
                            first.wait(timeout=20)
                        else:
                            first.send_signal(signal.SIGTERM)
                        until(lambda: (group / "cgroup.procs").read_text().split() == [str(pid)])
                        second = start(route, "sh", "-c", f'test -e "{place}/ended" && : > "{place}/next"')
                        self.assertTrue(any(reason in (line := second.stderr.readline()) for reason in reasons), line)
                        time.sleep(0.5)
                        self.assertIsNone(second.poll())
                        (place / "finish").touch()
                        self.assertEqual(second.wait(timeout=30), 0)  # it found the earlier job ended
                        self.assertTrue((place / "next").exists())
                        if how == "stopped":  # the status is the signal's, though the job ignored it: the README says so
                            self.assertEqual(first.wait(timeout=20), 143)
                    finally:
                        (place / "finish").touch()
                        for p in (first, second):
                            if p is not None:
                                with contextlib.suppress(subprocess.TimeoutExpired):
                                    p.wait(timeout=20)
                                p.kill()
                                p.wait()
                                p.stderr.close()

    def test_the_guard_waits_for_a_process_left_behind_and_leaves_its_log(self):
        done = self.tmp / "done"
        r = self.tool("worker", "sh", "-c", f"(sleep 1; echo x > {shlex.quote(str(done))}) >/dev/null 2>&1 & exit 0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(done.exists())
        left = sorted(p.name for p in (self.tmp / "s" / "flatpak").glob("*/*"))
        self.assertEqual(left, ["guard.json", "proxy.log"])


class FirstReadExecStep(unittest.TestCase):
    """F03 of the first read, its code part, with memory groups on, against a fake systemd-run that starts the command
    as the real one does with --scope (in its own process, with the descriptors it was given) and a fake systemctl that
    reports the scope ended: a command that cannot be started is refused with 2, as on every other path, and so is a job
    whose memory group systemd-run cannot start; the job's own status and output come through; the job holds no
    descriptor of Turnstile's own."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        fakes = self.tmp / "bin"
        fakes.mkdir()
        (fakes / "systemd-run").write_text(
            '#!/bin/sh\nwhile [ "$1" != "--" ]; do shift; done\nshift\n'
            'if [ -n "$FAKE_SCOPE_FAILS" ] && [ -n "$5" ]; then echo "Failed to start transient scope unit" >&2; exit 1; fi\n'
            'exec "$@"\n')
        (fakes / "systemctl").write_text('#!/bin/sh\ncase "$2" in is-active) echo inactive; exit 3;; show) echo success;; esac\n')
        for f in fakes.iterdir():
            f.chmod(0o755)
        (self.tmp / "meminfo").write_text("MemTotal:       67108864 kB\nMemAvailable:   62914560 kB\n")
        (self.tmp / "turnstile.json").write_text(json.dumps({"normal_slots": 1, "short_slots": 1, "poll_seconds": 0.1,
                                                             "memory_groups": True, "ram_reserve_gib": 0, "windows": []}))
        env = {k: v for k, v in os.environ.items() if k not in ("TURNSTILE_LAYER", "PYTHON_CPU_COUNT")}
        self.env = {**env, "PATH": f"{fakes}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
                    "TURNSTILE_STATE": str(self.tmp / "state"), "TURNSTILE_CONFIG": str(self.tmp / "turnstile.json"),
                    "TURNSTILE_MEMINFO": str(self.tmp / "meminfo"), "TURNSTILE_REGISTRY": str(self.tmp / "registry.json")}

    def cap(self, *command, drop=(), **env):
        base = {k: v for k, v in self.env.items() if not k.startswith(drop)} if drop else self.env
        return subprocess.run([sys.executable, str(TOOL), "cap", "--ram", "0.25", "--max", "1", "--owner", "x", "--", *command],
                              env={**base, **env}, capture_output=True, text=True, timeout=60)

    def test_F03_a_command_that_cannot_be_started_in_its_memory_group_is_refused_with_2(self):
        broken = self.tmp / "bad interpreter"
        broken.write_text("#!/no/such/interpreter\necho never\n")
        broken.chmod(0o755)
        r = self.cap(str(broken))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("refused: the job's command cannot be started ([Errno 2] No such file or directory", r.stderr)
        self.assertIn(repr(str(broken)), r.stderr)  # the command it could not start
        self.assertNotIn("memory group", r.stderr)  # the exec's own failure, not systemd-run's
        self.assertNotIn("Traceback", r.stderr)

    def test_the_check_before_the_wait_runs_no_program_found_on_the_path(self):
        """Fails on the versions before 22 December 2026: the check ran whatever stood first on the PATH as "true"."""
        marker, strange = self.tmp / "marker", self.tmp / "bin" / "true"
        strange.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n")
        strange.chmod(0o755)
        r = self.cap("true")  # the job's own command: it runs once, as the job
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(marker.read_text(), "ran\n")

    def test_F03_a_job_whose_memory_group_cannot_be_started_is_refused_with_2(self):
        marker = self.tmp / "ran"
        r = self.cap("sh", "-c", f"touch '{marker}'", FAKE_SCOPE_FAILS="1")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("memory group could not be started", r.stderr)
        self.assertFalse(marker.exists())

    def test_a_systemd_that_does_not_know_a_setting_is_found_before_the_wait(self):
        """Fails on the version of 22 December 2026: its check asked for MemoryMax alone, so on a systemd before 253,
        which knows no OOMPolicy for a scope, the job waited its turn and was then refused."""
        fake = self.tmp / "bin" / "systemd-run"
        fake.write_text(fake.read_text().replace("#!/bin/sh\n", '#!/bin/sh\ncase " $* " in *" OOMPolicy=kill "*) '
                                                 'echo "Unknown assignment: OOMPolicy=kill" >&2; exit 1;; esac\n', 1))
        r = self.cap("true")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Unknown assignment: OOMPolicy=kill", r.stderr)
        self.assertTrue(r.stderr.endswith(
            "Do not start the job without Turnstile. If an agent's sandbox blocks it, run Turnstile outside the sandbox. "
            "Without a systemd user session, or with systemd older than 253, the machine's owner can set "
            "\"memory_groups\": false in the settings; jobs then have no memory cap and no processor limit.\n"), r.stderr)
        self.assertFalse((self.tmp / "state").exists())

    def test_F03_the_job_s_own_status_and_output_come_through(self):
        """A guard: it passed on the version the first read saw, before the exec step."""
        r = self.cap("sh", "-c", "echo out; echo err >&2; exit 7")
        self.assertEqual((r.returncode, r.stdout), (7, "out\n"), r.stderr)
        self.assertIn("err", r.stderr)

    def test_F03_the_job_holds_no_descriptor_of_turnstile_s_own(self):
        """A guard: it passed on the version the first read saw, whose jobs held none either."""
        out = self.tmp / "descriptors"
        probe = ("import os\nlinks = []\nfor fd in sorted(int(f) for f in os.listdir('/proc/self/fd')):\n    try:\n"
                 "        links.append(f'{fd} ' + os.readlink(f'/proc/self/fd/{fd}'))\n    except OSError:\n        pass\n"
                 f"open({str(out)!r}, 'w').write('\\n'.join(links))\n")
        r = self.cap(sys.executable, "-c", probe)
        self.assertEqual(r.returncode, 0, r.stderr)
        beyond = [line for line in out.read_text().splitlines() if int(line.split()[0]) > 2]
        self.assertEqual([line for line in beyond if "pipe:" in line], [], beyond)  # the exec step's report is closed

    def test_F03_the_job_gets_the_signals_and_locale_it_would_get_without_the_exec_step(self):
        """A guard: it passed on the version the first read saw, which had no exec step."""
        r = self.cap("sh", "-c", 'grep SigIgn /proc/$$/status; echo "${LC_CTYPE-unset}"', drop=("LC_", "LANG"), LANG="C",
                     PYTHONCOERCECLOCALE="0")
        self.assertEqual(r.returncode, 0, r.stderr)
        ignored, ctype = r.stdout.split("\n")[:2]
        mask = int(ignored.split()[1], 16)
        self.assertEqual(mask & (1 << (signal.SIGPIPE - 1) | 1 << (signal.SIGXFSZ - 1)), 0, ignored)  # not ignored
        self.assertEqual(ctype, "unset")  # the exec step's own Python start sets none for the job
        r = self.cap("sh", "-c", 'echo "$LC_CTYPE"', LC_CTYPE="C.UTF-8")
        self.assertEqual(r.stdout, "C.UTF-8\n", r.stderr)


class ShippedDefaults(unittest.TestCase):
    """The example ships its settings and a registry beside the script. Without TURNSTILE_REGISTRY the research class reads
    the registry beside the script; its example project is admitted and its support tool is refused."""

    def test_default_registry_is_beside_the_script(self):
        env = {k: v for k, v in os.environ.items() if k != "TURNSTILE_REGISTRY"}
        code = "import turnstile; print(turnstile.REGISTRY == turnstile.HERE / 'registry.json')"
        r = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(HERE.parent), env=env, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.stdout.strip(), "True", r.stderr)

    def test_shipped_registry_admits_its_example_project_only(self):
        reg = json.loads((HERE.parent / "registry.json").read_text(encoding="utf-8"))
        self.assertTrue(turnstile.research_ok("example-project", reg)[0])
        self.assertFalse(turnstile.research_ok("example-support-tool", reg)[0])

    def test_shipped_settings_parse(self):
        cfg = json.loads((HERE.parent / "turnstile.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["normal_slots"], cfg["short_slots"], cfg["windows"]), (6, 2, []))


if __name__ == "__main__":
    unittest.main()
