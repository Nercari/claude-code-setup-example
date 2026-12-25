#!/usr/bin/env python3
"""PreToolUse hook: block changes to protected paths. Standard library only.

Claude Code sends the tool call as JSON on stdin. Exit code 2 blocks the call
and the message on stderr is shown to Claude. Exit 0 lets the normal
permission flow continue.

What it does
- File tools (Edit, Write, MultiEdit): blocks secrets files, and blocks files
  that already exist in a migrations folder. A new migration file is allowed.
- Bash: finds the files a command would write, move or delete (redirects, tee,
  sed -i, mv, cp, rm, git restore and so on) and applies the same rules.
  Reading a protected file is not blocked here.

What it does when it is not sure
- A Bash command that names a protected path but cannot be read, or that hands
  the path to a program this file does not know, is blocked.
- Unreadable hook input is allowed: a broken hook must not freeze all work.

What it cannot see
- What a script, Makefile or other program does once it runs.
- Paths built at run time that never spell out the protected name, and changes
  to a whole tree such as `git reset --hard` or unpacking an archive over it.
- Every way to write a shell command. It reads the common ones, and an unusual
  one can get past it.
It is a guard against mistakes, not a sandbox.
"""
import glob
import json
import os
import re
import sys

# Directory names that are protected anywhere in the path.
PROTECTED_DIRS = {"migrations"}
# File names (regex) that are protected. .env.example is allowed on purpose.
PROTECTED_FILES = [re.compile(r"^\.env$"), re.compile(r"^\.env\.(?!example$).+")]
# The same names, looked for in free text when a command cannot be resolved.
MENTION = re.compile(r"\b(?:%s)\b|(?<![\w)\]])\.env(?!\w)(?!\.example\b)" % "|".join(sorted(PROTECTED_DIRS)), re.I)

DYN = "\0"  # marks a live "$" or backtick, as opposed to a quoted one
SEPARATORS = {";", ";;", "&", "&&", "|", "||", "|&", "(", ")", "\n"}
OUTPUT_REDIRECTS = {">", ">>", ">|", ">&", "&>", "&>>", "<>"}
OPERATORS = sorted(SEPARATORS | OUTPUT_REDIRECTS | {"<", "<&", "<<", "<<-", "<<<"}, key=len, reverse=True)
HEREDOC_NAME = re.compile(r"[ \t]*(['\"]?)([^\s'\"<>|&;()]+)\1")

KEYWORDS = {"{", "}", "!", "if", "then", "elif", "else", "fi", "do", "done", "while", "until", "esac"}
WRAPPERS = {"sudo", "doas", "env", "command", "builtin", "exec", "nohup", "nice", "time", "timeout", "stdbuf", "xargs"}
# Their options that take the next word as a value.
WRAPPER_VALUES = {
    "sudo": {"-u", "-g", "-h", "-p", "-D", "-R", "-T", "-C"}, "doas": {"-u", "-C"}, "nice": {"-n"}, "exec": {"-a"},
    "env": {"-C", "--chdir", "-u", "--unset"}, "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "time": {"-f", "-o"}, "stdbuf": {"-i", "-o", "-e"}, "xargs": {"-I", "-n", "-P", "-L", "-d", "-s", "-a", "-E"},
}
# Folders of installed or generated files: a `migrations` folder in there is not the project's own.
GENERATED = {"node_modules", ".venv", "venv", "site-packages", ".git", "__pycache__"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
INTERPRETERS = re.compile(r"^(python[\d.]*|node|deno|bun|ruby|perl|php)$")
# Every path argument of these is changed.
CHANGERS = {
    "rm", "unlink", "rmdir", "shred", "truncate", "touch", "chmod", "chown", "chgrp", "tee", "sponge", "patch",
    "ed", "ex", "vi", "vim", "nvim", "nano", "emacs", "gzip", "gunzip", "bzip2", "xz", "dos2unix", "unix2dos",
}
# Only the destination of these is changed (mv and hard links also touch the source).
COPIERS = {"cp", "mv", "ln", "install", "rsync", "scp"}
GIT_CHANGERS = {"checkout", "restore", "rm", "clean"}
OUTPUT_OPTIONS = {
    "sort": ("-o", "--output"),
    "curl": ("-o", "--output"),
    "wget": ("-O", "--output-document", "-P", "--directory-prefix"),
}
READERS = {
    "cat", "bat", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "ls", "tree", "wc", "file", "stat",
    "du", "diff", "cmp", "comm", "md5sum", "sha1sum", "sha256sum", "cksum", "cut", "tr", "nl", "od", "xxd", "hexdump",
    "strings", "column", "jq", "echo", "printf", "test", "[", "[[", "true", "false", ":", "mkdir", "pwd", "basename",
    "dirname", "realpath", "readlink", "source", ".", "export", "set", "for", "case", "select", "psql", "mysql",
    "sqlite3", "docker", "gh", "sort", "curl", "wget",
}
KNOWN = CHANGERS | COPIERS | SHELLS | READERS | WRAPPERS | {"sed", "awk", "gawk", "dd", "git", "find", "tar", "unzip", "eval"}
WRITES_IN_CODE = re.compile(
    r"open\([^)]*,\s*(?:mode\s*=\s*)?['\"][^'\"]*[wax+]|write|put_contents|append(?:File|_)|unlink|remove|rename|replace\(|rmtree"
    r"|shutil|truncate|touch|copy|delete|chmod|system|subprocess|\bspawn|\bexec(?:File|Sync|FileSync)?\(", re.I)


class Blocked(Exception):
    """Raised with the reason as its message."""


def protected_reason(path, cwd="."):
    """Return why changing `path` is not allowed, else None. A new file in a migrations folder we can see is fine."""
    full = os.path.join(os.path.abspath(cwd), os.path.expanduser(path))
    root = os.environ.get("CLAUDE_PROJECT_DIR")
    # The path as written, and where it really leads if a symlink is involved.
    for real in (os.path.normpath, os.path.realpath):
        target = real(full)
        inside = target
        if root and (target + os.sep).startswith(real(root) + os.sep):
            inside = target[len(real(root)):]
        parts = [p.casefold() for p in inside.replace(os.sep, "/").split("/") if p]
        for i, part in enumerate(parts):
            if part not in PROTECTED_DIRS:
                continue
            exists = os.path.lexists(target)
            if i == len(parts) - 1:
                if exists:
                    return f"'{part}/' is protected (applied migrations are never edited)"
            elif exists or not os.path.isdir(os.path.dirname(target)) or re.search(r"[*?\[{]", inside):
                return f"'{part}/' is protected (applied migrations are never edited, only new files are added)"
        if parts and any(p.match(parts[-1]) for p in PROTECTED_FILES):
            return f"'{parts[-1]}' holds secrets and is protected"
    return None


# --- Reading a shell command -------------------------------------------------

def closing_paren(text, start):
    """Index of the ')' that closes the '(' at text[start]."""
    depth, quote, i = 0, "", start
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if c == quote[-1] else quote
        elif c in "'\"":
            quote = "$'" if c == "'" and text[i - 1:i] == "$" else c
        elif text.startswith("<<", i) and not text.startswith("<<<", i):
            name = HEREDOC_NAME.match(text, i + 2 + text.startswith("<<-", i))
            end = name and re.compile(r"\n[ \t]*%s(?=[ \t]*(\n|\)|$))" % re.escape(name.group(2))).search(text, name.end())
            i = end.end() - 1 if end else i + 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    raise ValueError("unclosed (")


def substitutions(text):
    """The commands in the live $(...) and backticks of an unquoted heredoc body."""
    found, i = [], 0
    while i < len(text):
        if text[i] == "\\":
            i += 1
        elif text.startswith("$(", i) or text[i] == "`":
            start = i + (2 if text[i] == "$" else 1)
            i = closing_paren(text, i + 1) if text[i] == "$" else text.index("`", start)
            found.append(text[start:i])
        i += 1
    return found


def tokenize(text):
    """Split a command into (kind, value) tokens: 'op', 'word', 'stdin'.

    Also return the nested $(...) commands, each with the index of the token it belongs to."""
    tokens, nested, heredocs = [], [], []
    word, quoted, i = None, False, 0

    def end_word():
        nonlocal word, quoted
        if word is not None:
            tokens.append(("word", word))
        word, quoted = None, False

    def dollar(i):
        """Read a live `$` or backtick at i. Return (text to add, next index)."""
        if text[i] == "`":
            end = text.index("`", i + 1)
            nested.append((len(tokens), text[i + 1:end]))
            return DYN + "()", end + 1
        if text.startswith("$(", i):
            end = closing_paren(text, i + 1)
            nested.append((len(tokens), text[i + 2:end]))
            return DYN + "()", end + 1
        return DYN, i + 1

    while i < len(text):
        c = text[i]
        if c == "\\":
            if text[i + 1:i + 2] != "\n":
                word, quoted = (word or "") + text[i + 1:i + 2], True
            i += 2
        elif text.startswith("$'", i):  # here a backslash escapes, unlike in plain '...'
            word, quoted, i = word or "", True, i + 2
            while text[i] != "'":
                i += text[i] == "\\"
                word, i = word + text[i], i + 1
            i += 1
        elif c == "'":
            end = text.index("'", i + 1)
            word, quoted, i = (word or "") + text[i + 1:end], True, end + 1
        elif c == '"':
            word, quoted, i = word or "", True, i + 1
            while text[i] != '"':  # IndexError when unclosed: the caller treats it as unreadable
                if text[i] == "\\" and text[i + 1] in '$`"\\\n':
                    word, i = word + text[i + 1].strip("\n"), i + 2
                elif text[i] in "$`":
                    add, i = dollar(i)
                    word += add
                else:
                    word, i = word + text[i], i + 1
            i += 1
        elif c in "$`":
            add, i = dollar(i)
            word = (word or "") + add
        elif c in " \t\r":
            end_word()
            i += 1
        elif c == "#" and word is None:
            while i < len(text) and text[i] != "\n":
                i += 1
        else:
            op = next((o for o in OPERATORS if text.startswith(o, i)), None)
            if op is None:
                word, i = (word or "") + c, i + 1
                continue
            if op[0] in "<>" and word is not None and word.isdigit() and not quoted:
                word = None  # the 2 in `2>file`
            end_word()
            i += len(op)
            if op in ("<<", "<<-"):
                name = HEREDOC_NAME.match(text, i)
                if not name:
                    raise ValueError("heredoc without a delimiter")
                heredocs.append((len(tokens), name.group(2).lstrip("\\"), op == "<<-", bool(name.group(1)) or "\\" in name.group(2)))
                tokens.append(("stdin", ""))
                i = name.end()
                continue
            tokens.append(("op", op))
            if op == "\n":
                for index, end_mark, strip_tabs, literal in heredocs:
                    body = []
                    while i < len(text):
                        line = text[i:].partition("\n")[0]
                        i += len(line) + 1
                        if (line.lstrip("\t") if strip_tabs else line) == end_mark:
                            break
                        body.append(line)
                    tokens[index] = ("stdin", "\n".join(body))
                    if not literal:  # the shell runs the $(...) in this text too
                        nested += [(index, inner) for inner in substitutions(tokens[index][1])]
                heredocs = []
    end_word()
    return tokens, nested


class ShellCheck:
    """Walk one shell command and raise Blocked if it would change a protected path."""

    def __init__(self, text, cwd, variables=None, around="", lost=False):
        self.text, self.cwd = text, cwd
        self.lost = lost  # it moved to a folder whose name is not known before it runs
        self.around = around  # the command that this one is part of
        self.vars = dict(variables or {})

    def run(self):
        tokens, nested = tokenize(self.text)
        argv, stdin, redirects, saved, piped = [], [], [], [], False
        tokens.append(("op", ";"))
        i = 0
        while i < len(tokens):
            kind, value = tokens[i]
            if kind == "word":
                argv.append(value)
            elif kind == "stdin":
                stdin.append(value)
            elif value in SEPARATORS:
                for inner in [text for at, text in nested if at <= i]:
                    self.recurse(inner)
                nested = [(at, text) for at, text in nested if at > i]
                for target in redirects:
                    self.check(target)
                self.command([self.resolve(a) for a in argv], stdin, piped)
                argv, stdin, redirects, piped = [], [], [], value in ("|", "|&")
                if value == "(":
                    saved.append((self.cwd, self.lost))
                elif value == ")" and saved:
                    self.cwd, self.lost = saved.pop()
            elif tokens[i + 1][0] == "word":  # a redirect and its target
                i += 1
                target = self.resolve(tokens[i][1])
                if value == "<<<":
                    stdin.append(target)
                elif value in OUTPUT_REDIRECTS and not (value == ">&" and re.fullmatch(r"\d+|-", target)):
                    redirects.append(target)
            i += 1

    def recurse(self, text, variables=()):
        ShellCheck(text.replace(DYN, "$"), self.cwd, {**self.vars, **dict(variables)},
                   f"{self.around}\n{self.text}", self.lost).run()

    def resolve(self, word):
        def value(m):
            name = m.group(1) or m.group(2)
            return self.vars.get(name, os.environ.get(name, m.group(0)))
        return re.sub(DYN + r"(?:(\w+)|\{(\w+)\})", value, word)

    def mentions(self, text):
        """True if the text names a protected path, or the command already works inside one."""
        inside = {p.casefold() for p in self.cwd.replace(os.sep, "/").split("/")} & PROTECTED_DIRS
        return bool(inside or MENTION.search(text))

    def unsure(self, what):
        if self.mentions(f"{self.around}\n{self.text}"):
            raise Blocked(f"the command names a protected path and {what}")

    def expand(self, word):
        if DYN in word:
            self.unsure("its target cannot be read before it runs")
            return []
        if re.search(r"[*?\[]", word):
            word = os.path.expanduser(word)
            return glob.glob(word if os.path.isabs(word) else os.path.join(glob.escape(self.cwd), word)) or [word]
        return [word]

    def go(self, folder):
        """Move to another folder, as `cd` does."""
        if DYN in folder:
            self.lost = True
        else:
            self.lost = self.lost and not os.path.isabs(os.path.expanduser(folder))
            self.cwd = os.path.normpath(os.path.join(self.cwd, os.path.expanduser(folder)))

    def check(self, word, whole_tree=False):
        for path in self.expand(word):
            if self.lost and not os.path.isabs(os.path.expanduser(path)) and not MENTION.search(path):
                self.unsure("the folder it works in cannot be read before it runs")
            reason = protected_reason(path, self.cwd)
            if reason:
                raise Blocked(reason)
            full = os.path.join(self.cwd, os.path.expanduser(path))
            if whole_tree and os.path.isdir(full) and os.path.basename(os.path.normpath(full)) not in GENERATED:
                for folder, dirs, files in os.walk(full):
                    dirs[:] = [d for d in dirs if d not in GENERATED]
                    for name in dirs + files:
                        reason = protected_reason(name, folder)
                        if reason:
                            raise Blocked(reason)

    def command(self, argv, stdin, piped=False):
        while argv and argv[0] in KEYWORDS:
            argv = argv[1:]
        assigned = {}
        while argv and re.match(r"^\w+=", argv[0]):
            name, _, value = argv[0].partition("=")
            assigned[name], argv = value, argv[1:]
        if not argv:
            self.vars.update(assigned)  # also a value that is not known yet, so an old one is not trusted
            return
        name, args = os.path.basename(argv[0]), argv[1:]
        if name in WRAPPERS:
            inner, folder, i = [f"{k}={v}" for k, v in assigned.items()], None, 0
            timed = False
            while i < len(args):
                a = args[i]
                if a in WRAPPER_VALUES.get(name, ()):
                    if (name, a) in (("env", "-C"), ("env", "--chdir"), ("sudo", "-D")):
                        folder = "".join(args[i + 1:i + 2])
                    if name == "time" and a == "-o":
                        self.check("".join(args[i + 1:i + 2]))
                    i += 1
                elif name == "env" and re.match(r"^(-S|--split-string)", a):  # env -S 'cmd args'
                    text = re.sub(r"^(-S|--split-string=?)", "", a)
                    if not text:
                        i += 1
                        text = "".join(args[i:i + 1])
                    self.recurse(text)
                elif name == "env" and re.match(r"^-C.", a):
                    folder = a[2:]
                elif a.startswith("--chdir="):
                    folder = a.split("=", 1)[1]
                elif re.match(r"^\w+=", a):
                    inner.append(a)
                elif not a.startswith("-") and not (name == "timeout" and not timed):
                    break
                elif not a.startswith("-"):
                    timed = True  # the duration
                i += 1
            if name == "xargs" and args[i:] and self.may_change(args[i:]):
                self.unsure("xargs hands it to a program that may change it")
            before = self.cwd, self.lost
            if folder:
                self.go(folder)
            self.command(inner + args[i:], stdin, piped)
            self.cwd, self.lost = before
            return

        paths, options, literal = [], [], False
        for a in args:
            if a == "--" and not literal:
                literal = True
            elif a.startswith("-") and not literal:
                options.append(a)
                if "=" in a:
                    paths.append(a.split("=", 1)[1])
            else:
                paths.append(a)

        if name in ("export", "declare", "local", "readonly", "typeset"):
            self.vars.update(a.split("=", 1) for a in args if re.match(r"^\w+=", a))
        elif name in ("for", "select", "read"):
            self.vars.update({a: DYN + "()" for a in (paths if name == "read" else paths[:1])})
        elif name in ("cd", "pushd"):
            if paths:
                self.go(paths[0])
        elif name == "eval":
            self.recurse(" ".join(args))
        elif name in SHELLS:
            for text in stdin:
                self.recurse(text)
            # Options end at the script name. The word after `-o`, as in `-euo pipefail`, is a value.
            first = next((i for i, a in enumerate(args) if not a.startswith("-")
                          and not (i and re.match(r"^-\w*[oO]$", args[i - 1]))), len(args))
            flag = next((i for i, a in enumerate(args[:first]) if re.match(r"^-\w*c\w*$", a)), None)
            if flag is None:
                if piped and (not paths or any(re.match(r"^-\w*s", o) for o in options)):
                    self.unsure(f"a pipe hands '{name}' its code")
                self.unknown(name, paths)
            else:  # the words after the code are its $0, $1 and so on
                while args[flag + 1:] and args[flag + 1].startswith("-"):
                    flag += 1
                given = {str(n): a for n, a in enumerate(args[flag + 2:]) if DYN not in a}
                self.recurse("".join(args[flag + 1:flag + 2]), {**assigned, **given})
        elif name in CHANGERS:
            recursive = name == "rm" and any(re.match(r"^-\w*[rR]|^--recursive", o) for o in options)
            for p in paths:
                self.check(p, whole_tree=recursive)
        elif name in COPIERS:
            self.copy(name, args, paths, options)
        elif name in ("sed", "awk", "gawk") or INTERPRETERS.match(name):
            self.script_runner(name, args, stdin, piped)
        elif name == "dd":
            for a in args:
                if a.startswith("of="):
                    self.check(a[3:])
        elif name == "git":
            self.git(args)
        elif name == "find":
            self.find(args)
        elif name in ("tar", "unzip"):
            self.unpack(name, args, paths)
        elif name in OUTPUT_OPTIONS:
            named = list(self.option_values(args, OUTPUT_OPTIONS[name]))
            for value in named:
                self.check(value)
            if (name == "wget" and not named) or (name == "curl" and any(re.match(r"^-\w*O|^--remote-name", o) for o in options)):
                for url in paths:  # saved under the last part of its address
                    self.check(re.split(r"[?#]", url)[0].rsplit("/", 1)[-1] or "index.html")
        elif name not in READERS:
            self.unknown(name, paths)

    @staticmethod
    def option_values(args, names):
        """Values of the given options, written as `-o x`, `-ox`, `-qo x`, `--out x` or `--out=x`."""
        for i, a in enumerate(args):
            for n in names:
                if a == n and i + 1 < len(args):
                    yield args[i + 1]
                elif a != n and a.startswith(n + "=" if n.startswith("--") else n):
                    yield a[len(n):].lstrip("=")
                elif len(n) == 2 and re.match(r"^-[A-Za-z]+$", a) and a.endswith(n[1]) and i + 1 < len(args):
                    yield args[i + 1]

    def may_change(self, argv):
        name = os.path.basename(argv[0])
        if name == "sed":
            return any(re.match(r"^-[nErszub]*i|^--in-place", a) for a in argv)
        if name == "git":
            return not {"diff", "log", "show", "status", "add", "blame", "ls-files"} & set(argv)
        if name in OUTPUT_OPTIONS:
            return any(True for _ in self.option_values(argv, OUTPUT_OPTIONS[name]))
        return name not in READERS

    def unknown(self, name, paths):
        """A program we do not know was handed these paths. Block if one is protected and already there."""
        for p in paths:
            for path in ([] if DYN in p else self.expand(p)):
                reason = protected_reason(path, self.cwd)
                if reason:
                    raise Blocked(f"{reason}, and it is not clear what '{name}' does with it")

    def copy(self, name, args, paths, options=()):
        into = [] if name in ("rsync", "scp") else list(self.option_values(args, ("-t", "--target-directory")))
        end = args.index("--") if "--" in args else len(args)
        at = [i for i, a in enumerate(args) if a != "--" and (i > end or not a.startswith("-"))]
        words = [args[i] for i in at]
        if into:
            dests, sources = into[:1], [w for w in words if w != into[0]]
        else:
            dests, sources = ["."] if name == "ln" and len(words) == 1 else [], words
            # The destination is the last word. When an option stands before it (`-m 644`), it may be that
            # option's value, so the word before it counts as a destination too.
            while len(sources) > 1:
                dests.append(sources[-1])
                sources = sources[:-1]
                before = args[at[len(sources)] - 1]
                if before == "--" or not before.startswith("-") or "=" in before:
                    break
        symbolic = any(re.match(r"^-\w*s|^--symbolic", o) for o in options)
        if name == "mv" or (name == "ln" and not symbolic):
            for s in sources:
                self.check(s, whole_tree=name == "mv")
        for dest in dests:
            if DYN not in dest and os.path.isdir(os.path.join(self.cwd, os.path.expanduser(dest))):
                for s in sources:
                    for path in ([s] if DYN in s else self.expand(s)):
                        # `dir/` and `dir/.` copy into the destination folder itself.
                        self.check(os.path.join(dest, os.path.basename(path)))
            else:
                self.check(dest)

    def script_runner(self, name, args, stdin, piped=False):
        """sed, awk and language interpreters: files changed in place, and inline code that writes."""
        filters = ("sed", "awk", "gawk")
        if name == "sed":
            code_flags = ("-e", "--expression", "-f", "--file")
        elif name in filters:
            code_flags = ("-f",)
        elif name.startswith("python"):
            code_flags = ("-c",)
        else:
            code_flags = {"perl": ("-e", "-E"), "ruby": ("-e",), "php": ("-r",)}.get(
                name, ("-e", "--eval", "-p", "--print", "-pe"))
        in_place, has_code, code, files, given, i = False, False, [], [], [], 0
        while i < len(args):
            a = args[i]
            takes_code = a in code_flags
            glued = None if takes_code else next((a[len(f):].lstrip("=") for f in code_flags
                                                  if a.startswith(f + "=" if f.startswith("--") else f)), None)
            if name.startswith("python") and re.match(r"^-[bBdEiIOPqsSuvx]+c", a):  # -Bc, -uc'code'
                glued = a.partition("c")[2] or None
                takes_code = glued is None
            if glued is not None:
                has_code = True
                code.append(glued)
            elif name in ("awk", "gawk") and a == "-i" and args[i + 1:i + 2] == ["inplace"]:
                in_place, i = True, i + 1
            elif name in ("awk", "gawk") and a in ("-iinplace", "--include=inplace"):
                in_place = True
            elif name in ("awk", "gawk") and a in ("-v", "-F"):
                i += 1
                given += args[i:i + 1]
            elif name == "sed" and re.match(r"^-[nErszub]*i|^--in-place", a):
                in_place = True
            elif name in ("perl", "ruby") and re.match(r"^-[pnlaw0-9]*(i|e$)", a):
                in_place = in_place or "i" in a
                takes_code = a.endswith("e")
            elif a and not a.startswith("-"):
                files.append(a)
            if takes_code:
                has_code, i = True, i + 1
                code += args[i:i + 1]
            i += 1
        if name in filters and not has_code:
            code, files = files[:1], files[1:]
        if in_place:
            for f in files:
                self.check(f)
        if name not in filters:
            code += stdin
            if not in_place and not has_code:
                if piped and (not files or "-" in args):
                    self.unsure(f"a pipe hands '{name}' its code")
                self.unknown(name, files)
            given += files
        for text in code:
            writes = ">" in text if name in ("awk", "gawk") else name != "sed" and WRITES_IN_CODE.search(text)
            if writes and self.mentions(" ".join([text, *given])):
                raise Blocked(f"the inline {name} code names a protected path and looks like it writes")
            if writes and re.search(r"environ|getenv|\bprocess\b|\bENV\b", text):
                self.unsure(f"the inline {name} code may take a path from the environment")

    def git(self, args):
        before = self.cwd, self.lost
        while args and args[0].startswith("-"):
            if args[0] in ("-C", "-c") and len(args) > 1:
                if args[0] == "-C":
                    self.go(args[1])
                args = args[1:]
            elif args[0].startswith("-C"):
                self.go(args[0][2:])
            args = args[1:]
        sub, rest = (args[0], args[1:]) if args else ("", [])
        root = os.environ.get("CLAUDE_PROJECT_DIR") or self.cwd
        before_sep = rest[:rest.index("--")] if "--" in rest else rest
        if sub in GIT_CHANGERS and any(
            a == "--pathspec-from-file" or a.startswith("--pathspec-from-file=") for a in before_sep
        ):
            raise Blocked("the command names a protected path and git --pathspec-from-file is not supported")
        paths, after_paths, after_sep, i = [], [], False, 0
        while i < len(rest):
            a = rest[i]
            if after_sep:
                paths.append(a)
                after_paths.append(a)
                i += 1
            elif a == "--":
                after_sep = True
                i += 1
            elif a == "--exclude" or re.match(r"^-[A-Za-z]*e$", a):
                i += 2  # option value, not a path (-e, or clustered -dfe)
            elif a.startswith("-"):
                i += 1
            else:
                paths.append(a)
                i += 1
        short = "".join(a[1:] for a in rest if re.match(r"^-[A-Za-z]+$", a))
        index_only = (sub == "restore" and ("--staged" in rest or "S" in short)
                      and "--worktree" not in rest and "W" not in short)
        new_branch = sub == "checkout" and {"-b", "-B"} & set(rest)
        has_separator = "--" in rest
        force = any(a in ("-f", "--force") or (re.match(r"^-[A-Za-z]+$", a) and "f" in a) for a in rest)
        if sub == "checkout":
            if has_separator:
                paths = after_paths  # words before -- are branches or revisions
                if force and not paths:
                    paths = [root]
            elif force:
                paths = [root]
        elif sub in ("clean", "restore") and not paths:
            paths = ["."]  # these commands act on the current folder when no path is given

        def normalize(p):
            if not p.startswith(":"):
                return p
            if p.startswith(":/"):
                suffix = p[2:].lstrip(":/")
                return os.path.normpath(os.path.join(root, suffix)) if suffix else root
            if not p.startswith(":(") or ")" not in p:
                raise Blocked(f"a protected path cannot use git pathspec magic: {p}")
            end = p.find(")")
            flags = p[2:end].split(",")
            unknown = [flag for flag in flags if flag not in ("top", "literal", "icase")]
            if unknown:
                raise Blocked(f"a protected path cannot use git pathspec magic: {', '.join(unknown)}")
            base = root if "top" in flags else self.cwd
            suffix = p[end + 1:]
            if "icase" in flags:
                suffix = suffix.lower()
            return os.path.normpath(os.path.join(base, suffix)) if suffix else base

        if sub == "mv":
            self.copy("mv", rest, paths)
        elif sub in GIT_CHANGERS and not index_only and not (new_branch and not force):
            for p in paths:  # a named folder, including ".", counts with all that is in it
                self.check(normalize(p), whole_tree=True)
        self.cwd, self.lost = before

    def find(self, args):
        starts = []
        for a in args:
            if a.startswith("-") or a in ("(", "!"):
                break
            starts.append(a)
        starts = starts or ["."]
        changes = "-delete" in args
        for i, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(args):
                end = next((n for n in range(i + 1, len(args)) if args[n] in (";", "+")), len(args))
                changes = changes or self.may_change(args[i + 1:end] or [""])
        if changes:
            for s in starts:
                self.check(s)
            if self.mentions(" ".join(args)):
                raise Blocked("find would change a protected path")

    def unpack(self, name, args, paths):
        if name == "tar" and not (
            "--extract" in args or re.match(r"^\w*x", "".join(args[:1])) or any(re.match(r"^-\w*x", a) for a in args)
        ):
            for a, b in zip(args, args[1:]):  # `tar -cf new.tar files` writes the archive
                if re.match(r"^-?\w*[cru]\w*f$|^-f$|^--file$", a):
                    self.check(b)
            for a in args:
                if a.startswith("--file="):
                    self.check(a.split("=", 1)[1])
            return
        folders = list(self.option_values(args, ("-C", "--directory") if name == "tar" else ("-d",)))
        if name == "tar":
            archive = {b for a, b in zip(args, args[1:]) if re.match(r"^-\w*f$|^--file$", a)}
            archive |= {a.split("=", 1)[1] for a in args if a.startswith("--file=")}
            if args and not args[0].startswith("-"):  # `tar xf old.tgz`
                archive |= set(args[:2])
            members = [p for p in paths if p not in archive]
        else:
            members = paths[1:]
        for p in (folders or ["."]) + members:
            self.check(p)


def shell_reason(command, cwd):
    """Return why this Bash command is not allowed, else None."""
    try:
        ShellCheck(command, cwd).run()
    except Blocked as exc:
        return str(exc)
    except Exception:
        if MENTION.search(command):
            return "the command names a protected path and could not be read"
    return None


def main():
    try:
        event = json.load(sys.stdin)
        tool_input = event.get("tool_input") or {}
        cwd = event.get("cwd") or os.getcwd()
        reason = None
        if event.get("tool_name") == "Bash":
            if isinstance(tool_input.get("command"), str):
                reason = shell_reason(tool_input["command"], cwd)
        else:
            path = tool_input.get("file_path") or tool_input.get("path")
            if isinstance(path, str) and path:
                reason = protected_reason(path.replace("\\", "/"), cwd)
    except Exception:
        return 0
    if reason:
        print(f"Blocked by protect_paths hook: {reason}. Ask the user before changing it.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
