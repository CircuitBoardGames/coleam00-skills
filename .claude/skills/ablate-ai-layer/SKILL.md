---
name: ablate-ai-layer
description: Measure whether a repository's AI instructions still earn their place, by running the same real task many times with the layer intact and with it stripped, then grading every rule against what actually changed. Runs both arms itself in throwaway git worktrees and never touches the working tree. Agent-agnostic across CLAUDE.md, AGENTS.md, .claude/, .agents/, .cursor/rules, .clinerules, .windsurfrules and copilot-instructions. Use when the user wants to prune, audit, clean up, shrink or "delete" their CLAUDE.md, AGENTS.md, cursor rules, agent instructions or AI layer; when they ask whether their rules are still needed, whether their context is bloated, or what to cut; or when they mention ablating, ablation, or testing their agent without its instructions.
---

# Ablate the AI layer

Model upgrades quietly retire instructions. A rule written to work around a weaker
model becomes dead weight that competes for attention with the rules that still
matter. Reading the file will not tell you which is which. Only an experiment will.

**You run the experiment. The user picks the task and approves the conclusion.**
Do not hand the user a list of commands to run; the script drives both arms.

## What makes the result trustworthy

- **Both arms, many runs each.** A stripped agent does not visibly fail, so a single
  run has nothing to compare against and "seems fine" becomes "delete something
  load-bearing". Two runs of the *same* arm can also differ more than the two arms
  differ, so one pair per arm is the floor, not the target.
- **Nothing is moved aside.** Every run happens in a one-commit snapshot of HEAD
  in a temp directory, outside the repo, and deleted afterwards. The snapshot has no
  history and no refs, so a stripped arm cannot read its layer back with `git show`.
  The user's working tree is never modified, so there is no restore step to forget.
- **Only the always-loaded set is stripped by default.** Skills, subagents and
  path-scoped rules cost nothing until they fire, so deleting them buys back no
  context. Hooks and permissions are never touched: they run as code and spend no
  attention.

---

## Step 1. Map the layer

```bash
python <skill>/scripts/map_layer.py [repo_root]
```

Read-only. Sorts every artifact into always-loaded, on-demand, and enforcement, and
prints what the always-loaded set costs on every session before the user types
anything. Show them that number.

If nothing is found, say so and stop. There is nothing to test.

## Step 2. Get the probe task

**This is the one thing you must not decide for the user.** The task determines
whether the experiment can detect anything at all.

A good probe task is real work they would do anyway, touches code where house
conventions plausibly apply, and adds something that has to be wired in: a test, an
endpoint, a migration, a command.

A bad one is a typo, a rename, or any one-line fix. It is fully derivable, both arms
will match, and the user will wrongly conclude their whole layer is worthless. Say
that out loud if they offer one, and ask for something with conventions at stake.

Write the agreed task verbatim to a file. Every run reuses it byte for byte.

## Step 3. Show the plan and get approval

Report before spending anything: how many runs, which model, roughly what it will
cost, and that the working tree will not be touched.

```bash
python <skill>/scripts/run_ablation.py <repo> --task-file <task.md> --dry-run
```

The dry run also surfaces two things worth pausing on:

- **A dirty working tree.** Worktrees are built from HEAD, so uncommitted edits are
  not under test. Offer to commit or stash first.
- **A build-dependency warning.** Some repos import their own AI layer as source. A
  CLI that reads its skill markdown at build time breaks the moment those files go
  missing, and the user will read a compile error as an agent regression. Keep
  `--scope always` if this warns.

## Step 4. Run it

```bash
python <skill>/scripts/run_ablation.py <repo> --task-file <task.md> --runs 2
```

This is the whole experiment. It builds a fresh worktree per run, strips the layer
in the stripped arm, runs the same prompt in each, captures every diff, cleans up
every worktree, and writes results to `.ablation/<timestamp>/`, kept out of `git status` through
the repo-local `.git/info/exclude` (never an edit to the tracked `.gitignore`).

**Every Claude arm refuses peer messages and writes memory to a scratch copy.** The runner always passes `crossSessionInbound: refuse`: every `claude` process binds a peer socket that `--no-hooks` does not touch, and a message can land mid-run. It also passes `autoMemoryDirectory`, pointing at a per-run copy of the repo's real memory directory, so both arms load the same `MEMORY.md` and neither can write to the real one. After each run it counts peer messages in the run's transcript. A run with any is marked `CONTAMINATED` and not ok. Discard it.

**Hooks run in both arms by default.** If any hook acts on the world rather than only guarding the
session (merges, deploys, notifies, spends), pass `--no-hooks`: it disables every hook in both arms.
That also removes context a hook injects, so the report must say hook-delivered rules were not under test.
A `--variant-patch` that changes nothing but hooks in `.claude/settings.json` or `.claude/settings.local.json` would test
nothing then, and is refused. One that changes only a script that a hook calls, or a file that the settings file links to,
tests nothing either, and is not noticed: use `--hooks-only` for hook text.

**What of the target repo can still start a command when its hooks are off.** That is `--no-hooks`, `--strip-surface caches`, `--stripped-plugin` and `--hooks-only`. From the Claude Code documentation (`permissions`, "What runs before you trust a folder"; `settings-reference`; `skills`; `permission-modes`; `mcp`), not measured here. `claude -p` never shows the trust dialog, and every run is in a folder nobody has trusted.
- **`.mcp.json`: closed.** `claude -p` connects the servers it names without asking, which starts their commands, and `disableAllHooks` does not cover them. All four modes leave the file out of both arms' trees (the plan says so, and `removed` of each run in `summary.json`), and refuse a `--variant-patch` that touches it or the file it links to. **So in all four modes neither arm has the repo's MCP tools: grade every rule that names one of them `n/a`, and name those rules in the report as not under test.** Both arms break such a rule, which otherwise reads as "ignored even when loaded" and gets a good rule deleted. MCP servers from the user's own configuration, from a `--stripped-plugin`, and under `--no-hooks` from an installed plugin that the project's `enabledPlugins` turns on, still start.
- **Hooks in a tracked agent's frontmatter, and its inline `mcpServers`: do not run** in a folder that was never trusted.
- **Hooks in a tracked skill's frontmatter: can run** once the agent invokes that skill, in `--strip-surface caches` and `--stripped-plugin`, in both arms. `--no-hooks` turns off project hooks; the documentation does not name a skill's hooks there.
- **`` !`command` `` lines in a tracked skill or custom command: can run in every mode**, `--no-hooks` included, when it is invoked and the permission check allows the command. Any allow rule does that: the skill's own `allowed-tools`, the user's settings, or `--allowed-tools` given to this script. Built-in read-only commands (`cat`, `grep`) and the file commands that `acceptEdits` approves (`rm`, `mv`, `sed`), which every run uses, need no rule inside the working directory. The setting `"disableSkillShellExecution": true` replaces each such command in user, project and plugin skills and custom commands with a placeholder. This script does not set it, because that would change the layer under test in both arms. All of this was read, not measured. The documentation does not say whether a project's skills load at all under `--hooks-only`.
- **`env` and helper commands such as `apiKeyHelper` in the project's settings: used under `--no-hooks`**, which leaves those files in place. The other modes drop or do not load them.

So these modes keep out most of what starts by itself, not what a hostile repo can do. For a repo you do not trust, run the whole experiment in a container or as a user with nothing to lose.

**To ablate an always-loaded surface that lives OUTSIDE the repo, use `--strip-surface`** with any of `user-claude-md` (`~/.claude/CLAUDE.md`), `memory` (`MEMORY.md`) and `caches` (text that project SessionStart hooks inject; `--cache-hook-match` picks the hooks, default `cache-inject`). The repo layer stays whole in both arms, and only the named surfaces are missing from the second.
- `user-claude-md` passes `claudeMdExcludes` to that arm.
- `memory` removes `MEMORY.md` from that arm's scratch memory copy.
- `caches` snapshots the matching hooks' output once. **That runs shell commands from the target repo's `.claude/settings.json` as the operator**, so without `--run-cache-hooks` the script lists them, runs nothing and exits 2 (`--dry-run` lists them too). A command is listed as quoted pieces, one to a line, each behind a `|`: whatever stands behind a `|` is the hook's text, never the script's own. Show the user the exact commands, and pass `--run-cache-hooks` only once they approve them. The flag accepts whatever the file holds at that run, so list them again if it may have changed. The flag covers this mode only: **every other mode runs the target's project hooks with the operator's full environment unless `--no-hooks` is given** (`--hooks-only` and `--stripped-plugin` also keep them off). The commands get `PATH`, `HOME`, the locale and a few more variables, never the rest of the environment, so a hook that needs another one fails or prints something else: read the snapshots in `cache-snapshots/`. Bytes in the output that are not UTF-8 become replacement characters there, and so in every run. A hook that takes more than 120 s, or starts a program that keeps its output open for that long, ends the script with exit 2 before any session starts. They can still read every file the operator can. Each arm's `.claude/settings.json` is rewritten and a tracked `.claude/settings.local.json` is removed: the control arm replays the snapshots, the stripped arm gets no hooks, and both lose every other hook and plugin those two files name. `--strip-cache TEXT` (repeatable) strips only the cache hooks whose command contains TEXT, so the stripped arm keeps replaying the others. A TEXT that matches none is an error.

**The stripped arm can also get a REPLACEMENT for what it loses:**
- `--variant-patch PATCH` applies a patch to that arm only, e.g. the rules a removed `MEMORY.md` moved to. The patch becomes part of the arm's base commit, so it is never in the arm's diff, even when it adds files. With `--strip-surface caches` or `--stripped-plugin` both arms' settings files are replaced, so a patch that touches `.claude/settings.json` or `.claude/settings.local.json`, or a file one of them links to, is refused: take that file out of the patch.
- `--stripped-plugin NAME` enables only that plugin in that arm, e.g. `hindsight-memory@hindsight` standing in for a cache. It forces the settings rewrite in both arms, so no other project hook or plugin runs in either.
- `--stripped-env KEY=VALUE` (repeatable) sets environment for that arm only. Use it to point the plugin at an isolated copy of its backend (`HINDSIGHT_API_URL=http://127.0.0.1:<port>`), never at the live one.

It refuses `--no-hooks` and `--hooks-only`. Measured on Opus (claude 2.1.280) and end to end: `AGENTS.md` loads in both arms, and each surface is present in one arm and absent in the other.

**`--hooks-only` stops the project's `AGENTS.md`/`CLAUDE.md` loading in BOTH arms.** `--setting-sources user` drops project instructions along with project settings (measured on Opus, claude 2.1.280). Use it only when the instruction files are not part of what you are comparing.

**To test hook TEXT, not the layer, use `--hooks-only FILE --variant-patch PATCH`.** `--hooks-only`
runs only the hooks in that settings file, in both arms. Project and local settings, and the plugins
they enable, are not loaded, so the guards under test fire and the side-effecting hooks do not.
User-level hooks still run. `--variant-patch` leaves the layer whole in the second arm and applies
the patch instead (a shortened message, a reworded rule), so the two arms differ by exactly that edit.
Both arms get their hooks from FILE as it stands, so patch the scripts those hooks call: a patch to FILE or the
project's `.claude/settings.json` or `.claude/settings.local.json` would test nothing and is refused.
Patch only files the task has no reason to edit: the patch itself is never in the captured diff, but
the agent's own edit to a patched file is, in the second arm on top of the patched text.

**Under `-p`, `acceptEdits` approves edits and filesystem commands only**: every other Bash call is a
prompt nobody answers, so no arm can run the test it wrote, and a rule about verifying work cannot be
exercised. Pass the commands the task needs with `--allowed-tools`, e.g.
`--allowed-tools 'Bash(python3 -m pytest:*)' 'Bash(sh -n:*)'`, rather than bypassing permissions.

Useful flags: `--runs 3` when the user intends to act on the result, `--scope all`
to test the harder claim that skills and subagents have expired too, `--model`,
`--jobs` for concurrency, `--runner` for a non-Claude agent that reads a prompt on
stdin.

If an arm produced nothing usable, stop. An empty arm is a broken experiment, not a
finding. Re-run before drawing anything from it.

## Step 5. Grade

Read `references/comparison.md` before analysing. It is the rubric, and it contains
the two things that make the difference between a real result and a confident wrong
one: grade **per rule** rather than diffing the arms against each other, and grade
**blind** to which arm a diff came from.

The short version:

1. Turn the always-loaded files into a numbered checklist of testable claims. Mark
   anything unfalsifiable ("write clean code") as exactly that.
2. Judge every run's diff against every claim: `followed`, `violated`, or `n/a`. A rule about
   an MCP tool is `n/a` unless the control arm had the tool and was allowed to call it: `.mcp.json`
   is committed and the plan did not leave it out, and `--allowed-tools 'mcp__<server>__*'` or an
   allow rule in your user settings covers it. The repo's own allow rules do not count in a run's
   folder, which nobody trusted (by the documentation, not measured).
3. Only then join verdicts back to arms and read the pattern.

## Step 6. Report

Give the user a table, one row per rule, sorted so the actionable rows are first:

| Pattern across runs | Verdict | Action |
|---|---|---|
| control follows, stripped violates | load-bearing | keep, rewrite shorter |
| both arms follow | model does this anyway | delete |
| both arms violate | ignored even when loaded | make it a hook or test, or delete |
| never applicable | **untested** | keep, no evidence either way |
| inconsistent within an arm | noise | more runs or a better task |

Keep "untested" visually separate from "no difference". They look identical in the
data and mean opposite things, and merging them is how a rule that protects a case
this task never touched gets deleted.

## Step 7. Apply, with the user's approval

Never edit the rules file unattended. Propose the edit, show the diff, wait.

Re-add or keep one line at a time, only for rules with observed evidence, and prefer
a test, then a hook, then an on-demand instruction, and only then an always-loaded
line. Finish by re-running `map_layer.py` so the new always-loaded total sits next to
the old one.

---

## Honest framing to give the user

- **One probe task is a data point, not a verdict.** Encourage a second task on a
  different part of the codebase before deleting anything large.
- **A null result is a real result.** If the arms match, that part of the layer has
  genuinely expired and can go.
- **The reverse is also true.** Do not let one clean run justify deleting rules for
  cases this task never exercised: security, compliance, release procedure.
- **Existing code substitutes for the rules file.** A stripped run copies
  conventions from neighbouring code when there is a neighbour to copy. The same
  rule can hold in an edited file and break in a new one. Weight new-file evidence
  more heavily and say which kind each verdict rests on.
- **Cheaper and smaller models lean on instructions more than frontier models do.**
  A layer that looks redundant under a frontier model may still be carrying a
  cheaper one. If the team runs a mix, ablate against the weakest model in use.

## Resources

- `scripts/map_layer.py`: read-only inventory of the layer, agent-agnostic.
- `scripts/run_ablation.py`: runs both arms and collects the diffs. `--help` lists
  every flag. Never read either script into context; only their output.
- `references/comparison.md`: the grading rubric. Read it before Step 5.
