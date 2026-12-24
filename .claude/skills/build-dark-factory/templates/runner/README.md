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
  holds.sh           what keeps a PR waiting for a human, asked by gate.sh and merge.sh alike
  guard.py           protected paths, size cap - fails CLOSED
  merge.sh           the merge. Code, never a model
  deploy.sh          poll, health-check, swap, rollback
  state.py           the transition table. Refuses illegal transitions
  gh_backend.py      GitHub issues + labels as state, with read-back verification
  isolation.py       the holdout's wall: each node's sandbox, and the jail the gate runs in
  jail.py            how that jail is built: from what goes in, not from what is hidden
  safegit.py, git.sh every git command the runner runs, so that none starts a node's program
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
bash factory/run-workflow.sh validate-pr <target> # ends at `passed`; below level 3 the merge is yours
bash factory/merge.sh <target>                    # or merge the PR on GitHub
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
throughput looks busy while going to zero. One exception: a PR of the factory's own that waits for *you*, at
level 1 an open one and at level 2 one that passed, does not stop new work until `FACTORY_MAX_OPEN_PRS` of them wait (3 unless you
set it). Then the log says so, and no new issue starts until you merge or close one. All of them are cut from
the same main, so the first merges can leave the others behind.

**Each node gets a fresh session.** Not a performance choice. A node that inherits the
previous node's context inherits its reasoning, and the entire holdout argument rests on
some nodes not having seen it.

**The holdout is outside the repo, and nothing a model wrote can read it.** A deny list on
the Read tool was not enough: `python -c` read past it, `git show` printed the tracked copy,
and a test the implement node wrote ran in the gate with your rights. `factory/isolation.py`
builds four walls, and refuses to start a workflow on a holdout inside the repo or in git:

| What runs a model's code | Where it runs |
|---|---|
| every node: `sort`, `prime`, `plan`, `implement`, `review`, `judge`, `fix` | Claude Code's sandbox, started by the one `node()` call: holdout unreadable, nothing of your home but the repository and what you name, no unsandboxed retry, no network, writes only in its worktree and run directory |
| the full gate, `$FACTORY_VALIDATE_CMD` | a jail (`bwrap`, or `sandbox-exec` on macOS) holding the system, the Python that runs the factory, and a copy of what is committed. No holdout, no home, no `.git`, no environment of yours, no network but its own loopback. Everything it can write is deleted when it ends |
| the app, while the holdout drives it | the same jail. The holdout itself runs outside it, started by the runner and nothing else |
| the runner's own `git`, on trees the nodes wrote | `factory/safegit.py`: see below |

A node loads the project's `CLAUDE.md` and skills, but not your user settings, no hooks and no
MCP servers: all three can run a command outside the sandbox. A skill a prompt names has to be
in the repo's `.claude/skills/`. The nodes need Claude Code 2.1.314 or later, and the runner asks
`FACTORY_AGENT` for its version, wrapper or not, and refuses to start without a clear answer. It
also refuses a project `.claude/settings.json` with a key that could loosen the sandbox or name a
program, such as `sandbox`, `env` or `apiKeyHelper`: keep those in `.claude/settings.local.json`,
which nodes do not load.

**The gate gets what you name, and a builder's test can read all of that.** A toolchain in your
home or under `/opt` goes in `FACTORY_GATE_READ`, which the nodes' shells see too, a variable in `FACTORY_GATE_ENV`, a build cache
in `FACTORY_SANDBOX_WRITE`, of which the gate gets a throwaway copy. A gate that calls `git` finds
no repository. `FACTORY_GATE_NETWORK=1` opens the network, and `config.sh` says what that gives
away. The gate runs on a fresh checkout, so a project that installs packages needs one of the
last two: a cache its package manager can use offline, or the network.

**The runner's git runs nothing a tree tells it to.** Git executes programs that its configuration
names, and a repository planted in a worktree brings a configuration: `git status` in the parent
ran a node's `core.fsmonitor`, as you, outside every sandbox. So every git command in `factory/`
goes through `safegit.py`. It refuses a worktree with a repository inside it, and a git
configuration that includes a file of the repository. It switches off hooks, `fsmonitor`, filters,
`textconv`, diff and merge drivers, pagers, signing and submodules. And it runs the command in a
jail like the gate's; only `fetch` and `push` run outside, from the root checkout. The price: the
runner does not use **Git LFS**, any other filter, or signed commits. The pre-flight names the filters
your attributes ask for (`GIT_FILTERS_OFF`), and a lap that changed a file whose filter is `required`, or
has `crypt` in its name, commits nothing and ends at `needs-human`: Git LFS sets `required`, so nodes
can work beside assets and not on them. A filter that a node asks for in a `.gitattributes` of its own is not looked
at there: that file is protected, so `guard.py` refuses the commit, and neither a new branch nor a fix is pushed.
Another filter that encrypts, such as `sops` or `age`, is recognised
only by `required`: set `filter.<name>.required` to true in your git configuration, or a node's new secret is
committed in plain text. A branch that adds a
submodule is refused by `guard.py`. A repository in a git-ignored directory ends the lap as well,
though git itself never looks there: a quick gate must not leave one in the worktree, as CMake's
`FetchContent` (`build/_deps/*/.git`) and SwiftPM (`.build/checkouts`) do. Point such a build
directory outside the tree, at one in `FACTORY_SANDBOX_WRITE`.

When git is refused altogether, or `FACTORY_AUTONOMY` is no level, nothing can be dispatched. You are told
that once through `FACTORY_NOTIFY_CMD`, not at every tick, and again if it comes back or the reason is another
one.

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
worktree and a PR supplies the code that judges it. Where the disk ignores case, as on a Mac, it reads the protected
names so too: `src/ClientSecretForm.tsx` is then a `*secret*`.

**A branch does not bring the factory's own state.** That is everything in `.factory/` (but for a `.gitkeep` or `.gitignore` in `.factory/runs/`), `.worktrees/` and `builds/`, the
factory's logs, the files that `FACTORY_STOP_FILE` and `FACTORY_E2E_FLOOR_FILE` name and, on the file backend, `issues/*.md`.
A PR whose commits add, change or delete one of these, or put a link in its place, is refused like one that touches a protected
file: it ends at `needs-human`, on GitHub closed as well, and the message names the file. If you meant it, merge it by hand.
What main has in git already, such as PR records you committed, refuses no PR, and neither does what the runner writes in
the root checkout. One exception: a branch may add an open decision to `.factory/decisions.md`. It may not change or drop a
line there, add a section, write below `Answered`, or add a line marked `Answer:` or `Decided:`. An answer in other words is
not noticed, so read what a PR adds there. If your project has a `builds/` of its own, take it off `OWN_STATE` in `guard.py` and
give `BUILDS` in `deploy.sh` another name.

A branch with which a file of `FACTORY_SECRET_FILES` is no longer git-ignored goes to `needs-human` as well: merged, it would
stop every lap at the pre-flight. So does one with whose `.gitignore` git would ignore a new file wherever there is one now, as
with a `*`: no later lap could add a file. One that ignores only some of them, such as `*.py`, is the judge's to notice.
A new file that is git-ignored is not in a lap's commit. The run's log names it: `NOT_COMMITTED git-ignored: logo.png`.

**Empty is not pass.** Every marker in `FACTORY_REQUIRED_MARKERS` must be present. Never
test for the absence of the word "error".

**Binary files have a cap of their own**, `FACTORY_BINARY_CAP_KB`, because they have no lines. Source
code with a NUL byte in it is refused: git calls it binary, so nobody would count its lines and the
judge would not see them. A file is source code by its extension, or when it starts with `#!` or did on the
base branch. So is any file that was text on the base branch and now gets a NUL byte. The price: a binary format
that happened to be pure text there, such as a PDF without a NUL, is refused as well, and a human changes it.
A new `.txt` file may have one, unless a tool acts on it by name (`CMakeLists.txt`, and any with `requirements` or
`constraints` in its path). Add the extensions of your language to `SOURCE` in `guard.py` if they
are missing. A repository that keeps UTF-16
sources has to convert them, or change them by hand, and so for video files named `.ts`: git shows the judge
neither. Making such a file executable, or moving it, is not a change to it.

**Editing nodes are leashed by file count, not just line count.** `FACTORY_FILE_CAP`
catches the failure a line cap cannot see: a refactor node growing a six-file PR into
eleven with five one-line "while I was in here" edits, well under the line cap the whole
way, in files nobody asked it to touch.

**The gate overrides the model.** When the raw markers and the verdict disagree, the raw
output wins and the PR escalates.

**A hold is a file, and it stays until a human removes it.** A PR that rests on a recorded
assumption or an uncalibrated threshold passes the gate and is not merged. `gate.sh` writes
`.factory/holds/<pr>.txt`, the assumption itself is in `.factory/assumptions/<issue>.txt`, and
`merge.sh` refuses while either is there and prints which. Merge the PR by hand, or `rm` them to let
the factory do it. That lets go of this one verdict: if the base branch has moved, the PR is validated again,
and a threshold that nobody has set holds it again. Nothing deletes an assumption for you: clear that directory out when you have
merged by hand, because a PR that names no issue is held while it holds any.

**Only the commit that was validated is merged.** `gate.sh` writes it to `.factory/validated/<pr>.txt`
when it approves, and the next validation removes that record when it starts. A PR whose branch moved
since, or fell behind the base, or that somebody marked `passed` with no record, goes back to the validator.
It does so twice in a row (once more for each `FACTORY_MAX_PARALLEL` above 1); the next time
it is parked at `needs-human` and you are told. A PR whose merge state GitHub has not worked out after half a minute
of asking stays `passed`, and the next tick asks again, with no new validation. That is counted in the same row, so
it ends at `needs-human` too. It is never merged on an unknown state, and until then new work and the other PRs that
passed wait; fixes and validations go on.
Any other result, `needs-human` included, starts the count again.

**One merge at a time.** `merge.sh` takes a lock before it reads anything, so with `FACTORY_MAX_PARALLEL`
above 1, or a run by hand beside a tick, a second merge waits for the first and then looks at what that one
left. The lock ends with the process that holds it, killed or not: there is no stale one to delete. After
`FACTORY_MERGE_WAIT_SECONDS` the one that waits gives up: its PR stays `passed` for the next tick, and you are told
once. A node that runs can lock that file as well, because reading it is enough. The lock is of this checkout; a
second clone that runs a factory on the same GitHub repository does not see it. On the file backend a merge is
also refused while anything is staged in the checkout, because it would go into the merge's commit, and while the
base branch cannot be checked out there, as when a killed git left its `index.lock`. The PRs stay
`passed`, you are told once, and nothing is merged until you have cleared it. The same goes for a merge that was
killed while it wrote its files: they are in the checkout, as the branch has them, or the last one cut off, and that PR
cannot be merged until you have run the commands that the log gives for it. It stays `passed` for two tries (more
with `FACTORY_MAX_PARALLEL`), in which new work and the other PRs that passed wait, and then goes to `needs-human`: the files
may be your own, and the same as the branch's by chance. A file with any other content, and any in `.factory/` or
`issues/`, parks the PR at once.

**`merge.sh` by hand reads `FACTORY_BACKEND`, `FACTORY_MAX_PARALLEL`, `FACTORY_MERGE_WAIT_SECONDS` and the three size caps
from `config.sh`**, and a variable you set for the command wins: `FACTORY_SIZE_CAP=900 bash factory/merge.sh <target>`. It
reads nothing else there.

**A rebase keeps what a person pushed.** `validate-pr` rebases the commit that is on origin, and pushes
only if origin still has that commit. If the branch has merge commits, it merges the base in instead,
because a rebase drops what was changed inside them. A push that fails twice ends the validation at `needs-human`, because
`merge.sh` merges what is on origin. A rule that forbids force pushes to `factory/*` does this to every
PR that falls behind.

**Which issue a PR is for is read off its branch.** `factory/issue-<n>` is the branch the runner cut,
and only that lets the factory change the issue's state. `Closes #<n>` in the body of a PR somebody
else opened tells the judge what to read the diff against, and nothing more. A PR from a fork is
escalated, not validated.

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
   rewrite it. Same intent, new inputs, new sequences, new expected values. The runner compares
   every scenario with what history holds and refuses one that is still mostly the same. It
   compares text, so it cannot tell that you wrote the old test in new words: that is on you.
5. **Copy `harness/appproc.py` next to `run.py`**, and give the scenarios you REWROTE in step 4
   the new header of `templates/harness/holdout/run.py`. The header alone changes nothing: old
   scenarios under it are the old scenarios. Start the app only through `make_driver`. A holdout with
   `driver: library` has to call the product through a command instead (`driver: cli`).
6. **Take the new `harness/ci.py` and `harness/appproc.py`.** The gate no longer runs the
   holdout; the runner does, after it. A defect in `defects.json` that only the holdout caught
   now reads `ESCAPED`: give it an end-to-end assertion, or drop it.
7. **Remove any `sandbox` block from `.claude/settings.json`**, and put what it allowed in
   `FACTORY_NODE_DOMAINS` and `FACTORY_SANDBOX_WRITE`. The runner names any other key it refuses.
8. **Say what your gate needs**, in the `FACTORY_GATE_` settings of `config.sh`. It used to see
   your whole disk, your environment and the network. Run it by hand until it is green:
   `. factory/config.sh; python factory/isolation.py gate . -- $FACTORY_VALIDATE_CMD`
9. **Delete old `.factory/runs/` and `.factory/findings/`**: their logs quote old scenarios.
10. **Arrange a backup of the holdout.** Git was one, and is not any more.
11. Run the probe above and one lap by hand, then `rm .factory/STOP`.

From then on every workflow logs `HOLDOUT_HISTORY`, because the old scenarios are still in git and
every node can read them. Nothing here rewrites your history, and rewriting one that was pushed
does not take it back.

## What the walls do not stop

- **Claude Code's documentation says its sandbox "isn't a security boundary".** It stops a
  model that reaches for the answers. For a determined attacker, run the factory in a container
  or VM, or keep the holdout under a different user.
- **A node's file tools can read most of your home.** Its shell sees none of it but the repository
  and what you name. `Read`, `Grep` and `Glob` do not run in the sandbox, and a rule against the
  whole home would close a repository inside it. So they are refused the usual places for credentials
  and shell history, the `CREDENTIALS` list in `isolation.py`, and nothing else: a key in
  `~/notes.txt` or `~/work/other-repo/.env` can be read, and pushed. Add your own places to that
  list, or run the factory as a user whose home holds only the factory.
- **Outside the home a node reads what you can read**: `/etc`, other disks, another user's open
  files, a credential kept elsewhere. In the repository it reads `.git/config`, so keep no token in a
  remote's URL, and whatever git ignores, except the files `FACTORY_SECRET_FILES` names: add yours. The pre-flight
  logs what looks like one and is not named, by file name only, as `SECRETS_READABLE`.
- **Your home under a second name is not recognised**: a bind mount, or a snapshot of the disk it is
  on, shows a node the credentials and the holdout in it. Links are followed, mounts are not.
- **An agent wrapper must not use `npx`**: it starts in the worktree, and `npx claude` prefers a
  `node_modules/.bin/claude` that a node put there.
- **What you name in a `FACTORY_GATE_` setting is given away**, to code no human has read. With
  `FACTORY_GATE_NETWORK=1` that is the internet, your network, and every service on this machine
  that asks for no password.
- **The app under the holdout sees the holdout's inputs.** With the network closed it has nowhere
  to take them: it runs on a copy, in a folder no node can read, deleted when the gate ends. With
  the network open it can send them out, or store them where a later node finds them.
- **The files of the system are readable in the gate**: `/usr`, and the parts of `/etc` that
  `jail.py` lists. Do not keep a secret there.
- **A node's network** is `FACTORY_NODE_DOMAINS`, empty by default, plus the model API the agent
  itself talks to. Hosts are matched by name only, so a broad host is a way out.
- **Merged code runs with your rights**: `deploy.sh`, and the runner's own `python -c`, which
  imports from the repository root. The gate and the judge stand before that. No sandbox does.
- **Environment variables** reach the nodes' shells, though not the gate. Do not export a secret
  into the shell or cron entry that starts the factory. Of `PATH`, `PYTHONPATH` and
  `LD_LIBRARY_PATH` only the absolute entries are kept, because a relative or empty one means the
  tree a node wrote. If your gate needs `PYTHONPATH=src`, set it in `harness/ci.py`.
- **A build cache in `FACTORY_SANDBOX_WRITE` is the real one for a node's shell.** What a node puts
  there, your own builds use later. The runner refuses one that overlaps what the runner itself runs
  or loads, but it cannot know what a program of yours loads: a wrapper round the agent, or
  `FACTORY_NOTIFY_CMD`, is read for the paths it names and no further.
- **A lap knows the `PATH` of its own shell, and for the others it goes by what is usual.** It refuses a
  cache that holds one of the places where tools put commands in a home (`COMMANDS` in `isolation.py`), or
  what a line about `PATH` in your shells' startup files names, or a file those load, also by way of a variable
  that one of those files sets. If none sets it, a cache is refused when it holds what the line names after the
  variable: write the path out there, or name another cache. Read are `$NAME`, `${NAME}`, `${NAME:-default}` and, where one
  of the files sets it, `${NAME%/}`, with an absolute path in one word as the value. Not read: a variable for a later part
  of a path (`~/.cache/$T`), `${NAME%/*}` and its like, a list of values, a chain of more than five variables. A directory that only the output of a command or another
  program's settings name is not found: do not name one as a cache. A pnpm store or uv cache is refused when a file
  in it is, by a hard link, also one of the commands pnpm installed for you, a module of the Python that runs the
  factory, a file the runner starts, such as the agent, a file of uv's tools or of the virtual environment the agent is
  in, or a command in one of those places or on your `PATH`, such as `gh`: use one of its own (`store-dir`, `UV_CACHE_DIR`).
  Other places that share files with a cache are not looked at: your other virtual environments and projects, and the
  modules beside an agent that is in neither.
- **`gh` calls git itself**, from the root checkout, with the same switches but outside the jail.
- **Your organisation's managed settings and hooks** still apply to every node.
- **Only the guard's lines and the `HOLDOUT_` lines in the gate log are the runner's own.** The
  others are printed by `harness/`. A branch may not edit that, but the code under test can print
  into the same log when the harness runs it in its own process, as `driver: library` does.
  `gate.sh` refuses a log with two values for one count, and a run whose
  `RUNNER_GATE_EXIT=` line, which only the runner can write, is not 0. A forged
  marker for a check that never ran is what the holdout and the mutations are for. Add
  `HOLDOUT_PASSED` to `FACTORY_REQUIRED_MARKERS` once you have a holdout: the shipped list does not
  have it, and until it does, a gate that found no holdout is green.
- **The macOS jail is weaker, and has not been run on a Mac.** `sandbox-exec` cannot give the gate
  a loopback of its own, so with the network closed the gate still reaches every service on this
  machine's `localhost`; and it hides your home and the holdout, not the rest of the disk. The
  gate tests it on every run and refuses if it leaks. Native Windows has no sandbox: use WSL2.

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
