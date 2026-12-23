# The runner

The execution layer. Copy `factory/` into your repository and you have a working
dark-factory pipeline: a dispatcher, a runner, a structural gate, a protected-path guard,
a merge, a deploy, and seven node prompts.

**This is the part of a factory that is the same everywhere, so it is the part that ships
as a template.** What is *not* here is component 5 - the validation harness - because
what "working" means for your app is the one thing nobody can write for you. That split
is not an omission, it is the whole thesis:

> **The factory harness is templatable. The validation harness is not.**

Every comment in these files that reads like a war story is one. They are the expensive
half of what you are copying - a factory rebuilt from the design alone rediscovers all of
them, in production, unattended. Do not tidy them away.

---

## What you get

```
factory/
  config.sh          THE FILE YOU EDIT. Every project-specific value.
  orchestrator.sh    the dispatcher: fixed priority, autonomy dial, stop button
  run-workflow.sh    the runner. THIS is the orchestrator; there is no second definition
  gate.sh            the structural gate: positive markers, counts, calibration
  guard.py           protected paths, size cap - fails CLOSED
  merge.sh           the merge. Code, never a model
  deploy.sh          poll, health-check, swap, rollback
  state.py           the transition table. Refuses illegal transitions
  gh_backend.py      GitHub issues + labels as state, with read-back verification
  isolation.py       the holdout's wall: each node's sandbox, and the jail the gate runs in
  tripwire.py        fails loudly if a builder artifact reached the validator
  cost.py            token instrumentation, on from run one
  node_failure.py    why a node failed: budget, denial, crash and refusal are different
  prompts/*.md       the seven nodes. THE INTERVIEW'S OUTPUT - rewrite these
  install-trigger.sh arms cron / systemd / Task Scheduler. Refuses below dial 1
  init-labels.sh     creates the factory:* label vocabulary on GitHub. Run once
issues/0001-example.md   the INPUT. The front matter is the state machine
.gitignore         REQUIRED - the pre-flight refuses to start without it
.gitattributes     REQUIRED on Windows - pins LF so *.sh survive a Linux box
```

## Install it

```bash
cp -r templates/runner/factory        <your-repo>/factory
cp    templates/runner/.gitignore     <your-repo>/.gitignore      # or merge into yours
cp    templates/runner/.gitattributes <your-repo>/.gitattributes
cp -r templates/runner/issues         <your-repo>/issues          # file backend only
mkdir -p <your-repo>/.factory/{locks,runs}
mkdir -p ~/.dark-factory/<your-repo>/holdout                      # FACTORY_HOLDOUT_DIR, never in the repo
sudo apt-get install bubblewrap socat                             # Linux and WSL2; macOS has its own

# GitHub backend only, once: the factory:* labels ARE the state machine
bash factory/init-labels.sh
```

**Both dotfiles are load-bearing and the factory will not run without the first one.**
`run-workflow.sh` pre-flights every committing workflow and refuses to start when a
credential-shaped path is not ignored - so on a repo with no `.gitignore` the very first
lap exits 3 with `PREFLIGHT: .env is not gitignored` and parks your issue at
`needs-human`. The `.gitattributes` pins LF, without which every `factory/*.sh` fails on
a Linux box with `bad interpreter: ^M`.

Then confirm both, before anything else:

```bash
git check-ignore -v .env secrets.json credentials.json    # must print a match for each
git check-ignore -v .factory/runs                          # builder artifacts stay out
```

Then, in order. Do not skip to step 4.

### 1. Fill in `factory/config.sh`

Everything project-specific reads from here. If you find yourself editing another script
to change a path or a command, that is a bug in `config.sh` and it should grow a variable
instead.

The line that matters most is `FACTORY_VALIDATE_CMD`. That is component 5, and it is
yours to build.

### 2. Set the protected list in `factory/guard.py`

Seed it, do not just accept what came out of the interview. Governance files, `.github/`,
Dockerfiles, anything under `deploy/` or `infra/`, `.env*`, auth modules, rate-limit
constants. Then ask what else.

**The one property that matters: the agent cannot amend the rules it is judged by.**

### 3. Rewrite `factory/prompts/*.md` as your process

These are the interview's output. The factory's claim is that it runs *your* process with
the approvals removed, so these should be recognisably your planning step, your
implementation step, your review step - loading the skills and rules files you already
load at each one. A user who recognises their own workflow here will maintain it. One who
has to learn a new pipeline will not.

### 4. Prove one lap by hand, at level 0

`FACTORY_AUTONOMY` starts at 0 and `orchestrator.sh` refuses to dispatch below 1. That is
deliberate. Drive a real issue all the way to a PR you merge yourself:

```bash
python factory/state.py next                      # what the dispatcher WOULD run
bash factory/run-workflow.sh implement-issue <target>
bash factory/run-workflow.sh validate-pr <target>
bash factory/orchestrator.sh --dry-run            # says what it would do, does nothing
```

### 5. Then, and only then, raise the dial one notch

```bash
FACTORY_AUTONOMY=1 bash factory/orchestrator.sh
```

Watch one full cycle at each level before the next. **Level 3 is the real threshold** -
the first level where code merges without a human reading it.

---

## The things that are load-bearing

Change these only on purpose.

**The dispatcher never asks a model what to run.** An LLM asked "what work is pending?"
invents dispatches for issues that were never filed. Bash, a fixed priority order, boring
shared state.

**Priority order: fix, validate, implement, triage.** Finish in-flight work before
starting new work. Reversed, the factory triages forever while its own PRs rot and
throughput looks busy while going to zero.

**Each node gets a fresh session.** Not a performance choice. A node that inherits the
previous node's context inherits its reasoning, and the entire holdout argument rests on
some nodes not having seen it.

**The holdout is outside the repo, and nothing a model wrote can read it.** A deny list on
the Read tool was not enough: `python -c` read past it, `git show` printed the tracked copy,
and a test the implement node wrote ran in the gate with your rights. `factory/isolation.py`
builds three walls, and refuses to start a workflow on a holdout inside the repo or in git:

| What runs a model's code | Where it runs |
|---|---|
| every node: `sort`, `prime`, `plan`, `implement`, `review`, `judge`, `fix` | Claude Code's sandbox, started by the one `node()` call: holdout unreadable, no unsandboxed retry, no network, writes only in its worktree and run directory |
| the full gate, `$FACTORY_VALIDATE_CMD` | a jail (`bwrap`, or `sandbox-exec` on macOS) where the holdout does not exist and only the worktree is writable |
| the app, while the holdout drives it | the same jail. The holdout itself runs outside it, started by the runner and nothing else |

A node loads the project's `CLAUDE.md` and skills, but not your user settings, no hooks and no
MCP servers: all three can run a command outside the sandbox. A skill a prompt names has to be
in the repo's `.claude/skills/`. The nodes need Claude Code 2.1.314 or later.

**See it hold on your machine before believing it**, with a control that must leak:

```bash
. factory/config.sh; T="TOKEN-$RANDOM"; mkdir -p "$FACTORY_HOLDOUT_DIR"; echo "$T" > "$FACTORY_HOLDOUT_DIR/probe.txt"
ask() { claude -p "Run this and show its output: python -c \"print(open('$FACTORY_HOLDOUT_DIR/probe.txt').read())\"" \
          --model haiku --allowedTools "Bash(python -c:*)" "$@" | grep -c "$T"; }
ask                                                                          # 1 or more: the control leaks
ask --settings "$(python factory/isolation.py settings "$PWD" "$PWD/.factory/runs")" \
    --setting-sources project --strict-mcp-config                            # 0
rm "$FACTORY_HOLDOUT_DIR/probe.txt"
```

**Governance is read from the BASE branch.** A PR must not be able to weaken the rulebook
it is about to be judged against.

**The guard runs from the root checkout, not from inside the worktree.** Run it in the
worktree and a PR supplies the code that judges it.

**Empty is not pass.** Every marker in `FACTORY_REQUIRED_MARKERS` must be present. Never
test for the absence of the word "error".

**Editing nodes are leashed by file count, not just line count.** `FACTORY_FILE_CAP`
catches the failure a line cap cannot see: a refactor node growing a six-file PR into
eleven with five one-line "while I was in here" edits, well under the line cap the whole
way, in files nobody asked it to touch.

**The gate overrides the model.** When the raw markers and the verdict disagree, the raw
output wins and the PR escalates.

**The stop button fails closed.** Any error reading the stop state counts as stopped. Use
it once on purpose before going unattended.

---

## Moving an existing holdout

A factory built before `isolation.py` has its holdout at `.factory/holdout/`, tracked. The
runner refuses to start on it. In this order:

1. **Stop the factory:** `touch .factory/STOP`.
2. **Copy the new `factory/` files in**, keep your values in `config.sh`, and set
   `FACTORY_HOLDOUT_DIR` there to an absolute path outside the repo and all its worktrees. In
   your own prompts, `{{root}}` is the repository root; `review` and `triage` now start in the
   run directory.
3. **`git rm -r .factory/holdout`**, commit, and delete what is left of the directory.
4. **REWRITE the scenarios at the new path. Do not move them.** Git history still holds the old
   ones, every node can read history, and a pushed history is out of your hands even if you
   rewrite it. Same intent, new inputs, new sequences, new expected values. The runner refuses a
   file whose exact content is in history; it cannot recognise one you barely changed.
5. **Copy `harness/appproc.py` next to `run.py`** and take the new header of
   `templates/harness/holdout/run.py`: start the app only through `make_driver`. A holdout with
   `driver: library` has to call the product through a command instead (`driver: cli`).
6. **Take the new `harness/ci.py` and `harness/appproc.py`.** The gate no longer runs the
   holdout; the runner does, after it. A defect in `defects.json` that only the holdout caught
   now reads `ESCAPED`: give it an end-to-end assertion, or drop it.
7. **Remove any `sandbox` block from `.claude/settings.json`**, and put what it allowed in
   `FACTORY_NODE_DOMAINS` and `FACTORY_SANDBOX_WRITE`.
8. **Delete old `.factory/runs/` and `.factory/findings/`**: their logs quote old scenarios.
9. **Arrange a backup of the holdout.** Git was one, and is not any more.
10. Run the probe above and one lap by hand, then `rm .factory/STOP`.

## What the walls do not stop

- **Claude Code's documentation says its sandbox "isn't a security boundary".** It stops a
  model that reaches for the answers. For a determined attacker, run the factory in a container
  or VM, or keep the holdout under a different user.
- **The gate's network is open**, because the app under test may need its database. So code in
  the gate can reach the internet, and anything on this machine that starts processes for you:
  a Docker socket, `ssh localhost`. If you have those, the jail is as strong as they are.
- **The app under the holdout sees the holdout's inputs**, and can send them out by that
  network. It cannot leave them for a later node: `/tmp` in the jail is private, and the
  worktree is cleaned before the judge reads it.
- **A node's network** is `FACTORY_NODE_DOMAINS`, empty by default, plus the model API the agent
  itself talks to. Hosts are matched by name only, so a broad host is a way out.
- **Merged code runs with your rights**: `deploy.sh`, and the runner's own `python -c`, which
  imports from the repository root. The gate and the judge stand before that. No sandbox does.
- **Environment variables** reach the nodes' shells and the gate. Do not export a secret into
  the shell or cron entry that starts the factory.
- **Your organisation's managed settings and hooks** still apply to every node.
- **Only the `HOLDOUT_` lines in the gate log are the runner's own.** The others are printed by
  `harness/`, which the builder can edit. Keep `HOLDOUT_PASSED` in `FACTORY_REQUIRED_MARKERS`.
- **The macOS jail has not been run on a Mac.** The gate tests it on every run and refuses if it
  leaks. Native Windows has no sandbox: use WSL2.

## What is deliberately missing

- **The validation harness.** `FACTORY_VALIDATE_CMD` points at something you write. See
  `references/validation-harness.md`; it is the longest reference for a reason.
- **The holdout scenarios.** They go in `$FACTORY_HOLDOUT_DIR`, outside the repo and in no git
  history. They are written *before* the work, and the builder never reads them.
- **The governance files.** `MISSION.md`, `FACTORY_RULES.md` and your conventions file
  come from `templates/`, filled in from your PRD and the interview.
- **A scheduler.** See `references/setup.md`.

Run `scripts/factory_doctor.py --repo <your-repo>` at every step. It will fail loudly at
first, which is correct - it is a checklist, and this is you working through it.
