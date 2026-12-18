---
name: tt-task
description: 在 .trellis/tasks/ 中创建跨会话任务 — Create a cross-session task in .trellis/tasks/. Use when work likely won't finish in this session.
---

# Start a cross-session task

The task file is all a new session has, so it must be enough to continue the work without this conversation.

1. Run `task new "<title>"`. It creates `.trellis/tasks/<date>-<slug>.md` with the sections Goal, Acceptance criteria, Done, Next, and Decisions.
2. Fill in Goal (one or two sentences) and Acceptance criteria (each checkable by a command, a test, or an observable behavior). If either is unclear, use `tt-brainstorm` first.
3. Write the first concrete step under Next.
4. Work in steps you can finish and verify one at a time. From the end of this turn on, follow `tt-continue` to keep the file current and record verified steps, and use `tt-finish` when closing or abandoning the task.
