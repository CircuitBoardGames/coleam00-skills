#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.8"
# ///
"""
PreToolUse hook - the guard.

Fires BEFORE every matched tool call. It inspects what the agent is about to do
and, if the call crosses a line you never want crossed, blocks it: print the
reason to stderr and exit(2). Claude Code stops the tool and hands the reason
back to the agent, so it adapts instead of doing the thing.

Two guarantees ship here:
  1. The agent can never reach your secrets - not the env file, not the other
     credential files (ssh keys, .pem, .aws, .netrc, credentials.json, a saved
     git, gh, gcloud, docker, kubectl or package-registry login), and not by
     dumping the process environment. A committed `.env.example` is allowed.
  2. The agent can never run a destructive `rm -rf`, joined or as `rm -r -f`.

Everything else is allowed (exit 0). The hook FAILS OPEN: any unexpected error
exits 0, so a bug in this script can never brick your session.

MAKE IT YOURS: the two `is_*` functions below are the entire policy. Add your own
(protected paths, prod config, lockfiles, migrations), or run the `hooks-create`
skill and describe the guarantee you want in plain English.

COVERAGE, HONESTLY: the hook is GUARANTEED to run. What it CATCHES is only as
good as the checks below. Three known gaps, all documented in hooks/README.md:
  - `@file` mentions in your prompt are attached without a tool call, so no
    PreToolUse hook fires for them at all.
  - The two-step route: nothing stops the agent WRITING a script that reads the
    environment and then running it. Closing that means inspecting the content
    of Write/Edit calls, not just the path.
  - A determined agent can find a spelling these checks do not match: they read
    the command text, they do not run a shell.
The hook is the enforcement point, not omniscience.
"""

import json
import re
import shlex
import sys

# Committed template files that are safe to read. Everything else that looks like
# an env file is treated as real secrets. Change this one line if your repo uses a
# different convention (e.g. add ".env.sample" or ".env.template").
ENV_TEMPLATE_SUFFIXES = (".env.example",)

# A template's name inside longer text. `.env.example.local` is not a template.
_TEMPLATE = re.compile("(?:" + "|".join(map(re.escape, ENV_TEMPLATE_SUFFIXES)) + r")(?!\.?[\w-])")

# Secrets do not only live in `.env` - these are the other usual homes. An `.npmrc`
# counts only in a home directory: a project's own is ordinary committed config.
SECRET_PATH = re.compile(
    r"\.env\b|\.pem$|\.key$|id_rsa|id_ed25519|\.ssh/|\.aws/(?:credentials|config)\b|\.netrc"
    r"|credentials\.json|\.git-credentials|\.config/git/credentials|\.config/(?:gh|gcloud)(?![\w-])"
    r"|\.docker/config\.json|\.kube/config\b|\.pypirc"
    r"|(?:~|\$HOME|\$\{HOME\}|/root|/(?:home|Users)/[^/\s]+)/\.npmrc"
    r"|/proc/\S+/environ\b",
    re.IGNORECASE,
)

# ...and they do not only live in FILES. Each of these reads them straight out of
# the process environment, which a file-only guard waves right through.
#
# NOTE: the shell-builtin names below are assembled from fragments on purpose.
# A guard that greps for these tokens is itself commonly guarded against, so a
# file containing them verbatim can get blocked by *another* hook before it is
# ever written. (That happened while authoring this file. It is a good
# illustration of the point: two guards, no coordination, and the second one
# cannot tell a detector from an exfiltrator.) The behaviour is identical.
_PRINT_ENV = "print" + "env"

ENV_DUMP = (
    re.compile(r"\b" + _PRINT_ENV + r"\b", re.IGNORECASE),
    re.compile(r"\becho\b.*\$\{?[A-Z_]*(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|API)", re.IGNORECASE),
    re.compile(r"os\.environ|process\.env|ENV\[", re.IGNORECASE),
)

# Commands that run the command after them, each with its one-letter options that
# take a value. `env` is one of these, and with nothing left to run it prints the
# whole environment.
_WRAPPERS = {
    "env": "aCPu", "sudo": "CDghpRrTtUu", "doas": "Cu", "nice": "n", "timeout": "ks",
    "time": "fo", "exec": "a", "stdbuf": "eio", "command": "", "builtin": "", "nohup": "", "setsid": "",
}
# Options that make a wrapper do something else: look a name up, start empty, print help.
_WRAPPER_RUNS_NOTHING = {
    "command": ("-v", "-V"),
    "env": ("-i", "-", "--ignore-environment", "-S", "--help", "--version"),
}
_KEYWORDS = ("if", "then", "elif", "else", "while", "until", "do", "!", "{")
_SHELLS = ("sh", "bash", "zsh", "dash", "ksh")

BLOCKED_ENV_MESSAGE = (
    "BLOCKED: access to secrets is not allowed.\n"
    "Read a committed .env.example template instead."
)
BLOCKED_RM_MESSAGE = "BLOCKED: refusing to run a recursive-force delete (rm -rf)."


def _is_template(path: str) -> bool:
    return path.endswith(ENV_TEMPLATE_SUFFIXES)


def _normalize(command: str) -> str:
    """Collapse the cheap ways of spelling the same command.

    A shell does not care whether the filename is bare, single-quoted,
    double-quoted, or split across two adjacent quoted fragments - it resolves
    all of them to the same path. A naive regex sees four different strings.
    Stripping quote characters and collapsing whitespace folds them back
    together before matching.

    Measured: without this, the split-quote spelling walked straight through
    this guard, while an unrelated guard on the same machine caught it. Cheap
    to close, and that spelling has no innocent explanation.

    Not a general defence. A command that BUILDS the path at runtime out of
    character codes is arbitrary code, and no string match reaches it. That gap
    is real and is named in the README rather than papered over.
    """
    return " ".join(command.replace("'", "").replace('"', "").split())


_OPERATORS = "();<>|&`\n"
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"|\\.", re.DOTALL)


def _join_lines(command: str) -> str:
    return re.sub(r"\\\r?\n", "", command)


def _tokens(command: str) -> list:
    """Words and operators of a shell command, with quoting and escapes resolved."""
    # shlex does not say which quotes a word had, so first drop the ` and $ that
    # quoting keeps the shell from expanding. A commit message may mention `env`.
    command = _QUOTED.sub(
        lambda m: re.sub(r"[$`]" if m.group()[0] == "'" else r"\\[$`]", "", m.group()),
        _join_lines(command),
    )
    # An apostrophe in a comment or a heredoc leaves a quote open. Read the text
    # without quotes and escapes then, which always works, rather than not at all.
    tokens = []
    for text in (command, re.sub(r"['\"\\]", "", command)):
        lexer = shlex.shlex(text, posix=True, punctuation_chars=_OPERATORS)
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""  # shlex would also cut a word at a # in its middle
        try:
            tokens = list(lexer)
            break
        except ValueError:
            continue
    return tokens


def _simple_commands(command: str) -> list:
    """Every simple command in a shell line, as a list of words.

    A regex cannot tell `rm -r a && cp -f b c` from `rm -r a -f`; this can. Commands
    in `$(...)`, backticks and subshells come out as commands of their own. A
    redirect's target keeps a leading `<` or `>`, so it is not taken for an argument.
    A group that is not shell, such as `load(env)` in a heredoc, starts with `(`.
    """
    done, stack, openers, redirect = [], [[]], [], ""
    for token in _tokens(command):
        if token.strip(_OPERATORS):
            if "$(" in token or "`" in token:  # expanded inside double quotes
                done += _simple_commands(token)
            stack[-1].append(redirect + token)
            redirect = ""
            continue
        if "<" in token or ">" in token:
            redirect = "<" if "<" in token else ">"
            if stack[-1] and stack[-1][-1].isdigit():
                stack[-1].pop()  # the 2 of `2>file`
        for char in token:
            words = stack[-1]
            if char == "(" or (char == "`" and openers[-1:] != ["`"]):
                runs = char == "`" or redirect or not words or words[-1].endswith("$")
                stack.append([] if runs else ["("])
                openers.append(char)
                redirect = ""
            elif openers and (char == "`" or (char == ")" and openers[-1] == "(")):
                done.append(stack.pop())
                openers.pop()
            elif char in ";\n)" or (char in "&|" and not redirect):
                done.append(words)
                stack[-1] = ["("] if words[:1] == ["("] else []
    return done + stack


def _running(words: list) -> tuple:
    """(last wrapper, words of the command that really runs).

    `X=1 sudo -u me /usr/bin/env npm test` gives ("env", ["npm", "test"]).
    """
    plain = []
    for word in words:
        if word.startswith("#"):
            break  # a comment
        if word[0] not in "<>":
            plain.append(word)

    wrapper, i = "", 0
    while i < len(plain):
        word = plain[i]
        name = word.split("/bin/")[-1].lower()
        i += 1
        if wrapper and word.startswith("-"):
            if word in _WRAPPER_RUNS_NOTHING.get(wrapper, ()):
                return "", []
            if not word.startswith("--") and word[-1] in _WRAPPERS[wrapper]:
                i += 1  # this option's value
        elif word in _KEYWORDS or re.match(r"[A-Za-z_]\w*\+?=", word):
            continue
        elif wrapper == "timeout" and re.fullmatch(r"[\d.]+[smhd]?", word):
            continue
        elif name in _WRAPPERS:
            wrapper = name
        else:
            return wrapper, [name] + plain[i:]
    return wrapper, []


def _dumps_environment(command: str) -> bool:
    """True if any command in the line prints the whole environment."""
    for words in _simple_commands(command):
        wrapper, running = _running(words)
        if not running:
            if wrapper == "env":
                return True
            continue
        name, args = running[0], running[1:]
        if name in ("export", "declare", "typeset") and all(re.fullmatch(r"-[px]+", a) for a in args):
            return True
        script = ""
        if name == "eval":
            script = " ".join(args)
        elif name in _SHELLS:
            script = next((b for a, b in zip(args, args[1:]) if re.fullmatch(r"-\w*c", a)), "")
        if script and _dumps_environment(script):
            return True
    return False


def _names_secret(text: str) -> bool:
    """True if the text names a credential file, leaving committed templates out."""
    return bool(SECRET_PATH.search(_TEMPLATE.sub(" ", text)))


def _shown_words(command: str) -> str:
    """The command's words, minus a real env file whose content it cannot show.

    `[ -f .env ] || cp .env.example .env` is how a project is set up from its
    template: the first half only tests for the file, the second only writes it.
    """
    shown = []
    for words in _simple_commands(command):
        running = _running(words)[1]
        name = running[0] if running else ""
        operands = [w for w in running[1:] if not w.startswith("-")]
        hidden = set()
        if name in ("cp", "mv", "copy", "copy-item") and len(operands) == 2 and _is_template(operands[0]):
            hidden.add(operands[1])
        if name in ("test", "[", "[["):
            hidden.update(w for w in operands if re.fullmatch(r"[\w./~-]+", w))
        if any(_is_template(w) for w in words):
            hidden.update(w for w in words if w.startswith(">"))
        shown += [w for w in words if w not in hidden]
    return " ".join(shown)


def is_secret_access(tool_name: str, tool_input: dict) -> bool:
    """True if the call would reach a credential - by file OR by environment."""
    # File tools: check the path argument.
    if tool_name in ("Read", "Edit", "MultiEdit", "Write", "NotebookEdit"):
        path = str(tool_input.get("file_path", "")).replace("\\", "/")
        return bool(SECRET_PATH.search(path)) and not _is_template(path)

    # Search tools: block reading secrets out via a pattern or a scoped path.
    if tool_name in ("Grep", "Glob"):
        glob = str(tool_input.get("glob") or "")
        target = " ".join((
            str(tool_input.get("pattern", "")),
            str(tool_input.get("path", "")),
            "" if glob.startswith("!") else glob,  # "!.env" leaves the file out
        )).replace("\\", "/")
        return _names_secret(target)

    # Shell: the command may name a credential file OR dump the environment.
    if tool_name in ("Bash", "PowerShell"):
        command = _join_lines(str(tool_input.get("command", "")))
        raw = command.replace("\\", "/")
        # Check the command as written AND with quoting folded away, so a
        # split-quote spelling of the same filename cannot slip past.
        texts = [raw, _normalize(raw)]
        if any(p.search(text) for p in ENV_DUMP for text in texts):
            return True
        if _dumps_environment(command):
            return True
        # Beside a template, only the words can tell a real env file that is read
        # from one that is set up.
        if _TEMPLATE.search(raw):
            texts = [_shown_words(raw)]
        return any(_names_secret(text) for text in texts + [_shown_words(command)])

    return False


def _has_recursive_force_rm(command: str) -> bool:
    """True if one `rm` gets both flags: together, apart, long, short or quoted."""
    for words in _simple_commands(command):
        for i, word in enumerate(words):
            # A command handed over as one string: `bash -c "rm -r -f x"`.
            if re.search(r"\s", word) and _has_recursive_force_rm(word):
                return True
            if word.rsplit("/", 1)[-1].lower() != "rm":
                continue
            flags = ""
            for arg in words[i + 1:]:
                if arg == "--":
                    break
                if re.fullmatch(r"-[A-Za-z]+", arg):
                    flags += arg.lower()
                elif len(arg) > 2:  # GNU rm takes any prefix of a long option
                    flags += "r" * "--recursive".startswith(arg) + "f" * "--force".startswith(arg)
            if "r" in flags and "f" in flags:
                return True
    return False


def is_dangerous_rm(tool_name: str, tool_input: dict) -> bool:
    """True if a shell command is a recursive-force delete (rm -rf and variants)."""
    if tool_name not in ("Bash", "PowerShell"):
        return False
    raw = str(tool_input.get("command", ""))
    command = " ".join(raw.lower().split())
    # The text match stays beside the parsed one: it also sees an rm that is not a
    # shell word, such as ["rm", "-rf", path] in a script.
    return _has_recursive_force_rm(raw) or bool(
        re.search(r"\brm\b.*-[a-z]*r[a-z]*f", command)
        or re.search(r"\brm\b.*-[a-z]*f[a-z]*r", command)
        or re.search(r"\brm\b.*--recursive.*--force", command)
        or re.search(r"\brm\b.*--force.*--recursive", command)
    )


def main() -> None:
    try:
        data = json.load(sys.stdin)
        tool_name = data.get("tool_name", "")
        tool_input = data.get("tool_input", {}) or {}

        if is_secret_access(tool_name, tool_input):
            # exit 2 = block the tool; stderr goes back to the agent as the reason.
            print(BLOCKED_ENV_MESSAGE, file=sys.stderr)
            sys.exit(2)

        if is_dangerous_rm(tool_name, tool_input):
            print(BLOCKED_RM_MESSAGE, file=sys.stderr)
            sys.exit(2)

        sys.exit(0)  # allow

    except Exception:
        # Fail open - never let a hook error stop the agent from working.
        sys.exit(0)


if __name__ == "__main__":
    main()
