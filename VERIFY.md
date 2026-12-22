# VERIFY

Merge evidence for claude-code-setup-example. Paste the real output of these commands in the PR body. When behavior changes, update this file in the same PR.

## Essential check

The sample's own checker (the same one CI runs, it includes the hook tests) and the tests that keep the published results in step with the saved runs.

```
python3 check.py
python3 -m unittest tests.test_merge_gate tests.test_score_tasks -q
```
