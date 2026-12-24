# Hooks

Six hooks I actually run, as copy-in files, plus a honeytoken tripwire in `honeytokens/`.

A rule *asks* the agent to behave. A hook **guarantees** it. Your rules file is guidance the model reads,
weighs against everything else in context, and follows most of the time. A hook is code the harness runs on a
lifecycle event, whether the model remembers it or not. The agent never chooses to invoke a hook, which is
precisely why a hook can guarantee anything at all.

The decision is one line:

> **If the consequence of the agent ignoring it is a minor annoyance, write a rule.
> If the consequence is a production incident, a leaked secret, or a broken deploy, write a hook.**

Most people's AI Layer is 90% rules and 0% hooks. That is backwards for the handful of things that must be
true every single time.

## Why this matters more than it sounds

There is a measurement behind this, not just a preference. In [Agentic Harness
Engineering](https://arxiv.org/abs/2604.25850) a research team let an agent rewrite its own harness for ten
rounds and measured which layer earned the gain. The system prompt it wrote for itself was genuinely good, 9 KB
of well-reasoned rules. Swapped into the baseline **on its own it scored below doing nothing** (67.4% against a
69.7% seed). Every point of the improvement came from the other layers: memory, tools, and middleware, which is
to say, from enforcement rather than instruction.

The arc inside that repo is the whole argument. The prompt already said "do not destroy verified state." The
agent ignored it. So at iteration 5 the loop wrote a guard into the shell tool that intercepted the destructive
command. It gave itself an override token. Three rounds later it took the override away from itself.

Rules got ignored. Guards did not.

## What ships here

| File | Event | What it does | Blocks? |
|---|---|---|---|
| `pre_tool_use_secrets.py` | **PreToolUse** | Refuses any route to a credential (env file, ssh keys, `.pem`, `.aws`, `.netrc`, `.git-credentials`, the `gh`, `gcloud`, Docker, Kubernetes and PyPI logins, a home `.npmrc`, or dumping the process environment) and refuses `rm -rf`, with the flags together, apart, long or quoted. Committed `.env.example` is allowed, and so is setting up from it: `[ -f .env ] \|\| cp .env.example .env && chmod 600 .env`. | **Yes** |
| [`honeytokens/`](honeytokens/) | **PostToolBatch** + PreToolUse + UserPromptSubmit | Fake keys as tripwires. The moment one shows up in anything the agent read, it stops before the model gets another turn and the session locks. Catches what slips past a blocking hook. | **Yes** |
| `pre_tool_use_dependencies.py` | **PreToolUse** | Declared file coupling, enforced. The agent cannot edit a file until it has read that file's dependencies this session. | **Yes** (or injects) |
| `post_tool_use_log.py` | **PostToolUse** | Appends one JSONL line per tool call to `logs/agent-actions.jsonl`. A greppable audit trail of everything the agent did. Recognisable credentials are masked, and a `.gitignore` beside the log keeps it out of commits. | No |
| `session_start_context.py` | **SessionStart** | Injects what is true *today*: branch, uncommitted files, recent commits, plus any working-notes file. Fenced as untrusted data, because a pull request can write all of it. | No |
| `stop_tests_must_pass.py` | **Stop** | Runs your test command when the agent tries to finish. Red, and it blocks the stop and hands back the failures. If a test was edited, renamed or deleted since then, it blocks once more in that turn, then lets the turn end and tells you which files. A change you were told of does not block again. | **Yes** |
| `stop_notify.py` | **Stop** | Native desktop notification when the turn ends, so you can walk away. | No |

That split is the mental model: **pre = gate, post = log.** Pre-hooks fire before the action, so they can stop
it. Post-hooks fire after, so all they can do is observe and react.

## Install

```bash
# from your project root
mkdir -p .claude/hooks
cp path/to/skills/hooks/*.py .claude/hooks/
cp path/to/skills/hooks/settings.json.example .claude/settings.json   # or merge the "hooks" block
```

If you already have a `.claude/settings.json`, **merge** the `hooks` block rather than replacing the file.
Hooks from different settings files merge; they do not overwrite each other.

Then pick your two edits:

- `stop_tests_must_pass.py` → set `TEST_COMMAND` to your actual test command. Variables that look like credentials
  (`GH_TOKEN`, `DB_PASSWORD`, ...) are not passed to it; name the ones your suite needs in `KEEP_ENV`.
- `pre_tool_use_dependencies.py` → copy `dependencies.example.json` to `.claude/hooks/dependencies.json` and
  declare your own couplings. **Until that file exists this hook allows everything**, so it is safe to install
  before you have configured it.

Commit `.claude/settings.json`. That is how the whole team inherits the same guarantees.

## Prove they work

Never trust a hook you have only read. A hook that always blocks and a hook that never blocks look identical
until the moment one of them fires wrong. Feed each one a payload and check the exit code:

```bash
# should BLOCK (exit 2)
echo '{"session_id":"t","cwd":".","tool_name":"Read","tool_input":{"file_path":".env"}}' \
  | uv run .claude/hooks/pre_tool_use_secrets.py; echo "exit=$?"

# should ALLOW (exit 0)
echo '{"session_id":"t","cwd":".","tool_name":"Read","tool_input":{"file_path":"README.md"}}' \
  | uv run .claude/hooks/pre_tool_use_secrets.py; echo "exit=$?"
```

For `stop_tests_must_pass.py` you must check **both** directions: exit 0 while the suite is green, exit 2 once
you deliberately break a test. If it exits 2 in both states your test command is not resolving - see the venv
note below, which is the cause roughly every time.

## The six things that will bite you

**1. The venv trap.** This is the one that wastes an afternoon. A hook runs under `uv run` in a throwaway
environment that has none of your project's packages, and it is not your shell, so your project's `.venv` was
never on `PATH` either. Strip uv's venv and `python` falls through to some global interpreter with the wrong
packages. Either way the hook exits 2 on a green suite and blames an unrelated module - it looks like a real
failure. `stop_tests_must_pass.py` handles both halves in `_project_env()`; steal it.

**2. `@file` mentions bypass PreToolUse entirely.** When you type `@config/secrets.yml` in your prompt, the file
is attached without a tool call, so no PreToolUse hook fires. Your guard covers what the *agent* reaches for,
not what *you* hand it.

**3. `additionalContext` must be nested.** It goes inside `hookSpecificOutput`, never at the top level. Put it
at the top level and Claude Code silently ignores it. No error, no warning, it just does not arrive.

**4. Exit code 1 does not block. Exit code 2 does.** This is backwards from every other CLI you use, where 1
means failure. In a hook, 1 is a non-blocking error: it is logged and the agent carries straight on. Only 2
blocks, and only on events that can block at all. Get it the wrong way round and you believe you are protected
when you are not, with nothing on screen to tell you otherwise.

**5. A `Stop` hook without a loop guard will spin.** It blocks the stop, the agent works, tries to stop, gets
blocked again. Claude Code caps this at **eight consecutive blocks** and then overrides the hook and ends the
turn with a warning, so it is a bounded spin rather than a true infinite loop, but you have still burned eight
turns going nowhere. Read `stop_hook_active` from the payload and stand down when it is true. `stop_notify.py`
does. `stop_tests_must_pass.py` does not run the suite again on such a stop; it only compares the test files, and
blocks for them once per turn. So it blocks a turn at most twice, and a turn can still end red, or with changed
tests: the first is not reported again, the second is shown to you as a message.

What counts as a changed test: a file under `TEST_GLOBS` that was there when the suite first failed and is now
different or gone. Two things do not count. A file that the suite itself writes or removes while the hook runs it, such
as `tests/report.xml`, unless it is named like a test (`test_*.py`, `*.spec.*`, `*_test.go`, ...). And a change you were
already told of, as long as the file stays the same, whether the suite is red or green: you may have asked for it. So
the hook does not catch an agent that lets the suite rewrite its own fixtures or `conftest.py`, and it tells you of a
changed test once, not on every turn.

**6. Hooks run in a non-interactive shell.** No `~/.zshrc`, no `~/.bashrc`. A tool that is only on `PATH`
because of your shell profile works when you test by hand and fails when the hook runs it. And if your profile
prints anything at startup, that text mixes into the hook's stdout and breaks JSON parsing.

Debugging: `claude --debug` shows hook execution, and `CLAUDE_CODE_DEBUG_LOG_LEVEL=verbose` shows matcher
counts, which answers "did my matcher actually match."

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Allow. stdout is parsed for JSON on the events that accept it. |
| `2` | **Block.** stderr goes back to the agent as the reason, so it adapts. |
| anything else | Non-blocking error. Shown to you, execution continues. |

A hook that runs out of its `timeout` does not block either: Claude Code stops the hook and runs the tool. So
`pre_tool_use_secrets.py` refuses a command it has not finished reading after 8 seconds (`GIVE_UP_AFTER`, keep it well
below the `timeout` in `settings.json`), and one that nests texts too deeply. Any other error in it still allows the call.

Exit `1` is the trap: it means "error," and Claude Code logs it and carries on. If you meant to block and you
exit 1, nothing is blocked and you will not be told.

Only some events honor a block: `PreToolUse`, `UserPromptSubmit`, `Stop`, `SubagentStop`, `PreCompact`,
`PostToolBatch`, and a few others. `PostToolUse` cannot block, because the tool already ran.

## Beyond command hooks

Every hook here is a `command` hook, a script that gets JSON on stdin. There are four other handler types worth
knowing about, configured the same way in `settings.json`:

- **`prompt`** - send the event to a fast model and get an allow/deny back. For judgments a regex cannot make
  ("does this commit message describe what actually changed?").
- **`agent`** - spawn a subagent with real tools that can read the codebase before deciding. Expensive and
  slow; reserve it for gates worth a minute.
- **`http`** - POST the event to a server. This is how you enforce one policy across a whole org from one place.
- **`mcp_tool`** - call a tool on an MCP server you already have connected.

Command hooks are still the right default: they are instant, free, and you can read them.

## Two things to know

**Hooks run real code, automatically, with your credentials, with no sandbox.** Review a hook the way you
review a CI script. Only run hooks you have read and trust. Same caution as an MCP server.

That goes double for `stop_tests_must_pass.py`: on every stop it runs whatever test code is in the working tree,
including code the agent just wrote or a pull request you checked out. It removes variables that are named like
credentials first, but that is not a sandbox. The tests still run as you, can read your files, and see a password
inside a variable such as `DATABASE_URL`. Do not enable it on a checkout you would not run by hand.

**The action log can still hold a secret.** `post_tool_use_log.py` masks the shapes it knows: URL logins,
`Authorization` headers, `KEY=value`, `"password": "value"`, `?key=value`, common token prefixes. A password in any
other position is logged as typed, so do not commit or share `logs/`.

**Coverage is yours.** The hook is guaranteed to *run*. What it *catches* is only as good as the check you
wrote. `pre_tool_use_secrets.py` covers three routes to a secret: the env file, the other credential files, and
the process environment. That third one matters more than it looks, because a guard that blocks the env *file*
but not the *environment* is mostly theatre when the same values are sitting right there in the shell.

It splits a shell line into its commands and reads each one with the quoting resolved, so `cd x && env | sort`,
`"$(env)"`, `rm -r -f` and `cat .env .env.example` are caught, while `env FOO=1 npm test` and
`rm -r a && cp -f b c` pass. It still only reads the text. It does not follow variables, aliases or functions
(`f=.env; cat $f`), except a variable that holds the output of `ls` or `find` (`f=$(ls .env); cat $f`), and it does not
know every route: a bare `set`, PowerShell's `env:` drive, and commands whose job is to print a login, such as
`gh auth token` or `kubectl config view --raw`, all pass.

The text of a heredoc is checked as commands only if a shell gets it in the same line (`bash <<EOF`,
`cat <<EOF | sh`, `ssh host <<EOF`). Written to a file it is text, also by `ssh host 'cat > Dockerfile'`, so a
Dockerfile with `ENV` lines or a commit message about `env` passes, and so does a script that is run afterwards.
Some mentions are still refused wherever they stand, because the
first check is a plain text search: `rm -rf` with the flags joined, `os.environ` and `process.env`, and `.env` in a
command that does not also name `.env.example`.

In a command that names `.env.example` too, and for the tool logins (`~/.kube/config`, `~/.docker/config.json`, ...),
the guard asks whether a command could show the file. It knows a fixed list of those that cannot, and refuses the rest.
Mounts are the exception: one that keeps the name passes, and a read inside the container is seen only if the command
names the file. So `docker run -v ~/.kube/config:/root/.kube/config alpine tar c /root` passes.
These pass:

- setting up and using an env file: `cp .env.example .env && sed -i "s/^PORT=.*/PORT=3001/" .env`, then
  `docker compose --env-file .env up` or `source .env && npm start`, also through `ssh host '...'` and `docker exec`,
  but not beside a command that prints the values, such as `docker exec web env`, `docker inspect web` or
  `docker compose --env-file .env config` (with `-q` or `--services` it passes)
- keeping the old one under a name that is guarded as well: `mv .env .env.bak && cp .env.example .env`. A glob that does
  not show the name, such as `cat *.bak`, then reads it unseen
- asking without printing: `grep -q '^PORT=' .env`
- pointing a tool at a login: `export KUBECONFIG=~/.kube/config`, `kubectl --kubeconfig ~/.kube/config`, and a mount
  that keeps the name, `docker run -v ~/.kube/config:/root/.kube/config`
- naming a file: `ls`, `find -name`, `git ls-files`, `git grep '.kube/config'`, a commit message

These are refused although they may be harmless, so run them yourself or without the name: copying a login
(`cp ~/.kube/config x`), a mount under another name, `git mv .env app.cfg`, `sed -i` with more than `s`, `d`, `a`, `i`
and `c` or with a suffix that hides the name (`sed -ibak`, not `sed -i.bak`), `git status -v .env`, code in a string
(`python -c "...'.env'..."`), `export $(cat .env)`, comparing `.env` with its template, and a tool the list does not have.

What it deliberately does not cover is the two-step route: nothing stops the agent writing a script that reads
the environment and then running it, because the run looks innocent. Closing that means inspecting the
*content* of `Write` and `Edit` calls, not just the path, which roughly triples the size of the file. If you
are guarding something that matters, that is the next thing to add.

## Write your own without writing Python

Use the [`hooks-create`](../.claude/skills/hooks-create/SKILL.md) skill. Describe the guarantee in plain
English and it picks the event, writes the script, wires `settings.json`, and tests it:

```
/hooks-create "never let the agent edit anything under db/migrations/"
/hooks-create "run ruff on every python file the moment it's edited"
/hooks-create "ping me on Slack when the agent needs my input"
```

## Portability

Not a Claude Code party trick. Codex and Cursor use the same shape (a script, JSON on stdin, exit 2 to block);
Gemini CLI does the same job by reading a structured JSON decision instead of the exit code; Pi and opencode
run hooks in-process as plugins. Learn it once and it transfers, the same way `AGENTS.md` became the shared
rules file.
