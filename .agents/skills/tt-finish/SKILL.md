---
name: tt-finish
description: 收尾已完成改动或关闭/放弃跨会话任务 — Wrap up completed work or close or abandon a cross-session task. Use when a change is ready to finish, when a cross-session task's acceptance criteria are met, or when the user asks to finish, wrap up, or abandon work.
---

# Finish work or close a task

`finish` runs project checks, runs your verification command, and appends one entry to `.trellis/workspace/`. It records the snapshot and commit hash — it does not run `git commit` or `git push`.

## Before running `finish`
1. Run `status` to see unrecorded changes and active tasks. If there is no active task and nothing has changed since the last `finish`, tell the user there is nothing to record and stop.
2. Check whether the change needs `tt-record` (a confirmed rule or reusable fix lesson) or `tt-review` (public interface, data migration, security, bulk deletion, or requested by the user). Complete `tt-record` and the review steps (including any fixes) before closing the task, then run `finish` once at the end with `--review independent` (if reviewed) or `--review self`.

## If an active cross-session task applies
If more than one task is active and it is unclear which one you are finishing, ask the user.
- **All acceptance criteria met**: verify each criterion against the code, update Done, Next, and Decisions in the task file, run `task close <file name>`, then run `finish --task <file name>` (plus `--reason`, `--verify`, and `--review`).
- **Abandoning the task**: write why under Decisions in the task file, run `task close <file name>`, then run `finish --task <file name>` (use `--no-verify "<why>"` if no code change needs verification).
- **Criteria still open and the user did not ask to abandon**: state which criteria remain, and ask whether to keep the task active (updating Done, Next, and Decisions, and running `finish` if there are verified changes — with `--task <file name>` when multiple tasks are active) or abandon and close it now.

## Run `finish`
1. Run `finish --reason "<why this change>" --verify "<command that shows it works>" --review self|independent` (adding `--task <file name>` when closing a task or when multiple tasks are active).
2. Use `--no-verify "<why>"` only when nothing is executable, such as a docs-only change or closing a task with no code changes.
3. If `finish` fails, fix the cause and run it again; never weaken a check or verification command to hide a failure.
4. State the result to the user in one short line.
