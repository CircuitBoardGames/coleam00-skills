# Agent skills, a trimmed fork

A fork of [coleam00/skills](https://github.com/coleam00/skills) by Cole Medin that keeps only the skills we use or
expect to use. For the full collection, with the PIV loop, the planning skills and the hooks, go to the original.

A skill is a folder with a `SKILL.md` in it: a name, a description of when to use it, and the procedure the agent
follows. The agent loads the description at startup and the rest only when the work matches.

## The skills

| Skill | What it does |
|---|---|
| `ablate-ai-layer` | Tests whether your rules still earn their place: strips them, reruns the same task, diffs the two |
| `rules-check-drift` | Checks whether your rules file is still *true* after recent changes |
| `ast-grep` | Structural code search by AST pattern instead of text |
| `agent-config-audit` | Read-only audit of everything a repo's agent config can run on its own: Claude Code hooks and helpers, MCP servers, Codex, Cursor and Gemini CLI config, VS Code folder-open tasks, allow rules, auto-approval and plugin sources. Also checks dependencies (missing lockfiles, known-poisoned releases, code-running `.pth` files), secrets saved in `settings.local.json` or pasted into stored Claude Code and Codex conversations, and known-bad editor extensions. Flags downloads piped to a shell, encoded commands, `ANTHROPIC_BASE_URL` overrides, unpinned MCP packages and secrets in config, explains each in plain words with the fix, and never prints a secret. Point it at a repo before you open it, or at your whole code folder |

`agent-config-audit` also carries a ready-made `PreToolUse` hook that blocks routes to your secrets and `rm -rf`:
[`secrets-guard-hook.py`](.claude/skills/agent-config-audit/references/secrets-guard-hook.py). Its `remediation.md` says how to install it.

## Bring one in

Copy the folder into your project's `.claude/skills/` (or `~/.claude/skills/`), then restart the session or run
`/skills`. For an agent with no skills mechanism, keep the folder in the repo and point at its `SKILL.md` from
`AGENTS.md`.

## Changes from the original

`ablate-ai-layer`, `rules-check-drift` and the secrets guard carry our own fixes. `.upstream-provenance.json` lists
them and says how to take over updates without bringing the removed skills back.

## License

MIT, see [LICENSE](LICENSE).
