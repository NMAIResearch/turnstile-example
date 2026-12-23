# Open findings

What eight independent reads of earlier versions found in them that is still open: each finding in its reader's words,
with the kind and the rating that reader gave it, and the gap the fifth read found among the limits of its read, which
it did not rate. The note after each says what the later versions change for it and which tests show it. Most of those
tests fail on the version their read saw; each one that passed there says so in its docstring or in its class's, and the
note to its finding names it (the `FourthReadCoverage` and `FifthReadCoverage` tests, for lines that no mutant changed,
belong to no finding).

"This version" in the notes below is the last version of November 2026, for which they were written. The versions of 22
and 23 December 2026 change `turnstile.py` (the README lists how) and close no finding here; the tests the notes name
still pass with them. Since 23 December the README's account of earlier reads and runs is in `REVIEW_HISTORY.md`: look
there where these notes say "the README" of a read, a run or the reach of `PlatformRunGuards`. What the maker found is
at the end.

The seventh read checked the code of the version two before the last of November. The version after that read
changed only wording. The last version of November keeps `turnstile.py` as that read saw it and adds a skip and a test to
`tests/test_platforms.py`, after the run on GitHub's runners of 18 November 2026, the tests' first there since 13
November (the README describes both). The eighth read checked that change. On 19 November 2026 the same model read the
words then written on that read's findings, the test's code and the answers given to its F02 and F03, in a reply of its
own, and agreed with those answers in part; the README gives the two things more it found. After that reply, the notes
to F02 and F03 below, the README and the test's docstring say more; no line of code changes. On 20 November 2026 an
OpenAI model read those words and the test's code; the README gives what it found, and the words changed after it have
had no independent read. A finding leaves this list once a read of this code finds its change as described, as the sixth
read's gap did on the seventh read. Every finding still here stays open until such a read has checked it.

- **The first read:** a Google Gemini 4 Hydrogen model, 16 November 2026, of the code of the version that added the
  Windows and macOS layers, before the changes to its wording and code since.
- **The second read:** the same model, in a run of its own, on the same day, of the first changes to the wording.
- **The third read:** the same model, in a run of its own, 17 November 2026, of the next version, which changed the
  code for the findings of the first two reads.
- **The fourth read:** the same model, in a run of its own, 18 November 2026, of the version after that, which changed
  the code for the third read's findings.
- **The fifth read:** the same model, in a run of its own, on the same day, of the version after that, which changed
  the code for the fourth read's findings.
- **The sixth read:** the same model, in a run of its own, on the same day, of the version after that, which changed
  the code for the fifth read's findings.
- **The seventh read:** the same model, in a run of its own, on the same day, of the version after that, which
  changed the code for the gap the sixth read found.
- **The eighth read:** the same model, in a run of its own, on the same day, of the change that added a skip and a test
  to `tests/test_platforms.py` after the run on GitHub's runners, and of its words on them.

Line numbers are those of the files as each read saw them; they have since moved. Words in square brackets replace the
names of files, folders, copies and records that only the review used.

## The first read

### F02: broken, rated high

> On the session layer, recover_stopped and job_alive validate pid and child_pid via start times (running()) but check
> record['session'] with no start-time identity check. Once a crashed job's session ends while its stale holder.json,
> slots/*.json, or capped/*.json record remains on disk, if the OS reuses that SID for a new unrelated session, I
> infer recover_stopped will send SIGCONT to unrelated processes that are not the job's and job_alive will keep the
> grant indefinitely. Conversely, because 'session' is added only at line 1405 and persisted by on_start() after
> start_step(), if Turnstile is killed between Popen and on_start() (or on_start() fails with OSError, or the record
> is unreadable), the record lacks 'session' so recover_stopped misses the job and leaves paused processes stopped
> indefinitely.

Note: This version counts a session id as the job's only while no live process holds that id with another start than the
job's own process (`job_session`), in `job_alive`, `recover_stopped`, the launcher's wait and its stop; and the internal
step writes its own record of the session (`jobs/NAME.step.json`) before the job starts, which `recover_stopped_jobs`
reads, so a job whose record lacks its session is still found. One case is left, and the README's Limits name it: a new
session whose own first process has ended too is not told from the job's. Tests: `FirstReadSessionIdentity`, of which
`test_F02_the_job_s_own_session_still_counts_after_its_step_has_gone` passed on the version the read saw: it guards what
that version already did.

### F03: broken, rated high

> [the two copies of the Linux fix] patch only main() with shutil.which(a.command[0]) is None and do not catch
> (OSError, ValueError) around subprocess.Popen in run_child(), yet both update __doc__ (and [its public copy] updates
> README.md) to state exit 2 for commands that cannot be found or run/started. When a command passes shutil.which yet
> fails to execute (for instance a broken shebang, ENOEXEC, or deleted during queue wait) with memory_groups=False,
> [the two copies of the Linux fix] still crash with an unhandled traceback and exit 1. Moreover, in [the version with
> the Windows and macOS layers] on Linux with default memory_groups=True, grouped() wraps the command in systemd-run,
> so Popen(['systemd-run', ...]) succeeds and a post-which exec failure exits with systemd-run's status (1),
> contradicting the exit 2 promise in turnstile.py line 67 and README.md lines 145-146.

Note: The first wording change made the wording say what each path returned. This version changes the code: with memory
groups on, the job starts through an exec step inside its scope, which reports a failed exec, so such a command is
refused with 2 there too, and the wording says 2 on every path. Tests: `FirstReadExecStep` and
`test_F03_a_command_found_that_cannot_be_started_is_refused_with_2` (with memory groups on in `MemoryGroups`), in
`tests/test_turnstile.py`. Three of the five `FirstReadExecStep` tests,
`test_F03_the_job_s_own_status_and_output_come_through`, `test_F03_the_job_holds_no_descriptor_of_turnstile_s_own` and
`test_F03_the_job_gets_the_signals_and_locale_it_would_get_without_the_exec_step`, and the second test with memory
groups off, passed on the version the read saw: they guard what it already did.

### F04: broken, rated high

> In run_supervised, if an exception occurs after start_step() and before record.update() completes (for instance
> during pending signal forwarding or proc_start(child.pid)), finally runs wait_for_job(record, held) where
> record['job'] (line 1327) and record['session'] (line 1337) raise KeyError, aborting wait_for_job and releasing the
> grant early if any child of _job lives. Separately, in session_step line 1525, if machine_threads() returns None
> inside _job when spec['cpu'] is True and cores is unset, cores evaluates to 0.0 (falsy) and duty becomes None,
> running the job without its CPU cap instead of refusing.

Note: This version records the job's session or job object before anything that can raise, and the macOS step refuses
with 2 a job whose thread count it cannot read. Tests: `FirstReadSupervisorStart`, of which
`test_F04_the_step_s_limit_is_half_the_threads_or_the_spec_s_share` passed on the version the read saw, as a guard.

### F05: broken, rated high

> Duty.ahead and MacReader.usage violate option A's accounting guarantees in three cases: (1) if child C (inserted in
> self.seen before grandchild G) and G both exit in the same sample interval and P waits for C after C waited for G, C
> is popped before G (left=0.0), G writes t_G into self.counted[C], and line 1490-1491 deletes self.counted[C] before
> P reads it, double-charging G; (2) if MacReader.usage gets None from bsdinfo(pid) while proc_pid_rusage succeeds,
> parent is None so Duty.ahead never credits the parent, double-charging that child when waited for; (3) whenever a
> child exits and its parent has not waited for it yet (or ignores SIGCHLD on Linux so cutime does not increase, or
> exits unwaited and transfers left to a grandparent), self.counted[parent] subtracts the child's prior CPU time from
> the parent's own CPU delta, allowing the parent to run its own CPU uncharged up to that credit.

Note: This version's readers give a process's own time and its waited-for children's apart; a process that has gone
passes its credit to its parent, children first; a process whose parent cannot be read keeps the parent it had; and a
credit offsets only the growth of the parent's children's time, never its own. Tests: `FirstReadDuty`, and the readings
in `MacReaders` and `SolReadProcReader`.

### F07: broken, rated medium

> Four test coverage gaps allow regressions to pass: (1)
> SolReadSessionLayer.test_N3_a_job_that_starts_many_short_children_is_held_near_its_limit checks used <= 0.2 *
> elapsed * 1.35 + 0.2 with no lower bound on elapsed and +0.2 s slack (twice BURST_SECONDS * 0.2), so an uncapped run
> with moderate process-spawn wall overhead (e.g. ~0.3 s CPU over >=0.37 s elapsed) can pass; (2) cmd_selftest's CPU
> check uses wall-clock time.time() + 4 and checks only an upper bound on CPU seconds with no lower bound, so a job
> stalled near zero CPU for 4 s still passes; (3) [the Linux fix's] SolReadIssues checks N13 wording only in
> turnstile.__doc__, leaving [the Linux fix's] README.md edit untested; (4) SolReadSessionLayer.test_N2 and [the
> maker's mutation check] test recover_stopped_jobs() only in cmd_worker, leaving cmd_run and wait_for_ram (cmd_cap)
> untested.

Note: Part (3) concerns the Linux-only Turnstile, where a test of its README answers it. This version answers the rest:
(1) the N3 test needs at least 1 s of work, counts the job's own processor time with its children's, and checks the
elapsed time against the limit, its allowance taken from `BURST_SECONDS` and `TICK`, so a limit half as high again fails
it; (2) the self-test's processor check needs at least half the allowed time, tested since the third read in
`ThirdReadSelftest`; (4) `FirstReadRecovery` tests run and cap: its two tests,
`test_F07_a_gpu_job_continues_a_job_left_stopped` and `test_F07_cap_continues_a_job_left_stopped`, close a gap in the
tests, and passed on the version the read saw.

### F08: wrong, rated low

> Minor doc and logging inaccuracies: (1) turnstile.py module docstring lines 45-46 mention only commands waiting for
> a slot or the GPU continuing stopped processes, omitting 'cap' (wait_for_ram at line 704), unlike README.md line
> 95-96 and recover_stopped's docstring; (2) wait_for_job on the session layer (lines 1338-1339) calls waiting(True)
> even when session_alive returns True because reader().members() raised OSError, logging 'waiting_for_processes'
> instead of reporting an unreadable session count as the Windows branch does; (3) README.md line 124 still states
> Python 3.15.0 while [the review's packet] records /usr/bin/python3 as 3.15.2.

Note: Parts (1) and (3) were answered in the wording. This version answers part (2): the launcher's wait on macOS
reports a session it cannot read, as on Windows. Test: `FirstReadLow`.

### F09: broken, rated low

> Minor edge-case robustness issues: (1) MacReader.members (line 1787) and ProcReader.members (line 1703) suppress
> per-PID OSError rather than propagating an unreadable-membership error to session_step; (2) step_result returns
> immediately on 'refused' without checking 'peak_bytes', so a forged/malformed result with 'refused' and non-numeric
> 'peak_bytes' raises TypeError at run_supervised line 1449, and step_result accepts empty string 'refused'; (3)
> step_problem accepts cores=Infinity and rejects ram_bytes=0 written by run_supervised when 0 < --ram < 1/GIB; (4)
> shutil.which in main() can refuse Windows executables outside PATH/PATHEXT that CreateProcessW would locate, and
> cmd_selftest on Windows falls back to os.cpu_count(), so PYTHON_CPU_COUNT=1000 would inflate selftest's worker count
> there.

Note: This version answers each part: (1) the readers no longer skip a process they cannot read: such a process makes
the session's membership unreadable when it may be the session's (since the third read's F01, below; one that has gone
is still left out); (2) a result counts only when its peak, if any, is a whole number, and a refusal only when it has
text; (3) the step refuses a processor share that is not finite, and on Windows and macOS a `--ram` below one byte is
written as a cap of 1 byte (on Linux, since the third read's F07, one below 1 MiB as 1 MiB); (4) on Windows the thread
count is Windows' own
(`GetActiveProcessorCount`), and a command is refused before its wait only when Windows' own search for a program cannot
find it either. Tests: `FirstReadLow`.

## The second read

### F10: broken, rated low

> [the Linux fix's] new test_N11_and_N13_the_readme_says_what_linux_returns checks only three unanchored assertIn
> substrings in README.md, so it would still pass if the surrounding sentence negated them or contradictory claims
> remained elsewhere; [the maker's check] also reverted both F03 substrings together so only the first F03 assertIn
> failing was verified. Moreover, neither copy of [the Linux fix] tests the new F03 wording in turnstile.__doc__, and
> [this version's] tests/test_platforms.py checks none of [the first wording change's] new README or docstring
> wording.

Note: The test it names is the Linux-only Turnstile's, which this version does not carry. Its second sentence is about
the maker's own check of that test, which has since undone each phrase alone, and the test failed each time. For this
version, `tests/test_platforms.py` now checks the exit status in the README and in the docstring, each as a whole
passage said once, and the commands that continue a stopped job as whole sentences (`SecondReadWording`); since the
third read's F06, each passage once, with the words such a sentence uses counted outside it. The continuation test,
`test_F10_the_commands_that_continue_a_stopped_job_are_named_whole`, passed in its first form on the version the read
saw.

### F12: broken, rated low

> Pre-existing state-handling gaps unraised in the first read across [this version and both copies of the Linux fix]:
> (1) cmd_run's blocked() treats any existing hold.json as an active hold, whereas cmd_status calls read_json(STATE /
> 'hold.json') and reports the hold 'off' if hold.json is unreadable/malformed JSON (or raises KeyError if 'since' is
> missing); (2) tickets() accesses t['pid'] directly without verifying isinstance(t, dict) and an int pid, and
> cmd_status silently skips unreadable capped/*.json rather than flagging them as record_state does for holder.json
> and slots/*.json.

Note: This version's `status` reads any hold record as a hold, as `run` does, and says when it cannot read the record or
its start; the queue takes only a ticket that is a JSON object with a whole-number pid, a known class, its time and its
id; and `status` flags a capped job's record it cannot read. Tests: `SecondReadState`.

## The third read

Its own findings, numbered from F01 again. Line numbers are those of the files as it saw them.

### F01: broken, rated high

> MacReader.members (lines 1955-1963) scans every PID returned by proc_listallpids and suppresses only
> ProcessLookupError around os.getsid(pid), while ProcReader.members (lines 1866-1878) scans /proc/[0-9]*/stat and
> suppresses only (FileNotFoundError, ProcessLookupError). I infer on macOS (or Linux with restricted /proc such as
> hidepid) that a PermissionError on any unrelated root or other-user PID causes every reader().members() call to
> raise OSError regardless of session. That breaks four callers: layer_problem (line 1249) refuses all run/cap/worker
> commands, session_step (lines 1702-1729) marks membership unreadable and kills jobs with 137 after 0.3 s,
> wait_for_job (lines 1447-1452) keeps grants forever, and session_alive (lines 179-183) always returns True. Because
> [the version read] never ran on macOS and FirstReadLow explicitly injected PermissionError on one PID to assert
> OSError, this regression goes untested.

Note: This version's readers make the membership unreadable only for a process whose session cannot be read and that may
be the session's: one the caller already knows in it (the members of its last reading, or the session's own id), or a
child of such a process or of one just found (`settled`); any other is left out. On Linux the `/proc` reader asks
`getsid`, which needs no permission, for a process `/proc` hides. Left out too, though it may be the job's: a child
whose parent cannot be read either (on Linux, one whose session `getsid` cannot give, since `/proc` then hides its
parent as well), and one whose parent has ended, so that the system gave it to another; the README says so, since the
fourth read found it said too little here. Whether macOS's `getsid` refuses another user's process at all has not been
tried on macOS. Tests: `ThirdReadMembership`; five of them passed on the version the read saw, as guards of what it
already did: `test_F01_a_child_of_a_member_that_cannot_be_read_makes_it_unreadable`,
`test_F01_turnstile_s_own_process_that_cannot_be_read_still_refuses`,
`test_F01_a_session_whose_leader_cannot_be_read_still_holds_its_grant`,
`test_F01_the_launcher_keeps_the_grant_of_a_member_it_can_no_longer_read` and
`test_F01_the_launcher_keeps_the_grant_while_the_session_s_leader_cannot_be_read`.

### F02: wrong, rated high

> OPEN_FINDINGS.md lines 5-6 and tests/test_platforms.py lines 21-23 falsely state that each named
> FirstRead/SecondRead test fails on the version the reads saw apart from declared controls. Direct inspection of [the
> maker's] own runs and [the version before it] shows multiple undeclared tests pass on unmutated [the version before
> it]: FirstReadSessionIdentity.test_F02_the_job_s_own_session_still_counts_after_its_step_has_gone ([a maker's
> record] line 8), FirstReadSupervisorStart.test_F04_the_step_s_limit_is_half_the_threads_or_the_spec_s_share ([a
> maker's record] line 8), 3 of 5 FirstReadExecStep tests in [a maker's record] (and
> test_F03_the_job_gets_the_signals_and_locale... without EXEC_STEP, I infer), both FirstReadRecovery tests ([the
> version before it] already calls recover_stopped_jobs() at lines 706 and 777), and
> SecondReadWording.test_F10_the_commands_that_continue_a_stopped_job_are_named_whole ([a maker's record] line 22).
> None of these declares itself a control.

Note: This version's notes above, and the docstring of `tests/test_platforms.py`, no longer say that every test fails on
the version its read saw. Each test that passed there says so in its docstring, or for both `FirstReadRecovery` tests in
their class's: `test_F02_the_job_s_own_session_still_counts_after_its_step_has_gone`,
`test_F04_the_step_s_limit_is_half_the_threads_or_the_spec_s_share`, both `FirstReadRecovery` tests and three of the
five `FirstReadExecStep` tests, named in the notes to the first read's F07 and F03 (the third of these, which the read
inferred, passed there in a run since), `test_F03_a_command_found_that_cannot_be_started_is_refused_with_2` with memory
groups off, and the first form of `test_F10_the_commands_that_continue_a_stopped_job_are_named_whole`. Each `ThirdRead`
test says whether it fails on the version the third read saw, but for the `ThirdReadSearch` tests, added after the
fourth read, which speak of the version the fourth read saw.

### F03: wrong, rated high

> README.md lines 241-244 inaccurately describe tests/test_platforms.py as holding the FirstRead tests for every fault
> the first read found in the code, omitting SecondReadState and SecondReadWording in test_platforms.py while
> FirstReadExecStep (F03) actually lives in tests/test_turnstile.py (lines 906-981). Further, README.md lines 263-264
> falsely state that this version adds tests in FirstRead and SecondRead test classes for each fault the two reads
> found: F07(2) (the cmd_selftest processor lower bound) has no test in any FirstRead or SecondRead class (nor any
> unit test or mutant), and F07(1) lives in SolReadSessionLayer.test_N3 rather than FirstRead.

Note: The README now says where each class is: the first read's F03 tests in `tests/test_turnstile.py`
(`FirstReadExecStep`), its F07 (1) in the strengthened `SolReadSessionLayer` test of N3, its F07 (2) in
`ThirdReadSelftest` (before this version the bound had no unit test), and the `SecondRead` and `ThirdRead` classes in
`tests/test_platforms.py`.

### F04: broken, rated high

> Residual record and ticket validation defects: (1) record_state() (line 467) checks isinstance(record.get('pid'),
> int) without rejecting bool (True/False) or pid <= 0, so a damaged/forged record with pid=True calls alive(True) on
> PID 1 (init/systemd) or pid=0 calls os.kill(0, 0), holding grants spuriously; (2) tickets() (lines 435-437) accepts
> pid <= 0 (0 or -1, where alive(0/-1) returns True on POSIX, I infer, keeping stale tickets forever) and does not
> check 'owner', 'mem_mib', or 'max_minutes', so a minimal ticket {pid, class, enqueued_at, id} passes tickets() and
> crashes cmd_status (lines 1092-1093) with KeyError.

Note: This version's records and tickets name a pid only as a whole number above 0, not a bool (`is_pid`); a ticket also
needs the fields `status` prints, as `run` writes them; and `status` prints a record's missing field as unknown, so a
damaged record no longer makes it fail. Tests: `ThirdReadRecords`.

### F05: broken, rated high

> Additional session-identity and step-record gaps: (1) because running() (line 171) returns True if proc_start(pid)
> is None or start is None, whenever proc_start(child.pid) failed at record time (line 1523), was omitted (as in
> synthetic records or a failure right before line 1523), or fails later, job_session() (line 206) fails to
> distinguish a reused session id and keeps unrelated grants and sends SIGCONT; line 206 also skips the check if
> child_pid != session; (2) recover_stopped_jobs() never removes unreadable *.step.json files (state != 'ok' at line
> 1343), leaving them indefinitely; (3) take_slot, cmd_run's blocked(), and cmd_status ignore jobs/*.step.json if the
> launcher died before on_start() saved the session; (4) run_supervised unlinks result.json (line 1494) before
> start_step, not step_record.json, risking stale read if record['unit'] reuses a name and start fails before step
> overwrites it.

Note: This version changes parts (1) and (2). (1) A live process holding the session's id while the start of the job's
process, or its own, cannot be read is not told from a new session: the grant stays taken while that session lives, but
once Turnstile has waited for the step no signal goes to it (`job_session` with `sure`). The README's Limits say so. The
start is compared only when the record names the process with the session's id as the job's own (`child_pid`); a record
that names another, which Turnstile never writes, is taken as the job's without that check. (2) `status` lists a step
record it cannot read; the recovery leaves such a record in place, so it stays until someone removes it. Parts (3) and
(4) are unchanged. Tests: `ThirdReadSession`, `ThirdReadRecords`; of these,
`test_F05_a_stop_before_the_step_was_waited_for_reaches_its_session` and
`test_F05_recovery_continues_no_session_it_cannot_tell` passed on the version the read saw, as guards of what it already
did.

### F06: broken, rated medium

> SecondReadWording.test_F10_the_commands_that_continue_a_stopped_job_are_named_whole (test_platforms.py lines
> 2095-2101) uses unanchored self.assertIn() without passage() or any occurrence count (unlike OPEN_FINDINGS.md line
> 141 and the class docstring), and asserts absence of only one superseded phrase; I infer adding a negation (e.g.
> 'does not hold') or duplicate contradictory wording elsewhere in README.md or turnstile.__doc__ still passes it.
> Similarly, test_F10_the_exit_status... checks count('Exit status:') == 1 (line 2084), which misses contradictory
> exit-status claims stated elsewhere without using the literal 'Exit status:' prefix.

Note: The wording tests now check each continuation sentence whole and once, and count, outside each passage they check,
the words a sentence about the same thing would use (`continue`; `ends with` and `exit`), so a new sentence with them
fails until it is read and the count is set again. No wording test catches every contradiction. Tests:
`SecondReadWording`, and `ThirdReadWording`, which adds contradicting sentences and needs the wording tests to fail.

### F07: broken, rated medium

> EXEC_STEP and memory-cap side effects omitted from documentation: (1) wrapping every Linux memory-group job in
> sys.executable -I -S charges Python interpreter startup RSS (~10+ MiB, I infer) into the scope's memory.peak and
> MemoryMax before execvp, which can exhaust tiny caps before the payload starts; (2) executable scripts without '#!'
> are now refused with exit 2 ([Errno 8] Exec format error) rather than executed under sh as on [the version before
> it] ([a maker's record]), which README.md does not state; (3) OPEN_FINDINGS.md line 123 states a --ram below one
> byte is written as 1 byte without limiting that to Windows and macOS (run_supervised line 1498), whereas Linux
> grouped() (line 379) passes MemoryMax={int(ram * 1024)}M (0M below 1/1024 GiB, I infer).

Note: (1) The README says that the exec step's own memory (about 4 MB) counts towards the cap and the peak until it
gives way to the job. (2) It says that a file with no `#!` line is refused with 2 with memory groups on, as with them
off. (3) On Linux a `--ram` below 1 MiB is written as `MemoryMax=1M`, and the note to the first read's F09 says which
floor holds where. Test: `ThirdReadMemoryFloor`, for (3).

### F08: broken, rated medium

> windows_finds (turnstile.py lines 1836-1848) diverges from Windows CreateProcessW search semantics and lacks error
> guards: (1) Path(name).suffix treats a trailing dot such as 'tool.' as empty suffix and wrongly appends '.exe'; (2)
> Path.is_file() is unguarded against OSError or ValueError (for example null bytes or overly long paths) before
> main's refusal check; (3) explicit relative/directory paths bypass Windows system directories and test
> Path(file).is_file() directly against the current directory, while bare commands ignore non-.exe extensions (like
> .bat/.com) outside PATH; (4) FirstReadLow.test_F09_windows_refuses_only_a_command_windows_cannot_find_either tests
> only SystemRoot/System32, leaving 5 of the 6 places and the Path(name).name != name branch untested.

Note: Parts (1) and (2) are changed in this version, after the fourth read: a name that ends with a period is looked for
as it is on every Python (before 3.14, Python gives such a name no suffix, so `.exe` was added), and a place that cannot
be read is passed over instead of stopping Turnstile with a traceback. Both showed under Python 3.12, under which the
tests now run too. What Windows itself does with such a name, or with a place it cannot read, has not been tried on
Windows. Parts (3) and (4) are unchanged. Tests: `ThirdReadSearch`; two of them,
`test_F08_a_name_that_ends_with_a_period_gets_no_exe` and
`test_F08_a_folder_that_cannot_be_searched_and_a_name_too_long_are_passed_over`, passed on the version the fourth read
saw under Python 3.14 and later.

### F09: misleading, rated medium

> Stale or overstated prose in OPEN_FINDINGS.md and README.md: (1) OPEN_FINDINGS.md line 9 still describes [the
> version the first read saw] as 'this version's code before its wording changes' (carried over from [the version
> before it]), even though [the version read] also changed turnstile.py code and omits the Linux-only fixes in the
> read's actual target; (2) README.md lines 67-68 state the review's Windows fixes are tested against fake kernel32
> and step-start fixes against fake step on macOS only, yet F04's Windows run_supervised fix and F09(3)/(4) Windows
> tests in FirstReadLow/FirstReadSupervisorStart do not use FakeKernel32 (and test_F04_the_job_object... also runs for
> Windows in FirstReadSupervisorStart); (3) README.md line 70 adds 'and the thread count' to 'The native Windows tests
> cover...' although [the version read] has never run on Windows; (4) README.md lines 199-200 say continuing an
> unrelated session on macOS 'changes nothing for a process that is not stopped', omitting that any intentionally
> user-stopped process (SIGSTOP) in that reused session would be resumed by SIGCONT.

Note: (1) The first read's line at the top now says which version it read. (2) and (3) The README says which tests use
the fake `kernel32`, and that the native test of the thread count, added after the runs of 13 November, passed on
GitHub's Windows runners on 18 November. (4) The README's Limits say that such a session's processes are continued, also
one its owner had stopped on purpose.

### F10: broken, rated medium

> Test and check reliability gaps: (1) cmd_selftest's new lower bound least = allowed / 2 (line 2260) has zero unit
> tests and zero mutants in [either of the maker's mutant lists], and uses wall-clock time.time() + 4 (line 2251), so
> heavy CPU load from outside processes can cause a healthy Turnstile to fall under least CPU seconds and fail
> selftest (I infer); (2) FirstReadSupervisorStart.test_F04_the_step_refuses_a_job_whose_thread_count_cannot_be_read
> asserts only s.signals == [] with comment '# nothing of the job ran' without asserting subprocess.Popen was
> uncalled; (3) FirstReadExecStep runs only 'cap' (not 'run' or 'worker') and always prepends fake
> systemd-run/systemctl to PATH even under [the maker's host check], leaving 'run'/'worker' through EXEC_STEP untested
> directly on host systemd (covered only by MemoryGroups.test_F03...).

Note: (1) The self-test's processor check is a function of its own (`share_check`), with tests; short of its lower bound
it gives the load average before the check and says when the machine was busy, and it still fails. (2) and (3) are
unchanged. Tests: `ThirdReadSelftest`.

### F11: broken, rated low

> Minor code and test hygiene defects: (1) EXEC_STEP line 640 lists non-existent signal name 'SIGXFZ' alongside
> 'SIGXFSZ'; (2) step_result line 1474 repeats the exact peak_bytes validation already enforced at line 1466; (3)
> wait_for_job on Windows closes held['job'] (line 1441) before run_supervised sets finished.set() (line 1550) without
> setting held['job'] = None, so an in-flight signal arriving between lines 1441 and 1550 in stop_job passes a closed
> handle to TerminateJobObject; (4) run_supervised (line 1515) and run_child (line 709) overwrite
> SIGTERM/SIGINT/SIGBREAK handlers without restoring prior handlers in finally; (5)
> test_F02_the_job_s_own_session_still_counts_after_its_step_has_gone registers SIGKILL cleanup after already reading
> stdout and does not wait() or close stdin on leader in cleanup if an assertion fails early.

Note: (1) A comment says that the signal names are the list CPython's own `subprocess.py` restores. (2) `step_result`
checks a peak once. (3) On Windows, once the job object counts no process, the wait marks the job ended before it closes
its handle, and a stop after that sends nothing. The fourth read found that a kill already under way could still use the
handle as the wait closed it; since then one lock keeps a stop and the end of the wait apart, so a stop under way
finishes first. (4) and (5) are unchanged. Tests: `ThirdReadWindows`, `FourthReadWindows`, `ThirdReadHygiene`; of these,
`test_n08_a_stop_from_the_waiting_thread_does_not_wait_for_itself` passed on the version the fourth read saw, as a guard
of the lock's re-entry.

## The fourth read

Its own findings, numbered from F01 again. Line numbers are those of the files as it saw them. Where it found this
version's account of an earlier finding too broad, the note to that finding above says so.

### F01: private, rated high

> The docstring of ThirdReadWording in tests/test_platforms.py (line 2528), a file belonging to [the version read]
> intended for public release, retains an internal review path and unreleased workflow reference: "([a record of the
> review], part 3)" alongside "[the maker's own check]". Under [the review's rules], private working/review paths must
> not go public.

Note: The docstring no longer names a record of the review. A scan of the tree for the paths, files, tools and names
that only the review used now runs before a version is frozen, beside the earlier scans.

### F02: broken, rated medium

> On the session layer, signal_session (turnstile.py lines 1333-1340) catches OSError from reader().members(session,
> {session}) and returns without signalling readable session members or falling back to child_pid/session, and
> wait_for_job (lines 1482-1483) calls signal_session(session, signal.SIGCONT) only once before entering its polling
> loop. When a job itself contains an unreadable process in near (such as a setuid child noted in README.md line 117,
> or an unreadable session leader), polite stops/kills via stop_job are silently dropped, and if the internal step was
> killed while readable processes were SIGSTOPped, wait_for_job never retries SIGCONT even after the unreadable child
> exits (keeping readable processes stopped and the grant held, I infer). Additionally, recover_stopped (lines
> 1358-1363) adds session to _continued even if signal_session returned early on OSError, suppressing subsequent
> terminal/log notices (I infer).

Note: When the session's membership cannot be read whole, a stop or a continue now reaches every process that can be
read as the session's (`signal_session`, which returns how many processes a signal reached); one that cannot be read is
still not signalled. The wait continues, at each reading, each member it has not continued yet, not once before its
first reading, and the members of a reading it could not read whole stay near at the next (`settled`), so one of them
that hides later still keeps the grant. The recovery says it continued a session only once a signal reached one of its
processes, and tries again at every look until then. Tests: `FourthReadSignals`.

### F03: broken, rated medium

> Residual damaged-record and ticket handling gaps after [the third read's] F04: (1) is_pid (turnstile.py line 434)
> enforces no upper bound, so a damaged record or ticket with an oversized integer pid (such as 10**20) passes
> record_state/tickets and raises unhandled OverflowError in alive() -> os.kill (line 142, I infer), crashing
> cmd_status, job_alive, tickets() and recover_stopped_jobs; (2) cmd_status (line 1129) puts holder.get("child_pid")
> into a set when gpu_memory()['free'] is non-None, raising unhandled TypeError on an unhashable damaged child_pid (I
> infer); (3) cgroup_of (lines 418-419) catches only (OSError, IndexError), so a damaged string child_pid containing a
> NUL byte raises unhandled ValueError inside ram_note (I infer); (4) is_number (line 438) accepts negative values and
> non-finite floats (NaN/Infinity parsed by json.loads) for queue mem_mib, max_minutes and record ram_gib.

Note: (1) A pid counts only up to the largest the system's type for one holds (2**31 - 1; on Windows, a DWORD, 2**32 -
1). (2) and (3) A `child_pid` counts only when it is such a pid: in the liveness checks, in `status`'s list of GPU users
outside Turnstile, and before a memory group is read, which also gives none for a file that is not UTF-8. (4) A count or
a cap counts only when it is a finite number at or above 0. Two more of the kind are changed too: a scope whose name
cannot be passed to `systemctl` counts as unknown, and a Windows job name that is not text as a count that cannot be
read; both keep the grant. The fifth read found one more of the kind, a job name with a NUL in it (its F01, below).
Tests: `FourthReadRecords`.

### F04: broken, rated low

> ProcReader.members (turnstile.py lines 1930-1938) omits the zombie filter ('!= "Z"') in its os.getsid fallback when
> /proc/<pid>/stat raises OSError, contradicting its docstring (line 1920, 'that are not zombies'). Although own-UID
> zombies remain readable under /proc hidepid and hit line 1940, an unreaped different-UID (e.g. setuid) zombie in the
> job's session under TURNSTILE_LAYER=session still returns the session ID from os.getsid(pid) while usage(pid)
> returns None and alive(pid) is True (line 1755), which can hold grants/session_alive open or trigger UNREAD_SECONDS
> (137) in session_step (I infer). Note MacReader.members (lines 2020-2028) likewise has no zombie check.

Note: The docstrings now say what that branch lists: `getsid` cannot tell a zombie, so on Linux a process whose `/proc`
entry is hidden is listed while it is a zombie, until its parent reaps it, as a member whose use cannot be read; and
`ProcReader.parent` gives no parent for such a process. The code is unchanged: without that entry nothing tells a zombie
there. Whether macOS's `getsid` answers for a zombie has not been tried on macOS.

## The fifth read

Its own findings, numbered from F01 again, then a gap it inferred among the limits of its read, in answer to a question
put to it. Line numbers are those of the files as it saw them. Where it found the notes above incomplete about their
tests, they now say more.

### F01: broken, rated medium

> On Windows, job_count(name) (turnstile.py line 1341) checks only isinstance(name, str), while Win32.open_job (line
> 2325) passes name to KERNEL32['OpenJobObjectW'] whose argtypes declare ctypes.c_wchar_p (line 2195), and
> Win32.job_count (line 2334) catches only OSError. I infer that on real Windows with ctypes.WinDLL, a damaged record
> holding a job string with an embedded NUL byte (such as "Local\\x\x00") passes isinstance(name, str) and raises
> unhandled ValueError inside ctypes, crashing job_alive, cmd_status, blocked(), take_slot() and cmd_hold instead of
> keeping the grant as scope_state does on Linux (line 614). FourthReadRecords (line 2922) checks only non-str job
> names against FakeKernel32.OpenJobObjectW (line 355), whose dict lookup does not enforce c_wchar_p NUL rejection,
> leaving this gap untested.

Note: ctypes passes a name with a NUL in it cut at the NUL, and raises nothing: tried on Linux under Python 3.12, 3.14
and 3.15, through a ctypes function with the argument types this code gives `OpenJobObjectW`. The conversion is
CPython's shared code, so the same is inferred for Windows; not tried there. So the traceback the read inferred did not
come; but the version read counted the job named by the part before the NUL, so with no job of that name it took the job
for ended, and its grant could go. A job name with a NUL in it now counts as a count that cannot be read, as a name that
is not text does, so it keeps the grant. The tests' fake passes the name through ctypes, as a call to Windows does.
Tests: `FifthReadRecords`; of these, `test_F01_the_fake_passes_a_name_as_ctypes_does`, which checks the fake the others
rely on, and `test_F01_a_whole_name_is_still_counted`, a guard, passed on the version the read saw.

### F02: broken, rated low

> main() (turnstile.py line 2501) validates --max with a.max <= 0, unlike ram_cap (line 342) which checks 0 < ram <=
> top. Because IEEE 754 comparisons with NaN and infinity <= 0 evaluate to False, --max nan and --max inf pass
> argument parsing; I infer that in cmd_worker --kind short (line 992), a.max > short_max_minutes also evaluates to
> False for NaN, bypassing the 15-minute short-run maximum, and in cmd_run (line 914) started +
> dt.timedelta(minutes=a.max) raises unhandled ValueError or OverflowError after unlinking the queue ticket at line
> 909 (while any ticket holding NaN/Inf max_minutes is skipped by is_number() in tickets()).

Note: `run`, `cap` and `worker` now refuse, with 2 and before anything is queued, a `--max` that is not a number of
minutes above 0 and at most the longest wait the overrun timer can make there (Python's `threading.TIMEOUT_MAX`: about
292 years on Linux; about 49.7 days on Windows by CPython's source, not tried there). That refuses NaN and infinity, and
also a finite maximum too large, which failed the same way: the date of the job's end overflowed, or the timer's thread
failed while the job ran on. `run` also refuses a `--mem` that a ticket cannot hold, a whole number too large for a
float, whose ticket `status` and the waiting jobs passed over. Tests: `FifthReadCommands`.

### L3: a gap among its limits, not rated

> Regarding session_alive on Linux reading /proc without getsid under hidepid ([the brief]): under Linux's default
> memory_groups=true, run_child sets scope (not session) and job_alive delegates to scope_state, so session_alive does
> not release grants early there (I infer); however, under memory_groups=false on a hidepid Linux system, if launcher
> and child_pid exit leaving only another user's descendant (e.g. a setuid child) that closed its inherited lock
> descriptor or occupies a moved normal slot whose lock file it never inherited, session_alive returns False and drops
> the grant/status visibility prematurely (I infer), and under TURNSTILE_LAYER=session job_alive drops the grant while
> wait_for_job (using ProcReader.members with getsid) still waits.

Note: Unchanged, and open. On Linux `session_alive` reads `/proc` itself and passes over a process whose entry it cannot
read, where the session layer's reader asks `getsid` for such a process. So with memory groups off, or on the session
layer on Linux, once the job's launcher and its own process have gone, another user's process of the job's session that
`/proc` hides (under `hidepid`) keeps the grant only through the lock it inherited, if it still holds it. Such a lock
keeps only a GPU grant or a slot: `cap` takes no lock, so for a capped job there is none, and `status` reads the records
and asks `job_alive` alone, so in that case it shows the job as ended even while an inherited lock still keeps a GPU
grant or a slot. Not tried: it needs `/proc` mounted with `hidepid` and a process of another user in the job's session.

## The sixth read

It found no fault of its own. In a note to one of its verdicts it found a gap of behaviour, a damaged name that is empty
or false, which was listed here as its point n05-3 until the seventh read found the change for it as described. Where
its verdicts found the wording short, the version after it changed it; where it found the notes above silent about their
passing tests, or about the locks in L3, they say more since.

## The seventh read

It found the code changes of the version it read as described, and one finding of its own, in the wording, numbered F01
again. Line numbers are those of the files as it saw them. Where it found the notes above silent about the names of
their passing tests, they now name them.

### F01: misleading, rated low

> README.md lines 309-310 state 'Each finding of the six reads, and the sixth read's gap, is in OPEN_FINDINGS.md, in
> its reader's words with the kind and the rating it gave', dropping OPEN_FINDINGS.md line 3's qualifier 'that is
> still open'. In fact OPEN_FINDINGS.md omits findings already closed before listing (for example, the first read
> begins at F02 and skips F06, and the second read lists F10 and F12 without F11), and n05-3 itself is unrated ('###
> n05-3: a gap in a note to a verdict, not rated') rather than having a rating as the single clause 'with the kind and
> the rating it gave' suggests. A reader could mistake OPEN_FINDINGS.md for a complete ledger of all findings from the
> six reads rather than only the still-open subset.

Note: The README now says what this file holds: each finding of the seven reads that is still open, in its reader's
words with the kind and the rating its reader gave it, and the gap the fifth read found among the limits of its read,
which it did not rate. The sixth read's gap, which the sentence also named, has left this list (above). Wording only: no
test checks this sentence.

## The eighth read

It found the skip and the test of the change it read as described, and five findings of its own, numbered F01 again:
four in the change, and F05 in code older than it. Line numbers are those of the files as it saw them. Where its notes
found the README's list of the platform tests short of two classes, and the opening docstring of
`tests/test_platforms.py` short of the test's own class, they now name them.

### F01: wrong, rated high

> The change writes 'after the tests' first run on GitHub's runners' in README.md (line 321) and OPEN_FINDINGS.md
> (line 10), and 'The first run of these tests on GitHub's Windows runners, on 18 November 2026' in PlatformRunGuards'
> docstring (line 3399). README.md lines 72 to 76 directly contradict those statements, recording that
> tests/test_platforms.py already ran and passed on GitHub's hosted Windows and macOS runners on 12 November and 13
> November 2026; 18 November was only the first run since the later code changes (and involved two workflow attempts).
> Neither OPEN_FINDINGS.md nor PlatformRunGuards' docstring includes those earlier dates, so readers are directly
> misled about prior platform test history.

Note: The README, this file and the test's docstring now call the run of 18 November the tests' first on GitHub's
runners since 13 November; the README gives the runs of 12 and 13 November above it. Wording only: no test checks these
sentences.

### F02: broken, rated high

> PlatformRunGuards can silently pass a class that takes another class's test parts by an assignment in its body
> without that class's skips, narrower than README.md lines 81 to 82 and 285 to 286 claim: (1) line 3415 inspects only
> direct ast.Assign statements in node.body, missing annotated assignments (ast.AnnAssign, despite 'from __future__
> import annotations' at line 26) and conditional/try-wrapped assignments in class bodies; (2) lines 3416 to 3417
> require part.value inside ast.Attribute to be an ast.Name matching a top-level class name, missing class-body
> aliases (S = SessionLayer; setUp = S.setUp), instance-based assignments (SessionLayer().setUp), and
> getattr(SessionLayer, 'setUp') (a pattern used in line 2545); and (3) skips() (lines 3408 to 3411) reads only
> positional Call/Attribute class decorators (@x.skipIf(arg) / @x.skipUnless(arg)), ignoring keyword arguments
> (condition=...), directly imported @skipIf(...), @unittest.skip, skipTest, and method-level skips on borrowed
> methods (used in FirstReadSupervisorStart and FirstReadLow). Conversely, literal AST text comparison and hardcoding
> 'FirstReadRecovery' in borrowers (line 3423) can cause false failures if a borrower uses equivalent skip syntax
> (e.g. @unittest.skipUnless(not WINDOWS, ...)) or method skips, or if FirstReadRecovery is refactored away from
> class-body assignment.

Note: Unchanged in the code, and open. The README now says which ways of taking another class's parts, and of writing or
placing a skip, the test reads and which it does not, that it fails a class whose skip says the same in other words or
stands where it does not read, and that it fails if its search no longer finds `FirstReadRecovery`; the test's docstring
says what it reads. As the tests stand, no class of either test file takes another's parts by an annotated assignment,
has a class decorator of another form, calls `skipTest` or is nested in another, by a search of both files.

### F03: broken, rated medium

> PlatformRunGuards misses cross-class part-borrowing routes inside methods that existing tests in
> tests/test_platforms.py already use and likely future test additions would use, and does not check
> tests/test_turnstile.py. Existing tests in tests/test_platforms.py call another class's methods directly
> (FirstReadSessionIdentity -> SolReadSessionLayer.job, FirstReadLow -> SolReadSupervisor.supervise, CtypesKernel32 ->
> FakeKernel32.OpenJobObjectW) and instantiate other test classes to reuse helpers (FourthReadRecords(),
> FifthReadCommands(), SecondReadWording() at lines 2544, 3089, 3224, 3269, 3368). A new test calling
> SessionLayer.tool(self, ...) or SessionLayer().setUp() inside a method without @unittest.skipIf(WINDOWS, ...) would
> pass PlatformRunGuards (I infer) and fail on Windows.

Note: Unchanged in the code, and open. The README and the test's docstring now say that the test does not read parts
taken inside a method, or `tests/test_turnstile.py`. As the tests stand, each name of another class inside a method, in
either test file, by any route, has the skips of its source, by a search of every name in both files.

### F04: misleading, rated medium

> The summary table in README.md line 70 states '**tested on GitHub's runners only**, last on 18 November 2026' for
> both Windows and macOS beside Linux's 'implemented and live-tested'. Read without the paragraph below (lines 76 to
> 82), this misleads a reader into believing the current tree ([the version read]) was last tested on GitHub's runners
> on 18 November 2026 and succeeded on both platforms, whereas [the version read] has not run on GitHub's runners yet,
> all four Windows jobs of [the version before it] on 18 November failed, and macOS Python 3.14 never acquired a
> runner.

Note: The table's row now says that the run of 18 November was of the version before this one, and points to the
paragraph under it, which gives that run's result. Wording only: no test checks this row.

### F05: wrong, rated low

> Pre-existing diagnostic bug in unchanged turnstile.py: when TURNSTILE_LAYER names a layer valid for another
> operating system (for example 'session' on Windows, or 'windows' on macOS as exercised in
> Static.test_a_layer_this_system_cannot_run_is_refused), line 109 sets LAYER = 'none', and layer_problem() at line
> 1294 returns 'Turnstile runs on Linux, Windows and macOS, not on {SYSTEM}', blaming a supported OS instead of naming
> {LAYER} (unlike step_problem() at line 1901, which correctly reports 'not on the {LAYER} layer').

Note: Unchanged, and open: in code older than the change this read checked. On Linux, with `TURNSTILE_LAYER` set to
`windows` or to a name no system has, the layer is `none` and the message a run meets says that Turnstile runs on Linux,
Windows and macOS, not on linux: tried. This version changes no code.

## Found by the maker

On 23 December 2026, from no read. All but the last are in the version of 22 December too, and unchanged.

- A word of the job that is not valid UTF-8 (a file name with a stray byte) ends `run`, `cap` and `worker` with a
  traceback and 1, before the job starts, as the job's record cannot be written. Tried on Linux.
- With memory groups off, `status` gives as a job's RAM what the whole memory group around it uses, for example the
  terminal's, against a cap that is not kept then. Tried on Linux.
- A `--max` longer than the time between two reserved windows never starts. Its waiting line names the window, not that
  it can never fit.
- A folder inside the state folder that cannot be written, such as `queue/`, while the state folder itself can, still
  ends `run` with a traceback and 1. Tried on Linux.
- With `--flatpak` a Ctrl+C also prints a traceback of the guard's supervisor. The job still gets the Ctrl+C, and the
  status is 130. Tried on Linux.
- New in the version of 23 December: with memory groups on, each `%` and `$` in a job's words takes three characters on
  the way to the job. So a single word near the kernel's limit of 128 KiB that holds many of them no longer starts; it
  is refused with 2, after its wait ("Argument list too long"). Give a long prompt through a file. Tried on Linux.
