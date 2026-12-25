# Review history

The older part of the README's account of its reads and test runs, moved here unchanged on 23 December 2026. "Here",
"this README", "this version", "above" and "below" are those of the README of 22 December 2026.

## Runs on GitHub's Windows and macOS runners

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
a workstation.

The version of 22 December 2026 passed the platform tests and the self-test there on three of four machines: Windows
under Python 3.12 and 3.14, and macOS under 3.14. The fourth, macOS under 3.12, was never given a machine ("not acquired
by Runner of type hosted even after multiple attempts"), so nothing ran and nothing failed there. The README has the
runs since.

## The classes of `tests/test_platforms.py`, and what `PlatformRunGuards` reads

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
off the Linux layer (`FlatpakElsewhere`); that a Windows job at its memory cap is ended also when its internal step gets
no memory or has died (`WindowsAtTheCap`: the fake `kernel32`, with a real process as the job in the step's tests and a
fake step in Turnstile's; `MemoryError` or Windows' own error raised in `open`, `os.replace` and the fake's calls, or 0
given by the call that ends the job, as Windows gives it; and in one test, on Linux, memory that the system itself
refuses, by `RLIMIT_AS`; `WindowsNative` tries both cases on Windows itself, which has not happened yet); and, on Windows
and macOS themselves, their real readers. On Windows and
macOS run it alone, as the Linux tests
need Linux:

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

## Reads of the versions before 22 December 2026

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
