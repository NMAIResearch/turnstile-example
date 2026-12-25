#!/usr/bin/env python3
"""One box for a desktop widget: who has the graphics card and which agent started the job, who waits, workers, processor,
memory, and, with the agentboard beside it, what each agent does, the newest messages and who works in which folder.

    python3 widget/turnstile-widget.py            the whole box, for a widget or `watch -n 10`
    python3 widget/turnstile-widget.py --short    the card, the queue and the free memory in a few lines
    python3 widget/turnstile-widget.py --waybar   the same as one line of JSON for a Waybar custom module
    python3 widget/turnstile-widget.py --argos    the same as a few words for GNOME's top bar and a menu, for Argos

It only reads: Turnstile's records through `turnstile.py` (looked for in the folder above this file, then beside it), the
agentboard's file board.jsonl in the folder AGENTBOARD_DIR names or in its usual place, `nvidia-smi`, and on Linux /proc
and an AMD card's files in /sys. It opens no network connection, writes no file and reads no agent's conversations,
settings or sign-in. What it cannot find out it leaves out: any part can be missing.

A command line can hold a key or a private path, so of a job's command only two things are ever shown: the name of its
program or script file, without the folder, and for a few well-known programs (SUBCOMMANDS) the plain word after it, as
in `npm run`. No option, no option's value and no other word is shown; a name that looks like a key is left out too.

What agents write on the board is free text and is shown as it was written, cut to the box's width (`told` says what is
taken out: a line that may hold a key, control characters, and the two signs a desktop would act on).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path, PureWindowsPath

sys.dont_write_bytecode = True  # reading turnstile.py must not leave a __pycache__ folder behind

HERE = Path(__file__).resolve().parent
LINUX = sys.platform.startswith("linux")
HOME = str(Path.home())
PROC = Path(os.environ.get("TURNSTILE_WIDGET_PROC", "/proc"))  # the tests put a folder of their own in its place
DRM = Path(os.environ.get("TURNSTILE_WIDGET_DRM", "/sys/class/drm"))
SMI = os.environ.get("TURNSTILE_SMI", "nvidia-smi")
SMI_SECONDS = 3
SAMPLE_SECONDS = 0.12  # at least this long is the processor watched for its busy share
ROWS = 3  # waiting jobs, and other jobs, listed one by one; the line above them counts them all
WIDTH = 72  # characters in one line

# Command-line agents by the name of their program, which is how the one that started a job is found.
AGENTS = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI", "agy": "Antigravity", "kimi": "Kimi Code",
          "qwen": "Qwen Code", "opencode": "OpenCode", "copilot": "Copilot CLI", "cursor-agent": "Cursor CLI",
          "aider": "Aider", "amp": "Amp", "crush": "Crush", "auggie": "Auggie", "cline": "Cline", "goose": "goose",
          "pi": "Pi", "vibe": "Mistral Vibe", "hermes": "Hermes Agent"}
# What of a command is shown: these programs run a script, with the options of each that take no value ...
RUNNERS = {"python": (re.compile(r"(python|pypy)[0-9.]*"), {"-u", "-B", "-I", "-E", "-s", "-S", "-O", "-OO", "-P", "-q"}),
           "shell": (re.compile(r"(ba|da|z|fi|k)?sh"), {"-e", "-u", "-x", "-eu", "-ex", "-eux", "-l", "-i"}),
           "other": (re.compile(r"(node|nodejs|bun|deno|ruby|perl|php|Rscript|julia)[0-9.]*"), set())}
# ... these start another program, after no more than this (each word here ends in \0; env has rules of its own) ...
WRAPPERS = {"chrt": r"(-[bfior]\0)?\d+\0", "env": "", "ionice": r"(-[cn]\0?\d\0)*", "nice": r"(-n\0?-?\d+\0|-\d+\0)?", "nohup": "", "setsid": "",
            "stdbuf": r"(-[ioe][L0]\0)*", "taskset": r"(-c\0\d[\d,-]*|0x[0-9a-f]+)\0", "time": "",
            "timeout": r"((--foreground|--preserve-status|-k\0\d[\d.]*[smhd]?)\0)*\d[\d.]*[smhd]?\0"}
SYSTEM_FOLDERS = ("/usr/bin/", "/usr/local/bin/", "/bin/")
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
# ... and after these the next word is shown too, when it is one of the common ones.
SUBCOMMANDS = {"cargo", "docker", "dotnet", "flatpak", "gh", "git", "go", "npm", "ollama", "pnpm", "podman", "uv", "yarn"}
SECOND = {"bench", "build", "check", "ci", "clone", "compose", "exec", "fetch", "install", "lint", "pull", "run", "serve", "start",
          "sync", "test", "update"}
RUNTIME = re.compile(r"(python|node|nodejs|bun|deno)[0-9.]*(\.exe)?")  # what an agent that is a script runs under
SCRIPT = re.compile(r"[\w.+-]+\.(py|sh|bash|js|mjs|cjs|ts|rb|pl|php|R|jl|lua)")
NAME = re.compile(r"[A-Za-z0-9_][\w.+-]{0,39}")
KEY = re.compile(r"(?<![A-Za-z0-9])(?:(?:sk|pk|rk)[-_](?:(?=[\w-]*[0-9])[\w-]{12,}|[A-Za-z]{16,})|gh[pousr]_\w{8,}|github_pat_\w{8,}|glpat-[\w-]{8,}|xai-\w{8,}"
                 r"|xox[a-z]-[\w-]{8,}|(?:hf|npm)_[A-Za-z0-9]{12,}|pypi-[\w-]{12,}|A[KS]IA[A-Z0-9]{12,}|AIza[\w-]{12,}|eyJ[\w-]{8,}"
                 r"|[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}|(?=[A-Z-]{0,30}[0-9])(?:[A-Z0-9]{4,6}-){3,}[A-Z0-9]{4,6}"
                 r"|(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{20,}|[0-9]{12,})")
MIXED = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{16,}")  # in a name, this is long enough
IPV4 = re.compile(r"\d+\.\d+\.\d+\.\d+")
ADDRESS = re.compile(r"[A-Za-z_-]\.|\.[A-Za-z_-]|\..*\.")  # a dot is for a version, as in gpt-6.3, not for a host or an IP address
# A secret after its name, also when the name is the end of a longer one: DB_PASSWORD=, clientSecret:, --api-key x. And a
# login as curl takes it: -u name:x, --user name:x.
SECRET_SAID = re.compile(r"(?i)(?:pass(?:word|wd|phrase|code)|pwd|secret|token|(?:(?:api|access|private|secret) ?|[_-])key)\b[\"']?\s*(?:[:=]|\bis\b)\s*\S"
                         r"|(?:(?:\b|_)pass|\bauthorization)\b[\"']?\s*[:=]\s*\S|\bbearer\s+\S{8}|://[^/\s]+@"
                         r"|--[\w-]{0,30}(?:password|passwd|secret|token|key)\s+\S"
                         r"|(?<![\w-])(?:-u ?|-\w{1,4}u |--(?:proxy-)?user[ =])[\"']?[^\s:]+:\S")
WAITS = re.compile(r"(?i)\bwait|\bqueue|\bblocked\b|\bheld\b|\bhold\b")  # a status line that says its agent waits
TASKS, MESSAGES, CLAIMS = 8, 3, 3  # agents, messages and folders shown from the board
HOUR, DAY, AHEAD = dt.timedelta(hours=1), dt.timedelta(days=1), dt.timedelta(minutes=5)  # AHEAD: so far may a clock be ahead
BOARD_BYTES, LINE_BYTES = 4 << 20, 64 << 10  # of a larger board only the end is read, and a longer line is passed over
TEXT = 1000  # characters of a text from the board that are looked at, far more than one line shows
KEPT = 200  # as much of a command as Turnstile keeps in a record
# What a line for Argos says about itself: it is text, in which nothing stands for a sign, a colour or a command.
ARGOS = "useMarkup=false emojize=false ansi=false unescape=false"


# Words that are safe to show -----------------------------------------------------------------------------------------

def plain(text: str) -> str | None:
    """The last part of a path when it is a short, ordinary name, else None."""
    name = (PureWindowsPath(text) if "\\" in text else Path(text)).name
    return name if NAME.fullmatch(name) and "://" not in text and not any(p.search(name) for p in (KEY, MIXED, IPV4)) else None


def elsewhere(word: str) -> bool:
    """Whether a program is named with a folder that is not one of the system's."""
    return bool(re.search(r"[/\\]", word)) and not word.startswith(SYSTEM_FOLDERS)


def unwrapped(words: list[str], exact: bool) -> list[str]:
    """The command inside env, nice, timeout and the like: only through options it knows, else just the outer program's
    name; empty when nothing is sure."""
    while words:
        if ASSIGNMENT.match(words[0]):
            if not exact:
                return []  # a value with a space in it: what follows may be the rest of it
            words = words[1:]
            continue
        wrapper, rest = Path(words[0]).name, words[1:]
        if wrapper not in WRAPPERS:
            return words
        if not exact and elsewhere(words[0]):
            return []  # it may be the first half of a folder with a space in it
        options = re.match(WRAPPERS[wrapper], "\0".join(rest) + "\0")
        rest = rest[options.group().count("\0"):] if options else []
        while rest and wrapper == "env":
            if rest[0] == "-i" or exact and (ASSIGNMENT.match(rest[0]) or rest[0].startswith(("--unset=", "--chdir="))):
                rest = rest[1:]
            elif exact and rest[0] in ("-u", "--unset", "-C", "--chdir"):
                rest = rest[2:]
            else:
                break
        if not rest or rest[0].startswith("-"):
            return words[:1]
        words = rest
    return []


def program(words: list[str], exact: bool) -> str:
    """What a command runs, in one or two harmless words. exact: the words are the command's own; without it they come
    from a text joined by spaces, where a value or a folder with a space in it looks like two words. So there nothing
    that follows such a value is trusted, and of a path only a known program or a script file."""
    words = unwrapped([w for w in words[:100] if w], exact)
    name = plain(words[0]) if words else None
    if name is None:
        return "a program"
    bare, rest = name.removesuffix(".exe"), words[1:]
    kind = next((k for k, (names, _) in RUNNERS.items() if names.fullmatch(bare)), None)
    if not (exact or kind or bare in SUBCOMMANDS or SCRIPT.fullmatch(name)) and elsewhere(words[0]):
        return "a program"
    if kind:
        for i, word in enumerate(rest):
            if word in RUNNERS[kind][1]:
                continue
            if kind == "python" and word == "-m":
                module = "".join(rest[i + 1:i + 2])
                return module if re.fullmatch(r"[A-Za-z_][\w.]{0,39}", module) and plain(module) else name
            script = plain(word)
            return script if script and SCRIPT.fullmatch(script) else name
        return name
    return f"{name} {rest[0]}" if bare in SUBCOMMANDS and rest and rest[0] in SECOND else name


def owner(record: dict) -> str:
    """The name a job was started under. It is free text: one that could be a key, an address or a path is not shown, but
    a secret that looks like an ordinary name cannot be told from one."""
    text = str(record.get("owner") or "")
    sound = len(text) <= 64 and re.fullmatch(r"[\w .+-]+", text) and not any(p.search(text) for p in (KEY, MIXED, ADDRESS, SECRET_SAID))
    return text[:32] if sound else "someone"


def clock(text) -> str | None:
    """A record's time as a local clock time, with the weekday when it is not today's."""
    try:
        moment = dt.datetime.fromisoformat(text).astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return moment.strftime("%H:%M" if moment.date() == dt.datetime.now().date() else "%a %H:%M")


def told(text) -> str:
    """Free text from the board on one line, as it was written but for this: a text that may hold a key or a password is
    not shown at all; characters that do not print are taken out; the home folder is ~; and < and | become look-alikes,
    since KDE can take <...> for formatting and Argos takes what follows a | for settings, a command among them."""
    text = text[:TEXT] if isinstance(text, str) else ""
    text = " ".join("".join(c for c in text if c.isprintable() or c.isspace()).split())
    if KEY.search(text) or SECRET_SAID.search(text):
        return "(not shown: it may hold a key)"
    for home in (os.path.realpath(HOME), HOME):  # a home folder can have two spellings, one inside the other
        if home != "/":
            text = re.sub(r"(?<![\w.-])" + re.escape(home) + r"(?![\w.-])", "~", text)
    return text.replace("<", "\u2039").replace("|", "\u00a6")


# Who started it --------------------------------------------------------------------------------------------------------

def of_process(pid, name: str) -> bytes:
    """The start of one of a process's files in /proc, empty when there is none."""
    if type(pid) is not int or pid <= 0:
        return b""
    try:
        with open(PROC / str(pid) / name, "rb") as f:
            return f.read(65536)
    except OSError:
        return b""


def argv(pid) -> list[str]:
    text = of_process(pid, "cmdline").decode("utf-8", "replace").rstrip("\0")
    return text.split("\0") if text else []


def parent(pid) -> int:
    text = of_process(pid, "stat").decode("latin-1")
    fields = text[text.rfind(")") + 2:].split()
    return int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else 0


def agent_named(words: list[str]) -> str | None:
    """The agent whose program these words start: by its own name, or as a script that Node, Bun or Python runs."""
    if not words:
        return None
    name = Path(words[0]).name
    if RUNTIME.fullmatch(name):
        at = next((i for i, w in enumerate(words) if i and not w.startswith("-")), 0)
        if not at or set(words[1:at]) & {"-c", "-e", "-p", "--eval", "--print"}:  # the word is code, not a file
            return None
        name = Path(words[at]).name
        if not name.startswith("python"):
            name = re.sub(r"\.(js|mjs|cjs)$", "", name)  # @openai/codex starts as codex.js
    return AGENTS.get(name.removesuffix(".exe"))


def started_by(pid) -> str | None:
    """The nearest agent among a process's parents (on Linux, where /proc names them), or None."""
    for _ in range(40):
        pid = parent(pid)
        if pid <= 1:
            return None
        if found := agent_named(argv(pid)):
            return found
    return None


def command_given(words: list[str]) -> list[str]:
    """The job's command in the words that started Turnstile: what follows Turnstile's own options. A -- stands between
    them only when somebody wrote it, and the command can hold one of its own."""
    at = next((i for i, word in enumerate(words) if i and word in ("run", "cap", "worker")), len(words)) + 1
    while at < len(words) and words[at].startswith("-") and words[at] != "--":
        alone = "=" in words[at] or len(words[at]) > 2 and "--flatpak".startswith(words[at])  # all others take a value
        at += 1 if alone else 2
    return words[at + (words[at:at + 1] == ["--"]):]


def job_parts(record: dict) -> tuple[str, str | None, str | None]:
    """The owner, the program and the agent that started it, each harmless to show. The command comes word by word from
    Turnstile's own process; from the record's text when that process has gone, says something else, or cannot be read
    because the system has no /proc."""
    words, text, what = command_given(argv(record.get("pid"))), record.get("command"), None
    if words and (not isinstance(text, str) or " ".join(words)[:max(KEPT, len(text))] == text):
        what = program(words, exact=True)
    elif isinstance(text, str):
        what = program(text.split(), exact=False)
    return owner(record), what, started_by(record.get("pid"))


def job_text(record: dict) -> str:
    """'alice: train.py, from Codex'."""
    who, what, by = job_parts(record)
    return who + (f": {what}" if what else "") + (f", from {by}" if by else "")


# The graphics card -----------------------------------------------------------------------------------------------------

def smi(*queries: str) -> list[list[str]]:
    """nvidia-smi's lines for each query, asked at the same time; none of the calls outlives this function."""
    started = []
    try:
        for query in queries:
            started.append(subprocess.Popen([SMI, query, "--format=csv,noheader,nounits"], stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace"))
        out = [p.communicate(timeout=SMI_SECONDS)[0] for p in started]
        return [text.strip().splitlines() if p.returncode == 0 else [] for p, text in zip(started, out)]
    except (OSError, subprocess.SubprocessError):
        return [[] for _ in queries]
    finally:
        for p in started:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdout.close()


def number(text: str) -> int | None:
    text = text.strip()
    return int(text) if text.isascii() and text.isdigit() else None


def nvidia() -> tuple[list[tuple], list[dict]]:
    """((busy percent, used MiB, total MiB) of each card, the programs on them)."""
    cards, apps = smi("--query-gpu=utilization.gpu,memory.used,memory.total", "--query-compute-apps=pid,process_name,used_memory")
    programs = []
    for line in apps:
        parts = line.split(",")  # a program's name can hold commas itself, so the memory is the last part
        if len(parts) >= 3 and number(parts[0]):
            programs.append({"pid": number(parts[0]), "name": ",".join(parts[1:-1]).strip(), "mib": number(parts[-1])})
    return [tuple(number(x) for x in line.split(",")) for line in cards if line.count(",") == 2], programs


def amd() -> list[tuple]:
    """The same three figures for each AMD card, from the files its Linux driver keeps."""
    cards = []
    for load in sorted(DRM.glob("card[0-9]*/device/gpu_busy_percent")):
        try:
            busy, used, total = (number((load.parent / name).read_text()) for name in
                                 ("gpu_busy_percent", "mem_info_vram_used", "mem_info_vram_total"))
        except OSError:
            continue
        if None not in (busy, used, total):
            cards.append((busy, used >> 20, total >> 20))
    return cards


def program_on_card(entry: dict) -> str:
    words = argv(entry["pid"])
    if len(words) < 2:  # a browser writes its whole command line as one word; the system's short name is better then
        name = of_process(entry["pid"], "comm").decode("utf-8", "replace").strip() or entry["name"]
        words = [name if "\\" in name or " " not in name else ""]  # a path that ends where, nobody can tell
    by = started_by(entry["pid"])
    size = "" if entry["mib"] is None else f" {entry['mib'] / 1024:.1f} GiB"
    return program(words, exact=True) + size + (f" (from {by})" if by else "")


def times(record: dict) -> str:
    start, end = clock(record.get("started_at")), clock(record.get("expected_finish"))
    return ", ".join(([f"since {start}"] if start else []) + ([f"due by {end}"] if end else [])
                     + (["over its time"] if late(record.get("expected_finish")) else []))


def others_on_card(found: dict) -> str:
    """The two largest programs on the card that are not the running job's, and how many more there are."""
    others = [p for p in found["programs"] if not (found["holder"] and found["turnstile"].is_the_job_s(found["holder"], p["pid"]))]
    others.sort(key=lambda p: -(p["mib"] or 0))
    return ", ".join(program_on_card(p) for p in others[:2]) + (f", and {len(others) - 2} more" if len(others) > 2 else "")


def card_lines(found: dict) -> list[str]:
    cards, holder, broken = found["cards"], found["holder"], found["broken"]
    lines = []
    for n, (busy, used, total) in enumerate(cards[:2], start=1):
        parts = [f"{busy}% busy"] if busy is not None else []
        if None not in (used, total):
            parts.append(f"{used / 1024:.1f} of {total / 1024:.1f} GiB used")
        if parts:
            lines.append(f"Graphics card{f' {n}' if len(cards) > 1 else ''}: {', '.join(parts)}")
    if len(cards) > 2:
        lines.append(f"  and {counted(len(cards) - 2, 'more card')}")
    if not lines and (holder or broken):
        lines.append("Graphics card")
    if broken:
        lines.append("  the running job's record cannot be read, see turnstile.py status")
    if holder:
        lines.append("  " + job_text(holder))
        if when := times(holder):
            lines.append("    " + when)
    if lines and (others := others_on_card(found)):
        lines.append(("  Also on it: " if holder else "  On it: ") + others)
    return lines


def late(text) -> bool:
    try:
        return dt.datetime.fromisoformat(text).astimezone() < dt.datetime.now().astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return False


# The queue -------------------------------------------------------------------------------------------------------------

def load_turnstile():
    """turnstile.py as a module, or None when it is not there."""
    for folder in (HERE.parent, HERE):
        path = folder / "turnstile.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("turnstile", path)
            module = importlib.util.module_from_spec(spec)
            sys.modules["turnstile"] = module
            spec.loader.exec_module(module)
            return module
    return None


def why(reason) -> str:
    """Turnstile's reason for a wait in a word or two; its place in the queue and the running job are plain from the list."""
    text = reason if isinstance(reason, str) else ""
    for start, short in (("needs", "card memory" if "MiB plus margin" in text else "memory"), ("reserved", "a reserved time"),
                         ("the owner holds", "the owner's hold")):
        if text.startswith(start):
            return f", waits for {short}" if start != "the owner holds" else f", waits: {short}"
    return ""


def listed(head: str, rows: list[str]) -> list[str]:
    """The line that counts, and the first few one by one."""
    return [head + (f" (the first {ROWS}:)" if len(rows) > ROWS else "")] + ["  " + row for row in rows[:ROWS]]


def waiting(turnstile) -> tuple[list[str], list[str], bool]:
    """The jobs that wait for the card, in their order; those that wait without it; whether the owner holds the card."""
    records = turnstile.waiting_jobs()
    reasons = {(r["id"], r["pid"]): r.get("waiting_for") for r in records}

    def row(r: dict) -> str:
        since = clock(r.get("enqueued_at"))
        return job_text(r) + (f", since {since}" if since else "") + why(reasons.get((r["id"], r["pid"])))
    return ([row(r) for r in turnstile.tickets(clean=False)], [row(r) for r in records if r["kind"] != "gpu"],
            (turnstile.STATE / "hold.json").exists())


def running(turnstile, folder: str, start: str = "") -> list[dict]:
    """The records of a folder whose jobs still live."""
    records = [turnstile.record_state(path)[1] for path in sorted((turnstile.STATE / folder).glob(f"{start}*.json"))]
    return [r for r in records if r is not None and turnstile.job_alive(r)]


def job_with_memory(turnstile, record: dict) -> str:
    used, cap = turnstile.ram_now_gib(record.get("child_pid")), record.get("ram_gib")
    return job_text(record) + (f", {used:.1f} of {cap:g} GiB" if used is not None and turnstile.is_number(cap) else "")


# What the agents do ------------------------------------------------------------------------------------------------------

def board_file() -> Path:
    """The board's one file: in the folder AGENTBOARD_DIR names, else where the board itself keeps it."""
    return Path(os.path.expanduser(os.environ.get("AGENTBOARD_DIR") or "~/.local/state/agentboard")) / "board.jsonl"


def board_lines() -> tuple[list[bytes], bool] | None:
    """The lines at the end of the board's file, and whether that is all of it. None when there is no such file. Of a part,
    the first line has lost its beginning, so it is no event any more."""
    path = board_file()
    try:
        if not (path.is_absolute() and path.is_file()):  # a pipe in its place would make the widget wait without end
            return None
        with open(path, "rb") as f:
            start = max(0, f.seek(0, os.SEEK_END) - BOARD_BYTES)
            f.seek(start)
            lines = f.read(BOARD_BYTES).split(b"\n")[:-1]  # what follows the last \n is unfinished
    except OSError:
        return None
    return lines, start == 0


def event_of(line: bytes) -> dict | None:
    """One line of the board, or None when it is not an event with a type, a name and a time that can be read."""
    if len(line) > LINE_BYTES:
        return None
    try:
        event = json.loads(line)
        moment = dt.datetime.fromisoformat(event["ts"])
        event["at"] = moment.astimezone()  # some times, such as one in the year 1, no local clock can show
        texts = all(isinstance(event.get(k, ""), str) for k in ("type", "from", "name"))
        numbers = all(type(event.get(k, 0)) is int for k in ("id", "claim"))
        return event if texts and numbers and event["type"] and event["from"] and moment.tzinfo else None
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, OSError):
        return None


def read_board(now: dt.datetime) -> dict | None:
    """From the board: the status line of each agent that did something in the last hour, the newest messages, who has
    claimed which folder, and since when all of it was read (None: from its first line). Each line counts by its own
    time, so one with a wrong time, old or in the future, changes nothing for the others. None when there is no board."""
    found = board_lines()
    if found is None:
        return None
    said, active, messages, claims, since = {}, set(), [], {}, None
    for event in filter(None, map(event_of, found[0])):
        since, kind, name, recent = since or event["at"], event["type"], event["from"], -AHEAD <= now - event["at"] < HOUR
        if recent:
            active.add(name)
        if kind == "status":
            said[name] = event.get("text") if isinstance(event.get("text"), str) else ""
        elif kind == "msg":
            messages.append(event)
        elif kind == "claim":
            claims[event.get("id")] = event
        elif kind == "release":
            claims.pop(event.get("claim"), None)
        elif kind == "retire" and recent:
            active.discard(event.get("name"))  # taken off the list, until it does something again
    return {"status": {name: said.get(name) for name in active}, "messages": messages[::-1][:MESSAGES],
            "claims": list(claims.values()), "since": None if found[1] else since or now}


def least(board: dict, now: dt.datetime, span: dt.timedelta) -> str:
    """'at least ' when the part of the board that was read does not reach so far back."""
    return "at least " if board["since"] and now - board["since"] < span else ""


def tasks_block(board: dict | None, now: dt.datetime) -> list[str]:
    if board is None:
        return ["Tasks no agent board found, the README says how to add one"]
    rows = sorted((not WAITS.search((text or "")[:TEXT]), told(name)[:24], told(text) or "no status found") for name, text in board["status"].items())
    waits = sum(not does for does, _, _ in rows)
    lines = [f"Tasks {least(board, now, HOUR)}{counted(len(rows), 'agent')} active in the last hour" + (f", {waits} waiting" if rows else "")]
    lines += [f"{'Does ' if does else 'Waits'} {name}: {text}" for does, name, text in rows[:TASKS]]
    return lines + ([f"      and {len(rows) - TASKS} more"] if len(rows) > TASKS else [])


def board_block(board: dict | None, now: dt.datetime) -> list[str]:
    if board is None:
        return []
    lines = [f"Msg   {clock(m['ts'])} {told(m['from'])[:24]} > {told(m.get('to'))[:24]}: {told(m.get('text'))}" for m in board["messages"]]
    new = [c for c in reversed(board["claims"]) if now - c["at"] <= DAY]
    lines += [f"Owns  {told(c['from'])[:24]}: {told(c.get('path'))}" for c in new[:CLAIMS]]
    if len(new) > CLAIMS:
        lines.append(f"Owns  and {least(board, now, DAY)}{counted(len(new) - CLAIMS, 'more folder')}")
    if old := len(board["claims"]) - len(new):
        lines.append(f"Owns  {'at least ' if board['since'] else ''}{counted(old, 'claim')} older than a day")
    return lines or ["Msg   none found"]


def counted(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


# All of it -------------------------------------------------------------------------------------------------------------

def memory(turnstile) -> tuple[float, float] | None:
    """(free, whole) memory in GiB."""
    free = total = None
    if LINUX:
        try:
            lines = Path(os.environ.get("TURNSTILE_MEMINFO", "/proc/meminfo")).read_text(encoding="utf-8").splitlines()
            fields = {name: int(rest.split()[0]) / (1 << 20) for name, _, rest in (line.partition(":") for line in lines) if rest.split()}
            free, total = fields.get("MemAvailable"), fields.get("MemTotal")
        except (OSError, ValueError):
            pass
    elif turnstile:
        free, total = turnstile.available_gib(), turnstile.total_gib()
    return None if None in (free, total) else (free, total)


def ticks() -> tuple[float, float, float, float] | None:
    """(the clock, all processor time so far, the idle part of it, this program's own part), in seconds; Linux only."""
    try:
        with open(PROC / "stat", encoding="ascii") as f:
            parts = [int(x) for x in f.readline().split()[1:9]]
    except (OSError, ValueError):
        return None
    per_second = os.sysconf("SC_CLK_TCK")
    return (time.monotonic(), sum(parts) / per_second, (parts[3] + parts[4]) / per_second, sum(os.times()[:4])) if len(parts) == 8 else None


def processor_line(before) -> str | None:
    """The busy share since `before`, without what this program used itself, and the load."""
    parts = []
    if before:
        time.sleep(max(0.0, SAMPLE_SECONDS - (time.monotonic() - before[0])))
        if (after := ticks()) and after[1] > before[1]:
            whole, idle, own = (after[i] - before[i] for i in (1, 2, 3))
            parts.append(f"{min(100, max(0, 100 * (whole - idle - own) / whole)):.0f}% busy")
    if hasattr(os, "getloadavg"):
        parts.append(f"load {os.getloadavg()[0]:.1f} of {counted(os.cpu_count() or 1, 'thread')}")
    return "CPU   " + ", ".join(parts) if parts else None


def gather() -> dict:
    """Everything both boxes are drawn from, each part None or empty when it is missing."""
    found = {"turnstile": None, "notes": [], "holder": None, "broken": False, "waiting": None, "capped": [], "normal": [], "short": []}
    try:
        turnstile = load_turnstile()
    except Exception:  # a damaged or foreign file of that name: the card and the memory can still be shown
        turnstile = None
        found["notes"].append("Queue: turnstile.py could not be loaded")
    else:
        if turnstile is None:
            found["notes"].append("Queue: no turnstile.py in the folder above this widget")
    if turnstile and not turnstile.STATE.is_absolute():
        turnstile = None
        found["notes"].append("Queue: TURNSTILE_STATE must be a whole path")
    if turnstile:
        found["turnstile"] = turnstile
        try:
            state, holder = turnstile.record_state(turnstile.STATE / "holder.json")
            found["broken"] = state == "unreadable"
            found["holder"] = holder if holder and turnstile.job_alive(holder) else None
        except Exception:
            found["holder"] = None
        try:  # one odd record must not empty the widget
            found["waiting"] = waiting(turnstile)
        except Exception:
            found["notes"].append("Queue: cannot be read, see turnstile.py status")
        for name, folder, start in (("capped", "capped", ""), ("normal", "slots", "normal"), ("short", "slots", "short")):
            try:
                found[name] = running(turnstile, folder, start)
            except Exception:
                found["notes"].append(f"Jobs: the folder {folder} cannot be read, see turnstile.py status")
    cards, found["programs"] = nvidia()
    found["cards"] = cards or amd()
    found["memory"] = memory(turnstile)
    return found


def few(rows: list[str], limit: int, space: str) -> list[str]:
    return [space + row for row in rows[:limit]] + ([f"{space}and {len(rows) - limit} more"] if len(rows) > limit else [])


def short_box(found: dict) -> list[str]:
    turnstile, lines = found["turnstile"], [*found["notes"], *card_lines(found)]
    if found["waiting"]:
        queue, others, _held = found["waiting"]
        lines += listed("Waiting: " + in_words(found["waiting"]), queue + others)
    if turnstile:
        jobs = [job_with_memory(turnstile, r) for r in [*found["capped"], *found["normal"], *found["short"]]]
        lines += listed(f"Other jobs: {len(jobs) or 'none'}", jobs)
    if found["memory"]:
        lines.append("Memory free: {:.0f} of {:.0f} GiB".format(*found["memory"]))
    return lines


def in_words(waits: tuple) -> str:
    queue, others, held = waits
    counts = ([f"{len(queue)} for the card"] if queue else []) + ([f"{len(others)} for memory or a slot"] if others else [])
    return (", ".join(counts) or "none") + ("; the owner holds the card" if held else "")


def full_box(found: dict, before, now: dt.datetime) -> list[str]:
    """The whole box: a label in front, then short lines, in columns of six letters."""
    turnstile, holder, lines, space = found["turnstile"], found["holder"], list(found["notes"]), " " * 6
    loads = []
    for busy, used, total in found["cards"][:2]:
        parts = [f"{busy}% load"] if busy is not None else []
        if None not in (used, total):
            parts.append(f"VRAM {used / 1024:.1f} of {total / 1024:.1f} GiB")
        if parts:
            loads.append(", ".join(parts))
    if len(loads) > 1:
        loads = [f"card {n}: {load}" for n, load in enumerate(loads, start=1)]
        if len(found["cards"]) > 2:
            loads.append(f"and {counted(len(found['cards']) - 2, 'more card')}")
    if found["broken"]:
        lines.append("GPU   the running job's record cannot be read, see turnstile.py status")
    elif holder:
        who, what, by = job_parts(holder)
        lines += [f"GPU   busy: {who}" + (f", from {by}" if by else "")] + ([space + what] if what else [])
    elif loads and turnstile:
        loads[0] = "GPU   no job, " + loads[0]
    elif loads:
        loads[0] = "GPU   " + loads[0]
    lines += [load if load.startswith("GPU") else space + load for load in loads]
    if holder and (when := times(holder)):
        lines.append(space + when)
    if (loads or holder) and (others := others_on_card(found)):
        lines.append(space + ("also on it: " if holder else "on it: ") + others)
    if found["waiting"]:
        queue, others, held = found["waiting"]
        lines.append(f"Queue {len(queue)} waiting for the GPU, the owner's hold is {'on' if held else 'off'}")
        lines += few([f"{n}. {row}" for n, row in enumerate(queue, start=1)], 4, space)
        if others:
            lines += [f"Wait  {len(others)} without the GPU", *few(others, 3, space)]
    if turnstile:
        lines += slot_lines(found)
    if cpu := processor_line(before):
        lines.append(cpu)
    board = read_board(now)
    lines += tasks_block(board, now)
    if turnstile:
        lines += [f"Capped {len(found['capped'])} running without the GPU",
                  *few([job_with_memory(turnstile, r) for r in found["capped"]], 3, space)]
    if found["memory"]:
        lines.append("RAM   {:.0f} of {:.0f} GiB free".format(*found["memory"]))
    if turnstile and (window := reserved(turnstile)):
        lines.append(window)
    return lines + board_block(board, now)


def slot_lines(found: dict) -> list[str]:
    """Agent runs in Turnstile's worker slots, by the name each was started under."""
    cfg, lines = settings(found["turnstile"]), []
    for kind, label, default in (("normal", "Workers", 6), ("short", "Short runs", 2)):
        names = Counter(owner(r) for r in found[kind])
        if names or kind == "normal":
            who = ", ".join(f"{name} {n}" if n > 1 else name for name, n in names.items())
            lines.append(f"{label} {sum(names.values())} of {cfg.get(f'{kind}_slots', default)}" + (f": {who}" if who else ""))
    return lines


def settings(turnstile) -> dict:
    """Turnstile's settings, or none when it cannot use its file (its own commands say why)."""
    try:
        return turnstile.config()
    except (Exception, SystemExit):
        return {}


def reserved(turnstile) -> str | None:
    """The reserved window that is open, or the next one, when the settings have any."""
    try:
        windows = settings(turnstile).get("windows", [])
        if window := turnstile.window_block(turnstile.now(), windows, 0, "other"):
            return f"Reserved until {clock(window['end'])}, no other GPU job starts"
        window = turnstile.window_block(turnstile.now(), windows, 24 * 60, "other")
        return f"Next reserved {clock(window['start'])} to {clock(window['end'])}" if window else None
    except Exception:
        return None


def report(short: bool = False) -> tuple[list[str], str]:
    """(the lines, the few words for a status bar)."""
    before = None if short else ticks()
    found = gather()
    lines = short_box(found) if short else full_box(found, before, dt.datetime.now(dt.timezone.utc))
    lines.append(f"Updated {dt.datetime.now():%H:%M:%S}")
    busy = next((c[0] for c in found["cards"][:1] if c[0] is not None), None)
    queue, others, held = found["waiting"] or ([], [], False)
    words = ", ".join(x for x in (f"GPU {busy}%" if busy is not None else "", f"waiting {in_words((queue, others, False))}" if queue or others else "",
                                  "card held" if held else "") if x)
    return [line if len(line) <= WIDTH else line[:WIDTH - 1].rstrip(" ,") + "…" for line in lines], words or "queue empty"


def main(args=None) -> int:
    ap = argparse.ArgumentParser(description="The graphics card, the queue and what the agents do, for a desktop widget.")
    ap.add_argument("--short", action="store_true", help="only the card, the queue and the free memory")
    form = ap.add_mutually_exclusive_group()
    form.add_argument("--waybar", action="store_true", help="one line of JSON for a Waybar custom module")
    form.add_argument("--argos", action="store_true", help="a few words for GNOME's top bar and a menu, for the extension Argos")
    a = ap.parse_args(args)
    lines, words = report(a.short)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.waybar:  # it reads the texts as markup (<tt>: letters of one width), and its manual asks for \r between the lines
        tooltip = f"<tt>{html.escape(chr(13).join(lines))}</tt>"
        lines = [json.dumps({"text": html.escape(words), "tooltip": tooltip}, ensure_ascii=False)]
    elif a.argos:  # what stands above the --- is for the bar, what stands below it for the menu
        lines = [f"{words} | dropdown=false {ARGOS}", "---", *(f"{line} | font=monospace trim=false {ARGOS}" for line in lines)]
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
