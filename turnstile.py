#!/usr/bin/env python3
"""Turnstile: a shared GPU queue and worker slots for every agent session on one workstation: Linux, Windows or macOS
(a worked example).

  turnstile.py status
  turnstile.py hold [--note TEXT]        the owner only
  turnstile.py release                   the owner only
  turnstile.py run --class scheduled|research|other [--project ID --task TASK] --mem MIB [--ram GIB] --max MINUTES --owner NAME -- COMMAND...
  turnstile.py cap [--ram GIB] --max MINUTES --owner NAME -- COMMAND...
  turnstile.py worker --kind normal|short [--ram GIB] --max MINUTES --owner NAME -- COMMAND...
  turnstile.py selftest [--report PATH]
  (run, cap and worker also take --flatpak, Linux only, before the --)

One GPU job at a time. While the owner holds the GPU (for example to play a game) nothing new starts. Then scheduled
runs in their reserved window, then jobs for a registered research project (named with the task the job belongs to),
then everything else, first come, first served. A reserved window lasts from its warning to its end time, and for as
long as one of its runs (systemd user units) is still going, including a run that starts late, or its state cannot be
read (any state but a known running, inactive or failed one).
A running job is never pre-empted. Each job declares the GPU memory it needs and a maximum run time; Turnstile starts it
only when that memory is free, and reports, never stops, a GPU job that runs past its maximum. A job's grant is released
only when all of its processes have ended, whatever fails after the job has started and also when Turnstile itself is
killed: a slot or the GPU stays taken while the job's record names a process, memory group or session that still has
processes, and while that record cannot be read. Worker slots: six normal and two
short-run slots machine-wide (short runs: read-only, no GPU, 15 minutes at most, declared by the caller); at its deadline
a short run that is still going also takes a free normal slot, or is stopped when none is free (SIGTERM, then SIGKILL
after stop_grace_seconds), and its short slot stays taken until it ends. A slot whose record names a job that still
lives stays taken, so a short run moved to a normal slot keeps it even if its launcher dies; when that slot's record
cannot be written, the short run is stopped instead. A failed log or terminal write never keeps a short run from being
stopped.

Memory groups: every job Turnstile starts runs in its own memory group (a transient systemd scope) with a hard RAM cap,
outside the terminal that started it, and starts only when its cap fits in available memory beside a reserve. A job
that outgrows its cap is stopped alone, all its processes together, instead of the out-of-memory killer closing the
whole terminal tab with the agent and every job in it. Each memory group also has a processor limit: half the
processor's time, half the threads the system reports (not Python's own count, which a setting can replace), however
many threads the job starts; a job is refused when the thread count cannot be read. The GPU lock and a worker slot
stay with the job's processes, so a job that outlives its terminal still holds them. `cap` gives a heavy job that needs
no GPU (a render with parallel workers) the same memory group without joining the GPU queue. A memory group whose state
cannot be read counts as still running. With memory_groups off, jobs have no RAM cap; Turnstile then adopts the
processes a job leaves behind (Linux PR_SET_CHILD_SUBREAPER) and keeps the grant until they have ended too; each job
also runs in a session of its own, named in its record, so its grant stays taken after Turnstile is killed while any
process of that session lives. A process that starts a session of its own leaves this tracking.

Windows and macOS have no systemd, so there every job runs under Turnstile's internal step (`turnstile.py _job`),
which keeps the job's caps and stays until every process of the job has ended; it refuses to run unless Turnstile
started it so. Windows: a job object per job, with hard caps on its committed memory (RAM and page file together, so
no separate swap cap) and on its processor time (half of all processors' cycles); the polite stop (CTRL_BREAK) reaches
only console programs on Turnstile's console, and the kill ends the whole job object. At the memory cap an allocation
fails; the whole job is ended with 137 when Windows reports the cap, a report Windows does not guarantee, and without
the report the job keeps its own status. macOS: a session per job; the memory cap (the processes' physical footprint
summed) and the processor limit (the processes stopped while they are ahead of half the threads, then continued; a
process's time includes that of the children it has waited for) are enforced from samples ten times a second, so a job
can overshoot between samples; a job one of whose processes cannot be read for UNREAD_SECONDS is stopped. If Turnstile
and the internal step are both killed, a process the step had stopped stays stopped until the next Turnstile run, cap or
worker command that is not refused continues it. GPU memory cannot be read on macOS: one GPU job at a time still
holds, and a GPU job's --mem counts towards its RAM. `selftest` checks the caps of the machine it runs on.

Flatpak programs (Linux only): `flatpak run` asks the user's systemd for a memory group of its own for the program it
starts, so the program leaves the job's, where neither the job's caps nor the wait for its processes reach it, and a
program in a Flatpak can ask Flatpak's portal to start another outside the job. A job that starts a Flatpak program,
itself or through a script, is declared with --flatpak. Its memory group then holds a small supervisor, a filtered
session bus (xdg-dbus-proxy) and the job, started through bubblewrap (bwrap) with that bus at the standard path and
the user manager's private socket folder hidden. The bus lets through named keyring calls (the Secret Service) and the
bus's own bookkeeping, nothing else: not Flatpak's portal, not systemd, not the desktop's portals, so a job that needs
one of them fails there. The keyring calls include storing and changing secrets, not only reading them. The guard
starts before the job and ends once every process of the job has ended; when its bus ends earlier the job goes on
without the keyring and keeps its own status. The socket, the proxy's log (which messages went where, and names
the job asked the bus about) and a record of the rules are in STATE/flatpak/<hash of the job's name>/, and Turnstile
removes only the socket afterwards, where it can. Without --flatpak a job starts as it always did. The guard is
for ordinary programs: it does not stop one that sets out to leave the job, does not reach a Flatpak program that was
already running, and limits neither files, devices nor the network. Turnstile cannot start another job from inside it.
Where a check finds that it cannot work (another system, memory groups off, a tool or the standard session bus missing)
the job is refused before it waits; a fault that shows only when the guard starts refuses the job then, with 2 as well.

State: ~/.local/state/turnstile/ (%LOCALAPPDATA%\\turnstile on Windows; TURNSTILE_STATE overrides, with a whole path or one
from ~, as each state folder is a queue of its own). Settings: turnstile.json beside this script (TURNSTILE_CONFIG
overrides). Projects for the research class: registry.json beside this script (TURNSTILE_REGISTRY overrides). The GPU lock is advisory (an flock; on Windows a file opened with no sharing): it binds only processes
that use Turnstile.
Records are replaced whole (a temporary file renamed into place), so a reader never sees part of one. `status` only
reads: it changes and removes nothing, so it can never take a grant from a job; the record of a job that has ended stays
until a new job replaces it, and waiting jobs remove tickets whose launcher has gone.
A job waiting to start says why on its terminal and in a record in STATE/waiting/, which `status` shows (a record whose
job has gone is left out, and removed by the next job that begins to wait). A GPU job's ticket, on which the order of
the queue rests, is written once and never again. A job given no --ram has the settings' cap (job_ram_gib, for workers
worker_ram_gib), and its waiting line says so. A job that could never start here (no nvidia-smi for a GPU job, more GPU
memory than the card has, a cap and reserve above the machine's whole memory) is refused before it is queued.
Exit status: the command's own (128 plus the signal number when a signal ended it, so 137 when its memory cap stopped
it; on Linux, when the cap stops only a process it left behind, after it has ended, its own status stays, and the
terminal and the log say the cap was reached; on Windows, 137 only when Windows reports the cap), 2 for a refused
request (a command that cannot be found or is not executable included, and one that fails to start, on every layer and
with memory groups on or off), 130 when interrupted while waiting. With --flatpak a signal to the whole job gives
the signal's number also when the job handles it."""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import datetime as dt
import errno
import functools
import hashlib
import json
import math
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path, PureWindowsPath

SYSTEM = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux" if sys.platform.startswith("linux") else sys.platform)
if SYSTEM != "windows":
    import fcntl

HERE = Path(__file__).resolve().parent
DEFAULT_STATE = (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "turnstile" if SYSTEM == "windows"
                 else Path.home() / ".local/state/turnstile")


def named(variable: str, default: Path) -> Path:
    """The file or folder an environment variable names: ~ is the user's own home folder, and an empty value is no value.
    ~name stays as it is: Windows would put in a folder beside the user's own, whether or not there is such a user."""
    value = os.environ.get(variable)
    if not value:
        return default
    own_home = value == "~" or value.startswith(("~/", "~\\") if SYSTEM == "windows" else "~/")
    return Path(os.path.expanduser(value) if own_home else value)


STATE = named("TURNSTILE_STATE", DEFAULT_STATE)  # main refuses a path that depends on the working folder
CONFIG = named("TURNSTILE_CONFIG", HERE / "turnstile.json")
REGISTRY = named("TURNSTILE_REGISTRY", HERE / "registry.json")
SMI = os.environ.get("TURNSTILE_SMI", "nvidia-smi")
UNITCTL = os.environ.get("TURNSTILE_UNITCTL", {"windows": "powershell", "macos": "launchctl"}.get(SYSTEM, "systemctl"))
MEMINFO = Path(os.environ.get("TURNSTILE_MEMINFO", "/proc/meminfo"))
CGROUPS = Path("/sys/fs/cgroup")
RANK = {"scheduled": 0, "research": 1, "other": 2}
GIB = 1 << 30
PR_SET_CHILD_SUBREAPER = 36
# What the checks before a job's turn run: this interpreter by its own path, isolated, doing nothing. A bare name such
# as "true" would be looked up on the PATH, and whatever stands there first would run before its turn, outside its caps.
NOOP = [sys.executable, "-I", "-S", "-c", ""]
# How a job runs: "linux" in a systemd scope; "session" (macOS) and "windows" under the internal step. On Linux,
# TURNSTILE_LAYER=session runs the macOS layer with /proc readers, for tests.
LAYERS = {"linux": ("linux", "session"), "macos": ("session",), "windows": ("windows",)}
LAYER = os.environ.get("TURNSTILE_LAYER") or LAYERS.get(SYSTEM, ("none",))[0]
if LAYER not in LAYERS.get(SYSTEM, ()):
    LAYER = "none"

# What a job declared with --flatpak may send on the session bus: named keyring calls, on the service's own object paths
# (which entry a program uses differs), and the signal that a prompt has ended. No --talk, --own or portal rule: even
# the user manager's public interface stays out of reach.
SECRET_ROOT = "/org/freedesktop/secrets"
FLATPAK_BUS_RULES = tuple(
    f"--call=org.freedesktop.secrets={interface}.{method}@{SECRET_ROOT}{path}"
    for interface, methods, path in (
        ("org.freedesktop.Secret.Service", ("OpenSession", "ReadAlias", "SearchItems", "Unlock", "GetSecrets", "CreateCollection"), ""),
        ("org.freedesktop.Secret.Collection", ("SearchItems", "CreateItem"), "/*"),
        ("org.freedesktop.Secret.Item", ("GetSecret", "SetSecret"), "/*"),
        ("org.freedesktop.Secret.Session", ("Close",), "/session/*"),
        ("org.freedesktop.Secret.Prompt", ("Prompt", "Dismiss"), "/prompt/*"),
        ("org.freedesktop.DBus.Properties", ("Get", "GetAll"), ""),
        ("org.freedesktop.DBus.Properties", ("Get", "GetAll"), "/*"),
    )
    for method in methods
) + (f"--broadcast=org.freedesktop.secrets=org.freedesktop.Secret.Prompt.Completed@{SECRET_ROOT}/prompt/*",)


def now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def utc_now() -> str:
    """The time a job begins to wait, in UTC whatever its time zone: the queue is ordered by this text."""
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


NUMBERS = ("normal_slots", "short_slots", "short_max_minutes", "stop_grace_seconds", "poll_seconds", "memory_margin_mib",
           "job_ram_gib", "worker_ram_gib", "ram_cap_max_gib", "ram_reserve_gib", "swap_cap_gib")
SETTINGS = {*NUMBERS, "purpose", "memory_groups", "windows"}
SELFTEST_FOLDER = "turnstile-selftest-"
NO_CAPS = "memory_groups is off in the settings, so jobs have no RAM cap and no processor limit"


@functools.cache
def json_file(path: Path) -> dict:
    """The settings or the registry, read once, so a later edit reaches later jobs only; a byte order mark, which some
    editors on Windows write, is passed over."""
    found = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(found, dict):
        raise ValueError("it holds no JSON object")
    return found


def config() -> dict:
    """The settings. ValueError names one whose value is of the wrong kind, such as a number in quotes."""
    cfg = json_file(CONFIG)
    for key in NUMBERS:
        whole = key.endswith("_slots")
        if key in cfg and not is_number(cfg[key], whole=whole):
            raise ValueError(f"{key} must be a {'whole ' if whole else ''}number, 0 or more, without quotes; it is {json.dumps(cfg[key])}")
    if QUIET_CHECK in cfg and not CONFIG.parent.name.startswith(SELFTEST_FOLDER):
        raise ValueError(f"{QUIET_CHECK} is for the self-test's own settings; take it out")
    if not isinstance(cfg.get("memory_groups", True), bool):  # "false" in quotes would count as true, and 0 as false
        raise ValueError(f"memory_groups must be true or false, without quotes; it is {json.dumps(cfg['memory_groups'])}")
    if not isinstance(cfg.get("windows", []), list):
        raise ValueError(f"windows must be a list, [] for none; it is {json.dumps(cfg['windows'])}")
    for w in cfg.get("windows", []):
        try:
            str(w["name"]), dt.time.fromisoformat(w["start"]), dt.time.fromisoformat(w["end"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f'a window needs a name, and a start and an end such as "05:55": {json.dumps(w)}') from None
        units = w.get("units", [])
        if not (isinstance(units, list) and all(isinstance(unit, str) for unit in units)):
            raise ValueError(f'a window\'s units must be a list of names such as ["nightly-job.service"]: {json.dumps(w)}')
    return cfg


def read_registry() -> dict:
    found = json_file(REGISTRY)
    projects = found.get("projects", [])
    if not (isinstance(projects, list) and all(isinstance(entry, dict) for entry in projects)):
        raise ValueError('projects must be a list of entries such as {"id": "my-project", "lane": "research", "status": "active"}')
    return found


def log(event: str, **fields) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now().isoformat(timespec="seconds"), "event": event, **fields}, ensure_ascii=False) + "\n")


def note(event: str, **fields) -> None:
    """log(), except that a failed write is dropped: for Turnstile's timers, its waits for a job's processes, its
    signal handlers and the steps that release a grant, which a log line must never stop."""
    with contextlib.suppress(OSError, ValueError, TypeError):
        log(event, **fields)


def say(text: str) -> None:
    """A message for the person at the terminal; a terminal that has gone away never stops Turnstile's own work."""
    with contextlib.suppress(OSError, ValueError):
        print(f"turnstile: {text}", file=sys.stderr, flush=True)


def alive(pid: int) -> bool:
    if SYSTEM == "windows":
        return win32().alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def proc_start(pid: int) -> str | None:
    """The process's start time (clock ticks after boot, field 22 of /proc/PID/stat; on Windows its creation time, on
    macOS libproc's start time); None when it cannot be read."""
    if SYSTEM in ("windows", "macos"):
        try:
            return (win32() if SYSTEM == "windows" else reader()).start(pid)
        except OSError:
            return None
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="latin-1")
    except OSError:
        return None
    fields = text[text.rfind(")") + 2:].split()
    return fields[19] if len(fields) > 19 else None


def running(pid: int | None, start: str | None = None) -> bool:
    """A process with this pid lives and, when its start time was recorded, is the same process: a pid the system has
    since given to another process does not count."""
    if not is_pid(pid) or not alive(pid):  # a record's damaged pid is no process
        return False
    return start is None or proc_start(pid) in (None, start)


def session_alive(session: int | None) -> bool:
    """Whether a process that is not a zombie still belongs to this session (field 6 of /proc/PID/stat); on macOS,
    whether the readers find one in it (MacReader.members, whose answer for a zombie is getsid's). The system gives a
    session's id to another process only after every process of the session has ended."""
    if not session:
        return False
    if SYSTEM == "macos":
        try:
            return bool(reader().members(session, {session}))
        except OSError:
            return True  # unreadable: the grant stays taken
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            text = stat.read_text(encoding="latin-1")
        except OSError:
            continue
        fields = text[text.rfind(")") + 2:].split()
        if len(fields) > 3 and fields[3] == str(session) and fields[0] != "Z":
            return True
    return False


def job_session(record: dict, sure: bool = False) -> int | None:
    """The session the record names, while that id is still the job's. The system gives a session's id to no new
    process while a process of the session lives, so the id comes round again only as the pid of a new process: a live
    process with that pid and another start than the job's own process (child_started) means the job's session has
    ended and the id is another's. With no process of that pid (the job's own process has gone; its session may live
    on) or with that same process, the id is the job's. Should a new process with that pid have started a session and
    ended already, leaving processes in it, that session is not told from the job's: it keeps the grant taken while it
    lives, and its processes are continued, which changes nothing for a process that is not stopped. A live process with
    that pid whose start, or the job's, cannot be read cannot be told either way: the id stays the job's, so the grant
    stays taken, but with sure, asked before a signal once Turnstile has waited for the step (whose pid may then have
    been given again), it is not the job's, and no signal goes to it."""
    session = record.get("session")
    if not is_pid(session):
        return None
    if record.get("child_pid") == session and alive(session):
        if not running(session, record.get("child_started")):
            return None
        if sure and None in (record.get("child_started"), proc_start(session)):
            return None
    return session


def job_alive(record: dict) -> bool:
    """A job lives while Turnstile or the job's own process does, while its session (job_session) still has processes,
    or while its memory group or Windows job object has processes or cannot be asked about: a job can outlive a killed
    terminal, and its other processes can outlive its main process. Only None means no memory group or no job object;
    any other name a record gives is asked about, or keeps the grant when it cannot be (a damaged record's)."""
    if running(record.get("pid"), record.get("pid_started")) or running(record.get("child_pid"), record.get("child_started")):
        return True
    if session_alive(job_session(record)):
        return True
    if record.get("job") is not None and job_count(record["job"]) != 0:  # Windows: the job object still counts processes
        return True
    return record.get("scope") is not None and scope_state(record["scope"]) != "ended"


def research_ok(project: str | None, registry: dict) -> tuple[bool, str]:
    """A research claim needs a registered project outside the support lane that is not closed."""
    if not project:
        return False, "the research class needs --project with a registry id"
    for p in registry.get("projects", []):
        if p.get("id") == project:
            if p.get("lane") == "support":
                return False, f"{project} is a support project, not research"
            if p.get("status") == "closed":
                return False, f"{project} is closed"
            return True, ""
    return False, f"{project} is not in the project registry"


def order(tickets: list[dict]) -> list[dict]:
    return sorted(tickets, key=lambda t: (RANK[t["class"]], t["enqueued_at"], t["id"]))


def window_block(at: dt.datetime, windows: list[dict], max_minutes: float, cls: str) -> dict | None:
    """The window a job may not start into: one open now, or one it would overlap given its declared maximum."""
    if cls == "scheduled":
        return None
    end_of_job = at + dt.timedelta(minutes=max_minutes)
    for w in windows:
        for day in (at.date() - dt.timedelta(days=1), at.date(), at.date() + dt.timedelta(days=1)):
            start = dt.datetime.combine(day, dt.time.fromisoformat(w["start"]), at.tzinfo)
            end = dt.datetime.combine(day, dt.time.fromisoformat(w["end"]), at.tzinfo)
            if end <= start:
                end += dt.timedelta(days=1)
            if start <= at < end or (at < start < end_of_job):
                return {"name": w["name"], "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes")}
    return None


RUNNING = ("active", "activating", "deactivating", "reloading", "refreshing")
ENDED = ("inactive", "failed")


def reserved_running(windows: list[dict]) -> str | None:
    """Why the reserved runs block a start now: one of them is still going (it may have started late, or run past its
    window's end), or their state cannot be read. Only the states in RUNNING and ENDED are read; any other answer, such
    as unknown, counts as unreadable."""
    units = [u for w in windows for u in w.get("units", [])]
    if not units:
        return None
    if SYSTEM in ("windows", "macos"):
        return reserved_running_elsewhere(units)
    try:
        r = subprocess.run([UNITCTL, "--user", "is-active", *units], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return "the state of the reserved runs cannot be read"
    states = r.stdout.split()
    if len(states) != len(units) or any(s not in RUNNING + ENDED for s in states):
        return "the state of the reserved runs cannot be read"
    running_units = [u for u, s in zip(units, states) if s in RUNNING]
    return f"reserved run {running_units[0]} is running" if running_units else None


def gpu_memory() -> dict:
    """Total, used and free MiB and the compute processes, from nvidia-smi; None values when it cannot be read."""
    try:
        g = subprocess.run([SMI, "--query-gpu=memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=20, check=True).stdout.strip().splitlines()[0]
        total, used, free = (int(x) for x in g.split(","))
        apps = subprocess.run([SMI, "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=20, check=True).stdout.strip().splitlines()
        procs = []
        for line in apps:
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 3 and parts[0].isdigit():
                # A process name can itself contain commas (a browser's command line), so the memory is the last field.
                name = ",".join(parts[1:-1]).strip()
                # On Windows it is a path, which can hold spaces; elsewhere the program's words may follow it.
                name = PureWindowsPath(name).name if SYSTEM == "windows" else os.path.basename((name.split() or [""])[0])
                procs.append({"pid": int(parts[0]), "name": name or "?",
                              "mib": int(parts[-1]) if parts[-1].isdigit() else None})
        return {"total": total, "used": used, "free": free, "procs": procs}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {"total": None, "used": None, "free": None, "procs": []}


def available_gib() -> float | None:
    """MemAvailable from /proc/meminfo in GiB (Windows: the physical memory available; macOS: the free percentage of
    physical memory); None when it cannot be read."""
    if SYSTEM in ("windows", "macos"):
        try:
            return (win32() if SYSTEM == "windows" else reader()).available_gib()
        except OSError:
            return None
    return meminfo_gib("MemAvailable")


def total_gib() -> float | None:
    """The machine's whole memory in GiB; None when it cannot be read."""
    if SYSTEM in ("windows", "macos"):
        try:
            return (win32() if SYSTEM == "windows" else reader()).total_gib()
        except OSError:
            return None
    return meminfo_gib("MemTotal")


def meminfo_gib(field: str) -> float | None:
    try:
        for line in MEMINFO.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{field}:"):
                return int(line.split()[1]) / (1 << 20)
    except (OSError, ValueError, IndexError):
        pass
    return None


def ram_short(cfg: dict, ram: float, hint: str = "") -> str | None:
    """Why a job with this cap cannot start yet: it waits until its cap fits in available memory beside the reserve.
    hint (ram_hint) follows the shortfall."""
    avail = available_gib()
    reserve = cfg.get("ram_reserve_gib", 12)
    if avail is None:
        return "available memory cannot be read"
    if avail - reserve < ram:
        return f"needs {ram:g} GiB of RAM beside a {reserve:g} GiB reserve, {avail:.1f} GiB available{hint}"
    return None


def ram_hint(a, default_key: str) -> str:
    """What a RAM shortfall adds for a job given no --ram: its cap is the settings' default, which it did not choose."""
    return "" if a.ram is not None else f" (the cap is the settings default {default_key}; give --ram GIB if the job needs less)"


def ram_cap(a, cfg: dict, default_key: str) -> tuple[float | None, str]:
    ram = a.ram if a.ram is not None else cfg.get(default_key, 8)
    top = cfg.get("ram_cap_max_gib", 44)
    if not 0 < ram <= top:
        return None, f"--ram must be above 0 and at most {top:g} GiB, so the rest stays free for the desktop and the agents"
    return ram, ""


def never_starts(cfg: dict, ram: float, cap_from: str, mem: int | None) -> str | None:
    """Why this job could never start here, whatever ends or frees memory, or None: it would wait without end, and a GPU
    job would keep every GPU job behind it waiting too. cap_from names what set its RAM cap; mem is a GPU job's --mem. A
    reading that fails refuses nothing, except that of the GPU where nvidia-smi is not there at all."""
    mac_gpu = SYSTEM == "macos" and mem is not None  # there a GPU job's --mem counts towards its RAM
    if mem is not None and not mac_gpu:
        gpu, margin = gpu_memory(), cfg.get("memory_margin_mib", 512)
        if gpu["free"] is None and shutil.which(SMI) is None:
            return f"run needs an NVIDIA card and {SMI}, which was not found; for a job without the GPU use cap"
        if gpu.get("total") is not None and mem + margin > gpu["total"]:
            return (f"--mem {mem} and the margin of {margin} MiB (memory_margin_mib) are more than the card's {gpu['total']} "
                    "MiB; give a smaller --mem")
    total, reserve = total_gib(), cfg.get("ram_reserve_gib", 12)
    if total is not None and ram + (mem / 1024 if mac_gpu else 0) + reserve > total:
        return (f"a cap of {ram:g} GiB ({cap_from}){f', --mem {mem} MiB' if mac_gpu else ''} and the reserve of {reserve:g} GiB "
                f"(ram_reserve_gib) are more than this machine's {total:.1f} GiB; give a smaller --ram, or lower the settings "
                f"in {CONFIG}")
    return None


def unknown_settings(cfg: dict) -> str:
    """The names in the settings that Turnstile does not know, such as one with a typing mistake, in a line; or nothing."""
    unknown = sorted(set(cfg) - SETTINGS)
    return f"Settings that Turnstile does not know, so without effect: {', '.join(unknown)}" if unknown else ""


def settings_notes(cfg: dict) -> list[str]:
    """What selftest says of the user's settings, as its checks run with settings of their own and pass whatever these are:
    jobs without caps, names without effect, and a job that gives no --ram refused on this machine."""
    notes = [f"{NO_CAPS}; this test switched the caps on for its own jobs only"] if not cfg.get("memory_groups", True) else []
    if unknown := unknown_settings(cfg):
        notes.append(unknown)
    refused = {}
    for key in ("job_ram_gib", "worker_ram_gib"):
        ram, why = ram_cap(argparse.Namespace(ram=None), cfg, key)
        if why := why or never_starts(cfg, ram, f"the settings default {key}", None):
            refused[key] = why
    if refused:
        notes.append(f"with these settings a job that gives no --ram is refused, by {' and '.join(refused)}: {next(iter(refused.values()))}")
    return notes


def state_problem() -> str | None:
    """Why the state folder cannot be made or written, or None."""
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=STATE):
            return None
    except OSError as error:
        return f"{STATE}: {error.strerror or error}; if an agent's sandbox blocks it, run Turnstile outside the sandbox"


def refuse_start(a, cfg: dict, ram: float, default_key: str, mem: int | None = None) -> bool:
    """The last refusals before anything is queued."""
    if refuse_without_flatpak(a, cfg) or refuse_without_group(cfg):
        return True
    cap_from = "--ram" if a.ram is not None else f"the settings default {default_key}"
    why = never_starts(cfg, ram, cap_from, mem) or state_problem()
    if why:
        say(f"refused: {why}")
    return bool(why)


def machine_threads() -> int | None:
    """The threads the machine reports, read from the system on Linux and macOS (sysconf's online processors, what
    os.cpu_count reads there when nothing overrides it). Not os.cpu_count itself: from Python 3.13 PYTHON_CPU_COUNT or
    -X cpu_count replaces its answer, so an inherited setting could raise every job's processor limit. On Windows, whose
    processor cap does not depend on the count (CPU_RATE) but whose self-test sizes its busy threads by it, Windows' own
    count of the active processors in every processor group. None when the count cannot be read."""
    if SYSTEM == "windows":
        try:
            return win32().threads()
        except OSError:
            return None
    if not hasattr(os, "sysconf"):
        return None
    try:
        threads = os.sysconf("SC_NPROCESSORS_ONLN")
    except (OSError, ValueError):
        return None
    return threads if threads > 0 else None


QUIET_CHECK = "selftest_memory_check"  # stands in the self-test's own settings only; config() refuses it in any other file


def cpu_quota() -> str | None:
    """Every memory group's processor limit, half the processor's time, as systemd's CPUQuota, where 100% is one
    thread's worth: half the threads the machine reports (machine_threads), so 1400% for 28. None when the count cannot
    be read."""
    threads = machine_threads()
    return f"{threads * 50}%" if threads else None


def grouped(cfg: dict, unit: str, ram: float, command: list[str], flatpak: bool = False,
            keep: tuple[int, ...] = ()) -> tuple[list[str], str | None]:
    """The command wrapped so systemd-run starts it in its own transient scope under the user manager, with hard RAM
    and swap caps and the processor limit (cpu_quota); OOMPolicy=kill stops all of the job's processes together when one
    of them is killed for memory (only the self-test's memory check, one process, takes "continue": systemd then does not
    close the scope as failed for memory, which a desktop would report); a RAM cap below 1 MiB is written as 1 MiB, never 0. Returns the command and the
    scope's unit name: None when memory groups are switched off
    in the settings, so the command runs as it is, with no limit, and on Windows and macOS, where the internal step
    keeps the caps (run_supervised). Raises RuntimeError when the thread count cannot be read, so no job starts in a
    memory group without its processor limit. With flatpak (--flatpak) the scope runs the guard's supervisor
    (flatpak_job), which starts the command; keep names the lock descriptors the supervisor passes on to it."""
    if not cfg.get("memory_groups", True) or LAYER != "linux":
        return command, None
    quota = cpu_quota()
    if quota is None:
        raise RuntimeError("the processor's thread count cannot be read, so the job's processor limit cannot be set")
    if flatpak:
        descriptors = [argument for fd in keep for argument in ("--keep-fd", str(fd))]
        command = [sys.executable, "-B", "-I", str(Path(__file__).resolve()), "_flatpak-job", "--unit", unit, *descriptors,
                   "--", *command]
    return ["systemd-run", "--user", "--scope", "--quiet", f"--unit={unit}", "-p", f"MemoryMax={max(1, int(ram * 1024))}M",
            "-p", f"MemorySwapMax={int(cfg.get('swap_cap_gib', 4) * 1024)}M", "-p", f"OOMPolicy={'continue' if cfg.get(QUIET_CHECK) is True else 'kill'}",
            "-p", f"CPUQuota={quota}",
            "--", *command], unit


def flatpak_folder(unit: str) -> Path:
    """The guard's folder for a job: a short name, since a socket's path may have at most about 100 characters."""
    return STATE.absolute() / "flatpak" / hashlib.sha256(unit.encode("utf-8")).hexdigest()[:12]


def flatpak_wrap(command: list[str], bus: Path, keep: tuple[int, ...] = ()) -> list[str]:
    """The command under bubblewrap: the same file system, with the filtered bus at the session bus's standard path and
    the user manager's private socket folder hidden, for the job and everything it starts. keep: the lock descriptors
    bubblewrap holds until the job has ended."""
    runtime = Path(f"/run/user/{os.getuid()}")
    sync = [argument for fd in keep for argument in ("--sync-fd", str(fd))]
    return ["bwrap", "--dev-bind", "/", "/", "--tmpfs", str(runtime / "systemd"),
            "--bind", str(bus), str(runtime / "bus"), "--setenv", "DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus",
            "--unsetenv", "DBUS_STARTER_ADDRESS", "--unsetenv", "DBUS_STARTER_BUS_TYPE", *sync, "--", *command]


def flatpak_problem(cfg: dict) -> str | None:
    """Why --flatpak cannot work here, or None. Asked only for a job that declares it, before it is queued or takes a
    slot."""
    if LAYER != "linux":
        return "--flatpak works on Linux only, with memory groups"
    if not cfg.get("memory_groups", True):
        return "--flatpak needs memory groups, and memory_groups is off in the settings"
    for binary in ("bwrap", "xdg-dbus-proxy"):
        if not shutil.which(binary):
            return f"--flatpak needs {binary}, which is not installed or not on the PATH"
    runtime = Path(f"/run/user/{os.getuid()}")
    bus = runtime / "bus"
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    if (os.environ.get("XDG_RUNTIME_DIR", str(runtime)) != str(runtime) or runtime.resolve() != runtime
            or (runtime / "systemd").resolve() != runtime / "systemd" or not (runtime / "systemd").is_dir()):
        return f"--flatpak needs the standard runtime folder {runtime} with its systemd folder"
    if (address.split(",guid=", 1)[0] != f"unix:path={bus}" or ";" in address
            or bus.is_symlink() or not bus.is_socket()):
        return f"--flatpak needs the standard session bus (DBUS_SESSION_BUS_ADDRESS=unix:path={bus})"
    if len(os.fsencode(flatpak_folder("probe") / "bus")) > 103:
        return "--flatpak needs a shorter state folder for its socket; set TURNSTILE_STATE to a shorter private folder"
    try:
        with open(os.devnull, "rb") as descriptor:
            result = subprocess.run(flatpak_wrap(NOOP, bus, (descriptor.fileno(),)), pass_fds=(descriptor.fileno(),),
                                    capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        return f"--flatpak cannot start bwrap ({type(error).__name__})"
    if result.returncode:
        return f"--flatpak: bwrap cannot hide the user manager or replace the session bus here ({result.stderr.strip()[:200]})"
    return None


def refuse_without_flatpak(a, cfg: dict) -> bool:
    why = flatpak_problem(cfg) if getattr(a, "flatpak", False) else None
    if why:
        say(f"refused: {why}. Do not start the Flatpak program outside its guard instead.")
    return bool(why)


def flatpak_proxy_command(bus: Path, ready_fd: int) -> list[str]:
    """The filtered bus, the same rules for every declared job. --log writes which messages went where, and names the job asked the bus
    about."""
    return ["xdg-dbus-proxy", os.environ["DBUS_SESSION_BUS_ADDRESS"], str(bus),
            f"--fd={ready_fd}", "--filter", "--log", *FLATPAK_BUS_RULES]


def flatpak_scope_busy(cgroup: Path, guards: set[int]) -> bool:
    """Whether the job's memory group still has a live process besides the guards, groups below it included. When its
    members cannot be read it counts as busy."""
    def unreadable(error):
        raise error

    try:
        # os.walk's onerror, unlike a glob, does not pass over a group below that cannot be read.
        paths = [Path(folder) / "cgroup.procs" for folder, _dirs, _files in os.walk(cgroup, onerror=unreadable)]
        if not paths:
            return True
        members = {int(pid) for path in paths for pid in path.read_text(encoding="ascii").split()}
        table = process_table()
    except (OSError, ValueError):
        return True
    return any(table.get(pid, (0, "?"))[1] != "Z" for pid in members - guards)


def flatpak_job(unit: str, command: list[str], keep: tuple[int, ...]) -> int:
    """The guard's supervisor (`turnstile.py _flatpak-job`), inside the job's scope: it starts the proxy, then the job,
    and stops the proxy once every process of the job has ended. Returns 2 when the guard could not be made or the
    command could not be started, so nothing of the job ran, and otherwise the job's own exit status, also when the
    proxy ended early. A signal to the whole job (signal_job) reaches the supervisor, bubblewrap and the proxy too: the
    job then loses its bus, its status is the signal's (143 for SIGTERM) even when it handles the signal, the socket
    stays, and the scope keeps the grant while any process of the job lives, as without the guard."""
    cgroup = cgroup_of(os.getpid())
    if cgroup is None or cgroup.name != f"{unit}.scope":
        say("refused: the --flatpak supervisor is not inside its job's memory group; it is started by Turnstile only")
        return 2
    folder = flatpak_folder(unit)
    proxy, payload, ready, peer, owns_folder = None, None, None, None, False
    try:
        folder.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.mkdir(mode=0o700)  # never another job's socket or log
        owns_folder = True
        bus = folder / "bus"
        with (folder / "proxy.log").open("xb") as output:
            # The proxy writes a byte here when it is ready, and ends when this connection closes.
            ready, peer = socket.socketpair()
            proxy = subprocess.Popen(flatpak_proxy_command(bus, peer.fileno()), pass_fds=(peer.fileno(),),
                                     stdout=output, stderr=subprocess.STDOUT)
            peer.close()
            if not select.select([ready], [], [], 10)[0] or not ready.recv(1) or proxy.poll() is not None or not bus.is_socket():
                say(f"refused: the --flatpak session bus did not become ready; nothing of the job runs (see {folder / 'proxy.log'})")
                return 2
            write_json(folder / "guard.json", {"unit": unit, "supervisor_pid": os.getpid(), "proxy_pid": proxy.pid,
                                               "bus_rules": list(FLATPAK_BUS_RULES)})
            report, write = os.pipe()  # as in run_child: a command that cannot be started is refused with 2 here too
            try:
                payload = subprocess.Popen(with_exec_step(flatpak_wrap(command, bus, keep), write), pass_fds=(*keep, write))
            finally:
                os.close(write)
                if payload is None:
                    os.close(report)
            why = exec_report(report, "bwrap could not start it")
            os.close(report)
            code = payload.wait()
            # The supervisor and the proxy are in the job's scope too; only these two do not count.
            while flatpak_scope_busy(cgroup, {os.getpid(), proxy.pid}):
                time.sleep(0.2)
            if why is not None:
                say(f"refused: the job's command cannot be started ({why}); nothing of it runs")
                return 2
            if proxy.poll() is not None:  # when it ended is not known; the job ran, so its own status stays
                say("the --flatpak session bus ended before the guard closed it, so the job may have run without the keyring "
                    f"for a time (see {folder / 'proxy.log'}); the exit status is the job's own")
            return 128 - code if code < 0 else code
    except (OSError, subprocess.SubprocessError, KeyError) as error:
        if payload is None:
            say(f"refused: the --flatpak guard failed ({type(error).__name__}; see {folder}); nothing of the job runs")
            return 2
        say(f"the --flatpak guard failed after the job had started ({type(error).__name__}; see {folder})")
        code = payload.wait()
        return 128 - code if code < 0 else code
    finally:
        # After a failure too, the bus stays until the job's processes have ended; only the guard's own proxy is stopped.
        if payload is not None:
            payload.wait()
            while flatpak_scope_busy(cgroup, {os.getpid(), proxy.pid}):
                time.sleep(0.2)
        if peer is not None:
            peer.close()
        if ready is not None:
            ready.close()
        if proxy is not None:
            if proxy.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    proxy.terminate()
            try:
                proxy.wait(timeout=5)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    proxy.kill()
                proxy.wait()
        if owns_folder:
            with contextlib.suppress(OSError):
                (folder / "bus").unlink(missing_ok=True)


def groups_problem(cfg: dict) -> str | None:
    """None when memory groups work here, or when they are switched off in the settings and Turnstile can adopt the
    job's processes instead; otherwise why neither works."""
    if LAYER != "linux":
        return layer_problem(cfg)
    if not cfg.get("memory_groups", True):
        return None if adopt_orphans() else "memory groups are off and the kernel refused to let Turnstile adopt the job's processes"
    if cpu_quota() is None:
        return "the processor's thread count cannot be read, so the job's processor limit cannot be set"
    # The job's own command line, so a systemd that does not know one of its settings is found here, not after the wait.
    command, _unit = grouped(cfg, f"turnstile-check-{time.time_ns()}-{os.getpid()}", 1 / 16, NOOP)
    try:
        r = subprocess.run([command[0], "--collect", *command[1:]], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"systemd-run cannot start: {exc}"
    return None if r.returncode == 0 else f"systemd-run failed: {r.stderr.strip()[:200] or r.returncode}"


def refuse_without_group(cfg: dict) -> bool:
    why = groups_problem(cfg)
    if why:
        way_out = (" Without a systemd user session, or with systemd older than 253, the machine's owner can set "
                   '"memory_groups": false in the settings; jobs then have no memory cap and no processor limit.'
                   if LAYER == "linux" and cfg.get("memory_groups", True) else "")
        print(f"turnstile: refused: no memory group for the job ({why}). Do not start the job without Turnstile. If an "
              f"agent's sandbox blocks it, run Turnstile outside the sandbox.{way_out}", file=sys.stderr)
    return bool(why)


def cgroup_of(pid: int) -> Path | None:
    try:
        line = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8").strip().splitlines()[0]
    except (OSError, ValueError, IndexError):  # ValueError: a file that is not UTF-8
        return None
    return CGROUPS / line.split("::", 1)[-1].lstrip("/")


def ram_now_gib(pid: int | None) -> float | None:
    cg = cgroup_of(pid) if is_pid(pid) and LAYER == "linux" else None
    try:
        return int((cg / "memory.current").read_text()) / GIB if cg else None
    except (OSError, ValueError):
        return None


def is_pid(x) -> bool:
    """A pid as a record names one: a whole number above 0 (not a bool, which JSON's true and false become), no larger
    than the system's type for a pid holds (pid_t, 2**31 - 1; on Windows a DWORD, 2**32 - 1), so that no call to the
    system overflows on it."""
    top = 0xFFFFFFFF if SYSTEM == "windows" else 0x7FFFFFFF
    return isinstance(x, int) and not isinstance(x, bool) and 0 < x <= top


def is_number(x, whole: bool = False) -> bool:
    """A count or a cap as a record or a ticket gives one: a number (with whole, a whole number), not a bool, finite and
    at or above 0. A whole number too large for a float is not one either (status formats a cap as a float)."""
    if not isinstance(x, int if whole else (int, float)) or isinstance(x, bool):
        return False
    try:
        return math.isfinite(float(x)) and x >= 0
    except OverflowError:
        return False


def tickets(clean: bool = True) -> list[dict]:
    """The waiting tickets in queue order. A ticket whose launcher has gone is left out, and with clean (waiting jobs)
    also removed; status lists with clean off, since it only reads. A file that is not a ticket Turnstile writes (a JSON
    object with a pid (is_pid), a known class, its time and its id, and the fields status prints as run writes them: an
    owner, the GPU memory in whole MiB, the declared maximum, and a project as text if any) is left out and left
    alone."""
    out = []
    for p in sorted((STATE / "queue").glob("*.json")):
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (isinstance(t, dict) and is_pid(t.get("pid")) and t.get("class") in RANK
                and isinstance(t.get("enqueued_at"), str) and isinstance(t.get("id"), str)
                and isinstance(t.get("owner"), str) and is_number(t.get("mem_mib"), whole=True)
                and is_number(t.get("max_minutes")) and isinstance(t.get("project"), (str, type(None)))):
            continue  # not a ticket Turnstile writes: neither queued nor removed
        if not running(t["pid"], t.get("pid_started")):
            if clean:
                p.unlink(missing_ok=True)
                log("stale_ticket_removed", ticket=t["id"], owner=t.get("owner"))
            continue
        out.append(t)
    return order(out)


def read_json(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def record_state(p: Path) -> tuple[str, dict | None]:
    """('none', None) when there is no record, ('ok', record) for a readable one (a JSON object naming a pid, is_pid),
    and ('unreadable', None) for anything else: a partial, damaged or foreign file is a record that cannot be read."""
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "none", None
    except (OSError, ValueError):
        return "unreadable", None
    try:
        record = json.loads(text)
    except ValueError:
        return "unreadable", None
    if not isinstance(record, dict) or not is_pid(record.get("pid")):
        return "unreadable", None
    return "ok", record


FAILED = (OSError, MemoryError)  # named here, since the Windows step may get no memory to make a tuple in (windows_step)
NO_MEMORY = (8, 14, 1455)  # Windows' own errors for it: not enough memory, out of memory, the commitment limit


def short_of_memory(error: BaseException) -> bool:
    """Whether a call failed for want of memory: Python's MemoryError, or the system's error for it as an OSError."""
    return (isinstance(error, MemoryError) or getattr(error, "winerror", None) in NO_MEMORY
            or getattr(error, "errno", None) == errno.ENOMEM)


def put_in_place(tmp, p) -> None:
    """Rename tmp over p. On Windows it is tried again for up to a second, since there a rename can fail for a moment
    while another process has the file open, and the internal step of a job at its memory cap may get no memory."""
    left = 20 if SYSTEM == "windows" else 1
    while left:
        try:
            os.replace(tmp, p)
            return
        except FAILED as error:
            left -= 1
            if not left or not (isinstance(error, PermissionError) or short_of_memory(error)):
                raise
            time.sleep(0.05)


def write_json(p: Path, record: dict) -> None:
    """Write a record whole: a temporary file beside it, flushed to disk, then renamed over it, so a reader sees the
    earlier record or the new one, never part of one. A failed write leaves the earlier record and no temporary file."""
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        put_in_place(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    with contextlib.suppress(OSError):
        folder = os.open(p.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)


def waiting_record(jid: str, kind: str, a, ram: float) -> tuple[Path, dict]:
    """Where a waiting job says why it waits, and what the record holds besides the reason (note_wait): not the command,
    which may hold a secret and which status does not show. The name ends in .wait, not .json as every record that
    decides a start does, so it can replace none of them, even where the folder is a link to theirs."""
    return STATE / "waiting" / f"{jid}.wait", {
        "id": jid, "kind": kind, "owner": a.owner, "pid": os.getpid(), "pid_started": proc_start(os.getpid()), "ram_gib": ram,
        "ram_default": a.ram is None, "max_minutes": a.max, "enqueued_at": utc_now()}


def note_wait(path: Path, record: dict, reason: str) -> None:
    """Record why the job waits, for `status`: its record with the current reason, written whole. A waiting job calls this
    at every look; it writes when the reason is not the one last written, so a write that failed is tried again. Before
    its first record it removes those whose job has gone. Whatever fails here, of whatever kind, leaves the wait as it
    is: the record serves the report alone, and the terminal line says the same."""
    if record.get("waiting_for") == reason:
        return
    with contextlib.suppress(Exception):
        if "waiting_for" not in record:
            path.parent.mkdir(parents=True, exist_ok=True)
            waiting_jobs(clean=True)
    with contextlib.suppress(Exception):
        write_json(path, {**record, "waiting_for": reason})
        record["waiting_for"] = reason


def waiting_jobs(clean: bool = False) -> list[dict]:
    """The records of the jobs waiting to start, oldest first. A record whose job has gone is left out, and with clean (a
    job about to wait) also removed; status lists with clean off, since it only reads. A file that is not such a record
    (a JSON object with a pid (is_pid), the id its name gives and a kind waiting_record is given) is left out and left
    alone. One whose launcher also has the record of a started job is left out: it stayed because its removal failed."""
    out = []
    try:
        paths = sorted((STATE / "waiting").glob("*.wait"))
    except OSError:
        paths = []
    for p in paths:
        r = read_json(p)
        if not (isinstance(r, dict) and is_pid(r.get("pid")) and isinstance(r.get("id"), str) and p.name == f"{r['id']}.wait"
                and r.get("kind") in ("gpu", "cap", "worker, normal", "worker, short")):
            continue
        if not running(r["pid"], r.get("pid_started")):
            if clean:
                with contextlib.suppress(OSError):
                    p.unlink(missing_ok=True)
            continue
        out.append(r)
    # Read after the waiting records, so a job that starts in between is not left standing as a waiting one.
    started = [r for folder in ("capped", "slots") for p in (STATE / folder).glob("*.json") if (r := record_state(p)[1])] if out else []
    out = [r for r in out if not any((s["pid"], s.get("pid_started")) == (r["pid"], r.get("pid_started")) for s in started)]
    return sorted(out, key=lambda r: (str(r.get("enqueued_at", "")), r["id"]))


def notify(text: str) -> None:
    if SYSTEM == "macos":
        script = f"display notification {json.dumps(text, ensure_ascii=False)} with title \"Turnstile\""
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
    elif shutil.which("notify-send"):
        subprocess.run(["notify-send", "Turnstile", text], capture_output=True, timeout=10)


def process_table() -> dict[int, tuple[int, str]]:
    """Every process's parent pid and state letter, read from /proc."""
    table = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            text = stat.read_text(encoding="latin-1")
        except OSError:
            continue
        fields = text[text.rfind(")") + 2:].split()
        if len(fields) > 1 and fields[1].isdigit():
            table[int(stat.parent.name)] = (int(fields[1]), fields[0])
    return table


def descendants(root: int) -> list[int]:
    """The processes below root in the process tree."""
    table, found, frontier = process_table(), set(), {root}
    while frontier:
        frontier = {pid for pid, (parent, _state) in table.items() if parent in frontier} - found
        found |= frontier
    return sorted(found)


def adopt_orphans() -> bool:
    """Make this process the parent of every process its job leaves behind (Linux PR_SET_CHILD_SUBREAPER), so that
    without a memory group Turnstile can still wait for all of them; False when the kernel refuses."""
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def wait_for_adopted(record: dict) -> None:
    """Without a memory group, keep the grant until every process the job left behind has ended. Turnstile adopted them
    (adopt_orphans), so they are its own children, and it reaps each one as it ends."""
    since, said = time.monotonic(), False
    while True:
        me = os.getpid()
        kids = [(pid, state) for pid, (parent, state) in process_table().items() if parent == me]
        if not kids:
            return
        for pid, state in kids:
            if state == "Z":
                with contextlib.suppress(ChildProcessError):
                    os.waitpid(pid, os.WNOHANG)
        if all(state == "Z" for _pid, state in kids):
            # The processes a reaped one left behind are adopted before it can be reaped, so look again at once.
            time.sleep(0.01)
            continue
        if not said and time.monotonic() - since > 1:
            say("the job's main process ended; waiting for the processes it left behind before releasing")
            note("waiting_for_processes", id=record.get("id"), owner=record.get("owner"))
            said = True
        time.sleep(0.2)


def scope_result(unit: str) -> str | None:
    """systemd's verdict on a finished job scope ('oom-kill' when its memory cap stopped it); clears a failed scope."""
    name = f"{unit}.scope"
    try:
        r = subprocess.run(["systemctl", "--user", "show", "-p", "Result", "--value", name], capture_output=True, text=True, timeout=20)
        subprocess.run(["systemctl", "--user", "reset-failed", name], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() or None


def scope_state(unit: str) -> str:
    """'running' while the job's memory group still has processes, 'ended' once systemd reports it inactive or failed,
    and 'unknown' when its state cannot be read: a timeout, a bus failure, a name that cannot be passed on (a damaged
    record's: one that is empty, not text, or has a NUL in it) or a state not in RUNNING or ENDED. systemd calls a unit
    that does not exist inactive, so an empty name (".scope") or one made text ("0.scope") would read as ended."""
    if not isinstance(unit, str) or not unit:
        return "unknown"
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", f"{unit}.scope"], capture_output=True, text=True, timeout=20)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "unknown"
    state = r.stdout.strip()
    return "running" if state in RUNNING else "ended" if state in ENDED else "unknown"


def signal_job(child: subprocess.Popen, unit: str | None, signum: int) -> None:
    """Signal the whole job: every process in its memory group (through systemd, also when the group's state cannot be
    read), or the job's own process when systemd refuses; without a memory group, the job's own process and every
    process Turnstile adopted from it."""
    if unit and scope_state(unit) != "ended":
        try:
            done = subprocess.run(["systemctl", "--user", "kill", f"--signal={signal.Signals(signum).name}", f"{unit}.scope"],
                                  capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            done = None
        if done is not None and done.returncode == 0:
            return
    if unit is None:
        for pid in descendants(os.getpid()):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signum)
    elif child.poll() is None:
        child.send_signal(signum)


def wait_for_scope(unit: str, record: dict) -> None:
    """Keep the grant until every process of the job has ended, not only its main process. A memory group whose state
    cannot be read counts as still running, so a systemctl timeout or bus failure never releases the grant early."""
    since, said, unread = time.monotonic(), False, False
    while (state := scope_state(unit)) != "ended":
        if state == "unknown" and not unread:
            say("the state of the job's memory group cannot be read; keeping its grant until it can be")
            note("scope_state_unreadable", id=record.get("id"), owner=record.get("owner"))
            unread = True
        elif state == "running" and not said and time.monotonic() - since > 1:
            say("the job's main process ended; waiting for its other processes before releasing")
            note("waiting_for_processes", id=record.get("id"), owner=record.get("owner"))
            said = True
        time.sleep(0.2)


def wait_until_ended(child: subprocess.Popen, unit: str | None, record: dict) -> None:
    """Return only once every process of the job has ended: its own process, then the rest of its memory group or,
    without one, the processes Turnstile adopted from it."""
    child.wait()
    if unit:
        wait_for_scope(unit, record)
    else:
        wait_for_adopted(record)


# Linux with memory groups on: the job starts through this step inside its scope (systemd-run --scope runs its command
# in place). It sets back what Python changes at its start and the job would otherwise inherit (the signals subprocess
# restores, and LC_CTYPE as Turnstile has it), writes "S" on the descriptor it is given, and execs the job; that
# descriptor closes on the exec, and a failed exec writes why on it first. So Turnstile knows whether the job started,
# and whether systemd-run started the step at all. The signals are the list CPython's own subprocess.py restores
# (restore_signals), SIGXFZ beside SIGXFSZ as CPython has them; each is set only where the signal module has it. The
# job's words come with % as %25 and $ as %24, and are turned back here: systemd-run replaces ${NAME}, $NAME and $$ in the
# words it is given (with --scope from systemd 258 on), so this text holds no dollar sign either.
EXEC_STEP = """import _signal, os, sys
fd, ctype = int(sys.argv[1]), sys.argv[2]
command = [word.replace("%24", chr(36)).replace("%25", "%") for word in sys.argv[3:]]
for name in ("SIGPIPE", "SIGXFZ", "SIGXFSZ"):
    if hasattr(_signal, name):
        _signal.signal(getattr(_signal, name), _signal.SIG_DFL)
if ctype == "-":
    os.environ.pop("LC_CTYPE", None)
else:
    os.environ["LC_CTYPE"] = ctype[1:]
os.set_inheritable(fd, False)
os.write(fd, b"S")
try:
    os.execvp(command[0], command)
except OSError as error:
    os.write(fd, f"{error}: {command[0]!r}".encode("utf-8", "replace")[:500])
    os._exit(127)
"""


def with_exec_step(cmd: list[str], fd: int) -> list[str]:
    """grouped()'s command with EXEC_STEP between systemd-run and the job, reporting on fd."""
    i = cmd.index("--")
    ctype = "=" + os.environ["LC_CTYPE"] if "LC_CTYPE" in os.environ else "-"
    return [*cmd[:i + 1], sys.executable, "-I", "-S", "-c", EXEC_STEP, str(fd), ctype,
            *(word.replace("%", "%25").replace("$", "%24") for word in cmd[i + 1:])]


def exec_report(fd: int, unstarted: str = "its memory group could not be started") -> str | None:
    """Why the job did not start in its memory group, from EXEC_STEP's report, read until the exec has closed it; None
    when the job started, or when the report cannot be read (the job may then run, so its wait goes on). unstarted: the
    reason when EXEC_STEP itself never ran."""
    data = b""
    try:
        while chunk := os.read(fd, 4096):
            data += chunk
    except OSError:
        return None
    if not data.startswith(b"S"):
        return unstarted
    return data[1:].decode("utf-8", "replace") or None


def refused_at_start(record: dict, error: BaseException | str) -> int:
    """A job whose command could not be started at all (not found, not executable, a command line Windows will not
    take; on Linux with memory groups on, also one whose memory group systemd-run could not start): no process of it
    runs, so its grant can go. Its status is 2, as for a request refused before its wait (main refuses a command it
    cannot find before any wait; this is for one that fails only when started)."""
    record["exit"] = 2
    say(f"refused: the job's command cannot be started ({error}); nothing of it runs")
    note("not_started", id=record.get("id"), owner=record.get("owner"), error=str(error)[:200])
    return 2


def terminal_reaches(pid: int) -> bool:
    """Whether a Ctrl+C in Turnstile's terminal goes to this process directly (it is in the foreground group there)."""
    try:
        tty = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
    except OSError:
        return False
    try:
        return os.tcgetpgrp(tty) == os.getpgid(pid)
    except OSError:
        return False
    finally:
        os.close(tty)


def interrupt_the_rest(pid: int, unit: str) -> None:
    """Pass a Ctrl+C on to the job's processes that the terminal does not reach: those in its memory group but in another
    process group than the job's own process (pid), such as what timeout runs. Until systemd-run has moved that process
    into the job's memory group, its group is the terminal's, which holds the person's other programs: then to none."""
    group = cgroup_of(pid)
    if group is None or group.name != f"{unit}.scope":
        return
    with contextlib.suppress(OSError):
        reached = os.getpgid(pid)
        for listed in group.rglob("cgroup.procs"):
            with contextlib.suppress(OSError):
                for other in map(int, listed.read_text().split()):
                    with contextlib.suppress(OSError):
                        if os.getpgid(other) != reached:
                            os.kill(other, signal.SIGINT)


def run_child(cmd: list[str], max_minutes: float, record: dict, unit: str | None = None, keep: tuple[int, ...] = (),
              on_start=None, on_overrun=None) -> int:
    """Run the job and return its exit status once all its processes have ended. keep passes lock descriptors to the
    job, so its processes hold the lock even if Turnstile itself is killed; unit names the job's memory group, whose
    peak use is recorded (without one, Turnstile waits for the processes it adopted from the job); on_overrun runs after
    the overrun report at the declared maximum, given a function that signals the whole job and an event that is set
    once the job has ended. A failure after the job has started (writing its record, starting a watcher) never ends the
    wait early, so the grant is never released while the job's processes live. With memory groups on, the job starts
    through EXEC_STEP inside its scope, so a command that cannot be started there is refused with 2, as without them.
    On Windows and macOS: run_supervised."""
    if LAYER != "linux":
        return run_supervised(cmd, max_minutes, record, keep=keep, on_start=on_start, on_overrun=on_overrun)
    child, pending = None, []

    def forward(signum, _frame):
        if child is None:
            pending.append(signum)
        elif unit and signum == signal.SIGINT and terminal_reaches(child.pid):  # a second one would cut off its clean end
            interrupt_the_rest(child.pid, unit)
        else:
            signal_job(child, unit, signum)

    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    report = write = None
    try:
        if unit:  # memory groups on: through EXEC_STEP, so a command that cannot be started is refused here too
            report, write = os.pipe()
            cmd = with_exec_step(cmd, write)
        child = subprocess.Popen(cmd, pass_fds=(*keep, write) if unit else keep, start_new_session=unit is None)
    except (OSError, ValueError) as error:  # nothing started, so nothing to wait for
        if report is not None:
            os.close(report)
        return refused_at_start(record, error)
    finally:
        if write is not None:
            os.close(write)
    finished, peak, timer, watcher, why = threading.Event(), {"bytes": None}, None, None, None
    try:
        for signum in pending:
            signal_job(child, unit, signum)
        record.update(child_pid=child.pid, child_started=proc_start(child.pid), scope=unit,
                      **({"session": child.pid} if unit is None else {}))
        if on_start:
            try:
                on_start()
            except OSError as error:
                say(f"the job started, but its record could not be written ({type(error).__name__}); it keeps its grant "
                    "until all its processes have ended")

        def watch():
            cg = None
            while not finished.is_set():
                if cg is None:
                    c = cgroup_of(child.pid)
                    cg = c if c is not None and c.name == f"{unit}.scope" else None
                if cg is not None:
                    try:
                        peak["bytes"] = int((cg / "memory.peak").read_text())
                    except (OSError, ValueError):
                        pass
                finished.wait(0.5)

        if unit:
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()

        def overrun():
            note("overrun", **{k: record.get(k) for k in ("id", "owner", "max_minutes")})
            if on_overrun:
                on_overrun(lambda signum: signal_job(child, unit, signum), finished)
                return
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                notify(f"{record['owner']}: job {record['id']} is past its declared {record['max_minutes']} min; it keeps running until the owner decides")

        timer = threading.Timer(max_minutes * 60, overrun)
        timer.daemon = True
        timer.start()
        if report is not None:
            why = exec_report(report)
        code = child.wait()
    finally:
        wait_until_ended(child, unit, record)
        finished.set()
        if timer:
            timer.cancel()
        if watcher:
            watcher.join(timeout=5)
        if report is not None:
            os.close(report)
    if why is not None:  # after the wait, so nothing of the job runs
        return refused_at_start(record, why)
    code = 128 - code if code < 0 else code
    record["exit"] = code
    record["peak_gib"] = round(peak["bytes"] / GIB, 2) if peak["bytes"] else None
    if unit and scope_result(unit) == "oom-kill":
        record["memory_cap_reached"] = True
        note("memory_cap_reached", **{k: record.get(k) for k in ("id", "owner", "ram_gib", "peak_gib")})
        say(f"the job reached its memory cap of {record.get('ram_gib')} GiB and was stopped, alone; the terminal and other "
            "jobs were not touched. Give it fewer parallel workers or a higher --ram within the settings' maximum.")
    return code


def wait_for_ram(cfg: dict, ram: float, hint: str, path: Path, record: dict) -> None:
    """Return once the cap fits beside the reserve; while it does not, say why on the terminal and in the waiting record
    at path, which the caller removes."""
    last = None
    while True:
        recover_stopped_jobs()
        reason = ram_short(cfg, ram, hint)
        if reason is None:
            return
        if reason != last:
            print(f"turnstile: waiting: {reason}", file=sys.stderr, flush=True)
            last = reason
        note_wait(path, record, reason)
        time.sleep(cfg.get("poll_seconds", 5))


def cmd_run(a) -> int:
    cfg = config()
    ram, why = ram_cap(a, cfg, "job_ram_gib")
    if ram is None:
        print(f"turnstile: refused: {why}", file=sys.stderr)
        return 2
    if a.cls == "research":
        ok, why = research_ok(a.project, read_registry())
        if ok and not a.task:
            ok, why = False, "the research class needs --task naming the task this job belongs to"
        if not ok:
            print(f"turnstile: refused: {why}", file=sys.stderr)
            return 2
    if refuse_start(a, cfg, ram, "job_ram_gib", a.mem):
        return 2
    (STATE / "queue").mkdir(parents=True, exist_ok=True)
    t = {"id": f"{time.time_ns()}-{os.getpid()}", "class": a.cls, "project": a.project, "task": a.task, "mem_mib": a.mem,
         "ram_gib": ram, "ram_default": a.ram is None, "max_minutes": a.max, "owner": a.owner, "pid": os.getpid(),
         "pid_started": proc_start(os.getpid()), "enqueued_at": utc_now(),
         "command": " ".join(a.command)[:200]}
    hint = ram_hint(a, "job_ram_gib")
    wait, waiter = waiting_record(t["id"], "gpu", a, ram)
    ticket = STATE / "queue" / f"{t['id']}.json"
    write_json(ticket, t)
    log("enqueued", ticket=t["id"], owner=a.owner, cls=a.cls, project=a.project, task=a.task, mem_mib=a.mem, ram_gib=ram,
        max_minutes=a.max)
    lock = Lock(STATE / "gpu.lock")
    last = None

    def leave(signum, _frame):
        for p in (ticket, wait):
            with contextlib.suppress(OSError):
                p.unlink(missing_ok=True)
        note("left_queue", ticket=t["id"], owner=a.owner, signal=signum)
        sys.exit(130)

    def blocked() -> str | None:
        if (STATE / "hold.json").exists():
            return "the owner holds the GPU"
        ahead = [x for x in tickets() if x["id"] != t["id"] and (RANK[x["class"]], x["enqueued_at"], x["id"]) < (RANK[a.cls], t["enqueued_at"], t["id"])]
        if ahead:
            return f"{len(ahead)} job(s) ahead"
        w = window_block(now(), cfg.get("windows", []), a.max, a.cls)
        if w:
            return f"reserved window {w['name']} ({w['start']} to {w['end']})"
        if a.cls != "scheduled" and (busy := reserved_running(cfg.get("windows", []))):
            return busy
        held, holder_record = record_state(STATE / "holder.json")
        if held == "unreadable":
            return f"the GPU holder record cannot be read ({STATE / 'holder.json'}); no GPU job starts until it is removed"
        if held == "ok" and job_alive(holder_record):
            return f"the GPU is still in use by {holder_record.get('owner', 'another')}'s job"
        if SYSTEM == "macos":
            # No reading of GPU memory on macOS; the GPU shares the machine's memory, so its --mem counts as RAM.
            return ram_short(cfg, ram + a.mem / 1024, hint)
        mem = gpu_memory()
        if mem["free"] is None:
            return "GPU memory cannot be read"
        if mem["free"] < a.mem + cfg.get("memory_margin_mib", 512):
            return f"needs {a.mem} MiB plus margin, {mem['free']} MiB free"
        return ram_short(cfg, ram, hint)

    signal.signal(signal.SIGTERM, leave)
    signal.signal(signal.SIGINT, leave)
    while True:
        recover_stopped_jobs()
        reason = blocked()
        if reason is None:
            if not lock.take():
                reason = "the GPU is running another job"
            else:
                # Hold and final admission share this lock until the holder is published.
                with Lock(STATE / "admission.lock") as admission:
                    admission.take(wait=True)
                    reason = blocked()
                    if reason is None:
                        ticket.unlink(missing_ok=True)
                        with contextlib.suppress(OSError):
                            wait.unlink(missing_ok=True)
                        started = now()
                        unit = f"turnstile-gpu-{t['id']}"
                        cmd, scope = grouped(cfg, unit, ram, a.command, getattr(a, "flatpak", False), (lock.keep(),))
                        record = {**t, "unit": unit, "scope": scope, "started_at": started.isoformat(timespec="seconds"),
                                  "expected_finish": (started + dt.timedelta(minutes=a.max)).isoformat(timespec="seconds")}
                        holder = STATE / "holder.json"
                        write_json(holder, record)
                        break
                lock.release()
        if reason != last:
            print(f"turnstile: waiting: {reason}", file=sys.stderr, flush=True)
            last = reason
        note_wait(wait, waiter, reason)
        time.sleep(cfg.get("poll_seconds", 5))
    log("started", ticket=t["id"], owner=a.owner, cls=a.cls, project=a.project, ram_gib=ram)
    try:
        return run_child(cmd, a.max, record, unit=scope, keep=(lock.keep(),), on_start=lambda: write_json(holder, record))
    finally:
        # The job and all its processes have ended (run_child returns or raises only then). Closing the descriptor lets
        # the lock go; an explicit unlock would also take it from a process that inherited the descriptor.
        with contextlib.suppress(OSError):
            holder.unlink(missing_ok=True)
        note("finished", ticket=t["id"], owner=a.owner, minutes=round((now() - started).total_seconds() / 60, 1),
             exit=record.get("exit"), peak_gib=record.get("peak_gib"))
        lock.close()


def cmd_cap(a) -> int:
    cfg = config()
    ram, why = ram_cap(a, cfg, "job_ram_gib")
    if ram is None:
        print(f"turnstile: refused: {why}", file=sys.stderr)
        return 2
    if refuse_start(a, cfg, ram, "job_ram_gib"):
        return 2
    jid = f"{time.time_ns()}-{os.getpid()}"
    wait, waiter = waiting_record(jid, "cap", a, ram)

    def leave(signum, _frame):
        with contextlib.suppress(OSError):
            wait.unlink(missing_ok=True)
        note("left_queue", ticket=jid, owner=a.owner, signal=signum)
        sys.exit(130)

    signal.signal(signal.SIGTERM, leave)
    signal.signal(signal.SIGINT, leave)
    wait_for_ram(cfg, ram, ram_hint(a, "job_ram_gib"), wait, waiter)
    with contextlib.suppress(OSError):
        wait.unlink(missing_ok=True)
    (STATE / "capped").mkdir(parents=True, exist_ok=True)
    info = STATE / "capped" / f"{jid}.json"
    started = now()
    unit = f"turnstile-cap-{jid}"
    cmd, scope = grouped(cfg, unit, ram, a.command, getattr(a, "flatpak", False))
    record = {"id": jid, "owner": a.owner, "pid": os.getpid(), "pid_started": proc_start(os.getpid()), "ram_gib": ram,
              "max_minutes": a.max, "unit": unit, "scope": scope, "started_at": started.isoformat(timespec="seconds"),
              "command": " ".join(a.command)[:200]}
    write_json(info, record)
    log("cap_started", id=jid, owner=a.owner, ram_gib=ram, max_minutes=a.max)
    try:
        return run_child(cmd, a.max, record, unit=scope, on_start=lambda: write_json(info, record))
    finally:
        with contextlib.suppress(OSError):
            info.unlink(missing_ok=True)
        note("cap_finished", id=jid, owner=a.owner, minutes=round((now() - started).total_seconds() / 60, 1),
             exit=record.get("exit"), peak_gib=record.get("peak_gib"))


def take_slot(name: str, unreadable: list | None = None):
    """The slot's lock file, open and locked, or None when the slot is taken. A slot is taken while its lock is held,
    while its record names a job that still lives (a short run's launcher can die after moving the run to a normal slot,
    and the run's processes did not inherit that later lock), and while its record cannot be read, which adds the slot's
    name to unreadable."""
    f = Lock(STATE / "slots" / f"{name}.lock")
    if not f.take():
        f.close()
        return None
    state, held = record_state(STATE / "slots" / f"{name}.json")
    if state == "unreadable" or (state == "ok" and job_alive(held)):
        f.close()  # no other descriptor shares this new one, so closing it lets the lock go
        if state == "unreadable" and unreadable is not None:
            unreadable.append(name)
        return None
    return f


def cmd_worker(a) -> int:
    cfg = config()
    if a.kind == "short" and a.max > cfg.get("short_max_minutes", 15):
        print(f"turnstile: refused: a short run is declared for at most {cfg.get('short_max_minutes', 15)} minutes", file=sys.stderr)
        return 2
    ram, why = ram_cap(a, cfg, "worker_ram_gib")
    if ram is None:
        print(f"turnstile: refused: {why}", file=sys.stderr)
        return 2
    if refuse_start(a, cfg, ram, "worker_ram_gib"):
        return 2
    n = cfg.get("normal_slots", 6) if a.kind == "normal" else cfg.get("short_slots", 2)
    (STATE / "slots").mkdir(parents=True, exist_ok=True)
    hint = ram_hint(a, "worker_ram_gib")
    wait, waiter = waiting_record(f"{time.time_ns()}-{os.getpid()}", f"worker, {a.kind}", a, ram)

    def leave(signum, _frame):
        with contextlib.suppress(OSError):
            wait.unlink(missing_ok=True)
        note("left_queue", kind=a.kind, owner=a.owner, signal=signum)
        sys.exit(130)

    signal.signal(signal.SIGTERM, leave)
    signal.signal(signal.SIGINT, leave)
    last = None
    while True:
        recover_stopped_jobs()
        reason = ram_short(cfg, ram, hint)
        unreadable = []
        if reason is None:
            for i in range(n):
                f = take_slot(f"{a.kind}-{i}", unreadable)
                if f is None:
                    continue
                with contextlib.suppress(OSError):
                    wait.unlink(missing_ok=True)
                info = STATE / "slots" / f"{a.kind}-{i}.json"
                started = now()
                unit = f"turnstile-{a.kind}-{i}-{time.time_ns()}"
                cmd, scope = grouped(cfg, unit, ram, a.command, getattr(a, "flatpak", False), (f.keep(),))
                record = {"id": f"{a.kind}-{i}", "owner": a.owner, "pid": os.getpid(), "pid_started": proc_start(os.getpid()),
                          "ram_gib": ram, "max_minutes": a.max, "unit": unit, "scope": scope,
                          "started_at": started.isoformat(timespec="seconds"), "command": " ".join(a.command)[:200]}
                write_json(info, record)
                log("slot_taken", slot=record["id"], owner=a.owner)
                extra = []  # a normal slot taken at a short run's deadline, with its record

                def deadline(signal_job_fn, finished):
                    """A short run still going at its deadline also takes a free normal slot (its short slot stays taken
                    until it ends, so it is never under-counted), or is stopped: when no normal slot is free, or when the
                    normal slot's record cannot be written (without it the slot would not stay taken if Turnstile died). It
                    is asked to end (SIGTERM), then ended (SIGKILL) if it is still going stop_grace_seconds later; each
                    signal goes before its log line, and a failed log or terminal write stops neither. Either way its
                    slots stay taken until all its processes have ended."""
                    try:
                        for j in range(cfg.get("normal_slots", 6)):
                            g = take_slot(f"normal-{j}")
                            if g is None:
                                continue
                            moved = STATE / "slots" / f"normal-{j}.json"
                            try:
                                write_json(moved, {**record, "id": f"normal-{j}", "moved_from": record["id"]})
                            except OSError:
                                g.close()
                                with contextlib.suppress(OSError):
                                    moved.unlink(missing_ok=True)
                                note("short_run_not_moved", slot=f"normal-{j}", owner=a.owner, short_slot=record["id"])
                                break
                            extra.append((g, moved))
                            note("short_run_moved", slot=f"normal-{j}", owner=a.owner, short_slot=record["id"])
                            say(f"the short run is past its {a.max:g} min deadline; it now also holds normal-{j}")
                            return
                    except OSError as error:
                        note("short_run_slot_error", owner=a.owner, short_slot=record["id"], error=type(error).__name__)
                    with contextlib.suppress(OSError, subprocess.SubprocessError):
                        signal_job_fn(signal.SIGTERM)
                    note("short_run_stopped", owner=a.owner, short_slot=record["id"])
                    say("the short run is past its deadline and has no normal slot; it was asked to stop")
                    grace = cfg.get("stop_grace_seconds", 30)
                    if not finished.wait(grace):
                        signal_job_fn(KILL)
                        note("short_run_killed", owner=a.owner, short_slot=record["id"], grace_seconds=grace)
                        say(f"the short run was still going {grace:g} s after it was asked to stop; it was ended")

                try:
                    return run_child(cmd, a.max, record, unit=scope, keep=(f.keep(),), on_start=lambda: write_json(info, record),
                                     on_overrun=deadline if a.kind == "short" else None)
                finally:
                    # All the job's processes have ended; closing the descriptors lets the slots go.
                    for g, gi in extra:
                        with contextlib.suppress(OSError):
                            gi.unlink(missing_ok=True)
                        g.close()
                    with contextlib.suppress(OSError):
                        info.unlink(missing_ok=True)
                    f.close()
                    note("slot_returned", slot=record["id"], owner=a.owner, minutes=round((now() - started).total_seconds() / 60, 1),
                         exit=record.get("exit"), peak_gib=record.get("peak_gib"))
            reason = f"all {n} {a.kind} slots in use"
            if unreadable:
                reason += (f"; the record of {', '.join(unreadable)} cannot be read, so that slot stays taken until "
                           f"someone removes it from {STATE / 'slots'}")
        if reason != last:
            print(f"turnstile: waiting: {reason}", file=sys.stderr, flush=True)
            last = reason
        note_wait(wait, waiter, reason)
        time.sleep(cfg.get("poll_seconds", 5))


def is_the_job_s(record: dict, pid: int) -> bool:
    """Whether a process the GPU names belongs to this job: its own process or Turnstile, one in its memory group, or
    without one in its session. On Windows only the first two can be told."""
    if pid in (record.get("pid"), record.get("child_pid")):
        return True
    if record.get("scope"):
        group = cgroup_of(pid)
        return group is not None and f"{record['scope']}.scope" in group.parts
    try:
        return (session := job_session(record)) is not None and os.getsid(pid) == session
    except OSError:
        return False


def local_time(text: str) -> str:
    """A record's time as status prints it: local, to the second; a text that is no time as it stands."""
    try:
        text = dt.datetime.fromisoformat(text).astimezone().isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return text[:19]


def told(record: dict, key: str) -> str:
    """A record's field as status prints it; "unknown" when the record lacks it (record_state asks only for a pid)."""
    return "unknown" if record.get(key) is None else str(record[key])


def wait_note(record: dict) -> str:
    """A waiting job's RAM cap and why it waits, as far as its records name them."""
    out = ""
    if is_number(record.get("ram_gib")):
        out = f", RAM cap {record['ram_gib']:g} GiB" + (" (settings default)" if record.get("ram_default") is True else "")
    if isinstance(record.get("waiting_for"), str):
        out += f"; waiting: {record['waiting_for']}"
    return out


def ram_note(record: dict) -> str:
    used = ram_now_gib(record.get("child_pid"))
    cap = record.get("ram_gib") if is_number(record.get("ram_gib")) else None
    gone = record.get("pid") and not alive(record["pid"])
    return (f"; RAM {used:.1f} of {cap:g} GiB" if used is not None and cap else f"; RAM cap {cap:g} GiB" if cap else "") + \
        ("; Turnstile itself has gone, the job still runs" if gone else "")


def cmd_status(_a) -> int:
    """Show the state. Status only reads: it changes and removes nothing. A holder record it reads as stale may already
    have been replaced by a new job's record, which is then all that keeps the GPU taken once that job's launcher and
    main process are gone; so a stale record is only left out of the report, and the next GPU job replaces it."""
    cfg = config()
    hold_on = (STATE / "hold.json").exists()  # as run: no GPU job starts while the hold's record is there
    hold = read_json(STATE / "hold.json") if hold_on else None
    held, holder = record_state(STATE / "holder.json")
    if holder and not job_alive(holder):
        holder = None
    if isinstance(hold, dict):
        since = f"on since {hold.get('since') or 'an unknown time'}" + (f" ({hold['note']})" if hold.get("note") else "")
    else:
        since = f"on (its record cannot be read: {STATE / 'hold.json'}; it holds until it is removed)"
    print("Owner's hold: " + ((since + ("; not ready: the GPU holder record cannot be read" if held == "unreadable"
                                        else "; ready, no Turnstile job is running" if not holder
                                        else f"; not ready yet, {told(holder, 'owner')} is still running"))
                              if hold_on else "off"))
    if held == "unreadable":
        print(f"GPU: the holder record cannot be read ({STATE / 'holder.json'}); no GPU job starts until it is removed")
    elif holder:
        print(f"GPU: running {told(holder, 'owner')} ({told(holder, 'class')}"
              f"{', ' + told(holder, 'project') if holder.get('project') else ''}), started {told(holder, 'started_at')}, "
              f"expected to finish by {told(holder, 'expected_finish')}{ram_note(holder)}")
    else:
        print("GPU: no Turnstile job running")
    queue = tickets(clean=False) if (STATE / "queue").exists() else []
    waits = waiting_jobs()
    # A ticket's reason comes only from its own launcher's record: the same id and the same process.
    reasons = {(r["id"], r["pid"], str(r.get("pid_started"))): r.get("waiting_for") for r in waits if r["kind"] == "gpu"}
    print(f"Waiting: {len(queue)}" + "".join(f"\n  {i + 1}. {t['owner']} ({t['class']}{', ' + t['project'] if t.get('project') else ''}), "
                                              f"{t['mem_mib']} MiB, {t['max_minutes']} min, queued {local_time(t['enqueued_at'])}"
                                              f"{wait_note({**t, 'waiting_for': reasons.get((t['id'], t['pid'], str(t.get('pid_started'))))})}" for i, t in enumerate(queue)))
    others = [r for r in waits if r["kind"] != "gpu"]
    print(f"Waiting without GPU: {len(others)}" + "".join(
        f"\n  {told(r, 'owner')} ({r['kind']}), {told(r, 'max_minutes')} min, queued {local_time(told(r, 'enqueued_at'))}{wait_note(r)}"
        for r in others))
    w = window_block(now(), cfg.get("windows", []), 0, "other")
    nxt = window_block(now(), cfg.get("windows", []), 24 * 60, "other")
    print("Reserved window: " + (f"open now, {w['name']}, until {w['end']}" if w else f"next {nxt['name']}, {nxt['start']} to {nxt['end']}" if nxt else "none"))
    print("Reserved runs: " + (reserved_running(cfg.get("windows", [])) or "none running"))
    mem = gpu_memory()
    if mem["free"] is None:
        print("GPU memory: cannot be read")
    else:
        outside = [p for p in mem["procs"] if not (holder and is_the_job_s(holder, p["pid"]))]
        unsure = " (may include the running job's own)" if SYSTEM == "windows" and holder and outside else ""
        print(f"GPU memory: {mem['used']} of {mem['total']} MiB used, {mem['free']} free; outside Turnstile{unsure}: "
              + (", ".join(f"{p['name']} " + ("(memory not given)" if p["mib"] is None else f"{p['mib']} MiB") for p in outside)
                 or "none"))
    avail = available_gib()
    print("RAM: " + (f"{avail:.1f} GiB available, {cfg.get('ram_reserve_gib', 12):g} GiB kept in reserve" if avail is not None else "cannot be read")
          + ("" if cfg.get("memory_groups", True) else f"; {NO_CAPS}"))
    capped, broken = [], []
    for p in (sorted((STATE / "capped").glob("*.json")) if (STATE / "capped").exists() else []):
        state, r = record_state(p)
        if state == "ok" and job_alive(r):
            capped.append(r)
        elif state == "unreadable":
            broken.append(p)
    print(f"Capped jobs without GPU: {len(capped)}" + "".join(f"\n  {told(r, 'owner')} since {told(r, 'started_at')}{ram_note(r)}"
                                                           for r in capped)
          + "".join(f"\n  {p.stem}: record cannot be read ({p})" for p in broken))
    for kind, n in (("normal", cfg.get("normal_slots", 6)), ("short", cfg.get("short_slots", 2))):
        paths = sorted((STATE / "slots").glob(f"{kind}-*.json")) if (STATE / "slots").exists() else []
        states = [(p, *record_state(p)) for p in paths]
        lines = [f"\n  {told(h, 'id')}: {told(h, 'owner')} since {told(h, 'started_at')}" for _p, s, h in states
                 if s == "ok" and job_alive(h)]
        lines += [f"\n  {p.stem}: record cannot be read ({p}); the slot stays taken until it is removed"
                  for p, s, _h in states if s == "unreadable"]
        print(f"Worker slots ({kind}): {len(lines)} of {n} in use" + "".join(lines))
    steps = sorted((STATE / "jobs").glob("*.step.json")) if (STATE / "jobs").exists() else []
    if unread_steps := [p for p in steps if record_state(p)[0] == "unreadable"]:
        print(f"Step records that cannot be read: {len(unread_steps)}" + "".join(
            f"\n  {p.name}: {p}; the recovery cannot use it, so remove it once its job has ended" for p in unread_steps))
    if unknown := unknown_settings(cfg):
        print(unknown)
    print(f"State folder (each one is a queue of its own): {STATE}")
    return 0


def cmd_hold(a) -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    with Lock(STATE / "admission.lock") as admission:
        admission.take(wait=True)
        write_json(STATE / "hold.json", {"since": now().isoformat(timespec="seconds"), "note": a.note})
        log("hold", note=a.note)
        held, holder = record_state(STATE / "holder.json")
    if held == "unreadable":
        after = f" The GPU holder record cannot be read ({STATE / 'holder.json'}); no GPU job starts until it is removed."
    elif held == "ok" and job_alive(holder):
        after = (f" Still running: {holder.get('owner', 'another')}, expected to finish by "
                 f"{holder.get('expected_finish', 'an unknown time')}.")
    else:
        after = " Nothing is running."
    print("Held. No new GPU job will start." + after)
    return 0


def cmd_release(_a) -> int:
    (STATE / "hold.json").unlink(missing_ok=True)
    log("release")
    print("Released. Queued GPU jobs may start.")
    return 0


# Windows and macOS ---------------------------------------------------------------------------------------------------
#
# Linux runs every job in a systemd scope (grouped, run_child). macOS (the "session" layer) and Windows have no systemd,
# so every job runs under Turnstile's internal step, `turnstile.py _job`, which holds the job's caps and stays until
# every process of the job has ended. TURNSTILE_LAYER=session runs the macOS layer on Linux, with /proc readers in place
# of libproc: for tests. Structures use fixed-width types, never ctypes.wintypes, whose sizes follow the machine the code
# runs on.

STOP = signal.SIGTERM
KILL = getattr(signal, "SIGKILL", 9)
TICK = 0.1  # macOS: the internal step samples the job every TICK seconds
BURST_SECONDS = 0.5  # macOS: how far ahead of its processor limit a job may run before it is stopped
UNREAD_SECONDS = 0.3  # macOS: how long the use of a live process of the job may stay unreadable before the job is stopped
CPU_RATE = 5000  # Windows: the processor limit, half of all processors' cycles, in cycles per 10,000
LEFT_BEHIND = 6  # Windows: how many readings in a row, a fifth of a second apart, show a job left without its step
CREATE_NEW_PROCESS_GROUP, CTRL_BREAK_EVENT, ALL_PROCESSOR_GROUPS = 0x00000200, 1, 0xFFFF
GENERIC_READ, GENERIC_WRITE, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL = 0x80000000, 0x40000000, 4, 0x80
SYNCHRONIZE, PROCESS_QUERY_LIMITED_INFORMATION = 0x00100000, 0x1000
JOB_OBJECT_QUERY, JOB_OBJECT_TERMINATE = 0x0004, 0x0008
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_CPU_RATE_CONTROL_ENABLE, JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 0x1, 0x4
JOB_BASIC_ACCOUNTING, JOB_ASSOCIATE_COMPLETION_PORT, JOB_EXTENDED_LIMIT, JOB_CPU_RATE_CONTROL = 1, 7, 9, 15
JOB_OBJECT_MSG_JOB_MEMORY_LIMIT = 10
ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION, ERROR_ALREADY_EXISTS = 2, 5, 32, 183
WAIT_OBJECT_0, WAIT_TIMEOUT, WAIT_FAILED = 0x00000000, 0x00000102, 0xFFFFFFFF
INVALID_HANDLE = ctypes.c_void_p(-1).value
PROC_PIDTBSDINFO, RUSAGE_INFO_V1 = 3, 1
_layers: dict = {}


class Lock:
    """An advisory lock on a file in the state folder; it binds only processes that use Turnstile. Linux and macOS: an
    flock on a descriptor opened now, which the job inherits (pass_fds), so its processes keep the lock after Turnstile
    is killed. Windows: the file opened with no sharing, so no second open succeeds while any handle to it lives; the
    job's internal step inherits the handle (handle_list), passes it on to the job and keeps it until the job has ended."""

    def __init__(self, path: Path):
        self.path, self.handle = path, None
        self.file = open(path, "a") if SYSTEM != "windows" else None

    def take(self, wait: bool = False) -> bool:
        if self.file is not None:
            try:
                fcntl.flock(self.file, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True
        while True:
            self.handle = win32().open_alone(self.path)
            if self.handle is not None or not wait:
                return self.handle is not None
            time.sleep(0.05)

    def release(self) -> None:
        if self.file is not None:
            fcntl.flock(self.file, fcntl.LOCK_UN)
        else:
            self.close()

    def keep(self) -> int:
        """What the job inherits: the descriptor, or on Windows the handle."""
        return self.file.fileno() if self.file is not None else self.handle

    def close(self) -> None:
        if self.file is not None:
            self.file.close()
        elif self.handle is not None:
            win32().close(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def win32() -> "Win32":
    if "win32" not in _layers:
        _layers["win32"] = Win32()
    return _layers["win32"]


def reader():
    """The process readers: libproc on macOS, /proc on Linux (for TURNSTILE_LAYER=session)."""
    if "reader" not in _layers:
        _layers["reader"] = MacReader() if SYSTEM == "macos" else ProcReader()
    return _layers["reader"]


def layer_problem(cfg: dict) -> str | None:
    """groups_problem() on Windows and macOS: None when the layer can run a job with its caps here, else why not."""
    if LAYER == "none":
        return f"Turnstile runs on Linux, Windows and macOS, not on {SYSTEM}"
    try:
        if LAYER == "windows":
            win32()
        else:
            reader().members(os.getsid(0), {os.getpid()})
    except (OSError, AttributeError) as error:
        return f"the {SYSTEM} process readers cannot be used ({error})"
    if cfg.get("memory_groups", True) and LAYER == "session" and not machine_threads():
        return "the processor's thread count cannot be read, so the job's processor limit cannot be set"
    return None


def reserved_running_elsewhere(units: list[str]) -> str | None:
    """reserved_running() on Windows, where a unit is a Task Scheduler task's name, read with PowerShell's
    Get-ScheduledTask (Running or Queued: running; Ready or Disabled: ended), and on macOS, where it is a launchd label,
    read with `launchctl list LABEL` (a PID while the job runs, none once it has ended). Anything else, a failed call
    or a label launchd does not know included, counts as unreadable."""
    unreadable, running = "the state of the reserved runs cannot be read", []
    try:
        if SYSTEM == "windows":
            names = ",".join("'" + u.replace("'", "''") + "'" for u in units)
            script = ("foreach ($n in @(" + names + ")) { try { [string](Get-ScheduledTask -TaskName $n -ErrorAction Stop).State }"
                      " catch { 'unreadable' } }")
            r = subprocess.run([UNITCTL, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                               timeout=60)
            states = r.stdout.split()
            if r.returncode != 0 or len(states) != len(units) or any(s not in ("Running", "Queued", "Ready", "Disabled")
                                                                     for s in states):
                return unreadable
            running = [u for u, s in zip(units, states) if s in ("Running", "Queued")]
        else:
            for u in units:
                r = subprocess.run([UNITCTL, "list", u], capture_output=True, text=True, timeout=20)
                if r.returncode != 0:
                    return unreadable
                if re.search(r'"PID"\s*=\s*\d+', r.stdout):
                    running.append(u)
    except (OSError, subprocess.SubprocessError):
        return unreadable
    return f"reserved run {running[0]} is running" if running else None


def job_name(name: str) -> str:
    """The Windows job object's name, in the session's namespace."""
    return f"Local\\{name}"


def job_count(name: str) -> int | None:
    """The live processes of the named Windows job object: 0 once it is gone, None when that cannot be read, as for a
    name that is empty, is not text or has a NUL in it (a damaged record's): ctypes would pass the part before the NUL,
    so the count would be another job's, or 0 for a job that may still run, and what Windows answers for an empty name
    has not been tried."""
    if not isinstance(name, str) or not name or "\x00" in name:
        return None
    return win32().job_count(name) if SYSTEM == "windows" else None


def signal_session(session: int, signum: int, members=None) -> int:
    """Every process of the job's session (macOS), or the members given: continued first, since the processor limit may
    have stopped it and a stopped process would not act on the signal, then sent signum. When the session's membership
    cannot be read whole, the processes that could be read as its members are signalled. Returns how many processes a
    signal reached."""
    if members is None:
        try:
            members = reader().members(session, {session})
        except OSError as error:  # Unreadable: those read as the session's are in it
            members = getattr(error, "members", [])
    reached = 0
    for pid in members:
        went = False
        for s in ((signal.SIGCONT, signum) if signum != signal.SIGCONT else (signum,)):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, s)
                went = True
        reached += went
    return reached


_continued: set = set()


def recover_stopped(record) -> None:
    """The session layer (macOS): when a job's launcher and its internal step have both gone while the job's session
    still has processes, those processes are continued (SIGCONT), since the step may have stopped them under its
    processor limit and nothing else would continue them. They then run without the step's caps, which ended with it,
    and their grant stays taken until they end. Only the Turnstile commands that wait (run, cap, worker) do this, at
    every look; status only reads. Turnstile says so once a signal has reached one of the processes; until then it
    tries again at every look. A session id that has since been given to another session (job_session) is left
    alone."""
    if LAYER != "session" or not isinstance(record, dict) or (session := job_session(record)) is None:
        return
    if running(record.get("pid"), record.get("pid_started")) or running(record.get("child_pid"), record.get("child_started")):
        return
    if session_alive(session) and signal_session(session, signal.SIGCONT) and session not in _continued:
        _continued.add(session)
        note("left_stopped_continued", id=record.get("id"), owner=record.get("owner"), session=session)
        say(f"the launcher and internal step of {record.get('owner', 'another')}'s job have gone; anything they left "
            "stopped was continued")


def recover_stopped_jobs() -> None:
    """recover_stopped() for every job record that holds a grant (the GPU holder, the slots and the capped jobs) and for
    every step record (jobs/NAME.step.json), which the internal step writes before it starts the job, so a job is found
    even when Turnstile was killed before it wrote the job's session. A step record whose job has ended is removed."""
    if LAYER != "session":
        return
    steps = sorted((STATE / "jobs").glob("*.step.json"))
    for p in [STATE / "holder.json", *sorted((STATE / "slots").glob("*.json")), *sorted((STATE / "capped").glob("*.json")),
              *steps]:
        state, record = record_state(p)
        if state == "ok":
            with contextlib.suppress(OSError):
                recover_stopped(record)
                if p in steps and not job_alive(record):
                    p.unlink(missing_ok=True)


def start_step(step: list[str], keep: tuple[int, ...]) -> subprocess.Popen:
    """Start the internal step: in a session of its own (macOS), or in a process group of its own (Windows), so a
    polite stop can reach it and the job together; the lock descriptors or handles are passed to it."""
    if LAYER != "windows":
        return subprocess.Popen(step, pass_fds=keep, start_new_session=True)
    for h in keep:
        os.set_handle_inheritable(h, True)
    try:
        info = subprocess.STARTUPINFO(lpAttributeList={"handle_list": list(keep)}) if keep else None
        return subprocess.Popen(step, creationflags=CREATE_NEW_PROCESS_GROUP, startupinfo=info, close_fds=True)
    finally:
        for h in keep:
            with contextlib.suppress(OSError):
                os.set_handle_inheritable(h, False)


def open_job_when_made(child: subprocess.Popen, name: str):
    """A handle to the job object the internal step makes, opened by its name once it exists; None if the step ends
    first, or after 30 s. Turnstile keeps it while it waits, so the job stays nameable, and ends the job through it."""
    w, until = win32(), time.monotonic() + 30
    while time.monotonic() < until and child.poll() is None:
        job = w.open_job(name)
        if job:
            return job
        time.sleep(0.05)
    return None


def job_lock(held: dict):
    """The lock, kept in held (one per wait), that keeps a stop and the end of the wait apart on Windows (stop_job,
    wait_for_job): a stop under way when the wait ends finishes before the job object's handle is closed. Re-entrant,
    since a stop from a signal handler runs in the main thread, which may be the one holding it."""
    return held.setdefault("lock", threading.RLock())


def stop_job(child: subprocess.Popen, record: dict, signum: int, held: dict) -> None:
    """Stop the whole job. macOS: every process of its session gets the signal. Windows: a polite stop is CTRL_BREAK
    to the internal step's process group, which only console programs on Turnstile's console receive; KILL ends every
    process of the job object with 137, through Turnstile's handle to it or, without one, a handle opened now by the
    job object's name. Should the job object be out of reach even so, only the step is ended, and Turnstile says so:
    the job's own processes may still run, and the lock they inherited keeps their grant taken while they do. Once the
    wait has seen the job object count no process (wait_for_job), a stop sends nothing: no handle to it is used, and one
    lock keeps a stop under way and the wait's end apart (job_lock). A session
    id that has since been given to another session (job_session) gets nothing, nor, once Turnstile has waited for the
    step, one job_session cannot tell from another's (sure)."""
    if LAYER != "windows":
        session = job_session(record, sure=child.returncode is not None) if "session" in record else child.pid
        if session:
            signal_session(session, signum)
        return
    with job_lock(held):
        if held.get("ended"):  # the wait has seen the job object count no process: nothing is left to stop
            return
        w = win32()
        if signum != KILL:
            w.ctrl_break(child.pid)
            return
        if not held.get("job") and record.get("job"):
            with contextlib.suppress(OSError):
                held["job"] = w.open_job(record["job"])
        if held.get("job") and w.terminate(held["job"], 137):
            return
        with contextlib.suppress(OSError):
            child.kill()
    note("job_object_out_of_reach", id=record.get("id"), owner=record.get("owner"))
    say("the job object could not be reached, so only the internal step was ended; the job's own processes may still "
        "run, and their grant stays taken while they hold its lock")


def wait_for_job(record: dict, held: dict) -> None:
    """Keep the grant until every process of the job has ended: on macOS until its session is empty, on Windows until
    the job object counts no process (through Turnstile's handle to it, opened by the job object's name while it has
    none). A count that cannot be read keeps the grant. The count is read about every fifth of a second, so a grant
    comes free a moment after the job's last process has ended, not at once. On macOS, should the step have been
    killed, anything it stopped is continued: at each reading, each member not continued yet, unless job_session cannot
    tell the session from another's; at a reading that cannot be read whole, the members it did read are continued, and
    they stay near (settled) at the next reading. On Windows the end of the wait takes the lock that a stop takes
    (job_lock), and the job's peak use is read into held then. The Windows step stays until it is the job's last
    process, and then writes the job's result. So when that result is missing (ended_in_order) and the job object still
    counts a process at LEFT_BEHIND readings in a row, the last of them a second after the step's end, Turnstile takes
    the step to have died before its job and ends the job through its handle, with 137, since nobody else would end it
    at its memory cap. It counts readings and not the time, which also passes while the machine stands still. Windows
    can still count a process that has ended; a job that ended by itself, but whose result could not be written, gets
    137 too when that lasts so long."""
    since, said, unread = time.monotonic(), False, False

    def waiting(readable: bool) -> None:
        nonlocal said, unread
        if not readable and not unread:
            say("the job's process count cannot be read; keeping its grant until it can be")
            note("job_count_unreadable", id=record.get("id"), owner=record.get("owner"))
            unread = True
        elif readable and not said and time.monotonic() - since > 1:
            say("the job's main process ended; waiting for its other processes before releasing")
            note("waiting_for_processes", id=record.get("id"), owner=record.get("owner"))
            said = True

    if LAYER == "windows":
        w, lock, left = win32(), job_lock(held), 0  # left: the readings in a row that count a process left behind
        while True:
            with lock:
                if not held.get("job") and record.get("job"):
                    with contextlib.suppress(OSError):
                        held["job"] = w.open_job(record["job"])
                job = held.get("job")
            try:
                count = w.active(job) if job else w.job_count(record["job"])
            except OSError:
                count = None
            if count == 0:
                break
            left = left + 1 if count and job and not held.get("cut") and not ended_in_order(held) else 0
            if left >= LEFT_BEHIND:
                with lock:
                    held["cut"] = w.terminate(job, 137)
            if left >= LEFT_BEHIND and held["cut"]:
                say("the internal step has ended but its job still counts a process, so Turnstile ended the job")
                note("job_ended_without_its_step", id=record.get("id"), owner=record.get("owner"))
            elif not 0 < left < LEFT_BEHIND:  # in between, the next readings decide what there is to say
                waiting(count is not None)
            time.sleep(0.2)
        with lock:  # a stop under way finishes first
            held["ended"] = True  # before the handle is closed: from here on no stop uses it (stop_job)
            if held.get("job"):
                held["peak"] = w.peak(held["job"])
                w.close(held["job"])
        return
    session = job_session(record)
    last, woken = {session}, set()  # the members of the last reading (at first the session's own id); those continued
    while session is not None and job_session(record) == session:
        try:
            members, readable = reader().members(session, last), True
        except OSError as error:  # cannot be read whole: the grant stays, and Turnstile says so
            members, readable = list(getattr(error, "members", ())), False
        if readable and not members:
            break
        if (fresh := [p for p in members if p not in woken]) and job_session(record, sure=True) == session:
            # Each member once, whether a signal reached it or not: one Turnstile may not signal is another user's,
            # which the step, with the same rights, cannot stop either; one that has ended needs nothing.
            signal_session(session, signal.SIGCONT, fresh)
            woken.update(fresh)
        last = set(members) if readable else last | set(members)
        waiting(readable)
        time.sleep(0.2)


def wait_in_steps(child: subprocess.Popen) -> int:
    """child.wait(), on Windows half a second at a time: there Python handles a signal, such as a Ctrl+C, only between
    waits. Elsewhere a wait with a time limit would only wake Python twenty times a second."""
    if LAYER != "windows":
        return child.wait()
    while True:
        with contextlib.suppress(subprocess.TimeoutExpired):
            return child.wait(timeout=0.5)


def step_result(path: Path, token: str) -> dict | None:
    """The internal step's result for this job, or None when there is none or it is not one the step writes: a JSON
    object carrying this job's token, with a refusal's text (not empty), or an exit status (an integer) and the cap's
    fields of the right types; a peak use, when there is one, a whole number in either case. A result left from an earlier job, a foreign file and a damaged one are all None."""
    done = read_json(path)
    if not isinstance(done, dict) or done.get("token") != token:
        return None

    def whole(x) -> bool:
        return isinstance(x, int) and not isinstance(x, bool)

    if not (done.get("peak_bytes") is None or whole(done["peak_bytes"])):
        return None
    if "refused" in done:
        return done if isinstance(done["refused"], str) and done["refused"] else None

    flags = ("memory_cap_reached", "stopped_unreadable", "usage_unread")
    if not whole(done.get("exit")) or not isinstance(done.get("memory_cap_reached"), bool) \
            or any(not isinstance(done.get(f, False), bool) for f in flags):
        return None
    return done


def ended_in_order(held: dict) -> bool:
    """Whether the Windows step's own result (held["result"], its path and this job's token) says that the job ended by
    itself or never started: the step writes that only as the job's last process. The result of a job at its memory cap
    does not count, since it is there before that job is ended. Whatever lies there, reading it never ends the wait."""
    try:
        done = step_result(*held["result"]) if "result" in held else None
    except (MemoryError, RecursionError):
        return False
    return done is not None and not done.get("memory_cap_reached")


def run_supervised(cmd: list[str], max_minutes: float, record: dict, keep: tuple[int, ...] = (), on_start=None,
                   on_overrun=None) -> int:
    """run_child() on Windows and macOS: the job runs under the internal step, `turnstile.py _job`, which keeps the
    job's caps (when memory groups are on in the settings) and writes the job's result. Returns the job's exit status
    once every process of the job has ended; as on Linux, a failure after the job has started never ends the wait early,
    and the polite stop and the kill reach every process of the job. The result counts only when it is the step's own
    for this job (step_result): one left from an earlier job is removed before the step starts, and when it is missing
    or not the step's, the status is the step's own exit status, and whether the cap was reached is marked unverified.
    On the session layer the spec also names the step record, the step's own record of the job's session, written
    before the job starts (recover_stopped_jobs reads it); it is removed after the wait."""
    cfg = config()
    name = record.get("unit") or f"turnstile-{record['id']}"
    (STATE / "jobs").mkdir(parents=True, exist_ok=True)
    result, step_record = STATE / "jobs" / f"{name}.json", STATE / "jobs" / f"{name}.step.json"
    with contextlib.suppress(OSError):
        result.unlink(missing_ok=True)  # never an earlier job's result for this one
    token = os.urandom(8).hex()
    capped = bool(cfg.get("memory_groups", True))
    spec = {"name": name, "result": str(result), "token": token, "keep": list(keep), "cpu": capped,
            "ram_bytes": max(1, int(record["ram_gib"] * GIB)) if capped and record.get("ram_gib") else None}
    if LAYER == "session":  # the step's own record of the job's session, for recover_stopped_jobs
        spec.update(step_record=str(step_record), launcher=os.getpid(), launcher_started=proc_start(os.getpid()))
    step = [sys.executable, str(Path(__file__).resolve()), "_job", "--spec", json.dumps(spec), "--", *cmd]
    child, pending, held, finished, timer = None, [], {"result": (result, token)}, threading.Event(), None

    def stop(signum):
        if not finished.is_set():  # once every process of the job has ended, a stop has nothing to reach
            stop_job(child, record, signum, held)

    def forward(signum, _frame):
        if child is None:
            pending.append(signum)
        else:
            stop(signum)

    for signum in (signal.SIGTERM, signal.SIGINT, *([signal.SIGBREAK] if SYSTEM == "windows" else [])):
        signal.signal(signum, forward)
    try:
        child = start_step(step, keep)
    except (OSError, ValueError) as error:  # nothing started, so nothing to wait for
        return refused_at_start(record, error)
    try:
        # First, before anything that can raise: the wait below needs the job's session or job object.
        record.update(child_pid=child.pid, scope=None, **({"job": job_name(name)} if LAYER == "windows" else {"session": child.pid}))
        record["child_started"] = proc_start(child.pid)
        for signum in pending:
            stop(signum)
        if LAYER == "windows":
            held["job"] = open_job_when_made(child, job_name(name))
        if on_start:
            try:
                on_start()
            except OSError as error:
                say(f"the job started, but its record could not be written ({type(error).__name__}); it keeps its grant "
                    "until all its processes have ended")

        def overrun():
            note("overrun", **{k: record.get(k) for k in ("id", "owner", "max_minutes")})
            if on_overrun:
                on_overrun(stop, finished)
                return
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                notify(f"{record['owner']}: job {record['id']} is past its declared {record['max_minutes']} min; it keeps running until the owner decides")

        timer = threading.Timer(max_minutes * 60, overrun)
        timer.daemon = True
        timer.start()
        code = wait_in_steps(child)
    finally:
        wait_in_steps(child)
        wait_for_job(record, held)
        finished.set()
        if timer:
            timer.cancel()
        with contextlib.suppress(OSError):
            step_record.unlink(missing_ok=True)
    code = 128 - code if code < 0 else code
    done = step_result(result, token)
    for left in (result, at_cap(result)):
        with contextlib.suppress(OSError):
            left.unlink(missing_ok=True)
    if done is None:
        record["result_unverified"] = True
        whose = "the step's"
        if held.get("cut"):  # wait_for_job ended the job
            code, whose = 137, "that of a job Turnstile ended"
        note("step_result_unverified", id=record.get("id"), owner=record.get("owner"), exit=code)
        say(f"the internal step left no result of its own for this job; the status is {whose} ({code}), and whether "
            "the job reached its memory cap is not known")
        done = {}
    elif "refused" in done:
        say(f"refused: {done['refused']}; the job did not start")
        code = 2
    else:
        code = done["exit"]
    record["exit"] = code
    peak = done.get("peak_bytes") or held.get("peak")  # held: Windows, read once the job has ended (wait_for_job)
    record["peak_gib"] = round(peak / GIB, 2) if peak else None
    if done.get("memory_cap_reached"):
        record["memory_cap_reached"] = True
        note("memory_cap_reached", **{k: record.get(k) for k in ("id", "owner", "ram_gib", "peak_gib")})
        say(f"the job reached its memory cap of {record.get('ram_gib')} GiB and was stopped, alone; the terminal and other "
            "jobs were not touched. Give it fewer parallel workers or a higher --ram within the settings' maximum.")
    if done.get("stopped_unreadable"):
        record["stopped_unreadable"] = True
        note("usage_unreadable_stopped", id=record.get("id"), owner=record.get("owner"))
        say(f"the job was stopped: the use of one of its processes could not be read for {UNREAD_SECONDS:g} s, so its "
            "caps could not be kept")
    elif done.get("usage_unread"):
        note("usage_unread", id=record.get("id"), owner=record.get("owner"))
        say("the use of one of the job's processes could not be read for a moment; it counted at its last reading then")
    return code


class Duty:
    """The processor limit on macOS: the job's processes may use `cores` threads' worth of processor time on
    average. Once they are ahead of that they are stopped (SIGSTOP) until they are back under it, then continued
    (SIGCONT); an idle spell banks at most BURST_SECONDS of the limit's time as credit. Each process's own time is
    counted, and so is the time of the children it has waited for, which the system adds to the parent's children's
    time; so a child that starts and ends between two samples is still counted, through its parent. A child counted
    while it lived leaves its time as a credit with its parent, which offsets only the growth of the parent's children's
    time, never the parent's own: so a child is not counted again when its parent waits for it, and a child its parent
    never waits for leaves the parent's own time charged in full. Not counted: the time a child spends after its last
    sample when its parent has ended before it (the system then waits for it, outside the job)."""

    def __init__(self, cores: float):
        self.cores, self.debt, self.at, self.seen, self.counted = cores, 0.0, None, {}, {}

    def ahead(self, cpu: dict[int, tuple[float, float]], at: float, parents: dict | None = None, members=None) -> bool:
        """Given each readable process's processor seconds so far (its own, and its waited-for children's), each one's
        parent, every process of the job now (by default those in cpu) and the time now, whether the job is ahead of its
        limit. A process seen for the first time after the first sample counts all its time since it started; one that
        cannot be read now keeps its last reading until it can be read again or has gone; one whose parent cannot be
        read now keeps the parent it had."""
        parents = parents or {}
        live = set(cpu) | set(members or ())
        gone = [p for p in self.seen if p not in live]
        while gone:  # gone: when its parent waits for it, the parent's children's time grows; children first, so a
            # grandchild's time reaches the parent through a child that went in the same interval
            leaves = [p for p in gone if not any(self.seen[q][1] == p for q in gone)] or gone[:1]
            for pid in leaves:
                (own, children), parent = self.seen.pop(pid)
                left = self.counted.pop(pid, 0.0)
                if parent is not None:
                    self.counted[parent] = self.counted.get(parent, 0.0) + own + children + left
                gone.remove(pid)
        for pid in [p for p in self.counted if p not in live]:  # a parent outside the job
            del self.counted[pid]
        used = 0.0
        if self.at is not None:
            for pid, (own, children) in cpu.items():
                was_own, was_children = self.seen.get(pid, ((0.0, 0.0), None))[0]
                grown = max(0.0, children - was_children)
                again = min(grown, self.counted.get(pid, 0.0))  # its waited-for children's time, counted while they lived
                if again:
                    self.counted[pid] -= again
                used += max(0.0, own - was_own) + grown - again
        for pid, t in cpu.items():
            parent = parents.get(pid)
            self.seen[pid] = (t, parent if parent is not None else self.seen.get(pid, (None, None))[1])
        elapsed = 0.0 if self.at is None else max(0.0, at - self.at)
        self.at = at
        self.debt = max(-BURST_SECONDS * self.cores, self.debt + used - self.cores * elapsed)
        return self.debt > 0


def session_step(spec: dict, command: list[str]) -> int:
    """The internal step on macOS. Turnstile started it as the leader of a new session (cmd_job refuses otherwise); it
    starts the job in that session and stays until every process of the session has ended. Every TICK it samples the
    processes: past the memory cap (their physical footprint summed) every one of them is killed, and killed again at
    every sample until the session is empty, so a process started after the first kill does not survive either, and the
    job ends with 137; with the processor limit on (half the machine's threads, or spec["cores"]), Duty says when to
    stop and continue them, and a job whose limit cannot be set, the thread count unreadable, does not start (2). A process whose use cannot be read counts at its last reading; once the use of a live one,
    or the session's membership, has been unreadable for UNREAD_SECONDS the caps cannot be kept, so the job is stopped
    the same way, with 137. A session whose membership cannot be read is never taken for an empty one. A polite stop is
    Turnstile's to send to every process of the session (signal_session); when this step receives one it stops
    stopping. Nothing it stopped is left stopped while it runs; if it is killed, Turnstile continues them
    (wait_for_job), or, with Turnstile gone too, the next Turnstile run, cap or worker command
    (recover_stopped_jobs), which finds the job through the step record: written to spec["step_record"] before the job
    starts, so the job is found even when Turnstile was killed before it wrote the job's session; when it cannot be
    written the job does not start (2). A command that cannot be started is a refusal, 2. The result goes to
    spec["result"] before it exits."""
    me, rd, polite = os.getpid(), reader(), threading.Event()
    sid = os.getsid(0)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, lambda *_: polite.set())

    def refuse(why: str) -> int:  # nothing started: a refusal, as for a request refused before its wait
        with contextlib.suppress(OSError):
            write_json(Path(spec["result"]), {"token": spec.get("token"), "refused": why})
        return 2

    cores = spec.get("cores")
    if cores is None and spec.get("cpu"):
        if not (threads := machine_threads()):
            return refuse("the machine's thread count cannot be read, so the processor limit cannot be set")
        cores = threads / 2
    duty = Duty(cores) if cores else None
    code, peak, capped, unreadable, unread_seen, paused = None, 0, False, False, False, set()
    known, last, unread = set(), {}, {}  # the members last read; each one's last usage; since when a reading has failed

    def send(pid, signum):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signum)

    def ours(pid) -> bool:
        try:
            return os.getsid(pid) == sid
        except OSError:
            return False

    if spec.get("step_record"):
        try:
            write_json(Path(spec["step_record"]), {"id": spec["name"], "pid": spec["launcher"],
                                                   "pid_started": spec.get("launcher_started"), "child_pid": me,
                                                   "child_started": proc_start(me), "session": sid})
        except OSError as error:
            return refuse(f"the step record cannot be written ({error})")
    try:
        payload = subprocess.Popen(command, pass_fds=tuple(spec.get("keep", ())))
    except (OSError, ValueError) as error:
        return refuse(f"the command cannot be started ({error})")
    try:
        while True:
            at = time.monotonic()
            if code is None and (r := payload.poll()) is not None:
                code = 128 - r if r < 0 else r
            try:
                members = [p for p in rd.members(sid, known | paused | {payload.pid}) if p != me]
                known = set(members)
                unread.pop("members", None)
            except OSError:
                unread.setdefault("members", at)
                members = [p for p in sorted(known | paused | {payload.pid}) if ours(p)]
            if code is not None and not members and "members" not in unread:
                break
            used = {}
            for p in members:
                if (u := rd.usage(p)) is not None:
                    used[p] = last[p] = u
                    unread.pop(p, None)
                elif alive(p):  # a process that ended between the two readings is not an unreadable one
                    unread.setdefault(p, at)
            for p in [p for p in unread if p != "members" and p not in members]:
                del unread[p]
            unread_seen = unread_seen or bool(unread)
            footprint = sum(last[p][2] for p in members if p in last)
            last = {p: last[p] for p in members if p in last}
            peak = max(peak, footprint)
            if spec.get("ram_bytes") and footprint > spec["ram_bytes"]:
                capped = True
            if not capped and any(at - since >= UNREAD_SECONDS for since in unread.values()):
                unreadable = True
            if capped or unreadable:
                for p in members:  # at every sample until the session is empty, so a later process is killed too
                    send(p, KILL)
            elif duty is not None:
                ahead = duty.ahead({p: u[:2] for p, u in used.items()}, at, {p: u[3] for p, u in used.items()},
                                   members) and not polite.is_set()
                for p in members:
                    if ahead and p not in paused:
                        send(p, signal.SIGSTOP)
                        paused.add(p)
                    elif not ahead and p in paused:
                        send(p, signal.SIGCONT)
                        paused.discard(p)
            paused &= set(members)
            time.sleep(TICK)
    finally:
        for p in paused:
            send(p, signal.SIGCONT)
    done = {"token": spec.get("token"), "exit": 137 if capped or unreadable else code, "memory_cap_reached": capped,
            "stopped_unreadable": unreadable and not capped, "usage_unread": unread_seen, "peak_bytes": peak or None}
    with contextlib.suppress(OSError):
        write_json(Path(spec["result"]), done)
    return done["exit"]


def at_cap(result: Path) -> Path:
    """Where the Windows step keeps the result of a job that reaches its memory cap, until it needs it."""
    return result.with_name(f"{result.stem}.at-cap.json")


def windows_step(spec: dict, command: list[str]) -> int:
    """The internal step on Windows. It makes the job object (no breakaway, no kill on close, so the job outlives a
    killed Turnstile), sets its caps (committed memory; processor rate with a hard cap), ties a completion port to it,
    joins it, and only then starts the job, which joins it too; it stays until it is the job's last process. At the
    memory cap Windows refuses the allocation; when Windows also reports the cap on the port, the step puts the result
    in place and ends the whole job, itself included, with 137. The step's own memory counts towards the cap, so by then
    it may get none either. So that result, and what the lines at the cap need, are made before the job starts; at the
    cap the result is only renamed, the job is ended whether that works or not, and either is tried again when it fails.
    A step that can see nothing of its job for 40 tries in a row (2 s or more) ends the job too, without marking the
    cap. Should the step die all the same, Turnstile ends the job (wait_for_job). Windows does not guarantee the report
    of the cap (Microsoft: delivery to the completion port is not guaranteed); without it the job ends with its own
    status, whatever it made of the refused allocation, and the result does not mark the cap. A cap that cannot be set,
    or a command that cannot be started, refuses the job (exit 2); in the second case nothing of the job has run."""
    w, result = win32(), Path(spec["result"])
    done = {"token": spec.get("token"), "exit": 137, "memory_cap_reached": True, "peak_bytes": None}
    with contextlib.suppress(OSError):
        write_json(at_cap(result), done)
    kept, place, no_handle = os.fspath(at_cap(result)), os.fspath(result), (AttributeError, OSError)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: None)  # the polite stop is for the job; this step stays to the end
    try:
        job = w.create_job(job_name(spec["name"]))
        if spec.get("ram_bytes"):
            w.limit_memory(job, spec["ram_bytes"])
        if spec.get("cpu"):
            w.limit_cpu(job, CPU_RATE)
        port = w.watch(job)
        w.assign_self(job)
    except OSError as error:
        with contextlib.suppress(OSError):
            write_json(result, {"token": spec.get("token"), "refused": f"the job's caps cannot be set ({error})"})
        return 2
    keep = list(spec.get("keep", ()))
    for h in keep:
        os.set_handle_inheritable(h, True)
    info = subprocess.STARTUPINFO(lpAttributeList={"handle_list": keep}) if keep else None
    try:
        payload = subprocess.Popen(command, startupinfo=info, close_fds=True)
    except (OSError, ValueError) as error:  # not found, or a command line Windows will not take: nothing started
        with contextlib.suppress(OSError):
            write_json(result, {"token": spec.get("token"), "refused": f"the command cannot be started ({error})"})
        return 2
    code, capped, failed = None, False, 0
    while failed < 40:
        try:
            if w.message(port, 100) == JOB_OBJECT_MSG_JOB_MEMORY_LIMIT:
                capped = True
                break
            if code is None and payload.poll() is not None:
                try:
                    payload._handle.Close()  # a handle still open keeps the exited process in the job's count
                except no_handle:
                    pass
                code = payload.returncode
            if code is not None and w.active(job) <= 1:
                while not capped and (message := w.message(port, 0)) is not None:  # a report as the last process ended
                    capped = message == JOB_OBJECT_MSG_JOB_MEMORY_LIMIT
                break
            failed = 0
        except FAILED:
            failed += 1
            time.sleep(0.05)
    if capped or failed >= 40:
        if capped:
            try:
                put_in_place(kept, place)
            except FAILED:  # Turnstile then gives this step's 137 and says that the cap is not known
                pass
        failed = 0
        while failed < 20:
            try:
                if w.terminate(job, 137):  # every process of the job, this step included
                    break
            except FAILED:
                pass
            failed += 1  # an error, or Windows' own refusal, which terminate gives as False
            time.sleep(0.05)
        return 137  # reached only if Windows did not end this step: Turnstile then ends what is left of the job
    failed = 0
    while failed < 20:
        try:
            write_json(result, {**done, "exit": code, "memory_cap_reached": False, "peak_bytes": w.peak(job)})
            break
        except FAILED as error:  # what the job's last process held may come free a moment after its end
            if not short_of_memory(error):
                break
            failed += 1
            time.sleep(0.05)
    return code


def step_problem(spec, command: list[str]) -> str | None:
    """Why the internal step must not run: it runs only as Turnstile starts it (run_supervised), on the Windows or the
    session layer, with a spec of the shape run_supervised writes and a command, and on the session layer as the
    leader of a session of its own, so that it samples, stops and kills only the job's own processes. A guard against
    accidental use, not a boundary against a process of the same user."""
    if LAYER not in ("windows", "session"):
        return f"the internal step runs only under Turnstile on Windows and macOS, not on the {LAYER} layer"

    def number(x, kinds=int) -> bool:
        return isinstance(x, kinds) and not isinstance(x, bool)

    if not (isinstance(spec, dict) and all(isinstance(spec.get(k), str) and spec[k] for k in ("name", "result", "token"))
            and isinstance(spec.get("keep"), list) and all(number(h) and h >= 0 for h in spec["keep"])
            and isinstance(spec.get("cpu"), bool)
            and (spec.get("ram_bytes") is None or (number(spec["ram_bytes"]) and spec["ram_bytes"] > 0))
            and (spec.get("cores") is None or (number(spec["cores"], (int, float)) and 0 < spec["cores"] < float("inf")))
            and (spec.get("step_record") is None or (isinstance(spec["step_record"], str) and spec["step_record"]
                                                     and number(spec.get("launcher")) and spec["launcher"] > 0
                                                     and (spec.get("launcher_started") is None
                                                          or isinstance(spec["launcher_started"], str))))):
        return "its spec is not one Turnstile writes"
    if not command:
        return "it was given no command"
    if LAYER == "session" and os.getsid(0) != os.getpid():
        return "it must lead a session of its own, as Turnstile starts it, so that it reaches only the job's processes"
    return None


def windows_finds(name: str) -> bool:
    """Whether Windows itself would find this program, where PATH and PATHEXT (shutil.which) do not: Microsoft's
    CreateProcessW page, which Python's subprocess calls, looks for a name without a directory in the directory of the
    program that starts it (Turnstile's Python), the current directory, the system directory, the 16-bit system
    directory, the Windows directory and then PATH, adding .exe to a name without an extension. A name that ends with
    a period is looked for as it is, on every Python (before 3.14 pathlib gives it no suffix). A place that cannot be
    read (is_file raises for a folder that cannot be searched, or a name too long) is passed over: the same user's
    search could not read it either (inferred; not tried on Windows)."""
    def there(p: Path) -> bool:
        try:
            return p.is_file()
        except (OSError, ValueError):
            return False

    file = name if name.endswith(".") or Path(name).suffix else name + ".exe"
    if Path(name).name != name:
        return there(Path(file))
    root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    places = [Path(sys.executable).parent, Path.cwd(), root / "System32", root / "System", root,
              *(Path(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d)]
    return any(there(place / file) for place in places)


def cmd_job(a) -> int:
    """The internal step on Windows and macOS; Turnstile starts it, never a person (step_problem refuses otherwise)."""
    try:
        spec = json.loads(a.spec)
    except ValueError:
        spec = None
    why = step_problem(spec, a.command)
    if why:
        print(f"turnstile: refused: the internal step ({why})", file=sys.stderr)
        return 2
    return windows_step(spec, a.command) if LAYER == "windows" else session_step(spec, a.command)


class Unreadable(OSError):
    """A session's membership that cannot be read whole (settled); members are the processes read as the session's."""

    def __init__(self, text: str, members: list[int]):
        super().__init__(text)
        self.members = members


def settled(members: list[int], unread: list[int], near, reader) -> list[int]:
    """A reader's answer for a session: its processes (members), or Unreadable, so that the membership counts as
    unreadable, when a process whose session cannot be read (unread) may be the session's: one of near, or a child, by
    the parent the reader gives it, of one of near or of a member just read. near is what the caller knows of the
    session already: for the wait, the members it last read; for the internal step, those, the processes it stopped
    and the job's own; for session_alive, signal_session and the wait's first reading, the session's id alone; for the
    layer check, Turnstile's own pid. Any other is left out, so another user's process that cannot be read never makes
    every session unreadable. Left out too, though it may be the job's: a child whose parent cannot be read either (on
    Linux every process whose /proc entry is hidden, ProcReader.parent), and a child whose parent is neither near nor a
    member, such as one whose parent has ended, so that the system gave it to pid 1 or a subreaper."""
    close = {*near, *members}
    for pid in unread:
        if pid in close or reader.parent(pid) in close:
            raise Unreadable(f"the session of process {pid}, which may be the job's, cannot be read", members)
    return members


class ProcReader:
    """The process readers on Linux, from /proc, for the session layer under TURNSTILE_LAYER=session (tests)."""

    def members(self, session: int, near=()) -> list[int]:
        """The session's processes that are not zombies, read from /proc (one that has gone is left out). A process
        whose /proc entry cannot be read (another user's, under hidepid) is placed by getsid, which Linux answers
        without permission but which cannot tell a zombie: such a process is listed while it is one, until its parent
        reaps it, as a member whose use cannot be read. One that getsid cannot place either is settled() with near."""
        out, unread = [], []
        for stat in Path("/proc").glob("[0-9]*/stat"):
            pid = int(stat.parent.name)
            try:
                text = stat.read_text(encoding="latin-1")
            except (FileNotFoundError, ProcessLookupError):
                continue
            except OSError:
                try:
                    if os.getsid(pid) == session:
                        out.append(pid)
                except ProcessLookupError:
                    pass
                except OSError:
                    unread.append(pid)
                continue
            fields = text[text.rfind(")") + 2:].split()
            if len(fields) > 3 and fields[3] == str(session) and fields[0] != "Z":
                out.append(pid)
        return settled(out, unread, near, self)

    def parent(self, pid: int) -> int | None:
        """The parent pid, from /proc/PID/stat; None when that cannot be read. /proc hides a process's files alike, so
        a process whose session cannot be read here never has a parent that can be: it is close to a session
        (settled) only when it is itself near."""
        u = self.usage(pid)
        return None if u is None else u[3]

    def usage(self, pid: int) -> tuple[float, float, int, int] | None:
        """Processor seconds used, its own (utime and stime) and those of the children it has waited for (cutime and
        cstime), resident bytes and the parent pid; None when they cannot be read."""
        try:
            text = Path(f"/proc/{pid}/stat").read_text(encoding="latin-1")
            pages = int(Path(f"/proc/{pid}/statm").read_text().split()[1])
            fields = text[text.rfind(")") + 2:].split()
            tick = os.sysconf("SC_CLK_TCK")
            own, children = int(fields[11]) + int(fields[12]), int(fields[13]) + int(fields[14])
            return own / tick, children / tick, pages * os.sysconf("SC_PAGE_SIZE"), int(fields[1])
        except (OSError, ValueError, IndexError):
            return None

    def start(self, pid: int) -> str | None:
        return proc_start(pid)


class ProcBsdInfo(ctypes.Structure):
    """struct proc_bsdinfo (XNU sys/proc_info.h); MAXCOMLEN is 16 (sys/param.h)."""
    _fields_ = ([(n, ctypes.c_uint32) for n in ("pbi_flags", "pbi_status", "pbi_xstatus", "pbi_pid", "pbi_ppid", "pbi_uid",
                                               "pbi_gid", "pbi_ruid", "pbi_rgid", "pbi_svuid", "pbi_svgid", "rfu_1")]
                + [("pbi_comm", ctypes.c_char * 16), ("pbi_name", ctypes.c_char * 32)]
                + [(n, ctypes.c_uint32) for n in ("pbi_nfiles", "pbi_pgid", "pbi_pjobc", "e_tdev", "e_tpgid")]
                + [("pbi_nice", ctypes.c_int32), ("pbi_start_tvsec", ctypes.c_uint64), ("pbi_start_tvusec", ctypes.c_uint64)])


class RusageInfoV1(ctypes.Structure):
    """struct rusage_info_v1 (XNU sys/resource.h): rusage_info_v0's fields, then the times of the children the process
    has waited for, which XNU adds up as each one is waited for, its own children's included (kern_resource.c,
    update_rusage_info_child). Its times are Mach absolute time."""
    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
        "ri_user_time", "ri_system_time", "ri_pkg_idle_wkups", "ri_interrupt_wkups", "ri_pageins", "ri_wired_size",
        "ri_resident_size", "ri_phys_footprint", "ri_proc_start_abstime", "ri_proc_exit_abstime", "ri_child_user_time",
        "ri_child_system_time", "ri_child_pkg_idle_wkups", "ri_child_interrupt_wkups", "ri_child_pageins",
        "ri_child_elapsed_abstime")]


class MachTimebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


class MacReader:
    """The process readers on macOS, from libproc and sysctl through ctypes (Apple's libproc.h, sys/proc_info.h,
    sys/resource.h and mach/mach_time.h): the processes of a session (proc_listallpids, then getsid), their processor
    time and physical footprint (proc_pid_rusage), start times (proc_pidinfo) and the memory available (hw.memsize times
    kern.memorystatus_level per cent, the figure memory_pressure prints)."""

    def __init__(self, lib=None):
        if lib is None:
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
            for name, restype, argtypes in (
                    ("proc_listallpids", ctypes.c_int, [ctypes.c_void_p, ctypes.c_int]),
                    ("proc_pidinfo", ctypes.c_int, [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]),
                    ("proc_pid_rusage", ctypes.c_int, [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]),
                    ("mach_timebase_info", ctypes.c_int, [ctypes.c_void_p]),
                    ("sysctlbyname", ctypes.c_int, [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                                    ctypes.c_size_t])):
                fn = getattr(lib, name)
                fn.restype, fn.argtypes = restype, argtypes
        self.lib = lib
        base = MachTimebase()
        if lib.mach_timebase_info(ctypes.byref(base)) != 0 or not base.denom:
            raise OSError("mach_timebase_info failed")
        self.nanoseconds = base.numer / base.denom  # per unit of Mach absolute time

    def pids(self) -> list[int]:
        n = self.lib.proc_listallpids(None, 0)
        if n <= 0:
            raise OSError("proc_listallpids failed")
        buffer = (ctypes.c_int * (n + 64))()
        n = self.lib.proc_listallpids(buffer, ctypes.sizeof(buffer))
        if n < 0:
            raise OSError("proc_listallpids failed")
        return [p for p in buffer[:n] if p > 0]

    def members(self, session: int, near=()) -> list[int]:
        """The session's processes, as getsid places them (one that has gone is left out; whether macOS's getsid
        answers for a zombie has not been tried on macOS); one whose session cannot be read is settled() with near."""
        out, unread = [], []
        for pid in self.pids():
            try:
                if os.getsid(pid) == session:
                    out.append(pid)
            except ProcessLookupError:
                continue
            except OSError:
                unread.append(pid)
        return settled(out, unread, near, self)

    def parent(self, pid: int) -> int | None:
        info = self.bsdinfo(pid)
        return None if info is None else info.pbi_ppid

    def usage(self, pid: int) -> tuple[float, float, int, int | None] | None:
        """Processor seconds used, its own and those of the children it has waited for, the physical footprint and the
        parent pid (None when that cannot be read); None when the usage cannot be read."""
        info = RusageInfoV1()
        if self.lib.proc_pid_rusage(pid, RUSAGE_INFO_V1, ctypes.byref(info)) != 0:
            return None
        own = info.ri_user_time + info.ri_system_time
        children = info.ri_child_user_time + info.ri_child_system_time
        bsd = self.bsdinfo(pid)
        return (own * self.nanoseconds / 1e9, children * self.nanoseconds / 1e9, info.ri_phys_footprint,
                bsd.pbi_ppid if bsd else None)

    def bsdinfo(self, pid: int) -> ProcBsdInfo | None:
        info, size = ProcBsdInfo(), ctypes.sizeof(ProcBsdInfo)
        if self.lib.proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, ctypes.byref(info), size) != size:
            return None
        return info

    def start(self, pid: int) -> str | None:
        info = self.bsdinfo(pid)
        return None if info is None else f"{info.pbi_start_tvsec}.{info.pbi_start_tvusec:06d}"

    def sysctl(self, name: str, ctype):
        value, size = ctype(), ctypes.c_size_t(ctypes.sizeof(ctype))
        if self.lib.sysctlbyname(name.encode(), ctypes.byref(value), ctypes.byref(size), None, 0) != 0 \
                or size.value != ctypes.sizeof(ctype):
            return None
        return value.value

    def available_gib(self) -> float | None:
        total, level = self.total_gib(), self.sysctl("kern.memorystatus_level", ctypes.c_uint32)
        return None if total is None or level is None else total * level / 100

    def total_gib(self) -> float | None:
        total = self.sysctl("hw.memsize", ctypes.c_uint64)
        return total / GIB if total else None


class BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32)]


class IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                              "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class ExtendedLimit(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION."""
    _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


class BasicAccounting(ctypes.Structure):
    """JOBOBJECT_BASIC_ACCOUNTING_INFORMATION."""
    _fields_ = [(n, ctypes.c_int64) for n in ("TotalUserTime", "TotalKernelTime", "ThisPeriodTotalUserTime",
                                             "ThisPeriodTotalKernelTime")] + \
               [(n, ctypes.c_uint32) for n in ("TotalPageFaultCount", "TotalProcesses", "ActiveProcesses",
                                              "TotalTerminatedProcesses")]


class CpuRateControl(ctypes.Structure):
    """JOBOBJECT_CPU_RATE_CONTROL_INFORMATION, its union read as CpuRate."""
    _fields_ = [("ControlFlags", ctypes.c_uint32), ("CpuRate", ctypes.c_uint32)]


class AssociatePort(ctypes.Structure):
    """JOBOBJECT_ASSOCIATE_COMPLETION_PORT."""
    _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", ctypes.c_void_p)]


class MemoryStatusEx(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32)] + [(n, ctypes.c_uint64) for n in (
        "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
        "ullAvailExtendedVirtual")]


class FileTime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


HANDLE, BOOL, DWORD = ctypes.c_void_p, ctypes.c_int32, ctypes.c_uint32
KERNEL32 = {
    "CreateFileW": (HANDLE, [ctypes.c_wchar_p, DWORD, DWORD, ctypes.c_void_p, DWORD, DWORD, HANDLE]),
    "CloseHandle": (BOOL, [HANDLE]),
    "OpenProcess": (HANDLE, [DWORD, BOOL, DWORD]),
    "WaitForSingleObject": (DWORD, [HANDLE, DWORD]),
    "GetProcessTimes": (BOOL, [HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]),
    "GlobalMemoryStatusEx": (BOOL, [ctypes.c_void_p]),
    "CreateJobObjectW": (HANDLE, [ctypes.c_void_p, ctypes.c_wchar_p]),
    "OpenJobObjectW": (HANDLE, [DWORD, BOOL, ctypes.c_wchar_p]),
    "SetInformationJobObject": (BOOL, [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD]),
    "QueryInformationJobObject": (BOOL, [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD, ctypes.c_void_p]),
    "AssignProcessToJobObject": (BOOL, [HANDLE, HANDLE]),
    "GetCurrentProcess": (HANDLE, []),
    "TerminateJobObject": (BOOL, [HANDLE, ctypes.c_uint]),
    "CreateIoCompletionPort": (HANDLE, [HANDLE, HANDLE, ctypes.c_size_t, DWORD]),
    "GetQueuedCompletionStatus": (BOOL, [HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, DWORD]),
    "GenerateConsoleCtrlEvent": (BOOL, [DWORD, DWORD]),
    "GetActiveProcessorCount": (DWORD, [ctypes.c_uint16]),
}


class Win32:
    """Windows, through kernel32 by ctypes (Microsoft's documentation of each call and structure; the values of the
    constants above from the same pages and from Microsoft's windows-rs bindings of the SDK headers). A call that
    fails raises OSError with Windows' error code, except where a method says otherwise."""

    def __init__(self, kernel32=None):
        if kernel32 is None:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            for name, (restype, argtypes) in KERNEL32.items():
                fn = getattr(kernel32, name)
                fn.restype, fn.argtypes = restype, argtypes
            self.error = ctypes.get_last_error
        else:
            self.error = kernel32.last_error
        self.k = kernel32
        self.report = DWORD(), ctypes.c_size_t(), ctypes.c_void_p()  # what message() has Windows fill in, made once
        self.into = tuple(ctypes.byref(x) for x in self.report)

    def failed(self, call: str) -> OSError:
        return OSError(f"{call} failed (Windows error {self.error()})")

    def close(self, handle) -> None:
        self.k.CloseHandle(handle)

    def open_alone(self, path: Path):
        """The file opened with no sharing, or None while another handle to it is open."""
        h = self.k.CreateFileW(str(path), GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, None)
        if h is None or h == INVALID_HANDLE:
            if self.error() == ERROR_SHARING_VIOLATION:
                return None
            raise self.failed(f"CreateFileW on {path}")
        return h

    def alive(self, pid: int) -> bool:
        """A process with this pid lives: one that is not ours to open lives too, and so does one whose wait fails
        (WAIT_FAILED is not an ended process, so the grant stays taken). Not os.kill(pid, 0), which on Windows sends
        CTRL_C_EVENT."""
        h = self.k.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
        if not h:
            return self.error() == ERROR_ACCESS_DENIED
        try:
            return self.k.WaitForSingleObject(h, 0) != WAIT_OBJECT_0
        finally:
            self.close(h)

    def start(self, pid: int) -> str | None:
        """The process's creation time (GetProcessTimes), or None."""
        h = self.k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
        if not h:
            return None
        try:
            times = [FileTime() for _ in range(4)]
            if not self.k.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
                return None
            return str(times[0].dwHighDateTime << 32 | times[0].dwLowDateTime)
        finally:
            self.close(h)

    def available_gib(self, field: str = "ullAvailPhys") -> float | None:
        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        return getattr(status, field) / GIB if self.k.GlobalMemoryStatusEx(ctypes.byref(status)) else None

    def total_gib(self) -> float | None:
        return self.available_gib("ullTotalPhys")

    def create_job(self, name: str):
        job = self.k.CreateJobObjectW(None, name)
        if not job:
            raise self.failed("CreateJobObjectW")
        if self.error() == ERROR_ALREADY_EXISTS:
            self.close(job)
            raise OSError(f"a job object named {name} exists already")
        return job

    def set(self, job, info_class: int, info) -> None:
        if not self.k.SetInformationJobObject(job, info_class, ctypes.byref(info), ctypes.sizeof(info)):
            raise self.failed(f"SetInformationJobObject ({type(info).__name__})")

    def limit_memory(self, job, ram_bytes: int) -> None:
        info = ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_JOB_MEMORY
        info.JobMemoryLimit = ram_bytes
        self.set(job, JOB_EXTENDED_LIMIT, info)

    def limit_cpu(self, job, rate: int) -> None:
        info = CpuRateControl(ControlFlags=JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP,
                              CpuRate=rate)
        self.set(job, JOB_CPU_RATE_CONTROL, info)

    def watch(self, job):
        """An I/O completion port tied to the job, on which Windows reports the memory cap."""
        port = self.k.CreateIoCompletionPort(INVALID_HANDLE, None, 0, 1)
        if not port:
            raise self.failed("CreateIoCompletionPort")
        self.set(job, JOB_ASSOCIATE_COMPLETION_PORT, AssociatePort(CompletionKey=job, CompletionPort=port))
        return port

    def assign_self(self, job) -> None:
        if not self.k.AssignProcessToJobObject(job, self.k.GetCurrentProcess()):
            raise self.failed("AssignProcessToJobObject")

    def message(self, port, milliseconds: int) -> int | None:
        """The next message about the job, or None when none comes within the time."""
        message, key, overlapped = self.into
        if self.k.GetQueuedCompletionStatus(port, message, key, overlapped, milliseconds):
            return self.report[0].value
        return None

    def active(self, job) -> int:
        info = BasicAccounting()
        if not self.k.QueryInformationJobObject(job, JOB_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None):
            raise self.failed("QueryInformationJobObject")
        return info.ActiveProcesses

    def peak(self, job) -> int | None:
        info = ExtendedLimit()
        ok = self.k.QueryInformationJobObject(job, JOB_EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info), None)
        return info.PeakJobMemoryUsed if ok else None

    def open_job(self, name: str):
        return self.k.OpenJobObjectW(JOB_OBJECT_QUERY | JOB_OBJECT_TERMINATE, 0, name) or None

    def job_count(self, name: str) -> int | None:
        """The named job's live processes: 0 when no such job exists, None when that cannot be read."""
        job = self.open_job(name)
        if not job:
            return 0 if self.error() == ERROR_FILE_NOT_FOUND else None
        try:
            return self.active(job)
        except OSError:
            return None
        finally:
            self.close(job)

    def terminate(self, job, code: int) -> bool:
        return bool(self.k.TerminateJobObject(job, code))

    def ctrl_break(self, group: int) -> bool:
        return bool(self.k.GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, group))

    def threads(self) -> int:
        """The active processors of every processor group (GetActiveProcessorCount with ALL_PROCESSOR_GROUPS)."""
        n = self.k.GetActiveProcessorCount(ALL_PROCESSOR_GROUPS)
        if not n:
            raise self.failed("GetActiveProcessorCount")
        return n


def load_average() -> float | None:
    """The one-minute load average, to two places, for the self-test's processor check; None where the system gives
    none (Windows) or it cannot be read."""
    try:
        return round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        return None


def share_check(used: float | None, threads: int, load: float | None) -> tuple[bool, dict]:
    """The self-test's processor check, its verdict and facts. A job with every one of the machine's threads busy for
    4 s should get about half the machine's processor time, its limit's share (half the threads for 4 s): at least half
    that share, since a job its limit stalls fails too, and at most a quarter over it, plus half a second for the
    sampling. Short of half the share, either the limit stalled the job or other work had the machine: with the load
    average before the check (load; None where the system gives none) at or above half the threads, the facts say the
    machine was busy, so the check can be run again on a quiet one. It fails either way."""
    allowed = threads / 2 * 4
    least = allowed / 2
    facts = {"cpu_seconds": used, "allowed_cpu_seconds": allowed, "least_cpu_seconds": least,
             "uncapped_cpu_seconds": threads * 4, "load_average": load}
    if used is not None and used < least and load is not None and load >= threads / 2:
        facts["note"] = (f"the machine was busy (load average {load:.1f} on {threads} threads before the check): run the "
                         "self-test again when it is quiet")
    return used is not None and least <= used <= allowed * 1.25 + 0.5, facts


def cmd_selftest(a) -> int:
    """Check this machine's layer for real, with small jobs in a temporary state folder: a job past its memory cap is
    stopped with 137; busy threads get about half the machine; a job outlives its killed launcher and keeps its slot;
    a short run that ignores the polite stop is ended after the grace; status reads the machine. Prints a report
    (JSON), saved with --report; exit 0 when every check passes. For a real Windows or macOS machine, or a runner."""
    root = Path(tempfile.mkdtemp(prefix=SELFTEST_FOLDER))
    base = {"normal_slots": 1, "short_slots": 1, "short_max_minutes": 15, "poll_seconds": 0.2, "memory_margin_mib": 0,
            "memory_groups": True, "job_ram_gib": 0.5, "worker_ram_gib": 0.5, "ram_cap_max_gib": 44,
            "ram_reserve_gib": 0, "swap_cap_gib": 0.25, "stop_grace_seconds": 2, "windows": []}
    (root / "registry.json").write_text('{"projects": []}', encoding="utf-8")

    def env(name: str, **changes) -> dict:
        (root / f"{name}.json").write_text(json.dumps({**base, **changes}), encoding="utf-8")
        return {**os.environ, "TURNSTILE_STATE": str(root / "state"), "TURNSTILE_CONFIG": str(root / f"{name}.json"),
                "TURNSTILE_REGISTRY": str(root / "registry.json")}

    me, py, threads = [sys.executable, str(Path(__file__).resolve())], sys.executable, machine_threads() or 1
    report = {"system": SYSTEM, "layer": LAYER, "platform": sys.platform, "python": sys.version.split()[0],
              "threads": machine_threads(), "available_gib": available_gib(), "checks": []}
    if notes := settings_notes(config()):
        report["notes"] = notes

    def check(name: str, ok: bool, **facts) -> None:
        report["checks"].append({"check": name, "pass": bool(ok), **facts})

    def run(args: list[str], environment: dict, timeout: float = 240):
        started = time.monotonic()
        try:
            r = subprocess.run(me + args, env=environment, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            return None, "", f"timed out after {error.timeout} s", round(time.monotonic() - started, 1)
        return r.returncode, r.stdout, r.stderr[-600:], round(time.monotonic() - started, 1)

    grow = ("import time\nheld = []\nfor _ in range(48):\n    held.append(bytearray(16 << 20))\n    time.sleep(0.02)\n"
            "time.sleep(20)\n")
    code, _out, err, seconds = run(["cap", "--ram", "0.25", "--max", "2", "--owner", "selftest", "--", py, "-c", grow],
                                   env("memory", **{QUIET_CHECK: True}))
    check("a job past its 0.25 GiB memory cap is stopped with 137", code == 137, exit=code, seconds=seconds, stderr=err)

    spin = "import time\nend = time.time() + 4\nwhile time.time() < end:\n    pass\nprint(time.process_time())\n"
    burn = (f"import subprocess, sys\nps = [subprocess.Popen([sys.executable, '-c', {spin!r}], stdout=subprocess.PIPE, "
            f"text=True) for _ in range({threads})]\nprint(sum(float(p.communicate()[0]) for p in ps))\n")
    load = load_average()  # before the check
    code, out, err, seconds = run(["cap", "--max", "2", "--owner", "selftest", "--", py, "-c", burn], env("cpu"))
    try:
        used = float(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        used = None
    passed, facts = share_check(used, threads, load)
    check("every thread busy for 4 s gets about half the machine, no more and not far less", code == 0 and passed,
          exit=code, seconds=seconds, stderr=err, **facts)

    first_done, second_done = root / "first.done", root / "second.done"
    slots = env("slots")
    first = subprocess.Popen(me + ["worker", "--kind", "normal", "--max", "2", "--owner", "selftest", "--", py, "-c",
                                   f"import time, pathlib\ntime.sleep(8)\npathlib.Path({str(first_done)!r}).write_text('done')\n"],
                             env=slots, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    until = time.monotonic() + 60
    while not (root / "state" / "slots" / "normal-0.json").exists() and time.monotonic() < until:
        time.sleep(0.1)
    time.sleep(1)
    first.kill()
    first.wait()
    code, _out, err, seconds = run(["worker", "--kind", "normal", "--max", "2", "--owner", "selftest", "--", py, "-c",
                                    f"import pathlib\npathlib.Path({str(second_done)!r}).write_text('done')\n"], slots)
    kept = first_done.exists() and second_done.exists() and second_done.stat().st_mtime >= first_done.stat().st_mtime
    check("a job outlives its killed launcher and keeps its slot until it ends", kept and code == 0, exit=code,
          first_finished=first_done.exists(), second_waited=kept, seconds=seconds, stderr=err)

    stubborn = ("import signal, time\nfor name in ('SIGTERM', 'SIGBREAK', 'SIGINT'):\n    if hasattr(signal, name):\n"
                "        signal.signal(getattr(signal, name), signal.SIG_IGN)\ntime.sleep(60)\n")
    code, _out, err, seconds = run(["worker", "--kind", "short", "--max", "0.02", "--owner", "selftest", "--", py, "-c",
                                    stubborn], env("stop", normal_slots=0, stop_grace_seconds=1))
    check("a short run that ignores the polite stop is ended after the grace, with 137", code == 137, exit=code,
          seconds=seconds, stderr=err)

    code, out, err, _seconds = run(["status"], env("status"))
    check("status runs and reads the available RAM", code == 0 and "RAM: cannot be read" not in out, exit=code,
          stdout=out[-800:], stderr=err)

    report["passed"] = sum(c["pass"] for c in report["checks"])
    report["of"] = len(report["checks"])
    text = json.dumps(report, indent=1, ensure_ascii=False)
    print(text)
    if a.report:
        Path(a.report).write_text(text + "\n", encoding="utf-8")
    shutil.rmtree(root, ignore_errors=True)
    return 0 if report["passed"] == report["of"] else 1



def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="turnstile.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="{status,hold,release,run,cap,worker,selftest}")
    sub.add_parser("status")
    h = sub.add_parser("hold")
    h.add_argument("--note", default="")
    sub.add_parser("release")
    r = sub.add_parser("run")
    r.add_argument("--class", dest="cls", choices=list(RANK), required=True, help="other for ordinary jobs; research goes "
                   "before it (needs --project and --task), scheduled before both")
    r.add_argument("--project", help="research class: the project's id in registry.json")
    r.add_argument("--task", help="research class: the task this job belongs to")
    r.add_argument("--mem", type=int, required=True, help="GPU memory the job needs, MiB")
    c = sub.add_parser("cap")
    w = sub.add_parser("worker")
    w.add_argument("--kind", choices=["normal", "short"], required=True)
    sub.add_parser("selftest").add_argument("--report", help="also save the report (JSON) here")
    j = sub.add_parser("_job")  # the internal step on Windows and macOS
    j.add_argument("--spec", required=True)
    j.add_argument("command", nargs=argparse.REMAINDER)
    g = sub.add_parser("_flatpak-job")  # the guard's supervisor on Linux
    g.add_argument("--unit", required=True)
    g.add_argument("--keep-fd", type=int, action="append", default=[])
    g.add_argument("command", nargs=argparse.REMAINDER)
    for p in (r, c, w):
        p.add_argument("--flatpak", action="store_true", help="the job starts a Flatpak program, itself or through a "
                       "script: keep it in the job's memory group (Linux only; the job reaches the keyring on the session "
                       "bus and nothing else; no protection against a program that sets out to leave the job)")
        p.add_argument("--ram", type=float, help="the job's RAM cap, GiB (default from the settings)")
        p.add_argument("--max", type=float, required=True, help="declared maximum run time, minutes")
        p.add_argument("--owner", required=True, help="who started the job, as status shows it")
        p.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.cmd in ("_job", "_flatpak-job") and a.command[:1] == ["--"]:
        a.command = a.command[1:]
    if a.cmd == "_flatpak-job" and not a.command:
        ap.error("give the command after --")
    if a.cmd in ("run", "cap", "worker"):
        if a.command[:1] == ["--"]:
            a.command = a.command[1:]
        if not a.command:
            ap.error("give the command after --")
        top = threading.TIMEOUT_MAX / 60  # minutes: the longest wait the overrun timer (threading.Timer) can make here
        if not 0 < a.max <= top:  # false for NaN too; a longer maximum would fail later, in the timer or a date
            ap.error(f"--max must be a number of minutes above 0 and at most {top}, the longest the overrun timer "
                     "can wait on this system")  # the bound as compared: Python's own text for the float
        if a.cmd == "run" and not is_number(a.mem, whole=True):  # what a ticket holds (tickets)
            ap.error("--mem must be a whole number of MiB, 0 or more, within a float's range")
        name = a.command[0]
        found, by_windows = shutil.which(name), SYSTEM == "windows" and windows_finds(name)
        if found is None and not by_windows:
            print(f"turnstile: refused: the command {name!r} cannot be found or run; check its name and PATH", file=sys.stderr)
            return 2
        if SYSTEM == "windows" and not by_windows and (kind := found[-4:].lower()) in (".cmd", ".bat"):
            print(f"turnstile: refused: {name} is a {kind} file, which Windows does not start by that name; start it with: "
                  f"-- cmd /c {name} ...", file=sys.stderr)
            return 2
    if a.cmd in ("status", "hold", "release", "run", "cap", "worker", "selftest") and not STATE.is_absolute():
        say(f"refused: TURNSTILE_STATE must be a whole path, not {str(STATE)!r}, or each working folder gets a queue of its own")
        return 2
    if a.cmd in ("status", "run", "cap", "worker", "selftest"):
        file = CONFIG
        try:
            config()
            if a.cmd == "run" and a.cls == "research":
                file = REGISTRY
                read_registry()
        except (OSError, ValueError) as error:
            say(f"refused: {file}: {getattr(error, 'strerror', None) or error}")
            return 2
    if a.cmd in ("hold", "release") and (why := state_problem()):
        say(f"refused: {why}")
        return 2
    return {"status": cmd_status, "hold": cmd_hold, "release": cmd_release, "run": cmd_run, "cap": cmd_cap, "worker": cmd_worker,
            "selftest": cmd_selftest, "_job": cmd_job,
            "_flatpak-job": lambda job: flatpak_job(job.unit, job.command, tuple(job.keep_fd))}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
