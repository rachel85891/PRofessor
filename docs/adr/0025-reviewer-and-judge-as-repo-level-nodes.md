# 0025. Reviewer and judge as repo-level nodes, with an append-only layer of report edits

- **Status:** Accepted (the developer approved the judge design on 2026-12-17)
- **Date:** 2026-12-17

## Context

`code` requirements are not evaluated today (`awaiting_reviewer`): the LLM reviewer (8b) and the judge (9) of ADR 0009 are not built. Design §7 and ADR 0019 say they will follow `deterministic_checks` inside each assignment's subgraph, and ADR 0009 says the judge may only lower severity. The developer decided (2026-11-10) that the reviewer and judge come as a pair, and (2026-12-14 and 12-15) that the judge rails must also be able to edit and fix the reports: the judge may remove, lower or reword findings automatically, and the developer may edit findings by hand. With one node per assignment, a round over hw04, hw05 and hw07 would make three reviewer calls per repo with the same files, and the seat's premium-request allowance is the real cost limit.

## Decision

1. **Repo-level nodes.** After all `assignment_<id>` nodes, the repo graph runs `review_repo` (one reviewer call per repo, for the `code` requirements of every selected assignment still awaiting the reviewer), `validate_findings` (deterministic validators, no LLM) and `judge_findings` (one judge call per repo), then `record_repo`. This replaces the sentence in ADR 0019 that places `llm_review` and `judge` in the assignment subgraph.
2. **Silence is not a pass.** The reviewer returns the requirement ids it checked; a requirement not listed stays `awaiting_reviewer`.
3. **Evidence is verified, not trusted.** Validators (evidence exists, the quote matches, the requirement is in scope, no duplicate) run before the judge. Allowed alternatives of a `code` requirement are text, so they go into the judge's prompt, not into a validator. Their rejections are stored as judged findings with the reason.
4. **The judge may reword.** `JudgedFinding` gets an optional `edited_message`. The judge still may only lower a severity. The original finding is never overwritten. If the judge fails, candidates are not accepted; they are reported as "not judged".
5. **Report edits are an append-only layer.** A `ReportEdit` (remove, restore, set severity, reword, undo; who, when, before, after) is stored in its own table. Reports, counts and the status table read the effective findings: the raw findings plus the judge's decisions plus the edits. The developer may restore a rejected finding and raise a severity; the judge never raises.
6. **The judge's work is visible as a diff.** Each repo report and a round file `judge_diff.md` show, automatically, the candidates the reviewer proposed against what the report shows: rejected by a validator or by the judge (with reasons), lowered, reworded, accepted unchanged, and the round's rates. Thresholds in configuration flag a prompt that may need tuning. No hand labelling is required.
7. **Off by default.** `judge_rails.enabled` needs `llm.student_code_approved`, validated like `fixer.enabled`. When off, behaviour is exactly as today.
8. All policy stays data (ADR 0023): prompts are frames with slots filled from the course profile, the rules whose roles include `reviewer` or `judge`, and the requirements' `reviewer_guidance`, `allowed_alternatives` and `lenient_notes`.

## Consequences

- About 78 calls per round of 40 repos (about 46 reviewer, 32 judge) instead of about 150 with per-assignment nodes.
- The fixer reads the accepted findings, so `fix_repo` stays after the judge.
- The domain changes: a new `review.py`, `JudgedFinding.edited_message`, `report_edits` table (one migration). `message_he` should become optional because the reviewer writes English (reports are English since 2026-10-29).
- The student-file-as-data helper moves out of the fixer to a shared module; the fixer's prompt goldens must not change.
- ADR 0009 is extended (not replaced); ADR 0019 is amended.
- A result cache keyed by commit sha, requirement hash, prompt version and models can follow without changing this design.

## Rejected alternatives

- **Nodes inside each assignment subgraph (as written in ADR 0019):** about twice the calls, the same files sent again for each assignment.
- **One call per requirement:** about five times the reviewer input.
- **Editing the stored findings in place:** loses the original and the calibration data, and makes undo impossible.
- **The judge also editing the fix PR:** the fixer already has its own self-review and the deterministic guardrails; kept out of scope.
- **Self-critique or voting instead of a judge:** already rejected in ADR 0009.
