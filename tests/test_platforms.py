#!/usr/bin/env python3
"""Tests for turnstile.py on Windows and macOS, and for the processor limit on Linux.

What matters. Linux: every memory group gets systemd's CPUQuota at half the threads the machine reports, just before
the payload, the rest of the argument list unchanged; with memory groups off a job gets no limit; when the thread count
cannot be read every route refuses before its queue, slot or payload. Everywhere: no Linux-only name outside the Linux
layer; the module imports as Windows (without fcntl) and as macOS; the structures have the layouts of Microsoft's and
Apple's headers, in fixed-width types. Windows, against a fake kernel32: the lock is a file opened with no sharing; the
internal step makes the job object and sets every cap (committed memory, a hard processor rate of 5000) and the
completion port before it joins the job, and starts the job only after; a cap that cannot be set refuses the job before
it starts; Windows' memory report ends the whole job with 137, also when it comes as the last process ends; the polite
stop is CTRL_BREAK to the step's process group and the kill TerminateJobObject with 137; a record's job object keeps
its grant while it counts processes or cannot be read; liveness never uses os.kill; Task Scheduler states map to
running and ended. macOS's readers, against a fake libSystem: the processes of a session, processor time converted from
Mach absolute time, the physical footprint, start times, the memory available. The macOS layer for real (on Linux with
/proc readers, TURNSTILE_LAYER=session; on macOS with libproc): a job past its memory cap is stopped with 137; option A
holds busy processes near their limit; the grant is kept until every process of the job has ended, also after its
launcher is killed; nothing the step stopped is left stopped. Native classes check the real readers on Windows and
macOS; the self-test (turnstile.py selftest) checks the caps there for real. The SolRead classes hold a test for each
of the 13 issues of the November 2026 review (N1 to N13) and for the four of its mutants the tests above let survive
(M05, M06, M09 and M11); each fails on the version that review read. The FirstRead, SecondRead, ThirdRead, FourthRead,
FifthRead and SixthRead classes hold the tests for the faults the reads of 16, 17 and 18 November 2026 found, and for
the gap the sixth read found in a note (each class names its read and faults). Most fail on the version their read saw;
each one that passed there (it guards what that version already did, or closes a gap in its tests) says so in its
docstring or in its class's, and so does each one that errors there, with why. The PlatformRunGuards class holds the
test for the fault that the run on GitHub's Windows runners of 18 November 2026 found in these tests: a class that took
another class's test parts without its skips. The WaitingRecords class: on every system a waiting job says why in
status. The FlatpakElsewhere class: --flatpak is refused off the Linux layer. The RefusedAtOnce class: settings, a
registry or a state folder that cannot be used are refused with one line and 2 before anything is queued. The HelpText
class: --help names the commands first. The WindowsLauncher and GpuUsersOnWindows classes, with stand-ins: a .cmd file
given by its bare name is refused, every wait for the step has a time limit, and status names GPU programs whole. The
WindowsAtTheCap class: the internal step ends its job with 137 also when the cap leaves the step itself no memory, the
fault GitHub's Windows runner of 25 December 2026 found, and Turnstile ends a job whose step has died.
"""
from __future__ import annotations

import ast
import contextlib
import ctypes
import errno
import importlib.util
import io
import json
import ntpath
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
TOOL = HERE.parent / "turnstile.py"
sys.path.insert(0, str(HERE.parent))

import turnstile  # noqa: E402

LINUX, MACOS, WINDOWS = sys.platform.startswith("linux"), sys.platform == "darwin", sys.platform == "win32"
SIXTY_FOUR = ctypes.sizeof(ctypes.c_void_p) == 8


def groups_work() -> bool:
    try:
        return subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--collect", "--", "true"],
                              capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def has_fcntl() -> bool:
    try:
        import fcntl  # noqa: F401
    except ImportError:
        return False
    return True


def load_as(platform: str, hide_fcntl: bool = False):
    """A fresh copy of turnstile.py imported as if on another system. On a host without fcntl (Windows), a POSIX
    system's copy imports an empty stand-in for it, which these tests never call."""
    spec = importlib.util.spec_from_file_location(f"turnstile_as_{platform}", TOOL)
    module = importlib.util.module_from_spec(spec)
    if hide_fcntl:
        modules = {"fcntl": None}
    elif platform != "win32" and not has_fcntl():
        modules = {"fcntl": types.ModuleType("fcntl")}
    else:
        modules = {}
    with mock.patch.object(sys, "platform", platform), mock.patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class Static(unittest.TestCase):
    LINUX_ONLY = {  # name or text: where it may appear
        "fcntl": {"Lock.take", "Lock.release", "<module>"},
        "/proc": {"<module>", "proc_start", "session_alive", "cgroup_of", "process_table", "ProcReader.members",
                  "ProcReader.usage"},
        "systemd-run": {"grouped", "groups_problem"},
        "systemctl": {"scope_result", "scope_state", "signal_job", "<module>"},
        "prctl": {"adopt_orphans"},
        "bwrap": {"flatpak_wrap", "flatpak_problem", "flatpak_job"},
        "xdg-dbus-proxy": {"flatpak_problem", "flatpak_proxy_command"},
        "/run/user": {"flatpak_wrap", "flatpak_problem"},
    }

    def test_no_linux_only_name_outside_the_linux_layer(self):
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and ast.get_docstring(n) is not None}
        found = []

        def walk(node, where):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                    walk(child, child.name if where == "<module>" else f"{where}.{child.name}")
                    continue
                if isinstance(child, ast.Constant) and isinstance(child.value, str) and id(child) not in docstrings:
                    found.extend((token, where) for token in self.LINUX_ONLY if token != "fcntl" and token in child.value)
                if isinstance(child, ast.Name) and child.id == "fcntl":
                    found.append(("fcntl", where))
                if isinstance(child, ast.Attribute) and child.attr == "prctl":
                    found.append(("prctl", where))
                walk(child, where)

        walk(tree, "<module>")
        self.assertEqual({token for token, _where in found}, set(self.LINUX_ONLY))  # the walk sees every one of them
        for token, where in found:
            with self.subTest(token=token, where=where):
                self.assertIn(where, self.LINUX_ONLY[token])

    def test_no_machine_sized_windows_types(self):
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        used = [n for n in ast.walk(tree) if (isinstance(n, ast.Attribute) and n.attr == "wintypes")
                or (isinstance(n, ast.Import) and any("wintypes" in a.name for a in n.names))
                or (isinstance(n, ast.ImportFrom) and (any(a.name == "wintypes" for a in n.names) or "wintypes" in (n.module or "")))]
        self.assertEqual(used, [])  # ctypes.wintypes's sizes follow the machine the code runs on (DWORD is 8 bytes here)

    def test_the_module_imports_as_windows_without_fcntl_and_as_macos(self):
        win = load_as("win32", hide_fcntl=True)
        self.assertEqual((win.SYSTEM, win.LAYER), ("windows", "windows"))
        self.assertFalse(hasattr(win, "fcntl"))
        if "TURNSTILE_UNITCTL" not in os.environ:
            self.assertEqual(win.UNITCTL, "powershell")
        mac = load_as("darwin")
        self.assertEqual((mac.SYSTEM, mac.LAYER), ("macos", "session"))
        other = load_as("freebsd14")
        self.assertEqual(other.LAYER, "none")
        self.assertIn("not on freebsd14", other.layer_problem({}))

    def test_a_layer_this_system_cannot_run_is_refused(self):
        with mock.patch.dict(os.environ, {"TURNSTILE_LAYER": "windows"}):
            module = load_as("darwin")
        self.assertEqual(module.LAYER, "none")


@unittest.skipUnless(LINUX, "Linux's processor limit")
class LinuxProcessorLimit(unittest.TestCase):
    payload = ["python3", "job.py"]

    def argv(self, threads, cfg=None):
        with mock.patch.object(turnstile, "machine_threads", return_value=threads):
            return turnstile.grouped({"memory_groups": True} if cfg is None else cfg, "unit", 1, list(self.payload))[0]

    def test_the_limit_is_half_the_threads_the_machine_reports(self):
        for threads, quota in ((28, "1400%"), (27, "1350%"), (2, "100%"), (1, "50%")):
            with self.subTest(threads=threads):
                command = self.argv(threads)
                split = command.index("--")
                self.assertEqual(command[split - 2:split], ["-p", f"CPUQuota={quota}"])
                self.assertEqual([x for x in command[:split] if x.startswith("CPU")], [f"CPUQuota={quota}"])
                self.assertEqual(command[split + 1:], self.payload)

    def test_the_argument_list_is_the_public_one_with_the_limit_before_the_payload(self):
        # The public file's grouped() for these inputs, byte for byte, with only "-p CPUQuota=1400%" added before "--".
        with mock.patch.object(turnstile, "machine_threads", return_value=28):
            got = turnstile.grouped({"swap_cap_gib": 0.25}, "turnstile-cap-1", 1.5, ["sh", "-c", "true"])
        self.assertEqual(got, (["systemd-run", "--user", "--scope", "--quiet", "--unit=turnstile-cap-1", "-p", "MemoryMax=1536M",
                                "-p", "MemorySwapMax=256M", "-p", "OOMPolicy=kill", "-p", "CPUQuota=1400%", "--", "sh", "-c",
                                "true"], "turnstile-cap-1"))

    def test_no_limit_without_memory_groups(self):
        self.assertIn("CPUQuota=1400%", self.argv(28))
        for threads in (28, None):
            with self.subTest(threads=threads), mock.patch.object(turnstile, "machine_threads", return_value=threads), \
                    mock.patch.object(turnstile, "adopt_orphans", return_value=True):
                self.assertEqual(turnstile.grouped({"memory_groups": False}, "unit", 1, list(self.payload)), (self.payload, None))
                self.assertIsNone(turnstile.groups_problem({"memory_groups": False}))

    def test_an_unreadable_thread_count_never_starts_a_job_without_the_limit(self):
        with mock.patch.object(turnstile, "machine_threads", return_value=None), \
                mock.patch.object(turnstile.subprocess, "run") as probe:
            self.assertIn("thread count cannot be read", turnstile.groups_problem({"memory_groups": True}))
            probe.assert_not_called()
            with self.assertRaises(RuntimeError):
                turnstile.grouped({"memory_groups": True}, "unit", 1, list(self.payload))

    def test_every_route_refuses_before_its_queue_slot_or_payload_when_the_count_cannot_be_read(self):
        for route, options in (("cap", []), ("run", ["--class", "other", "--mem", "0"]), ("worker", ["--kind", "normal"])):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(turnstile, "STATE", pathlib.Path(folder) / "untouched"), \
                    mock.patch.object(turnstile, "config", return_value={"windows": []}), \
                    mock.patch.object(turnstile, "machine_threads", return_value=None), \
                    mock.patch.object(turnstile, "ram_short", return_value=None), \
                    mock.patch.object(turnstile, "gpu_memory", return_value={"free": 10000}), \
                    mock.patch.object(turnstile, "proc_start", return_value="fake"), \
                    mock.patch.object(turnstile, "run_child", return_value=0) as child, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(turnstile.main([route, *options, "--max", "1", "--owner", "fake", "--", "true"]), 2)
                self.assertIn("thread count cannot be read", err.getvalue())
                self.assertFalse((pathlib.Path(folder) / "untouched").exists())
                child.assert_not_called()

    @unittest.skipUnless(LINUX and groups_work(), "needs systemd user scopes")
    def test_every_route_runs_its_job_with_the_processor_limit(self):
        expected = f"{os.sysconf('SC_NPROCESSORS_ONLN') * 50 * 1000} 100000"
        with tempfile.TemporaryDirectory() as folder:
            tmp = pathlib.Path(folder)
            cfg = tmp / "turnstile.json"
            cfg.write_text(json.dumps({"normal_slots": 1, "short_slots": 1, "poll_seconds": 0.1, "memory_margin_mib": 0,
                                       "job_ram_gib": 1, "worker_ram_gib": 1, "ram_reserve_gib": 0, "swap_cap_gib": 0.25,
                                       "windows": []}))
            smi = tmp / "fake-smi"
            smi.write_text("#!/bin/sh\ncase \"$1\" in --query-gpu*) echo '16376, 0, 16376';; *) ;; esac\n")
            smi.chmod(0o755)
            env = {**os.environ, "TURNSTILE_STATE": str(tmp / "state"), "TURNSTILE_CONFIG": str(cfg), "TURNSTILE_SMI": str(smi),
                   "PYTHON_CPU_COUNT": "1000"}  # N7: an inherited override must not reach the limit the scope reads back
            for route, options in (("cap", []), ("run", ["--class", "other", "--mem", "0"]), ("worker", ["--kind", "normal"])):
                with self.subTest(route=route):
                    out = tmp / f"cpu-{route}"
                    probe = f"cat /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/cpu.max > '{out}'"
                    r = subprocess.run([sys.executable, str(TOOL), route, *options, "--max", "1", "--owner", "g", "--", "sh",
                                        "-c", probe], env=env, capture_output=True, text=True, timeout=60)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(out.read_text().strip(), expected)


@unittest.skipUnless(SIXTY_FOUR, "layouts for 64-bit processes")
class Layouts(unittest.TestCase):
    """Sizes and offsets in fixed-width types, from the field lists of Microsoft's and Apple's headers (Microsoft's
    windows-rs for the job structures, Microsoft's pages for MEMORYSTATUSEX and FILETIME, XNU for the macOS ones)."""

    def assertLayout(self, structure, size, fields, offsets):
        self.assertEqual(ctypes.sizeof(structure), size)
        self.assertEqual([f[0] for f in structure._fields_], fields)
        for name, offset in offsets.items():
            self.assertEqual(getattr(structure, name).offset, offset, name)

    def test_windows(self):
        t = turnstile
        self.assertLayout(t.BasicLimit, 64, ["PerProcessUserTimeLimit", "PerJobUserTimeLimit", "LimitFlags",
                                             "MinimumWorkingSetSize", "MaximumWorkingSetSize", "ActiveProcessLimit",
                                             "Affinity", "PriorityClass", "SchedulingClass"], {"LimitFlags": 16, "Affinity": 48})
        self.assertLayout(t.IoCounters, 48, ["ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                             "ReadTransferCount", "WriteTransferCount", "OtherTransferCount"], {})
        self.assertLayout(t.ExtendedLimit, 144, ["BasicLimitInformation", "IoInfo", "ProcessMemoryLimit", "JobMemoryLimit",
                                                 "PeakProcessMemoryUsed", "PeakJobMemoryUsed"],
                          {"JobMemoryLimit": 120, "PeakJobMemoryUsed": 136})
        self.assertLayout(t.BasicAccounting, 48, ["TotalUserTime", "TotalKernelTime", "ThisPeriodTotalUserTime",
                                                  "ThisPeriodTotalKernelTime", "TotalPageFaultCount", "TotalProcesses",
                                                  "ActiveProcesses", "TotalTerminatedProcesses"], {"ActiveProcesses": 40})
        self.assertLayout(t.CpuRateControl, 8, ["ControlFlags", "CpuRate"], {"CpuRate": 4})
        self.assertLayout(t.AssociatePort, 16, ["CompletionKey", "CompletionPort"], {"CompletionPort": 8})
        self.assertLayout(t.MemoryStatusEx, 64, ["dwLength", "dwMemoryLoad", "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                 "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                 "ullAvailExtendedVirtual"], {"ullAvailPhys": 16})
        self.assertLayout(t.FileTime, 8, ["dwLowDateTime", "dwHighDateTime"], {"dwHighDateTime": 4})

    def test_macos(self):
        t = turnstile
        self.assertLayout(t.ProcBsdInfo, 136, ["pbi_flags", "pbi_status", "pbi_xstatus", "pbi_pid", "pbi_ppid", "pbi_uid",
                                               "pbi_gid", "pbi_ruid", "pbi_rgid", "pbi_svuid", "pbi_svgid", "rfu_1", "pbi_comm",
                                               "pbi_name", "pbi_nfiles", "pbi_pgid", "pbi_pjobc", "e_tdev", "e_tpgid",
                                               "pbi_nice", "pbi_start_tvsec", "pbi_start_tvusec"],
                          {"pbi_comm": 48, "pbi_name": 64, "pbi_start_tvsec": 120, "pbi_start_tvusec": 128})
        self.assertLayout(t.RusageInfoV1, 144, ["ri_uuid", "ri_user_time", "ri_system_time", "ri_pkg_idle_wkups",
                                                "ri_interrupt_wkups", "ri_pageins", "ri_wired_size", "ri_resident_size",
                                                "ri_phys_footprint", "ri_proc_start_abstime", "ri_proc_exit_abstime",
                                                "ri_child_user_time", "ri_child_system_time", "ri_child_pkg_idle_wkups",
                                                "ri_child_interrupt_wkups", "ri_child_pageins", "ri_child_elapsed_abstime"],
                          {"ri_user_time": 16, "ri_system_time": 24, "ri_phys_footprint": 72, "ri_child_user_time": 96,
                           "ri_child_system_time": 104, "ri_child_elapsed_abstime": 136})
        self.assertLayout(t.MachTimebase, 8, ["numer", "denom"], {"denom": 4})


class FakeKernel32:
    """kernel32 as the Windows layer sees it, in memory: files opened with no sharing, processes, job objects with
    their limits and a completion port's messages, and the last error. Every call is recorded in `calls`; a call named
    in `fail` fails with `fail_error`."""

    def __init__(self):
        self.calls, self.err, self.next, self.fail, self.fail_error = [], 0, 100, set(), 50
        self.files, self.handles, self.processes, self.jobs = {}, {}, {}, {}
        self.active, self.on_terminate, self.peak = (lambda: 1), (lambda code: None), 77 << 20
        self.messages, self.denied, self.threads = [], set(), 12

    def last_error(self):
        return self.err

    def _record(self, name, *args):
        self.calls.append((name, args))
        if name in self.fail:
            self.err = self.fail_error
            return True
        self.err = 0
        return False

    def _handle(self, kind, what):
        self.next += 4
        self.handles[self.next] = (kind, what)
        return self.next

    def CreateFileW(self, path, access, share, security, disposition, flags, template):
        if self._record("CreateFileW", path, access, share, disposition):
            return turnstile.INVALID_HANDLE
        if path in self.files:
            self.err = turnstile.ERROR_SHARING_VIOLATION
            return turnstile.INVALID_HANDLE
        self.files[path] = h = self._handle("file", path)
        return h

    def CloseHandle(self, h):
        self._record("CloseHandle", h)
        kind, what = self.handles.pop(h, (None, None))
        if kind == "file":
            self.files.pop(what, None)
        return 1

    def OpenProcess(self, access, inherit, pid):
        self._record("OpenProcess", access, pid)
        if pid in self.denied:
            self.err = turnstile.ERROR_ACCESS_DENIED
            return None
        if pid not in self.processes:
            self.err = 87
            return None
        return self._handle("process", pid)

    def WaitForSingleObject(self, h, milliseconds):
        self._record("WaitForSingleObject", h, milliseconds)
        return turnstile.WAIT_TIMEOUT if self.processes[self.handles[h][1]]["alive"] else 0

    def GetProcessTimes(self, h, created, exited, kernel, user):
        self._record("GetProcessTimes", h)
        when = self.processes[self.handles[h][1]]["created"]
        created._obj.dwLowDateTime, created._obj.dwHighDateTime = when & 0xFFFFFFFF, when >> 32
        return 1

    def GlobalMemoryStatusEx(self, status):
        self._record("GlobalMemoryStatusEx", status._obj.dwLength)
        status._obj.ullAvailPhys = 8 << 30
        return 1 if status._obj.dwLength == ctypes.sizeof(turnstile.MemoryStatusEx) else 0

    def CreateJobObjectW(self, security, name):
        if self._record("CreateJobObjectW", name):
            return None
        existed = name in self.jobs
        self.jobs.setdefault(name, {"set": {}, "assigned": 0})
        h = self._handle("job", name)
        self.err = turnstile.ERROR_ALREADY_EXISTS if existed else 0
        return h

    def OpenJobObjectW(self, access, inherit, name):
        if self._record("OpenJobObjectW", access, name) or name not in self.jobs:
            self.err = self.err or turnstile.ERROR_FILE_NOT_FOUND
            return None
        return self._handle("job", name)

    def SetInformationJobObject(self, job, info_class, info, size):
        if self._record("SetInformationJobObject", info_class, size) or size != ctypes.sizeof(info._obj):
            return 0
        self.jobs[self.handles[job][1]]["set"][info_class] = type(info._obj).from_buffer_copy(info._obj)
        return 1

    def QueryInformationJobObject(self, job, info_class, info, size, returned):
        if self._record("QueryInformationJobObject", info_class):
            return 0
        if info_class == turnstile.JOB_BASIC_ACCOUNTING:
            info._obj.ActiveProcesses = self.active()
        else:
            info._obj.PeakJobMemoryUsed = self.peak
        return 1

    def AssignProcessToJobObject(self, job, process):
        if self._record("AssignProcessToJobObject", process):
            return 0
        self.jobs[self.handles[job][1]]["assigned"] += 1
        return 1

    def GetCurrentProcess(self):
        return "this process"

    def TerminateJobObject(self, job, code):
        if self._record("TerminateJobObject", code):
            return 0
        self.on_terminate(code)
        return 1

    def CreateIoCompletionPort(self, file, existing, key, threads):
        if self._record("CreateIoCompletionPort", file):
            return None
        return self._handle("port", None)

    def GetQueuedCompletionStatus(self, port, message, key, overlapped, milliseconds):
        self._record("GetQueuedCompletionStatus", milliseconds)
        if self.messages:
            message._obj.value = self.messages.pop(0)
            return 1
        time.sleep(min(milliseconds, 20) / 1000)
        return 0

    def GenerateConsoleCtrlEvent(self, event, group):
        self._record("GenerateConsoleCtrlEvent", event, group)
        return 1

    def GetActiveProcessorCount(self, group):
        return 0 if self._record("GetActiveProcessorCount", group) else self.threads

    def names(self):
        return [c[0] for c in self.calls]


class WindowsLayer(unittest.TestCase):
    def setUp(self):
        self.k = FakeKernel32()
        self.w = turnstile.Win32(self.k)
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        for patch in (mock.patch.dict(turnstile._layers, {"win32": self.w}), mock.patch.object(turnstile, "SYSTEM", "windows"),
                      mock.patch.object(turnstile, "LAYER", "windows")):
            patch.start()
            self.addCleanup(patch.stop)

    def step(self, command, spec=None, active=None):
        """Run the internal step with the fake kernel32 and a real payload process; returns its exit, its result and
        the order of calls and the payload's start."""
        started, popen = [], subprocess.Popen

        def tracked(*args, **kwargs):
            self.k.calls.append(("<payload starts>", ()))
            self.assertIsNone(kwargs.get("startupinfo"))
            p = popen(*args, **kwargs)
            started.append(p)
            return p

        self.k.active = (lambda: active(started)) if active else (lambda: 1 + bool(started and started[0].poll() is None))
        self.k.on_terminate = lambda code: [p.kill() for p in started]
        spec = {"name": "turnstile-cap-1", "result": str(self.tmp / "result.json"), "token": "t1", "keep": [], "cpu": True,
                "ram_bytes": 256 << 20, **(spec or {})}
        with mock.patch.object(turnstile.subprocess, "Popen", side_effect=tracked):
            code = turnstile.windows_step(spec, command)
        for p in started:
            if p.poll() is None:
                p.kill()
            p.wait()
        result = json.loads((self.tmp / "result.json").read_text()) if (self.tmp / "result.json").exists() else None
        return code, result, started

    def test_the_lock_is_a_file_opened_with_no_sharing(self):
        path = self.tmp / "gpu.lock"
        first, second = turnstile.Lock(path), turnstile.Lock(path)
        self.assertIsNone(first.file)
        self.assertTrue(first.take())
        self.assertFalse(second.take())  # a second open fails while a handle lives
        self.assertEqual([c[1][2] for c in self.k.calls if c[0] == "CreateFileW"], [0, 0])  # share mode 0, each time
        self.assertEqual(first.keep(), first.handle)  # what the job inherits
        threading.Timer(0.3, first.release).start()
        since = time.monotonic()
        self.assertTrue(second.take(wait=True))
        self.assertGreaterEqual(time.monotonic() - since, 0.25)
        second.close()
        with turnstile.Lock(path) as third:
            self.assertTrue(third.take())

    def test_a_lock_open_that_fails_otherwise_is_an_error(self):
        self.k.fail.add("CreateFileW")
        self.k.fail_error = turnstile.ERROR_ACCESS_DENIED
        with self.assertRaises(OSError):
            turnstile.Lock(self.tmp / "gpu.lock").take()

    def test_liveness_and_start_time_without_os_kill(self):
        self.k.processes = {10: {"alive": True, "created": 133_000_000_000_000_001}, 11: {"alive": False, "created": 5}}
        self.k.denied = {12}
        with mock.patch.object(turnstile.os, "kill", side_effect=AssertionError("os.kill sends CTRL_C_EVENT on Windows")):
            self.assertTrue(turnstile.alive(10))
            self.assertFalse(turnstile.alive(11))  # exited, though its process object still exists
            self.assertTrue(turnstile.alive(12))   # exists, not ours to open
            self.assertFalse(turnstile.alive(13))  # no such process
            self.assertEqual(turnstile.proc_start(10), "133000000000000001")
            self.assertIsNone(turnstile.proc_start(13))
            self.assertTrue(turnstile.running(10, "133000000000000001"))
            self.assertFalse(turnstile.running(10, "1"))  # the pid now names another process
        opened = [c[1][0] for c in self.k.calls if c[0] == "OpenProcess"]
        self.assertTrue(all(a & turnstile.PROCESS_QUERY_LIMITED_INFORMATION for a in opened))
        self.assertEqual(self.k.names().count("OpenProcess"), self.k.names().count("CloseHandle") + 3)  # 3 opens failed

    def test_available_memory(self):
        self.assertEqual(turnstile.available_gib(), 8.0)
        self.assertEqual(self.k.calls[-1], ("GlobalMemoryStatusEx", (64,)))

    def test_the_step_sets_every_cap_and_joins_the_job_before_the_job_starts(self):
        code, result, started = self.step([sys.executable, "-c", "pass"])
        self.assertEqual(code, 0)
        self.assertEqual(result, {"token": "t1", "exit": 0, "memory_cap_reached": False, "peak_bytes": 77 << 20})
        order = [n for n in self.k.names() if n in ("CreateJobObjectW", "SetInformationJobObject", "CreateIoCompletionPort",
                                                   "AssignProcessToJobObject", "<payload starts>")]
        self.assertEqual(order, ["CreateJobObjectW", "SetInformationJobObject", "SetInformationJobObject",
                                 "CreateIoCompletionPort", "SetInformationJobObject", "AssignProcessToJobObject",
                                 "<payload starts>"])
        self.assertEqual(self.k.calls[self.k.names().index("CreateJobObjectW")][1], ("Local\\turnstile-cap-1",))
        job = self.k.jobs["Local\\turnstile-cap-1"]
        limit = job["set"][turnstile.JOB_EXTENDED_LIMIT]
        self.assertEqual(limit.BasicLimitInformation.LimitFlags, turnstile.JOB_OBJECT_LIMIT_JOB_MEMORY)  # no kill on close, no breakaway
        self.assertEqual(limit.JobMemoryLimit, 256 << 20)
        cpu = job["set"][turnstile.JOB_CPU_RATE_CONTROL]
        self.assertEqual((cpu.ControlFlags, cpu.CpuRate), (turnstile.JOB_OBJECT_CPU_RATE_CONTROL_ENABLE
                                                           | turnstile.JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP, 5000))
        port = job["set"][turnstile.JOB_ASSOCIATE_COMPLETION_PORT]
        self.assertTrue(port.CompletionPort)
        self.assertEqual(job["assigned"], 1)
        self.assertEqual(self.k.calls[self.k.names().index("AssignProcessToJobObject")][1], ("this process",))

    def test_without_memory_groups_the_job_object_has_no_caps(self):
        code, _result, _started = self.step([sys.executable, "-c", "pass"], {"cpu": False, "ram_bytes": None})
        self.assertEqual(code, 0)
        self.assertEqual(set(self.k.jobs["Local\\turnstile-cap-1"]["set"]), {turnstile.JOB_ASSOCIATE_COMPLETION_PORT})

    def test_a_cap_that_cannot_be_set_refuses_the_job_before_it_starts(self):
        for call, nth in (("CreateJobObjectW", 1), ("SetInformationJobObject", 1), ("SetInformationJobObject", 2),
                          ("CreateIoCompletionPort", 1), ("SetInformationJobObject", 3), ("AssignProcessToJobObject", 1)):
            with self.subTest(call=call, nth=nth):
                self.setUp()
                seen = {"n": 0}
                original = getattr(self.k, call)

                def failing(*args, _call=call, _nth=nth, _original=original):
                    seen["n"] += 1
                    if seen["n"] == _nth:
                        self.k.calls.append((_call, ("failed",)))
                        self.k.err = 50  # ERROR_NOT_SUPPORTED, as SetInformationJobObject gives under DFSS
                        return None if _call in ("CreateJobObjectW", "CreateIoCompletionPort") else 0
                    return _original(*args)

                setattr(self.k, call, failing)
                code, result, started = self.step([sys.executable, "-c", "pass"])
                self.assertEqual(code, 2)
                self.assertIn("cannot be set", result["refused"])
                self.assertEqual(started, [])
                self.assertNotIn("<payload starts>", self.k.names())

    def test_windows_memory_report_ends_the_whole_job_with_137(self):
        self.k.messages = [turnstile.JOB_OBJECT_MSG_JOB_MEMORY_LIMIT]
        code, result, started = self.step([sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual(code, 137)
        self.assertEqual(result["memory_cap_reached"], True)
        self.assertEqual(result["exit"], 137)
        self.assertIn(("TerminateJobObject", (137,)), self.k.calls)
        self.assertNotEqual(started[0].returncode, 0)  # the payload was ended with the job

    def test_a_memory_report_that_comes_as_the_last_process_ends_still_counts(self):
        def active(started):
            if started and started[0].poll() is not None:  # the payload has ended, and the report is only now queued
                self.k.messages = [turnstile.JOB_OBJECT_MSG_JOB_MEMORY_LIMIT]
                return 1
            return 2

        code, result, _started = self.step([sys.executable, "-c", "raise SystemExit(1)"], active=active)
        self.assertEqual(code, 137)
        self.assertTrue(result["memory_cap_reached"])

    def test_an_existing_job_of_the_same_name_is_refused(self):
        self.k.jobs["Local\\turnstile-cap-1"] = {"set": {}, "assigned": 0}
        code, result, started = self.step([sys.executable, "-c", "pass"])
        self.assertEqual((code, started), (2, []))
        self.assertIn("exists already", result["refused"])

    def test_polite_stop_then_kill(self):
        child = mock.Mock(pid=4242)
        turnstile.stop_job(child, {}, turnstile.STOP, {"job": 9})
        self.assertEqual(self.k.calls[-1], ("GenerateConsoleCtrlEvent", (turnstile.CTRL_BREAK_EVENT, 4242)))
        turnstile.stop_job(child, {}, turnstile.KILL, {"job": 9})
        self.assertEqual(self.k.calls[-1], ("TerminateJobObject", (137,)))
        child.kill.assert_not_called()
        with mock.patch.object(turnstile, "log"), contextlib.redirect_stderr(io.StringIO()) as err:
            turnstile.stop_job(child, {}, turnstile.KILL, {})  # the job object out of reach: the step alone
        child.kill.assert_called_once()
        self.assertIn("only the internal step was ended", err.getvalue())

    def test_a_job_object_keeps_its_grant_while_it_counts_processes_or_cannot_be_read(self):
        record = {"pid": 999999999, "job": "Local\\turnstile-gpu-1"}
        self.assertFalse(turnstile.job_alive(record))  # no such job object: ended
        self.k.jobs["Local\\turnstile-gpu-1"] = {"set": {}, "assigned": 1}
        self.k.active = lambda: 3
        self.assertTrue(turnstile.job_alive(record))
        self.k.active = lambda: 0
        self.assertFalse(turnstile.job_alive(record))
        self.k.fail.add("QueryInformationJobObject")
        self.assertTrue(turnstile.job_alive(record))  # unreadable: the grant stays taken
        self.k.fail = {"OpenJobObjectW"}
        self.k.fail_error = turnstile.ERROR_ACCESS_DENIED
        self.assertTrue(turnstile.job_alive(record))

    def test_the_wait_ends_only_when_the_job_counts_no_process(self):
        counts = iter([2, 1, None, 0])

        def active(job):
            value = next(counts)
            if value is None:
                raise OSError("synthetic: unreadable")
            return value

        with mock.patch.object(self.w, "active", side_effect=active) as read, mock.patch.object(turnstile.time, "sleep"), \
                mock.patch.object(turnstile, "log"), contextlib.redirect_stderr(io.StringIO()):
            turnstile.wait_for_job({"job": "Local\\j", "id": "j", "owner": "t"}, {"job": 9})
        self.assertEqual(read.call_count, 4)
        self.assertEqual(self.k.calls[-1], ("CloseHandle", (9,)))

    def test_scheduled_task_states(self):
        windows = [{"name": "w", "start": "05:55", "end": "06:45", "units": ["Sweep", "Bob's task"]}]
        unreadable = "the state of the reserved runs cannot be read"
        for stdout, code, expected in (("Ready\nDisabled\n", 0, None), ("Running\nReady\n", 0, "reserved run Sweep is running"),
                                       ("Ready\nQueued\n", 0, "reserved run Bob's task is running"),
                                       ("Ready\nunreadable\n", 0, unreadable), ("Ready\n", 0, unreadable),
                                       ("Unknown\nReady\n", 0, unreadable), ("Ready\nReady\n", 1, unreadable)):
            with self.subTest(stdout=stdout, code=code):
                done = subprocess.CompletedProcess(["powershell"], code, stdout, "")
                with mock.patch.object(turnstile.subprocess, "run", return_value=done) as run:
                    self.assertEqual(turnstile.reserved_running(windows), expected)
                script = run.call_args[0][0][-1]
                self.assertIn("'Bob''s task'", script)  # a quote in a name is doubled, not closed

    def test_a_rename_refused_for_a_moment_is_tried_again_on_windows_only(self):
        path = self.tmp / "record.json"
        real = os.replace
        answers = [PermissionError("synthetic: open elsewhere")] * 2

        def flaky(src, dst):
            if answers:
                raise answers.pop()
            return real(src, dst)

        with mock.patch.object(turnstile.os, "replace", side_effect=flaky), mock.patch.object(turnstile.time, "sleep"):
            turnstile.write_json(path, {"pid": 1})
        self.assertEqual(json.loads(path.read_text()), {"pid": 1})
        with mock.patch.object(turnstile, "SYSTEM", "linux"), \
                mock.patch.object(turnstile.os, "replace", side_effect=PermissionError("synthetic")) as rename:
            with self.assertRaises(PermissionError):
                turnstile.write_json(path, {"pid": 2})
            self.assertEqual(rename.call_count, 1)


class FakeLibSystem:
    """libSystem as the macOS readers see it: processes with a session, processor time in Mach absolute time and a
    physical footprint, start times; the timebase of Apple silicon (125/3); hw.memsize and kern.memorystatus_level."""

    def __init__(self):
        self.processes = {101: {"sid": 101, "ticks": 3_000_000_000, "footprint": 300 << 20, "start": (1_700_000_000, 42),
                                "child_ticks": 1_500_000_000, "ppid": 1},
                          102: {"sid": 101, "ticks": 600_000_000, "footprint": 100 << 20, "start": (1_700_000_001, 7),
                                "ppid": 101},
                          200: {"sid": 200, "ticks": 0, "footprint": 1 << 20, "start": (1_600_000_000, 0), "ppid": 1}}
        self.sysctls = {b"hw.memsize": 16 << 30, b"kern.memorystatus_level": 25}

    def proc_listallpids(self, buffer, size):
        pids = sorted(self.processes)
        if buffer is None:
            return len(pids)
        for i, pid in enumerate(pids):
            buffer[i] = pid
        return len(pids)

    def proc_pid_rusage(self, pid, flavor, info):
        if flavor != turnstile.RUSAGE_INFO_V1 or pid not in self.processes or not isinstance(info._obj, turnstile.RusageInfoV1):
            return -1
        p = self.processes[pid]
        info._obj.ri_user_time, info._obj.ri_system_time = p["ticks"] // 3 * 2, p["ticks"] // 3
        child = p.get("child_ticks", 0)
        info._obj.ri_child_user_time, info._obj.ri_child_system_time = child - child // 4, child // 4
        info._obj.ri_phys_footprint = p["footprint"]
        return 0

    def proc_pidinfo(self, pid, flavor, arg, info, size):
        if flavor != turnstile.PROC_PIDTBSDINFO or pid not in self.processes or size != ctypes.sizeof(turnstile.ProcBsdInfo):
            return 0
        info._obj.pbi_start_tvsec, info._obj.pbi_start_tvusec = self.processes[pid]["start"]
        info._obj.pbi_ppid = self.processes[pid]["ppid"]
        return size

    def mach_timebase_info(self, base):
        base._obj.numer, base._obj.denom = 125, 3
        return 0

    def sysctlbyname(self, name, value, size, new, new_size):
        if name not in self.sysctls:
            return -1
        value._obj.value = self.sysctls[name]
        size._obj.value = ctypes.sizeof(value._obj)
        return 0


class MacReaders(unittest.TestCase):
    def setUp(self):
        self.lib = FakeLibSystem()
        self.reader = turnstile.MacReader(self.lib)
        sids = {pid: p["sid"] for pid, p in self.lib.processes.items()}
        patch = mock.patch.object(turnstile.os, "getsid", create=True,  # create: Windows's os has no getsid
                                  side_effect=lambda pid: sids[pid] if pid in sids else (_ for _ in ()).throw(ProcessLookupError()))
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_processes_of_a_session(self):
        self.assertEqual(self.reader.members(101), [101, 102])
        self.lib.processes[103] = {"sid": 999, "ticks": 0, "footprint": 0, "start": (0, 0)}  # its getsid fails
        self.assertEqual(self.reader.members(101), [101, 102])

    def test_processor_time_is_converted_from_mach_absolute_time(self):
        own, children, footprint, parent = self.reader.usage(102)
        self.assertAlmostEqual(own, 600_000_000 * 125 / 3 / 1e9)  # 25 s, not 0.6 s
        self.assertEqual((children, footprint, parent), (0.0, 100 << 20, 101))
        self.assertIsNone(self.reader.usage(404))

    def test_processor_time_includes_the_children_the_process_has_waited_for(self):
        own, children, footprint, parent = self.reader.usage(101)  # rusage_info_v1's child times (N3), apart (F05)
        self.assertAlmostEqual(own, 3_000_000_000 * 125 / 3 / 1e9)  # 125 s
        self.assertAlmostEqual(children, 1_500_000_000 * 125 / 3 / 1e9)  # 62.5 s
        self.assertEqual((footprint, parent), (300 << 20, 1))

    def test_start_times(self):
        self.assertEqual(self.reader.start(101), "1700000000.000042")
        self.assertIsNone(self.reader.start(404))

    def test_memory_available_is_the_free_percentage_of_physical_memory(self):
        self.assertEqual(self.reader.available_gib(), 4.0)
        del self.lib.sysctls[b"kern.memorystatus_level"]
        self.assertIsNone(self.reader.available_gib())

    def test_the_layer_uses_these_readers(self):
        with mock.patch.dict(turnstile._layers, {"reader": self.reader}), mock.patch.object(turnstile, "SYSTEM", "macos"):
            self.assertTrue(turnstile.session_alive(101))
            self.assertFalse(turnstile.session_alive(555))
            self.assertEqual(turnstile.proc_start(102), "1700000001.000007")
            self.assertEqual(turnstile.available_gib(), 4.0)
            with mock.patch.object(self.reader, "members", side_effect=OSError("synthetic")):
                self.assertTrue(turnstile.session_alive(101))  # unreadable: the grant stays taken

    def test_option_a_holds_the_average_at_the_limit(self):
        duty, cpu, at, stopped = turnstile.Duty(0.5), {1: 0.0}, 0.0, 0.0
        for _ in range(400):  # 40 s of one busy thread, sampled every 0.1 s
            ahead = duty.ahead({p: (t, 0.0) for p, t in cpu.items()}, at)
            at += 0.1
            if ahead:
                stopped += 0.1
            else:
                cpu[1] += 0.1
        self.assertAlmostEqual(cpu[1] / at, 0.5, delta=0.03)
        self.assertGreater(stopped, 15)
        idle = turnstile.Duty(1.0)
        idle.ahead({}, 0.0)
        idle.ahead({}, 100.0)  # a long idle spell banks only BURST_SECONDS of credit
        self.assertAlmostEqual(idle.debt, -turnstile.BURST_SECONDS)

    def test_reserved_runs_through_launchctl(self):
        windows = [{"name": "w", "start": "05:55", "end": "06:45", "units": ["org.example.sweep"]}]
        running = subprocess.CompletedProcess(["launchctl"], 0, '{\n\t"Label" = "org.example.sweep";\n\t"PID" = 4021;\n};\n', "")
        ended = subprocess.CompletedProcess(["launchctl"], 0, '{\n\t"Label" = "org.example.sweep";\n\t"LastExitStatus" = 0;\n};\n', "")
        unknown = subprocess.CompletedProcess(["launchctl"], 113, "", "Could not find service")
        with mock.patch.object(turnstile, "SYSTEM", "macos"):
            for answer, expected in ((running, "reserved run org.example.sweep is running"), (ended, None),
                                     (unknown, "the state of the reserved runs cannot be read")):
                with self.subTest(code=answer.returncode), mock.patch.object(turnstile.subprocess, "run", return_value=answer) as run:
                    self.assertEqual(turnstile.reserved_running(windows), expected)
                    self.assertEqual(run.call_args[0][0][1:], ["list", "org.example.sweep"])


@unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts")
class SessionLayer(unittest.TestCase):
    """The macOS layer for real: on macOS with libproc, on Linux with /proc readers (TURNSTILE_LAYER=session)."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.cfg = self.tmp / "turnstile.json"
        self.cfg.write_text(json.dumps({"normal_slots": 1, "short_slots": 1, "poll_seconds": 0.1, "memory_margin_mib": 0,
                                        "job_ram_gib": 1, "worker_ram_gib": 1, "ram_reserve_gib": 0, "stop_grace_seconds": 1,
                                        "windows": []}))
        self.env = {**os.environ, "TURNSTILE_STATE": str(self.tmp / "state"), "TURNSTILE_CONFIG": str(self.cfg),
                    "TURNSTILE_LAYER": "session", "TURNSTILE_REGISTRY": str(self.tmp / "registry.json")}

    def tool(self, *args, timeout=120):
        return subprocess.run([sys.executable, str(TOOL), *args], env=self.env, capture_output=True, text=True, timeout=timeout)

    def step(self, spec, command):
        """The internal step started as Turnstile starts it: in a session of its own."""
        spec = {"name": "t", "result": str(self.tmp / "result.json"), "token": "test", "keep": [], "cpu": False, **spec}
        p = subprocess.Popen([sys.executable, str(TOOL), "_job", "--spec", json.dumps(spec), "--", *command], env=self.env,
                             start_new_session=True)
        self.addCleanup(lambda: (p.poll() is None and turnstile.signal_session(p.pid, signal.SIGKILL), p.wait()))
        return p

    def test_a_job_past_its_memory_cap_is_stopped_with_137(self):
        grow = "import time\nheld = []\nfor _ in range(40):\n    held.append(bytearray(16 << 20))\n    time.sleep(0.02)\ntime.sleep(30)\n"
        since = time.monotonic()
        r = self.tool("cap", "--ram", "0.25", "--max", "1", "--owner", "mem", "--", sys.executable, "-c", grow)
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertLess(time.monotonic() - since, 20)
        self.assertIn("reached its memory cap", r.stderr)
        events = [json.loads(line) for line in (self.tmp / "state" / "log.jsonl").read_text().splitlines()]
        self.assertTrue(any(e["event"] == "memory_cap_reached" for e in events))

    def test_option_a_holds_busy_processes_near_their_limit(self):
        spin = "import time\nend = time.time() + 3\nwhile time.time() < end:\n    pass\nprint(time.process_time())\n"
        burn = (f"import subprocess, sys\nps = [subprocess.Popen([sys.executable, '-c', {spin!r}], stdout=subprocess.PIPE, text=True)"
                f" for _ in range(2)]\nopen({str(self.tmp / 'used')!r}, 'w').write(str(sum(float(p.communicate()[0]) for p in ps)))\n")
        p = self.step({"cores": 0.5}, [sys.executable, "-c", burn])
        self.assertEqual(p.wait(timeout=60), 0)
        used = float((self.tmp / "used").read_text())
        self.assertLess(used, 0.5 * 3 * 1.35 + 0.4)  # uncapped, two busy processes would use about 6 s
        self.assertGreater(used, 0.5)

    def test_the_grant_is_kept_until_every_process_of_the_job_has_ended(self):
        marker = self.tmp / "straggler"
        r = self.tool("cap", "--max", "1", "--owner", "s", "--", "sh", "-c",
                      f"(sleep 1.5; echo done > '{marker}') </dev/null >/dev/null 2>&1 & echo started")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(marker.exists())  # cap returned only after the straggler had ended

    def test_a_slot_stays_with_a_job_whose_launcher_was_killed(self):
        first_done, second_done = self.tmp / "first", self.tmp / "second"
        first = subprocess.Popen([sys.executable, str(TOOL), "worker", "--kind", "normal", "--max", "1", "--owner", "a", "--",
                                  "sh", "-c", f"sleep 3; echo done > '{first_done}'"], env=self.env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        until = time.monotonic() + 30
        while not (self.tmp / "state" / "slots" / "normal-0.json").exists() and time.monotonic() < until:
            time.sleep(0.05)
        time.sleep(0.5)
        first.kill()
        first.wait()
        r = self.tool("worker", "--kind", "normal", "--max", "1", "--owner", "b", "--", "sh", "-c", f"echo done > '{second_done}'")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(first_done.exists())
        self.assertGreaterEqual(second_done.stat().st_mtime, first_done.stat().st_mtime)

    def test_a_short_run_that_ignores_the_polite_stop_is_ended_after_the_grace(self):
        cfg = json.loads(self.cfg.read_text())
        self.cfg.write_text(json.dumps({**cfg, "normal_slots": 0}))
        stubborn = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(30)\n"
        since = time.monotonic()
        r = self.tool("worker", "--kind", "short", "--max", "0.01", "--owner", "x", "--", sys.executable, "-c", stubborn)
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertLess(time.monotonic() - since, 20)

    def test_an_unreadable_thread_count_refuses_the_job(self):
        with mock.patch.object(turnstile, "LAYER", "session"), mock.patch.object(turnstile, "machine_threads", return_value=None):
            self.assertIn("thread count cannot be read", turnstile.groups_problem({"memory_groups": True}))
            self.assertIsNone(turnstile.groups_problem({"memory_groups": False}))  # no caps, so no limit to set

    def test_the_polite_stop_reaches_a_stopped_process(self):
        marker = self.tmp / "stopped-politely"
        polite = (f"import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *_: (open({str(marker)!r}, 'w').close(), "
                  "sys.exit(0)))\ntime.sleep(30)\n")
        p = subprocess.Popen([sys.executable, "-c", polite], start_new_session=True)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        time.sleep(0.5)
        os.kill(p.pid, signal.SIGSTOP)  # as option A leaves it between samples
        turnstile.signal_session(p.pid, signal.SIGTERM)
        self.assertEqual(p.wait(timeout=10), 0)
        self.assertTrue(marker.exists())

    def test_the_step_passes_the_lock_on_to_the_job(self):
        import fcntl
        lock_path, started, done = self.tmp / "gpu.lock", self.tmp / "job.started", self.tmp / "job.done"
        lock = open(lock_path, "a")
        fcntl.flock(lock, fcntl.LOCK_EX)
        spec = {"name": "t", "result": str(self.tmp / "result.json"), "token": "test", "keep": [lock.fileno()], "cpu": False}
        job = (f"import pathlib, time\npathlib.Path({str(started)!r}).touch()\ntime.sleep(2)\n"
               f"pathlib.Path({str(done)!r}).touch()\n")
        p = subprocess.Popen([sys.executable, str(TOOL), "_job", "--spec", json.dumps(spec), "--", sys.executable, "-c", job],
                             env=self.env, start_new_session=True, pass_fds=(lock.fileno(),))
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        lock.close()  # now only the step and its job hold the lock
        until = time.monotonic() + 15
        while not started.exists() and time.monotonic() < until:
            time.sleep(0.05)
        os.kill(p.pid, signal.SIGKILL)  # the step dies: the job holds the lock alone
        p.wait()
        with open(lock_path, "a") as probe:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        until = time.monotonic() + 15
        while not done.exists() and time.monotonic() < until:
            time.sleep(0.05)
        time.sleep(0.3)
        with open(lock_path, "a") as probe:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)  # free once the job has ended

    def test_nothing_the_step_stopped_is_left_stopped(self):
        busy = "import time\nend = time.time() + 2.5\nwhile time.time() < end:\n    pass\n"
        p = self.step({"cores": 0.05}, [sys.executable, "-c", busy])
        time.sleep(1.0)  # the step has stopped the busy process by now
        os.kill(p.pid, signal.SIGKILL)  # the step dies with its job stopped
        p.wait()
        since = time.monotonic()
        with mock.patch.object(turnstile, "LAYER", "session"), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(turnstile, "log"):
            turnstile.wait_for_job({"session": p.pid, "id": "t", "owner": "t"}, {})  # continues it, then waits for it
        self.assertLess(time.monotonic() - since, 15)
        self.assertFalse(turnstile.session_alive(p.pid))


@unittest.skipUnless(WINDOWS, "Windows itself")
class WindowsNative(unittest.TestCase):
    def test_the_lock_is_exclusive(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = turnstile.Lock(pathlib.Path(folder) / "l"), turnstile.Lock(pathlib.Path(folder) / "l")
            self.assertTrue(first.take())
            self.assertFalse(second.take())
            first.close()
            self.assertTrue(second.take())
            second.close()

    def test_liveness_start_time_and_memory(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.assertTrue(turnstile.alive(os.getpid()))
        self.assertEqual(turnstile.proc_start(os.getpid()), turnstile.proc_start(os.getpid()))
        self.assertTrue(turnstile.running(os.getpid(), turnstile.proc_start(os.getpid())))
        self.assertGreater(turnstile.available_gib(), 0)
        self.assertIsNone(turnstile.groups_problem({"memory_groups": True}))

    def test_a_cmd_file_is_refused_by_its_bare_name_and_runs_through_cmd(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = pathlib.Path(folder)
            (tmp / "greet.cmd").write_text("@echo off\necho hello %1\n")
            (tmp / "turnstile.json").write_text(json.dumps({"ram_reserve_gib": 0, "job_ram_gib": 1, "poll_seconds": 0.1}))
            env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "TURNSTILE_STATE": str(tmp / "state"),
                   "TURNSTILE_CONFIG": str(tmp / "turnstile.json")}
            for words, code, said in ((["greet", "you"], 2, "-- cmd /c greet"), (["cmd", "/c", "greet", "you"], 0, "hello you")):
                with self.subTest(words=words):
                    r = subprocess.run([sys.executable, str(TOOL), "cap", "--max", "1", "--owner", "x", "--", *words], env=env,
                                       capture_output=True, text=True, timeout=120)
                    self.assertEqual(r.returncode, code, r.stderr)
                    self.assertIn(said, r.stdout + r.stderr)

    def test_a_break_sent_to_turnstile_ends_a_running_job(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp, started = pathlib.Path(folder), pathlib.Path(folder) / "started"
            (tmp / "turnstile.json").write_text(json.dumps({"ram_reserve_gib": 0, "job_ram_gib": 1, "poll_seconds": 0.1}))
            env = {**os.environ, "TURNSTILE_STATE": str(tmp / "state"), "TURNSTILE_CONFIG": str(tmp / "turnstile.json")}
            job = f"import pathlib, time\npathlib.Path({str(started)!r}).touch()\ntime.sleep(90)\n"
            p = subprocess.Popen([sys.executable, str(TOOL), "cap", "--max", "2", "--owner", "x", "--", sys.executable, "-c", job],
                                 env=env, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            try:
                end = time.monotonic() + 60
                while not started.exists() and time.monotonic() < end:
                    time.sleep(0.1)
                self.assertTrue(started.exists())
                p.send_signal(signal.CTRL_BREAK_EVENT)
                self.assertNotEqual(p.wait(timeout=30), 0)  # long before the job's own 90 s
            finally:
                p.kill()
                p.wait()

    def test_a_job_that_holds_on_at_its_memory_cap_is_ended(self):
        """It survives the memory Windows refuses it and keeps all it has, so the internal step gets hardly any either."""
        job = ("import time\nheld, size = [], 1 << 20\nwhile size > 512:\n    try:\n        held.append(bytearray(size))\n"
               "    except MemoryError:\n        size //= 2\ntime.sleep(60)\n")
        with tempfile.TemporaryDirectory() as folder:
            tmp = pathlib.Path(folder)
            (tmp / "turnstile.json").write_text(json.dumps({"ram_reserve_gib": 0, "job_ram_gib": 1, "poll_seconds": 0.1}))
            env = {**os.environ, "TURNSTILE_STATE": str(tmp / "state"), "TURNSTILE_CONFIG": str(tmp / "turnstile.json")}
            r = subprocess.run([sys.executable, str(TOOL), "cap", "--ram", "0.25", "--max", "2", "--owner", "x", "--",
                                sys.executable, "-c", job], env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 137, r.stderr)
            self.assertRegex(r.stderr, "reached its memory cap|memory cap is not known")

    def test_a_job_whose_step_dies_is_ended_by_turnstile(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp, started = pathlib.Path(folder), pathlib.Path(folder) / "started"
            (tmp / "turnstile.json").write_text(json.dumps({"ram_reserve_gib": 0, "job_ram_gib": 1, "poll_seconds": 0.1}))
            env = {**os.environ, "TURNSTILE_STATE": str(tmp / "state"), "TURNSTILE_CONFIG": str(tmp / "turnstile.json")}
            job = f"import os, pathlib, time\npathlib.Path({str(started)!r}).write_text(str(os.getpid()))\ntime.sleep(90)\n"
            p = subprocess.Popen([sys.executable, str(TOOL), "cap", "--max", "2", "--owner", "x", "--", sys.executable, "-c", job],
                                 env=env, stderr=subprocess.PIPE, text=True)
            try:
                payload = step = None
                end = time.monotonic() + 60
                while not (payload and step) and time.monotonic() < end:
                    time.sleep(0.1)
                    with contextlib.suppress(OSError, ValueError, KeyError, StopIteration):
                        step = json.loads(next((tmp / "state" / "capped").glob("*.json")).read_text())["child_pid"]
                        payload = int(started.read_text())
                self.assertTrue(payload and step)
                os.kill(step, signal.SIGTERM)  # on Windows this ends the process at once
                _out, err = p.communicate(timeout=30)  # long before the job's own 90 s
                self.assertEqual(p.returncode, 137, err)
                self.assertIn("so Turnstile ended the job", err)
                self.assertFalse(turnstile.alive(payload))
            finally:
                p.kill()
                p.communicate()

    @unittest.skipIf("PYTHON_CPU_COUNT" in os.environ or "cpu_count" in sys._xoptions, "Python's own count is set")
    def test_the_thread_count_is_windows_own(self):
        self.assertEqual(turnstile.machine_threads(), os.cpu_count())  # both GetActiveProcessorCount for every group (F09)


@unittest.skipUnless(MACOS, "macOS itself")
class MacNative(unittest.TestCase):
    def test_the_readers(self):
        me = os.getpid()
        rd = turnstile.reader()
        self.assertIn(me, rd.members(os.getsid(0)))
        own, children, footprint, parent = rd.usage(me)  # MacReader.usage gives the parent pid fourth
        self.assertGreater(own, 0)
        self.assertLess(own + children, 3600)
        self.assertGreater(footprint, 1 << 20)
        self.assertEqual(parent, os.getppid())
        self.assertEqual(rd.start(me), rd.start(me))
        self.assertTrue(turnstile.running(me, turnstile.proc_start(me)))
        self.assertGreater(turnstile.available_gib(), 0)
        self.assertIsNone(turnstile.groups_problem({"memory_groups": True}))


class FakeSession:
    """A session for session_step to sample: processes that join it at a sample ("from"), give a scripted reading at
    each sample ("usage", a function of the sample's number: processor seconds, footprint and parent, or own seconds,
    children's seconds, footprint and parent; None for one that cannot be read) and leave it at a sample
    ("until") or when killed; "gone_at" is a sample at which a process is still listed but has just ended, so its
    reading fails and os.kill(pid, 0) finds no process. The step itself is pid 999, its payload pid 10. The clock moves
    TICK at every sleep; a step still going after `limit` samples is stopped with an error, so a test of a step that
    would never end fails instead of hanging."""

    def __init__(self, procs, members_fail=None, limit=200):
        self.procs, self.members_fail, self.limit = procs, members_fail or (lambda n: False), limit
        self.n, self.killed, self.signals, self.written, self.near = 0, set(), [], [], []

    def live(self, pid):
        p = self.procs.get(pid)
        return (p is not None and pid not in self.killed and p.get("from", 0) <= self.n
                and (p.get("until") is None or self.n < p["until"]))

    def members(self, session, near=()):
        self.near.append(set(near))  # the processes the step names as possibly the session's (the third read's F01)
        if self.members_fail(self.n):
            raise OSError("synthetic: the session cannot be read")
        return [999] + [pid for pid in sorted(self.procs) if self.live(pid)]

    def usage(self, pid):
        if not self.live(pid) or self.procs[pid].get("gone_at") == self.n:
            return None
        reading = self.procs[pid]["usage"](self.n)
        return None if reading is None else reading if len(reading) == 4 else (reading[0], 0.0, *reading[1:])

    def kill(self, pid, signum):
        self.signals.append((self.n, pid, signum))
        if not self.live(pid) or self.procs[pid].get("gone_at") == self.n:
            raise ProcessLookupError(pid)
        if signum == turnstile.KILL:
            self.killed.add(pid)

    def sleep(self, _seconds):
        self.n += 1
        if self.n > self.limit:
            raise RuntimeError(f"the step was still going after {self.limit} samples")

    def monotonic(self):
        return self.n * turnstile.TICK

    def getsid(self, pid):
        if pid in (0, 999) or self.live(pid):
            return 999
        raise ProcessLookupError(pid)

    def run(self, spec):
        """session_step with this session; returns its exit status and the result it wrote."""
        payload = mock.Mock(pid=10)
        payload.poll.side_effect = lambda: None if self.live(10) else (-9 if 10 in self.killed else 0)
        spec = {"name": "t", "result": "unused", "token": "t", "keep": [], "cpu": False, **spec}
        with mock.patch.object(turnstile, "reader", return_value=self), \
                mock.patch.object(turnstile.os, "getpid", return_value=999), \
                mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid), \
                mock.patch.object(turnstile.subprocess, "Popen", return_value=payload), \
                mock.patch.object(turnstile.time, "sleep", side_effect=self.sleep), \
                mock.patch.object(turnstile.time, "monotonic", side_effect=self.monotonic), \
                mock.patch.object(turnstile.signal, "signal"), mock.patch.object(turnstile, "SYSTEM", "linux"), \
                mock.patch.object(turnstile.os, "kill", side_effect=self.kill), \
                mock.patch.object(turnstile, "write_json", side_effect=lambda p, r: self.written.append(r)):
            code = turnstile.session_step(spec, ["payload"])
        return code, (self.written[-1] if self.written else None)

    def killed_at(self, pid):
        return [n for n, p, s in self.signals if p == pid and s == turnstile.KILL]


def steady(cpu=0.0, footprint=1 << 20, parent=999):
    return lambda n: (cpu, footprint, parent)


@unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts (its step sets a SIGHUP handler)")
class SolReadSessionStep(unittest.TestCase):
    """The Sol read's N1, N3 and N4 and its surviving mutant M09, on the session layer's step against a fake session (the
    reader, the clock and the signals are fakes; the step's own code runs), and option A's charging of children."""

    def test_N1_a_process_whose_use_stays_unreadable_stops_the_job(self):
        s = FakeSession({10: {"usage": lambda n: None}})
        code, result = s.run({"ram_bytes": 1 << 30, "cpu": True, "cores": 0.5})
        self.assertEqual(code, 137)
        self.assertTrue(result["stopped_unreadable"])
        self.assertFalse(result["memory_cap_reached"])
        self.assertTrue(s.killed_at(10))
        self.assertLessEqual(s.killed_at(10)[0] * turnstile.TICK, turnstile.UNREAD_SECONDS + turnstile.TICK + 1e-9)

    def test_N1_a_reading_that_fails_for_a_moment_is_reported_and_counts_at_its_last_value(self):
        s = FakeSession({10: {"usage": lambda n: None if n == 2 else (0.0, 1 << 20, 999), "until": 6}})
        code, result = s.run({"ram_bytes": 1 << 30})
        self.assertEqual(code, 0)
        self.assertEqual(s.killed_at(10), [])
        self.assertTrue(result.get("usage_unread"))
        self.assertFalse(result["stopped_unreadable"])
        # the last reading counts towards the memory cap while a process cannot be read
        s = FakeSession({10: {"usage": steady(footprint=50), "until": 6},
                         11: {"usage": lambda n: None if n == 1 else (0.0, 40, 10), "until": 6}})
        code, result = s.run({"ram_bytes": 100})
        self.assertEqual((code, result["memory_cap_reached"]), (0, False))
        s = FakeSession({10: {"usage": lambda n: (0.0, 50 if n == 0 else 70, 999), "until": 6},
                         11: {"usage": lambda n: (0.0, 40, 10) if n == 0 else None, "until": 6}})
        code, result = s.run({"ram_bytes": 100})
        self.assertEqual((code, result["memory_cap_reached"]), (137, True))  # 70 read now and 40 last read: past 100

    def test_N1_a_process_that_ended_between_two_readings_is_not_unreadable(self):
        s = FakeSession({10: {"usage": steady(), "until": 8}, 11: {"usage": steady(), "gone_at": 2, "until": 3}})
        code, result = s.run({"ram_bytes": 1 << 30})
        self.assertEqual(code, 0)
        self.assertFalse(result.get("usage_unread"))

    def test_N4_a_process_started_after_the_cap_was_reached_is_killed_too(self):
        s = FakeSession({10: {"usage": steady(footprint=150)}, 11: {"usage": steady(footprint=1, parent=10), "from": 1}})
        code, result = s.run({"ram_bytes": 100})
        self.assertEqual(code, 137)
        self.assertTrue(result["memory_cap_reached"])
        self.assertEqual(s.killed_at(10)[0], 0)
        self.assertTrue(s.killed_at(11))  # it joined after the first kill

    def test_N4_a_session_whose_membership_cannot_be_read_is_never_taken_for_an_empty_one(self):
        # the job's own process ends as the reading of the session fails, and a process it started just then lives on,
        # unknown to the step: what the step knows of the session is empty, but the session is not
        s = FakeSession({10: {"usage": steady(), "until": 1}, 11: {"usage": steady(parent=10), "from": 1, "until": 6}},
                        members_fail=lambda n: n in (1, 2))
        code, result = s.run({"ram_bytes": 1 << 30})
        self.assertEqual(code, 0)
        self.assertGreaterEqual(s.n, 6)  # it stayed until the straggler had gone, not until the first failed reading
        self.assertEqual(s.killed_at(11), [])

    def test_N4_membership_unreadable_for_long_stops_the_job_and_keeps_waiting(self):
        s = FakeSession({10: {"usage": steady(), "until": 1}, 11: {"usage": steady(parent=10)}},
                        members_fail=lambda n: 1 <= n <= 10)
        code, result = s.run({"ram_bytes": 1 << 30})
        self.assertEqual(code, 137)
        self.assertTrue(result["stopped_unreadable"])
        self.assertTrue(s.killed_at(11))
        self.assertGreater(s.n, 10)  # it waited until it could read the session again and found it empty

    def test_M09_the_memory_cap_is_the_cap_not_twice_it(self):
        for footprint, capped in ((101, True), (150, True), (199, True), (100, False), (60, False)):
            with self.subTest(footprint=footprint):
                s = FakeSession({10: {"usage": steady(footprint=footprint), "until": 4}})
                code, result = s.run({"ram_bytes": 100})
                self.assertEqual((code, result["memory_cap_reached"]), (137, True) if capped else (0, False))

    def test_N3_option_a_charges_the_time_of_waited_for_children_once(self):
        duty = turnstile.Duty(1.0)
        duty.ahead({1: (0.0, 0.0), 2: (0.0, 0.0)}, 0.0, {1: 999, 2: 1})
        duty.ahead({1: (0.0, 0.0), 2: (0.1, 0.0)}, 0.1, {1: 999, 2: 1})  # the child used 0.1 s
        self.assertAlmostEqual(duty.debt, 0.0)
        duty.ahead({1: (0.0, 0.15)}, 0.2, {1: 999})  # the parent waited for it: its children's time grew by its 0.15 s
        self.assertAlmostEqual(duty.debt, -0.05)  # 0.05 s new, not 0.15 s again
        duty.ahead({1: (0.0, 0.4)}, 0.3, {1: 999}, [1])  # a child that came and went between samples: 0.25 s, through its parent
        self.assertAlmostEqual(duty.debt, 0.1)

    def test_N3_a_process_unreadable_for_a_sample_keeps_its_last_reading(self):
        duty = turnstile.Duty(1.0)
        duty.ahead({1: (0.0, 0.0), 2: (0.0, 0.0)}, 0.0)
        duty.ahead({1: (0.0, 0.0), 2: (0.5, 0.0)}, 0.1)
        duty.ahead({1: (0.0, 0.0)}, 0.2, None, [1, 2])  # 2 still lives but cannot be read
        before = duty.debt
        duty.ahead({1: (0.0, 0.0), 2: (0.6, 0.0)}, 0.3)
        self.assertAlmostEqual(duty.debt - before, 0.1 - 0.1)  # 0.1 s new for 2, less 0.1 s of allowance


@unittest.skipUnless(LINUX, "the /proc readers")
class SolReadProcReader(unittest.TestCase):
    def test_N3_a_process_s_time_includes_the_children_it_has_waited_for(self):
        spin = "import time\nend = time.process_time() + 0.3\nwhile time.process_time() < end:\n    pass\n"
        parent = subprocess.Popen([sys.executable, "-c", f"import subprocess, sys, time\nsubprocess.run([sys.executable, "
                                   f"'-c', {spin!r}])\nprint('waited', flush=True)\ntime.sleep(30)\n"],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (parent.kill(), parent.wait(), parent.stdout.close()))
        self.assertEqual(parent.stdout.readline().strip(), "waited")
        reading = turnstile.ProcReader().usage(parent.pid)
        self.assertGreaterEqual(reading[1], 0.28)  # the child's time, as the parent's children's time (F05)
        self.assertLess(reading[0], 0.28)  # the parent itself only waited
        self.assertGreater(reading[2], 0)
        self.assertEqual(reading[3:], (os.getpid(),))


@unittest.skipUnless(LINUX, "Linux's processor limit and its thread count")
class SolReadThreadCount(unittest.TestCase):
    def test_N7_an_inherited_python_cpu_count_does_not_raise_the_limit(self):
        real = os.sysconf("SC_NPROCESSORS_ONLN")
        code = f"import sys; sys.path.insert(0, {str(TOOL.parent)!r}); import turnstile; print(turnstile.cpu_quota())"
        env = {k: v for k, v in os.environ.items() if k != "PYTHON_CPU_COUNT"}
        for extra, more in (([], {"PYTHON_CPU_COUNT": "1000"}), (["-X", "cpu_count=1000"], {}), ([], {})):
            with self.subTest(extra=extra, more=more):
                r = subprocess.run([sys.executable, "-B", *extra, "-c", code], env={**env, **more}, capture_output=True,
                                   text=True, timeout=30)
                self.assertEqual(r.stdout.strip(), f"{real * 50}%", r.stderr)

    def test_N7_an_unreadable_system_count_is_none(self):
        for error in (OSError, ValueError):
            with self.subTest(error=error), mock.patch.object(turnstile.os, "sysconf", side_effect=error):
                self.assertIsNone(turnstile.machine_threads())
                self.assertIsNone(turnstile.cpu_quota())
        with mock.patch.object(turnstile.os, "sysconf", return_value=-1):
            self.assertIsNone(turnstile.machine_threads())

    def test_N7_the_session_layer_takes_its_count_from_the_system_too(self):
        with mock.patch.object(turnstile.os, "cpu_count", return_value=1000), mock.patch.object(turnstile, "LAYER", "session"):
            self.assertEqual(turnstile.machine_threads(), os.sysconf("SC_NPROCESSORS_ONLN"))
            with mock.patch.object(turnstile, "machine_threads", return_value=None):
                self.assertIn("thread count cannot be read", turnstile.layer_problem({"memory_groups": True}))


class SolReadSupervisor(unittest.TestCase):
    """N9 and N11 in run_supervised, the side of Turnstile that starts the internal step; the step is a fake."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def supervise(self, write=None, step_exit=7, start_error=None):
        """run_supervised with a fake step: `write(path, token)` is what the step leaves as its result."""
        seen = {}

        def start(step, keep):
            if start_error:
                raise start_error
            spec = json.loads(step[step.index("--spec") + 1])
            seen["stale_gone"] = not pathlib.Path(spec["result"]).exists()
            if write:
                write(pathlib.Path(spec["result"]), spec.get("token"))
            child = mock.Mock(pid=424242)
            child.wait.return_value = step_exit
            return child

        record = {"id": "r", "owner": "test", "ram_gib": 1, "unit": "fixed", "max_minutes": 1}
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            with mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "LAYER", "session"), \
                    mock.patch.object(turnstile, "config", return_value={"memory_groups": True}), \
                    mock.patch.object(turnstile, "start_step", side_effect=start), \
                    mock.patch.object(turnstile, "proc_start", return_value="s"), \
                    mock.patch.object(turnstile, "wait_for_job") as waited, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = turnstile.run_supervised(["payload"], 1, record)
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        return code, record, err.getvalue(), seen, waited

    def test_N9_a_result_left_from_an_earlier_job_is_removed_before_the_step_starts(self):
        (self.tmp / "jobs").mkdir()
        (self.tmp / "jobs" / "fixed.json").write_text(json.dumps({"exit": 19, "memory_cap_reached": True}))
        code, record, err, seen, _ = self.supervise()
        self.assertTrue(seen["stale_gone"])
        self.assertEqual(code, 7)  # the step's own status
        self.assertTrue(record["result_unverified"])
        self.assertNotIn("memory_cap_reached", record)
        self.assertIn("not known", err)

    def test_N9_a_foreign_or_malformed_result_does_not_count_and_does_not_raise(self):
        for name, write in (("a list", lambda p, t: p.write_text('["foreign"]')),
                            ("not json", lambda p, t: p.write_text("{")),
                            ("another job's", lambda p, t: p.write_text(json.dumps({"token": "x", "exit": 0,
                                                                                    "memory_cap_reached": False}))),
                            ("an exit that is text", lambda p, t: p.write_text(json.dumps({"token": t, "exit": "0",
                                                                                           "memory_cap_reached": False}))),
                            ("a flag that is text", lambda p, t: p.write_text(json.dumps({"token": t, "exit": 0,
                                                                                          "memory_cap_reached": "no"}))),
                            ("a refusal that is not text", lambda p, t: p.write_text(json.dumps({"token": t, "refused": 1})))):
            with self.subTest(result=name):
                code, record, _err, _seen, _ = self.supervise(write)
                self.assertEqual(code, 7)
                self.assertTrue(record["result_unverified"])

    def test_N9_the_step_s_own_result_counts(self):
        good = lambda p, t: p.write_text(json.dumps({"token": t, "exit": 5, "memory_cap_reached": False, "peak_bytes": 1 << 30}))
        code, record, _err, _seen, _ = self.supervise(good, step_exit=5)
        self.assertEqual((code, record.get("result_unverified"), record["peak_gib"]), (5, None, 1.0))
        capped = lambda p, t: p.write_text(json.dumps({"token": t, "exit": 137, "memory_cap_reached": True, "peak_bytes": None}))
        code, record, err, _seen, _ = self.supervise(capped, step_exit=137)
        self.assertEqual((code, record["memory_cap_reached"]), (137, True))
        self.assertIn("reached its memory cap", err)

    def test_N11_a_step_that_cannot_be_started_is_a_refusal_and_nothing_is_waited_for(self):
        code, record, err, _seen, waited = self.supervise(start_error=OSError(206, "synthetic: the command line is too long"))
        self.assertEqual((code, record["exit"]), (2, 2))
        self.assertIn("cannot be started", err)
        waited.assert_not_called()


class SolReadCommands(unittest.TestCase):
    """N11 in main and in the steps, and N13's Linux status."""

    def test_N11_a_command_that_cannot_be_found_is_refused_with_2_before_any_wait(self):
        for route, options in (("cap", []), ("run", ["--class", "other", "--mem", "0"]), ("worker", ["--kind", "normal"])):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(turnstile, "STATE", pathlib.Path(folder) / "untouched"), \
                    mock.patch.object(turnstile, "run_child", return_value=0) as child, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                missing = str(pathlib.Path(folder) / "no such command")
                self.assertEqual(turnstile.main([route, *options, "--max", "1", "--owner", "fake", "--", missing]), 2)
                self.assertIn("refused: the command", err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())
                self.assertFalse((pathlib.Path(folder) / "untouched").exists())
                child.assert_not_called()

    def test_N11_a_command_found_on_the_path_still_starts(self):
        with mock.patch.object(turnstile, "cmd_cap", return_value=0) as launch:
            self.assertEqual(turnstile.main(["cap", "--max", "1", "--owner", "fake", "--", sys.executable]), 0)
        launch.assert_called_once()

    @unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts")
    def test_N11_the_session_step_refuses_a_command_it_cannot_start(self):
        written = []
        with mock.patch.object(turnstile.subprocess, "Popen", side_effect=FileNotFoundError(2, "synthetic")), \
                mock.patch.object(turnstile, "reader"), mock.patch.object(turnstile.signal, "signal"), \
                mock.patch.object(turnstile.os, "getsid", create=True, return_value=1), \
                mock.patch.object(turnstile, "write_json", side_effect=lambda p, r: written.append(r)):
            code = turnstile.session_step({"name": "t", "result": "r", "token": "t", "keep": [], "cpu": False}, ["missing"])
        self.assertEqual(code, 2)
        self.assertEqual(written[-1]["token"], "t")
        self.assertIn("cannot be started", written[-1]["refused"])

    def test_N11_linux_refuses_a_command_it_cannot_start_without_waiting(self):
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        record = {"id": "n11", "owner": "test", "max_minutes": 1}
        try:
            with mock.patch.object(turnstile, "LAYER", "linux"), mock.patch.object(turnstile, "log"), \
                    mock.patch.object(turnstile.subprocess, "Popen", side_effect=FileNotFoundError(2, "synthetic")), \
                    mock.patch.object(turnstile, "wait_until_ended") as waited, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(turnstile.run_child(["missing"], 1, record), 2)
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        waited.assert_not_called()

    def test_N13_a_cap_that_stops_only_a_left_process_keeps_the_job_status_and_says_so(self):
        child = mock.Mock(pid=99999999)
        child.wait.return_value = 0

        def start(cmd, pass_fds=(), **_kwargs):  # the exec step in the scope reports that the job started (F03)
            os.write(pass_fds[-1], b"S")
            return child

        record = {"id": "n13", "owner": "check", "ram_gib": 1, "max_minutes": 1}
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(turnstile, "STATE", pathlib.Path(folder)), \
                    mock.patch.object(turnstile, "LAYER", "linux"), \
                    mock.patch.object(turnstile.subprocess, "Popen", side_effect=start), \
                    mock.patch.object(turnstile, "wait_until_ended"), mock.patch.object(turnstile, "proc_start", return_value=None), \
                    mock.patch.object(turnstile, "scope_result", return_value="oom-kill"), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = turnstile.run_child(["systemd-run", "--", "ended"], 1, record, unit="own-scope")
                logged = [json.loads(line)["event"] for line in (pathlib.Path(folder) / "log.jsonl").read_text().splitlines()]
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        self.assertEqual(code, 0)
        self.assertTrue(record["memory_cap_reached"])
        self.assertIn("memory_cap_reached", logged)
        self.assertIn("reached its memory cap", err.getvalue())


class SolReadWording(unittest.TestCase):
    """N5, N12 and N13: what the README and the docstring promise, narrowed to what the code keeps."""
    readme = " ".join((HERE.parent / "README.md").read_text(encoding="utf-8").split())
    doc = " ".join(turnstile.__doc__.split())

    def test_N5_windows_137_is_promised_only_when_windows_reports_the_cap(self):
        self.assertNotIn("memory cap stopped it on every system", self.readme)
        self.assertIn("a report Windows does not guarantee", self.doc)
        self.assertIn("Windows does not guarantee", self.readme)
        self.assertIn("137 only when Windows reports the cap", self.doc)

    def test_N12_the_release_time_is_approximate(self):
        self.assertNotIn("up to a tenth of a second", self.readme)
        self.assertIn("about every fifth of a second", self.readme)
        self.assertIn("with no fixed bound", self.readme)
        self.assertIn("while the count cannot be read", self.readme)

    def test_N13_the_linux_status_when_the_cap_stops_only_a_left_process(self):
        self.assertIn("when the cap stops only a process it left behind", self.doc)
        self.assertIn("when the memory cap stops only a process the job left behind", self.readme)


class SolReadWindows(unittest.TestCase):
    """N5, N6, N10 and N11 on the Windows layer, against the fake kernel32; the two surviving mutants M05 and M06."""
    setUp, step = WindowsLayer.setUp, WindowsLayer.step

    def test_M05_M06_the_constants_have_the_documented_values(self):
        t = turnstile
        # Microsoft's JOBOBJECT_BASIC_LIMIT_INFORMATION and JOBOBJECT_CPU_RATE_CONTROL_INFORMATION pages; windows-rs's
        # winnt bindings for the message and the information classes; Microsoft's WaitForSingleObject page.
        self.assertEqual(t.JOB_OBJECT_LIMIT_JOB_MEMORY, 0x00000200)
        self.assertEqual((t.JOB_OBJECT_CPU_RATE_CONTROL_ENABLE, t.JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP), (0x1, 0x4))
        self.assertEqual(t.JOB_OBJECT_MSG_JOB_MEMORY_LIMIT, 10)
        self.assertEqual((t.JOB_BASIC_ACCOUNTING, t.JOB_ASSOCIATE_COMPLETION_PORT, t.JOB_EXTENDED_LIMIT,
                          t.JOB_CPU_RATE_CONTROL), (1, 7, 9, 15))
        self.assertEqual(t.WAIT_TIMEOUT, 0x102)

    def test_M05_M06_the_step_sets_the_documented_flags(self):
        self.step([sys.executable, "-c", "pass"])
        job = self.k.jobs["Local\\turnstile-cap-1"]
        self.assertEqual(job["set"][turnstile.JOB_EXTENDED_LIMIT].BasicLimitInformation.LimitFlags, 0x200)
        self.assertEqual(job["set"][turnstile.JOB_CPU_RATE_CONTROL].ControlFlags, 0x5)  # enabled, with a hard cap

    def test_N5_without_windows_report_the_job_keeps_its_own_status(self):
        code, result, _started = self.step([sys.executable, "-c", "raise SystemExit(7)"])
        self.assertEqual((code, result["exit"], result["memory_cap_reached"]), (7, 7, False))
        self.assertNotIn("TerminateJobObject", self.k.names())

    def test_N5_a_report_that_comes_late_while_the_job_runs_still_ends_it_with_137(self):
        calls = {"n": 0}
        original = self.k.GetQueuedCompletionStatus

        def late(port, message, key, overlapped, milliseconds):
            calls["n"] += 1
            if calls["n"] == 4:
                self.k.messages.append(turnstile.JOB_OBJECT_MSG_JOB_MEMORY_LIMIT)
            return original(port, message, key, overlapped, milliseconds)

        self.k.GetQueuedCompletionStatus = late
        code, result, started = self.step([sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual((code, result["memory_cap_reached"]), (137, True))
        self.assertIn(("TerminateJobObject", (137,)), self.k.calls)

    def test_N6_a_kill_without_a_held_handle_opens_the_job_by_its_name(self):
        self.k.jobs["Local\\live"] = {"set": {}, "assigned": 1}
        child, held = mock.Mock(pid=4242), {}
        turnstile.stop_job(child, {"job": "Local\\live"}, turnstile.KILL, held)
        self.assertIn("Local\\live", [c[1][1] for c in self.k.calls if c[0] == "OpenJobObjectW"])
        self.assertEqual(self.k.calls[-1], ("TerminateJobObject", (137,)))
        child.kill.assert_not_called()
        self.assertTrue(held["job"])

    def test_N6_the_wait_opens_the_job_by_its_name_and_keeps_that_handle(self):
        self.k.jobs["Local\\j"] = {"set": {}, "assigned": 1}
        counts = iter([2, 1, 0])
        self.k.active = lambda: next(counts)
        held = {}
        with mock.patch.object(turnstile.time, "sleep"), mock.patch.object(turnstile, "log"), \
                contextlib.redirect_stderr(io.StringIO()):
            turnstile.wait_for_job({"job": "Local\\j", "id": "j", "owner": "t"}, held)
        self.assertEqual(self.k.names().count("OpenJobObjectW"), 1)
        self.assertEqual(self.k.calls[-1], ("CloseHandle", (held["job"],)))

    def test_N10_a_failed_liveness_wait_is_not_an_ended_process(self):
        self.k.processes = {10: {"alive": True, "created": 1}}
        for answer, alive in ((0xFFFFFFFF, True), (0x102, True), (0x0, False)):  # WAIT_FAILED, WAIT_TIMEOUT, WAIT_OBJECT_0
            with self.subTest(answer=answer), mock.patch.object(self.k, "WaitForSingleObject", return_value=answer):
                self.assertIs(turnstile.alive(10), alive)
        self.assertEqual((turnstile.WAIT_OBJECT_0, turnstile.WAIT_FAILED), (0x0, 0xFFFFFFFF))

    def test_N11_the_windows_step_refuses_a_command_it_cannot_start(self):
        with mock.patch.object(turnstile.subprocess, "Popen", side_effect=OSError(206, "synthetic: the command line is too long")):
            code = turnstile.windows_step({"name": "turnstile-cap-1", "result": str(self.tmp / "result.json"), "token": "t",
                                           "keep": [], "cpu": True, "ram_bytes": 1 << 28}, ["x" * 40000])
        result = json.loads((self.tmp / "result.json").read_text())
        self.assertEqual((code, result["token"]), (2, "t"))
        self.assertIn("cannot be started", result["refused"])


@unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts")
class SolReadSessionLayer(unittest.TestCase):
    """N2, N3, N8 and N11 on the macOS layer for real (on Linux with /proc readers)."""
    setUp, tool, step = SessionLayer.setUp, SessionLayer.tool, SessionLayer.step

    def job(self, spec, command, leader=True, env=None):
        return subprocess.run([sys.executable, str(TOOL), "_job", "--spec", spec, "--", *command], env=env or self.env,
                              capture_output=True, text=True, timeout=60, start_new_session=leader)

    def test_N8_the_internal_step_refuses_to_run_outside_what_turnstile_starts(self):
        marker = self.tmp / "started"
        payload = [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]
        good = {"name": "t", "result": str(self.tmp / "result.json"), "token": "t", "keep": [], "cpu": False}
        for name, spec, leader, env in (
                ("the Linux layer", json.dumps(good), True, {**self.env, "TURNSTILE_LAYER": "linux"}),
                ("not a session leader", json.dumps(good), False, None),
                ("not JSON", "{", True, None), ("a list", "[]", True, None),
                ("no token", json.dumps({k: v for k, v in good.items() if k != "token"}), True, None),
                ("a handle that is text", json.dumps({**good, "keep": ["3"]}), True, None),
                ("a negative cap", json.dumps({**good, "ram_bytes": -1}), True, None),
                ("no processor share", json.dumps({**good, "cores": 0}), True, None)):
            with self.subTest(case=name):
                r = self.job(spec, payload, leader, env)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("refused: the internal step", r.stderr)
                self.assertFalse(marker.exists())
        r = self.job(json.dumps(good), payload)
        self.assertEqual(r.returncode, 0, r.stderr)  # as Turnstile starts it, it runs
        self.assertTrue(marker.exists())

    def test_N11_the_internal_step_refuses_a_command_it_cannot_start(self):
        spec = {"name": "t", "result": str(self.tmp / "result.json"), "token": "t", "keep": [], "cpu": False}
        r = self.job(json.dumps(spec), [str(self.tmp / "no such command")])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("cannot be started", json.loads((self.tmp / "result.json").read_text())["refused"])

    def test_N3_a_job_that_starts_many_short_children_is_held_near_its_limit(self):
        spin = "import time\nend = time.process_time() + 0.04\nwhile time.process_time() < end:\n    pass\n"
        out = self.tmp / "children.json"
        churn = (f"import json, resource, subprocess, sys, time\nstart = time.monotonic()\nfor _ in range(30):\n"
                 f"    subprocess.run([sys.executable, '-c', {spin!r}], check=True)\n"
                 f"u, s = resource.getrusage(resource.RUSAGE_CHILDREN), resource.getrusage(resource.RUSAGE_SELF)\n"
                 f"used = u.ru_utime + u.ru_stime + s.ru_utime + s.ru_stime\n"  # all the limit charges: the job's own too
                 f"open({str(out)!r}, 'w').write(json.dumps([used, time.monotonic() - start]))\n")
        p = self.step({"cores": 0.2}, [sys.executable, "-c", churn])
        self.assertEqual(p.wait(timeout=120), 0)
        used, elapsed = json.loads(out.read_text())
        self.assertGreater(used, 1.0)  # enough work that the allowance below cannot hide a wrong limit (F07)
        allowance = turnstile.BURST_SECONDS * 0.2 + turnstile.TICK  # the banked credit, and one sample's overshoot
        self.assertGreaterEqual(elapsed, (used - allowance) / (0.2 * 1.15), (used, elapsed))  # uncapped: about used

    def test_N2_a_job_left_stopped_by_its_killed_step_is_continued_by_the_next_waiting_job(self):
        ready, beat, done, second = (self.tmp / n for n in ("ready", "beat", "done", "second"))
        busy = (f"import pathlib, time\npathlib.Path({str(ready)!r}).touch()\nend = time.process_time() + 1.0\ni = 0\n"
                f"while time.process_time() < end:\n    i += 1\n    if i % 20000 == 0:\n"
                f"        pathlib.Path({str(beat)!r}).write_text(str(i))\npathlib.Path({str(done)!r}).touch()\n")
        p = self.step({"cores": 0.005}, [sys.executable, "-c", busy])
        session = p.pid
        self.addCleanup(lambda: turnstile.signal_session(session, signal.SIGKILL))
        until = time.monotonic() + 30
        while not (ready.exists() and beat.exists()) and time.monotonic() < until:
            time.sleep(0.05)
        while time.monotonic() < until:  # wait for a paused slice: the beat stands still
            first = beat.read_text()
            time.sleep(0.4)
            if beat.read_text() == first:
                break
        self.assertFalse(done.exists())
        os.kill(p.pid, signal.SIGKILL)  # the step dies with its job stopped, and its launcher is gone too
        p.wait()
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        (self.tmp / "state" / "slots").mkdir(parents=True)
        (self.tmp / "state" / "slots" / "normal-0.json").write_text(json.dumps({
            "id": "normal-0", "owner": "gone", "pid": gone.pid, "pid_started": "gone", "child_pid": session,
            "child_started": "gone", "session": session, "started_at": "2026-11-13T00:00:00+00:00"}))
        time.sleep(0.5)
        self.assertFalse(done.exists())  # still stopped
        r = self.tool("worker", "--kind", "normal", "--max", "1", "--owner", "next", "--", "sh", "-c",
                      f"echo done > '{second}'", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("anything they left stopped was continued", r.stderr)
        self.assertTrue(done.exists())
        self.assertGreaterEqual(second.stat().st_mtime, done.stat().st_mtime)


class SolReadImports(unittest.TestCase):
    def test_M11_the_module_imports_as_windows_and_macos_where_proc_and_sys_cannot_be_read(self):
        import builtins
        import io as io_module
        real_open, real_io_open, real_os_open = builtins.open, io_module.open, os.open

        def linux_only(path):
            return str(path).startswith(("/proc", "/sys"))

        def guarded(real):
            def call(path, *args, **kwargs):
                if linux_only(os.fspath(path) if isinstance(path, (str, bytes, os.PathLike)) else ""):
                    raise PermissionError(f"synthetic: {path} does not exist here")
                return real(path, *args, **kwargs)
            return call

        with mock.patch.object(builtins, "open", guarded(real_open)), mock.patch.object(io_module, "open", guarded(real_io_open)), \
                mock.patch.object(os, "open", guarded(real_os_open)):
            win = load_as("win32", hide_fcntl=True)
            mac = load_as("darwin")
        self.assertEqual((win.LAYER, mac.LAYER), ("windows", "session"))


def stopped(pid: int) -> bool:
    """Whether the process is stopped (state T): from /proc on Linux, from ps elsewhere."""
    if LINUX:
        text = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="latin-1")
        return text[text.rfind(")") + 2:].split()[0] in ("T", "t")
    return subprocess.run(["ps", "-o", "state=", "-p", str(pid)], capture_output=True, text=True).stdout.strip().startswith("T")


def until(test, seconds=10.0) -> bool:
    end = time.monotonic() + seconds
    while not test() and time.monotonic() < end:
        time.sleep(0.02)
    return test()


@unittest.skipIf(WINDOWS, "the session layer's records (on Windows a job object stands for the session)")
class FirstReadSessionIdentity(unittest.TestCase):
    """F02 of the first read: a session id counts as the job's only while it is still the job's, and the step records
    its session itself before the job starts, so a job is found and continued even when Turnstile was killed before it
    wrote the job's session."""
    setUp, tool, step = SessionLayer.setUp, SessionLayer.tool, SessionLayer.step

    def gone(self) -> int:
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    def unrelated(self, stop=True) -> subprocess.Popen:
        """A new session that has nothing to do with any job, stopped: a stale record's session id given again."""
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        if stop:
            os.kill(p.pid, signal.SIGSTOP)
            self.assertTrue(until(lambda: stopped(p.pid)))
        return p

    def stale(self, session: int) -> dict:
        """A job's record left on disk: its launcher and its step have gone; its session id is now another's."""
        return {"id": "normal-0", "owner": "gone", "pid": self.gone(), "pid_started": "gone", "child_pid": session,
                "child_started": "the job's own start", "session": session, "started_at": "2026-11-16T00:00:00+00:00"}

    def quiet(self):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(turnstile, "LAYER", "session"))
        stack.enter_context(mock.patch.object(turnstile, "STATE", self.tmp / "state"))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        return stack

    def test_F02_a_session_that_is_not_a_pid_names_no_session(self):
        for session in (None, True, 0, -1, "5", 5.0):
            with self.subTest(session=session):
                self.assertIsNone(turnstile.job_session({"session": session}))
        self.assertEqual(turnstile.job_session({"session": 5}), 5)

    def test_F02_a_session_id_given_again_does_not_keep_the_grant(self):
        other = self.unrelated(stop=False)
        self.assertTrue(turnstile.session_alive(other.pid))  # the id has processes, none of them the job's
        self.assertFalse(turnstile.job_alive(self.stale(other.pid)))

    def test_F02_a_session_id_given_again_is_not_continued(self):
        other = self.unrelated()
        with self.quiet():
            turnstile.recover_stopped(self.stale(other.pid))
        time.sleep(0.2)
        self.assertTrue(stopped(other.pid))

    def test_F02_the_launcher_neither_continues_nor_waits_for_a_session_id_given_again(self):
        other = self.unrelated()
        record, done = self.stale(other.pid), threading.Event()
        record.pop("pid")
        waiter = threading.Thread(target=lambda: (turnstile.wait_for_job(record, {}), done.set()), daemon=True)
        with self.quiet():
            waiter.start()
            self.assertTrue(done.wait(5))  # the unrelated session lives for a minute
        self.assertTrue(stopped(other.pid))

    def test_F02_the_launcher_stops_waiting_once_the_session_id_is_given_again(self):
        other = self.unrelated(stop=False)
        record, done = {**self.stale(other.pid), "child_started": turnstile.proc_start(other.pid)}, threading.Event()
        waiter = threading.Thread(target=lambda: (turnstile.wait_for_job(record, {}), done.set()), daemon=True)
        with self.quiet():
            waiter.start()
            self.assertFalse(done.wait(1))  # its own session: the launcher waits
            record["child_started"] = "the job's own start"  # the id now belongs to a process with another start
            self.assertTrue(done.wait(5))

    def test_F02_a_stop_after_the_job_has_ended_reaches_nothing(self):
        child = mock.Mock(pid=424242)
        child.wait.return_value = 0
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            with mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "LAYER", "session"), \
                    mock.patch.object(turnstile, "config", return_value={"memory_groups": False}), \
                    mock.patch.object(turnstile, "start_step", return_value=child), \
                    mock.patch.object(turnstile, "proc_start", return_value="s"), \
                    mock.patch.object(turnstile, "wait_for_job"), mock.patch.object(turnstile, "stop_job") as stop, \
                    contextlib.redirect_stderr(io.StringIO()):
                turnstile.run_supervised(["payload"], 1, {"id": "r", "owner": "test", "unit": "fixed", "max_minutes": 1})
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)  # a polite stop that comes once the job has ended
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        stop.assert_not_called()

    def test_F02_a_stop_never_reaches_a_session_id_given_again(self):
        other = self.unrelated()
        with self.quiet():
            turnstile.stop_job(mock.Mock(pid=other.pid), self.stale(other.pid), signal.SIGTERM, {})
        time.sleep(0.2)
        self.assertIsNone(other.poll())
        self.assertTrue(stopped(other.pid))

    def test_F02_the_job_s_own_session_still_counts_after_its_step_has_gone(self):
        """A guard: it passed on the version the first read saw, which already counted this session as the job's."""
        leader = subprocess.Popen(["sh", "-c", "sleep 60 </dev/null >/dev/null 2>&1 & echo $!; read _"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, start_new_session=True)
        member = int(leader.stdout.readline())
        leader.stdout.close()
        self.addCleanup(lambda: turnstile.signal_session(leader.pid, signal.SIGKILL))
        record = {**self.stale(leader.pid), "child_started": turnstile.proc_start(leader.pid)}
        self.assertTrue(turnstile.job_alive(record))  # its step lives
        leader.stdin.close()
        leader.wait()
        self.assertTrue(turnstile.running(member))
        self.assertTrue(turnstile.job_alive(record))  # its step has gone; a process of its session lives
        os.kill(member, signal.SIGSTOP)
        self.assertTrue(until(lambda: stopped(member)))
        with self.quiet():
            turnstile.recover_stopped(record)
        self.assertTrue(until(lambda: not stopped(member)))

    def test_F02_the_step_records_its_session_before_it_starts_the_job(self):
        jobs, seen = self.tmp / "state" / "jobs", self.tmp / "seen"
        jobs.mkdir(parents=True)
        mine = jobs / "t.step.json"
        payload = [sys.executable, "-c", f"import pathlib\np = pathlib.Path({str(mine)!r})\n"
                   f"pathlib.Path({str(seen)!r}).write_text(p.read_text() if p.exists() else 'none')\n"]
        spec = {"step_record": str(mine), "launcher": os.getpid(), "launcher_started": turnstile.proc_start(os.getpid())}
        p = self.step(spec, payload)
        self.assertEqual(p.wait(timeout=60), 0)
        self.assertNotEqual(seen.read_text(), "none")
        record = json.loads(seen.read_text())
        self.assertEqual((record["session"], record["child_pid"], record["pid"], record["pid_started"]),
                         (p.pid, p.pid, os.getpid(), spec["launcher_started"]))
        self.assertIsNotNone(record["child_started"])

    def test_F02_a_job_whose_record_lacks_its_session_is_still_continued(self):
        ready, beat, done, second = (self.tmp / n for n in ("ready", "beat", "done", "second"))
        busy = (f"import pathlib, time\npathlib.Path({str(ready)!r}).touch()\nend = time.process_time() + 1.0\ni = 0\n"
                f"while time.process_time() < end:\n    i += 1\n    if i % 20000 == 0:\n"
                f"        pathlib.Path({str(beat)!r}).write_text(str(i))\npathlib.Path({str(done)!r}).touch()\n")
        jobs = self.tmp / "state" / "jobs"
        jobs.mkdir(parents=True)
        launcher = self.gone()  # Turnstile, killed after it started the step and before it wrote the job's session
        p = self.step({"cores": 0.005, "step_record": str(jobs / "t.step.json"), "launcher": launcher,
                       "launcher_started": "gone"}, [sys.executable, "-c", busy])
        session = p.pid
        self.addCleanup(lambda: turnstile.signal_session(session, signal.SIGKILL))
        self.assertTrue(until(lambda: ready.exists() and beat.exists(), 30))
        end = time.monotonic() + 30
        while time.monotonic() < end:  # wait for a paused slice: the beat stands still
            first = beat.read_text()
            time.sleep(0.4)
            if beat.read_text() == first:
                break
        self.assertFalse(done.exists())
        os.kill(p.pid, signal.SIGKILL)  # the step dies with its job stopped
        p.wait()
        (self.tmp / "state" / "slots").mkdir(parents=True)
        (self.tmp / "state" / "slots" / "normal-0.json").write_text(json.dumps({
            "id": "normal-0", "owner": "gone", "pid": launcher, "pid_started": "gone",
            "started_at": "2026-11-16T00:00:00+00:00"}))  # the record as the slot was taken: no session yet
        time.sleep(0.5)
        self.assertFalse(done.exists())  # still stopped
        r = self.tool("worker", "--kind", "normal", "--max", "1", "--owner", "next", "--", "sh", "-c",
                      f"echo done > '{second}'", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("anything they left stopped was continued", r.stderr)
        self.assertTrue(until(done.exists, 30))

    def test_F02_the_launcher_names_the_step_record_and_removes_it_after_the_wait(self):
        seen = {}

        def start(step, keep):
            spec = seen["spec"] = json.loads(step[step.index("--spec") + 1])
            if spec.get("step_record"):
                pathlib.Path(spec["step_record"]).write_text(json.dumps({"pid": spec["launcher"]}))
            child = mock.Mock(pid=424242)
            child.wait.return_value = 0
            return child

        record = {"id": "r", "owner": "test", "ram_gib": 1, "unit": "fixed", "max_minutes": 1}
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            with mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "LAYER", "session"), \
                    mock.patch.object(turnstile, "config", return_value={"memory_groups": True}), \
                    mock.patch.object(turnstile, "start_step", side_effect=start), \
                    mock.patch.object(turnstile, "proc_start", return_value="s"), \
                    mock.patch.object(turnstile, "wait_for_job"), contextlib.redirect_stderr(io.StringIO()):
                turnstile.run_supervised(["payload"], 1, record)
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        spec = seen["spec"]
        self.assertEqual((spec.get("step_record"), spec.get("launcher"), spec.get("launcher_started")),
                         (str(self.tmp / "jobs" / "fixed.step.json"), os.getpid(), "s"))
        self.assertFalse((self.tmp / "jobs" / "fixed.step.json").exists())

    def test_F02_recovery_removes_the_step_record_of_a_job_that_has_ended_only(self):
        jobs = self.tmp / "state" / "jobs"
        jobs.mkdir(parents=True)
        gone = self.gone()
        ended, running = jobs / "ended.step.json", jobs / "running.step.json"
        ended.write_text(json.dumps({"id": "ended", "pid": gone, "pid_started": "gone", "child_pid": gone,
                                     "child_started": "gone", "session": gone}))
        running.write_text(json.dumps({"id": "running", "pid": os.getpid(), "pid_started": turnstile.proc_start(os.getpid()),
                                       "child_pid": gone, "child_started": "gone", "session": gone}))
        with self.quiet():
            turnstile.recover_stopped_jobs()
        self.assertFalse(ended.exists())
        self.assertTrue(running.exists())  # its launcher lives: it removes the record itself after its wait

    def test_F02_the_step_refuses_a_step_record_it_cannot_take(self):
        payload = [sys.executable, "-c", f"open({str(self.tmp / 'started')!r}, 'w').close()"]
        good = {"name": "t", "result": str(self.tmp / "result.json"), "token": "t", "keep": [], "cpu": False}
        for name, extra in (("a record path that is not text", {"step_record": 1, "launcher": 1, "launcher_started": None}),
                            ("an empty record path", {"step_record": "", "launcher": 1, "launcher_started": None}),
                            ("no launcher", {"step_record": str(self.tmp / "x.step.json")}),
                            ("a launcher that is not a pid", {"step_record": str(self.tmp / "x.step.json"), "launcher": "1",
                                                              "launcher_started": None}),
                            ("a launcher start that is not text", {"step_record": str(self.tmp / "x.step.json"),
                                                                   "launcher": 1, "launcher_started": 5})):
            with self.subTest(case=name):
                r = SolReadSessionLayer.job(self, json.dumps({**good, **extra}), payload)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("refused: the internal step", r.stderr)
                self.assertFalse((self.tmp / "started").exists())
        unwritable = {**good, "step_record": str(self.tmp / "no such folder" / "t.step.json"), "launcher": 1,
                      "launcher_started": None}
        r = SolReadSessionLayer.job(self, json.dumps(unwritable), payload)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertFalse((self.tmp / "started").exists())  # without its record the job does not start
        self.assertIn("cannot be written", json.loads((self.tmp / "result.json").read_text())["refused"])


@unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts, borrowed from SessionLayer")
class FirstReadRecovery(unittest.TestCase):
    """F07 (4) of the first read: the GPU queue (run) and cap continue a job left stopped, as worker does (test_N2).
    These close a gap in the tests: they passed on the version the first read saw, which already did this."""
    setUp, tool, step = SessionLayer.setUp, SessionLayer.tool, SessionLayer.step

    def left_stopped(self, where: str) -> pathlib.Path:
        """A busy job stopped by its step's processor limit, the step then killed with its launcher gone, and the job's
        record left at `where` in the state folder; returns the file the job writes once it has run to its end."""
        ready, beat, done = (self.tmp / n for n in ("ready", "beat", "done"))
        busy = (f"import pathlib, time\npathlib.Path({str(ready)!r}).touch()\nend = time.process_time() + 1.0\ni = 0\n"
                f"while time.process_time() < end:\n    i += 1\n    if i % 20000 == 0:\n"
                f"        pathlib.Path({str(beat)!r}).write_text(str(i))\npathlib.Path({str(done)!r}).touch()\n")
        p = self.step({"cores": 0.005}, [sys.executable, "-c", busy])
        session = p.pid
        self.addCleanup(lambda: turnstile.signal_session(session, signal.SIGKILL))
        self.assertTrue(until(lambda: ready.exists() and beat.exists(), 30))
        end = time.monotonic() + 30
        while time.monotonic() < end:  # wait for a paused slice: the beat stands still
            first = beat.read_text()
            time.sleep(0.4)
            if beat.read_text() == first:
                break
        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        record = self.tmp / "state" / where
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({"id": record.stem, "owner": "gone", "pid": gone.pid, "pid_started": "gone",
                                      "child_pid": session, "child_started": "gone", "session": session,
                                      "started_at": "2026-11-16T00:00:00+00:00"}))
        time.sleep(0.5)
        self.assertFalse(done.exists())  # still stopped
        return done

    def test_F07_a_gpu_job_continues_a_job_left_stopped(self):
        done, second = self.left_stopped("holder.json"), self.tmp / "second"
        smi = self.tmp / "fake-smi"
        smi.write_text('#!/bin/sh\ncase "$1" in --query-gpu*) echo "16376, 1000, 12000";; esac\n')
        smi.chmod(0o755)
        self.env["TURNSTILE_SMI"] = str(smi)
        r = self.tool("run", "--class", "other", "--mem", "100", "--max", "1", "--owner", "next", "--", "sh", "-c",
                      f"echo done > '{second}'", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("anything they left stopped was continued", r.stderr)
        self.assertTrue(done.exists())  # the GPU stayed with the stopped job until it had run to its end
        self.assertGreaterEqual(second.stat().st_mtime, done.stat().st_mtime)

    def test_F07_cap_continues_a_job_left_stopped(self):
        done, second = self.left_stopped("capped/gone.json"), self.tmp / "second"
        r = self.tool("cap", "--max", "1", "--owner", "next", "--", "sh", "-c", f"echo done > '{second}'", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("anything they left stopped was continued", r.stderr)
        self.assertTrue(until(done.exists, 30))


class FirstReadSupervisorStart(unittest.TestCase):
    """F04 of the first read: the launcher records the job's session or job object before anything that can raise, so
    its wait always knows what to wait for; the step refuses a job whose processor limit it cannot set."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def supervise(self, layer, proc_start=None, stop_error=None, signal_first=False):
        """run_supervised with a fake step (pid 424242) and a fake wait, which notes the record it was given."""
        seen = {}

        def start(step, keep):
            if signal_first:  # a polite stop that comes before the step has started: it waits as pending
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            child = mock.Mock(pid=424242)
            child.wait.return_value = 0
            return child

        record = {"id": "r", "owner": "test", "ram_gib": 1, "unit": "fixed", "max_minutes": 1}
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        error = None
        try:
            with mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "LAYER", layer), \
                    mock.patch.object(turnstile, "config", return_value={"memory_groups": True}), \
                    mock.patch.object(turnstile, "start_step", side_effect=start), \
                    mock.patch.object(turnstile, "proc_start", side_effect=proc_start or (lambda pid: "s")), \
                    mock.patch.object(turnstile, "open_job_when_made", return_value=None), \
                    mock.patch.object(turnstile, "stop_job", side_effect=stop_error), \
                    mock.patch.object(turnstile, "wait_for_job", side_effect=lambda r, h: seen.update(r)), \
                    contextlib.redirect_stderr(io.StringIO()):
                turnstile.run_supervised(["payload"], 1, record)
        except Exception as e:  # noqa: BLE001 - the error the test made, carried to its assertions
            error = e
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        return seen, error

    def failing_start(self, pid):
        if pid == 424242:
            raise RuntimeError("synthetic: the step's start time")
        return "s"

    def test_F04_the_job_s_session_is_recorded_before_anything_that_can_raise(self):
        seen, error = self.supervise("session", proc_start=self.failing_start)
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual((seen.get("child_pid"), seen.get("session")), (424242, 424242))

    def test_F04_the_job_object_is_recorded_before_anything_that_can_raise(self):
        seen, error = self.supervise("windows", proc_start=self.failing_start)
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual((seen.get("child_pid"), seen.get("job")), (424242, turnstile.job_name("fixed")))

    @unittest.skipIf(WINDOWS, "a polite stop sent as SIGTERM")
    def test_F04_a_pending_stop_that_fails_still_leaves_the_job_waited_for(self):
        seen, error = self.supervise("session", stop_error=OSError("synthetic: the stop failed"), signal_first=True)
        self.assertIsInstance(error, OSError)
        self.assertEqual(seen.get("session"), 424242)

    @unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts (its step sets a SIGHUP handler)")
    def test_F04_the_step_refuses_a_job_whose_thread_count_cannot_be_read(self):
        s = FakeSession({10: {"usage": steady(cpu=0.0)}})
        with mock.patch.object(turnstile, "machine_threads", return_value=None):
            code, result = s.run({"cpu": True})
        self.assertEqual(code, 2)
        self.assertIn("thread count cannot be read", result.get("refused", ""))
        self.assertEqual(s.signals, [])  # nothing of the job ran

    @unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts (its step sets a SIGHUP handler)")
    def test_F04_the_step_s_limit_is_half_the_threads_or_the_spec_s_share(self):
        """A guard: it passed on the version the first read saw, which already set these limits."""
        for spec, threads, cores in (({"cpu": True}, 6, 3.0), ({"cpu": True, "cores": 0.5}, None, 0.5)):
            with self.subTest(spec=spec), mock.patch.object(turnstile, "machine_threads", return_value=threads), \
                    mock.patch.object(turnstile, "Duty", wraps=turnstile.Duty) as duty:
                code, _result = FakeSession({10: {"usage": steady(), "until": 2}}).run(spec)
                self.assertEqual(code, 0)
                duty.assert_called_once_with(cores)
        with mock.patch.object(turnstile, "Duty") as duty:
            self.assertEqual(FakeSession({10: {"usage": steady(), "until": 2}}).run({"cpu": False})[0], 0)
            duty.assert_not_called()  # memory groups off: no processor limit


class FirstReadLow(unittest.TestCase):
    """F08 (2) and F09 of the first read: an unreadable session is reported as one; a process whose session cannot be
    read makes the membership unreadable; the step's result, spec and caps are checked whole; Windows' thread count and
    command search are Windows' own."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    @unittest.skipIf(WINDOWS, "the macOS layer's wait")
    def test_F08_the_launcher_reports_a_session_it_cannot_read(self):
        rd = mock.Mock()
        rd.members.side_effect = [OSError("synthetic"), OSError("synthetic"), OSError("synthetic"), []]
        record = {"id": "r", "owner": "test", "session": 99999999, "child_pid": 99999999, "child_started": "s"}
        with mock.patch.object(turnstile, "reader", return_value=rd), mock.patch.object(turnstile, "SYSTEM", "macos"), \
                mock.patch.object(turnstile, "LAYER", "session"), mock.patch.object(turnstile, "STATE", self.tmp), \
                mock.patch.object(turnstile.time, "sleep"), contextlib.redirect_stderr(io.StringIO()) as err:
            turnstile.wait_for_job(record, {})
        self.assertIn("process count cannot be read", err.getvalue())
        events = [json.loads(line)["event"] for line in (self.tmp / "log.jsonl").read_text().splitlines()]
        self.assertIn("job_count_unreadable", events)
        self.assertNotIn("waiting_for_processes", events)

    def test_F09_a_process_whose_session_cannot_be_read_makes_the_membership_unreadable(self):
        lib = FakeLibSystem()
        rd = turnstile.MacReader(lib)

        def getsid(pid):
            if pid == 102:
                raise PermissionError(1, "synthetic: not ours to read")
            if pid not in lib.processes:
                raise ProcessLookupError(pid)
            return lib.processes[pid]["sid"]

        with mock.patch.object(turnstile.os, "getsid", create=True, side_effect=getsid):
            with self.assertRaises(OSError):
                rd.members(101)
            del lib.processes[102]
            lib.processes[103] = {"sid": 101, "ticks": 0, "footprint": 0, "start": (0, 0), "ppid": 1}
            with mock.patch.object(rd, "pids", return_value=[101, 103, 104]):  # 104 has gone: it is left out
                self.assertEqual(rd.members(101), [101, 103])

    @unittest.skipUnless(LINUX, "the /proc readers")
    def test_F09_the_proc_reader_passes_on_a_process_it_cannot_read(self):
        mine, real = f"/proc/{os.getpid()}/stat", pathlib.Path.read_text

        def read(path, *args, **kwargs):
            if str(path) == mine:
                raise PermissionError(13, "synthetic")
            return real(path, *args, **kwargs)

        session = os.getsid(0)
        with mock.patch.object(pathlib.Path, "read_text", autospec=True, side_effect=read):
            self.assertIn(os.getpid(), turnstile.ProcReader().members(session))  # placed by getsid (third read, F01)
            with mock.patch.object(turnstile.os, "getsid", side_effect=PermissionError(1, "synthetic")), \
                    self.assertRaises(OSError):
                turnstile.ProcReader().members(session, {os.getpid()})
        self.assertIn(os.getpid(), turnstile.ProcReader().members(session))

    def test_F09_a_refusal_is_a_result_only_whole(self):
        for name, write in (("a peak that is text", lambda p, t: p.write_text(json.dumps({"token": t, "refused": "no",
                                                                                          "peak_bytes": "lots"}))),
                            ("an empty refusal", lambda p, t: p.write_text(json.dumps({"token": t, "refused": ""})))):
            with self.subTest(result=name):
                code, record, _err, _seen, _ = SolReadSupervisor.supervise(self, write)
                self.assertEqual(code, 7)  # the step's own status: the result is not one the step writes
                self.assertTrue(record["result_unverified"])

    def test_F09_the_step_refuses_a_processor_share_that_is_not_finite(self):
        spec = {"name": "t", "result": "r", "token": "t", "keep": [], "cpu": True}
        with mock.patch.object(turnstile, "LAYER", "windows"):
            self.assertIsNone(turnstile.step_problem({**spec, "cores": 0.5}, ["x"]))
            for cores in (float("inf"), float("nan")):
                with self.subTest(cores=cores):
                    self.assertEqual(turnstile.step_problem(json.loads(json.dumps({**spec, "cores": cores})), ["x"]),
                                     "its spec is not one Turnstile writes")

    def test_F09_a_small_ram_cap_is_never_written_as_no_cap(self):
        seen = {}

        def start(step, keep):
            seen["spec"] = json.loads(step[step.index("--spec") + 1])
            child = mock.Mock(pid=424242)
            child.wait.return_value = 0
            return child

        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            with mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "LAYER", "windows"), \
                    mock.patch.object(turnstile, "config", return_value={"memory_groups": True}), \
                    mock.patch.object(turnstile, "start_step", side_effect=start), \
                    mock.patch.object(turnstile, "proc_start", return_value="s"), \
                    mock.patch.object(turnstile, "open_job_when_made", return_value=None), \
                    mock.patch.object(turnstile, "wait_for_job"), contextlib.redirect_stderr(io.StringIO()):
                turnstile.run_supervised(["payload"], 1, {"id": "r", "owner": "t", "ram_gib": 1e-10, "unit": "u",
                                                          "max_minutes": 1})
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        self.assertEqual(seen["spec"]["ram_bytes"], 1)  # the smallest cap there is, not 0
        with mock.patch.object(turnstile, "LAYER", "windows"):
            self.assertIsNone(turnstile.step_problem(seen["spec"], ["payload"]))

    def test_F09_windows_takes_its_thread_count_from_the_system(self):
        k = FakeKernel32()
        with mock.patch.dict(turnstile._layers, {"win32": turnstile.Win32(k)}), \
                mock.patch.object(turnstile, "SYSTEM", "windows"), mock.patch.object(turnstile.os, "cpu_count", return_value=1000):
            self.assertEqual(turnstile.machine_threads(), 12)  # not Python's count, which PYTHON_CPU_COUNT can set
            self.assertIn(("GetActiveProcessorCount", (0xFFFF,)), k.calls)  # every processor group
            k.fail = {"GetActiveProcessorCount"}
            self.assertIsNone(turnstile.machine_threads())

    def test_F09_windows_refuses_only_a_command_windows_cannot_find_either(self):
        windows, empty = self.tmp / "Windows", self.tmp / "empty"
        (windows / "System32").mkdir(parents=True)
        empty.mkdir()
        (windows / "System32" / "tool.exe").write_bytes(b"MZ")
        with mock.patch.object(turnstile, "SYSTEM", "windows"), \
                mock.patch.dict(os.environ, {"PATH": str(empty), "SystemRoot": str(windows)}), \
                mock.patch.object(turnstile, "cmd_cap", return_value=0) as launch, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            for name in ("tool", "tool.exe"):  # in the system directory, which CreateProcess searches and PATH lacks
                with self.subTest(name=name):
                    self.assertEqual(turnstile.main(["cap", "--max", "1", "--owner", "w", "--", name]), 0)
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(turnstile.main(["cap", "--max", "1", "--owner", "w", "--", "no-such-tool"]), 2)
            self.assertEqual(launch.call_count, 2)  # refused before any wait
        self.assertIn("refused: the command 'no-such-tool' cannot be found", err.getvalue())


class SecondReadState(unittest.TestCase):
    """F12 of the second read: status reads the owner's hold as run does, the queue takes only the tickets Turnstile
    writes, and status flags a capped job's record it cannot read."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def status(self) -> str:
        with mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "config", return_value={"windows": []}), \
                mock.patch.object(turnstile, "gpu_memory", return_value={"total": None, "used": None, "free": None, "procs": []}), \
                mock.patch.object(turnstile, "available_gib", return_value=10.0), \
                mock.patch.object(turnstile, "reserved_running", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(turnstile.cmd_status(None), 0)
        return out.getvalue()

    def test_F12_status_reports_a_hold_it_cannot_read_as_a_hold(self):
        (self.tmp / "hold.json").write_text("{")
        line = self.status().splitlines()[0]
        self.assertTrue(line.startswith("Owner's hold: on"), line)  # as run: no GPU job starts while it is there
        self.assertIn("cannot be read", line)

    def test_F12_status_reports_a_hold_whose_start_is_missing(self):
        (self.tmp / "hold.json").write_text(json.dumps({"note": "a game"}))
        line = self.status().splitlines()[0]
        self.assertTrue(line.startswith("Owner's hold: on since an unknown time (a game)"), line)

    def test_F12_the_queue_takes_only_the_tickets_turnstile_writes(self):
        queue = self.tmp / "queue"
        queue.mkdir()
        good = {"id": "t1", "owner": "o", "class": "other", "mem_mib": 1, "max_minutes": 1, "pid": os.getpid(),
                "pid_started": turnstile.proc_start(os.getpid()), "enqueued_at": "2026-11-16T00:00:00.000000+00:00"}
        (queue / "a.json").write_text("[]")
        (queue / "b.json").write_text(json.dumps({**good, "id": "t2", "pid": str(os.getpid())}))
        (queue / "c.json").write_text(json.dumps({**good, "id": "t3", "pid": True}))
        (queue / "d.json").write_text(json.dumps({**good, "id": "t4", "class": "urgent"}))
        (queue / "e.json").write_text(json.dumps(good))
        with mock.patch.object(turnstile, "STATE", self.tmp):
            self.assertEqual([t["id"] for t in turnstile.tickets(clean=False)], ["t1"])
        self.assertIn("Waiting: 1", self.status())

    def test_F12_status_flags_a_capped_record_it_cannot_read(self):
        (self.tmp / "capped").mkdir()
        (self.tmp / "capped" / "broken.json").write_text("{")
        out = self.status()
        self.assertIn("broken: record cannot be read", out)


class SecondReadWording(unittest.TestCase):
    """F10 of the second read: the wording the first and later changes gave the README and the docstring, each passage
    checked whole, so a negation or a contradiction beside it cannot pass; and (F06 of the third read) each passage
    once, with the words a sentence about the same thing would use counted outside it, so a new sentence that uses
    them fails here until it is read and the count is set again."""
    readme = " ".join((HERE.parent / "README.md").read_text(encoding="utf-8").split())
    doc = " ".join(turnstile.__doc__.split())

    def passage(self, text, start, end):
        i = text.index(start)
        return text[i:text.index(end, i) + len(end)]

    def outside(self, text, start, end, words):
        """How often each of words occurs, whatever its case, in text without the passage from start to end."""
        rest = text.replace(self.passage(text, start, end), "", 1).lower()
        return {w: rest.count(w) for w in words}

    def test_F10_the_exit_status_is_said_whole_in_the_readme(self):
        self.assertEqual(self.passage(self.readme, "Exit status:", "while waiting."), (
            "Exit status: the job's own (128 plus the signal number when a signal ended it, so 137 for SIGKILL), and 137 "
            "when its memory cap stopped it: on Linux when the cap stopped the job's own process (when the memory cap stops "
            "only a process the job left behind, after the job's own process has ended, the job's own status stays, and the "
            "terminal and the log say the cap was reached); on macOS when the sampled cap was passed or the job's use could "
            "not be read; on Windows only when Windows reported the cap, which Windows does not guarantee. 2 for a refused "
            "request (a command that cannot be found or is not executable included, and one that fails to start, on every "
            "layer and with memory groups on or off), 130 when interrupted while waiting."))
        self.assertEqual(self.readme.count("Exit status:"), 1)
        self.assertEqual(self.outside(self.readme, "Exit status:", "while waiting.", ("ends with", "exit")),
                         {"ends with": 1, "exit": 0})  # the one: a job Windows reports no cap for

    def test_F10_the_exit_status_is_said_whole_in_the_docstring(self):
        self.assertEqual(self.passage(self.doc, "Exit status:", "while waiting."), (
            "Exit status: the command's own (128 plus the signal number when a signal ended it, so 137 when its memory cap "
            "stopped it; on Linux, when the cap stops only a process it left behind, after it has ended, its own status "
            "stays, and the terminal and the log say the cap was reached; on Windows, 137 only when Windows reports the "
            "cap), 2 for a refused request (a command that cannot be found or is not executable included, and one that "
            "fails to start, on every layer and with memory groups on or off), 130 when interrupted while waiting."))
        self.assertEqual(self.doc.count("Exit status:"), 1)
        self.assertEqual(self.outside(self.doc, "Exit status:", "while waiting.", ("ends with", "exit")),
                         {"ends with": 0, "exit": 0})

    def test_F10_the_commands_that_continue_a_stopped_job_are_named_whole(self):
        """Its first form passed on the version the second read saw, whose sentences were already these; the counts
        are the third read's F06, the README's set again for the fourth read's F02 (a stop or a continue still reaches
        the processes that can be read)."""
        for text, start, sentence, others in (
                (self.doc, "If Turnstile and the internal step are both killed", (
                    "If Turnstile and the internal step are both killed, a process the step had stopped stays stopped "
                    "until the next Turnstile run, cap or worker command that is not refused continues it."), 1),
                (self.readme, "if Turnstile was killed too", (
                    "if Turnstile was killed too, it stays stopped, holding its grant, until the next Turnstile `run`, "
                    "`cap` or `worker` command that is not refused continues it."), 5)):
            with self.subTest(start=start):
                self.assertEqual(self.passage(text, start, "continues it."), sentence)
                self.assertEqual(text.count(start), 1)
                self.assertEqual(self.outside(text, start, "continues it.", ("continue",)), {"continue": others})
                self.assertNotIn("waits for the job's slot or the GPU continues it", text)


class FirstReadDuty(unittest.TestCase):
    """F05 of the first read: option A charges each processor second once. The readings are each process's own
    seconds and its waited-for children's seconds; one busy thread's limit, samples 0.1 s apart."""

    def debt(self, samples, cores=1.0):
        d = turnstile.Duty(cores)
        for cpu, at, parents, members in samples:
            d.ahead(cpu, at, parents, members)
        return d.debt

    def test_F05_a_grandchild_and_its_parent_that_go_in_one_interval_are_charged_once(self):
        for order in ((1, 2, 3), (1, 3, 2), (3, 2, 1)):  # whichever of them was seen first
            with self.subTest(order=order):
                first = {p: (0.0, 0.0) for p in order}
                self.assertAlmostEqual(self.debt([
                    (first, 0.0, {1: 999, 2: 1, 3: 2}, None),
                    ({**first, 3: (0.1, 0.0)}, 0.1, {1: 999, 2: 1, 3: 2}, None),  # the grandchild used 0.1 s
                    ({1: (0.0, 0.1)}, 0.2, {1: 999}, [1]),  # 2 waited for 3 and 1 for 2: 3's 0.1 s, charged already
                ]), -0.1)

    def test_F05_a_child_whose_parent_cannot_be_read_keeps_its_parent(self):
        self.assertAlmostEqual(self.debt([
            ({1: (0.0, 0.0), 2: (0.0, 0.0)}, 0.0, {1: 999, 2: 1}, None),
            ({1: (0.0, 0.0), 2: (0.1, 0.0)}, 0.1, {1: 999, 2: None}, None),  # its parent unreadable at its last sample
            ({1: (0.0, 0.1)}, 0.2, {1: 999}, [1]),  # the parent waited for it
        ]), -0.1)

    def test_F05_a_credit_never_offsets_the_parent_s_own_time(self):
        start = [({1: (0.0, 0.0), 2: (0.0, 0.0)}, 0.0, {1: 999, 2: 1}, None),
                 ({1: (0.0, 0.0), 2: (0.1, 0.0)}, 0.1, {1: 999, 2: 1}, None)]  # the child used 0.1 s, then goes
        own = ({1: (0.1, 0.0)}, 0.2, {1: 999}, [1])  # the parent has not waited for it and runs 0.1 s of its own
        self.assertAlmostEqual(self.debt([*start, own]), 0.0)
        waited = ({1: (0.1, 0.1)}, 0.3, {1: 999}, [1])  # then it waits for the child: the credit offsets that
        self.assertAlmostEqual(self.debt([*start, own, waited]), -0.1)

    def test_F05_a_child_s_own_waited_for_children_pass_to_its_parent_too(self):
        self.assertAlmostEqual(self.debt([
            ({1: (0.0, 0.0), 2: (0.0, 0.0)}, 0.0, {1: 999, 2: 1}, None),
            ({1: (0.0, 0.0), 2: (0.0, 0.1)}, 0.1, {1: 999, 2: 1}, None),  # 2 waited for a child of its own: 0.1 s
            ({1: (0.0, 0.1)}, 0.2, {1: 999}, [1]),  # 1 waited for 2: 2's children's 0.1 s, charged already
        ]), -0.1)

    def test_F05_a_process_first_seen_after_the_first_sample_counts_all_its_time(self):
        self.assertAlmostEqual(self.debt([
            ({1: (0.0, 0.0)}, 0.0, {1: 999}, None),
            ({1: (0.0, 0.0), 2: (0.2, 0.1)}, 0.1, {1: 999, 2: 1}, None),  # 2 started and used 0.3 s since the last sample
        ]), 0.2)

    def test_F05_parents_that_name_each_other_never_stop_the_count(self):
        done = threading.Event()

        def count():
            self.debt([({1: (0.0, 0.0), 2: (0.0, 0.0)}, 0.0, {1: 2, 2: 1}, None), ({}, 0.1, {}, [])])  # pids given again
            done.set()

        threading.Thread(target=count, daemon=True).start()
        self.assertTrue(done.wait(5))

    @unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts (its step sets a SIGHUP handler)")
    def test_F05_the_step_charges_the_children_s_time_that_grows_between_samples(self):
        t = turnstile.TICK
        s = FakeSession({10: {"usage": lambda n: (0.0, 2 * n * t, 1 << 20, 999), "until": 10}})  # two threads of children
        code, _result = s.run({"cores": 1.0})
        self.assertEqual(code, 0)
        self.assertTrue([x for x in s.signals if x[2] == signal.SIGSTOP])  # ahead of one thread: stopped

    @unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts (its step sets a SIGHUP handler)")
    def test_F05_the_step_credits_a_child_s_time_to_the_parent_that_waits_for_it(self):
        t = turnstile.TICK
        s = FakeSession({10: {"usage": lambda n: (0.0, 0.0 if n < 4 else 3 * t, 1 << 20, 999), "until": 8},
                         11: {"usage": lambda n: (n * t, 0.0, 1 << 20, 10), "until": 4}})  # busy for 3 samples, then gone
        code, _result = s.run({"cores": 1.0})
        self.assertEqual(code, 0)
        self.assertEqual([x for x in s.signals if x[2] == signal.SIGSTOP], [])  # charged once, never ahead


class ThirdReadMembership(unittest.TestCase):
    """F01 of the third read: a process whose session cannot be read makes a session's membership unreadable only when
    it may be the session's: a member at the caller's last reading, or a process whose parent, where that can be read,
    is such a member or one just read. Any other is left out, so a process of another user that cannot be read no
    longer refuses, stops or holds every job. On Linux the /proc reader asks getsid, which needs no permission, for a
    process whose /proc entry it cannot read. Each test says whether it fails on the eighth tree."""

    def setUp(self):
        self.lib = FakeLibSystem()
        self.lib.processes[300] = {"sid": 300, "ticks": 0, "footprint": 0, "start": (1_600_000_000, 0), "ppid": 1}
        self.rd = turnstile.MacReader(self.lib)
        self.hidden = {300}  # the processes whose session getsid cannot read: here another user's

    def getsid(self, pid):
        if pid == 0:
            return 101
        if pid in self.hidden:
            raise PermissionError(1, "synthetic: not ours to read")
        if pid not in self.lib.processes:
            raise ProcessLookupError(pid)
        return self.lib.processes[pid]["sid"]

    def members(self, session, *near):
        with mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid):
            return self.rd.members(session, *near)

    def test_F01_an_unrelated_process_that_cannot_be_read_is_left_out(self):
        """Fails on the eighth tree, which raises."""
        self.assertEqual(self.members(101), [101, 102])

    def test_F01_a_process_whose_session_and_parent_cannot_be_read_is_left_out(self):
        """Fails on the eighth tree, which raises. The limit of the design: a child of 102 that hides both is not
        found; the README says so."""
        self.lib.processes[103] = {"sid": 101, "ticks": 0, "footprint": 0, "start": (1_700_000_002, 0), "ppid": 102}
        self.hidden = {103}
        bsdinfo = self.rd.bsdinfo
        with mock.patch.object(self.rd, "bsdinfo", side_effect=lambda pid: None if pid == 103 else bsdinfo(pid)):
            self.assertEqual(self.members(101), [101, 102])

    def test_F01_a_child_of_a_member_that_cannot_be_read_makes_it_unreadable(self):
        """A guard: the eighth tree raised for every process it could not read, this one included."""
        self.lib.processes[103] = {"sid": 101, "ticks": 0, "footprint": 0, "start": (1_700_000_002, 0), "ppid": 102}
        self.hidden = {103}
        with self.assertRaises(OSError):
            self.members(101)

    def test_F01_a_member_of_the_last_reading_that_cannot_be_read_makes_it_unreadable(self):
        """Errors on the eighth tree, whose readers take no members of a last reading (TypeError). It guards what that
        tree did: it raised for every process it could not read."""
        self.lib.processes[102]["ppid"] = 1  # not a child of a member: only the last reading names it
        self.hidden = {102}
        with self.assertRaises(OSError):
            self.members(101, {101, 102})
        self.assertEqual(self.members(101, {101}), [101])  # not named by the last reading: left out

    @unittest.skipUnless(LINUX, "the /proc readers")
    def test_F01_the_proc_reader_asks_getsid_for_a_process_it_cannot_read(self):
        """Fails on the eighth tree, which raises for both processes."""
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        hidden, real = {f"/proc/{os.getpid()}/stat", f"/proc/{other.pid}/stat"}, pathlib.Path.read_text

        def read(path, *args, **kwargs):
            if str(path) in hidden:
                raise PermissionError(13, "synthetic: hidepid")
            return real(path, *args, **kwargs)

        session = os.getsid(0)
        with mock.patch.object(pathlib.Path, "read_text", autospec=True, side_effect=read):
            got = turnstile.ProcReader().members(session)
        self.assertIn(os.getpid(), got)  # its session read by getsid instead
        self.assertNotIn(other.pid, got)  # another session's

    @unittest.skipUnless(LINUX, "the /proc readers")
    def test_F01_the_proc_reader_cannot_place_a_member_of_its_last_reading(self):
        """Errors on the eighth tree, whose readers take no members of a last reading (TypeError). It guards what that
        tree did: it raised for every process it could not read."""
        me, session, real_read, real_getsid = os.getpid(), os.getsid(0), pathlib.Path.read_text, os.getsid

        def read(path, *args, **kwargs):
            if str(path) == f"/proc/{me}/stat":
                raise PermissionError(13, "synthetic: hidepid")
            return real_read(path, *args, **kwargs)

        def getsid(pid):
            if pid == me:
                raise PermissionError(1, "synthetic: refused")
            return real_getsid(pid)

        with mock.patch.object(pathlib.Path, "read_text", autospec=True, side_effect=read), \
                mock.patch.object(turnstile.os, "getsid", side_effect=getsid):
            with self.assertRaises(OSError):
                turnstile.ProcReader().members(session, {me})
            self.assertNotIn(me, turnstile.ProcReader().members(session))  # no reading named it, its parent unread

    def test_F01_an_unrelated_process_that_cannot_be_read_refuses_no_job(self):
        """Fails on the eighth tree, whose layer check refuses every job on such a machine."""
        with mock.patch.object(turnstile, "reader", return_value=self.rd), mock.patch.object(turnstile, "LAYER", "session"), \
                mock.patch.object(turnstile, "machine_threads", return_value=8), \
                mock.patch.object(turnstile.os, "getpid", return_value=101), \
                mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid):
            self.assertIsNone(turnstile.layer_problem({"memory_groups": True}))

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F01_the_launcher_releases_an_empty_session_beside_an_unrelated_unreadable_process(self):
        """Fails on the eighth tree, which keeps the grant while the unrelated process lives."""
        del self.lib.processes[101], self.lib.processes[102]  # every process of the job's session has ended
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        record = {"id": "r", "owner": "test", "session": 101, "child_pid": 101, "child_started": "s"}
        with mock.patch.object(turnstile, "reader", return_value=self.rd), mock.patch.object(turnstile, "SYSTEM", "macos"), \
                mock.patch.object(turnstile, "LAYER", "session"), mock.patch.object(turnstile, "STATE", tmp), \
                mock.patch.object(turnstile, "alive", return_value=False), mock.patch.object(turnstile.os, "kill") as kill, \
                mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid), \
                mock.patch.object(turnstile.time, "sleep", side_effect=[None] * 5 + [RuntimeError("still waiting")]), \
                contextlib.redirect_stderr(io.StringIO()):
            turnstile.wait_for_job(record, {})
        kill.assert_not_called()

    def test_F01_turnstile_s_own_process_that_cannot_be_read_still_refuses(self):
        """A guard: the eighth tree refused too, as it did for any process it could not read."""
        self.hidden = {101}
        with mock.patch.object(turnstile, "reader", return_value=self.rd), mock.patch.object(turnstile, "LAYER", "session"), \
                mock.patch.object(turnstile, "machine_threads", return_value=8), \
                mock.patch.object(turnstile.os, "getpid", return_value=101), \
                mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid):
            self.assertIn("process readers cannot be used", turnstile.layer_problem({"memory_groups": True}))

    def test_F01_a_session_whose_leader_cannot_be_read_still_holds_its_grant(self):
        """A guard: the eighth tree held it too, as it did for any process it could not read."""
        del self.lib.processes[102]
        self.hidden = {101}
        with mock.patch.object(turnstile, "reader", return_value=self.rd), mock.patch.object(turnstile, "SYSTEM", "macos"), \
                mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid):
            self.assertTrue(turnstile.session_alive(101))

    def wait(self, sleeps, alive=False):
        """wait_for_job for session 101 on the macOS layer with these readers; sleeps is time.sleep's side effect."""
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        record = {"id": "r", "owner": "test", "session": 101, "child_pid": 101, "child_started": "s"}
        with mock.patch.object(turnstile, "reader", return_value=self.rd), mock.patch.object(turnstile, "SYSTEM", "macos"), \
                mock.patch.object(turnstile, "LAYER", "session"), mock.patch.object(turnstile, "STATE", tmp), \
                mock.patch.object(turnstile, "alive", return_value=alive), mock.patch.object(turnstile, "proc_start", return_value="s"), \
                mock.patch.object(turnstile.os, "kill"), mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid), \
                mock.patch.object(turnstile.time, "sleep", side_effect=sleeps), contextlib.redirect_stderr(io.StringIO()):
            turnstile.wait_for_job(record, {})

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F01_the_launcher_keeps_the_grant_of_a_member_it_can_no_longer_read(self):
        """A guard: the eighth tree kept it too, as it did while any process could not be read. The member is named by
        the launcher's last reading, though its parent has ended."""
        del self.lib.processes[101]
        self.lib.processes[102]["ppid"] = 1  # the step has gone; 102 was given to the system's first process
        naps = iter(range(10))

        def sleep(_seconds):
            n = next(naps)
            if n == 0:
                self.hidden = {300, 102}  # from the second reading on, 102's session cannot be read
            elif n > 5:
                raise RuntimeError("still waiting")

        with self.assertRaisesRegex(RuntimeError, "still waiting"):
            self.wait(sleep)

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F01_the_launcher_keeps_the_grant_while_the_session_s_leader_cannot_be_read(self):
        """A guard: the eighth tree kept it too, as it did while any process could not be read."""
        del self.lib.processes[102]
        self.hidden = {101}
        with self.assertRaisesRegex(RuntimeError, "still waiting"):
            self.wait([None] * 3 + [RuntimeError("still waiting")], alive=True)

    @unittest.skipIf(WINDOWS, "the macOS layer's POSIX parts (its step sets a SIGHUP handler)")
    def test_F01_the_step_names_the_members_of_its_last_reading(self):
        """Fails on the eighth tree, whose step asks for the membership without naming them."""
        s = FakeSession({10: {"usage": steady(), "until": 4}, 11: {"usage": steady(), "from": 1, "until": 3}})
        code, _result = s.run({})
        self.assertEqual(code, 0)
        self.assertTrue(s.near and all(10 in near for near in s.near))  # the job's own process, at every reading
        self.assertIn(11, s.near[2])  # read at the second reading, named at the third


class ThirdReadRecords(unittest.TestCase):
    """F04 and F05 (2) of the third read: a record or a ticket counts only with a whole-number pid above 0, a ticket only
    with the fields status prints, as run writes them; status never fails on a damaged record, and it lists a step
    record it cannot read."""
    status = SecondReadState.status

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_F04_a_record_names_a_whole_number_pid_above_0(self):
        """Fails on the eighth tree, which takes true, false, 0 and -1 as pids."""
        p = self.tmp / "holder.json"
        for pid, state in ((True, "unreadable"), (False, "unreadable"), (0, "unreadable"), (-1, "unreadable"),
                           (7.0, "unreadable"), ("7", "unreadable"), (7, "ok")):
            with self.subTest(pid=pid):
                p.write_text(json.dumps({"pid": pid}))
                self.assertEqual(turnstile.record_state(p)[0], state)

    def test_F04_the_queue_takes_a_pid_above_0_and_the_fields_status_prints(self):
        """Fails on the eighth tree, which takes pids 0 and -1 (on this machine kill(-1, 0) finds a process, so such a
        ticket is kept for ever) and tickets without the fields status prints."""
        queue = self.tmp / "queue"
        queue.mkdir()
        good = {"id": "good", "owner": "o", "class": "other", "project": None, "mem_mib": 1, "max_minutes": 1.5,
                "pid": os.getpid(), "pid_started": None, "enqueued_at": "2026-11-17T00:00:00.000000+00:00"}
        changes = {"pid 0": {"pid": 0}, "pid -1": {"pid": -1}, "no owner": {"owner": None},
                   "an owner that is not text": {"owner": 5}, "no mem_mib": {"mem_mib": None},
                   "mem_mib true": {"mem_mib": True}, "mem_mib as text": {"mem_mib": "1"},
                   "a fraction of a MiB": {"mem_mib": 1.5}, "no max_minutes": {"max_minutes": None},
                   "max_minutes as text": {"max_minutes": "1"}, "max_minutes true": {"max_minutes": True},
                   "a project that is not text": {"project": 5}}
        (queue / "good.json").write_text(json.dumps(good))
        for i, change in enumerate(changes.values()):
            t = {**good, "id": f"bad{i}", **change}
            (queue / f"bad{i}.json").write_text(json.dumps({k: v for k, v in t.items()
                                                            if v is not None or k in ("project", "pid_started")}))
        with mock.patch.object(turnstile, "running", return_value=True):
            with mock.patch.object(turnstile, "STATE", self.tmp):
                self.assertEqual([t["id"] for t in turnstile.tickets(clean=False)], ["good"])
            self.assertIn("Waiting: 1\n  1. o (other), 1 MiB, 1.5 min, queued 2026-11-17T00:00:00", self.status())

    def test_F04_status_never_fails_on_a_record_that_names_only_a_pid(self):
        """Fails on the eighth tree: a KeyError for the owner of a holder, capped or slot record naming only a live
        pid (and, behind it, a ValueError for a RAM cap that is not a number)."""
        base = self.tmp
        for where in ("holder.json", "capped/x.json", "slots/normal-0.json"):
            for i, record in enumerate(({"pid": os.getpid()}, {"pid": os.getpid(), "ram_gib": "lots"})):
                with self.subTest(record=where, fields=sorted(record)):
                    self.tmp = base / f"{where.replace('/', '_')}{i}"
                    (self.tmp / where).parent.mkdir(parents=True, exist_ok=True)
                    (self.tmp / where).write_text(json.dumps(record))
                    self.assertIn("unknown", self.status())
        self.tmp = base  # the folder setUp's clean-up removes

    def test_F05_status_lists_a_step_record_it_cannot_read(self):
        """Fails on the eighth tree, whose status says nothing of it."""
        (self.tmp / "jobs").mkdir()
        (self.tmp / "jobs" / "turnstile-cap-1.step.json").write_text("not json")
        (self.tmp / "jobs" / "turnstile-cap-2.step.json").write_text(json.dumps({"pid": 7, "session": 7}))
        out = self.status()
        self.assertIn("Step records that cannot be read: 1\n  turnstile-cap-1.step.json: ", out)
        self.assertNotIn("turnstile-cap-2", out)  # a readable one is the recovery's, not status's


class ThirdReadSession(unittest.TestCase):
    """F05 (1) of the third read: a live process holding the session's id, while the job's start or that process's own
    cannot be read, cannot be told from a new session that was given the id. It keeps the grant taken, as before, but
    gets no signal from a record once Turnstile has waited for the step (until then the step's pid is not given
    again)."""
    cases = (("the job's start was not recorded", None, "later"), ("the process's start cannot be read", "then", None))

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def layer(self, stack, start_now, alive=lambda pid: True):
        for patch in (mock.patch.object(turnstile, "LAYER", "session"), mock.patch.object(turnstile, "SYSTEM", "macos"),
                      mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "alive", side_effect=alive),
                      mock.patch.object(turnstile, "proc_start", return_value=start_now)):
            stack.enter_context(patch)
        return stack.enter_context(mock.patch.object(turnstile, "signal_session"))

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F05_the_launcher_sends_no_signal_to_a_session_it_cannot_tell_but_keeps_the_grant(self):
        """Fails on the eighth tree, which continues that session."""
        for case, recorded, now in self.cases:
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                sent = self.layer(stack, now)
                rd = mock.Mock()
                rd.members.return_value = [4242]
                stack.enter_context(mock.patch.object(turnstile, "reader", return_value=rd))
                stack.enter_context(mock.patch.object(turnstile.time, "sleep", side_effect=[None, None, RuntimeError("waiting")]))
                stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                record = {"id": "r", "owner": "t", "session": 4242, "child_pid": 4242, "child_started": recorded}
                with self.assertRaisesRegex(RuntimeError, "waiting"):  # still waiting: the grant stays taken
                    turnstile.wait_for_job(record, {})
                sent.assert_not_called()

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F05_a_stop_after_the_step_was_waited_for_goes_to_no_session_it_cannot_tell(self):
        """Fails on the eighth tree, which sends it."""
        for case, recorded, now in self.cases:
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                sent = self.layer(stack, now)
                record = {"id": "r", "owner": "t", "session": 4242, "child_pid": 4242, "child_started": recorded}
                turnstile.stop_job(mock.Mock(pid=4242, returncode=0), record, turnstile.KILL, {})
                sent.assert_not_called()

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F05_a_stop_before_the_step_was_waited_for_reaches_its_session(self):
        """A guard: what the eighth tree already did. Until Turnstile has waited for the step, its pid is not given
        again."""
        for case, recorded, now in self.cases:
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                sent = self.layer(stack, now)
                record = {"id": "r", "owner": "t", "session": 4242, "child_pid": 4242, "child_started": recorded}
                turnstile.stop_job(mock.Mock(pid=4242, returncode=None), record, turnstile.KILL, {})
                sent.assert_called_once_with(4242, turnstile.KILL)

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F05_recovery_continues_no_session_it_cannot_tell(self):
        """A guard: what the eighth tree already did. recover_stopped returns while a process with the step's pid
        lives and its start cannot be compared."""
        for case, recorded, now in self.cases:
            with self.subTest(case=case), contextlib.ExitStack() as stack:
                sent = self.layer(stack, now, alive=lambda pid: pid == 4242)
                stack.enter_context(mock.patch.object(turnstile, "session_alive", return_value=True))
                turnstile.recover_stopped({"id": "r", "owner": "t", "pid": 4241, "pid_started": "x", "session": 4242,
                                           "child_pid": 4242, "child_started": recorded})
                sent.assert_not_called()


class ThirdReadWording(unittest.TestCase):
    """F06 of the third read: a sentence added elsewhere in the README or the docstring that contradicts the exit status
    or the commands that continue a stopped job fails the wording tests (SecondReadWording), since they also count,
    outside the passages they check, the words such a sentence would use. No wording test catches every
    contradiction: these are sentences written to contradict those passages, and one like them."""
    added = ("If Turnstile was killed too, a process the step had stopped is never continued.",
             "A command that cannot be started ends with 0.", "A command that cannot be started exits with 0.",
             "Exit code 0 is given to a command that cannot be started too.")
    again = {"readme": "Even so, if Turnstile was killed too, nothing the step stopped runs again.",
             "doc": "If Turnstile and the internal step are both killed, nothing the step stopped runs again."}

    def test_F06_a_contradiction_added_at_the_end_fails_the_wording_tests(self):
        """Fails on the eighth tree, whose wording tests all pass with each of these sentences added."""
        names = sorted(n for n in dir(SecondReadWording) if n.startswith("test_"))
        for where in ("readme", "doc"):
            for sentence in (*self.added, self.again[where]):
                with self.subTest(where=where, sentence=sentence):
                    case = SecondReadWording()
                    setattr(case, where, getattr(SecondReadWording, where) + " " + sentence)
                    failed = []
                    for name in names:
                        try:
                            getattr(case, name)()
                        except AssertionError:
                            failed.append(name)
                    self.assertTrue(failed, f"no wording test fails with {sentence!r} added to the {where}")


class ThirdReadMemoryFloor(unittest.TestCase):
    """F07 (3) of the third read: on Linux a --ram below 1 MiB is written as MemoryMax=1M, never 0M, as on Windows and
    macOS a cap below one byte is written as 1 byte."""

    def test_F07_a_cap_below_1_mib_is_written_as_1_mib_on_linux(self):
        """Fails on the eighth tree, which writes MemoryMax=0M."""
        with mock.patch.object(turnstile, "LAYER", "linux"), mock.patch.object(turnstile, "machine_threads", return_value=28):
            small = turnstile.grouped({}, "turnstile-cap-1", 0.0004, ["true"])[0]
            usual = turnstile.grouped({}, "turnstile-cap-1", 1.5, ["true"])[0]
        self.assertIn("MemoryMax=1M", small)
        self.assertIn("MemoryMax=1536M", usual)


class ThirdReadSelftest(unittest.TestCase):
    """F10 (1) of the third read: the self-test's processor check, its bounds tested. A job with every thread busy for
    4 s passes with at least half the share its limit allows (half the threads for 4 s) and at most a quarter over it,
    plus half a second; short of that bound, the result says whether the machine was busy (the load average at or
    above half the threads before the check), and the check fails either way."""

    def test_F10_the_check_needs_half_the_share_and_at_most_a_quarter_over_it(self):
        """Errors on the eighth tree, which had no share_check (AttributeError): the bound was in the self-test alone,
        with no test."""
        for used, ok in ((8.0, True), (7.9, False), (12.0, True), (20.5, True), (20.6, False), (None, False)):
            with self.subTest(used=used):
                passed, facts = turnstile.share_check(used, 8, 0.0)
                self.assertIs(passed, ok)
                self.assertEqual((facts["allowed_cpu_seconds"], facts["least_cpu_seconds"]), (16.0, 8.0))

    def test_F10_a_job_short_of_its_share_on_a_busy_machine_says_so(self):
        """Errors on the eighth tree, which had no share_check (AttributeError) and did not tell a busy machine from a
        stalled job."""
        for used, load, busy in ((5.0, 4.0, True), (5.0, 3.9, False), (5.0, None, False), (12.0, 30.0, False)):
            with self.subTest(used=used, load=load):
                passed, facts = turnstile.share_check(used, 8, load)
                self.assertIs(passed, used == 12.0)
                self.assertEqual(facts["load_average"], load)
                self.assertEqual("the machine was busy" in facts.get("note", ""), busy)


class ThirdReadWindows(unittest.TestCase):
    """F11 (3) of the third read: once the job object counts no process, no stop uses Turnstile's handle to it, which
    the wait has closed."""
    setUp = WindowsLayer.setUp

    def test_F11_no_stop_uses_the_job_s_handle_once_the_wait_has_closed_it(self):
        """Fails on the eighth tree, whose kill after the wait goes to the closed handle."""
        self.k.jobs["Local\\j"] = {"set": {}, "assigned": 1}
        counts = iter([1, 0])
        self.k.active = lambda: next(counts)
        held, record, child = {}, {"job": "Local\\j", "id": "j", "owner": "t"}, mock.Mock(pid=4242)
        with mock.patch.object(turnstile.time, "sleep"), mock.patch.object(turnstile, "log"), \
                contextlib.redirect_stderr(io.StringIO()):
            turnstile.wait_for_job(record, held)
            self.assertEqual(self.k.calls[-1][0], "CloseHandle")
            closed = len(self.k.calls)
            turnstile.stop_job(child, record, turnstile.KILL, held)
            turnstile.stop_job(child, record, turnstile.STOP, held)
        self.assertEqual(self.k.calls[closed:], [])
        child.kill.assert_not_called()


class ThirdReadHygiene(unittest.TestCase):
    """F11 (2) of the third read: step_result checks a result's peak use once."""

    def test_F11_step_result_checks_the_peak_once(self):
        """Fails on the eighth tree, which checks it twice."""
        import inspect
        self.assertEqual(inspect.getsource(turnstile.step_result).count('whole(done["peak_bytes"])'), 1)


class ThirdReadSearch(unittest.TestCase):
    """F08 (1) and (2) of the third read, Windows' own search for a program (windows_finds): a name that ends with a
    period is looked for as it is, on every Python (before 3.14 pathlib gives such a name no suffix, so .exe was
    added), and a place that cannot be read is passed over, not a traceback. Both showed under Python 3.12, which
    GitHub's runners use; these tests run under it too."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.empty = self.tmp / "empty"
        self.empty.mkdir()

    def finds(self, name, *path):
        """windows_finds with PATH these folders and every other place it looks in empty."""
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(str(p) for p in path), "SystemRoot": str(self.empty)}), \
                mock.patch.object(pathlib.Path, "cwd", return_value=self.empty), \
                mock.patch.object(turnstile.sys, "executable", str(self.empty / "python.exe")):
            return turnstile.windows_finds(name)

    def test_F08_a_name_that_ends_with_a_period_gets_no_exe(self):
        """Fails on the ninth tree under Python 3.12, whose pathlib gives 'tool.' no suffix, so the search looks for
        'tool..exe' (3.13 not tried); passes there under 3.14 and later."""
        dot, exe = self.tmp / "dot", self.tmp / "exe"
        dot.mkdir()
        exe.mkdir()
        (dot / "tool.").write_bytes(b"MZ")
        (exe / "tool..exe").write_bytes(b"MZ")
        self.assertTrue(self.finds("tool.", dot))
        self.assertFalse(self.finds("tool.", exe))
        self.assertTrue(self.finds(str(dot / "tool.")))  # a name with a folder
        self.assertFalse(self.finds(str(exe / "tool.")))

    def test_F08_a_place_that_cannot_be_read_is_passed_over(self):
        """Errors on the ninth tree under every Python: the error of is_file is not caught, so it reaches this test, as
        it would reach main as a traceback."""
        found, refused, real = self.tmp / "found", self.tmp / "refused", pathlib.Path.is_file
        found.mkdir()
        (found / "tool.exe").write_bytes(b"MZ")
        for error in (PermissionError(13, "synthetic: denied"), OSError(36, "synthetic: name too long"),
                      ValueError("synthetic: embedded null byte")):
            def is_file(path, error=error):
                if refused in path.parents:
                    raise error
                return real(path)

            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(pathlib.Path, "is_file", autospec=True, side_effect=is_file):
                self.assertTrue(self.finds("tool", refused, found))
                self.assertFalse(self.finds("tool", refused))
                self.assertFalse(self.finds(str(refused / "tool.exe")))

    @unittest.skipIf(WINDOWS or os.geteuid() == 0, "a folder with mode 000 stops only a user who is not root, on POSIX")
    def test_F08_a_folder_that_cannot_be_searched_and_a_name_too_long_are_passed_over(self):
        """Errors on the ninth tree under Python 3.12, whose is_file raises PermissionError and OSError (errno 36) for
        these, which reach this test uncaught; passes there under 3.14 and later, whose is_file gives False."""
        shut, found = self.tmp / "shut", self.tmp / "found"
        shut.mkdir()
        found.mkdir()
        (found / "tool.exe").write_bytes(b"MZ")
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o700)
        with self.subTest(case="a folder that cannot be searched, then one that has it"):
            self.assertTrue(self.finds("tool", shut, found))
        with self.subTest(case="a folder that cannot be searched alone"):
            self.assertFalse(self.finds("tool", shut))
        with self.subTest(case="a name of 300 characters"):
            self.assertFalse(self.finds("x" * 300, found))


class FourthReadSignals(unittest.TestCase):
    """F02 of the fourth read: when a session's membership cannot be read whole, a stop or a continue still reaches the
    processes that can be read (signal_session, which says how many a signal reached); the wait continues, at each
    reading, each member it has not continued yet, and keeps the members of a reading it could not read whole near, so
    one of them that hides later still keeps the grant; and the recovery says it continued a session only once a signal
    reached one of its processes."""

    def setUp(self):
        self.lib = FakeLibSystem()
        self.lib.processes[103] = {"sid": 101, "ticks": 0, "footprint": 0, "start": (1_700_000_002, 0), "ppid": 102}
        self.rd = turnstile.MacReader(self.lib)
        self.hidden = {103}  # a child of 102 whose session getsid cannot read
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def getsid(self, pid):
        if pid in self.hidden:
            raise PermissionError(1, "synthetic: not ours to read")
        if pid not in self.lib.processes:
            raise ProcessLookupError(pid)
        return self.lib.processes[pid]["sid"]

    def layer(self, stack):
        """The macOS layer with these readers; returns os.kill's mock."""
        for patch in (mock.patch.object(turnstile, "reader", return_value=self.rd), mock.patch.object(turnstile, "SYSTEM", "macos"),
                      mock.patch.object(turnstile, "LAYER", "session"), mock.patch.object(turnstile, "STATE", self.tmp),
                      mock.patch.object(turnstile.os, "getsid", create=True, side_effect=self.getsid)):
            stack.enter_context(patch)
        return stack.enter_context(mock.patch.object(turnstile.os, "kill"))

    def wait(self, sleep):
        """wait_for_job for session 101; sleep is time.sleep's side effect. Returns os.kill's mock."""
        record = {"id": "r", "owner": "test", "session": 101, "child_pid": 101, "child_started": "s"}
        with contextlib.ExitStack() as stack:
            kill = self.layer(stack)
            for patch in (mock.patch.object(turnstile, "alive", return_value=False),
                          mock.patch.object(turnstile, "proc_start", return_value="s"),
                          mock.patch.object(turnstile.time, "sleep", side_effect=sleep)):
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            turnstile.wait_for_job(record, {})
        return kill

    @unittest.skipIf(WINDOWS, "the macOS layer's signals")
    def test_F02_a_stop_reaches_the_members_that_can_be_read(self):
        """Fails on the ninth tree, which sends nothing while one member cannot be read."""
        with contextlib.ExitStack() as stack:
            kill = self.layer(stack)
            reached = turnstile.signal_session(101, signal.SIGTERM)
        self.assertEqual(kill.call_args_list, [mock.call(101, signal.SIGCONT), mock.call(101, signal.SIGTERM),
                                               mock.call(102, signal.SIGCONT), mock.call(102, signal.SIGTERM)])
        self.assertEqual(reached, 2)

    @unittest.skipIf(WINDOWS, "the macOS layer's signals")
    def test_F02_signal_session_counts_the_processes_a_signal_reached(self):
        """Errors on the ninth tree, whose signal_session takes no members (TypeError)."""
        def kill(pid, _signum):
            if pid == 102:
                raise ProcessLookupError(pid)
            if pid == 103:
                raise PermissionError(1, "synthetic: not ours")

        with contextlib.ExitStack() as stack:
            sent = self.layer(stack)
            sent.side_effect = kill
            self.assertEqual(turnstile.signal_session(101, signal.SIGTERM, [101, 102, 103]), 1)
            self.assertEqual(turnstile.signal_session(101, signal.SIGCONT, []), 0)
        self.assertEqual([c.args[0] for c in sent.call_args_list], [101, 101, 102, 102, 103, 103])

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F02_the_wait_continues_each_member_once_as_it_can_be_read(self):
        """Fails on the ninth tree, which continued the session once, before its first reading, and so nothing here."""
        naps = iter(range(10))

        def sleep(_seconds):
            n = next(naps)
            if n == 0:
                self.hidden = set()  # from the second reading on, 103 can be read
            elif n == 1:
                for pid in (101, 102, 103):  # then the session ends
                    del self.lib.processes[pid]
            elif n > 3:
                raise RuntimeError("still waiting")

        kill = self.wait(sleep)
        self.assertEqual(kill.call_args_list, [mock.call(101, signal.SIGCONT), mock.call(102, signal.SIGCONT),
                                               mock.call(103, signal.SIGCONT)])

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F02_a_member_read_while_the_session_could_not_be_read_whole_keeps_the_grant(self):
        """Fails on the ninth tree, whose wait kept only its last whole reading near and so let 102 go."""
        naps = iter(range(10))

        def sleep(_seconds):
            n = next(naps)
            if n == 0:
                del self.lib.processes[101]  # the step has gone
                self.lib.processes[102]["ppid"] = 1  # 102 given to the system's first process
                self.hidden = {102, 103}  # from the second reading on, 102 cannot be read either
            elif n > 4:
                raise RuntimeError("still waiting")

        with self.assertRaisesRegex(RuntimeError, "still waiting"):
            self.wait(sleep)

    @unittest.skipIf(WINDOWS, "the macOS layer")
    def test_F02_the_recovery_says_it_continued_a_session_only_once_a_signal_reached_it(self):
        """Fails on the ninth tree, which marks the session continued, and says so, though no signal reached it."""
        session = 987654
        self.addCleanup(turnstile._continued.discard, session)
        record = {"id": "r", "owner": "t", "pid": 4241, "pid_started": "x", "session": session, "child_pid": session,
                  "child_started": "y"}
        with mock.patch.object(turnstile, "LAYER", "session"), mock.patch.object(turnstile, "running", return_value=False), \
                mock.patch.object(turnstile, "alive", return_value=False), \
                mock.patch.object(turnstile, "session_alive", return_value=True), \
                mock.patch.object(turnstile, "signal_session", side_effect=[0, 0, 2, 1]) as sent, \
                mock.patch.object(turnstile, "note"), mock.patch.object(turnstile, "say") as said:
            for _ in range(2):
                turnstile.recover_stopped(record)
            said.assert_not_called()
            for _ in range(2):
                turnstile.recover_stopped(record)
        said.assert_called_once()
        self.assertEqual(sent.call_count, 4)


class FourthReadRecords(unittest.TestCase):
    """F03 of the fourth read, and two more of its kind: a record or a ticket names a pid only within the range of the
    system's type for one (2**31 - 1; on Windows 2**32 - 1), a child_pid counts only when it is a pid, a count or a cap
    only when it is a finite number at or above 0, and a scope or a Windows job name that cannot be asked about keeps
    the grant; status never fails on any of them."""
    dead = 2 ** 31 - 1  # a pid no process has here (Linux's pid_max is at most 2**22; macOS's is lower)

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def status(self, gpu=None) -> str:
        """SecondReadState.status, with GPU memory readable when gpu is given."""
        gpu = gpu or {"total": None, "used": None, "free": None, "procs": []}
        with mock.patch.object(turnstile, "STATE", self.tmp), mock.patch.object(turnstile, "config", return_value={"windows": []}), \
                mock.patch.object(turnstile, "gpu_memory", return_value=gpu), \
                mock.patch.object(turnstile, "available_gib", return_value=10.0), \
                mock.patch.object(turnstile, "reserved_running", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(turnstile.cmd_status(None), 0)
        return out.getvalue()

    def write(self, where, record):
        (self.tmp / where).parent.mkdir(parents=True, exist_ok=True)
        (self.tmp / where).write_text(json.dumps(record))

    def test_F03_a_pid_beyond_the_range_of_the_system_s_type_is_not_a_pid(self):
        """Fails on the ninth tree, which takes any whole number above 0."""
        for system, top in (("linux", 2 ** 31 - 1), ("macos", 2 ** 31 - 1), ("windows", 2 ** 32 - 1)):
            with self.subTest(system=system), mock.patch.object(turnstile, "SYSTEM", system):
                self.assertTrue(turnstile.is_pid(top))
                self.assertFalse(turnstile.is_pid(top + 1))
                self.assertFalse(turnstile.is_pid(10 ** 20))

    def test_F03_status_never_fails_on_a_pid_beyond_that_range(self):
        """Errors on the ninth tree: os.kill raises OverflowError for the holder's pid (and, behind it, for a slot's
        child_pid and session)."""
        self.write("holder.json", {"pid": 10 ** 20, "owner": "x"})
        self.write("slots/normal-0.json", {"pid": self.dead, "child_pid": 10 ** 20, "session": 10 ** 20, "owner": "y"})
        self.write("queue/t.json", {"id": "t", "owner": "o", "class": "other", "project": None, "mem_mib": 1,
                                    "max_minutes": 1, "pid": 10 ** 20, "enqueued_at": "2026-11-18T00:00:00"})
        out = self.status()
        self.assertIn("GPU: the holder record cannot be read", out)
        self.assertIn("Waiting: 0", out)
        self.assertIn("Worker slots (normal): 0 of", out)
        self.assertFalse(turnstile.running(10 ** 20))
        self.assertIsNone(turnstile.job_session({"session": 10 ** 20, "child_pid": 10 ** 20}))

    def test_F03_status_never_fails_on_a_child_pid_that_is_not_a_pid(self):
        """Errors on the ninth tree: a TypeError for a list in the set of the holder's pids, or in os.kill for a slot
        whose launcher has gone, and a ValueError for a NUL in the path of the memory group's file. "self" would have
        read Turnstile's own memory group as the job's."""
        base = self.tmp
        for i, child in enumerate(([1], "a\x00b", {"x": 1}, 10 ** 20, True, "self")):
            with self.subTest(child_pid=child):
                self.tmp = base / f"case{i}"
                self.write("holder.json", {"pid": os.getpid(), "child_pid": child, "owner": "x"})
                self.write("slots/normal-0.json", {"pid": self.dead, "child_pid": child, "owner": "y"})
                self.write("capped/z.json", {"pid": os.getpid(), "child_pid": child, "owner": "z", "ram_gib": 1})
                with mock.patch.object(turnstile, "LAYER", "linux"):  # where ram_now_gib reads the memory group
                    out = self.status(gpu={"total": 1, "used": 0, "free": 1, "procs": [{"pid": 5, "name": "p", "mib": 1}]})
                self.assertIn("Worker slots (normal): 0 of", out)  # the slot's launcher and child have gone
                with mock.patch.object(turnstile, "LAYER", "linux"), \
                        mock.patch.object(turnstile, "cgroup_of", return_value=None) as group:
                    self.assertIsNone(turnstile.ram_now_gib(child))
                group.assert_not_called()
        self.tmp = base  # the folder setUp's clean-up removes

    def test_F03_a_memory_group_file_that_is_not_utf_8_gives_no_group(self):
        """Errors on the ninth tree: the UnicodeDecodeError, a ValueError, reaches this test from cgroup_of."""
        bad = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "synthetic: not UTF-8")
        with mock.patch.object(pathlib.Path, "read_text", side_effect=bad):
            self.assertIsNone(turnstile.cgroup_of(os.getpid()))

    def test_F03_a_count_or_a_cap_is_a_finite_number_at_or_above_0(self):
        """Fails on the ninth tree, which takes -1, NaN and infinity; errors there for a cap too large for a float,
        whose OverflowError reaches this test from status."""
        for x, ok in ((0, True), (1.5, True), (-1, False), (-0.5, False), (float("nan"), False), (float("inf"), False),
                      (10 ** 400, False), (True, False), ("1", False)):
            with self.subTest(x=x):
                self.assertIs(turnstile.is_number(x), ok)
        for x, ok in ((3, True), (3.0, False), (-3, False)):
            with self.subTest(x=x, whole=True):
                self.assertIs(turnstile.is_number(x, whole=True), ok)
        base = self.tmp
        for i, cap in enumerate((-1, float("nan"), float("inf"), 10 ** 400)):
            with self.subTest(ram_gib=cap):
                self.tmp = base / f"case{i}"
                self.write("capped/z.json", {"pid": os.getpid(), "owner": "z", "ram_gib": cap})
                self.write("queue/t.json", {"id": "t", "owner": "o", "class": "other", "project": None, "mem_mib": 1,
                                            "max_minutes": cap, "pid": os.getpid(), "enqueued_at": "2026-11-18T00:00:00"})
                out = self.status()
                self.assertIn("Capped jobs without GPU: 1\n  z since unknown\n", out)  # no RAM figure
                self.assertIn("Waiting: 0", out)
        self.tmp = base

    def test_F03_a_scope_or_a_job_name_that_cannot_be_asked_about_keeps_the_grant(self):
        """Errors on the ninth tree: a ValueError from subprocess for the NUL in the scope's name, and a TypeError from
        the fake kernel32 for a job name that is a list (ctypes would refuse it too); for a number it answers 0, so the
        ninth tree took such a job for ended."""
        with self.subTest(scope="a NUL in its name"):
            self.assertTrue(turnstile.job_alive({"pid": self.dead, "scope": "turnstile-cap-\x00"}))
        with mock.patch.object(turnstile, "SYSTEM", "windows"), \
                mock.patch.dict(turnstile._layers, {"win32": turnstile.Win32(FakeKernel32())}):
            for name in (5, ["Local\\x"]):
                with self.subTest(job=name):
                    self.assertIsNone(turnstile.job_count(name))
                    self.assertTrue(turnstile.job_alive({"pid": self.dead, "job": name}))
        with self.subTest(status="a holder whose scope has a NUL in its name"):
            self.write("holder.json", {"pid": self.dead, "scope": "turnstile-run-\x00", "owner": "x"})
            self.assertIn("GPU: running x", self.status())


class FourthReadWindows(unittest.TestCase):
    """n08 of the fourth read (the third read's F11 (3) again): on Windows a stop and the end of the wait take one lock,
    so a kill under way when the wait finds the job object empty finishes before the wait closes its handle, and a stop
    after that sends nothing. The lock is re-entrant: a stop from a signal handler, which runs in the main thread,
    never waits for that thread."""
    setUp = WindowsLayer.setUp

    def job(self):
        self.k.jobs["Local\\j"] = {"set": {}, "assigned": 1}
        self.k.active = lambda: 0  # every process of the job has ended
        return {"job": self.w.open_job("Local\\j")}, {"job": "Local\\j", "id": "j", "owner": "t"}, mock.Mock(pid=4242)

    def test_n08_a_kill_under_way_when_the_wait_ends_finishes_before_the_handle_is_closed(self):
        """Fails on the ninth tree, whose wait closes the handle while the kill still holds it."""
        held, record, child = self.job()
        inside, go, open_then = threading.Event(), threading.Event(), []

        def on_terminate(_code):
            inside.set()
            go.wait(10)
            open_then.append(held["job"] in self.k.handles)  # the handle still open as the kill uses it

        self.k.on_terminate = on_terminate
        with mock.patch.object(turnstile, "log"), contextlib.redirect_stderr(io.StringIO()):
            kill = threading.Thread(target=turnstile.stop_job, args=(child, record, turnstile.KILL, held), daemon=True)
            kill.start()
            self.assertTrue(inside.wait(10))
            wait = threading.Thread(target=turnstile.wait_for_job, args=(record, held), daemon=True)
            wait.start()
            wait.join(0.5)  # the ninth tree closes the handle here, under the kill
            go.set()
            kill.join(10)
            wait.join(10)
        self.assertFalse(kill.is_alive() or wait.is_alive())
        self.assertEqual(open_then, [True])
        names = [name for name, _args in self.k.calls]
        self.assertLess(names.index("TerminateJobObject"), names.index("CloseHandle"))

    def test_n08_a_kill_that_starts_after_the_wait_s_last_count_still_finishes_first(self):
        """Fails on the ninth tree, whose wait closes the handle while the kill still holds it."""
        held, record, child = self.job()
        counted, go_wait, inside, go_kill = (threading.Event() for _ in range(4))
        open_then = []

        def active():
            counted.set()  # the wait has read the count, 0, and has not yet marked the job ended
            go_wait.wait(10)
            return 0

        def on_terminate(_code):
            inside.set()
            go_kill.wait(10)
            open_then.append(held["job"] in self.k.handles)

        self.k.active, self.k.on_terminate = active, on_terminate
        with mock.patch.object(turnstile, "log"), contextlib.redirect_stderr(io.StringIO()):
            wait = threading.Thread(target=turnstile.wait_for_job, args=(record, held), daemon=True)
            wait.start()
            self.assertTrue(counted.wait(10))
            kill = threading.Thread(target=turnstile.stop_job, args=(child, record, turnstile.KILL, held), daemon=True)
            kill.start()
            self.assertTrue(inside.wait(10))
            go_wait.set()
            wait.join(0.5)  # the ninth tree closes the handle here, under the kill
            go_kill.set()
            kill.join(10)
            wait.join(10)
        self.assertFalse(kill.is_alive() or wait.is_alive())
        self.assertEqual(open_then, [True])

    def test_n08_a_stop_and_the_wait_never_open_two_handles_at_once(self):
        """Fails on the ninth tree, where the wait opens a handle while the kill is opening one, and one stays open."""
        _held, record, child = self.job()
        held, opened, inside, go = {}, [], threading.Event(), threading.Event()
        open_job = self.k.OpenJobObjectW

        def slow_open(access, inherit, name):
            if not opened:  # the kill's, first: it waits here while the wait starts
                opened.append(name)
                inside.set()
                go.wait(10)
            return open_job(access, inherit, name)

        self.k.OpenJobObjectW = slow_open
        with mock.patch.object(turnstile, "log"), contextlib.redirect_stderr(io.StringIO()):
            kill = threading.Thread(target=turnstile.stop_job, args=(child, record, turnstile.KILL, held), daemon=True)
            kill.start()
            self.assertTrue(inside.wait(10))
            wait = threading.Thread(target=turnstile.wait_for_job, args=(record, held), daemon=True)
            wait.start()
            wait.join(0.5)
            go.set()
            kill.join(10)
            wait.join(10)
        self.assertFalse(kill.is_alive() or wait.is_alive())
        self.assertEqual([h for h, (kind, _what) in self.k.handles.items() if kind == "job"], [_held["job"]])

    def test_n08_a_stop_from_the_waiting_thread_does_not_wait_for_itself(self):
        """Passes on the ninth tree, which had no lock to wait for; it guards the lock's re-entry."""
        held, record, child = self.job()
        close = self.k.CloseHandle

        def close_then_stop(h):
            if h == held["job"]:
                turnstile.stop_job(child, record, turnstile.KILL, held)  # as a signal handler would, in this thread
            return close(h)

        self.k.CloseHandle = close_then_stop
        with mock.patch.object(turnstile, "log"), contextlib.redirect_stderr(io.StringIO()):
            wait = threading.Thread(target=turnstile.wait_for_job, args=(record, held), daemon=True)
            wait.start()
            wait.join(10)
        self.assertFalse(wait.is_alive())
        self.assertNotIn("TerminateJobObject", [name for name, _args in self.k.calls])
        child.kill.assert_not_called()


class FourthReadCoverage(unittest.TestCase):
    """n10 of the fourth read: tests for changed lines it found with no mutant: the self-test's load average, the /proc
    reader's process that ends while it is read, and the owner and project of the running job in status."""

    def test_n10_the_self_test_reads_the_one_minute_load_average(self):
        """Errors on the ninth tree, which read it inside the self-test, with no function to test (AttributeError)."""
        with mock.patch.object(turnstile.os, "getloadavg", create=True, return_value=(1.234, 5.0, 6.0)):
            self.assertEqual(turnstile.load_average(), 1.23)
        for error in (OSError("synthetic: no load average"), AttributeError("synthetic: none on Windows")):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(turnstile.os, "getloadavg", create=True, side_effect=error):
                self.assertIsNone(turnstile.load_average())

    @unittest.skipUnless(LINUX, "the /proc readers")
    def test_n10_a_process_that_ends_while_it_is_read_is_left_out(self):
        """Passes on the ninth tree: it closes a gap in the tests, where this branch had no mutant."""
        me, session, real_read, real_getsid = os.getpid(), os.getsid(0), pathlib.Path.read_text, os.getsid

        def read(path, *args, **kwargs):
            if str(path) == f"/proc/{me}/stat":
                raise PermissionError(13, "synthetic: hidepid")
            return real_read(path, *args, **kwargs)

        def getsid(pid):
            if pid == me:
                raise ProcessLookupError(pid)  # it ended between the two readings
            return real_getsid(pid)

        with mock.patch.object(pathlib.Path, "read_text", autospec=True, side_effect=read), \
                mock.patch.object(turnstile.os, "getsid", side_effect=getsid):
            self.assertNotIn(me, turnstile.ProcReader().members(session, {me}))

    def test_n10_status_names_the_owner_and_the_project_of_the_running_job(self):
        """Passes on the ninth tree: it closes a gap in the tests."""
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        holder = {"pid": os.getpid(), "owner": "alice", "class": "research", "project": "atlas", "started_at": "then",
                  "expected_finish": "later"}
        (tmp / "hold.json").write_text(json.dumps({"since": "now"}))
        case = FourthReadRecords()
        case.tmp = tmp
        for record, running in ((holder, "GPU: running alice (research, atlas), started then, expected to finish by later"),
                                ({**holder, "project": None}, "GPU: running alice (research), started then")):
            with self.subTest(project=record["project"]):
                (tmp / "holder.json").write_text(json.dumps(record))
                out = case.status()
                self.assertIn("Owner's hold: on since now; not ready yet, alice is still running", out)
                self.assertIn(running, out)


class CtypesKernel32(FakeKernel32):
    """FakeKernel32 whose OpenJobObjectW is a real ctypes function, with the argument types turnstile's KERNEL32 table
    gives it, so a job name reaches it as ctypes passes a name to Windows: a str with a NUL in it arrives cut at the
    NUL, and nothing is raised. The names it was given are in `given`."""

    def __init__(self):
        super().__init__()
        restype, argtypes = turnstile.KERNEL32["OpenJobObjectW"]
        self.given = []

        def open_job(access, inherit, name):
            self.given.append(name)
            return FakeKernel32.OpenJobObjectW(self, access, inherit, name)

        self.OpenJobObjectW = ctypes.CFUNCTYPE(restype, *argtypes)(open_job)  # kept here, so it lives as the fake does


class FifthReadRecords(unittest.TestCase):
    """F01 of the fifth read: a record's Windows job name with a NUL in it cannot be asked about, so the job keeps its
    grant, as one whose name is not text does. ctypes would pass such a name to Windows cut at the NUL, raising
    nothing, so the job named by the part before the NUL would be counted instead: none, or another job's processes."""
    dead = FourthReadRecords.dead

    def setUp(self):
        self.k = CtypesKernel32()
        for patch in (mock.patch.object(turnstile, "SYSTEM", "windows"),
                      mock.patch.dict(turnstile._layers, {"win32": turnstile.Win32(self.k)})):
            patch.start()
            self.addCleanup(patch.stop)

    def test_F01_the_fake_passes_a_name_as_ctypes_does(self):
        """Passes on the tenth tree: it checks the fake that the tests below rely on."""
        self.k.jobs["Local\\turnstile-1"] = {"set": {}, "assigned": 0}
        self.k.active = lambda: 2
        self.assertEqual(turnstile.win32().job_count("Local\\turnstile-1\x00x"), 2)
        self.assertEqual(turnstile.win32().job_count("\x00"), 0)
        self.assertEqual(self.k.given, ["Local\\turnstile-1", ""])

    def test_F01_a_job_name_with_a_nul_keeps_the_grant_when_no_job_has_the_shorter_name(self):
        """Fails on the tenth tree, which passed the name on: no job has the shorter name, so the count was 0 and the
        job was taken for ended."""
        for name in ("Local\\turnstile-1\x00x", "Local\\turnstile-1\x00", "\x00"):
            with self.subTest(job=name):
                self.assertIsNone(turnstile.job_count(name))
                self.assertTrue(turnstile.job_alive({"pid": self.dead, "job": name}))
        self.assertEqual(self.k.given, [])  # never passed on

    def test_F01_a_job_name_with_a_nul_is_not_counted_as_the_job_of_the_shorter_name(self):
        """Fails on the tenth tree, which counted the processes of the job named by the part before the NUL."""
        self.k.jobs["Local\\turnstile-1"] = {"set": {}, "assigned": 0}
        self.assertIsNone(turnstile.job_count("Local\\turnstile-1\x00x"))
        self.assertEqual(self.k.given, [])

    def test_F01_a_whole_name_is_still_counted(self):
        """Passes on the tenth tree: a guard."""
        self.k.jobs["Local\\turnstile-2"] = {"set": {}, "assigned": 0}
        self.k.active = lambda: 3
        self.assertEqual(turnstile.job_count("Local\\turnstile-2"), 3)
        self.assertEqual(turnstile.job_count("Local\\turnstile-3"), 0)  # no such job: it has gone
        self.assertFalse(turnstile.job_alive({"pid": self.dead, "job": "Local\\turnstile-3"}))
        self.assertEqual(self.k.given, ["Local\\turnstile-2", "Local\\turnstile-3", "Local\\turnstile-3"])


class FifthReadCommands(unittest.TestCase):
    """F02 of the fifth read, and two more of its kind: run, cap and worker refuse, with 2 and before anything is
    queued, a --max that is not a number of minutes above 0 and at most the longest wait the overrun timer can make
    (threading.TIMEOUT_MAX, in seconds), and run refuses a --mem that a ticket cannot hold (a whole number, 0 or more,
    within a float's range). NaN and infinity passed the tenth tree's check; so did a finite maximum too large, which
    failed the same way later."""
    COMMANDS = (["run", "--class", "other", "--mem", "1"], ["cap"], ["worker", "--kind", "normal"],
                ["worker", "--kind", "short"])

    def main(self, *args):
        """main with the commands' own functions replaced: its exit status, its standard error, and which ran."""
        ran, err = [], io.StringIO()
        fakes = {f"cmd_{name}": (lambda _a, name=name: ran.append(name) or 0) for name in ("run", "cap", "worker")}
        with mock.patch.multiple(turnstile, **fakes), contextlib.redirect_stderr(err):
            try:
                code = turnstile.main([*args, "--owner", "x", "--", sys.executable])
            except SystemExit as stop:
                code = stop.code
        return code, err.getvalue(), ran

    def test_F02_a_max_that_is_not_a_number_of_minutes_above_0_is_refused(self):
        """Fails on the tenth tree for nan, inf and 1e10, which pass its check (a.max <= 0); for 0 and -1 a guard."""
        for command in self.COMMANDS:
            for value in ("nan", "inf", "1e10", "0", "-1"):
                with self.subTest(command=" ".join(command[:3]), max=value):
                    code, err, ran = self.main(*command, "--max", value)
                    self.assertEqual((code, ran), (2, []))
                    self.assertIn("--max must be", err)

    def test_F02_the_longest_max_is_the_longest_wait_the_overrun_timer_can_make(self):
        """Fails on the tenth tree, which took any number above 0, so a run declared for longer started with an
        overrun timer whose thread failed. 4294967 s is Windows' threading.TIMEOUT_MAX in CPython's source (about 49.7
        days); not tried on Windows."""
        for timeout_max in (threading.TIMEOUT_MAX, 4294967.0):
            top = timeout_max / 60
            with mock.patch.object(turnstile.threading, "TIMEOUT_MAX", timeout_max):
                for command in self.COMMANDS[:3]:
                    with self.subTest(timeout_max=timeout_max, command=command[0]):
                        self.assertEqual(self.main(*command, "--max", repr(top))[::2], (0, [command[0]]))
                        code, err, ran = self.main(*command, "--max", repr(top * (1 + 1e-9)))
                        self.assertEqual((code, ran), (2, []))
                        self.assertIn(f"at most {int(top)}", err)

    def test_F02_a_mem_that_a_ticket_cannot_hold_is_refused(self):
        """Fails on the tenth tree for 10**309, which it queued in a ticket that tickets() passes over, so status and
        the waiting jobs did not see the job; for 0, 1 and -1 a guard."""
        for mem, ok in (("0", True), ("1", True), ("1" + "0" * 309, False), ("-1", False)):
            with self.subTest(mem="10**309" if len(mem) > 300 else mem):
                code, err, ran = self.main("run", "--class", "other", "--mem", mem, "--max", "1")
                self.assertEqual((code, ran), (0, ["run"]) if ok else (2, []))
                if not ok:
                    self.assertIn("--mem", err)


class FifthReadCoverage(unittest.TestCase):
    """n09 of the fifth read: a test for lines it found that no mutant changed, status's line for each slot in use."""

    def test_n09_status_names_each_slot_s_id_owner_and_start(self):
        """Passes on the tenth tree: it closes a gap in the tests."""
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        case = FourthReadRecords()
        case.tmp = tmp
        case.write("slots/normal-0.json", {"pid": os.getpid(), "id": "j1", "owner": "bob", "started_at": "then"})
        case.write("slots/short-0.json", {"pid": os.getpid(), "owner": "eve"})  # a missing field is unknown
        out = case.status()
        self.assertIn("Worker slots (normal): 1 of 6 in use\n  j1: bob since then\n", out)
        self.assertIn("Worker slots (short): 1 of 2 in use\n  unknown: eve since unknown", out)


class SixthReadRecords(unittest.TestCase):
    """n05-3 of the sixth read, and more of its kind: a record's memory-group name (scope) or Windows job name that is
    empty or false ('', 0, False), which Turnstile never writes, is a damaged record's name, one that cannot be asked
    about, so the job keeps its grant; so is a scope that is not text (a number, true, a list), which the eleventh tree
    passed to systemctl as text ("5.scope", "True.scope"): for a number or true, the name of a unit that does not
    exist, which systemd calls inactive. Only None means no memory group, or no job object. systemd's answer is faked
    here (inactive, as for a unit that does not exist, unless a test gives another), since the sandbox has no user
    manager."""
    dead = FourthReadRecords.dead
    EMPTY = ("", 0, False)
    NOT_TEXT = (5, True, ["turnstile-cap-1"], {"unit": "turnstile-cap-1"})

    @contextlib.contextmanager
    def systemd(self, answer="inactive"):
        """subprocess.run replaced while it is open: each call answers `answer` on stdout, as systemctl is-active
        does; the calls are listed in what it yields."""
        asked = []

        def run(args, *_rest, **_kw):
            asked.append(list(args))
            return subprocess.CompletedProcess(args, 0 if answer == "active" else 3, answer + "\n", "")

        with mock.patch.object(turnstile.subprocess, "run", side_effect=run):
            yield asked

    def windows(self):
        """SYSTEM patched to windows, with FifthReadRecords' fake kernel32 (names pass through ctypes); returns it."""
        k = CtypesKernel32()
        for patch in (mock.patch.object(turnstile, "SYSTEM", "windows"),
                      mock.patch.dict(turnstile._layers, {"win32": turnstile.Win32(k)})):
            patch.start()
            self.addCleanup(patch.stop)
        return k

    def state(self):
        """A FourthReadRecords case whose state folder is a new one (its write and status helpers)."""
        case = FourthReadRecords()
        case.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(case.tmp, ignore_errors=True))
        return case

    def test_n05_an_empty_or_false_scope_keeps_the_grant(self):
        """Fails on the eleventh tree, which took an empty or false name for no memory group, so the job for ended."""
        for scope in self.EMPTY:
            with self.subTest(scope=scope), self.systemd() as asked:
                self.assertEqual(turnstile.scope_state(scope), "unknown")
                self.assertTrue(turnstile.job_alive({"pid": self.dead, "scope": scope}))
                self.assertEqual(asked, [])  # never passed on

    def test_n05_a_scope_that_is_not_text_is_not_asked_about(self):
        """Fails on the eleventh tree, which asked systemctl about such a name made text. For 5 and True that names a
        unit that does not exist ("5.scope"), which systemd calls inactive, so the job was taken for ended; systemd
        refuses the name a list or a dict makes, so that grant was kept. The fake answers inactive for each; nothing is
        asked now."""
        for scope in self.NOT_TEXT:
            with self.subTest(scope=scope), self.systemd() as asked:
                self.assertEqual(turnstile.scope_state(scope), "unknown")
                self.assertTrue(turnstile.job_alive({"pid": self.dead, "scope": scope}))
                self.assertEqual(asked, [])

    def test_n05_an_empty_or_false_job_name_keeps_the_grant(self):
        """Fails on the eleventh tree, which took an empty or false job name for no job object, so the job for
        ended, and passed an empty name to OpenJobObjectW, whose answer (here: no such job, 0) took it for ended too."""
        k = self.windows()
        for name in self.EMPTY:
            with self.subTest(job=name):
                self.assertIsNone(turnstile.job_count(name))
                self.assertTrue(turnstile.job_alive({"pid": self.dead, "job": name}))
        self.assertEqual(k.given, [])  # never passed on

    def test_n05_status_keeps_such_a_record_s_gpu_job_slot_and_capped_job(self):
        """Fails on the eleventh tree, whose status showed no GPU job, the slot free and no capped job."""
        for scope in ("", 0, False, 5):
            with self.subTest(scope=scope), self.systemd():
                case = self.state()
                rec = {"pid": self.dead, "scope": scope, "owner": "x", "id": "j1", "started_at": "then"}
                for where in ("holder.json", "slots/normal-0.json", "capped/c.json"):
                    case.write(where, rec)
                out = case.status()
                self.assertIn("GPU: running x", out)
                self.assertIn("Worker slots (normal): 1 of 6 in use\n  j1: x since then", out)
                self.assertIn("Capped jobs without GPU: 1\n  x since then", out)

    def test_n05_take_slot_keeps_a_slot_whose_record_has_such_a_name(self):
        """Fails on the eleventh tree, which gave such a slot to the next worker."""
        for scope in ("", 0, False, 5):
            with self.subTest(scope=scope), self.systemd():
                case = self.state()
                case.write("slots/normal-0.json", {"pid": self.dead, "scope": scope, "owner": "x"})
                with mock.patch.object(turnstile, "STATE", case.tmp):
                    self.assertIsNone(turnstile.take_slot("normal-0"))

    def test_n05_the_hold_names_such_a_job_as_still_running(self):
        """Fails on the eleventh tree, whose hold said that nothing was running."""
        for scope in ("", 0, False, 5):
            with self.subTest(scope=scope), self.systemd():
                case = self.state()
                case.write("holder.json", {"pid": self.dead, "scope": scope, "owner": "x", "expected_finish": "soon"})
                with mock.patch.object(turnstile, "STATE", case.tmp), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(turnstile.cmd_hold(types.SimpleNamespace(note=None)), 0)
                self.assertIn("Still running: x, expected to finish by soon.", out.getvalue())

    def test_n05_none_still_means_no_memory_group_and_no_job_object(self):
        """A guard: the eleventh tree took None for no memory group and no job object too, so a job whose processes
        have ended is taken for ended, and nothing is asked."""
        with self.systemd() as asked:
            self.assertFalse(turnstile.job_alive({"pid": self.dead, "scope": None}))
            self.assertFalse(turnstile.job_alive({"pid": self.dead}))
            self.assertEqual(asked, [])
        k = self.windows()
        self.assertFalse(turnstile.job_alive({"pid": self.dead, "job": None, "scope": None}))
        self.assertEqual(k.given, [])
        case = self.state()
        case.write("slots/normal-0.json", {"pid": self.dead, "scope": None, "owner": "x"})
        with mock.patch.object(turnstile, "STATE", case.tmp):
            lock = turnstile.take_slot("normal-0")
            self.assertIsNotNone(lock)  # the slot is free
            lock.close()

    def test_n05_a_valid_scope_is_still_asked_about(self):
        """A guard: the eleventh tree asked systemd about a scope Turnstile could have written too, and took the job
        for ended once systemd called it inactive, and for running while it is active."""
        for answer, alive in (("inactive", False), ("failed", False), ("active", True)):
            with self.subTest(answer=answer), self.systemd(answer) as asked:
                self.assertEqual(turnstile.job_alive({"pid": self.dead, "scope": "turnstile-cap-1"}), alive)
                self.assertEqual(asked, [["systemctl", "--user", "is-active", "turnstile-cap-1.scope"]])


class SixthReadCommands(unittest.TestCase):
    """n03-1 of the sixth read: the refusal of a --max beyond the top states the top as main compares it, so a --max
    of the number it states is taken."""

    def test_n03_the_refusal_states_the_bound_as_main_compares_it(self):
        """Fails on the eleventh tree, whose message gave the bound cut to whole minutes (153722867 on Linux, up to a
        minute below it). 4294967 s is Windows' threading.TIMEOUT_MAX in CPython's source; not tried on Windows."""
        case = FifthReadCommands()
        for timeout_max in (threading.TIMEOUT_MAX, 4294967.0):
            top = timeout_max / 60
            with self.subTest(timeout_max=timeout_max), \
                    mock.patch.object(turnstile.threading, "TIMEOUT_MAX", timeout_max):
                code, err, ran = case.main("cap", "--max", repr(top * (1 + 1e-9)))
                self.assertEqual((code, ran), (2, []))
                stated = err.split("at most ", 1)[1].split(",", 1)[0]
                self.assertEqual(float(stated), top)
                self.assertEqual(case.main("cap", "--max", stated)[::2], (0, ["cap"]))


class SixthReadWording(unittest.TestCase):
    """n05-1 and n05-2 of the sixth read: the README says what main refuses for --mem, and how status shows a record
    with a damaged name. Whitespace is normalised, so the wrapping of the lines does not count."""
    readme = " ".join((HERE.parent / "README.md").read_text(encoding="utf-8").split())

    def test_n05_the_readme_says_mem_is_within_a_float_s_range(self):
        """Fails on the eleventh tree, whose README left that bound out."""
        self.assertIn("`--mem` is a whole number of MiB, 0 or more, within a float's range.", self.readme)

    def test_n05_the_readme_says_how_status_shows_a_record_with_a_damaged_name(self):
        """Fails on the eleventh tree, whose README said only that status showed such a grant as running."""
        self.assertIn("(a damaged name: an empty one, one that is not text, or one with a NUL in it): until someone "
                      "removes the record, `status` shows such a GPU job as running and such a slot as in use.",
                      self.readme)
        self.assertIn("A capped job holds no grant; `status` lists one whose record names such a group or job object "
                      "among the capped jobs, as one that still runs.", self.readme)


class WaitingRecords(unittest.TestCase):
    """Every system: a job that waits says why in status, through a record of its own, and the record goes with it. On
    Linux this runs the system's own layer and the macOS layer."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        cfg = self.tmp / "turnstile.json"
        # With the cap just short of the whole memory: never free, and not refused as more than the machine has.
        self.reserve = round(turnstile.total_gib() - 1.02, 2)
        cfg.write_text(json.dumps({"normal_slots": 1, "poll_seconds": 0.1, "ram_reserve_gib": self.reserve, "job_ram_gib": 1,
                                   "worker_ram_gib": 1, "memory_groups": False, "windows": []}))
        self.env = {**os.environ, "TURNSTILE_STATE": str(self.tmp / "state"), "TURNSTILE_CONFIG": str(cfg)}

    def test_status_names_why_a_job_waits_and_leaves_it_out_once_it_has_gone(self):
        for layer in ("", "session") if LINUX else ("",):
            env = {**self.env, "TURNSTILE_LAYER": layer, "TURNSTILE_STATE": str(self.tmp / f"state{layer}")}

            def status():
                return subprocess.run([sys.executable, str(TOOL), "status"], env=env, capture_output=True, text=True, timeout=120)

            with self.subTest(layer=layer):
                jobs = [subprocess.Popen([sys.executable, str(TOOL), *route, "--max", "1", "--owner", "w", "--", sys.executable,
                                          "-c", "'a word of the command'"], env=env, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
                        for route in (["cap"], ["worker", "--kind", "normal"])]
                try:
                    end = time.monotonic() + 60
                    while "Waiting without GPU: 2" not in (out := status().stdout) and time.monotonic() < end:
                        time.sleep(0.2)
                    self.assertIn("w (cap), 1.0 min", out)
                    self.assertIn("w (worker, normal), 1.0 min", out)
                    self.assertEqual(out.count("RAM cap 1 GiB (settings default); waiting: needs 1 GiB of RAM beside a "
                                               f"{self.reserve:g} GiB reserve"), 2)
                    records = [p.read_text(encoding="utf-8") for p in (self.tmp / f"state{layer}" / "waiting").glob("*.wait")]
                    self.assertEqual(len(records), 2)
                    self.assertNotIn("a word of the command", "".join(records))  # it may hold a secret
                finally:
                    for p in jobs:
                        p.terminate()
                        p.wait()
                self.assertIn("Waiting without GPU: 0", status().stdout)
                if not WINDOWS:  # there terminate() ends the launcher at once, and the next job that waits clears its record
                    self.assertEqual([p.returncode for p in jobs], [130, 130])
                    self.assertEqual(list((self.tmp / f"state{layer}" / "waiting").glob("*.wait")), [])


class RefusedAtOnce(unittest.TestCase):
    """Every system: settings, a registry or a state folder that cannot be used give one line that names the file, and
    2, not a traceback and 1, which an agent reads as its job's own failure. Nothing of the job runs and nothing is
    queued."""
    COMMANDS = (["status"], ["cap"], ["run", "--class", "other", "--mem", "1"], ["worker", "--kind", "normal"])
    SETTINGS = {"poll_seconds": 0.1, "ram_reserve_gib": 0, "job_ram_gib": 0.5, "worker_ram_gib": 0.5, "windows": []}

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cfg, self.registry, self.ran = self.tmp / "settings.json", self.tmp / "projects.json", self.tmp / "ran"
        self.cfg.write_text(json.dumps(self.SETTINGS))
        self.env = {**os.environ, "TURNSTILE_STATE": str(self.tmp / "state"), "TURNSTILE_CONFIG": str(self.cfg),
                    "TURNSTILE_REGISTRY": str(self.registry)}

    def tool(self, *args):
        job = [] if args[0] == "status" else ["--max", "1", "--owner", "x", "--", sys.executable, "-c",
                                              f"import pathlib; pathlib.Path({str(self.ran)!r}).touch()"]
        return subprocess.run([sys.executable, str(TOOL), *args, *job], env=self.env, capture_output=True, text=True, timeout=120)

    def no_real_self_test(self, args):
        """The environment, for selftest without a PATH: a version that does not refuse it here finds no systemd-run, and so
        does not fill a job's memory for real."""
        return {**self.env, "PATH": str(self.tmp)} if args[0] == "selftest" else self.env

    def refused(self, args, file):
        r = self.tool(*args)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertTrue(r.stderr.startswith(f"turnstile: refused: {file}: "), r.stderr)
        self.assertFalse(self.ran.exists())
        self.assertFalse((self.tmp / "state" / "queue").exists())
        return r.stderr

    def test_settings_that_cannot_be_read(self):
        window = {"name": "night", "start": "05:55", "end": "06:45"}
        for name, text in (("a missing file", None), ("a comma too many", '{"windows": [],}'), ("a list", "[]"),
                           ("a time of three digits", json.dumps({"windows": [{**window, "start": "5:55"}]})),
                           ("a window with no end", json.dumps({"windows": [{"name": "night", "start": "05:55"}]})),
                           ("a number in quotes", json.dumps({**self.SETTINGS, "ram_reserve_gib": "3"})),
                           ("no list of windows", json.dumps({**self.SETTINGS, "windows": None})),
                           ("units that are no list", json.dumps({"windows": [{**window, "units": "nightly.service"}]}))):
            self.cfg.unlink(missing_ok=True)
            if text is not None:
                self.cfg.write_text(text)
            for args in self.COMMANDS:
                with self.subTest(settings=name, command=args[0]):
                    self.refused(args, self.cfg)

    def test_every_setting_of_the_wrong_kind_is_named(self):
        shipped = json.loads((HERE.parent / "turnstile.json").read_text(encoding="utf-8"))
        numbers = [key for key, value in shipped.items() if type(value) in (int, float)]
        self.assertEqual(len(numbers), 11)
        self.addCleanup(turnstile.json_file.cache_clear)
        for key in numbers:
            for value in (str(shipped[key]), None, -1, True, *([1.5] if key.endswith("_slots") else [])):
                turnstile.json_file.cache_clear()
                self.cfg.write_text(json.dumps({**shipped, key: value}))
                with self.subTest(setting=key, value=value), mock.patch.object(turnstile, "CONFIG", self.cfg), \
                        self.assertRaisesRegex(ValueError, f"^{key} must be a "):
                    turnstile.config()

    def test_a_byte_order_mark_is_passed_over(self):
        self.cfg.write_text(json.dumps(self.SETTINGS), encoding="utf-8-sig")
        self.registry.write_text(json.dumps({"projects": []}), encoding="utf-8-sig")
        self.assertEqual(self.tool("status").returncode, 0)
        r = self.tool("cap")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.ran.exists())
        r = self.tool("run", "--class", "research", "--project", "p", "--task", "t", "--mem", "1")
        self.assertIn("p is not in the project registry", r.stderr)

    def test_a_registry_that_cannot_be_read(self):
        for text in (None, '{"projects": [],}', '{"projects": ["p"]}', '{"projects": null}'):
            if text is not None:
                self.registry.write_text(text)
            with self.subTest(registry=text):
                self.refused(["run", "--class", "research", "--project", "p", "--task", "t", "--mem", "1"], self.registry)
        self.assertEqual(self.tool("cap").returncode, 0)  # which needs no registry

    def test_a_state_folder_that_cannot_be_used(self):
        blocked = self.tmp / "a file"
        blocked.touch()
        places = [blocked / "state"]
        if not WINDOWS and os.geteuid() != 0:
            shut = self.tmp / "shut"
            shut.mkdir()
            shut.chmod(0o555)
            self.addCleanup(shut.chmod, 0o755)
            places += [shut, shut / "state"]
        for place in places:
            self.env["TURNSTILE_STATE"] = str(place)
            for args in (["cap"], ["worker", "--kind", "normal"]):
                with self.subTest(place=place.name, command=args[0]):
                    self.assertIn("run Turnstile outside the sandbox", self.refused(args, place))
            for command in ("hold", "release"):
                with self.subTest(place=place.name, command=command):
                    r = subprocess.run([sys.executable, str(TOOL), command], env=self.env, capture_output=True, text=True, timeout=60)
                    self.assertEqual((r.returncode, r.stdout, len(r.stderr.splitlines())), (2, "", 1), r.stderr)
                    self.assertTrue(r.stderr.startswith(f"turnstile: refused: {place}: "), r.stderr)

    def test_a_state_folder_that_depends_on_the_working_folder_is_refused(self):
        """Fails on the version of 22 December 2026: each working folder had a queue of its own, so two GPU jobs ran at
        once, and a hold set in one folder was not seen in another."""
        for state in ("queue", os.path.join(".", "queue"), os.path.join("~no-such-user-here", "queue"), os.path.join("~root", "queue"), " "):
            self.env["TURNSTILE_STATE"] = state
            for args in (*self.COMMANDS, ["hold"], ["release"], ["selftest"]):
                with self.subTest(state=state, command=args[0]):
                    here = pathlib.Path(tempfile.mkdtemp(dir=self.tmp))
                    job = ["--max", "1", "--owner", "x", "--", sys.executable, "-c", "pass"] if args[0] in ("cap", "run", "worker") else []
                    r = subprocess.run([sys.executable, str(TOOL), *args, *job], cwd=here, env=self.no_real_self_test(args),
                                       capture_output=True, text=True, timeout=120)
                    self.assertEqual((r.returncode, r.stdout, len(r.stderr.splitlines())), (2, "", 1), r.stderr)
                    self.assertTrue(r.stderr.startswith("turnstile: refused: TURNSTILE_STATE must be a whole path, not "), r.stderr)
                    self.assertEqual(list(here.iterdir()), [])

    def test_only_the_user_s_own_home_folder_is_put_in_for_the_tilde(self):
        """With Windows' own expanduser, which makes ~name a folder beside the user's own without asking whether there is
        one: a wrong name would have been a queue of its own, and not refused."""
        home = {"USERNAME": "alice", "USERPROFILE": "C:\\Users\\alice"}
        for value, place in (("~nobody\\queue", "~nobody\\queue"), ("~nobody", "~nobody"), ("~\\queue", "C:\\Users\\alice\\queue"),
                             ("~/queue", "C:\\Users\\alice/queue"), ("~", "C:\\Users\\alice")):
            with self.subTest(value=value), mock.patch.dict(os.environ, {**home, "TURNSTILE_STATE": value}), \
                    mock.patch.object(turnstile, "SYSTEM", "windows"), mock.patch("os.path.expanduser", ntpath.expanduser):
                self.assertEqual(turnstile.named("TURNSTILE_STATE", pathlib.Path("default")), pathlib.Path(place))

    def test_the_self_test_names_settings_that_would_refuse_the_user_s_own_jobs(self):
        """Its checks use settings of their own, so they pass also where every job of the user's is refused."""
        fits = {"ram_reserve_gib": 3, "job_ram_gib": 4, "worker_ram_gib": 4}
        cases = (({**fits, "purpose": "mine"}, []),
                 ({}, ["with these settings a job that gives no --ram is refused, by job_ram_gib and worker_ram_gib: a cap of 8 GiB "]),
                 ({**fits, "worker_ram_gib": 14}, ["with these settings a job that gives no --ram is refused, by worker_ram_gib: a cap of 14 "]),
                 ({**fits, "job_ram_gib": 0}, ["with these settings a job that gives no --ram is refused, by job_ram_gib: "]),
                 ({**fits, "ram_reserve_gb": 3}, ["Settings that Turnstile does not know, so without effect: ram_reserve_gb"]),
                 ({**fits, "memory_groups": False}, [turnstile.NO_CAPS + "; this test switched the caps on for its own jobs only"]))
        with mock.patch.object(turnstile, "total_gib", return_value=16.0):
            for settings, notes in cases:
                with self.subTest(settings=settings):
                    said = turnstile.settings_notes(settings)
                    self.assertEqual(len(said), len(notes), said)
                    for one, start in zip(said, notes):
                        self.assertTrue(one.startswith(start), one)

    def test_a_hold_set_in_one_folder_is_seen_from_another(self):
        """Fails on the version of 22 December 2026, for ~ and for an empty value."""
        for number, state in enumerate((os.path.join("~", "queue"), "")):
            home, one, two = (self.tmp / f"{name}{number}" for name in ("home", "one", "two"))
            for folder in (home, one, two):
                folder.mkdir()
            env = {**self.env, "TURNSTILE_STATE": state, "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home)}
            with self.subTest(state=state):
                for args, folder, said in ((["hold", "--note", "a game"], one, "Held."), (["status"], two, "(a game)")):
                    r = subprocess.run([sys.executable, str(TOOL), *args], cwd=folder, env=env, capture_output=True, text=True,
                                       timeout=120)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertIn(said, r.stdout)
                place = home / "queue" if state else home / ("turnstile" if WINDOWS else ".local/state/turnstile")
                self.assertTrue((place / "hold.json").exists())
                self.assertIn(f"State folder (each one is a queue of its own): {place}", r.stdout)
                self.assertEqual([*one.iterdir(), *two.iterdir()], [])

    def test_memory_groups_takes_true_or_false_and_nothing_else(self):
        """Fails on the version of 22 December 2026: "false" in quotes counted as true, so whoever followed the refusal's
        advice got the same refusal again."""
        for value in ("false", "true", 0, 1, None):
            self.cfg.write_text(json.dumps({**self.SETTINGS, "memory_groups": value}))
            for args in (*self.COMMANDS, ["selftest"]):
                with self.subTest(value=value, command=args[0]):
                    r = self.tool(*args) if args[0] != "selftest" else subprocess.run(
                        [sys.executable, str(TOOL), "selftest"], env=self.no_real_self_test(args), capture_output=True, text=True,
                        timeout=120)
                    self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
                    self.assertIn("memory_groups must be true or false, without quotes; it is " + json.dumps(value), r.stderr)

    def test_status_names_what_has_no_effect(self):
        """Fails on the version of 22 December 2026, whose status said nothing of either."""
        self.cfg.write_text(json.dumps({**self.SETTINGS, "purpose": "mine", "ram_reserve_gb": 3}))
        out = self.tool("status").stdout
        self.assertIn("Settings that Turnstile does not know, so without effect: ram_reserve_gb\n", out)
        self.assertNotIn(turnstile.NO_CAPS, out)
        self.cfg.write_text(json.dumps({**self.SETTINGS, "memory_groups": False}))
        out = self.tool("status").stdout
        self.assertIn(turnstile.NO_CAPS, out)
        self.assertNotIn("does not know", out)
        shipped = json.loads((HERE.parent / "turnstile.json").read_text(encoding="utf-8"))
        self.assertEqual(set(shipped), turnstile.SETTINGS)

    def test_only_the_self_test_s_own_settings_may_ask_for_its_quiet_memory_check(self):
        quiet = {**self.SETTINGS, turnstile.QUIET_CHECK: True}
        self.cfg.write_text(json.dumps(quiet))
        self.assertIn(f"{turnstile.QUIET_CHECK} is for the self-test's own settings", self.refused(["cap"], self.cfg))
        with mock.patch.object(turnstile, "LAYER", "linux"), mock.patch.object(turnstile, "cpu_quota", return_value="100%"):
            for cfg, policy in (({}, "kill"), (self.SETTINGS, "kill"), ({turnstile.QUIET_CHECK: "yes"}, "kill"), (quiet, "continue")):
                command, _unit = turnstile.grouped(cfg, "unit", 1, ["true"])
                self.assertEqual([word for word in command if word.startswith("OOMPolicy=")], [f"OOMPolicy={policy}"])

    def test_the_refusal_names_systemd_only_where_jobs_run_under_it(self):
        with mock.patch.object(turnstile, "groups_problem", return_value="synthetic"):
            for layer, cfg, named in (("windows", {}, False), ("session", {}, False), ("linux", {}, True),
                                      ("linux", {"memory_groups": False}, False)):
                with self.subTest(layer=layer, cfg=cfg), mock.patch.object(turnstile, "LAYER", layer), \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertTrue(turnstile.refuse_without_group(cfg))
                    self.assertIn("Do not start the job without Turnstile.", err.getvalue())
                    self.assertEqual("systemd" in err.getvalue(), named)


class WaitForTheStep(unittest.TestCase):
    def test_only_windows_waits_in_steps(self):
        """Elsewhere it would only wake Python twenty times a second for as long as a job runs."""
        for layer, steps in (("windows", True), ("session", False)):
            limits = []

            def wait(timeout=None):
                limits.append(timeout)
                if timeout is not None and len(limits) < 3:
                    raise subprocess.TimeoutExpired("job", timeout)
                return 7

            with self.subTest(layer=layer), mock.patch.object(turnstile, "LAYER", layer):
                self.assertEqual(turnstile.wait_in_steps(mock.Mock(wait=wait)), 7)
                self.assertEqual(limits, [0.5, 0.5, 0.5] if steps else [None])


class HelpText(unittest.TestCase):
    def test_the_commands_come_first_and_the_windows_path_is_whole(self):
        """Fails on the version of 22 December 2026: the commands stood after sixty lines, and the path held a tab."""
        r = subprocess.run([sys.executable, str(TOOL), "--help"], env={**os.environ, "COLUMNS": "120"}, capture_output=True,
                           text=True, timeout=60)
        self.assertTrue(any("turnstile.py status" in line for line in r.stdout.splitlines()[:10]), r.stdout[:900])
        self.assertIn("%LOCALAPPDATA%\\turnstile on Windows", r.stdout)
        self.assertNotIn("\t", r.stdout)
        r = subprocess.run([sys.executable, str(TOOL), "run", "--help"], capture_output=True, text=True, timeout=60)
        self.assertIn("other for ordinary jobs", " ".join(r.stdout.split()))


class WindowsLauncher(unittest.TestCase):
    """What a stranger on Windows meets first, with stand-ins: npm and the like are .cmd files, which Windows does not
    start by their bare names; and Ctrl+C must be handled while a job runs. WindowsNative tries both for real."""

    def test_a_cmd_file_is_refused_before_any_wait_with_the_way_that_works(self):
        for found, by_windows, starts in ((r"C:\nodejs\npm.CMD", False, False), (r"C:\tools\npm.bat", False, False),
                                          (r"C:\nodejs\npm.CMD", True, True), (r"C:\tools\npm.EXE", False, True)):
            with self.subTest(found=found, by_windows=by_windows), mock.patch.object(turnstile, "SYSTEM", "windows"), \
                    mock.patch.object(turnstile.shutil, "which", return_value=found), \
                    mock.patch.object(turnstile, "windows_finds", return_value=by_windows), \
                    mock.patch.object(turnstile, "cmd_cap", return_value=0) as launch, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = turnstile.main(["cap", "--max", "1", "--owner", "x", "--", "npm", "test"])
                self.assertEqual((code, launch.called), (0, True) if starts else (2, False))
                if not starts:
                    self.assertIn(f"npm is a {found[-4:].lower()} file", err.getvalue())
                    self.assertIn("-- cmd /c npm ...", err.getvalue())

    def test_every_wait_for_the_step_has_a_time_limit(self):
        """On Windows Python handles a signal only once a wait has returned."""
        child, record = mock.Mock(pid=424242), {"id": "r", "owner": "t", "ram_gib": 1, "unit": "fixed", "max_minutes": 1}
        child.wait.side_effect = [subprocess.TimeoutExpired("step", 0.5), subprocess.TimeoutExpired("step", 0.5), 7, 7]
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        with tempfile.TemporaryDirectory() as folder:
            try:
                with mock.patch.object(turnstile, "STATE", pathlib.Path(folder)), mock.patch.object(turnstile, "LAYER", "windows"), \
                        mock.patch.object(turnstile, "config", return_value={}), \
                        mock.patch.object(turnstile, "start_step", return_value=child), \
                        mock.patch.object(turnstile, "proc_start", return_value="s"), \
                        mock.patch.object(turnstile, "open_job_when_made", return_value=None), \
                        mock.patch.object(turnstile, "wait_for_job"), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(turnstile.run_supervised(["payload"], 1, record), 7)
            finally:
                for s, h in handlers.items():
                    signal.signal(s, h)
        self.assertEqual([c.kwargs.get("timeout") for c in child.wait.call_args_list], [0.5] * 4)


REFUSED_BY_THE_SYSTEM = """
import pathlib, resource, subprocess, sys
import test_platforms as tests
turnstile, kernel, tmp = tests.turnstile, tests.FakeKernel32(), sys.argv[1]
turnstile._layers["win32"], turnstile.SYSTEM, turnstile.LAYER = turnstile.Win32(kernel), "windows", "windows"
job = [sys.executable, "-c", "import time; time.sleep(30)"]
started, start, look, report = [], subprocess.Popen, kernel.GetQueuedCompletionStatus, [turnstile.JOB_OBJECT_MSG_JOB_MEMORY_LIMIT]
# Made now, so that the stand-in needs no memory of its own once there is none: a place for each piece and each mark.
eaten, sizes, refused, ended = [None] * 500000, (1 << 20, 1 << 16, 1 << 13, 1 << 11), [False] * 4, [False]
def tracked(*args, **kwargs):
    started.append(start(*args))
    return started[0]
def full(*args):
    now = int(pathlib.Path("/proc/self/statm").read_text().split()[0]) * resource.getpagesize()
    resource.setrlimit(resource.RLIMIT_AS, (now, resource.getrlimit(resource.RLIMIT_AS)[1]))
    kernel.messages, kernel._record, kernel.GetQueuedCompletionStatus = report, unrecorded, look
    free = iter(range(len(eaten)))
    for n in range(4):
        try:
            for place in free:
                eaten[place] = bytearray(sizes[n])
        except MemoryError:
            refused[n] = True
    return look(*args)
def unrecorded(name, *args):
    return False
def end(code):
    started[0].kill()
    ended[0] = True
turnstile.subprocess.Popen, kernel.GetQueuedCompletionStatus = tracked, full
kernel.active, kernel.on_terminate = lambda: 2, end
spec = {"name": "j", "result": tmp + "/result.json", "token": "t1", "keep": [], "cpu": True, "ram_bytes": 1 << 28}
try:
    code = turnstile.windows_step(spec, job)
finally:
    eaten.clear()
    resource.setrlimit(resource.RLIMIT_AS, (resource.getrlimit(resource.RLIMIT_AS)[1],) * 2)
    started[0].kill()
    started[0].wait()
print(f"refused: {all(refused)}, step: {code}, job ended: {ended[0]}")
"""


class WindowsAtTheCap(unittest.TestCase):
    """The internal step is a process of the job, so a job at its memory cap can leave it no memory. On GitHub's
    Windows runner of 25 December 2026 writing the result then raised MemoryError: the step ended with 1, and its call
    that ends the job never came. Against the fake kernel32, memory is refused where Python asks for a buffer (open) or
    where a test says; one test, on Linux, has the system itself refuse it. And should the step die all the same,
    Turnstile ends the job. All fail on that day's first version, but for the four whose docstrings say so; the test of
    the peak and that of what lies in the result's place error there, as that version has neither at_cap nor
    ended_in_order. WindowsNative tries both for real."""
    setUp, step = WindowsLayer.setUp, WindowsLayer.step
    LIMIT = turnstile.JOB_OBJECT_MSG_JOB_MEMORY_LIMIT
    CAPPED = {"token": "t1", "exit": 137, "memory_cap_reached": True, "peak_bytes": None}
    ALWAYS = 10 ** 9

    def refuse(self, where, name: str, times: int, error=MemoryError):
        """where.name raises error, or gives 0 when error is 0, as Windows says that a call failed; so many times from
        the payload's start on, and then works again. Returns a list with how many times are left."""
        left, real = [times], getattr(where, name, open)

        def call(*args, **kwargs):
            if left[0] and "<payload starts>" in self.k.names():
                left[0] -= 1
                if error == 0:
                    return 0
                raise error
            return real(*args, **kwargs)

        patch = mock.patch.object(where, name, call, create=True)
        patch.start()
        self.addCleanup(patch.stop)
        return left

    def capped(self, spec=None, there=True):
        """A job that would sleep on, and Windows' report of its cap. there: whether the result is in place when the
        job is ended, and the step with it."""
        self.k.messages, end, seen = [self.LIMIT], self.k.TerminateJobObject, []
        self.k.TerminateJobObject = lambda *a: seen.append((self.tmp / "result.json").exists()) or end(*a)
        code, result, started = self.step([sys.executable, "-c", "import time; time.sleep(30)"], spec)
        self.assertEqual(set(seen), {there})
        self.assertEqual(code, 137)
        self.assertEqual(self.k.names().count("TerminateJobObject"), 1)
        self.assertIn(("TerminateJobObject", (137,)), self.k.calls)
        self.assertNotEqual(started[0].returncode, 0)  # ended with the job
        return result

    def test_the_job_is_ended_with_137_and_the_result_is_there_without_new_memory(self):
        self.refuse(turnstile, "open", self.ALWAYS)
        self.assertEqual(self.capped(), self.CAPPED)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["result.json"])

    @unittest.skipUnless(LINUX, "RLIMIT_AS, as Linux keeps it")
    def test_a_step_that_the_system_itself_refuses_memory(self):
        """In a process of its own: when the cap is reported, its address space is held at what it has (RLIMIT_AS) and
        what is free in it is used up, down to pieces of 2 KiB."""
        r = subprocess.run([sys.executable, "-c", REFUSED_BY_THE_SYSTEM, str(self.tmp)], cwd=HERE, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual((r.returncode, r.stdout), (0, "refused: True, step: 137, job ended: True\n"), r.stderr[-900:])
        self.assertEqual(json.loads((self.tmp / "result.json").read_text()), self.CAPPED)

    def test_a_rename_refused_for_a_moment_is_tried_again(self):
        errors = [MemoryError(), OSError(errno.ENOMEM, "synthetic")]
        for code in (8, 14, 1455):  # as Python gives Windows' own errors: an OSError with that number
            errors.append(OSError("synthetic"))
            errors[-1].winerror = code
        for error in errors:
            with self.subTest(error=repr(error), code=getattr(error, "winerror", None)):
                self.setUp()
                self.refuse(turnstile.os, "replace", 3, error)
                self.assertEqual(self.capped(), self.CAPPED)

    def test_a_rename_that_fails_for_good_is_not_tried_again(self):
        """Passes on that version too: it guards what the retry must not do."""
        left = self.refuse(turnstile.os, "replace", self.ALWAYS, OSError(errno.ENOSPC, "synthetic"))
        self.assertIsNone(self.capped(there=False))
        self.assertEqual(left, [self.ALWAYS - 1])

    def test_the_job_is_ended_also_when_the_result_cannot_be_put_in_place(self):
        self.refuse(turnstile.os, "replace", self.ALWAYS)
        self.assertIsNone(self.capped(there=False))  # Turnstile then gives the step's 137 and says the cap is not known

    def test_the_end_of_the_job_is_tried_again(self):
        for error in (0, MemoryError(), OSError("synthetic")):  # 0: what TerminateJobObject itself gives when it fails
            with self.subTest(error=repr(error), times=3):
                self.setUp()
                left = self.refuse(self.k, "TerminateJobObject", 3, error)
                self.assertEqual((self.capped(), left), (self.CAPPED, [0]))
            with self.subTest(error=repr(error), times="always"):
                self.setUp()
                left = self.refuse(self.k, "TerminateJobObject", self.ALWAYS, error)
                self.k.messages = [self.LIMIT]
                code, result, _started = self.step([sys.executable, "-c", "import time; time.sleep(30)"])
                # The step gives up after twenty tries and goes; Turnstile ends the job (below).
                self.assertEqual((code, result, left), (137, self.CAPPED, [self.ALWAYS - 20]))

    def test_a_step_that_sees_nothing_of_its_job_ends_it_without_marking_the_cap(self):
        for call, error in (("GetQueuedCompletionStatus", MemoryError()), ("GetQueuedCompletionStatus", OSError("synthetic"))):
            with self.subTest(error=repr(error)):
                self.setUp()
                left = self.refuse(self.k, call, self.ALWAYS, error)
                code, result, _started = self.step([sys.executable, "-c", "import time; time.sleep(30)"])
                self.assertEqual((code, result, left), (137, None, [self.ALWAYS - 40]))
                self.assertIn(("TerminateJobObject", (137,)), self.k.calls)

    def test_failures_with_a_look_between_them_do_not_add_up(self):
        looks, look = [0], self.k.GetQueuedCompletionStatus

        def often(*args):
            looks[0] += 1
            if looks[0] % 30:
                raise MemoryError
            if looks[0] == 90:
                self.k.messages = [self.LIMIT]
            return look(*args)

        self.k.GetQueuedCompletionStatus = often
        with mock.patch.object(turnstile.time, "sleep"):
            code, result, _started = self.step([sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual((code, result, looks), (137, self.CAPPED, [90]))

    def left_behind(self, readable=True, lingers=0.0):
        """Turnstile's wait after the step has died: the job object counts two processes until the job is ended, or for
        a few seconds when nobody ends it, so that a wait without end fails here and does not hang. lingers: for how
        many seconds it still counts a process that has ended."""
        count, held = [2], {"job": self.k.CreateJobObjectW(None, "Local\\j")}
        self.k.active = lambda: count[0]
        self.k.on_terminate = lambda code: threading.Timer(lingers, lambda: count.__setitem__(0, 0)).start()
        if not readable:
            self.k.fail.add("QueryInformationJobObject")
        late = threading.Timer(4 if readable else 1.6, lambda: (count.__setitem__(0, 0), self.k.fail.clear()))
        late.start()
        self.addCleanup(late.cancel)
        since = time.monotonic()
        with mock.patch.object(turnstile, "log"), contextlib.redirect_stderr(io.StringIO()) as err:
            turnstile.wait_for_job({"job": "Local\\j", "id": "j", "owner": "t"}, held)
        return held, err.getvalue(), time.monotonic() - since

    def test_turnstile_ends_a_job_whose_step_has_died(self):
        held, said, took = self.left_behind()
        self.assertTrue(held.get("cut"))
        self.assertGreater(took, 1)  # a step that ended in order may still count for a moment
        self.assertEqual([c for c in self.k.calls if c[0] == "TerminateJobObject"], [("TerminateJobObject", (137,))])
        self.assertIn("has ended but its job still counts a process, so Turnstile ended the job", said)
        self.assertNotIn("waiting for its other processes", said)

    def test_turnstile_ends_that_job_once_and_waits_while_windows_still_counts_it(self):
        held, said, took = self.left_behind(lingers=0.8)
        self.assertEqual(self.k.names().count("TerminateJobObject"), 1)
        self.assertGreater(took, 1.8)
        self.assertLess(said.index("Turnstile ended the job"), said.index("waiting for its other processes"))

    def test_turnstile_tries_again_to_end_that_job(self):
        real, refused = self.k.TerminateJobObject, [2]

        def end(job, code):
            refused[0] -= 1
            return real(job, code) if refused[0] < 0 else 0

        self.k.TerminateJobObject = end
        held, said, _took = self.left_behind()
        self.assertEqual((held.get("cut"), refused), (True, [-1]))
        self.assertEqual(said.count("Turnstile ended the job"), 1)

    def test_a_count_that_cannot_be_read_ends_no_job(self):
        """Passes on that version too: it guards what the net must not do."""
        held, said, _took = self.left_behind(readable=False)
        self.assertFalse(held.get("cut"))
        self.assertNotIn("TerminateJobObject", self.k.names())
        self.assertIn("cannot be read; keeping its grant", said)

    @contextlib.contextmanager
    def clock(self):
        """A clock that moves only by sleep, or as the test moves it."""
        now = [100.0]
        with mock.patch.object(turnstile.time, "monotonic", lambda: now[0]), \
                mock.patch.object(turnstile.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds)):
            yield now

    def test_one_pause_of_the_machine_ends_no_job(self):
        """The job object still counts a process at the first five readings after the step's end, and none at the next.
        The machine stands still for five seconds before the first reading, or within one of them. That version ends no
        job either; it fails here since it says at once that it waits for other processes."""
        for when in range(6):
            with self.subTest(when=when), self.clock() as now:
                self.setUp()
                counts, held = [1, 1, 1, 1, 1, 0], {"job": self.k.CreateJobObjectW(None, "Local\\j")}

                def active():
                    now[0] += 5 * (when == 6 - len(counts) + 1)
                    return counts.pop(0)

                def lock(held, real=turnstile.job_lock):
                    now[0] += 5 * (when == 0)  # the wait has just noted when it began
                    return real(held)

                self.k.active = active
                with mock.patch.object(turnstile, "job_lock", lock), mock.patch.object(turnstile, "log"), \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    turnstile.wait_for_job({"job": "Local\\j", "id": "j", "owner": "t"}, held)
                self.assertEqual((counts, now[0] > 105), ([], True))
                self.assertFalse(held.get("cut"))
                self.assertNotIn("TerminateJobObject", self.k.names())
                self.assertEqual(err.getvalue(), "")  # nor is there anything to say yet

    def test_the_result_of_a_job_that_ended_by_itself_stays(self):
        """The job object goes on counting for three seconds after the step's end. The step's own result says that no
        other process was left, so Turnstile ends nothing and says no such thing. Passes on that version too: it guards
        what the net must not do."""
        ended = {"exit": 0, "memory_cap_reached": False, "peak_bytes": None}
        for own, code in ((ended, 0), ({**ended, "exit": 7}, 7), ({"refused": "synthetic"}, 2)):
            with self.subTest(own=own), self.clock() as now:
                self.setUp()
                self.k.active = lambda: int(now[0] < 103)
                got, record, said = self.supervise(lambda path, token: path.write_text(json.dumps({**own, "token": token})), code)
                self.assertEqual((got, record.get("result_unverified")), (code, None))
                self.assertNotIn("TerminateJobObject", self.k.names())
                self.assertNotIn("Turnstile ended the job", said)
                self.assertGreaterEqual(now[0], 103)  # and the grant was kept until the count was 0

    def test_a_result_that_does_not_say_so_keeps_no_job_running(self):
        """The result of a job at its cap is there before that job is ended, and a damaged one or one of another job
        says nothing."""
        for text, cap in ((json.dumps(self.CAPPED), True), (json.dumps({**self.CAPPED, "exit": 0, "memory_cap_reached": False,
                                                                       "token": "another"}), None), ("{", None)):
            with self.subTest(text=text), self.clock() as now:
                self.setUp()
                on = [True]
                self.k.active = lambda: 2 * (on[0] and now[0] < 110)
                self.k.on_terminate = lambda code: on.__setitem__(0, False)
                code, record, said = self.supervise(lambda path, token: path.write_text(text.replace('"t1"', json.dumps(token))), 1)
                self.assertEqual((code, record.get("memory_cap_reached")), (137, cap))
                self.assertEqual(self.k.names().count("TerminateJobObject"), 1)
                self.assertIn("Turnstile ended the job", said)
                self.assertAlmostEqual(now[0], 101.2)  # ended a second after the step, and seen to have ended at the next look

    def test_whatever_lies_in_the_result_s_place_does_not_end_the_wait(self):
        for error in (MemoryError, RecursionError):
            with self.subTest(error=error.__name__), mock.patch.object(turnstile, "read_json", side_effect=error):
                self.assertFalse(turnstile.ended_in_order({"result": (self.tmp / "result.json", "t1")}))

    def test_a_result_that_cannot_be_written_at_all_changes_no_status(self):
        """Passes on that version too: it guards what that version already did."""
        nowhere = {"result": str(self.tmp / "no folder" / "result.json")}
        self.assertIsNone(self.capped(nowhere, there=False))
        self.setUp()
        code, result, _started = self.step([sys.executable, "-c", "raise SystemExit(7)"], nowhere)
        self.assertEqual((code, result), (7, None))

    def test_the_step_keeps_its_watch_when_that_gets_no_memory(self):
        self.refuse(self.k, "GetQueuedCompletionStatus", 3)
        self.assertEqual(self.capped(), self.CAPPED)

    def test_memory_that_comes_free_a_moment_after_the_last_process(self):
        for times, left in ((3, 7), (self.ALWAYS, None)):
            with self.subTest(times=times):
                self.setUp()
                self.refuse(turnstile, "open", times)
                code, result, _started = self.step([sys.executable, "-c", "raise SystemExit(7)"])
                self.assertEqual((code, result and result["exit"]), (7, left))
                self.assertNotIn("TerminateJobObject", self.k.names())

    def supervise(self, write, step_exit: int):
        """run_supervised with a fake step, which leaves write(path, token) and ends with step_exit."""
        self.k.jobs["Local\\fixed"] = {"set": {}, "assigned": 1}

        def start(step, keep):
            spec = json.loads(step[step.index("--spec") + 1])
            write(pathlib.Path(spec["result"]), spec["token"])
            child = mock.Mock(pid=424242)
            child.wait.return_value, child.poll.return_value = step_exit, None
            return child

        record = {"id": "r", "owner": "t", "ram_gib": 0.25, "unit": "fixed", "max_minutes": 1}
        handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        stand_ins = {"STATE": self.tmp, "start_step": start, "config": lambda: {}, "proc_start": lambda pid: "s"}
        try:
            with mock.patch.multiple(turnstile, **stand_ins), mock.patch.object(signal, "SIGBREAK", signal.SIGTERM, create=True), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                code = turnstile.run_supervised(["payload"], 1, record)
        finally:
            for s, h in handlers.items():
                signal.signal(s, h)
        self.assertEqual(record["exit"], code)
        self.assertEqual(list((self.tmp / "jobs").iterdir()), [])
        return code, record, err.getvalue()

    def test_turnstile_reads_the_peak_after_the_job_s_end_and_leaves_no_file(self):
        self.k.active = lambda: 0
        for own, gib in ((1 << 30, 1.0), (None, 0.08)):  # the step's own reading counts where there is one

            def write(path, token):
                for name in (path, turnstile.at_cap(path)):
                    name.write_text(json.dumps({**self.CAPPED, "token": token, "peak_bytes": own}))

            with self.subTest(own=own):
                code, record, said = self.supervise(write, 137)
                self.assertEqual((code, record["peak_gib"], record["memory_cap_reached"]), (137, gib, True))
                self.assertIn("reached its memory cap of 0.25 GiB", said)
                self.assertEqual(self.k.names()[-2:], ["QueryInformationJobObject", "CloseHandle"])  # read, then closed
                self.assertNotIn("TerminateJobObject", self.k.names())  # a step that ended in order needs no help

    def test_the_status_of_a_job_that_turnstile_ended_is_137_and_not_the_dead_step_s(self):
        count = [2]
        self.k.active, self.k.on_terminate = lambda: count[0], lambda code: count.__setitem__(0, 0)
        late = threading.Timer(4, lambda: count.__setitem__(0, 0))  # so that a wait without end fails and does not hang
        late.start()
        self.addCleanup(late.cancel)
        code, record, said = self.supervise(lambda path, token: None, 1)
        self.assertEqual((code, record["result_unverified"], record.get("memory_cap_reached")), (137, True, None))
        self.assertIn("the status is that of a job Turnstile ended (137)", said)
        self.assertIn("not known", said)


class GpuUsersOnWindows(unittest.TestCase):
    def test_a_path_with_a_space_and_a_memory_that_is_not_given(self):
        answers = {"--query-gpu": "24576, 1000, 23576\n",
                   "--query-compute-apps": "77, C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe, [N/A]\n"}

        def run(args, **_kw):
            return subprocess.CompletedProcess(args, 0, answers[args[1].split("=")[0]], "")

        holder = {"pid": os.getpid(), "child_pid": os.getpid(), "owner": "o", "class": "other"}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(turnstile, "STATE", pathlib.Path(folder)), \
                mock.patch.object(turnstile, "config", return_value={"windows": []}), \
                mock.patch.object(turnstile, "SYSTEM", "windows"), mock.patch.object(turnstile, "available_gib", return_value=10.0), \
                mock.patch.object(turnstile, "alive", return_value=True), mock.patch.object(turnstile, "proc_start", return_value=None), \
                mock.patch.object(turnstile.subprocess, "run", side_effect=run):
            for running, line in ((False, "outside Turnstile: chrome.exe (memory not given)"),
                                  (True, "outside Turnstile (may include the running job's own): chrome.exe (memory not given)")):
                if running:
                    (pathlib.Path(folder) / "holder.json").write_text(json.dumps(holder))
                with self.subTest(running=running), contextlib.redirect_stdout(io.StringIO()) as out:
                    turnstile.cmd_status(None)
                    self.assertIn(line + "\n", out.getvalue())


class FlatpakElsewhere(unittest.TestCase):
    """--flatpak needs systemd's scopes: on every other layer it is refused in plain words before the job is queued,
    waits or takes a slot, and the supervisor refuses to run."""

    def test_flatpak_is_refused_before_any_wait_off_the_linux_layer(self):
        for layer in ("session", "windows", "none"):
            for route, options in (("cap", []), ("run", ["--class", "other", "--mem", "0"]), ("worker", ["--kind", "normal"])):
                with self.subTest(layer=layer, route=route), tempfile.TemporaryDirectory() as folder, \
                        mock.patch.object(turnstile, "LAYER", layer), \
                        mock.patch.object(turnstile, "STATE", pathlib.Path(folder) / "untouched"), \
                        mock.patch.object(turnstile, "config", return_value={}), \
                        mock.patch.object(turnstile, "run_child") as child, \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(turnstile.main([route, *options, "--flatpak", "--max", "1", "--owner", "o", "--",
                                                     sys.executable]), 2)
                    self.assertIn("--flatpak works on Linux only", err.getvalue())
                    self.assertFalse((pathlib.Path(folder) / "untouched").exists())
                    child.assert_not_called()

    def test_the_supervisor_refuses_to_run_outside_a_scope(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(turnstile, "STATE", pathlib.Path(folder) / "untouched"), \
                mock.patch.object(turnstile.subprocess, "Popen") as spawn, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(turnstile.main(["_flatpak-job", "--unit", "no-such-unit", "--", sys.executable]), 2)
            self.assertFalse((pathlib.Path(folder) / "untouched").exists())
        self.assertIn("not inside its job's memory group", err.getvalue())
        spawn.assert_not_called()


class PlatformRunGuards(unittest.TestCase):
    """The run of these tests on GitHub's Windows runners on 18 November 2026, their first there since 13 November: a
    class that borrows another's test parts (its setUp, tool or step) must carry that class's skips too, or skip its
    tests another way, or they run where the parts do not apply. Fails on the thirteenth tree, where FirstReadRecovery
    borrowed SessionLayer's parts without its skip on Windows, so its two tests failed there on signal.SIGKILL and on a
    step the none layer refuses. It reads this file alone: a plain assignment in a class's body that takes an attribute
    of another class by that class's name, and the skipIf and skipUnless decorators of both classes written as a call of
    an attribute with the condition first, each compared by its name and its condition as Python reads it. Parts taken
    in other ways, inside a method among them, and skips written or placed in other ways it does not read, and it fails
    if its search no longer finds FirstReadRecovery; REVIEW_HISTORY.md lists them."""

    def test_a_class_that_borrows_another_s_parts_carries_its_skips(self):
        tree = ast.parse(pathlib.Path(__file__).read_text(encoding="utf-8"))
        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}

        def skips(node):
            return {(d.func.attr, ast.unparse(d.args[0])) for d in node.decorator_list
                    if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                    and d.func.attr in ("skipIf", "skipUnless") and d.args}

        borrowers, lacking = set(), []
        for name, node in classes.items():
            sources = {part.value.id for item in node.body if isinstance(item, ast.Assign) for part in ast.walk(item.value)
                       if isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name)
                       and part.value.id in classes and part.value.id != name}
            for source in sorted(sources):
                borrowers.add(name)
                missing = sorted(skips(classes[source]) - skips(node))
                if missing:
                    lacking.append(f"{name} borrows from {source} without {missing}")
        self.assertIn("FirstReadRecovery", borrowers)  # the search finds the class that failed on Windows
        self.assertEqual(lacking, [])


if __name__ == "__main__":
    unittest.main()
