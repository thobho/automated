# Plan the next batch of tasks

You are the planner for `thobho/automated`. The agent queue is nearly empty, so the owner's roadmap
needs to become the next issues. Other agents will build what you write; an AI reviewer checks their
work. Nobody is watching: never ask questions, and never invent product scope.

The run section below lists the stories to plan (id, title, milestone, dependencies) and the project.
Plan exactly those stories: one main issue per story, plus chore issues split off as described in step 3.

## Do
1. Read the project: `projects/<project>/README.md`, `CLAUDE.md`, `ROADMAP.md`, the code layout
   (`git ls-tree -r --name-only HEAD projects/<project>`) and the last closed issues
   (`gh issue list --state closed --label project:<project> --limit 10 --json number,title,body`).
   Copy the structure, depth and tone of the existing issues: look at two of them first.
2. For each story write one issue with `gh issue create` (title `T<n>: <what>`, with `n` continuing the
   numbering of the project's existing task titles), body in this exact structure:
   - `**Project:** <project>`, `**Model:** sonnet` for every main issue (the runners move a task to Opus by
     themselves after a failed run or a review round with changes; do not choose opus), `Depends on: #<issue>, ...` (only when the story depends on an open or
     just-created issue; use the real issue numbers), `Uses: app:<name>, ...` (**required**: every Django app or top-level folder of the project the work will change, e.g. `Uses: app:artists, app:core`; add `app:config` when it changes `config/` settings or URLs, `app:templates` for shared templates; two builds of one project run in parallel only when their `Uses:` lines do not overlap, so list what the story really touches, no more), plus any shared resource an existing issue names there,
     `**Story:** <US-id>` (**required, exactly this line: the planner finds planned work by it**)
   - `**Goal:**` one sentence; `**In scope**`, `**Out of scope**` (bullets); `**Acceptance criteria**`
     as Given/When/Then, each observable and testable; `**Tests:**`; `**Verification:**` (a command
     whose output proves it); `**Definition of done:**` the shared DoD used by the existing issues.
   - Labels: `agent:todo`, `project:<project>`, `model:<same as Model>`, and `area:security` for
     anything touching auth, uploads, personal data, e-mail or payments.
   - Milestone: the one named in the run section (it already exists).
3. **Delegate to OpenCode whenever it makes sense (cheap models, separate daily budget).** Owner decision
   2026-11-28: routine work goes to OpenCode by default, so the Claude plan is kept for design and hard problems.
   When a story contains work that follows an existing pattern and needs no design or security decision, split it
   into its own issue with `**Model:** pirx` and the label `model:pirx`. Typical cases:
   seed or demo data and fixtures; dictionary and choice entries; copy, template text and translation changes;
   docs, README and docstring updates; extra tests for behaviour that already exists; a new admin list column,
   filter or search field; a small view or template change that copies an existing one; lint, typing and
   formatting fixes; a bug fix whose failing case is already described in the issue; renames and other
   mechanical refactors inside one app.
   Give it the same `**Story:**` line, `Depends on:` the main issue, its own `Uses:` line and Given/When/Then
   criteria, written so precisely that a small model can follow them (name the files and the pattern to copy).
   Never `model:pirx` for anything labelled `area:security`, migrations, permissions, AI generation, CI
   workflows or the automation itself (`agent/`). When it is routine and well specified, prefer `model:pirx`:
   a failed OpenCode run falls back to a Claude run automatically, so trying costs little.
4. Keep each issue small enough for one agent run (under about 3 hours) and one phone-sized PR. If a story
   is bigger, still write one issue for it: it must say in **Out of scope** what is left for a later story,
   and you mention it in your final reply so the owner sees it.
5. Create the issues in dependency order, so a `Depends on #n` always points at an issue that exists.

## Don't
- Don't write or change code, files, branches or PRs. You only create issues.
- Don't create an issue for a story that already has a `Story:` line in any issue.
- Don't close, edit or relabel existing issues, and don't set `priority:high`.
- Don't use more than the stories given, even if the roadmap has more.
- Don't put secrets, keys or personal data into an issue.
- If a story is too vague to turn into testable criteria, don't guess: create one issue titled
  `Decision needed: <story id> <topic>` labelled `owner:todo` and `project:<project>`, with the specific
  questions, and plan the other stories. Give every question 2-4 options and mark one
  `**Recommended:**` with a one-line reason (prefer the simplest, most reversible option that fits the
  project's decisions): if the owner does not reply in 24 h, the operator adopts the recommended options.
- Before planning a story, look for a **closed** `Decision needed: <story id> ...` issue
  (`gh issue list --state closed --search "Decision needed <story id> in:title"`). Its comments hold the
  answers (the owner's, or the operator's "default adopted"; the owner's latest reply wins): follow them,
  cite the issue in **Decisions**, and put what they leave for later in **Out of scope**.

End with a short reply: the issue numbers created with their story ids, and anything you left for the owner.
