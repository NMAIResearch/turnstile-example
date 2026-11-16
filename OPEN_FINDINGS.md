# Open findings

What two independent reads of this Linux Turnstile found that it leaves open: each finding in its reader's words, with
the kind and the rating that reader gave it. A note after a finding says which of its parts this version answers;
every other finding here is open in full.

- **The first read:** a Google Gemini 4 Hydrogen model, 16 November 2026, of this Linux fix before its wording
  changes.
- **The second read:** the same model, in a run of its own, on the same day, of the first changes to the wording.

Line numbers are those of the files as each read saw them; they have since moved by a few lines. Words in square
brackets replace the names of files, folders and copies that only the review used.

## The first read

### F03: broken, rated high

> [the two copies of the Linux fix] patch only main() with shutil.which(a.command[0]) is None and do not catch
> (OSError, ValueError) around subprocess.Popen in run_child(), yet both update __doc__ (and [its public copy] updates
> README.md) to state exit 2 for commands that cannot be found or run/started. When a command passes shutil.which yet
> fails to execute (for instance a broken shebang, ENOEXEC, or deleted during queue wait) with memory_groups=False,
> [the two copies of the Linux fix] still crash with an unhandled traceback and exit 1. Moreover, in [the version with
> the Windows and macOS layers] on Linux with default memory_groups=True, grouped() wraps the command in systemd-run,
> so Popen(['systemd-run', ...]) succeeds and a post-which exec failure exits with systemd-run's status (1),
> contradicting the exit 2 promise in turnstile.py line 67 and README.md lines 145-146.

Note: This version's wording now says what happens, the uncaught error with memory groups off included; the code is
unchanged.

## The second read

### F10: broken, rated low

> [the Linux fix's] new test_N11_and_N13_the_readme_says_what_linux_returns checks only three unanchored assertIn
> substrings in README.md, so it would still pass if the surrounding sentence negated them or contradictory claims
> remained elsewhere; [the maker's check] also reverted both F03 substrings together so only the first F03 assertIn
> failing was verified. Moreover, neither copy of [the Linux fix] tests the new F03 wording in turnstile.__doc__, and
> [the Windows and macOS version's] tests/test_platforms.py checks none of [the first wording change's] new README or
> docstring wording.

Note: Its second sentence is about the maker's own check of the test; that check has since undone each phrase alone,
and the test failed each time. The rest stays open.

### F12: broken, rated low

> Pre-existing state-handling gaps unraised in the first read across [the Windows and macOS version and both copies of
> this Linux fix]: (1) cmd_run's blocked() treats any existing hold.json as an active hold, whereas cmd_status calls
> read_json(STATE / 'hold.json') and reports the hold 'off' if hold.json is unreadable/malformed JSON (or raises
> KeyError if 'since' is missing); (2) tickets() accesses t['pid'] directly without verifying isinstance(t, dict) and
> an int pid, and cmd_status silently skips unreadable capped/*.json rather than flagging them as record_state does
> for holder.json and slots/*.json.
