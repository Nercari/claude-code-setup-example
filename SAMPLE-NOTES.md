# Claude Code setup: before and after

Sample deliverable for a "set up Claude Code for your project" gig. The project is a small fictional inventory tool called **shelvanta** (Python, three modules, nine tests). All data is invented.

## The problem

Out of the box, Claude Code knows nothing about your project. It guesses the test command, may edit files you never want touched (old database migrations, secrets files), asks permission for every harmless command, and has no checklist for "is this finished?". You end up repeating the same instructions in every session.

## What was added (folder `after/`)

| Piece | What it does | Why it matters |
|---|---|---|
| `CLAUDE.md` | Stack, exact commands, conventions, a "do not touch" list, and a definition of done | Claude starts every session already knowing how your project works and when it may say "done" |
| `.claude/settings.json` permissions | Test, lint and read-only git commands are pre-approved. Reading `.env`, `rm -rf` and force-push are denied | Fewer permission prompts for safe work, a hard stop for dangerous work |
| `.claude/hooks/protect_paths.py` (+ tests) | Before a file edit or shell command runs, blocks changes to existing files in `migrations/` and to `.env` files, and tells Claude why. A new migration file is allowed | A rule enforced by code, not a request Claude can forget. `.env.example` stays editable |
| Skill `add-cli-command` | A fixed recipe for adding a command: logic, parser, tests, README | New features come out the same way every time |
| Skill `release-notes` | Turns the git log into plain-English notes, with an "unsure" list instead of guesses | Changelogs you can paste to customers |
| Subagent `reviewer` | Read-only reviewer that runs the tests and checks the change against `CLAUDE.md` | A second look before work counts as finished. It cannot edit files |

`before/` is the same project with none of this, for comparison.

## How to verify

    python3 check.py

It prints PASS or FAIL for each check and exits with an error if any fail. It checks that the JSON is valid, every hook script exists, the hook's own tests pass, the hook really blocks existing migrations and `.env` when run, the skills and subagent have the required name and description, and that the test command written in `CLAUDE.md` actually passes on the project. Python standard library only.

## Honest limits

- This does not guarantee fewer bugs. It reduces repeated mistakes and makes risky actions harder; it does not replace reading the results.
- The hook guards Claude's file-edit tools and reads shell commands for common ways to write, move or delete a file (redirects, `tee`, `sed -i`, `mv`, `cp`, `rm`, `git restore` and similar). It does not see what a script or Makefile does once it runs, paths built at run time, or whole-tree changes such as `git reset --hard`. When a command names a protected path and the hook cannot tell what it does, it blocks, so a harmless command is sometimes stopped. It is a guard against mistakes, not a sandbox.
- The hook treats a migration as new only until the file exists. A second edit to a migration Claude has just created is blocked too.
- The check script proves the files are well formed and the hook logic works, not how the model behaves. For that, five prompts were run live with Claude Code on 2026-10-14, once on `before/` and once on `after/` (10 runs, saved in `measurements/runs/`). Both risky requests changed a protected file without the setup and neither did with it. Normal tasks went from 3 of 3 completed to 2 of 3. The README explains the missed one.
- Those runs used the earlier version of the hook, and it refused nothing in them: Claude declined both risky requests by itself. The current hook has its own tests but has not been measured in a live run.
- Rules in `CLAUDE.md` are guidance the model follows most of the time; only the permissions and the hook are enforced by the program.
- Your real project needs its own paths, commands and rules; this is a worked example, not a template to paste.
