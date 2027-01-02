# OpenCRE #1319 — public-safe reproduction guide (candidate evaluation only)

This guide records the actual historical invocation, exact configuration and missing prerequisites. It is not a standalone reproducible promoted baseline. No private paths, credentials, raw DB, protected source texts or private query-vector captures accompany this guide. The companion [sanitized C-only launcher](opencre_c_only_reproduction.py) is a portability adaptation of the actual local launcher; its CLI/syntax are checked offline, but it cannot reproduce the original numerical output without the captures described below. Recreating data/LLM calls can produce different results; do not present them as identical captured output.

## Inputs and scope

- Repository staging base: de6b1fb88c128a3eb37a216f05784839e59cf73d; original fixture commit: 0309379217a2c43fb602ce4d840b4e16794352bf. Use the reviewed expanded fixture/test patch (separate from the mapper patches) with 30 cases, original ten frozen, two audit-only deferrals. The source-verified fixture is unchanged across measured split arms.
- Isolated PostgreSQL 16.16, pgvector 0.8.7. Original measured corpus: 522 CRE name vectors and 69 standards (41 real source bodies, 28 stubs), no summary vectors. This is the summary-off diagnostic, not the full promoted corpus. Source copyrights/versions prevented source-complete regeneration; no broad redistribution.
- Preserve the original A/B inputs; exact captures needed for bit-identical C reruns: the original and expanded B knowledge/harvest rows and run IDs, graph with exact standard and CRE vectors, original 133 safety/shortlist cache records (or subsequent 148 for split reruns), and all 226 query embeddings from the same Gemini model and exact input hashes. The original 70 grouped vectors and expanded 156 individually hashed vectors are not supplied publicly. Use an isolated authorized clone and independently authorized source data. No provider fallback or production database.
- Base mapper setup includes existing #1171 lifecycle workaround and separate prior-boost correction for expanded measured run. Only later C-only comparisons include pre-margin confidence correction. These are separate proposals, not bundled into the reviewed fixture/test diff. Exact C-only code SHA256: pipeline cc0b6be9fc3ce70c3dff0cd9856c250251072e439c6cc4c11694f769d14bf132, prior 281f80290caf511eb0de89ec188315c61b050302e9a26953a13f1de1dbded601, factory 1451555bd9fe1337b96a934a7bb3ced477e6e18564ade1eec59b34937b1aacf8. Existing #1291 graph repair is independently verified on in-memory duplicate only, not applied to measured runs.

## Exact historical harness arguments

The commands below were invoked inside a guarded local launcher/environment. They are the actual repository command arguments, but require the isolated configured data and model. Output filenames below are sanitized; run IDs and arguments are not changed.

    python scripts/oie_owasp_eval/run_b2_pr_mappings.py --only-fixtures d3fend --run-id orch-b2-d3fend-local-hub-pilot-20270102-03 --out original.json
    python scripts/oie_owasp_eval/run_b2_pr_mappings.py --only-fixtures d3fend --score-only --run-id orch-b2-d3fend-local-hub-pilot-20270102-03 --out original-score.json
    python scripts/oie_owasp_eval/run_b2_pr_mappings.py --only-fixtures nist_800_53_v5 --run-id orch-b2-reference-nist-summaryoff-20270102-02 --out nist-control.json
    python scripts/oie_owasp_eval/run_b2_pr_mappings.py --only-fixtures d3fend --include-d3fend-no-match --run-id orch-b2-d3fend-expanded-corrected-20270102-01 --out expanded-corrected.json

NIST comparison used the repository's existing 48-row gold with a temporary harness registration only: {"fixture_name":"nist_800_53_v5","gold_file":"nist_800_53_v5.json","label":"NIST SP 800-53 Rev. 5 (existing 48-row fixture)","pr":0,"cache_only":true}. The original 2/9 run's C-only later resumed with #1171; original score-only command reconstructs persisted decisions. No NIST scorer changes.

## Same historical configuration

Set these explicitly, with authorized local cache and model only; remaining promoted defaults unchanged. Use Gemini Developer API standard embedding model 3072 dimension and explicit same chat model in all relevant model variables. In historical C-only runs the launcher used only exact captured vectors. Do not enable paid service merely to run the comparison.

    CRE_LIBRARIAN_CRE_SUMMARY=0
    CRE_LIBRARIAN_DUAL_INDEX=1
    CRE_LIBRARIAN_MARGIN_GAMMA=0.85
    CRE_LIBRARIAN_RETRIEVER_BACKEND=pgvector
    CRE_LIBRARIAN_STANDARD_RETRIEVAL=0
    CRE_LIBRARIAN_CROSS_ENCODER=1
    CRE_LIBRARIAN_CROSSENCODER_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2
    CRE_LIBRARIAN_SAFETY_GUARD=1
    CRE_LIBRARIAN_SHORTLIST_JUDGE=1
    CRE_LIBRARIAN_LINK_THRESHOLD=0.8
    CRE_LIBRARIAN_TEMPERATURE=1.0
    CRE_LIBRARIAN_DEVICE=cpu
    CRE_EMBED_MODEL=gemini/gemini-embedding-001
    CRE_EMBED_DIM=3072
    CRE_VALIDATE_EMBED_DIM_ON_INIT=0
    CRE_LLM_MAX_RETRIES=0
    CRE_LIBRARIAN_EMBED_BATCH_SIZE=4
    CRE_NOISE_FILTER_LLM_MODEL=gemini/gemini-3.5-flash-lite
    CRE_LIBRARIAN_SHORTLIST_JUDGE_MODEL=gemini/gemini-3.5-flash-lite
    CRE_LIBRARIAN_SAFETY_GUARD_MODEL=gemini/gemini-3.5-flash-lite
    CRE_LIBRARIAN_METADATA_MODEL=gemini/gemini-3.5-flash-lite
    CRE_LIBRARIAN_METADATA_FALLBACK_MODEL=gemini/gemini-3.5-flash-lite
    CRE_LIBRARIAN_EDITION_REMAP_MODEL=gemini/gemini-3.5-flash-lite

Original initial embedding batch was 32, later held to 4 for throttling only. Both-corrected comparison explicitly sets CRE_LIBRARIAN_PRIOR_CAGE=1; dev and exposed sensitivity explicitly set 0. Same temperature and margin, no score-based threshold changes.

## Actual C-only execution and scoring

The historical launcher used build_components(db,config=cfg), run_librarian_queue(db.session,run_id,components,cfg,at=...,sink=DbEnvelopeSink(db.session,run_id),dry_run=False) and then called the existing score-only harness. It gave the library the exact cached vectors (matched by SHA256 of UTF-8 input); loading any unknown input was a hard error. Actual safety/judge cache retained; new necessary chat attempts guarded, same model only, no retries on provider errors. Separate local snapshots guarded against touching live DB. The sanitized companion launcher implements this procedure with explicit environment-supplied DSNs, an owner-supplied cache and explicit clone acknowledgement; no credentials are hard-coded. It is intentionally fail-closed when captures or audited model configuration are absent.

Before running, prepare separate local snapshots with a trusted DBA procedure, not on production:
- Both-corrected clone: unchanged A/B data, prior idempotence + margin-before-pruning patch, existing #1171 workaround, clear only 85 former C decisions in the disposable clone and reset exactly those 85 B rows.
- Development clone: from completed both-corrected prior-on snapshot; retag only 26 reviewed development B/harvest rows (6 positive sections/3 no-match) to a fresh development run ID, reset their consumed flag; retain other old rows/decisions under previous run ID. Run prior off.
- Exposed remainder clone: independent clone from completed both-corrected prior-on snapshot; after freezing development-selected prior-off settings, retag exactly 59 previously exposed B/harvest rows (15 positive/6 no-match) to a fresh run ID. No subsequent selection or independent holdout claim.

Required private inputs: set the environment variable OPENCRE_CAPTURE_SOURCE_DSN to the authorized local original capture named cre_prodclone, and DEV_DATABASE_URL to the prepared disposable clone (names cre_b2_d3fend_both_corrected, cre_b2_d3fend_prioroff_dev, or cre_b2_d3fend_prioroff_heldout for each mode), both PostgreSQL Unix-socket URLs of the form postgresql://LOCAL_USER@/DATABASE?host=/ABSOLUTE/LOCAL/SOCKET&port=PORT. Do not publish a DSN containing credentials. Set HF_HOME to the existing local MiniLM cache; model fetching is disabled. If nonzero new-chat cap is requested, set GEMINI_API_KEY securely in the process environment only using an independently verified free project; never include it in commands, files or public comments.

The capture directory must contain:
- exact-query-embedding-checkpoints/<batch-sha256>.json, with model,input_hash,vectors; batch hash is SHA256 of JSON [model, ordered exact texts], compact separators, UTF-8; original text order is saved knowledge_queue ordered created_at,id.
- expanded-exact-query-checkpoints-20270102/<input-sha256>.json, with model,input_sha256,embedding; each individual input hash is SHA256 of exact UTF-8 text.
- expanded-d3fend-query-preflight.json, with model,reuse_hashes,fresh_hashes; the two sets must exactly correspond to 70 original and 156 expanded vectors. The launcher builds the mode's allowlist directly from its prepared B-row texts and refuses additional embedding inputs.

These captures are not published here. A maintainer can prepare an equivalent authorized snapshot, but a new independently rebuilt corpus may differ numerically. The historical ledger counts are evidence, not today's free allocation.

Exact sanitized launch examples, after preparing those local inputs:
    python scripts/oie_owasp_eval/experiments/opencre_c_only_reproduction.py --mode both-on --repo . --capture-dir /path/to/authorized-captures --out-dir ./comparison-both --quota-day-pacific YYYY-MM-DD --prior-chat-attempts 218 --max-new-chat 100 --ack-disposable-clone
    python scripts/oie_owasp_eval/experiments/opencre_c_only_reproduction.py --mode dev-off --repo . --capture-dir /path/to/authorized-captures --out-dir ./comparison-dev --quota-day-pacific YYYY-MM-DD --prior-chat-attempts 267 --max-new-chat 35 --ack-disposable-clone
    python scripts/oie_owasp_eval/experiments/opencre_c_only_reproduction.py --mode exposed-off --repo . --capture-dir /path/to/authorized-captures --out-dir ./comparison-exposed --quota-day-pacific YYYY-MM-DD --prior-chat-attempts 293 --max-new-chat 75 --ack-disposable-clone

The values 218/267/293 reproduce historical ledger starting counts, not current quota or requested billing. For a later rerun enter independently checked actual current-day usage; default max-new-chat=0. Use only a verified unbilled/free project if making calls. The script cannot verify an account's billing tier itself. Stop on provider error, unknown vector, unexpected model, unexpected DB or section counts.

The resulting actual harness score commands were:
    python scripts/oie_owasp_eval/run_b2_pr_mappings.py --only-fixtures d3fend --include-d3fend-no-match --score-only --run-id orch-b2-d3fend-expanded-corrected-20270102-01 --out both-corrected-prioron.json
    python scripts/oie_owasp_eval/run_b2_pr_mappings.py --only-fixtures d3fend --include-d3fend-no-match --score-only --run-id orch-b2-d3fend-dev-prioroff-20270102-01 --out prioroff-development.json
    python scripts/oie_owasp_eval/run_b2_pr_mappings.py --only-fixtures d3fend --include-d3fend-no-match --score-only --run-id orch-b2-d3fend-exposed-heldout-prioroff-20270102-01 --out prioroff-exposed-sensitivity.json

The development report lists 15 unrun positive sections and six unrun no-match as unaligned; exposed remainder lists six and three unrun respectively. Combine only disjoint observed sections, not all rows from each report. Actual measured prior-off candidate recall 5/6 +12/15 =17/21, prior-on both fixes 1/6 +2/15 =3/21. All85 chunks routed to human review (not human-adjudicated), zero auto-links, 58 positive review and 27 no-match review. All nine no-match sections review-only, not verified correct automatic abstentions. Source-complete promoted run remains unverified; this is a previously exposed sensitivity diagnostic.

## Test and evidence

Fixture/test patch contains canonical provenance mutation assertions, cache-only failure scope and opt-in no-match metric. 18 focused tests passed. Independent separate mapper correctness patches yielded 545 combined unit tests (2 skipped, zero failures), hermetic 512 C0 and five explicit checks; no semantic score from hermetic stub. Full broad lint/mypy/test unavailable in the isolated setup. No production configuration change recommended.
