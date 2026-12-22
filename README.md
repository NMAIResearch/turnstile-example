# Turnstile (worked example)

`turnstile.py` is a single-file admission queue for several AI agent sessions that share one workstation's GPU and
memory: one GPU job at a time, a fixed number of worker slots, and, with memory groups on (the default), a memory cap
and a processor limit set on every job it starts. It runs on Linux, Windows and macOS (see "Windows and macOS" for how
far each is tested). It is shared as a worked example of one workstation's rules, not as a general scheduler: read it,
then adapt the rules or use one of the tools under "Alternatives".

## Behaviour

- **One GPU job at a time** (`run`): a new GPU job waits while any process of the running one lives, also after
  Turnstile itself has been killed (within the limits below). The owner's hold stops new starts. Then scheduled jobs in
  a reserved window, then jobs
  for a project listed in `registry.json` (with `--project` and `--task`), then everything else, first come, first served
  within each class. A job starts only when its declared GPU memory (from `nvidia-smi`, plus a margin) is free and its
  RAM
  cap fits beside a reserve. A running job is never pre-empted; a job past its declared maximum is reported, not stopped.
  The grant is released only once the job's processes have ended, also when something fails after the job has started
  and when Turnstile itself is killed: Turnstile follows them through the job's memory group, or without one through
  the processes it adopts and the job's own session, and a grant whose record cannot be read stays taken. So does a
  grant whose record can be read but names a memory group or a Windows job object that cannot be asked about (a
  damaged name: an empty one, one that is not text, or one with a NUL in it): until someone removes the record,
  `status` shows such a GPU job as running and such a slot as in use. A capped job holds no grant; `status` lists one
  whose record names such a group or job object among the capped jobs, as one that still runs. A file in the queue
  folder that is not a ticket Turnstile writes, a damaged one included, is ignored by `status` and by the waiting jobs,
  and left in place.
  The tests check the memory-group path only where systemd user scopes work (see Tests).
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
- **Worker slots** (`worker --kind normal|short`). Six normal and two short slots by default, for agent runs started from
  any terminal; a worker also waits until its RAM cap fits beside the reserve. A short run is declared for at most 15
  minutes. At its deadline it also takes a free normal slot or, when none is free, is asked to stop (SIGTERM) and ended
  (SIGKILL) `stop_grace_seconds` later; a log or terminal write that fails stops neither signal. A slot whose record
  names a job that still runs stays taken, so a short run moved to a normal slot keeps it even if its launcher dies. If
  that slot's record cannot be written, the short run is stopped instead; a slot record that cannot be read keeps its
  slot taken until someone removes it, and `status` names it.
- **Status** (`status`) shows the hold, the running job, the queue, windows, GPU memory and GPU users outside Turnstile,
  available RAM, capped jobs and slots. It only reads: it changes and removes nothing, so running it never affects a
  grant.
- **A waiting job says why it waits,** on its own terminal and in `status`: a GPU job in the queue, a capped job or a
  worker under "Waiting without GPU", each with its memory cap and whether that cap is the settings' default. So a job
  that waits for memory because it named no cap can be told from one that waits its turn. `status` shows the last reason
  the job could record, in a file of its own in the state folder (`waiting/`): its owner, cap, times and reason, not its
  command. The file is removed when the job starts or is interrupted. `status` leaves out one whose job has gone or has
  started; the next job that begins to wait removes those whose job has gone. A record that cannot be written leaves the
  wait as it is and is tried again.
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
| **State of testing** | implemented and live-tested | **tested on GitHub's runners only**, last on 18 November 2026, two versions before this one (below) | **tested on GitHub's runners only**, last on 18 November 2026, two versions before this one (below) |

"Tested on GitHub's runners only": `tests/test_platforms.py` and the self-test passed on GitHub's hosted runners on
12 November 2026, under Python 3.12.10 and 3.14.10: Windows on Microsoft Windows Server 2025 (10.0.26100) with 2
threads, and macOS 26.7.2 on Apple silicon with 5 threads. That was the version before the fixes of the review below.
The fixes passed the same tests and the self-test on GitHub's hosted Windows and macOS runners on 13 November 2026,
under Python 3.12 and 3.14. The code changed since, for the faults the reads of 16, 17 and 18 November found (below),
and the version of 18 November 2026, two before this one, ran there that day. On Windows, under Python 3.12 and 3.14,
123 of its 196
platform tests passed, 71 were skipped and the self-test passed, but two tests of the first read's F07 failed, each with
an error in its cleanup, as their class borrowed the test parts of the macOS layer without that layer's skip on Windows.
On macOS, under Python 3.12, 179 of the 196 passed, 17 were skipped and the self-test passed; under Python 3.14 no
runner took the job. The version after it adds the skip, and a test that fails when a class takes another class's test
parts without that class's skips, in the ways the test reads (see Tests). Neither that version nor this one has run
there yet: what this one adds (below) has been tested on Linux only, the waiting records also on the macOS layer there.
The review's fixes to the
Windows layer (the `SolRead` classes) are tested against a fake `kernel32`, and its fixes to the side of Turnstile that
starts the internal step on the macOS layer only, against a fake step. Of the later changes' Windows tests, the third
and fourth reads' (`ThirdReadWindows`, `FourthReadWindows`) and the first read's test of the thread count use the fake
`kernel32`; the first read's others (in `FirstReadSupervisorStart` and `FirstReadLow`) and the third read's tests of the
search for a program (`ThirdReadSearch`) use mocks and folders of their own. The native Windows tests that ran there
cover the lock, a process's liveness and start time, the free memory and the memory-group check (`groups_problem`); the
native test of the thread count, added since, passed there on 18 November. Neither layer has yet been used day to day on
a workstation. `turnstile.py selftest` checks a machine's caps for real (a job past its memory cap, every thread busy, a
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
  on, or ends with its own status (often its own out-of-memory error), and the cap is not marked.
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
- **Windows:** a command is refused before its wait only when neither `PATH` (with `PATHEXT`) nor Windows' own search
  for a program (Python's folder, the current folder, the system folders, then `PATH`) finds it; one found but that
  Windows cannot start is refused by the internal step, with 2. In that search a name whose last character is a period
  gets no `.exe`, and a folder that cannot be read is passed over.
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
  then reads the job's process count about every fifth of a second, so a grant usually comes free a fraction of a
  second after the job has ended, with no fixed bound (a loaded machine is slower). It stays taken while the count cannot
  be read, and on Windows while a handle to an ended process still keeps it in the job's count.
- **Everywhere:** half the threads' time is not half the work where cores differ (performance and efficiency cores).

## Flatpak programs

```text
python3 turnstile.py cap --flatpak --ram 8 --max 30 --owner carol -- flatpak run org.example.Renderer in.file out.file
```

With `--flatpak` the job's memory group holds three things: a small supervisor, a filtered session bus
(`xdg-dbus-proxy`) and the job, which `bwrap` starts with that bus in place of the session bus and with the user
manager's private socket folder hidden. `flatpak run` then finds no systemd to ask, and starts its program where it is.

- **What the job reaches on the session bus:** the keyring, by a list of named calls (`FLATPAK_BUS_RULES` in
  `turnstile.py`), and the bus itself. Nothing else: no portal (so no file chooser, no opening of links, no
  `flatpak-spawn`), no notifications, no systemd. A program that needs one of them fails there, or does without.
- **The keyring calls read and write.** They search, unlock and read secrets, and they create and change them
  (`CreateCollection`, `CreateItem`, `SetSecret`), as a program that signs in may keep its token there. Turnstile does
  not limit which entries; that is the keyring's own matter. The calls have not been tried with a real keyring.
- **What stays the same:** files, devices, the network, the caps, the GPU lock and the slots, the refusal with 2 of a
  command that cannot be started, and the status Turnstile returns for the job. One exception: after a stop signal to the whole job
  the status is the signal's (143 for SIGTERM), also when the job handles the signal, as it ends the guard's own
  processes too.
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

## Requirements

- Linux with a systemd user manager, and systemd 253 or newer for `OOMPolicy=` on scopes. Or set `memory_groups` to
  `false`: jobs then have no memory caps and no processor limit. Turnstile adopts the processes a job leaves behind
  (Linux
  `PR_SET_CHILD_SUBREAPER`) and starts each job in a session of its own, so it waits for all of them before it lets the
  GPU or a slot go, and if Turnstile itself is killed the grant stays taken while any process of that session lives. A
  job started this way has no controlling terminal.
- Or Windows 8 or newer (for the processor limit), or macOS. With `memory_groups` set to `false` there, jobs have no
  caps, but Turnstile still waits for every process of the job.
- Python 3, standard library only.
- `nvidia-smi` for GPU jobs on Linux and Windows; Turnstile reads the first GPU only. `notify-send` (Linux) is used for
  overrun notices when present.
- For `--flatpak` only: `bwrap` (bubblewrap) and `xdg-dbus-proxy` on the `PATH`. Flatpak uses both itself, but a system
  can keep its copies in Flatpak's own folder; then install the two packages.

On Linux with systemd 262, on 22 December 2026, under each of Python 3.15.3, 3.14.8 and 3.12.13: of the 154 tests of
`tests/test_turnstile.py` 153 ran and passed and one was skipped, the opt-in out-of-memory test; of the 200 of
`tests/test_platforms.py` 196 ran and passed and four were skipped, which need Windows or macOS. The self-test passed
under Python 3.14.8. Windows and macOS: see above.

## First run

1. `python3 turnstile.py selftest` checks the caps on your machine with small jobs of its own, in about half a minute.
   Its first check fills a capped job with 256 MiB on purpose. On Linux the kernel then stops that job, and your desktop
   may show a notice that a program was closed because memory ran out. The check's cap reaches its own job only: a notice
   that names another program is about something else.
2. Fit the settings to your memory, in a copy: copy `turnstile.json`, change the copy, and set `TURNSTILE_CONFIG` to its
   path wherever jobs are started, as a start without it uses the shipped file. (The tests check the shipped file, so
   leave that one as it is.) A job starts only when its cap and the reserve are free together. The shipped caps (8 GiB)
   and reserve (12 GiB) ask for 20 GiB available, which suits a machine with 32 GiB or more. With 16 GiB, try
   `"ram_reserve_gib": 3` and 4 for `job_ram_gib` and `worker_ram_gib`, which ask for 7. A job that asks for more than the
   machine can ever free waits for ever: its message gives what it needs and what is available, not that it can never
   fit. On macOS a GPU job's `--mem` counts with its cap.
3. Run a first small job, and look at the state:

   ```text
   python3 turnstile.py cap --ram 1 --max 1 --owner me -- python3 -c "print('hello')"
   python3 turnstile.py status
   ```

   On Windows write `py` or `python`, whichever starts Python there, in place of each `python3`. `echo` is no program of
   its own there, so it cannot be the job.
4. If you use the research class, put your projects in a copy of `registry.json` and set `TURNSTILE_REGISTRY` to its
   path. Tell your agents to start heavy work through Turnstile: it binds only what is started through it.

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

## Settings (`turnstile.json`)

Slot counts, the short-run limit, the time a short run has to stop at its deadline (`stop_grace_seconds`, 30 by default),
the polling interval, the GPU memory margin, memory groups on or off, default RAM caps, the largest cap a job may ask
for,
the RAM kept in reserve and the swap cap. A job that gives no `--ram` is capped at `job_ram_gib` and a worker at
`worker_ram_gib`, both 8 GiB, also where the settings file lacks them. Until December 2026 `job_ram_gib` was 24, so a job
that named no cap waited for ever on a machine with less than 36 GiB (the cap and the reserve of 12), and a file that
lacked either setting gave 24 too. The `windows` list
starts empty. A window looks like this (local times; the
units are systemd user services whose running state also keeps the window shut, Task Scheduler task names on Windows
and launchd labels on macOS):

```json
"windows": [{"name": "nightly job", "start": "05:55", "end": "06:45", "units": ["nightly-job.service"]}]
```

`TURNSTILE_CONFIG` points at another settings file; `TURNSTILE_STATE` moves the state from `~/.local/state/turnstile`
(`%LOCALAPPDATA%\turnstile` on Windows).

## Registry (`registry.json`)

The research class needs `--project` naming a project in `registry.json` whose lane is not `support` and whose status is
not `closed`, and `--task` saying which task puts the job in that project's scope. The shipped file has two example
projects, which the tests expect there: put your own in a copy and point `TURNSTILE_REGISTRY` at it.

## Limits

- Advisory: the GPU lock and the slots bind only processes started through Turnstile. `status` shows other GPU users, and
  their memory counts against free memory, but they are not scheduled.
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
- **Process Governor** (`procgov`) and **jobrun**: memory and processor limits for Windows processes through job objects.
- **cpulimit**: a processor limit by stopping and resuming, on Linux, macOS and FreeBSD.
- **pueue**: a general queue for shell commands, with groups, per-group parallel limits and groups you can pause; a group
  allowed one parallel task runs its tasks one at a time.
- **GPU Task Spooler** (`justanhduc/task-spooler`): queues CPU and GPU jobs and hands out free GPUs on small servers.
- **worker-q**: a broker for GPU, RAM and CPU work shared by AI coding agents, with declared footprints, priorities and
  time-limited reservations; its notes describe use on Windows.
- **agent-throttle**: a machine-wide semaphore, and a Claude Code hook that blocks test runs started without an explicit
  worker count or above a ceiling.
- **gpu-swap**: one job at a time around a local Ollama server, which can unload its models and restores them afterwards.
- **Slurm**: a full workload manager, with job priorities and reservations.
- **`systemd-run --user --scope -p MemoryMax=...` alone**: if all you need is to start each job in a scope with systemd's
  `MemoryMax` setting; Turnstile starts each job that way when memory groups are on.

Turnstile's approach may suit a workstation where several agent sessions share one GPU and where one readable file is
preferred to a scheduler.

## Tests

```text
python3 -m unittest discover -s tests
```

`tests/test_turnstile.py` (Linux): 154 tests, using a fake `nvidia-smi`, a fake `systemctl` for reserved units, a fake
`systemd-run` for the exec step in a memory group (the `FirstReadExecStep` class), and temporary state. The `--flatpak`
guard is tested against fakes (`FlatpakGuard`) and, where it works, for real with ordinary commands (`FlatpakGuardLive`),
among them that the GPU and a worker slot stay taken while a process of the job outlives Turnstile and the guard;
no test starts a Flatpak program or uses a keyring. The memory-group tests need `systemd-run --user --scope` and are skipped where it
does not work. One
test deliberately triggers the out-of-memory killer on a capped job and runs only when `TURNSTILE_LIVE_OOM_TEST=1` is
set. The desktop may show a notice that a program was closed because memory ran out, as it may for the first check of
the self-test, which always runs there.

`tests/test_platforms.py` (every system): the code's portability (the `Static` class: no Linux-only name outside the
Linux layer, no machine-sized Windows types, the module imported as Windows and as macOS, a layer the system cannot run
refused); the structures' sizes and offsets, from Microsoft's and Apple's headers (the `Layouts` class); the processor
limit on Linux; the Windows layer against a fake `kernel32`; the macOS readers against a fake `libSystem`; the macOS
layer for real (on Linux with `/proc` readers); a test for each issue the November 2026 review found (the `SolRead`
classes); the tests for the faults the reads of 16, 17 and 18 November 2026 found in the code (the `FirstRead`,
`SecondRead`, `ThirdRead`, `FourthRead`, `FifthRead` and `SixthRead` classes, but for three of the first read's: the
tests of its F03 are in `tests/test_turnstile.py`, its F07 (1) strengthened the `SolReadSessionLayer` test of N3, and
its F07 (2), the self-test's processor check, is tested in `ThirdReadSelftest`); a test for the fault the run on
GitHub's Windows runners of 18 November 2026 found in the tests (the `PlatformRunGuards` class, whose reach is given
below); on every system, that a waiting job says why in `status` (`WaitingRecords`), and that `--flatpak` is refused
off the Linux layer (`FlatpakElsewhere`); and, on Windows and macOS themselves, their real readers. On Windows and
macOS run it alone, as the Linux tests
need Linux:

```text
python3 -m unittest -v tests.test_platforms
python3 turnstile.py selftest --report selftest.json
```

`PlatformRunGuards` fails when a class takes another class's test parts without that class's skips, as far as it reads
them. It reads `tests/test_platforms.py` alone: in a class's body, a plain assignment whose value takes, anywhere in it,
an attribute of another class of the file by that class's name (as `setUp = SessionLayer.setUp`), any attribute counting
as a part taken; and on both classes, their `skipIf` and `skipUnless` decorators written as a call of an attribute with
the condition first (as `unittest.skipIf(condition, ...)`), each compared by its name and its condition as Python reads
it. It does not read parts taken inside a method, by inheritance, by an annotated assignment, under an `if` or a `try`,
or through an alias, an instance or `getattr`; skips whose condition is given by keyword, through a name imported from
`unittest`, as `unittest.skip` or by `skipTest`, skips on a class's test methods, and skips a class has from its base;
classes nested in another or defined under an `if` or a `try`, and of two classes of one name all but the last; or
`tests/test_turnstile.py`. Where a class whose parts it takes has a skip it reads, it fails the taker whose skip says
the same in other words or stands where it does not read: as `skipUnless(not WINDOWS)`, with its condition by keyword,
on each test method or in a base class. It also fails if its search no longer finds `FirstReadRecovery`, the class that
failed on Windows, so that a search that finds nothing cannot pass.

## Changes in the version of 22 December 2026

- A waiting job says why it waits in `status`, not only on its own terminal.
- A job that names no memory cap gets 8 GiB, not 24. **If your jobs relied on the old default, set `job_ram_gib` to 24 or
  give `--ram`:** a job that outgrows its cap is stopped. The same change reaches workers whose settings file has no
  `worker_ram_gib`: they had 24 and now get 8, so **set `worker_ram_gib` to 24 there** if they need it.
- `status` prints more: the memory cap and the reason after each queued GPU job, and a new part, "Waiting without GPU".
  A program that reads its output by line number may need a change.
- The check of the memory groups before a job waits no longer runs a program called `true` from the `PATH`, but Python
  itself.
- `--flatpak` keeps a Flatpak program in its job's memory group (Linux).
- The README has a section for the first run, with settings for a smaller machine.
- One class of the platform tests carries the skip it lacked on Windows (see "Windows and macOS"), and two of the Linux
  tests no longer kill Turnstile before the job they watch has begun, which made one fail once on a busy machine.

A GPU job's reason has a record of its own and is not written into its queue ticket, because on Windows replacing a file
can make another job's read of it fail for a moment, and the order of the queue rests on the tickets.

## Review status

**The parts new in this version have had one independent read, of their text; what was changed after it has had none.**
On 22 December 2026 an OpenAI GPT-6.3-Astra model read the change from the version before, with the maker's own account
of the tests. It ran nothing, and it did not have the rest of the program, the tests' logs, a keyring, Windows or macOS.
It found no way for two jobs to hold the GPU at once, and fifteen things to change, eleven of them before release. The
weightiest: a check ran whatever program called `true` stood first on the `PATH`, before the job's turn and outside its
caps; a fault in a waiting record could end the wait, or through a linked folder cost a job its ticket; and when the
guard's bus ended early, 2 took the place of the job's own status. All fifteen have led to a change here. One is
met in part: after a stop signal a job with `--flatpak` still loses its own status (see "Flatpak programs").

What follows is the account of the versions before this one.

An OpenAI GPT-6 model reviewed this code independently in October 2026, and a GPT-6.1 model re-checked it three times.
The review and the first two re-checks found defects; the third found the remaining defects fixed and no new ones.
The reviewer's sandbox could not run systemd user scopes, and processes started by other services were not tested.
This README's wording was revised after the third re-check and has not been re-checked. The processor limit and the
Windows and macOS layers were added in November 2026. An OpenAI GPT-6.1 model, GPT-6.1 Sol, read them
independently on 12 and 13 November 2026 and found 13 issues (the `SolRead` test classes carry its name); the
version after that read addressed each with a test of its own.

A Google Gemini 4 Hydrogen model read that version independently on 16 November 2026, and on the same day read the
first changes then made to its wording. The next version changed the code for the faults those two reads found, and
the same model read that version independently on 17 November 2026. The version after it changed the code for the
faults the third read found, with tests (the `ThirdRead` test classes), and the same model read it independently on 18
November 2026. The version after that changed the code again, for the faults the fourth read found and two parts of
one the third read found, with tests (the `FourthRead` test classes and `ThirdReadSearch`), and the same model read it
independently on the same day. The version after that changed the code for the two faults the fifth read found and
two more of their kind, with tests (the `FifthRead` test classes), and its wording where that read found it said too
little, and the same model read it independently on the same day. That sixth read found no fault of its own; in a note
it found a gap of behaviour, a damaged name that is empty or false, and it found the wording short in places. The
version after that changed the code for that gap and one more of its kind, a name that is not text, with tests (the
`SixthRead` test classes), and its wording there, and the same model read it independently on the same day. That seventh
read found the code changes as described, and the wording short in two places: a note in `OPEN_FINDINGS.md` that counted
three passing tests without naming them, and the sentence here that said each finding of the six reads was in
`OPEN_FINDINGS.md`, which holds only those still open. The version after that read changed only wording: those two
places, the other notes that did not name their passing tests, and the account of the reads here and in
`OPEN_FINDINGS.md`. The version after it keeps `turnstile.py` as the seventh read saw it and adds the skip and the test
described above, after the run on GitHub's runners of 18 November 2026, the tests' first there since 13 November. The
same model read that change independently on the same day. That eighth read found the skip and the test as described; it
found the test reading fewer ways of taking another class's parts, and of writing or placing a skip, than these words
then said, among them parts taken inside a method, as some of the tests already take them, and failing some classes
whose skips are right or when `FirstReadRecovery` takes its parts another way, the run of 18 November called the tests'
first, and the table's row on testing giving that run's date without saying whose run it was; and, in code older than
the change, a message that names the system and not the layer asked for when `TURNSTILE_LAYER` names a layer the system
cannot run. After that read, the same version changes those words, here, in `OPEN_FINDINGS.md` and in the test file's
docstrings, and no line of code. On 19 November 2026 the same model read those words, the test's code and the answers
given to that read's F02 and F03, in a reply of its own, and agreed with those answers in part. It found two things
more: that this account of the eighth read said less than that read had found; and that a check kept outside this
repository, on which the note on F02 in `OPEN_FINDINGS.md` rests, counts skips of another form by their spelling, not as
the test reads them, though a later check finds the note's account of the two test files true. After that reply, the
words here, in `OPEN_FINDINGS.md` and in the test's docstring say more of what the test reads and fails, and of what the
eighth read found; no line of code changes, and the test's wider reading waits for a change of code. On 20 November 2026
an OpenAI GPT-6.2 model, GPT-6.2 Astra, read these words and the test's code independently, and then, with both sides'
words, the four points of that reply that the answers to it held only in part: it found those four as the reply states
them, the note on F03 in `OPEN_FINDINGS.md` true, and the other words it read true in part. The version after that read
changes its words where it found them short; those words have had no independent read. `OPEN_FINDINGS.md` holds each
finding of the eight reads it lists that is still open, in its reader's words with the kind and the rating its reader
gave it, and the gap the fifth read found among the limits of its read, which it did not rate; with each, what the
version of November changed for it. The reply of 19 November and the read of 20 November are not among those eight. A
finding leaves
it once a read of this code finds its change as described, as the sixth read's gap did on the seventh read; each one
still there stays open until such a read has checked it.

## AI assistance

Written with AI assistance (Anthropic Claude Opus 5.5 and Claude Opus 5.6 in Claude Code) under the author's direction.

## Licence

Code under the MIT licence, documentation under CC BY 4.0; see `LICENSE.md`.
