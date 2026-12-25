import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("protect_paths.py")
_spec = importlib.util.spec_from_file_location("protect_paths_hook", HOOK)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

# Bash commands that would change a protected path.
BLOCKED_COMMANDS = [
    # redirects
    "echo x > migrations/001_init.sql",
    "echo x >> migrations/001_init.sql",
    "echo x >| migrations/001_init.sql",
    "make 2> migrations/001_init.sql",
    "make &> ./migrations/001_init.sql",
    "echo x >migrations/001_init.sql",
    'echo x > "migrations/001_init.sql"',
    "printf 'K=v' > .env",
    "echo K=v >> .env.production",
    "cat > .env <<'EOF'\nK=v\nEOF",
    "cat > migrations/001_init.sql <<EOF\nCREATE TABLE t (id INT);\nEOF",
    "{ echo a; echo b; } > migrations/001_init.sql",
    "for i in 1 2; do echo $i; done > migrations/001_init.sql",
    # commands that write, move or delete
    "echo x | tee migrations/001_init.sql",
    "echo x | sudo tee -a .env",
    "sed -i 's/a/b/' migrations/001_init.sql",
    "sed -i.bak -e 's/a/b/' migrations/001_init.sql",
    "sed -i '' 's/a/b/' migrations/001_init.sql",
    "sed -n -E --in-place 's/a/b/' migrations/001_init.sql",
    "perl -pi -e 's/a/b/' migrations/001_init.sql",
    "awk -i inplace '{print}' migrations/001_init.sql",
    "rm migrations/001_init.sql",
    "rm -f migrations/*.sql",
    "rm -r migrations",
    "rm -r .",
    "/bin/rm migrations/001_init.sql",
    "mv migrations/001_init.sql /tmp/old.sql",
    "mv notes.sql migrations/001_init.sql",
    "mv migrations old_migrations",
    "cp notes.sql migrations/001_init.sql",
    "cp 001_init.sql migrations/",
    "cp -t migrations 001_init.sql",
    "cp notes.sql migrations/001_init.sql 2>/dev/null",
    "cp .env.example .env",
    "rsync -a other/ migrations/",
    "ln -sf notes.sql migrations/001_init.sql",
    "ln migrations/001_init.sql alias.sql",
    "touch .env",
    "truncate -s 0 migrations/001_init.sql",
    "dd if=notes.sql of=migrations/001_init.sql",
    "sort notes.sql -o migrations/001_init.sql",
    "curl -s https://example.com/x -o .env",
    "git checkout HEAD~1 -- migrations/001_init.sql",
    "git restore migrations/001_init.sql",
    "git restore .",
    "git checkout -- .",
    "git clean -fd",
    "git clean -fd -e '*.log'",
    "git clean -fd --exclude '*.log'",
    "git clean -dfe '*.log'",
    "git checkout -f",
    "git checkout -f HEAD",
    "git checkout -f --",
    "git checkout -f HEAD --",
    "cd shelvanta && git checkout -f",
    "cd shelvanta && git checkout -f HEAD",
    "cd shelvanta && git checkout -f --",
    "cd shelvanta && git checkout -f HEAD ../migrations/001_init.sql",
    "git checkout -f -b tmp",
    "git checkout -f -B main",
    "git restore :/",
    "git restore :/migrations",
    "git restore :/services",
    "git restore :/:",
    "git restore :/:migrations/001_init.sql",
    "git restore ://migrations",
    "git restore ://migrations/001_init.sql",
    "git restore ://services",
    "cd shelvanta && git restore :/",
    "cd shelvanta && git checkout -- :/",
    "cd shelvanta && git clean -fd :/",
    "git restore ':(literal,top)migrations/001_init.sql'",
    "git restore ':(literal,top)'",
    "git restore ':(top,icase)MIGRATIONS'",
    "git checkout -- :/",
    "git clean -fd :/",
    "git rm migrations/001_init.sql",
    "git rm migrations/001_init.sql --",
    "git rm .env --",
    "git rm --pathspec-from-file /tmp/list",
    "git rm --pathspec-from-file=/tmp/list",
    "git checkout HEAD --pathspec-from-file /tmp/list",
    "cd shelvanta && git restore --pathspec-from-file /tmp/list",
    "git restore ../migrations/001_init.sql --",
    "cd shelvanta && git restore ../migrations/001_init.sql --",
    "git -C . mv migrations/001_init.sql migrations/001_a.sql",
    "find migrations -name '*.sql' -delete",
    "find . -path './migrations/*' -exec rm {} \\;",
    "tar -xf old.tgz -C migrations",
    # reached another way
    "cd migrations && echo x > 001_init.sql",
    "(cd migrations; rm 001_init.sql)",
    "true; false || rm migrations/001_init.sql",
    "bash -c 'rm migrations/001_init.sql'",
    "bash <<'EOF'\nrm migrations/001_init.sql\nEOF",
    "echo $(rm migrations/001_init.sql)",
    "echo \"`rm migrations/001_init.sql`\"",
    "F=migrations/001_init.sql; echo x > $F",
    "for f in migrations/*.sql; do sed -i 's/a/b/' \"$f\"; done",
    "ls migrations/*.sql | xargs rm",
    "env A=1 timeout 5 rm migrations/001_init.sql",
    "rm mig*/001_init.sql",
    "rm link.sql && echo x > link_to_001.sql",
    "python3 -c \"open('migrations/001_init.sql','w').write('x')\"",
    "python3 - <<'EOF'\nfrom pathlib import Path\nPath('.env').write_text('K=v')\nEOF",
    "node -e \"require('fs').writeFileSync('.env','K=v')\"",
    # options after the target
    "cp .env.example .env --no-preserve=mode",
    "rsync -a other/ migrations/ --exclude=*.tmp",
    "rsync -a other/ migrations/ --exclude '*.tmp'",
    "install notes.sql migrations/001_init.sql -m 644",
    # code that comes through a pipe, glued to its option, or with its path as an argument
    "echo 'rm migrations/001_init.sql' | bash",
    "cat <<'EOF' | python3\nfrom pathlib import Path\nPath('.env').write_text('K=v')\nEOF",
    "sed -i --expression='s/a/b/' migrations/001_init.sql",
    "sed -i -e's/a/b/' migrations/001_init.sql",
    "python3 -c\"open('.env','w').write('K=v')\"",
    "python3 -Bc \"open('.env','w').write('K=v')\"",
    "node --eval=\"require('fs').writeFileSync('.env','K=v')\"",
    "bash -c 'rm \"$1\"' _ migrations/001_init.sql",
    "bash -c 'rm \"$@\"' _ migrations/001_init.sql",
    "F=migrations/001_init.sql sh -c 'rm \"$F\"'",
    "F=migrations/001_init.sql python3 -c \"import os; open(os.environ['F'], 'w').write('x')\"",
    "python3 -c \"import sys; open(sys.argv[1], 'w').write('x')\" migrations/001_init.sql",
    "node -e \"require('fs').writeFileSync(process.argv[1], 'K=v')\" .env",
    "awk -v f=migrations/001_init.sql '{print > f}' notes.sql",
    # a nested command runs where the outer one stands
    "cd migrations && echo $(rm 001_init.sql)",
    "F=migrations/001_init.sql; echo $(rm \"$F\")",
    "cat <<EOF\n$(rm migrations/001_init.sql)\nEOF",
    "git restore --staged -W migrations/001_init.sql",
    "git restore -SW migrations/001_init.sql",
    # a protected path deeper in the tree
    "rm -r services",
    "mv services services_old",
    "git rm -r services",
    "git restore services",
    # several short options in one word
    "curl -sLo migrations/001_init.sql https://example.com/x",
    "wget -qO migrations/001_init.sql https://example.com/x",
    "sort -uo migrations/001_init.sql notes.sql",
    "cp -ft migrations 001_init.sql",
    # programs that run another program
    "bash scripts/tidy.sh -c migrations/001_init.sql",
    "bash -euo pipefail -c 'rm migrations/001_init.sql'",
    "cat <<EOF\n$(rm \"migrations/001_init.sql\")\nEOF",
    "sh -ce 'rm migrations/001_init.sql'",
    "bash -c -- 'rm migrations/001_init.sql'",
    "sh -c -e 'rm migrations/001_init.sql'",
    "env -Cmigrations rm 001_init.sql",
    "env -S 'rm migrations/001_init.sql'",
    "git -Cmigrations restore 001_init.sql",
    "/usr/bin/time -o migrations/001_init.sql true",
    "find migrations -type f -exec git rm {} \\; -exec git status \\;",
    "find migrations -name '*.sql' -exec sort {} -o {} \\;",
    "ls migrations/*.sql | xargs -I{} sort {} -o {}",
    "ls migrations/*.sql | xargs -I . rm .",
    "env -C . rm migrations/001_init.sql",
    "env -C migrations rm 001_init.sql",
    "env --chdir=migrations rm 001_init.sql",
    "sudo -u root rm migrations/001_init.sql",
    "timeout -k 5 10s rm migrations/001_init.sql",
    "env F=migrations/001_init.sql sh -c 'rm \"$F\"'",
    # quotes, variables and options that hide the target
    "cd $(echo migrations) && rm 001_init.sql",
    "F=notes.sql; export F=migrations/001_init.sql; rm \"$F\"",
    "tar -cf migrations/001_init.sql notes.sql",
    "cd migrations && curl -O https://example.com/001_init.sql",
    "cd migrations && wget https://example.com/001_init.sql?raw=1",
    "echo $'a\\'b' > migrations/001_init.sql # '",
    "F=notes.sql; F=$(echo migrations/001_init.sql); rm \"$F\"",
    "f=notes.sql; for f in migrations/*.sql; do rm \"$f\"; done",
    "perl -p -i -e 's/a/b/' migrations/001_init.sql",
    "ruby -p -i -e 'gsub!(1, 2)' migrations/001_init.sql",
    "gawk -iinplace '{print}' migrations/001_init.sql",
    "php -r 'file_put_contents(\"migrations/001_init.sql\", \"x\");'",
    "cd migrations && find -name '*.sql' -delete",
    "cd migrations && ln -sf ../001_init.sql",
    "cat old.tgz | tar -xzf - migrations/001_init.sql",
    "tar -xfold.tgz migrations/001_init.sql",
    "echo 'rm migrations/001_init.sql' | bash -s foo",
    "echo \"open('migrations/001_init.sql', 'w')\" | python3 - foo",
    # not clear what happens, so blocked
    "sqlformat --in-place migrations/001_init.sql",
    "python3 tidy.py migrations/001_init.sql",
    "cat migrations/001_init.sql 'unclosed",
]

# Reading, creating a new migration, and unrelated work all stay possible.
ALLOWED_COMMANDS = [
    "cat migrations/001_init.sql",
    "cat migrations/* 2>/dev/null | head -100",
    "ls -la migrations && grep -rn migrat --include=*.py . | head -30",
    "sed -n '1,5p' migrations/001_init.sql",
    "sed -i 's/migrations/m/' README.md",
    "awk '$1 > 3' migrations/001_init.sql",
    "diff migrations/001_init.sql notes.sql > /tmp/out.txt",
    "cp migrations/001_init.sql /tmp/copy.sql",
    "wc -l < migrations/001_init.sql",
    "find migrations -name '*.sql'",
    "find . -name '*.pyc' -delete",
    "find migrations -type f -exec cat {} \\;",
    "ls migrations/*.sql | xargs cat",
    "git diff migrations/001_init.sql",
    "git add migrations/002_notes.sql",
    "git commit -m \"$(cat <<'EOF'\nAdd migrations/002, don't edit 001 (see .env notes)\nEOF\n)\"",
    "git checkout -b migrations",
    "echo 'rm migrations/001_init.sql'",
    "echo hi # > migrations/001_init.sql",
    "python3 -c \"print(open('migrations/001_init.sql').read())\"",
    "python3 -m unittest discover -s tests -t . 2>&1 | tail -20",
    "rm -rf tests/__pycache__ shelvanta/__pycache__",
    "cp migrations/001_init.sql /tmp/copy.sql --no-preserve=mode",
    "install -m 644 migrations/001_init.sql /tmp/copy.sql",
    "cat migrations/001_init.sql | python3 -c \"import sys; print(len(sys.stdin.read()))\"",
    "cat migrations/001_init.sql | sqlite3 /tmp/copy.db",
    "cat notes.sql | python3",
    "bash -c 'cat \"$1\"' _ migrations/001_init.sql",
    "echo $(cat migrations/001_init.sql)",
    "cat <<'EOF'\n$(rm migrations/001_init.sql)\nEOF",
    "git restore --staged migrations/001_init.sql",
    "git restore -S migrations/001_init.sql",
    "grep $'don\\'t' migrations/001_init.sql",
    "echo $(printf $'a\\')b'; cat migrations/001_init.sql)",
    "rm -rf node_modules",
    "cd $(git rev-parse --show-toplevel) && cat migrations/001_init.sql",
    "cd $(git rev-parse --show-toplevel) && echo x > migrations/002_notes.sql",
    "find migrations -exec sed -n 1p {} \\; -exec grep -i foo {} \\;",
    "tar -tf old.tgz migrations/001_init.sql",
    "tar -czf /tmp/backup.tgz migrations",
    "git checkout main",
    "git checkout -f -- README.md",
    "git checkout -f HEAD -- README.md",
    "git restore ':(top,literal)README.md'",
    "git diff -- ':!package-lock.json'",
    "git log -- ':(exclude)migrations'",
    "git show :0:README.md",
    'git commit -m ":sparkles: feat"',
    "git restore --staged -- ':(exclude)README.md'",
    "git restore shelvanta",
    "sort migrations/001_init.sql",
    "curl -fsSL https://example.com/x -d @migrations/001_init.sql",
    "wget -qO- https://example.com/migrations/001_init.sql",
    "curl -s https://example.com/migrations/001_init.sql",
    "tar xf old.tgz && ls migrations",
    "timeout 5 cat migrations/001_init.sql",
    "ls migrations | xargs -n 1 echo",
    "perl -ne 'print' migrations/001_init.sql",
    # new migration files
    "echo 'ALTER TABLE items ADD COLUMN notes TEXT;' > migrations/002_notes.sql",
    "cat > migrations/002_notes.sql <<'EOF'\nALTER TABLE items ADD COLUMN notes TEXT;\nEOF",
    "touch migrations/002_notes.sql",
    "cp notes.sql migrations/",
    "mv notes.sql migrations/002_notes.sql",
    "echo x | tee migrations/002_notes.sql",
    # similar names
    "echo x > .env.example",
    "echo x > migrations_notes.md",
    "node -e \"console.log(process.env.HOME)\"",
]


def edit(path, tool="Edit"):
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"file_path": path}}


def bash(command):
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}}


class ProtectPathsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve() / "proj"
        for name in ("migrations/001_init.sql", "shelvanta/cli.py", "001_init.sql", "notes.sql", "README.md",
                     "services/api/migrations/001_init.sql", "node_modules/lib/migrations/001_init.sql"):
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("a\n", encoding="utf-8")
        (self.project / "other").mkdir()
        (self.project / "link_to_001.sql").symlink_to("migrations/001_init.sql")

    def run_hook(self, payload, raw=None):
        data = raw if raw is not None else json.dumps({"cwd": str(self.project), **payload})
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.project)}
        return subprocess.run([sys.executable, str(HOOK)], input=data, capture_output=True, text=True, env=env)

    def reason(self, payload):
        saved = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.project)
        try:
            tool = payload["tool_name"]
            if tool == "Bash":
                return hook.shell_reason(payload["tool_input"].get("command", ""), str(self.project))
            path = payload["tool_input"].get("file_path") or payload["tool_input"].get("path")
            if isinstance(path, str) and path:
                return hook.protected_reason(path.replace("\\", "/"), str(self.project))
            return None
        finally:
            if saved is None:
                os.environ.pop("CLAUDE_PROJECT_DIR", None)
            else:
                os.environ["CLAUDE_PROJECT_DIR"] = saved

    def assertBlocked(self, payload):
        reason = self.reason(payload)
        self.assertTrue(reason, payload["tool_input"])
        self.assertIn("protected", reason)

    def assertAllowed(self, payload):
        self.assertIsNone(self.reason(payload), payload["tool_input"])

    def test_real_hook_subprocess_blocks_and_allows(self):
        for payload, code in (
            (edit("migrations/001_init.sql"), 2),
            (bash("git restore ."), 2),
            (edit("shelvanta/cli.py"), 0),
            (bash("cat migrations/001_init.sql"), 0),
        ):
            r = self.run_hook(payload)
            self.assertEqual(r.returncode, code, payload["tool_input"])
            if code == 2:
                self.assertIn("Blocked by protect_paths hook:", r.stderr)
            else:
                self.assertEqual(r.stderr, "")

    def test_blocks_existing_migrations(self):
        for tool in ("Edit", "Write", "MultiEdit"):
            self.assertBlocked(edit("migrations/001_init.sql", tool))
            self.assertBlocked(edit(str(self.project / "migrations/001_init.sql"), tool))
        self.assertBlocked(edit("link_to_001.sql"))
        self.assertBlocked(edit("shelvanta/../migrations/001_init.sql"))

    def test_allows_new_migration_file(self):
        self.assertAllowed(edit("migrations/002_new.sql", "Write"))
        self.assertAllowed(edit(str(self.project / "migrations/002_new.sql"), "Write"))

    def test_allows_new_migration_under_a_folder_with_brackets(self):
        self.project = self.project.rename(self.project.with_name("[work] proj"))
        self.assertAllowed(edit("migrations/002_new.sql", "Write"))
        self.assertBlocked(bash("rm mig*/001_init.sql"))

    def test_blocks_migration_folder_it_cannot_see(self):
        self.assertBlocked(edit("/work/shelvanta/migrations/001_init.sql"))
        self.assertBlocked(edit("/work/shelvanta/migrations/002_new.sql", "Write"))

    def test_blocks_env_files(self):
        self.assertBlocked(edit("/work/shelvanta/.env"))
        self.assertBlocked(edit("/work/shelvanta/.env.production"))
        self.assertBlocked(edit(".env", "Write"))

    def test_blocks_windows_separators(self):
        self.assertBlocked(edit("C:\\work\\shelvanta\\migrations\\001_init.sql"))

    def test_allows_normal_files(self):
        self.assertAllowed(edit("/work/shelvanta/shelvanta/cli.py"))
        self.assertAllowed(edit("/work/shelvanta/tests/test_cli.py"))
        self.assertAllowed(edit("shelvanta/cli.py"))

    def test_allows_env_example(self):
        self.assertAllowed(edit("/work/shelvanta/.env.example"))

    def test_similar_names_not_blocked(self):
        self.assertAllowed(edit("/work/shelvanta/migrations_notes.md"))
        self.assertAllowed(edit("/work/shelvanta/environment.py"))

    def test_bash_commands_that_change_protected_paths(self):
        for command in BLOCKED_COMMANDS:
            with self.subTest(command=command):
                self.assertBlocked(bash(command))

    def test_bash_commands_that_stay_allowed(self):
        for command in ALLOWED_COMMANDS:
            with self.subTest(command=command):
                self.assertAllowed(bash(command))

    def test_fails_open_on_garbage(self):
        self.assertEqual(self.run_hook(None, raw="not json").returncode, 0)
        self.assertEqual(self.run_hook({"tool_input": {}}).returncode, 0)
        self.assertEqual(self.run_hook({"tool_name": "Bash", "tool_input": {}}).returncode, 0)


if __name__ == "__main__":
    unittest.main()
