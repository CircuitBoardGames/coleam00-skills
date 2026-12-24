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
exits 0, so a bug in this script can never brick your session. A command it cannot
finish reading is the exception, and is refused: Claude Code runs the command when
a hook times out, so "too long to check" must not come to mean "allowed".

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
import itertools
import json
import os
import re
import shlex
import signal
import sys
import threading

# Seconds before a command that is still being read is refused. Keep it well below the
# "timeout" of this hook in settings.json: past that one, the command runs unchecked.
GIVE_UP_AFTER = 8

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
# A setting or option that only tells a tool where its file is: `export KUBECONFIG=~/.kube/config`.
_POINTS_AT_FILE = re.compile(
    r"(?:KUBECONFIG|AWS_CONFIG_FILE|NPM_CONFIG_USERCONFIG|CLOUDSDK_CONFIG|DOCKER_CONFIG|GH_CONFIG_DIR)=(?=.)"
    r"|--(?:kubeconfig|userconfig|config-file|env-file|exclude)(?:=|$)"
)
# With `--env-file`, a command in a container that prints what was loaded. `export A=1` does not.
_PRINTS_ENV_FILE = re.compile(
    r"(?:^|[\s;&|(]|--entrypoint=|/bin/)"
    r"(?:env|export(?=[ \t]*(?:$|[\n;&|)>]|\d>|-p))|declare|compgen|set(?=\s*(?:$|[;&|)])))(?:$|[\s;&|)])")
# `docker compose config` prints it too, but not with one of these.
_CONFIG_WITHOUT_VALUES = {"-q", "--quiet", "--services", "--images", "--profiles", "--volumes"}
# What picks it from `docker inspect`: `{{json .}}`, `jq .`, `grep -i env`, not `{{.State.Status}}`.
_PICKS_ENV = re.compile(r"env|\.Config(?!\.)|json\s+\.\s*\}|^[][.\d]*$", re.IGNORECASE)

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
_WRAPPERS = {name: options.split(" ") for name, options in {
    "env": "aCPu argv0 chdir unset",
    "sudo": "CDghpRrTtUu close-from chdir group host prompt chroot role type command-timeout other-user user",
    "doas": "Cu", "nice": "n adjustment", "ionice": "cnpPu class classdata", "timeout": "ks kill-after signal",
    "time": "fo format output", "exec": "a", "stdbuf": "eio error input output",
    "xargs": "adEILnPs arg-file delimiter max-args max-chars max-procs",
    "command": "", "builtin": "", "coproc": "", "nohup": "", "setsid": "",
    "git": "Cc", "direnv": "",  # the subcommand is what runs
}.items()}
# The same for commands that run one on another machine or in a container.
_REMOTE_OPTIONS = {
    "ssh": "BbcDEeFIiJLlmOopQRSWw".split(" "),
    "exec": ("cefHlnpuw ansi config container context detach-keys env env-file file host index kubeconfig log-level "
             "namespace parallel profile progress project-directory project-name user workdir").split(" "),
}
_CONTAINERS = ("docker", "docker-compose", "podman", "nerdctl", "kubectl")
# Options that make a wrapper do something else: look a name up, start empty, print help.
_WRAPPER_RUNS_NOTHING = {
    "command": ("-v", "-V"),
    "env": ("-i", "-", "--ignore-environment", "-S", "--help", "--version"),
}
_KEYWORDS = ("if", "then", "elif", "else", "while", "until", "do", "!",
             "elseif", "foreach", "try", "catch", "finally", "-not")  # PowerShell
_SHELLS = ("sh", "bash", "zsh", "dash", "ksh", "su")

# Commands that name files or print their own arguments, and never show what a file holds.
_NAMES_ONLY = (
    "echo", "printf", "test", "[", "[[", "ls", "stat", "du", "wc", "basename", "dirname", "realpath", "touch", "mkdir",
    "truncate", "chmod", "chown", "chgrp", "rm", "tee", "true", ":", "done", "fi", "code", "cursor", "nano", "open",
    "git rm", "git check-ignore", "git ls-files", "git status", "git reset", "git update-index",
    "direnv allow", "notify-send", "find",
    "write-host", "write-output", "test-path", "set-content", "add-content", "out-file", "new-item", "remove-item",
    "get-childitem", "gci", "dir",
)
# Except with these options: `find -exec cat {} +`, `wc --files0-from=.env`, which may be shortened.
_RUNS_OR_READS = re.compile(r"-(?:exec|ok|fprint)|--?files|--pathspec-f")
_SHOWS_A_DIFF = {"git status": re.compile(r"-\w*v|--verb"), "git reset": re.compile(r"-\w*p|--patc")}
# Of those, the ones that print file names. After `f=$(ls .env)`, `cat $f` shows the file.
_LISTS = ("ls", "find", "git ls-files", "realpath", "get-childitem", "gci", "dir")
_PRINTS_NOTHING = ("test", "[", "[[", "test-path")
# These put a name where the commands after them find it: `cd ~/.config/gh`, `for f in .env`.
_HOLDS_A_NAME = ("cd", "for")
# Commands to which their input is only text, neither file names nor code.
_FILTERS = ("cat", "head", "tail", "sort", "uniq", "wc", "tr", "cut")
# Commands whose last argument is written, not read.
_COPIES = ("cp", "mv", "ln", "install", "rsync", "scp", "copy", "copy-item", "move-item", "git mv")
# Of those, the ones that stay on this machine. Under another secret name a file is still guarded: `mv .env .env.bak`.
_LOCAL_COPIES = ("cp", "mv", "ln", "copy", "copy-item", "move-item", "git mv")
# What `git mv` may rename: `.env.sample`, `.env.local.example`, a certificate. And a target that is a folder.
_MAY_BE_RENAMED = re.compile(
    r"(?:.*/)?\.env\.(?:[\w-]+\.)?(?:sample|template|dist|defaults?|example)(?:\.\w+)?|.*\.(?:pem|key)")
_FOLDER = re.compile(r"(?:.*/)?\.{0,2}")
_PREFERENCE = re.compile(r"-(?:(?:error|warning)action|[ew]a)", re.IGNORECASE)  # PowerShell: `-ErrorAction Stop`
_GREPS = ("grep", "egrep", "fgrep", "git grep", "rg")
_PRINTS_FILES = (*_FILTERS, *_GREPS, "sed", "awk", "less", "more", "bat", "nl", "tac", "strings", "xxd", "od",
                 "hexdump", "base64", "jq", "yq", "diff", "get-content", "gc", "type", "select-string")
_INTERPRETER = re.compile(r"python[\d.]*|node|deno|bun|ruby|perl|php|[gm]?awk")
# Their options that take a value, as in _WRAPPERS.
_GREP_OPTIONS = {
    "grep": ("ABCDdefm after-context before-context context binary-files devices directories exclude exclude-dir "
             "exclude-from file group-separator include label max-count max-depth regexp threads").split(" "),
    "rg": ("ABCEMTdefgjmrt after-context before-context context color colors encoding engine file glob iglob "
           "max-columns max-count max-depth max-filesize regexp replace sort sortr threads type type-add "
           "type-not").split(" "),
}
# Commands that take a message, and the options it follows.
_MESSAGE = re.compile(r"-[a-z]*m|--message(?=$|=)")
_MESSAGES = {
    **dict.fromkeys(("git commit", "git tag", "git merge", "git stash", "git notes"), _MESSAGE),
    "gh": re.compile(r"-[bnt]|--(?:body|notes|title)(?=$|=)"),
    "glab": re.compile(r"-[dmt]|--(?:description|message|title)(?=$|=)"),
}
# Editing code that can only change text. Other sed commands read and write files, or run a program.
_SUBSTITUTE = r"s([^\w\s\\({\[<])(?:(?!\1)[^\\\n]|\\.)*\1(?:(?!\1)[^\\\n]|\\.)*\1[gIi\d]*(?=[\s;]|$)"
_EDITS = {
    "sed": re.compile(r"[\s;]*(?:(?:(?:\d{1,9}|\$|/(?:\\.|[^/\\\n])*/)[\s,]*){0,2}!?(?:" + _SUBSTITUTE
                      + r"|d(?=[\s;]|$)|[aic][^\n]*)[\s;]*|$)"),
    "perl": re.compile(r"[\s;]*(?:" + _SUBSTITUTE + r"[\s;]*|$)"),
}
# Perl also runs code inside a pattern: `@{[ ... ]}`, `$x[ ... ]`, `(?{ ... })`. `$1` and a final `$` do not.
_PERL_CODE = re.compile(r"@|\?\??\{|\$(?!(?:\d|\{\d\})(?![\[{-])|[/|)]|$)")
# A file that `source` loads. Anything else it prints line by line, as commands it cannot find.
_ENV_FILE = re.compile(r"(?:.*/)?\.env(?:\.\w+)*")
_VARIABLE = re.compile(r"\$(?:\{!?)?[A-Za-z_]")
_NO_LINES = re.compile(r"-[a-zA-Z]*[clL]|--count|--files-")  # a grep that prints numbers or names
_PRINT_CALL = re.compile(r"\b(?:printf?|puts|console\.log)\b")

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


def _powershell_as_shell(command: str) -> str:
    """The same line in the spelling the scanner reads: the escape is a backslash, and
    a variable is set as `NAME=value`, or as `name= command`."""
    command = command.replace("\\", "/").replace("`", "\\")
    command = re.sub(r"\$env:(\w+)[ \t]*=[ \t]*(?!=)", r"\1=", command, flags=re.IGNORECASE)
    return re.sub(r"\$(\w+)[ \t]*=[ \t]*(?!=)", r"\1= ", command)


# How much a text that a command is given can do: it is only stored or printed, a
# program reads it, or a shell runs it.
_DATA, _READ, _RUN = 0, 1, 2

_BREAKS = " \t\r\n;&|<>()"
_PLAIN = re.compile(r"[^ \t\r\n;&|<>()`'\"\\$]+")
_POWERSHELL_PLAIN = re.compile(r"[^ \t\r\n;&|<>(){}`'\"\\$]+")
_INERT = re.compile(r"[^`'\"\\$}]+")
_OPERATOR = re.compile(r"&>>?|<<<|<<-?|<[>&(]?|>[>|&(]?|\|\||\|&?|&&?|;;?&?|[()\n]")
_DELIMITER = re.compile(r"[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[^\s;&|<>()'\"\\])+)")
_ANSI_QUOTED = re.compile(r"\$'((?:\\.|[^'\\])*)'?", re.DOTALL)
_BACKTICKED = re.compile(r"`((?:\\.|[^`\\])*)`?", re.DOTALL)
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")
_INDEX = re.compile(r"\w+\[[^]`$\s]*\]\+?=")  # `a[1<<2]=3`
_OLD_ARITHMETIC = re.compile(r"\$\[[^]`$]*\]")
_FUNCTION_NAME = re.compile(r"[ \t]+[^\s(){};]+")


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

    budget = 0

    @classmethod
    def allow(cls, command):
        """Start on a new command. A text inside another is read again on its own, so
        nested ones could take their size times their depth. Past this they are refused."""
        cls.budget = 200000 + 5 * len(command)

    def __init__(self, text, outer=None, powershell=False):
        self.text, self.pos, self.heredocs = text, 0, []
        self.pipelines = outer.pipelines if outer else []
        self.powershell = outer.powershell if outer else powershell
        _Shell.budget -= len(text)
        if _Shell.budget < 0:
            raise RecursionError("nested too deeply")

    def commands(self, parent=None, owner=None, end=""):
        """Read commands up to the bracket `end`, or to the end of the text."""
        text = self.text
        line = None  # the pipeline being read; None starts a new one
        redirect, parens, test, case, cases = "", 0, False, False, 0
        pattern = False  # at the start of a case branch, where a bracket may open the pattern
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

            if self.powershell and text[self.pos] in "(){}":
                # Every bracket holds commands, also `if (...)` and `Get-Content (...)`.
                char = text[self.pos]
                self.pos += 1
                if char == end:
                    return
                if char in "({":
                    self.commands(line, None if fresh else command, ")" if char == "(" else "}")
                    if not fresh:
                        command.words.append(_Word("$()"))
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
                elif op == "(" and pattern:
                    pattern = False
                elif op == "(" and not parens and self._arithmetic(self.pos - 1, line, command):
                    pass
                elif op == "(" and fresh and not parens:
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
                    line[:], fresh, pattern = [_Command()], True, False  # the pattern of a case branch
                elif op == ")" and end == ")":
                    return
                elif op in ("|", "|&"):
                    line.append(_Command())
                    fresh = True
                elif op != "\n" or command.words or len(line) == 1:  # a line may end in `|`
                    line = None
                    pattern = pattern or cases > 0 and op in (";;", ";&", ";;&")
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
                elif fresh and word == "function":
                    name = _FUNCTION_NAME.match(text, self.pos)
                    self.pos = name.end() if name else self.pos
                    continue
                elif fresh:
                    test, case = word == "[[", word == "case"
                    cases -= word == "esac" and cases > 0
                elif case and word == "in":
                    case, cases, line, pattern = False, cases + 1, None, True
                    continue
            pattern = False
            fresh = fresh and word.bare and (word.lower() in _KEYWORDS or self.powershell and word.endswith("="))
            command.words.append(word)

    def _find(self, mark):
        at = self.text.find(mark, self.pos)
        return len(self.text) if at < 0 else at

    def _word(self, line, command):
        text, value, typed, bare = self.text, [], [], True
        breaks, plain_text = (_BREAKS + "{}", _POWERSHELL_PLAIN) if self.powershell else (_BREAKS, _PLAIN)
        index = _INDEX.match(text, self.pos)
        if index:
            value, typed, self.pos = [index.group()], [index.group()], index.end()
        while self.pos < len(text) and text[self.pos] not in breaks:
            char, plain = text[self.pos], plain_text.match(text, self.pos)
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
                part = self._substitution(line, command, False)
            value.append(part)
            typed.append(part)
        return _Word("".join(value), "".join(typed), bare) if value or not bare else None

    def _expand(self, stop, line, command, quoted=True):
        """Text in which only `\\`, `$` and backticks are special, up to `stop`. Within
        `${...}` a double quote is too, and a single one unless all of it is `quoted`."""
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
                parts.append(self._substitution(line, command, quoted))
            elif char == '"' and stop == "}":
                self.pos += 1
                parts.append(self._expand('"', line, command))
            elif char == "'" and not quoted:
                self.pos += 1
                close = self._find("'")
                parts.append(text[self.pos:close])
                self.pos = close + 1
            elif char == "\\":
                pair = text[self.pos:self.pos + 2]
                self.pos += 2
                parts.append("" if pair == "\\\n" else pair[1:] if pair[1:] in ("$", "`", '"', "\\") else pair)
            else:
                parts.append(char)
                self.pos += 1
        return "".join(parts)

    def _substitution(self, line, command, quoted):
        """What starts with `$` or a backtick. A command in it is read, not returned."""
        if self.text[self.pos] == "`":
            quoted = _BACKTICKED.match(self.text, self.pos)
            self.pos = quoted.end()
            inner = re.sub(r"\\([$`\\])", r"\1", quoted.group(1))
            _Shell(inner, self).commands(line, command)
            return "$()"
        if self.text.startswith("$((", self.pos) and self._arithmetic(self.pos + 1, line, command):
            return "$(())"
        if self.text.startswith("$(", self.pos):
            self.pos += 2
            self.commands(line, command, ")")
            return "$()"
        if self.text.startswith("${", self.pos):
            self.pos += 2
            return "${" + self._expand("}", line, command, quoted) + "}"
        old = _OLD_ARITHMETIC.match(self.text, self.pos)
        if old:
            self.pos = old.end()
            return old.group()
        self.pos += 1
        return "$"

    def _arithmetic(self, start, line, command):
        """Skip `((...))` at `start`, where `<<` is no heredoc. False if it is not that."""
        depth = 0
        if self.text.startswith("((", start) and not self.powershell:
            for paren in re.compile(r"[()]").finditer(self.text, start, start + 2000):
                depth += 1 if paren.group() == "(" else -1
                if depth == 1 and paren.start() > start:
                    if not self.text.startswith(")", paren.end()):
                        return False
                    self.pos = paren.end() + 1
                    _Shell(self.text[start + 2:paren.start()], self)._expand("", line, command)
                    return True
        return False

    def _read_heredocs(self, end):
        """Take the bodies that start on this line, so they are not read as commands."""
        heredocs, self.heredocs = self.heredocs, []
        for line, command, word, tabs in heredocs:
            stop = re.sub(r"\$(?=['\"])|['\"\\]", "", word)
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
                text = _Shell(text, self)._expand("", line, command)
            command.texts.append(_Word(text, bare=stop == word))


def _base(word: str) -> str:
    return word.split("/bin/")[-1]


def _takes_next(option: str, with_value: list) -> bool:
    """True if the option has its value in the next word: `-u me`, not `-ume`."""
    short, *long = with_value
    if option.startswith("--"):
        return len(option) > 2 and any(name.startswith(option[2:]) for name in long)
    letter = next((i for i, char in enumerate(option) if char in short), 0)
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
            i += _takes_next(word, _WRAPPERS[wrapper])
        elif wrapper in ("git", "direnv"):
            break
        elif _base(word).lower() in _WRAPPERS:  # macOS finds ENV as well
            wrapper = _base(word).lower()
        elif not (word.lower() in _KEYWORDS or _ASSIGNMENT.match(word)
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
    return (f"{wrapper} {name}" if wrapper in ("git", "direnv") else name), command.words[i + 1:]


def _only_names(name: str, args: list) -> bool:
    shows = _SHOWS_A_DIFF.get(name, _RUNS_OR_READS)
    return name in _NAMES_ONLY and not any(_RUNS_OR_READS.match(arg) or shows.match(arg) for arg in args)


def _remote(name: str, args: list):
    """Index in `args` of a command that runs elsewhere: `docker exec web cp a b`, `ssh host ls`."""
    if name != "ssh" and name not in _CONTAINERS:
        return None
    options = _REMOTE_OPTIONS["ssh" if name == "ssh" else "exec"]
    found, place, i = name == "ssh", False, 0
    while i < len(args):
        arg = args[i]
        if arg.startswith("-"):
            i += _takes_next(arg, options)
        elif place:
            return i
        elif found:
            place = True
        elif arg == "exec":
            found = True
        elif arg != "compose":
            return None
        i += 1
    return None


def _script_at(name: str, args: list):
    """Index of the script in the arguments of a shell: `-c X`, `-ce X`, `-c -- X`. Options end at
    `--` and at the first operand, but `su me -c X` has one before them."""
    code, i = False, 0
    while i < len(args):
        ends = args[i] in ("-", "--")
        if ends or not args[i].startswith(("-", "+")):
            if name != "su" or code:
                return i + ends if code and i + ends < len(args) else None
        code = code or bool(re.fullmatch(r"-[^\Wc]*c\w*", args[i]))
        i += 2 if re.fullmatch(r"[-+]\w*[oO]|--rcfile|--init-file", args[i]) else 1
    return None


def _scripts_of_script(name: str, args: list) -> list:
    """Indexes of what a shell script gets with a `-c` of its own, most likely to run it: `bash run.sh -c 'cp a b'`."""
    if name not in _SHELLS or not args or args[0].startswith("-"):
        return []
    return [i + 1 for i, arg in enumerate(args[:-1]) if arg == "-c"] if _script_at(name, args) is None else []


def _may_start_shell(script: str) -> bool:
    """True if a script could give its input to a shell: `cd x && sh`, `sudo -i`, `$SHELL`, or no script at all."""
    def shell(command, use):
        name = _name_and_args(command)[0]
        if use == _RUN and (_running(command.words)[0] == "xargs" or not _scripts(command, _DATA, _DATA)):
            return True
        return any(word[:1] == "$" or not name and _base(word) in (*_SHELLS, "sudo", "doas")
                   for word in ([name] if name else command.words))
    commands = _commands(script)
    return not commands or any(shell(command, use) for command, use, _ in commands)


def _stores_input(script: str) -> bool:
    """True if a shell that is given this script only saves its input: `cd app && cat > Dockerfile`."""
    commands = _commands(script)
    if any(use == _RUN for _, use, _ in commands):
        return False
    for command, _, _ in commands:  # the first one that takes the input takes all of it
        name, args = _name_and_args(command)
        if name == "tee" or name == "cat" and all(arg[:1] == "-" for arg in args) or _scripts(command, _DATA, _DATA):
            return _use(command, False) == _DATA
        if name not in ("cd", "set") and not _only_names(name, args):
            return False
    return False


@functools.lru_cache(maxsize=None)  # one command can own thousands of substitutions
def _use(command: _Command, as_words: bool) -> int:
    """What the command does with text it gets, on its input or as words."""
    name, args = _name_and_args(command)
    if not as_words and name != "eval" and any(_stores_input(s[0]) for s in _scripts(command, _DATA, _DATA)):
        return _DATA
    if name in _SHELLS or name in ("eval", "source", ".", "ssh"):
        return _RUN
    if not name or name in _MESSAGES or _only_names(name, args):
        return _DATA
    if (name in _FILTERS and not as_words and _running(command.words)[0] != "xargs"
            and not any(_RUNS_OR_READS.match(arg) for arg in args)):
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


def _scripts(command: _Command, use: int, after: int) -> list:
    """Texts that this command hands to a shell, each with what becomes of the output and
    whether that shell runs elsewhere; 2 if the text is only sent to a program there."""
    name, args = _name_and_args(command)
    scripts = []
    if name == "eval":  # `eval eval x` in one step, or each `eval` is a text of its own
        words = itertools.dropwhile(lambda arg: arg in ("eval", "--"), args)
        scripts.append((" ".join(words), after, False))
    if name in _SHELLS and _script_at(name, args) is not None:
        scripts.append((args[_script_at(name, args)], after, False))
    start = _remote(name, args)
    if start is not None:
        words = args[start:] if name == "ssh" else map(shlex.quote, args[start:])
        scripts.append((" ".join(words), after, True))
    if use == _RUN:
        # An `ENV A=1` that `ssh host docker build -` gets prints nothing.
        away = 2 * (bool(scripts) and after != _RUN and _running(command.words)[0] != "xargs"
                    and not _may_start_shell(scripts[0][0]))
        scripts += [(text, _DATA, away) for text in command.texts]
        if name in ("echo", "printf"):  # `echo "..." | sh`
            scripts.append((" ".join(args).replace("\\n", "\n"), _DATA, False))
    return scripts


@functools.lru_cache(maxsize=None)
def _commands(text: str, powershell: bool = False) -> tuple:
    """Every simple command in shell text with what becomes of its texts and whether it
    runs elsewhere, also those in groups, substitutions and scripts handed to a shell.

    A regex cannot tell `rm -r a && cp -f b c` from `rm -r a -f`; this can.
    """
    found, todo = [], [(text, _DATA, False)]
    while todo:
        text, output, elsewhere = todo.pop()
        shell = _Shell(text, powershell=powershell)
        shell.commands()
        for line in shell.pipelines:
            after = max(output, _uses(line)[0])
            for command in reversed(line):  # a text goes to the command itself and those after it
                use = max(after, _use(command, False))
                command.line = line  # `_prints_env_file` asks where its output goes
                found.append((command, use, elsewhere))
                todo += [(script, then, max(elsewhere, remote))
                         for script, then, remote in _scripts(command, use, after)]
                name, args = _name_and_args(command)
                todo += [(args[i], after, 2) for i in _scripts_of_script(name, args)]
                after = use
    return tuple(found)


def _dumps_environment(commands: tuple) -> bool:
    """True if any command here prints the whole environment."""
    for command, _, elsewhere in commands:
        if elsewhere:
            continue
        if _running(command.words) == ("env", len(command.words)):
            return True
        name, args = _name_and_args(command)
        if name in ("export", "declare", "typeset") and all(re.fullmatch(r"-[px]+", a) for a in args):
            return True
    return False


def _keeps_names(command: _Command) -> bool:
    """True if a command shows no file, whatever directory or variable it is used with."""
    name, args = _name_and_args(command)
    return (not name or name in _HOLDS_A_NAME or _only_names(name, args)) and not command.reads


def _prints_in_code(text: str) -> bool:
    """True if a statement of a program prints a variable that the shell has filled in: `print("$DATABASE_URL")`."""
    calls = ((_PRINT_CALL.search(line), line) for line in re.split(r"[\n;]", text))
    return any(call and _VARIABLE.search(line, call.end()) for call, line in calls)


def _prints_variables(command: _Command) -> bool:
    """True if a command would show a variable that `source .env` has set."""
    name, args = _name_and_args(command)
    if name == "set":
        return not args or not all(re.fullmatch(r"[-+][aefmuo]+|allexport|errexit|nounset|pipefail", a) for a in args)
    if name in ("declare", "typeset", "readonly", "local", "compgen"):
        return True
    if name in _SHELLS and (any(re.fullmatch(r"-[^\Wxv]*[xv]\w*", arg) for arg in args) or any(
            arg in ("xtrace", "verbose", "--xtrace", "--verbose") for arg in args[:_script_at(name, args) or 0])):
        return True
    if not command.writes and not command.line.owner:  # its output is seen
        if _INTERPRETER.fullmatch(name) and any(text.bare and _prints_in_code(text) for text in command.texts):
            return True
        last = _name_and_args(command.line[-1])[0]  # not `grep -o , <<< "$X" | wc -l`, nor `| xargs ping`
        if ((name in _GREPS and not _grep_options(name, args)[0] or name in ("sed", "awk"))
                and last in _PRINTS_FILES and last != "wc"):
            return any(map(_VARIABLE.search, command.texts))
    texts = [*args, *command.texts]
    return ((_only_names(name, args) or name in _FILTERS) and name not in _PRINTS_NOTHING
            and any(map(_VARIABLE.search, texts)))


def _prints_env_file(command: _Command) -> bool:
    """True if a command would show what `--env-file` loads, or is a `docker inspect` that shows it:
    its format decides, or else the first `jq` or `grep` that it is piped to."""
    name, args = _name_and_args(command)
    if name in _CONTAINERS and "inspect" in (args[:1] if args[:1] != ["container"] else args[1:2]):
        picks = [arg for arg in args if "{{" in arg]
        for name, args in map(_name_and_args, command.line[command.line.index(command) + 1:]):
            if not picks and (name == "jq" or name in _GREPS):
                picks = [arg for arg in args if arg[:1] != "-"]
        return not command.writes and (not picks or any(map(_PICKS_ENV.search, picks)))
    if not any(arg.startswith("--env-file") for arg in args):
        return False
    before, i = set(), 0
    while i < len(args) and args[i] not in ("exec", "run"):  # not `exec web npm config`
        before.add(args[i])
        i += 1 + (args[i].startswith("-") and _takes_next(args[i], _REMOTE_OPTIONS["exec"]))
    if before & {"config", "convert"} and not before & _CONFIG_WITHOUT_VALUES:
        return True
    scripts = [_name_and_args(inner) for arg in args if "$" in arg for inner, _, _ in _commands(arg)]
    return bool(_PRINTS_ENV_FILE.search(" ".join(args))) or any(
        inner in ("echo", "printf") and re.search(r"\$\{?[A-Z]", " ".join(words)) for inner, words in scripts)


def _values(args: list, letters: str, long: str) -> tuple:
    """(indexes, values) of an option that may be `-e X`, `-ne X`, `-eX`, `--long X` or `--long=X`.
    `letters` are those that may stand before the e because they take no value."""
    option, where, values = re.compile(rf"-[{letters}]*e|--(?:{long})(?:=|$)"), [], []
    for i, arg in enumerate(args):
        match = option.match(arg)
        if match:
            glued = match.end() < len(arg)
            where.append(i if glued else i + 1)
            values.append(arg[match.end():] if glued else "".join(args[i + 1:i + 2]))
    return where, values


def _hidden_code(name: str, args: list, operands: list) -> set:
    """Indexes in the arguments of sed or perl that cannot show a file: the code, and the
    files too if they are edited in place."""
    refused, letters = (r"-[a-z0-9]*f|--file|--d|--$", "nErsuz") if name == "sed" else (r"-\w*[fA-Z]|--", "0-9lnp")
    if any(re.match(refused, arg) for arg in args):
        return set()
    files = [i for i in operands if args[i]]  # `sed -i ''` on macOS
    code, values = _values(args, letters, "expression")
    if code:
        files = [i for i in files if i not in code]
        if name == "perl" and any(map(_PERL_CODE.search, values)):
            return set()
    elif name == "sed":
        code, values = files[:1], [args[i] for i in files[:1]]
    for text in values:
        at = 0
        while at < len(text):  # one command at a time, so that no text is tried in every way
            edit = _EDITS[name].match(text, at)
            if not edit or edit.end() == at:
                return set()
            at = edit.end()
    # Only before the first file: after it, `-i` is a file name to the sed of macOS.
    # What follows the i names a copy: `.env.bak` is guarded, `.envbak` is not. `-iE` and `-ie` are meant as options.
    in_place = re.compile(rf"(?:-[{letters}]*i(?:[{letters}e]+$)?|--in-place=?)(.*)", re.DOTALL)
    copies = [match.group(1) for match in map(in_place.match, args[:files[0] if files else None]) if match]
    if code and copies and not any(_names_secret(args[i]) and not _names_secret(args[i] + suffix)
                                   for i in files for suffix in set(copies) if suffix):
        return set(range(len(args)))
    return set(code) if name == "sed" else set()


def _grep_options(name: str, args: list) -> tuple:
    """(True if a grep prints nothing, as with -q; indexes of the values of its options)."""
    options = _GREP_OPTIONS["rg" if name == "rg" else "grep"]
    quiet, values, i = False, set(), 0
    while i < len(args) and args[i] != "--":
        if args[i].startswith("-"):
            quiet = quiet or bool(re.fullmatch(rf"-[^\Wq{options[0]}]*q\w*|--quiet|--silent", args[i]))
            if _takes_next(args[i], options):
                i += 1
                values.add(i)
        i += 1
    return quiet, values


def _hidden_in_grep(name: str, args: list, operands: list) -> set:
    """Indexes in the arguments of a grep that show no file: the patterns, `-g '!.env'`, and with -q every file."""
    quiet, values = _grep_options(name, args)
    if quiet:
        return set(operands)
    # In rg, -r and -E take a value.
    patterns, _ = _values(args, "abchilnoqsvwxzFGHILPUV" + "rRE" * (name != "rg"), "reg(?:exp|ex|e)?")
    if not patterns and not any(re.match(r"-[a-zA-Z]*f|--file", arg) for arg in args):
        patterns = [i for i in operands if i not in values][:1]
    return {*patterns, *(i for i, arg in enumerate(args) if re.match(r"(?:-g|--i?glob=)?!", arg))}


def _is_mount(option: str, value: str) -> bool:
    """True for a mount that keeps the name, `-v ~/.kube/config:/root/.kube/config`: a read
    of that file inside is then seen as well. Also one from a file that is no secret."""
    if not re.match(r"-v$|--(?:volume|mount)(?:=|$)", option):
        return False
    secret = [_names_secret(part) for part in re.split(r"[:,]", value) if len(part) > 1]
    return sum(secret) > 1 or "mount" not in option and secret[:1] != [True]


def _link_targets(args: list) -> set:
    """Indexes of the secret that PowerShell's New-Item gives another name, by a link to it."""
    kind = re.compile(r"(?:-\w+:)?(?:symboliclink|hardlink|junction)", re.IGNORECASE)
    secrets = {i for i, arg in enumerate(args) if _names_secret(arg)}
    if len(secrets) != 1 or not any(map(kind.fullmatch, args)):
        return set()  # `-Path app/.env -Target .env` keeps the name
    return {i for i in secrets if re.match(r"-(?:ta|va)\w*:", args[i], re.I)
            or i and re.fullmatch(r"-(?:ta|va)\w*", args[i - 1], re.I)}


def _shown(command: _Command, use: int, quiet: bool = False, loads: bool = False,
           prints: bool = False) -> list:
    """The words and texts of a command, minus those that cannot show a file's content.

    `[ -f .env ] || cp .env.example .env` is how a project is set up from its template:
    the first half only tests for the file, the second only writes it. `quiet`: no command
    in the line shows a file. `loads`: none shows a variable, so it may `source .env`.
    `prints`: one shows what `--env-file .env` loads.
    """
    name, args = _name_and_args(command)
    operands = [i for i, arg in enumerate(args) if arg == "-" or not arg.startswith("-")]
    hidden, remote = set(), _remote(name, args)
    if remote is not None:  # read on its own
        hidden.update(range(remote, len(args)))
    for i, arg in enumerate(args):
        option = _POINTS_AT_FILE.match(arg)
        if option and not (prints and arg.startswith("--env-file")):
            hidden.add(i if option.end() < len(arg) else i + 1)
        elif name in _CONTAINERS and _is_mount(arg, arg.partition("=")[2] or "".join(args[i + 1:i + 2])):
            hidden.add(i if "=" in arg else i + 1)

    if (name == "eval" or name in _PRINTS_NOTHING or name in _HOLDS_A_NAME and quiet
            or _only_names(name, args) and use == _DATA or name == "npm" and args[:2] == ["pkg", "set"]):
        hidden.update(range(len(args)))
        if name == "new-item":
            hidden -= _link_targets(args)
    elif name in ("source", ".") and loads and args and _ENV_FILE.fullmatch(args[0]):
        hidden.add(0)
    elif name in _SHELLS:  # the script is read on its own
        hidden.update((_script_at(name, args), *_scripts_of_script(name, args)))
    elif name in _COPIES or name in _CONTAINERS and args[:1] == ["cp"]:
        named = [i + 1 for i, arg in enumerate(args) if re.fullmatch(r"-des\w*", arg, re.IGNORECASE)]
        if name == "git mv":
            folder = len(operands) > 2 or any(_FOLDER.fullmatch(args[i]) for i in operands[1:])
            hidden.update(i for i in operands if folder or _MAY_BE_RENAMED.fullmatch(args[i]))
        if named or name in ("rsync", "scp") or not any(
                re.match(r"-[a-zA-Z]*t|--t", arg) and not _PREFERENCE.fullmatch(arg) for arg in args):
            files = [i for i in operands if not (i and _PREFERENCE.fullmatch(args[i - 1]))]
            target = named or files[1:][-1:]
            hidden.update(target)
            if name in _LOCAL_COPIES and any(_names_secret(args[i]) for i in target if i < len(args)):
                hidden.update(operands)
    elif name in _GREPS:
        hidden.update(_hidden_in_grep(name, args, operands))
    elif name in _EDITS:
        hidden.update(_hidden_code(name, args, operands))
    elif name == "curl":
        hidden.update(i + 1 for i, arg in enumerate(args) if re.fullmatch(r"-[a-zA-Z]*o|--output", arg))
    elif name in _MESSAGES:
        for i, arg in enumerate(args):
            option = _MESSAGES[name].match(arg)
            if option:
                hidden.add(i + 1 if option.end() == len(arg) else i)
            elif arg in ("-f", "--raw-field") and re.match(r"\w+=", "".join(args[i + 1:i + 2])):
                hidden.add(i + 1)  # `gh api -f body=...`

    first = _running(command.words)[1] + 1
    shown = [word for i, word in enumerate(command.words, -first)
             if i not in hidden and not (i < 0 and _POINTS_AT_FILE.match(word))]
    # What is written is not shown, but the last word before it is not the end of the line.
    return shown + command.reads + [_Word(">")] * bool(command.writes) + command.texts * (use == _READ)


def _all_shown(commands: tuple) -> list:
    quiet = all(_keeps_names(command) for command, _, _ in commands)
    loads = not any(_prints_variables(command) for command, _, _ in commands)
    prints = (any(_prints_env_file(command) for command, _, _ in commands)
              or _dumps_environment([(command, use, away == 2) for command, use, away in commands]))
    shown, used = [], set()
    for command, use, _ in commands:
        words = _shown(command, use, quiet, loads, prints)
        shown += words
        name, args = _name_and_args(command)
        if name in _PRINTS_FILES and not (name in _GREPS and any(_NO_LINES.match(arg) for arg in args)):
            used.update(name for word in words for name in re.findall(r"\$\{?([A-Za-z_]\w*)", word))
    for command, _, _ in commands:
        if _name_and_args(command)[0] in _LISTS and used & _held_in(command):
            shown += _listed(command.words)
    return shown


def _listed(words: list) -> list:
    """The words of a list without what it leaves out: `! -name .env`, `-path ./.env -prune`, `':!.env'`."""
    start = max((i for i, word in enumerate(words) if word == "-prune"), default=0)
    return [word for i, word in enumerate(words) if i >= start and not word.startswith((":!", ":^", ":(exclude"))
            and words[max(i - 2, 0)] not in ("!", "-not") and words[max(i - 1, 0)].lower() != "-exclude"]


@functools.lru_cache(maxsize=None)  # one command can own thousands of substitutions
def _assigned(command: _Command) -> frozenset:
    """Variables that a command sets to the output of another: `f=$()`, or `f=` for `$f = ...` in PowerShell."""
    found = (re.match(r"([A-Za-z_]\w*)\+?=(?:$|.*\$\(\))", word, re.DOTALL) for word in command.words)
    return frozenset(match.group(1) for match in found if match)


def _held_in(command: _Command) -> frozenset:
    """Variables that hold what a command prints: `f=$(ls .env | head -1)`, or `$f = ls .env` in PowerShell."""
    line = command.line
    if _name_and_args(line[-1])[0] == "wc":
        return frozenset()
    if line.owner:
        return _assigned(line.owner)
    return _assigned(command) | (_assigned(line.parent[0]) if line.parent else frozenset())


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
        # Beside a template, only the words can tell a real env file that is read
        # from one that is set up.
        if not _TEMPLATE.search(raw) and any(SECRET_PATH.search(text) for text in texts):
            return True
        commands = _read(tool_name, command)
        if _dumps_environment(commands):
            return True
        shown = _all_shown(commands)
        return (_names_secret(" ".join(shown).replace("\\", "/"))
                or _names_secret(" ".join(word.typed for word in shown).replace("\\", "/")))

    return False


def _read(tool_name: str, command: str) -> tuple:
    """The commands in what the tool was given."""
    _Shell.allow(command)
    if tool_name == "PowerShell":
        return _commands(_powershell_as_shell(command), True)
    return _commands(command)


def _has_recursive_force_rm(commands: tuple, given: str) -> bool:
    """True if one `rm` gets both flags: together, apart, long, short or quoted."""
    for command, use, _ in commands:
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
        # A command handed over as one string: `watch "rm -r -f x"`.
        for word in _shown(command, use):
            if word != given and re.search(r"\s", word) and _has_recursive_force_rm(_commands(word), word):
                return True
    return False


def _names_joined_rm(command: str) -> bool:
    """True if the text holds an rm with joined flags. It also sees one that is not a
    shell word, such as ["rm", "-rf", path] in a script."""
    after_rm = re.split(r"\brm\b", " ".join(command.lower().split()), maxsplit=1)[1:]
    return any(
        re.search(r"-(?=[a-z]*r)(?=[a-z]*f)", text) or ("--recursive" in text and "--force" in text)
        for text in after_rm
    )


def is_dangerous_rm(tool_name: str, tool_input: dict) -> bool:
    """True if a shell command is a recursive-force delete (rm -rf and variants)."""
    if tool_name not in ("Bash", "PowerShell"):
        return False
    command = str(tool_input.get("command", ""))
    return _names_joined_rm(command) or _has_recursive_force_rm(_read(tool_name, command), command)


def _give_up(*_signal) -> None:
    """Refuse a command that takes too long to read. Ends the process at once: an exception
    could be caught on its way out, and the command would pass."""
    try:
        os.write(2, b"BLOCKED: this command takes too long to check. Split it into smaller ones.\n")
    finally:
        os._exit(2)


def main() -> None:
    timer = threading.Timer(GIVE_UP_AFTER, _give_up)
    timer.daemon = True
    has_signal = hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
    try:
        try:
            if has_signal:  # it also ends one long `re` call, which keeps every other thread waiting
                signal.signal(signal.SIGALRM, _give_up)
                signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGALRM])  # a parent may have blocked it
                signal.setitimer(signal.ITIMER_REAL, GIVE_UP_AFTER)
            else:  # Windows, or a caller's thread
                timer.start()
        except RuntimeError:  # no thread to be had: check without the limit
            pass
        data = json.load(sys.stdin)
        tool_name = data.get("tool_name", "")
        tool_input = data.get("tool_input", {}) or {}

        # is_dangerous_rm comes first: its plain text check is quick, and must not be
        # lost to an error in the longer one.
        if is_dangerous_rm(tool_name, tool_input):
            print(BLOCKED_RM_MESSAGE, file=sys.stderr)
            sys.exit(2)

        if is_secret_access(tool_name, tool_input):
            # exit 2 = block the tool; stderr goes back to the agent as the reason.
            print(BLOCKED_ENV_MESSAGE, file=sys.stderr)
            sys.exit(2)

        sys.exit(0)  # allow

    except RecursionError:
        # Nested hundreds deep: no ordinary command, and not one we can read.
        print("BLOCKED: this command is nested too deeply to check.", file=sys.stderr)
        sys.exit(2)

    except Exception:
        # Fail open - never let a hook error stop the agent from working.
        sys.exit(0)

    finally:
        timer.cancel()
        if has_signal:
            signal.setitimer(signal.ITIMER_REAL, 0)


if __name__ == "__main__":
    main()
