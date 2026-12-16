---
paths:
  - "src/job_eligibility/**"
  - "src/job_extractor/**"
  - "src/job_pipeline/llm.py"
  - "scripts/evaluate_leaf.py"
  - "scripts/draft_expectations.py"
  - "scripts/replay_eligibility.py"
  - "scripts/verify_grounding.py"
  - "tests/fixtures/postings/**"
  - "tests/fixtures/job_extractor/**"
  - "tests/fixtures/schemas/**"
  - "tests/unit/test_eligibility_*.py"
  - "tests/unit/test_extractor_*.py"
  - "tests/unit/test_replay_eligibility.py"
  - "tests/unit/test_verify_grounding.py"
  - "docs/ELIGIBILITY_FLOW.md"
---

# Eligibility and extraction leaves

## Leaves and grounding

The leaves are pure: text in, prompt/schema/grounding out. They never call a model, open a browser, or touch persistence. The eligibility model authors the decision in one call; Python never re-derives geographic meaning. Only the canonical missing-information `unknown` may cite no evidence, every other verdict needs a supporting excerpt, an excerpt cited in both buckets is rejected, and repeats inside one bucket are merged. An excerpt is grounded when its words occur in the posting as one unbroken run of whole words in the same order: case, punctuation, symbols, and whitespace are ignored, while paraphrase, reordering, partial words, and text stitched from separate passages fail. The stored evidence is the posting's own text for the matched span, not the model's copy. Grounding proves quotes exist, not that they were read correctly. `job_pipeline` persists the decision, reason, supporting and conflicting evidence, and the automatic prompt hash atomically, reuses a decision only for the same content and prompt hash, and runs extraction for jobs whose current decision is eligible on the same stored content.

## Evaluation corpora and gates

`opportunity-screening-v2` holds 32 reviewed postings: 24 development cases with operator-reviewed `expected_evidence.json` obligations (supporting, conflicting, or either-bucket excerpts plus conflict pairs) and 8 held-out `exposed_regression` cases. `opportunity-screening-blind-v1` holds 51 blind cases with reviewed obligations. An obligation is met when a cited excerpt contains one of its alternatives as a run of whole words. Draft obligations credential-free with `scripts/draft_expectations.py`, require operator review, record or replay at least five times with `scripts/evaluate_leaf.py`, and never treat an unreviewed draft as truth. The gates require at least 99% grounded calls and measure critical evidence recall over grounded calls; gate results fail while any obligation is pending, any divergent reason lacks an accepted operator disposition, or held-out or blind evaluation lacks a freeze record written by a passing development run. Live model comparison is manual and must not become a secret-bearing CI gate. `LiteLLMCaller` pins `temperature=0` unless a `reasoning_effort` is given, because reasoning models reject it; `scripts/evaluate_leaf.py --reasoning-effort` binds recordings, reason reviews, and freeze records to that effort. Offline `ReplayCaller` and evaluator replay need no provider credential. `scripts/evaluate_leaf.py --record` and `scripts/replay_eligibility.py run` need one only when a required artifact is missing and a live provider call must be made; neither runs in CI.

## Prompt hashes and model defaults

There are no version tags to bump. `ELIGIBILITY_PROMPT_HASH` and the extractor's `PROMPT_HASH` are automatic fingerprints that change whenever prompt, input-wrapper, or schema bytes change: each decision stores the eligibility hash, a decision is reused only under the same hash, and evaluation recordings are tied to it so one prompt's answers are never scored as another's. Changing the prompt, the grounding rules, or the model never blocks the pipeline and never reprocesses jobs on its own; `reprocess --from-phase eligibility` re-decides a job. Eligibility defaults to `gpt-5.4-mini-2026-03-17` at `medium` effort (`settings.ELIGIBILITY_MODEL` and `ELIGIBILITY_REASONING_EFFORT`); extraction keeps `gpt-4.1-mini` (`DEFAULT_MODEL`), which was never compared against another model. `eligibility`, `extraction`, and `reprocess` accept `--reasoning-effort {minimal,low,medium,high}`, which sends that effort to a reasoning model instead of `temperature=0`; each pipeline run and attempt records it in a nullable `reasoning_effort` column (null means temperature 0). Unset, eligibility uses the default model's `medium` effort; an explicit `--model` drops that default effort, and extraction uses none.

## Technology normalization

Technology normalization belongs in `job_extractor/normalize.py` and `job_extractor/data/technologies.json`, not in the model prompt. Preserve raw mentions and evidence when extending aliases.
