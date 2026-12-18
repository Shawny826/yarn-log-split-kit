---
name: tt-status
description: 只读查看当前工作流状态概览 — Show a read-only overview of the current tiny-trellis workflow state (active tasks, unrecorded changes, recent finishes, and hook status). Started by the user.
---

# Show workflow status

Give the user a concise snapshot of the project's tiny-trellis state without changing any project files.

1. Use the command prefix from the session-start status line. If no status line is in context, run `.trellis/tiny/tt.py` with whichever of `python3`, `python`, `py` exists on this machine, and note that the startup hook did not run.
2. Run `<prefix> status` to check enabled platforms, active tasks, unrecorded changed files since the last `finish`, registered project checks, last finish time, and any missing local hook hint.
3. If `status` reports any active task, run `<prefix> task list` to see each active task's Goal and Next step.
4. Run `<prefix> log -n 3` to inspect the three most recent recorded finish entries.
5. Present a short, scannable summary covering:
   - Active task(s) (with Goal and Next, if any)
   - Unrecorded changes since the last `finish` (or clean)
   - Recent finishes (up to 3 entries: time, reason, review)
   - Project checks count and any hook warning or hint
6. If an obvious next action stands out, add one short line (for example `tt-continue` to resume an active task, `tt-finish` to wrap up unrecorded changes, or `tt init` to add missing local hooks).

Stay strictly read-only: do not edit, create, or delete files, do not close tasks, and do not run `finish`, `git commit`, or `git push`.
