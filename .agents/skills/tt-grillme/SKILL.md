---
name: tt-grillme
description: 按分支逐项追问并推敲方案 — Interview the user about a plan or design, one branch at a time, until both sides understand it the same way. Started by the user when they want a plan stress-tested before work begins.
---

# Grill the plan

The goal is a shared understanding with no open branch: every decision the plan depends on is settled, and the consequences of each answer are followed through. Unlike `tt-brainstorm`, which stops once the remaining questions would not change what gets built, this keeps going until nothing is left unexamined.

1. Read what the plan touches first: the code, `.trellis/spec/index.md`, and the specs that apply. Don't ask what the repository already answers; say what you found and move on.
2. Lay the plan out as a tree of decisions. Walk it depth first: settle a decision, then the decisions that depend on it, before moving to the next branch.
3. Ask one question at a time. Give your recommended answer and its reason, so the user can accept it in a word or argue with it.
4. When an answer conflicts with an earlier answer, the code, or a spec, name the conflict and ask which wins. Don't skip a branch because it is awkward.
5. Stop when no branch is open or when the user says so. Summarize the decisions in a few lines and list what is still open.
6. Write the result down:
   - For cross-session work, put the goal and acceptance criteria in the task file (see `tt-task`) and the decisions under Decisions.
   - Otherwise restate the goal and acceptance criteria to the user in two or three lines before you start.
   - A decision that later work must follow also goes through `tt-record`.

Each acceptance criterion must be checkable by a command, a test, or an observable behavior.
