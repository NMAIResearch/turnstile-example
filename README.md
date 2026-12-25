# Turnstile (worked example)

`turnstile.py` is a single-file admission queue for several AI agent sessions that share one workstation's GPU and
memory: one GPU job at a time, a fixed number of worker slots, and, with memory groups on (the default), a memory cap
and a processor limit set on every job it starts. The GPU queue is for one NVIDIA GPU on Linux and Windows; on macOS it
runs one GPU job at a time without reading the GPU's memory. The rest works without a GPU. See "Windows and macOS" for
how far each system is tested. It is shared as a worked example of one workstation's rules, not as a general scheduler:
read it, then adapt the rules or use one of the tools under "Alternatives".

[A day with many AI agents](https://nmairesearch.com/many-agents/) shows one real day on that workstation.

## First run

1. Download `turnstile.py`, `turnstile.json` and `registry.json` into one folder, or clone this repository. Nothing is
   installed; you need Python 3, and on Linux a systemd user session (see "Requirements"). Run the commands below in
   that folder. On Windows write `py` or `python`, whichever starts Python there, in place of each `python3`.
2. `python3 turnstile.py selftest` checks the caps on your machine with small jobs of its own, in about half a minute.
   Its first check fills a capped job with 256 MiB on purpose, and on Linux the kernel then stops that job. The check
   asks systemd not to count this as a failure, so a desktop that reports such failures, as KDE's does, should show no
   notice of it. The checks use settings of their own. If yours would refuse your jobs, its report says so under `notes`.
3. Fit the settings to your memory. A job starts only when its cap and the reserve are free together. The shipped caps
   (8 GiB) and reserve (12 GiB) ask for 20 GiB available, which suits a machine with 32 GiB or more: then go on with the
   first job. With 16 GiB, copy `turnstile.json` to `my-settings.json` and try `"ram_reserve_gib": 3` there, and 4 for
   `job_ram_gib` and `worker_ram_gib`, which ask for 7. A start that is not told of the copy uses the shipped file. On
   Linux and macOS put this line into `~/.bashrc` or `~/.zshrc`:

   ```text
   export TURNSTILE_CONFIG="/full/path/my-settings.json"
   ```

   On Windows run this once (from Microsoft's documentation, not tried here):

   ```text
   setx TURNSTILE_CONFIG "C:\full\path\my-settings.json"
   ```

   Then open a new terminal and start your agents there. A job whose cap and the reserve are more than the machine's
   whole memory is refused; one that asks for more than is ever free waits, and says what it needs and what is
   available. On macOS a GPU job's `--mem` counts with its cap.
4. Run a first small job, and look at the state:

   ```text
   python3 turnstile.py cap --ram 1 --max 1 --owner me -- python3 -c "print('hello')"
   python3 turnstile.py status
   ```

   On Windows `echo` is no program of its own, so it cannot be the job, and `npm`, `npx` and other `.cmd` files start
   through `cmd`: `-- cmd /c npm test`.
5. Tell your agents, as Turnstile binds only what is started through it. Paste this into `CLAUDE.md` or `AGENTS.md`,
   with your own path:

   ```text
   Start every job that uses the GPU with:
   python3 /full/path/turnstile.py run --class other --mem MIB --max MINUTES --owner YOUR-NAME -- COMMAND
   Start every other heavy job with:
   python3 /full/path/turnstile.py cap --ram GIB --max MINUTES --owner YOUR-NAME -- COMMAND
   MIB is the GPU memory the job needs. Add --ram GIB before the -- when the job needs more RAM than the settings' cap
   (8 GiB as shipped): a job that goes past its cap is stopped.
   If the command needs &&, |, >, a variable or a wildcard, write it into a script and start the script as COMMAND.
   If your shell tool has a time limit, start it in the background: at the limit a waiting job can lose its place and a
   running job can be stopped.
   A line with "waiting:" is normal, so do not start the job a second time.
   If Turnstile refuses, say so and do not start the job without it.
   ```

   **Codex** runs commands in a sandbox (`workspace-write`) in which Turnstile refuses every job, so Turnstile has to
   run outside it. Put this line, with the same path, into `~/.codex/rules/default.rules`, and restart Codex:

   ```text
   prefix_rule(pattern = ["python3", "/full/path/turnstile.py"], decision = "prompt")
   ```

   Codex then asks you before each start. With `allow` in place of `prompt` it would not ask, and the agent could run
   any command outside the sandbox, as Turnstile starts whatever follows the `--`. The rule was checked with `codex
   execpolicy check` (Codex 0.179.0), not in a real Codex session, and OpenAI calls these rules experimental. By its
   page on them, a line with a redirect, a variable or a wildcard in it is compared with the rule as a whole and so
   probably does not match: one more reason for the script the block asks for.

   **Claude Code** in a terminal needs nothing, unless its sandbox is on (`/sandbox`): then Turnstile has to run outside
   that too. Put this, with the same path, into `~/.claude/settings.json`:

   ```json
   {
     "sandbox": {
       "excludedCommands": ["python3 /full/path/turnstile.py *"]
     }
   }
   ```

   If the file already has settings, do not paste the whole block. If it has a `"sandbox"` part, put only the line with
   `"excludedCommands"` into that part. If it has none, put the `"sandbox"` part, without the outer `{ }`, inside the
   file's own. Put a comma after each entry but the last. If there is an `"excludedCommands"` already, add the text in
   quotes to its list.

   Here too the agent can then run any command outside the sandbox through Turnstile, and whether you are asked first is
   up to your permission settings.

   In an unattended session (`claude -p`, the Agent SDK, a CI run or a cloud session) Claude Code also stops a
   background command: after 30 minutes, or after 10 when the prompt is given to `claude -p` as text. The time a job
   waits for its turn counts. Ask for more with the call's `timeout`, up to 2 hours. Both parts are from Claude Code's
   documentation, read on 23 December 2026, and were not tried in a session.

## Use

```text
python3 turnstile.py status
python3 turnstile.py run --class other --mem 8000 --max 60 --owner alice -- python3 train.py
python3 turnstile.py run --class research --project example-project --task nightly-eval --mem 12000 --max 90 --owner bob -- python3 eval.py
python3 turnstile.py cap --ram 16 --max 30 --owner carol -- ./render.sh
python3 turnstile.py worker --kind normal --max 120 --owner agent-1 -- ./run-agent.sh
python3 turnstile.py hold --note "playing a game"
python3 turnstile.py release
python3 turnstile.py selftest --report selftest.json
```

`hold` and `release` are meant for the workstation's owner alone; Turnstile does not check who runs them.

`--max` is a number of minutes above 0, at most the longest wait the overrun timer can make on the system (Python's
`threading.TIMEOUT_MAX` in seconds: about 292 years on Linux; about 49.7 days on Windows, by CPython's source, not
tried there). `--mem` is a whole number of MiB, 0 or more, within a float's range. Anything else is refused with 2
before the job is queued.

Exit status: the job's own (128 plus the signal number when a signal ended it, so 137 for SIGKILL), and 137 when its
memory cap stopped it: on Linux when the cap stopped the job's own process (when the memory cap stops only a process
the job left behind, after the job's own process has ended, the job's own status stays, and the terminal and the log
say the cap was reached); on macOS when the sampled cap was passed or the job's use could not be read; on Windows only
when Windows reported the cap, which Windows does not guarantee. 2 for a refused request (a command that cannot be
found or is not executable included, and one that fails to start, on every layer and with memory groups on or off),
130 when interrupted while waiting. With `--flatpak` a signal to the whole job gives the signal's number also when the
job handles it (see "Flatpak programs").

## Desktop widget

![The widget's box with made-up jobs: the GPU is busy with train.py for alice, started from Claude Code; one job waits for the GPU and one for memory; two workers run; four agents were active in the last hour and two of them wait; then free memory, three messages and who works in which folder](widget/example.png)

*The widget's own lines for made-up jobs and agents, drawn in a plain box.*

`widget/turnstile-widget.py` prints one box that a desktop widget can show and refresh:

- **GPU:** whose job has it, which program, and the agent that started it ("from Claude Code"); load and memory; since when
  and due by when; other programs on the card, the two largest first.
- **Queue** and **Wait:** who waits for the GPU, for memory or for a worker slot, and why when it is more than the turn.
- **Workers** and **Short runs** by name, **CPU**, **Capped** jobs with their memory and cap (on Linux), **RAM**, and a
  reserved window of your settings that is open or begins within 24 hours.
- **Tasks, Does, Waits:** how many agents did something in the last hour, and what each says it is doing, those that wait
  first. **Msg:** the three newest messages. **Owns:** who works in which folder.

The last group comes from [agentboard](https://github.com/NMAIResearch/agentboard-example), a small message board for the
agents on one computer. It is a separate project; without it the box says that it found no board and shows the rest. The
widget reads the board's file in the folder that `AGENTBOARD_DIR` names, or in the board's usual place
(`~/.local/state/agentboard`). It looks nowhere else. Of a file larger than 4 MiB it reads only the end; where that may
make a number too small, the box says "at least".

`--short` prints a smaller box: the card, the queue, the other jobs and the free memory.

### On KDE Plasma 6, in five steps

1. Get the free widget [Command Output](https://github.com/Zren/plasma-applet-commandoutput) by Zren (GPL-2.0 or later;
   not part of this repository) and put it on your desktop. Its version 13 is for Plasma 6.
2. Open its settings. Under "Command", enter this line with your own whole path. Leave the file where it is, as it looks
   for `turnstile.py` in the folder above; a `~` inside the quotes does not work:

   ```text
   python3 "/full/path/widget/turnstile-widget.py"
   ```

3. Set "Run every" to `10000` ms and switch on "Wait for completion".
4. Under "Appearance", choose a font whose letters all have the same width, such as Hack or Noto Sans Mono.
5. If you set `TURNSTILE_STATE`, `TURNSTILE_CONFIG` or `AGENTBOARD_DIR` in your shell, the desktop does not know of it, and
   the widget would show another queue or no board. Then begin the line in step 2 with, for example,
   `env TURNSTILE_STATE="/full/path"`. The same goes for the two desktops below.

### Elsewhere

- **Any terminal:** `watch -n 10 python3 widget/turnstile-widget.py`
- **GNOME:** with the extension [Argos](https://github.com/p-e-w/argos), put these two lines into a file
  `~/.config/argos/turnstile.10s.sh` and make it executable (`chmod +x`). The top bar shows the card and the queue, and
  the menu under it shows the box:

  ```sh
  #!/bin/sh
  python3 "/full/path/widget/turnstile-widget.py" --argos
  ```

- **Waybar:** a custom module with `"exec": "python3 '/full/path/widget/turnstile-widget.py' --waybar"`,
  `"return-type": "json"` and `"interval": 10`. The bar shows the card and the queue, and the tooltip shows the box.

The program was tried on Linux in a terminal. The steps for KDE, GNOME and Waybar follow those projects' own pages and
were not tried.

### What it does not show

- **What happens inside a session, or whether it waits for you.** The board shows what an agent says about itself.
  [abtop](https://github.com/graykode/abtop) looks inside for Claude Code, Codex and OpenCode, in a terminal. Do not let a
  widget call `abtop --once` every few seconds: by its source of 14 September 2026 it asks Claude (`claude --print`) for a
  title for each session that has none yet, and sends up to 200 characters each of its first message and first answer.
  That counts towards your limits. `abtop --json` does not.
- **Work that agents start without Turnstile,** unless it uses the graphics card.
- **The agent, when it cannot be told.** The widget looks for the nearest agent among the programs that started a job,
  by the program's name. A script that was cut loose from its agent names none, nor do Windows and macOS. Tried with
  Claude Code; the names of Codex, Gemini CLI, Antigravity, Kimi Code, Qwen Code, OpenCode, Copilot CLI, Cursor CLI,
  Aider, Amp, Crush, Auggie, Cline, goose, Pi, Mistral Vibe and Hermes Agent are in the list `AGENTS`, where you can add
  one.
- **The rest of a command.** A command can hold a key or a private folder. So only the name of the program, of its script
  file or of its Python module (`python3 -m pytest`) is shown, and for a few well-known programs a common word after it, as in `npm run`. Where the widget is not sure
  which word is the program, it shows the outer one (`env`) or "a program".
- **Cards other than NVIDIA's and AMD's,** an AMD card beside an NVIDIA one, and which programs use an AMD card. Of more than two cards it shows two and
  counts the rest. Reading an AMD card follows its Linux driver's files and was not tried on a real one.

### Before you share a picture of it

A script's name, an agent's name for itself (`--owner`) and the board's lines are other people's free text. The widget
leaves out what looks like a key, a password, token or key after its name (`password: ...`, `DB_TOKEN=...`), a login
(`-u name:...`, or in a web address), and for owners also hosts, IP addresses and paths. It cannot tell a secret that
looks like an ordinary word or name. The board's lines are otherwise shown as they were written, cut to the box's width,
without control characters; your home folder becomes `~`, and `<` and `|` become `‹` and `¦`, because a desktop could
take them for formatting or for a command. The board does not check who writes: any program of yours can write a line
there under any name.

It only reads: it writes no file, opens no network connection, and reads no conversation, prompt or sign-in. One run
takes about 0.2 seconds.

## Requirements

- Linux with a systemd user manager, and systemd 253 or newer for `OOMPolicy=` on scopes (Debian 12 has 252; an older
  one was tried only with a stand-in). Or set `memory_groups` to `false`, without quotes: jobs then have no memory caps
  and no processor limit. Turnstile adopts the processes a job leaves behind (Linux `PR_SET_CHILD_SUBREAPER`) and starts
  each job in a session of its own, so it waits for all of them before it lets the GPU or a slot go, and if Turnstile
  itself is killed the grant stays taken while any process of that session lives. A job started this way has no
  controlling terminal.
- Or Windows 8 or newer (for the processor limit), or macOS. With `memory_groups` set to `false` there, jobs have no
  caps, but Turnstile still waits for every process of the job.
- Python 3, tried under 3.11 to 3.15; standard library only.
- An NVIDIA GPU and `nvidia-smi` for GPU jobs on Linux and Windows; Turnstile reads the first GPU only. `nvidia-smi`
  must report the card's memory. By NVIDIA's documentation it does not on a DGX Spark, whose GPU shares the main memory:
  there a GPU job waits without end, so use `cap`, which does not queue for the GPU.
- `notify-send` (Linux) is used for overrun notices when present.
- For `--flatpak` only: `bwrap` (bubblewrap) and `xdg-dbus-proxy` on the `PATH`. Flatpak uses both itself, but a system
  can keep its copies in Flatpak's own folder; then install the two packages.

On Linux with systemd 262, on 25 December 2026, under each of Python 3.15.3, 3.14.8, 3.13.14, 3.12.13 and 3.11.15: of
the 176 tests of `tests/test_turnstile.py` 175 ran and passed and one was skipped, the opt-in out-of-memory test; of the
243 of `tests/test_platforms.py` 235 ran and passed and eight were skipped, which need Windows or macOS. The self-test
passed under Python 3.14.8. Windows and macOS: see below.

## Settings (`turnstile.json`)

Slot counts, the short-run limit, the time a short run has to stop at its deadline (`stop_grace_seconds`, 30 by
default), the polling interval, the GPU memory margin, memory groups on or off, default RAM caps, the largest cap a job
may ask for, the RAM kept in reserve and the swap cap. A job that gives no `--ram` is capped at `job_ram_gib` and a
worker at `worker_ram_gib`, both 8 GiB, also where the settings file lacks them. Until December 2026 `job_ram_gib` was
24, so a job that named no cap waited for ever on a machine with less than 36 GiB (the cap and the reserve of 12), and a
file that lacked either setting gave 24 too. Each command reads the file once, as it starts. The `windows` list starts
empty. A window looks like this (local times; the units are systemd user services whose running state also keeps the
window shut, Task Scheduler task names on Windows and launchd labels on macOS):

```json
"windows": [{"name": "nightly job", "start": "05:55", "end": "06:45", "units": ["nightly-job.service"]}]
```

`TURNSTILE_CONFIG` points at another settings file (the tests check the shipped one, so change a copy);
`TURNSTILE_STATE` moves the state from `~/.local/state/turnstile` (`%LOCALAPPDATA%\turnstile` on Windows). Each state
folder is a queue of its own, so every agent has to reach the same one: give a whole path, or one that begins with `~/`
for your own home folder. Any other path is refused, and an empty value counts as none. The last line of `status` names
the folder it read. If the settings hold a name that Turnstile does not know, such as one with a typing mistake,
`status` says so in the line before, and `selftest` in its report; the other commands pass over it without a word.

## Registry (`registry.json`)

The research class needs `--project` naming a project in `registry.json` whose lane is not `support` and whose status is
not `closed`, and `--task` naming the task the job belongs to. The shipped file has two example
projects, which the tests expect there: put your own in a copy and point `TURNSTILE_REGISTRY` at it.

## Behaviour

- **One GPU job at a time** (`run`): a new GPU job waits while any process of the running one lives, also after
  Turnstile itself has been killed (within the limits below). The owner's hold stops new starts. Then scheduled jobs in
  a reserved window, then jobs for a project listed in `registry.json` (with `--project` and `--task`), then everything
  else, first come, first served within each class. A job starts only when its declared GPU memory (from `nvidia-smi`,
  plus a margin) is free and its RAM cap fits beside a reserve. A running job is never pre-empted; a job past its
  declared maximum is reported, not stopped. The grant is released only once the job's processes have ended, also when
  something fails after the job has started and when Turnstile itself is killed: Turnstile follows them through the
  job's memory group, or without one through the processes it adopts and the job's own session, and a grant whose record
  cannot be read stays taken. So does a grant whose record can be read but names a memory group or a Windows job object
  that cannot be asked about (a damaged name: an empty one, one that is not text, or one with a NUL in it): until
  someone removes the record, `status` shows such a GPU job as running and such a slot as in use. A capped job holds no
  grant; `status` lists one whose record names such a group or job object among the capped jobs, as one that still runs.
  A file in the queue folder that is not a ticket Turnstile writes, a damaged one included, is ignored by `status` and
  by the waiting jobs, and left in place. The tests check the memory-group path only where systemd user scopes work (see
  Tests).
- **Reserved windows.** A job that would run into a window waits. While one of the window's systemd user units is still
  running, or its state cannot be read (any answer other than a running state, `inactive` or `failed`), only scheduled
  jobs start, so a late or long scheduled run keeps the GPU.
- **Memory groups.** Every job runs under `systemd-run --user --scope` with `MemoryMax`, `MemorySwapMax`,
  `OOMPolicy=kill` and a processor limit, `CPUQuota` at half the threads the machine reports (1400% for 28 threads),
  however many threads the job starts; the count is the system's own, which Python's `PYTHON_CPU_COUNT` and
  `-X cpu_count` do not change, and a job is refused when it cannot be read. A test reads the cap and
  the limit back from the job's memory group where user scopes work. systemd documents that
  with `OOMPolicy=kill` the rest of a unit is stopped when the kernel's out-of-memory killer stops one of its
  processes; the live test of that is opt-in (see Tests). A memory group whose state cannot be read counts as still
  running. `cap` gives a heavy job that
  needs no GPU the same memory group. The job starts through a small exec step inside its scope, a Python interpreter
  that then gives way to the job; until it does, its own memory (about 4 MB on Linux with Python 3.15.2) counts
  towards the cap and the peak, as the internal step's does on Windows. A file with no `#!` line is refused with 2, as
  with memory groups off: the exec step, like Python, tries no shell for it, where `systemd-run` alone would run it
  under `sh`. A `--ram` below 1 MiB is written as `MemoryMax=1M`.
- **Worker slots** (`worker --kind normal|short`). Six normal and two short slots by default, for agent runs started
  from any terminal; a worker also waits until its RAM cap fits beside the reserve. A short run is declared for at most
  15 minutes. At its deadline it also takes a free normal slot or, when none is free, is asked to stop (SIGTERM) and
  ended (SIGKILL) `stop_grace_seconds` later; a log or terminal write that fails stops neither signal. A slot whose
  record names a job that still runs stays taken, so a short run moved to a normal slot keeps it even if its launcher
  dies. If that slot's record cannot be written, the short run is stopped instead; a slot record that cannot be read
  keeps its slot taken until someone removes it, and `status` names it.
- **Status** (`status`) shows the hold, the running job, the queue, windows, GPU memory and GPU users outside Turnstile,
  available RAM, capped jobs and slots, and the state folder. A GPU program counts as the running job's when it is in
  the job's memory group or, without one, in its session; Windows gives neither, so `status` there says that the list
  may include the job's own. It only reads: it changes and removes nothing, so running it never affects a grant.
- **A waiting job says why it waits,** on its own terminal and in `status`: a GPU job in the queue, a capped job or a
  worker under "Waiting without GPU", each with its memory cap and whether that cap is the settings' default. So a job
  that waits for memory because it named no cap can be told from one that waits its turn. `status` shows the last reason
  the job could record, in a file of its own in the state folder (`waiting/`): its owner, cap, times and reason, not its
  command. The file is removed when the job starts or is interrupted. `status` leaves out one whose job has gone or has
  started; the next job that begins to wait removes those whose job has gone. A record that cannot be written leaves the
  wait as it is and is tried again. Refused before it is queued, as it could never start: a GPU job where there is no
  `nvidia-smi` or whose `--mem` and the margin are more than the card has, and a job whose cap and the reserve are more
  than the machine's whole memory.
- **Flatpak programs** (`--flatpak`, Linux only). `flatpak run` asks the user's systemd for a memory group of its own
  for the program it starts, so the program leaves the job's group: the job's caps do not hold it, and Turnstile does
  not wait for it. A job that starts a Flatpak program, itself or through a script, is declared with `--flatpak`; the
  program then stays in the job's group. See "Flatpak programs" below.

## Windows and macOS

Windows and macOS have no systemd, so there every job runs under Turnstile's internal step (`turnstile.py _job`),
which keeps the job's caps and stays until every process of the job has ended; it refuses to run unless it is started
as Turnstile starts it. The queue, the classes, the windows, the slots, the hold, the records and `status` are the same
code on every system.

| | Linux | Windows | macOS |
|---|---|---|---|
| Each job runs in | a systemd scope | a job object (no breakaway, no kill on close) | a session of its own |
| Memory cap | `MemoryMax`, hard; swap capped apart | committed memory, hard (RAM and page file together); the job ended with 137 when Windows reports the cap | the processes' physical footprint summed, sampled ten times a second |
| Processor limit | `CPUQuota`, hard: half the threads | CPU rate with a hard cap: half of all processors' cycles | the processes stopped while they are ahead of half the threads, then continued (sampled; a process's time includes its waited-for children's) |
| Polite stop, then kill | SIGTERM, then SIGKILL | CTRL_BREAK to the job's process group, then the whole job object ended with 137 | SIGTERM, then SIGKILL, to every process of the session |
| GPU lock and slots | `flock`, kept by the job's processes | a file opened with no sharing, kept by the internal step and the job | `flock`, as on Linux |
| Reserved units | systemd user units | Task Scheduler tasks, by name (`Get-ScheduledTask`) | launchd labels (`launchctl list LABEL`) |
| GPU memory | `nvidia-smi` | `nvidia-smi` | none: a GPU job's `--mem` counts towards its RAM |
| Overrun notice | `notify-send` | a log line | `osascript` |
| Flatpak programs (`--flatpak`) | kept in the job's scope | refused | refused |
| State | `~/.local/state/turnstile` | `%LOCALAPPDATA%\turnstile` | `~/.local/state/turnstile` |
| **State of testing** | implemented and live-tested | **tested on GitHub's runners only**, last with the first version of 25 December 2026 (below) | **tested on GitHub's runners only**, last with the first version of 25 December 2026 (below) |

"Tested on GitHub's runners only": the last version of 23 December 2026 passed the platform tests and the self-test
there on all six machines, Windows and macOS under Python 3.12, 3.14 and 3.15. The first version of 25 December, with
the same `turnstile.py`, passed on five of them. On the sixth, Windows under 3.14, the platform tests passed and the
self-test found a fault: at its memory cap a job can leave Turnstile's internal step no memory either, and the step then
ended with 1 before it had ended the job. This version mends that. The mend has been tried on Linux only, against a
stand-in for Windows: most of its tests raise the error where the step asks for memory, and in one Linux itself refuses
the memory. Two tests that try it on Windows itself have not run yet. The workflow starts at every push, so the
repository's Actions page has the later results. Most of the Windows layer has been tried only on Linux, against
stand-ins, and so has what this version adds. Not yet tried on Windows: the refusal of a `.cmd` file by its bare name, a
Ctrl+C while a job runs, and the names `status` gives GPU programs there. Neither layer has yet been used day to day on
a workstation. `REVIEW_HISTORY.md` has the earlier runs and which test uses which stand-in.

`turnstile.py selftest` checks a machine's caps for real (a job past its memory cap, every thread busy, a
launcher killed, a run that ignores the polite stop) and prints a report; `.github/workflows/platforms.yml` runs the
tests and the self-test on Windows and macOS runners. Every system also runs the tests against fakes (the Windows layer
against a fake `kernel32`, the macOS layer's readers against a fake `libSystem` and its internal step against a fake
session), and Linux runs the macOS layer itself, with `/proc` readers in place of `libproc` (`TURNSTILE_LAYER=session`).
Those readers place a process whose `/proc` entry is hidden by asking `getsid`, which cannot tell a zombie, so such a
process is listed until its parent reaps it.

What cannot be equal:

- **Windows' polite stop** reaches only console programs that share Turnstile's console. A windowed or detached program
  gets no warning: at a short run's deadline it is ended when its grace runs out. This is accepted.
- **Windows' memory cap** counts committed memory, where Linux counts what the job's group uses: a program that commits
  much and touches little is stopped sooner, one that maps large files later. Windows' commit covers RAM and the page
  file together, so `swap_cap_gib` does nothing there. At the cap an allocation fails, in whichever process asked.
  Turnstile ends the whole job with 137 when Windows reports the cap on the job's completion port, and Windows does not
  guarantee that report (Microsoft's documentation of `JOBOBJECT_ASSOCIATE_COMPLETION_PORT`): without it the job goes
  on, or ends with its own status (often its own out-of-memory error), and the cap is not marked. The internal step is in
  the job too, so at the cap it may get no memory: it writes the result for that case before the job starts. When it
  can see nothing of its job for two seconds or more, it ends the job with 137, and the cap is not marked.
- **Windows:** if the internal step dies before its job, Turnstile ends the job, with 137. It does so when the step has
  left no result of a job that ended by itself and Windows still counts a process of the job at six looks in a row, a
  fifth of a second apart. Windows can still count a process that has ended: a job that did end by itself, but whose
  result could not be written, gets 137 too if that lasts so long.
- **Windows:** a process another service starts (COM, WMI's `Win32_Process.Create`, Task Scheduler) is outside the job,
  as D-Bus activation is outside the scope on Linux. In a nested job (a terminal or tool that runs its processes in a
  job of its own), the processor rate is a share of the parent job's and the commit limit is the tighter of the two.
  The processor limit cannot be set under Remote Desktop Services with Dynamic Fair Share Scheduling; such a job is
  refused rather than run without it. The internal step's own memory counts towards the job's cap.
- **Windows:** if Turnstile and its internal step are both killed, the job object keeps its caps, but a later
  Turnstile can no longer find it by name; the lock then stays only with the job's own process, which inherited it.
  When Turnstile must end a job and holds no handle to its job object, it opens one by the job object's name; should
  that fail too, only the internal step is ended, Turnstile says so, and the job's processes keep the grant through
  the lock they inherited.
- **Windows:** a command is refused before its wait when neither `PATH` (with `PATHEXT`) nor Windows' own search for a
  program (Python's folder, the current folder, the system folders, then `PATH`) finds it, or when it is a `.cmd` or
  `.bat` file given by its bare name; any other that is found but that Windows cannot start, such as a `.py` file by its
  bare name, is refused by the internal step, with 2. In that search a name whose last character is a period gets no
  `.exe`, and a folder that cannot be read is passed over.
- **macOS has no hard cap of either kind:** both are enforced from samples, so a job can overshoot between samples, and
  both stop if the internal step is killed. A process the step had stopped is then continued by Turnstile when it sees
  the step gone; if Turnstile was killed too, it stays stopped, holding its grant, until the next Turnstile `run`, `cap`
  or `worker` command that is not refused continues it. The processor limit does nothing for the job while it is
  stopped: no network replies, no screen updates.
- **macOS:** the processor limit counts a process's own time and that of the children it has waited for, so children
  that start and end between two samples are charged through their parent; a child whose parent has ended first is
  waited for by the system instead, and its time after its last sample is not counted. A process whose use cannot be
  read counts at its last reading; one that stays unreadable for 0.3 s (one running as another user, as a setuid program
  does, included) stops the job with 137, as does a session that cannot be read for as long. The session counts as
  unreadable only when a process whose session cannot be read may be the job's: one already known in it, or a child
  of one of those or of a process just read. What is known depends on who reads: for the internal step, its processes
  at the last sample, those it stopped and the job's own; for Turnstile's wait, those of its last reading; for a
  signal Turnstile sends to the session, the check that the session still lives and the wait's first reading, only
  the session's leader, the internal step; for the check of the layer before a job, Turnstile's own process. Any other
  is left out: another
  user's process, and, though it may be the job's, a child whose parent cannot be read either, or has ended so that the
  system gave it to another. While the session cannot be read whole, a stop or a continue still reaches each of its
  processes that can be read.
- **macOS:** no reading of GPU memory, and no list of GPU users outside Turnstile. A process that starts its own
  session (`setsid`) leaves the tracking, as on Linux with memory groups off.
- **Windows and macOS:** the internal step keeps the lock until it has seen the job's last process end, and Turnstile
  then reads the job's process count about every fifth of a second, so a grant usually comes free a fraction of a second
  after the job has ended, with no fixed bound (a loaded machine is slower). It stays taken while the count cannot be
  read, and on Windows while a handle to an ended process still keeps it in the job's count.
- **Everywhere:** half the threads' time is not half the work where cores differ (performance and efficiency cores).

## Flatpak programs

```text
python3 turnstile.py cap --flatpak --ram 8 --max 30 --owner carol -- flatpak run org.example.Renderer in.file out.file
```

With `--flatpak` the job's memory group holds three things: a small supervisor, a filtered session bus
(`xdg-dbus-proxy`) and the job, which `bwrap` starts with that bus in place of the session bus and with the user
manager's private socket folder hidden. `flatpak run` should then find no systemd to ask, and start its program where it
is. This was tried with ordinary commands in its place, never with a real Flatpak program.

- **What the job reaches on the session bus:** the keyring, by a list of named calls (`FLATPAK_BUS_RULES` in
  `turnstile.py`), and the bus itself. Nothing else: no portal (so no file chooser, no opening of links, no
  `flatpak-spawn`), no notifications, no systemd. A program that needs one of them fails there, or does without.
- **The keyring calls read and write.** They search, unlock and read secrets, and they create and change them
  (`CreateCollection`, `CreateItem`, `SetSecret`), as a program that signs in may keep its token there. Turnstile does
  not limit which entries; that is the keyring's own matter. The calls have not been tried with a real keyring.
- **What stays the same:** files, devices, the network, the caps, the GPU lock and the slots, the refusal with 2 of a
  command that cannot be started, and the status Turnstile returns for the job. One exception: after a stop signal to
  the whole job the status is the signal's (143 for SIGTERM), also when the job handles the signal, as it ends the
  guard's own processes too.
- **When the guard cannot be made** nothing of the job runs, and it is refused with 2. What can be checked is checked
  before the wait: Windows and macOS, memory groups off, no `bwrap` or `xdg-dbus-proxy`, no standard session bus
  (`unix:path=/run/user/UID/bus`), a state folder whose path is too long for a socket. A fault that shows only when the
  guard starts, such as a folder that cannot be made or a bus that does not become ready, refuses the job then, after
  its wait.
- **When the bus ends while the job runs,** the job goes on without the keyring. Turnstile says so once the job has
  ended, and the status stays the job's own.
- **What it leaves:** a folder for each such job in the state folder (`flatpak/`), with the rules that were in force and
  the proxy's log, which says which messages went where and can hold names the job asked the bus about. Turnstile does
  not remove these folders; it removes the socket in them when the job ends, where it can.
- **What it is not:** a protection against a program that sets out to leave the job. It does not reach a Flatpak program
  that was already running: starting a second window of one can hand the work to the first, outside the job. It does
  nothing for a job started without `--flatpak`, and Turnstile cannot start another job from inside it.

## Limits

- An agent with a home folder of its own (another user, a container, a changed `HOME`) has a state folder of its own and
  so a queue of its own: two GPU jobs can then run at once. The last line of `status` shows which folder it read; give
  every agent the same whole path in `TURNSTILE_STATE`, not one that begins with `~`, which is each one's own home.
- Turnstile asks systemd for the caps and refuses when systemd refuses. It does not read back whether the kernel keeps
  them; `selftest` does, for the memory and the processor.
- Advisory: the GPU lock and the slots bind only processes started through Turnstile. `status` shows other GPU users,
  and their memory counts against free memory, but they are not scheduled.
- The memory check looks at what is free now. Running jobs that have not yet filled their caps are not counted, so the
  caps together can be more than the machine has.
- Not a security boundary: any process of the same user can ignore it. The internal step's checks of how it was started
  guard against accidental use only.
- Strict priority: the classes have no ageing, so a steady stream of scheduled or research jobs can keep other jobs
  waiting.
- GPU jobs past their declared maximum keep running until someone decides; only short worker runs are stopped, at their
  deadline, when no normal slot is free or its record cannot be written.
- Turnstile follows a job through its memory group, or with memory groups off through its process tree and its session.
  A process the job has another service start (D-Bus activation, or `systemd-run` without `--scope`) is outside all of
  these. With memory groups on, one moved into a scope of its own (`systemd-run --scope`) leaves the job's memory group;
  with them off it stays in the process tree and the session. A Flatpak program does so by itself, unless the job is
  declared with `--flatpak`. One that starts a session of its own (`setsid`) leaves the session once Turnstile has
  gone. Turnstile does not wait for processes outside what it follows. The tests do not
  exercise these ways of leaving what Turnstile follows.
- A job's session is known by its id, which the system gives to no new process while the session has processes. A
  record left after its job has ended can name an id the system has since given again. Turnstile tells that from the
  job's session by the start time of the process with that id, but not once that process has ended too while its
  session lives on: that session then keeps the grant taken while it lives, and on macOS its processes are continued,
  which changes nothing for a process that is not stopped but continues one its owner had stopped on purpose. Nor are
  the two told apart when the start of either process cannot be read: the session then keeps the grant taken while it
  lives too, but on macOS, once Turnstile has waited for the internal step, it sends that session no signal.
- On Linux with memory groups on, a job whose Turnstile is killed in the job's first moment, before its start step has
  reported, may not run at all. When this was tried, nothing of the job was left and the next one started.
- With memory groups off, if Turnstile cannot write a job's record after starting it and is then killed, the grant is
  held only through the lock descriptor the job inherited: by every process of the job that still has it open (the
  job's own process, and the processes it starts unless they close it). A process that has closed it does not hold the
  grant.
- The rules (an owner's hold, a research class, six plus two worker slots) are one workstation's policy. Adapt them.

## Alternatives

- **with-limits**: one command that puts a process tree under memory, sustained processor and wall-clock limits on
  macOS, Windows and Linux; prior art for this version's Windows launch gate and macOS stop-and-resume processor limit.
  Its memory limit is sampled on every system (resident memory), where Turnstile's Windows cap is the job object's own.
  A Rust program, installed with Cargo.
- **Process Governor** (`procgov`) and **jobrun**: memory and processor limits for Windows processes through job
  objects.
- **cpulimit**: a processor limit by stopping and resuming, on Linux, macOS and FreeBSD.
- **pueue**: a general queue for shell commands, with groups, per-group parallel limits and groups you can pause; a
  group allowed one parallel task runs its tasks one at a time.
- **GPU Task Spooler** (`justanhduc/task-spooler`): queues CPU and GPU jobs and hands out free GPUs on small servers.
- **worker-q**: a broker for GPU, RAM and CPU work shared by AI coding agents, with declared footprints, priorities and
  time-limited reservations; its notes describe use on Windows.
- **dibs** (`andrewboldi/dibs`, new in November 2026): a job queue for one Linux machine where Claude Code, Codex and
  other agents reserve the GPU, processors and memory. Short jobs go first, and it stops a GPU process that was started
  outside the queue, which Turnstile does not.
- **gpu-queue** (`ChiShengChen/gpu-queue`, new in December 2026): like Turnstile one Python file without other packages,
  for one shared workstation. It has a web page that shows the queue, and it can schedule several cards.
- **CPUPlumber** (new in December 2026): a queue for the heavy builds and tests of several agents on one computer, on
  macOS and Linux. A command starts when measured processor time and memory are free.
- **gpuq** (`rrenaud/gpuq`, new in November 2026): a GPU queue for shared Linux research machines, with a history of the
  runs, and with a GNOME extension and a Waybar output of its own.
- **agent-throttle**: a machine-wide semaphore, and a Claude Code hook that blocks test runs started without an explicit
  worker count or above a ceiling.
- **gpu-swap**: one job at a time around a local Ollama server, which can unload its models and restores them
  afterwards.
- **Slurm**: a full workload manager, with job priorities and reservations.
- **`systemd-run --user --scope -p MemoryMax=...` alone**: if all you need is to start each job in a scope with
  systemd's `MemoryMax` setting; Turnstile starts each job that way when memory groups are on.

Turnstile's approach may suit a workstation where several agent sessions share one GPU and where one readable file is
preferred to a scheduler.

## Tests

```text
python3 -m unittest discover -s tests
```

`tests/test_turnstile.py` (Linux): 176 tests, using a fake `nvidia-smi`, a fake `systemctl` for reserved units, a fake
`systemd-run` for the exec step in a memory group (the `FirstReadExecStep` class), and temporary state. The `--flatpak`
guard is tested against fakes (`FlatpakGuard`) and, where it works, for real with ordinary commands
(`FlatpakGuardLive`), among them that the GPU and a worker slot stay taken while a process of the job outlives Turnstile
and the guard; no test starts a Flatpak program or uses a keyring. The memory-group tests need `systemd-run --user
--scope` and are skipped where it does not work. One of them lets the kernel stop a job at its cap in the self-test's
quiet way. Another does so as a real job meets it, and runs only when `TURNSTILE_LIVE_OOM_TEST=1` is set: the desktop
may then show a notice that a program was closed because memory ran out.

`tests/test_platforms.py` (every system): the Windows layer against a fake `kernel32`, the macOS readers against a fake
`libSystem`, the macOS layer for real (on Linux with `/proc` readers), a test for each fault the earlier reads found,
and the refusals before a job is queued. Its first lines say what each class is for. On Windows and macOS run it alone,
as the Linux tests need Linux:

```text
python3 -m unittest -v tests.test_platforms
python3 turnstile.py selftest --report selftest.json
```

`tests/test_widget.py`: 68 tests of the widget, most of them on Linux only, with made-up process lists, a fake
`nvidia-smi`, a made-up board and made-up files of an AMD card. One plants keys, passwords, addresses and private folders
in commands, owners, the hold's note, programs on the card and the board, and checks that none reaches the screen. All 68
passed on 25 December 2026 under Python 3.11 to 3.15 on Linux.

## Changes in the version of 25 December 2026

- A desktop widget, `widget/turnstile-widget.py`, with its tests. See "Desktop widget".
- Four newer tools under "Alternatives".
- **On Windows a job at its memory cap could go on without its keeper.** The cap can leave Turnstile's internal step no
  memory either. The step then failed as it wrote the job's result, before it had ended the job, and Turnstile gave 1 in
  place of 137. Now that result is written before the job starts, and the step tries for about a second each to put it in
  place and to end the job, also when Windows refuses either for want of memory. Should the step die, Turnstile itself
  ends the job; before, it only waited for it. GitHub's Windows runner found the fault; the mend has not run on Windows
  yet.

## Changes in the version of 23 December 2026

- **One queue from every folder.** With `TURNSTILE_STATE` written as `~/folder` in quotes, as a relative path or left
  empty, each working folder had a queue of its own, and two GPU jobs ran at once. `~/` now means your home folder, an
  empty value counts as none, and any other path that is not whole is refused, for `status`, `hold` and `release` too.
- **On Linux with systemd 258 or newer** (`systemd-run --version`), jobs with `${NAME}` in their words may have run with
  empty values, and still reported success: `systemd-run` replaced `${NAME}`, `$NAME` as a whole word, and `$$`. Every
  word now reaches the job as written.
- A GPU job without `nvidia-smi` or with a `--mem` above what the card has, and a job whose cap and the reserve are more
  than the machine's memory, are refused at once, with the way out. They used to wait without end, and such a GPU job
  kept every GPU job behind it waiting.
- Settings, a registry or a state folder that cannot be used are refused with one line and 2, not a traceback and 1.
  The line names a setting of the wrong kind, such as a number in quotes, or `"false"` in quotes for `memory_groups`,
  which counted as true. A settings file saved with a byte order mark works.
- `status` says when memory groups are off, so that jobs have no caps, and names settings that have no effect and its
  state folder. `selftest` refuses a settings file that cannot be read or holds a value of the wrong kind, as a job does,
  and its report says when a job that gives no `--ram` would be refused.
- The self-test's memory check no longer leaves a failed memory group behind, which a desktop such as KDE's reports.
- The check of the memory groups before a job waits asks for all four settings a job gets, and its refusal says what to
  do.
- One Ctrl+C reaches the job once, not twice, so a job that saves on Ctrl+C can finish saving. What a job starts in a
  process group of its own, as `timeout` does, still gets it from Turnstile, and may get it more than once. A SIGINT
  sent by hand to Turnstile alone, while it runs in a terminal's foreground, now reaches only those; SIGTERM reaches the
  whole job.
- On Windows (not yet tried there) a `.cmd` or `.bat` file given by its bare name is refused before the wait, with the
  way that works, and Turnstile handles a Ctrl+C while a job runs.
- `status` no longer lists the running job's own GPU programs as outside Turnstile (on Windows it still does, and says
  so).
- Agents in different time zones, or the hour when summer time ends, no longer turn the queue round. Change the file
  while no job waits: tickets of the version before carry local times.
- The README starts with the first run and what to tell your agents. Older reads and runs are in `REVIEW_HISTORY.md`.

## Changes in the version of 22 December 2026

- A waiting job says why it waits in `status`, not only on its own terminal.
- A job that names no memory cap gets 8 GiB, not 24. **If your jobs relied on the old default, set `job_ram_gib` to 24
  or give `--ram`:** a job that outgrows its cap is stopped. The same change reaches workers whose settings file has no
  `worker_ram_gib`: they had 24 and now get 8, so **set `worker_ram_gib` to 24 there** if they need it.
- `status` prints more: the memory cap and the reason after each queued GPU job, and a new part, "Waiting without GPU".
  A program that reads its output by line number may need a change.
- The check of the memory groups before a job waits no longer runs a program called `true` from the `PATH`, but Python
  itself.
- `--flatpak` keeps a Flatpak program in its job's memory group (Linux).
- The README has a section for the first run, with settings for a smaller machine.
- One class of the platform tests carries the skip it lacked on Windows (see `REVIEW_HISTORY.md`), and two of the Linux
  tests no longer kill Turnstile before the job they watch has begun, which made one fail once on a busy machine.

A GPU job's reason has a record of its own and is not written into its queue ticket, because on Windows replacing a file
can make another job's read of it fail for a moment, and the order of the queue rests on the tickets.

## Review status

Gemini 4 Neon, a model of Google, read the widget of 25 December 2026 three times without running it: a first, smaller
version, and then the whole box twice. The first reading found commands whose password or folder reached the screen
(`bash -s PASSWORD` was one), owners' names that were addresses, a process name that ended the widget and a text that
made it slow. The second found that the whole board was read each time, however large, and that a pipe in its place
stopped the widget; that one line with a wrong time hid all agents; three ways in which a command still showed a word
too many; a password in an owner's name; and steps for GNOME that could not work. The third found it fit, with one gap:
a login after `-u` and a password after a name such as `DB_PASS`. All of that is mended and has tests; the last mend has
not been read since. What follows is about `turnstile.py`.

Before release, Gemini 4 Neon, a model of Google, read the changes in this version without running them, and then the
mends that followed from its reading. Its last points were mended after that and not read again. Its first answer was
cut off after a summary and one finding, and neither time did it have the whole program or the tests' logs. On 25
December 2026 the same model read the first form of the mend for Windows (see "Changes"), without running it. It found
lines at the cap that could still fail for want of memory, errors of Windows' own for that which were not tried again,
and two sentences here that said too much. All of that was changed, and Turnstile now ends a job whose step has died.
The model then read that form too, and found two more points: the step did not look at whether Windows had ended the job,
and Turnstile could take a job that had ended for one still running, after a pause of the machine or while Windows still
counted an ended process. Both are changed, and these last changes have not been read since. `OPEN_FINDINGS.md` has what
is left.

The read before that was of the version of 22 December 2026: that day an OpenAI GPT-6.3-Astra model read what that
version changed, with the maker's own account of the tests. It ran nothing, and it did not have the rest of the program,
the tests' logs, a keyring, Windows or macOS. It found no way for two jobs to hold the GPU at once, and fifteen things
to change, eleven of them before release. The weightiest: a check ran whatever program called `true` stood first on the
`PATH`, before the job's turn and outside its caps; a fault in a waiting record could end the wait, or through a linked
folder cost a job its ticket; and when the guard's bus ended early, 2 took the place of the job's own status. All
fifteen have led to a change; what was changed after that read has had none. One is met in part: after a stop signal a
job with `--flatpak` still loses its own status (see "Flatpak programs").

The versions of October and November 2026 were read by models of OpenAI and Google; `OPEN_FINDINGS.md` holds the
findings that are still open, and `REVIEW_HISTORY.md` the whole account.

## AI assistance

Written with AI assistance (Anthropic Claude Opus 5.5 and Claude Opus 5.6 in Claude Code).

## Licence

Code under the MIT licence, documentation under CC BY 4.0; see `LICENSE.md`.
