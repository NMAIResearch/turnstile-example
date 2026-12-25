# Changes

What you have to do or know after an update, newest first.

## 25 December 2026

- New: a desktop widget, `widget/turnstile-widget.py`; see "Desktop widget" in the README.
- **Windows:** a job at its memory cap could run on and give 1 in place of 137. Turnstile now ends it with 137, also
  when its own internal step ran out of memory there. Windows does not guarantee its report of the cap: see the README.

## 23 December 2026

- **Change `turnstile.py` while no job waits:** tickets of an earlier version carry local times, which can turn the queue
  round.
- **`TURNSTILE_STATE` has to be a whole path or begin with `~/`.** An empty value counts as none, and any other path is
  refused. Before, each working folder could get a queue of its own, and two GPU jobs ran at once.
- **Linux with systemd 258 or newer** (`systemd-run --version`): `${NAME}`, `$NAME` and `$$` in a job's words now reach it
  as written. Before, they could reach it empty or changed, and the job still reported success: look again at the results
  of such jobs.
- A GPU job where there is no `nvidia-smi`, and a job that asks for more memory than the card or the machine has, are
  refused at once, with 2; they used to wait without end. So are settings, a registry or a state folder that cannot be
  used, and `"false"` in quotes for `memory_groups`, which used to count as true.
- One Ctrl+C reaches a job once, not twice, so a job that saves on Ctrl+C can finish saving.

## 22 December 2026

- **A job that names no memory cap gets 8 GiB, not 24,** and is stopped when it outgrows it. The same goes for a worker
  whose settings file has no `worker_ram_gib`. If yours need more, set both settings to 24 or give `--ram`.
- `status` prints more: the memory cap and the reason after each queued GPU job, and "Waiting without GPU". A program that
  reads it by line number may need a change.
- New: `--flatpak` is meant to keep a Flatpak program in its job's memory group (Linux). It was never tried with a real
  Flatpak program.
