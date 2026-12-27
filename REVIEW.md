# Review guide

## Hard stops
- Do not merge, close or edit nercari-control PR #97. Do not force-push. Do not push to main (AGENTS.md).
- Do not commit secrets or `.env` files (AGENTS.md hard stops).
- Do not edit `after/migrations/`. `after/CLAUDE.md` says applied migrations are never edited.
- Do not edit `after/.claude/settings.json` or `after/.claude/hooks/` without asking (`after/CLAUDE.md`).
- Keep `"merge-gate@nercari": true` in `.claude/settings.json`. That plugin denies `gh pr merge` and a push to main; `tests/test_merge_gate.py` reads the key.

## Fragile files
- `after/.claude/hooks/protect_paths.py`: blocks file edits and shell writes to existing files in `migrations/` and to `.env`; new migration files are allowed. It fails open on unreadable hook input by design. The saved runs used the earlier version.
- `after/.claude/settings.json`: deny rules for `.env`, `rm -rf` and force push. `check.py` tests them.
- `measurements/runs/`: stored run records that back the README claims. Do not edit by hand.
- `.claude/settings.json`: the merge gate.

## Tests that must pass
- `python3 check.py` (CI step "Setup checks (11)"). Run on 2026-10-21: 11/11 checks passed.
- `python3 -m unittest tests.test_score_tasks -q`: the README table and `measurements/results.json` match the saved runs.
- `python3 -m unittest discover -s tests -t .` inside `after/` (from `after/CLAUDE.md`). Run by `check.py`.
