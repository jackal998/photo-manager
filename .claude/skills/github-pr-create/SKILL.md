---
name: github-pr-create
description: Single source of truth for opening a GitHub PR that goes green — owns the full lifecycle so nothing is missed regardless of who opens the PR (manual, /work, a cold session). Pre-flight (branch guard, features.md / qa drift token decisions), `gh pr create`, the post-create tail that is easy to forget (news fragment, CI watch, one auto-iteration on red), and the independent review and merge. Use whenever you are about to open a PR — trigger phrases "open a PR", "create a pull request", "push and open a PR", "ship this", "raise a PR for X" — and as the delegated PR step inside `/work` Phase 4→5. Composes with `/pr-review` (semantic review, runs before create), the `pr-gates` / `news-gate` CI workflows, and the `docs_guard` / `qa_scenario_guard` PreToolUse hooks (it supplies the inputs those gates check; it does not re-implement them). Sibling of `github-issue-create` and `github-pr-review-{pending,submitted,fetch}`.
---

# github-pr-create — one shape for every PR you open

Opening a PR in this repo has more moving parts than `gh pr create`
suggests: three independent CI gates (`pr-gates`, `news-gate`, plus
`tests` / `web-scenario-batch`), two of which need an **input the human/agent
must supply at create time** (a bypass token in the body, a
`news/<PR>.<type>` file keyed by the not-yet-existing PR number). That
responsibility used to live scattered across `/work` Phase 5, the
PreToolUse hooks, the CI workflows, and — when a PR was opened any
other way — improvised follow-up commits. The scatter is why things
got missed (the recurring `require-news-fragment` red is the canonical
symptom).

This skill is the **one place** that knows the whole lifecycle. Every
PR-opening context routes through it so the checklist can't be
half-remembered. It **orchestrates and supplies inputs**; it does not
duplicate the enforcement that already lives in hooks and CI — those
stay the source of truth for *whether* a gate passes; this skill is the
source of truth for *doing the steps that make them pass*.

## The gate map — what every PR must satisfy, and who enforces it

| Requirement | Enforced by | What this skill does |
|---|---|---|
| On a feature branch, not `master` | `branch-guard` hook (commit-time) | Pre-flight check before any commit/create |
| `docs/features.md` or an area file `docs/features/<area>.md` updated when user-visible behaviour changed | `docs_guard.py` — PreToolUse hook **and** `pr-gates.yml` `gates` job | Decide: update the entry in `docs/features/<area>.md` (via `/update-docs`) **or** put `[docs-not-needed: <reason>]` in the PR body |
| `Docs impact:` line in the PR body, checked against the feature entries (in `docs/features/<area>.md`) the diff touches | `docs_impact_guard.py` — `pr-gates.yml` `gates` job (server-only; re-runs on body edit) | Write one line: the touched entries as a list, `none — <reason>` (no entry touched), or `restructure — <reason>` |
| `qa/web/scenarios/sNN_*.py` added/extended for user-facing flows | `qa_scenario_guard.py` — PreToolUse hook **and** `pr-gates.yml` `gates` job | Decide: add a driver **or** put `[qa-not-needed: <reason>]` in the PR body |
| `news/<PR>.<type>` changelog fragment | `news-gate.yml` `require-news-fragment` → `scripts/hooks/news_guard.py --ci` (server-only — no client hook, because the filename needs the PR number) | Write it **after** create, or put `[skip-news: <reason>]` in the body |
| Unit + coverage (70% file / 80% global) | `tests.yml` `pytest` | Run locally before push (`/work` Phase 4 already does) |
| qa scenario batch | `web-eval-gates.yml` `web-scenario-batch` | Server-side; watch in the tail |
| Semantic drift (code ↔ features.md ↔ qa) | `/pr-review` (advisory, in-session) | Run before create when the diff qualifies |

The asymmetry that bites: `docs_guard` / `qa_scenario_guard` run **both**
client-side (block `gh pr create` locally) and server-side, so they're
hard to forget. `news-gate` is **server-only** — it can't be a
PreToolUse blocker because the fragment is keyed by the PR number, which
doesn't exist until after create. That post-create step is the one this
skill exists to never drop.

## Workflow

### Step 0 — Pre-flight (before create)

1. `git branch --show-current` — confirm a feature branch, not
   `master`. (Branch confusion has landed commits on the wrong branch
   before — confirm, don't assume.)
2. Confirm the branch is pushed (`git push -u origin <branch>` if it's
   the first push; it needs no yes).
3. If the diff has user-visible behaviour or user-facing files, run
   `/pr-review` first and resolve its findings — it's cheaper to fix
   drift before the PR than after.

### Step 1 — Decide the three token questions

For each of the three gateable axes, decide **content-or-token** and
record the answer — these become inputs to Steps 2 and 4:

- **docs:** did user-visible behaviour change? → update `features.md`
  (use `/update-docs`), else `[docs-not-needed: <reason>]`.
- **qa:** did a user-facing flow change? → add/extend a `sNN` driver,
  else `[qa-not-needed: <reason>]`.
- **news:** is there a changelog-worthy line? → plan the fragment
  type (Step 4 table), else `[skip-news: <reason>]`.

Tokens must be **honest** — they're visible in review and in CI logs.
Use `[qa-not-needed]` when a layer-3 driver would be padding (e.g.
asserting a value only a flaky DOM read can observe), not to dodge real
coverage — the project's no-test-padding rule
(`.claude/rules/testing-policy.md`) applies to the token decision too.

All three tokens share one enforced rule — **write a real reason**: a
blank one, the literal `<reason>` placeholder pasted from this page,
and (for `skip-news`) a token whose `]` never arrives are all rejected,
each with a message naming the problem. The canonical statement of the
three shapes and that rule lives in
[`news/README.md`](../../../news/README.md) § Bypass — read it there
rather than restating it anywhere else.

**Also decide the issue link.** Which issue(s) does this PR *fully
resolve*? Each one needs a `Closes #N` (or `Fixes #N` / `Resolves #N`)
line in the body (Step 2) so GitHub **auto-closes it on merge**. Use
`Closes` only for a full fix; for partial / superseded / related work,
reference it as `Refs #N` (no auto-close) and close it by hand with a
reason. This is the easiest step to drop — a PR that fixes an issue but
omits the keyword merges green yet leaves the issue **open**, needing
manual cleanup. That silent drop is the same failure mode this skill
exists to prevent.

### Step 2 — Compose title + body

- **Title:** Conventional Commits shape — `type(scope): description`,
  imperative, ≤72 chars, describe WHY not WHAT.
- **Body:** `## What` / `## Why` / `## How`, plus any bypass tokens from
  Step 1 placed on their own line so the CI grep finds them. Tokens may
  go in the title or body; body is cleaner.
- **`Docs impact:` line (required, one line, in the body).** Name the
  feature entries (in `docs/features/<area>.md`) this PR changes. Three forms:
  - a) a list of entries, each the exact `###` heading text or `#<slug>`:
    `Docs impact: Execute Action — base flow, #exit-dirty-flag-prompt`
    (every named entry must be touched by the diff, and every entry the
    diff touches must be named; heading text may contain commas);
  - b) `none — <reason>`, only when the diff touches NO entry section:
    `Docs impact: none — CI gate and tooling only`;
  - c) `restructure — <reason>`, for a PR that moves or splits many entries:
    `Docs impact: restructure — split the Scan entries into two pages`.
  Separator `—`, `--` or `-`; the reason must be real, not `<reason>`.
  A renamed entry must name both its old and its new heading (the old one
  is deleted, the new one added).
- **Issue link (from Step 1):** add a **`Closes #N` line** (one per issue
  the PR fully resolves) on its own line in the body so the issue
  auto-closes when the PR merges. `Closes` / `Fixes` / `Resolves` all
  work; use `Refs #N` for related-but-not-closed. **Caveat:** auto-close
  only fires on merge to the **default branch** — a stacked PR based on
  another feature branch won't close its issues until that chain reaches
  `master`.

### Step 3 — Create the PR

Use `--body-file -` from stdin (avoids `--body` shell-quoting fragility
on `##` / backticks / nested markdown — same reason as
`github-issue-create`):

```bash
gh pr create --base master --head <branch> \
  --title "type(scope): …" \
  --body-file - <<'EOF'
## What
…

## Why
…

## How
…

[qa-not-needed: <reason if applicable>]
EOF
```

`gh pr create` stdout is the PR URL. Parse the trailing integer:
`https://github.com/<owner>/<repo>/pull/<N>` → `N`. Store as `$PR`.

> **Stacked PRs:** if the branch targets another feature branch, pass
> `--base <that-branch>`. `pr-gates` diffs against the PR's actual base,
> so don't leave `--base master` on a stacked PR or earlier-stage files
> surface as "changed".
>
> **Strongly coupled PRs ALWAYS use `gh stack` (owner rule, 2026-09-13).**
> The moment the upper PR opens, link the chain bottom → top:
> `gh stack link --base <integration-branch> <bottom-PR> … <top-PR>`
> (PR numbers, branch names or URLs; a stack number as the first argument
> grows an existing stack). Unlinked, the upper PR still carries the lower
> PR's commits, and the squash merge underneath it turns every line both
> PRs touched into a same-line conflict (PR #900 the moment #895 merged).
> After each merge in the stack, re-check `gh pr view <next> --json
> mergeable` before handing the next PR over; if it says CONFLICTING,
> cascade with `git merge origin/<integration-branch>` and a plain push
> — never rebase, never force-push.

### Step 4 — News fragment (the easy-to-forget step)

If Step 1 chose the `skip-news` token, this step is a no-op — skip to
Step 5.

Otherwise write `news/<PR>.<type>`, one line, present-tense imperative,
ending `(#<PR-or-issue>)`. Map the head commit's Conventional-Commits
type to the fragment suffix (canonical table in
[`news/README.md`](../../../news/README.md)):

| cc type | fragment suffix |
|---|---|
| `feat` | `.feature` |
| `fix` | `.bugfix` |
| `docs` | `.doc` |
| `chore` `refactor` `test` `perf` `ci` `build` | `.misc` |
| `revert` | `.misc` |
| removed feature / breaking schema (judge by content, not prefix) | `.removal` |

```bash
git add news/<PR>.<type>
git commit -m "docs(news): add fragment for #<PR>"
```

Then `git push`. The push's
`synchronize` event re-runs `news-gate` green. **If Step 1 also chose a
bypass token, edit the PR body BEFORE this push** — the gates read the
live PR body on the `synchronize` event.

### Step 5 — Watch CI to a verdict

```bash
gh pr checks <PR> --watch --interval 30
```

Wrap with `timeout: 1200000` (20 min). The `--watch` listener can stall
silently; on timeout (or a manual "stop"), re-fetch one-shot with
`gh pr checks <PR>` and surface current state instead of looping.

- **Green** → Step 6.
- **Red** → enumerate failures (`gh pr checks <PR>`), classify (lint /
  unit / `require-news-fragment` / `gates` / qa), fetch the failing log
  (`gh run view <run-id> --log-failed`), apply **one** auto-iteration
  fix, commit, push, and loop back to Step 5 **once**. If the second
  watch is red again, STOP and surface — don't keep guessing. One CI
  iteration is one hypothesis; after the first auto-fix fails, a human
  read beats a second blind guess.

### Step 6 — Independent review, then merge

On green:

1. Get a review from a session or agent that did not write the change. It
   reads the diff at the exact commit and comments on the PR, first line
   `merge-review: pass <full SHA> into master`, or `merge-review: fail`
   with the findings.
2. Run the merge script named on the last line of the global rules with
   `--merge`. It reads "Checks before merge" and "Ask before merging" in
   `CLAUDE.md`.
3. If it prints NOT MERGED, fix what it names, or hand the PR to the owner
   with its reasons. Never fall back to `gh pr merge`.

Without the global rules in your context, stop at green and say:

```
PR #<N> CI green — ready for your merge. → <url>
```

## Composition

- **`/work`** — Phase 4 ends at "ready to open the PR"; it delegates the
  entire create-and-drive-green tail to this skill instead of inlining
  Steps 3–6. `/work` keeps Phases 1–4 (research / dev / qa / merge /
  `/pr-review`).
- **`/pr-review`** — runs in Step 0/pre-flight, before create. It judges
  semantic drift; this skill consumes that judgment when deciding the
  `[docs-not-needed]` / `[qa-not-needed]` tokens.
- **`/update-docs`** — invoked from Step 1 when behaviour changed and
  `features.md` needs the edit (the alternative to `[docs-not-needed]`).
- **`github-issue-create`** — when a drive-by finding surfaces while
  opening the PR, file it through that skill rather than bloating this
  PR — deferred work always gets filed, never silently dropped.
- **CI workflows** (`pr-gates`, `news-gate`, `tests`, `web-scenario-batch`) and
  **PreToolUse hooks** (`docs_guard`, `qa_scenario_guard`) are the
  enforcers; this skill supplies their inputs and watches their result.
  Do not re-implement their checks here.

## When NOT to use

- You are not actually opening or driving a PR (just committing locally,
  or pushing to a branch with an existing open PR — for that, the tail
  is the same but Step 3 is skipped; jump to Step 4/5).
- The PR already exists and you're addressing review feedback — use
  `github-pr-review-fetch` to ingest, then push fixes and re-enter at
  Step 5.

## Anti-patterns — do not do these

- **`gh pr create` then walking away.** The PR isn't done until CI is
  green (Step 5/6). A bare create leaves `require-news-fragment` red and
  the PR un-mergeable — the exact gap this skill closes.
- **Guessing the news type from the commit prefix when content
  disagrees.** A `fix(scanner):` that removes a user-facing feature is
  `.removal`, not `.bugfix`. Judge by what the change does to users.
- **Dishonest bypass tokens.** `[qa-not-needed: covered]` with no actual
  coverage is worse than a red gate — it launders a gap past review.
- **Editing the PR body for a token AFTER the synchronize push.** The
  gate already read the old body; the token won't be seen until the next
  event. Order: body first, then push.
- **Looping the CI watch past one auto-iteration.** Two reds in a row →
  surface, don't keep guessing.
- **No `Closes #N` for the issue the PR fixes.** Without the closing
  keyword in the body (or a commit message), GitHub won't auto-close the
  issue on merge — it stays open and needs manual cleanup. The drop is
  silent: the PR still merges green, so nothing flags it. Decide the
  link in Step 1, write it in Step 2.
- **Reviewing your own change, or merging any other way** than the merge
  script in Step 6.

## Minimal flow

1. Pre-flight: branch ≠ master, pushed, `/pr-review` if it qualifies.
2. Decide docs / qa / news tokens + the issue link (`Closes #N`?).
3. Compose CC title + What/Why/How body (+ tokens + `Closes #N`).
4. `gh pr create --body-file -` → parse `$PR`.
5. Write `news/<PR>.<type>` (or skip-news) → commit → push.
6. `gh pr checks <PR> --watch` → green: go on; red: one fix, one
   re-watch, else surface.
7. Independent review on that commit, then the merge script; what it
   refuses goes to the owner with its reasons.
