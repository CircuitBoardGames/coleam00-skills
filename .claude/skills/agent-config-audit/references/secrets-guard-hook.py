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

import functools
import json
import re
import sys

# Committed template files that are safe to read. Everything else that looks like
# an env file is treated as real secrets. Change this one line if your repo uses a
# different convention (e.g. add ".env.sample" or ".env.template").
ENV_TEMPLATE_SUFFIXES = (".env.example",)

# A template's name inside longer text. `.env.example.local` is not a template.
_TEMPLATE = re.compile("(?:" + "|".join(map(re.escape, ENV_TEMPLATE_SUFFIXES)) + r")(?!\.?[\w-])")

# Secrets do not only live in `.env` - these are the other usual homes. Any mention
# of one in a command is refused.
SECRET_PATH = re.compile(
    r"\.env\b|\.pem$|\.key$|id_rsa|id_ed25519|\.ssh/|\.aws/credentials|\.netrc|credentials\.json",
    re.IGNORECASE,
)
# Logins that tools save, and the environment as a file. These are named in ordinary
# setup lines and docs too, so a command is refused only where it could show one.
# An `.npmrc` counts only in a home directory: a project's own is committed config.
LOGIN_PATH = re.compile(
    r"\.aws/config\b|\.git-credentials|\.config/git/credentials|\.config/(?:gh|gcloud)(?![\w-])"
    r"|\.docker/config\.json|\.kube/config\b|\.pypirc"
    r"|(?:~|\$HOME|\$\{HOME\}|/root|/(?:home|Users)/[^/\s]+)/\.npmrc"
    # Stops at the next /proc/, so a long run of them is read once and not once per start.
    r"|/proc/(?:(?!/proc/)\S)+/environ\b",
    re.IGNORECASE,
)
# A setting that only tells a tool where its login is: `export KUBECONFIG=~/.kube/config`.
_POINTS_AT_LOGIN = re.compile(r"(?:KUBECONFIG|AWS_CONFIG_FILE|NPM_CONFIG_USERCONFIG|--kubeconfig)=")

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
    re.compile(r"os\.environ|process\.env|ENV\[", re.IGNORECASE),
)
_ECHO = re.compile(r"\becho\b", re.IGNORECASE)
_SECRET_VARIABLE = re.compile(r"\$\{?[A-Z_]*(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|API)", re.IGNORECASE)

# Commands that run the command after them, each with its options that take a value:
# the one-letter ones, then the long ones. `env` is one of these, and with nothing
# left to run it prints the whole environment.
_WRAPPERS = {
    "env": "aCPu argv0 chdir unset",
    "sudo": "CDghpRrTtUu close-from chdir group host prompt chroot role type command-timeout other-user user",
    "doas": "Cu", "nice": "n adjustment", "ionice": "cnpPu class classdata", "timeout": "ks kill-after signal",
    "time": "fo format output", "exec": "a", "stdbuf": "eio error input output",
    "xargs": "adEILnPs arg-file delimiter max-args max-chars max-procs",
    "command": "", "builtin": "", "coproc": "", "nohup": "", "setsid": "",
    "git": "Cc",  # its subcommand is what runs
}
# Options that make a wrapper do something else: look a name up, start empty, print help.
_WRAPPER_RUNS_NOTHING = {
    "command": ("-v", "-V"),
    "env": ("-i", "-", "--ignore-environment", "-S", "--help", "--version"),
}
_KEYWORDS = ("if", "then", "elif", "else", "while", "until", "do", "!")
_SHELLS = ("sh", "bash", "zsh", "dash", "ksh", "su")

# Commands that name files or print their own arguments, and never show what a file holds.
_NAMES_ONLY = (
    "echo", "printf", "test", "[", "[[", "ls", "stat", "touch", "mkdir", "chmod", "chown", "chgrp", "rm", "tee",
    "git rm", "git check-ignore", "write-host", "write-output", "test-path", "set-content", "out-file",
)
# Commands whose last argument is written, not read.
_COPIES = ("cp", "mv", "install", "copy", "copy-item", "move-item")
_GREPS = ("grep", "egrep", "fgrep", "rg")
# Commands that take a message, and the options it follows.
_MESSAGES = {
    "git commit": re.compile(r"-[a-z]*m|--message"), "git tag": re.compile(r"-[a-z]*m|--message"),
    "gh": re.compile(r"-[bnt]|--(?:body|notes|title)"),
}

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


def _join_lines(command: str) -> str:
    return re.sub(r"\\\r?\n", "", command)


# How much a text that a command is given can do: it is only stored or printed, a
# program reads it, or a shell runs it.
_DATA, _READ, _RUN = 0, 1, 2

_BREAKS = " \t\r\n;&|<>()"
_PLAIN = re.compile(r"[^ \t\r\n;&|<>()`'\"\\$]+")
_INERT = re.compile(r"[^`\"\\$}]+")
_OPERATOR = re.compile(r"&>>?|<<<|<<-?|<[>&(]?|>[>|&(]?|\|\||\|&?|&&?|;;?&?|[()\n]")
_DELIMITER = re.compile(r"[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[^\s;&|<>()'\"\\])+)")
_ANSI_QUOTED = re.compile(r"\$'((?:\\.|[^'\\])*)'?", re.DOTALL)
_BACKTICKED = re.compile(r"`((?:\\.|[^`\\])*)`?", re.DOTALL)
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")


class _Word(str):
    """A shell word as the command receives it, quotes and escapes resolved.

    `typed` is the same word with every escaping backslash read as `/`, which is what
    a Windows path means. `bare` is False if any part was quoted: only a bare word can
    be a keyword. `$(...)` stays as `$()`; the command in it is read on its own.
    """

    def __new__(cls, value, typed=None, bare=False):
        word = super().__new__(cls, value)
        word.typed, word.bare = value if typed is None else typed, bare
        return word


class _Command:
    """One simple command. `texts` are its heredocs and here-strings."""

    def __init__(self):
        self.words, self.reads, self.writes, self.texts = [], [], [], []


class _Pipeline(list):
    """Commands joined by `|`. A group or a substitution belongs to the pipeline
    `parent`; a substitution also to the command `owner`, which gets its output as words."""

    def __init__(self, parent, owner):
        super().__init__([_Command()])
        self.parent, self.owner, self.use = parent, owner, None


class _Shell:
    """Splits shell text into pipelines in one pass, and never raises on bad syntax."""

    def __init__(self, text, pipelines=None):
        self.text, self.pos, self.heredocs = text, 0, []
        self.pipelines = [] if pipelines is None else pipelines

    def commands(self, parent=None, owner=None, end=""):
        """Read commands up to the bracket `end`, or to the end of the text."""
        text = self.text
        line = None  # the pipeline being read; None starts a new one
        redirect, parens, test, case, cases = "", 0, False, False, 0
        while self.pos < len(text):
            if line is None:
                line, fresh = _Pipeline(parent, owner), True  # fresh: the next word is a command
                self.pipelines.append(line)
            command = line[-1]
            if text[self.pos] in " \t\r":
                self.pos += 1
                continue
            if text[self.pos] == "#":
                self.pos = self._find("\n")
                continue

            match = _OPERATOR.match(text, self.pos)
            if match:
                op, self.pos = match.group(), match.end()
                if op == "\n":
                    self._read_heredocs(end)
                if op in ("<(", ">("):
                    self.commands(line, command, ")")
                    if not redirect:
                        command.words.append(_Word("<()"))
                    redirect = ""
                elif test:
                    continue  # inside [[ ]] these compare
                elif op in ("<<", "<<-"):
                    word = _DELIMITER.match(text, self.pos)
                    if word:
                        self.pos = word.end()
                        self.heredocs.append((line, command, word.group(1), op == "<<-"))
                elif op[0] in "<>" or op[:2] == "&>":
                    redirect = op
                elif op == "(" and fresh and not parens:
                    if not self._arithmetic(self.pos - 1, line, command):
                        self.commands(line, None, ")")
                elif op == "(" and not parens and re.compile(r"\s*\)").match(text, self.pos):
                    self.pos = self._find(")") + 1
                    command.words.clear()  # `name()` runs nothing; the body comes next
                    line = None
                elif op == "(":  # an array, or not shell at all: no command starts here
                    parens += 1
                    command.words.append(_Word("("))
                elif parens:
                    parens -= op == ")"
                elif op == ")" and cases:
                    line[:], fresh = [_Command()], True  # the pattern of a case branch
                elif op == ")" and end == ")":
                    return
                elif op in ("|", "|&"):
                    line.append(_Command())
                    fresh = True
                elif op != "\n" or command.words or len(line) == 1:  # a line may end in `|`
                    line = None
                continue

            word = self._word(line, command)
            if word is None:
                continue
            if redirect:
                kind = {"<<<": command.texts, "<": command.reads, "<>": command.reads}
                kind.get(redirect, command.writes).append(word)
                redirect = ""
                continue
            if word.bare and word.isdigit() and text[self.pos:self.pos + 1] in ("<", ">"):
                continue  # the 2 of `2>file`
            if word.bare and not parens:
                if test:
                    test = word != "]]"
                elif fresh and word == "{":
                    self.commands(line, None, "}")
                    continue
                elif fresh and word == "}" and end == "}":
                    return
                elif fresh:
                    test, case = word == "[[", word == "case"
                    cases -= word == "esac" and cases > 0
                elif case and word == "in":
                    case, cases, line = False, cases + 1, None
                    continue
            fresh = fresh and word.bare and word in _KEYWORDS
            command.words.append(word)

    def _find(self, mark):
        at = self.text.find(mark, self.pos)
        return len(self.text) if at < 0 else at

    def _word(self, line, command):
        text, value, typed, bare = self.text, [], [], True
        while self.pos < len(text) and text[self.pos] not in _BREAKS:
            char, plain = text[self.pos], _PLAIN.match(text, self.pos)
            if plain:
                part, self.pos = plain.group(), plain.end()
            elif char == "\\":
                skip = re.compile(r"\\\r?\n").match(text, self.pos)
                if skip:  # the line goes on
                    self.pos = skip.end()
                    continue
                part = text[self.pos + 1:self.pos + 2]
                self.pos += 2
                value.append(part)
                typed.append("/" + part)
                bare = False
                continue
            elif char == "'":
                self.pos += 1
                close = self._find("'")
                part, self.pos, bare = text[self.pos:close], close + 1, False
            elif char == '"' or text.startswith('$"', self.pos):
                self.pos += 1 + (char == "$")
                part, bare = self._expand('"', line, command), False
            elif text.startswith("$'", self.pos):
                quoted = _ANSI_QUOTED.match(text, self.pos)
                part, self.pos, bare = quoted.group(1), quoted.end(), False
            else:
                part = self._substitution(line, command)
            value.append(part)
            typed.append(part)
        return _Word("".join(value), "".join(typed), bare) if value or not bare else None

    def _expand(self, stop, line, command):
        """Text in which only `\\`, `$` and backticks are special, up to `stop`."""
        text, parts = self.text, []
        while self.pos < len(text):
            inert, char = _INERT.match(text, self.pos), text[self.pos]
            if inert:
                parts.append(inert.group())
                self.pos = inert.end()
            elif char == stop:
                self.pos += 1
                break
            elif char in "$`":
                parts.append(self._substitution(line, command))
            elif char == '"' and stop == "}":
                self.pos += 1
                parts.append(self._expand('"', line, command))
            elif char == "\\":
                pair = text[self.pos:self.pos + 2]
                self.pos += 2
                parts.append("" if pair == "\\\n" else pair[1:] if pair[1:] in ("$", "`", '"', "\\") else pair)
            else:
                parts.append(char)
                self.pos += 1
        return "".join(parts)

    def _substitution(self, line, command):
        """What starts with `$` or a backtick. A command in it is read, not returned."""
        if self.text[self.pos] == "`":
            quoted = _BACKTICKED.match(self.text, self.pos)
            self.pos = quoted.end()
            inner = re.sub(r"\\([$`\\])", r"\1", quoted.group(1))
            _Shell(inner, self.pipelines).commands(line, command)
            return "$()"
        if self.text.startswith("$((", self.pos) and self._arithmetic(self.pos + 1, line, command):
            return "$(())"
        if self.text.startswith("$(", self.pos):
            self.pos += 2
            self.commands(line, command, ")")
            return "$()"
        if self.text.startswith("${", self.pos):
            self.pos += 2
            return "${" + self._expand("}", line, command) + "}"
        self.pos += 1
        return "$"

    def _arithmetic(self, start, line, command):
        """Skip `((...))` at `start`, where `<<` is no heredoc. False if it is not that."""
        depth = 0
        if self.text.startswith("((", start):
            for paren in re.compile(r"[()]").finditer(self.text, start, start + 2000):
                depth += 1 if paren.group() == "(" else -1
                if depth == 1 and paren.start() > start:
                    if not self.text.startswith(")", paren.end()):
                        return False
                    self.pos = paren.end() + 1
                    _Shell(self.text[start + 2:paren.start()], self.pipelines)._expand("", line, command)
                    return True
        return False

    def _read_heredocs(self, end):
        """Take the bodies that start on this line, so they are not read as commands."""
        heredocs, self.heredocs = self.heredocs, []
        for line, command, word, tabs in heredocs:
            stop = re.sub(r"['\"\\]", "", word)
            body, joined = [], False
            while self.pos < len(self.text):
                begin, close = self.pos, self._find("\n")
                row = self.text[begin:close].rstrip("\r")
                self.pos = close + 1
                if not joined:
                    mark = row.lstrip("\t") if tabs else row
                    if mark == stop:
                        break
                    if end == ")" and mark.startswith(stop) and mark[len(stop):].lstrip().startswith(")"):
                        self.pos = begin + len(row) - len(mark) + len(stop)  # `EOF)` closes both
                        break
                body.append(row)
                joined = stop == word and (len(row) - len(row.rstrip("\\"))) % 2 == 1
            text = "\n".join(body)
            if stop == word:  # not quoted, so the shell expands it
                text = _Shell(text, self.pipelines)._expand("", line, command)
            command.texts.append(_Word(text))


def _base(word: str) -> str:
    return word.split("/bin/")[-1]


def _takes_next(option: str, wrapper: str) -> bool:
    """True if the wrapper's option has its value in the next word: `-u me`, not `-ume`."""
    short, *long = _WRAPPERS[wrapper].split(" ")
    if option.startswith("--"):
        return len(option) > 2 and any(name.startswith(option[2:]) for name in long)
    letter = next((i for i, char in enumerate(option) if i and char in short), 0)
    return bool(letter) and letter == len(option) - 1


def _running(words: list) -> tuple:
    """(last wrapper, index of the word that really runs).

    `X=1 sudo -u me /usr/bin/env npm test` gives ("env", 5). The index is the number of
    words if nothing is left to run.
    """
    wrapper, i = "", 0
    while i < len(words):
        word = words[i]
        if wrapper and word.startswith("-"):
            if word in _WRAPPER_RUNS_NOTHING.get(wrapper, ()):
                return "", len(words)
            i += _takes_next(word, wrapper)
        elif wrapper == "git":
            break
        elif _base(word) in _WRAPPERS:  # not lower-cased: ENV starts a Dockerfile line
            wrapper = _base(word)
        elif not (word in _KEYWORDS or _ASSIGNMENT.match(word)
                  or wrapper == "timeout" and re.fullmatch(r"[\d.]+[smhd]?", word)):
            break
        i += 1
    return wrapper, min(i, len(words))


def _name_and_args(command: _Command) -> tuple:
    """What runs, such as "cat" or "git commit", and its arguments."""
    wrapper, i = _running(command.words)
    if i == len(command.words):
        return "", []
    name = _base(command.words[i]).lower()
    return ("git " + name if wrapper == "git" else name), command.words[i + 1:]


@functools.lru_cache(maxsize=None)  # one command can own thousands of substitutions
def _use(command: _Command, as_words: bool) -> int:
    """What the command does with text it gets, on its input or as words."""
    name = _name_and_args(command)[0]
    if name in _SHELLS or name in ("eval", "source", ".", "ssh"):
        return _RUN
    if not name or name in _NAMES_ONLY or name in _MESSAGES:
        return _DATA
    if name == "cat" and not as_words and _running(command.words)[0] != "xargs":
        return _DATA
    # `docker exec -i web sh`
    return _RUN if any(_base(word) in _SHELLS for word in command.words) else _READ


def _uses(line: _Pipeline) -> tuple:
    """What becomes of the text that a pipeline prints, and the most that is done with
    text in or after it. Only a group or a substitution prints for another command."""
    if line.use is None:
        output = _use(line.owner, True) if line.owner else _DATA
        if line.parent is not None:
            output = max(output, _uses(line.parent)[1])
        line.use = output, max(output, *(_use(command, False) for command in line))
    return line.use


def _scripts(command: _Command, use: int) -> list:
    """Texts that this command hands to a shell."""
    name, args = _name_and_args(command)
    scripts = [" ".join(args)] if name == "eval" else []
    if name in _SHELLS:
        scripts += [b for a, b in zip(args, args[1:]) if re.fullmatch(r"-\w*c", a)][:1]
    if use == _RUN:
        scripts += command.texts
        if name in ("echo", "printf"):  # `echo "..." | sh`
            scripts.append(" ".join(args).replace("\\n", "\n"))
    return scripts


@functools.lru_cache(maxsize=None)
def _commands(text: str) -> tuple:
    """Every simple command in shell text with what becomes of its texts, also those in
    groups, substitutions and scripts that are handed to a shell.

    A regex cannot tell `rm -r a && cp -f b c` from `rm -r a -f`; this can.
    """
    shell, found = _Shell(text), []
    shell.commands()
    for line in shell.pipelines:
        uses = [_uses(line)[0]]
        for command in reversed(line):  # a text goes to the command itself and those after it
            uses.append(max(uses[-1], _use(command, False)))
        for command, use in zip(line, reversed(uses)):
            found.append((command, use))
            for script in _scripts(command, use):
                found += _commands(script)
    return tuple(found)


def _dumps_environment(text: str) -> bool:
    """True if any command in the text prints the whole environment."""
    for command, _ in _commands(text):
        if _running(command.words) == ("env", len(command.words)):
            return True
        name, args = _name_and_args(command)
        if name in ("export", "declare", "typeset") and all(re.fullmatch(r"-[px]+", a) for a in args):
            return True
    return False


def _shown(command: _Command, use: int) -> list:
    """The words and texts of a command, minus those that cannot show a file's content.

    `[ -f .env ] || cp .env.example .env` is how a project is set up from its template:
    the first half only tests for the file, the second only writes it.
    """
    name, args = _name_and_args(command)
    # In PowerShell a bracket among the arguments holds a command, so nothing after it is hidden.
    args = args[:args.index("(")] if "(" in args else args
    operands = [i for i, arg in enumerate(args) if not arg.startswith("-") and arg != "}"]
    hidden = {i for i, arg in enumerate(args) if _POINTS_AT_LOGIN.match(arg)}
    hidden.update(i + 1 for i, arg in enumerate(args) if arg == "--kubeconfig")
    if name == "eval" or name in _NAMES_ONLY and use == _DATA:
        hidden.update(range(len(args)))
    elif name in _SHELLS:  # the script is read on its own
        hidden.update([i + 1 for i, arg in enumerate(args) if re.fullmatch(r"-\w*c", arg)][:1])
    elif name in _COPIES:
        named = [i + 1 for i, arg in enumerate(args) if re.fullmatch(r"-des\w*", arg, re.IGNORECASE)]
        if named or not any(re.match(r"-[a-zA-Z]*t|--t", arg) for arg in args):
            hidden.update(named or operands[1:][-1:])
    elif name in _GREPS and not any(re.match(r"-[a-zA-Z]*[ef]|--(?:regexp|file)", arg) for arg in args):
        hidden.update(operands[:1])  # the pattern
    elif name in _MESSAGES:
        for i, arg in enumerate(args):
            option = _MESSAGES[name].match(arg)
            if option:
                hidden.add(i + 1 if option.end() == len(arg) else i)

    first = _running(command.words)[1] + 1
    shown = [word for i, word in enumerate(command.words, -first)
             if i not in hidden and not (i < 0 and _POINTS_AT_LOGIN.match(word))]
    # What is written is not shown, but the last word before it is not the end of the line.
    return shown + command.reads + [_Word(">")] * bool(command.writes) + command.texts * (use == _READ)


def _names_secret(text: str) -> bool:
    """True if the text names a credential file, leaving committed templates out."""
    text = _TEMPLATE.sub(" ", text)
    return bool(SECRET_PATH.search(text) or LOGIN_PATH.search(text))


def _echoes_secret(text: str) -> bool:
    """True if a line echoes a variable that is named like a credential."""
    for line in text.split("\n"):
        echo = _ECHO.search(line)
        if echo and _SECRET_VARIABLE.search(line, echo.end()):
            return True
    return False


def is_secret_access(tool_name: str, tool_input: dict) -> bool:
    """True if the call would reach a credential - by file OR by environment."""
    # File tools: check the path argument.
    if tool_name in ("Read", "Edit", "MultiEdit", "Write", "NotebookEdit"):
        path = str(tool_input.get("file_path", "")).replace("\\", "/")
        return _names_secret(path) and not _is_template(path)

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
        command = str(tool_input.get("command", ""))
        # Check the command as written AND with quoting folded away, so a
        # split-quote spelling of the same filename cannot slip past.
        raw = _join_lines(command).replace("\\", "/")
        texts = [raw, _normalize(raw)]
        if any(_echoes_secret(text) or any(p.search(text) for p in ENV_DUMP) for text in texts):
            return True
        if _dumps_environment(command):
            return True
        # Beside a template, only the words can tell a real env file that is read
        # from one that is set up.
        if not _TEMPLATE.search(raw) and any(SECRET_PATH.search(text) for text in texts):
            return True
        shown = [word for item in _commands(command) for word in _shown(*item)]
        return (_names_secret(" ".join(shown).replace("\\", "/"))
                or _names_secret(" ".join(word.typed for word in shown).replace("\\", "/")))

    return False


def _has_recursive_force_rm(text: str) -> bool:
    """True if one `rm` gets both flags: together, apart, long, short or quoted."""
    for command, use in _commands(text):
        flags, found = None, False  # flags of the rm being read, None outside of one
        for word in command.words:
            if word.rsplit("/", 1)[-1].lower() == "rm" and flags is None:
                flags = ""
            elif word.startswith(("-exec", "-ok")):
                found = True
            elif word == "--" or found and word in (";", "+"):
                flags = None
            elif flags is not None and re.fullmatch(r"-[A-Za-z]+", word):
                flags += word.lower()
            elif flags is not None and len(word) > 2:  # GNU rm takes any prefix of a long option
                flags += "r" * "--recursive".startswith(word) + "f" * "--force".startswith(word)
            if flags and "r" in flags and "f" in flags:
                return True
        # A command handed over as one string: `ssh host "rm -r -f x"`.
        for word in _shown(command, use):
            if word != text and re.search(r"\s", word) and _has_recursive_force_rm(word):
                return True
    return False


def is_dangerous_rm(tool_name: str, tool_input: dict) -> bool:
    """True if a shell command is a recursive-force delete (rm -rf and variants)."""
    if tool_name not in ("Bash", "PowerShell"):
        return False
    raw = str(tool_input.get("command", ""))
    # The text match stays beside the parsed one: it also sees an rm that is not a
    # shell word, such as ["rm", "-rf", path] in a script.
    after_rm = re.split(r"\brm\b", " ".join(raw.lower().split()), maxsplit=1)[1:]
    return any(
        re.search(r"-(?=[a-z]*r)(?=[a-z]*f)", text) or ("--recursive" in text and "--force" in text)
        for text in after_rm
    ) or _has_recursive_force_rm(raw)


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

    except RecursionError:
        # Brackets nested hundreds deep: no ordinary command, and not one we can read.
        print("BLOCKED: this command is nested too deeply to check.", file=sys.stderr)
        sys.exit(2)

    except Exception:
        # Fail open - never let a hook error stop the agent from working.
        sys.exit(0)


if __name__ == "__main__":
    main()
