#!/usr/bin/env python
"""Module C regression harness — C.0 through C.4 over the golden set.

On top of the W1 skeleton (golden dataset + scorer + TRACT hub-firewall), every
golden row runs through the C.0 boundary, and these two reports are offline:

1. SectionValidator — each row is adapted to a synthetic knowledge_queue row
   and must validate into an internal ``Section``; the harness prints the
   validation pass rate per slice.
2. ExplicitLinkResolver — sections citing a CRE id resolve deterministically
   (no ML); the explicit slice is gated at 100% correctness.

The semantic path needs ``--use_live_embeddings``, because there is no honest
offline value: the candidate pool must be the real CRE-node vectors, and seeding
it from golden text is the leakage the hub firewall exists to strip. Under that
flag the run retrieves and reranks each row once (``live_audits``) and three
reports share those shortlists:

3. C.1 retrieval recall@k and C.2 rerank top-1 over the positive slice.
4. C.3 temperature calibration — fits one ``T`` and gates on ECE < 0.10. This is
   the only live report that sets the exit status: a failed *or* skipped gate
   returns nonzero, so a live run cannot pass without calibration having run.
5. C.4 decision accuracy — thresholds that same fitted ``T`` through ``decide()``.
   Informational only, since the SafetyGuard flags are not wired until W8 and
   tuning tau is the W7 experiment.
"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Tuple

# Bootstrap project root onto sys.path so this runs as a standalone script.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from application.utils.librarian.config_loader import load_config
from application.utils.librarian.explicit_link_resolver import (
    ResolutionOutcome,
    resolve,
)
from application.utils.librarian.hub_firewall import HubRep, firewall, leaks
from application.utils.librarian.schemas import GoldenDatasetRow
from application.utils.librarian.scoring import score_case
from application.utils.librarian.section_validator import (
    Section,
    SectionValidationError,
    section_from_queue_row,
)

if TYPE_CHECKING:  # the live calibration deps are imported lazily below
    from application.utils.librarian.calibration.temperature import TemperatureScaler

# Harness-only synthetic provenance: golden rows are not queue rows, so we
# synthesize the minimum B-shaped row needed to exercise the C.0 boundary.
# The shape tracks Module B's live ``knowledge_queue`` (v0.2, merged in #989),
# not the flat pre-W8 mirror — if it drifts again, every row fails validation
# and the slice gates below stop grading anything.
_SYNTHETIC_SHA = "0" * 40
_SYNTHETIC_CREATED_AT = "2026-06-01T00:00:00Z"
_SYNTHETIC_RUN_ID = "golden-harness"
_SCHEMA_VERSION = "0.2.0"


def load_dataset(path: str) -> List[GoldenDatasetRow]:
    """Load and validate the golden set, rejecting duplicate row ids.

    The live reports key their shared audits by ``row.id``, so two rows sharing an
    id would collapse in that dict and one row would be scored against the other's
    shortlist. The schema only requires an id to be non-empty, so uniqueness is
    enforced here rather than discovered as a wrong number downstream.
    """
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    rows = [GoldenDatasetRow.model_validate(row) for row in raw]
    duplicates = sorted(
        row_id for row_id, n in Counter(r.id for r in rows).items() if n > 1
    )
    if duplicates:
        raise ValueError(
            f"golden dataset {path} has duplicate row ids: {', '.join(duplicates)}; "
            "ids key the shared retrieval audits and must be unique"
        )
    return rows


def queue_row_from_golden(row: GoldenDatasetRow) -> dict:
    """Adapt a golden row into the knowledge_queue shape C.0 validates.

    Golden rows carry no chunk or artifact identity — they predate the A->B->C
    id-space — so the harness mints deterministic stand-ins from the row id.
    Deterministic, not random: two runs over the same dataset must produce the
    same ids, or the shared audits keyed off them stop lining up.

    Everything here is a synthetic github-repo-path row. The golden set is drawn
    from checked-in OWASP standards, so ``repo_path`` is the honest locator kind;
    an rss-shaped variant would exercise a provenance branch the dataset has no
    examples of.
    """
    standard = row.input.source_standard.value if row.input.source_standard else "OTHER"
    path = row.provenance.section_path or "unknown.md"
    artifact_id = f"art:golden/{standard}:{path}"
    return {
        "id": row.id,
        # The row id is already unique (load_dataset enforces it), so it is a
        # sound dedup key without hashing the text.
        "content_hash": hashlib.sha256(row.id.encode("utf-8")).hexdigest(),
        "chunk_id": f"chk:{artifact_id}:0",
        "artifact_id": artifact_id,
        "pipeline_run_id": _SYNTHETIC_RUN_ID,
        "schema_version": _SCHEMA_VERSION,
        "source_type": "github",
        "source_repo": f"golden/{standard}",
        "source_commit_sha": _SYNTHETIC_SHA,
        "locator_kind": "repo_path",
        "locator_path": path,
        # One span per golden row: the dataset stores whole sections, already
        # chunked by hand, so there is no second span to point at.
        "span_index": 0,
        "span_total": 1,
        "text": row.input.text,
        "confidence": 0.99,
        "llm_label": "KNOWLEDGE",
        "created_at": _SYNTHETIC_CREATED_AT,
        "consumed_at": None,
    }


def build_stub_hub(rows: List[GoldenDatasetRow]) -> List[HubRep]:
    # The golden standards are already linked into OpenCRE, so seed the hub
    # from their own text. This is the leakage the firewall must strip.
    # W3 replaces this with the real CRE vector hub.
    return [HubRep(row.id, row.input.text) for row in rows]


def known_cre_ids(rows: List[GoldenDatasetRow]) -> Set[str]:
    # Harness registry stub: every CRE id the golden set references is a real
    # cre.external_id (see provenance). W3 swaps in the DB-backed id set.
    ids: Set[str] = set()
    for row in rows:
        ids.update(row.expected.cre_ids or [])
        if row.input.explicit_cre_ref:
            ids.add(row.input.explicit_cre_ref)
    return ids


def predict(section: Section, registry: Set[str], hub: List[HubRep]) -> List[str]:
    # C.0.5: deterministic explicit path. Unknown/conflicting references route
    # to review (no auto-link), so they predict nothing here.
    resolution = resolve(section.text, registry)
    if resolution.outcome == ResolutionOutcome.resolved:
        return list(resolution.cre_ids)
    # Semantic path (C.1 retriever + C.2 ranker) lands W3/W4.
    return []


def _build_live_pipeline(
    cache_file: str,
    top_k: int,
    threshold: float,
    top_n_rerank: int,
    crossencoder_model: str,
):
    """Construct the live C.1 retriever + C.2 reranker against the OpenCRE DB.

    Live deps are imported lazily so the offline harness needs neither a DB, an
    embedding model, nor the cross-encoder stack. Called once per run from
    ``main`` and shared by every live report (recall/top-1, the C.3 ECE gate, and
    the C.4 decision accuracy), so the heavy hub + model load happens a single
    time and the id-space translation stays in one place.
    """
    from application.cmd.cre_main import db_connect
    from application.defs import cre_defs
    from application.prompt_client import prompt_client
    from application.utils.librarian.candidate_retriever import (
        CandidatePool,
        CandidateRetriever,
    )
    from sqlalchemy import text as _sql_text
    from application.utils.librarian.cross_encoder import (
        CrossEncoderReranker,
        build_cross_encoder_score_fn,
    )

    database = db_connect(path=cache_file)
    ph = prompt_client.PromptHandler(database=database)

    # The embeddings pool is keyed by the CRE's internal UUID (add_embedding
    # stores cre_id=db_object.id), but the golden dataset and the explicit
    # resolver both speak external_ids ("616-305"). Translate the pool/reranker
    # keys to external_id so recall/top-1 compare in the same id-space. Keys not
    # in the map (a DB that already stores external_ids) pass through unchanged.
    id_to_ext = {
        row[0]: row[1]
        for row in database.session.execute(
            _sql_text("SELECT id, external_id FROM cre")
        )
        if row[1]
    }

    def _to_ext(mapping):
        return {id_to_ext.get(k, k): v for k, v in mapping.items()}

    pool = CandidatePool.from_mapping(
        _to_ext(database.get_embeddings_by_doc_type(cre_defs.Credoctypes.CRE.value))
    )
    retriever = CandidateRetriever(
        embed_fn=ph.get_text_embeddings,
        pool=pool,
        top_k=top_k,
        threshold=threshold,
    )
    reranker = CrossEncoderReranker(
        score_fn=build_cross_encoder_score_fn(crossencoder_model),
        top_n=top_n_rerank,
        cre_texts=_to_ext(
            database.get_embedding_contents_by_doc_type(cre_defs.Credoctypes.CRE.value)
        ),
    )
    return retriever, reranker


def live_audits(
    rows: List[GoldenDatasetRow],
    retriever,
    reranker,
) -> Dict[str, Any]:
    """Retrieve + rerank every row once, keyed by golden row id.

    Every live report wants the same thing per row: the reranked shortlist. The
    cross-encoder pass is the expensive step (one inference per candidate pair),
    and the positive slice is read by more than one report, so computing the
    audits here means a live run pays for exactly one retrieve + rerank per row
    regardless of how many reports consume it.
    """
    return {
        row.id: reranker.rerank(row.input.text, retriever.retrieve(row.input.text))
        for row in rows
    }


def report_retrieval_recall(
    rows: List[GoldenDatasetRow],
    audits: Dict[str, Any],
    top_k: int,
    top_n_rerank: int,
) -> None:
    """Measure the live C.1 -> C.2 pipeline over the positive slice (v1).

    Reads the shared ``audits`` from ``live_audits`` (computed once in ``main``)
    so the DB, embedding model, and cross-encoder load once per run and no row is
    retrieved or reranked twice. Two metrics, both live — there is no honest
    offline value: the candidate pool must be the real CRE-node vectors, and
    seeding it from the golden text is exactly the leakage the hub firewall
    strips.

    - retrieval recall@k (C.1): does the expected CRE id make it into the top-K
      shortlist the reranker will see? A miss here is unrecoverable downstream.
    - rerank top-1 (C.2): after the cross-encoder re-reads each pair and re-sorts
      the shortlist, is the #1 candidate an expected CRE? This is the first
      end-to-end accuracy number for the search path (W4 target >= 0.80).
    """
    # Only rows that were actually audited count toward the denominator, so the
    # printed fractions never silently divide by rows no report ever scored.
    positives = [
        r
        for r in rows
        if r.slice.value == "positive" and r.expected.cre_ids and r.id in audits
    ]
    if not positives:
        print("retrieval recall: no positive rows with expected ids in this selection")
        return
    any_hit = all_hit = top1_hit = 0
    for row in positives:
        audit = audits[row.id]
        retrieved = {c.cre_id for c in audit.candidates}
        expected = set(row.expected.cre_ids or [])
        if expected & retrieved:
            any_hit += 1
        if expected <= retrieved:
            all_hit += 1
        if audit.reranked and audit.reranked[0].cre_id in expected:
            top1_hit += 1
    n = len(positives)
    print(
        f"retrieval recall@{top_k} (live, {n} positive rows): "
        f"any-hit {any_hit}/{n} ({any_hit / n:.0%}), "
        f"all-hit {all_hit}/{n} ({all_hit / n:.0%})"
    )
    print(
        f"rerank top-1 (C.2, top_n={top_n_rerank}): "
        f"{top1_hit}/{n} ({top1_hit / n:.0%})"
    )


def calibration_set(
    rows: List[GoldenDatasetRow],
    audits: Dict[str, Any],
) -> Tuple[List[List[float]], List[float]]:
    """The (shortlist, is-top1-correct) pairs temperature is fit on.

    Drawn from the positive + hard_negative slices: each row contributes its
    *reranked shortlist* of logits, labelled 1 iff its top-1 candidate is an
    expected CRE (hard_negatives expect none, so they supply the 0 class). Both
    slices are needed or the fit is degenerate.

    Split out so the C.3 gate and the C.4 decision report derive the calibration
    set exactly once from the same shared audits, rather than each rebuilding it
    and fitting its own ``T`` off a separate rerank pass.
    """
    logit_sets: List[List[float]] = []
    labels: List[float] = []
    for row in rows:
        if row.slice.value not in ("positive", "hard_negative"):
            continue
        audit = audits.get(row.id)
        if audit is None:
            continue
        reranked = [c for c in audit.reranked if c.score_rerank is not None]
        if not reranked:
            continue
        expected = set(row.expected.cre_ids or [])
        logit_sets.append([float(c.score_rerank) for c in reranked])
        labels.append(1.0 if reranked[0].cre_id in expected else 0.0)
    return logit_sets, labels


def calibration_eligible(rows: List[GoldenDatasetRow]) -> int:
    """Rows the C.3 fit is *supposed* to draw on: the positive + hard_negative
    slices of the selection. ``calibration_set`` may return fewer (no audit, or an
    empty reranked shortlist); the gate counts against this number so a drop is
    never silent (#1166, same class as the explicit-gate fix in #1140)."""
    return sum(1 for r in rows if r.slice.value in ("positive", "hard_negative"))


def report_calibration(
    rows: List[GoldenDatasetRow],
    audits: Dict[str, Any],
) -> Tuple[int, Optional["TemperatureScaler"]]:
    """Fit temperature on the golden set and report the Week 5 ECE gate (< 0.10).

    Reads the shared ``audits`` from ``live_audits``, the same shortlists
    ``report_retrieval_recall`` scores, so the positive slice is not retrieved and
    reranked a second time just to calibrate on it. Confidence is the top-1 mass
    of softmax(logits / T); prints ECE at T=1 vs the fitted T and PASS/FAIL. PASS
    needs ECE < 0.10 and every eligible row to have reached the fit (#1166).

    Returns ``(status, scaler)``. Status is 1 on a failed gate, on eligible rows
    missing from the fit, and on a degenerate calibration set, so a live run can
    never exit 0 without the gate actually having run over the whole selection.
    The fitted scaler is handed back (``None`` when the set
    was degenerate) so the C.4 report thresholds on this same ``T`` instead of
    fitting its own.
    """
    from application.utils.librarian.calibration.temperature import (
        TemperatureScaler,
        expected_calibration_error,
        fit_temperature,
    )

    logit_sets, labels = calibration_set(rows, audits)
    # Coverage first, so the degenerate path below also says how many of the
    # eligible rows reached the fit instead of only "need both outcomes".
    eligible = calibration_eligible(rows)
    used = len(labels)
    print(f"calibration (C.3): reached calibration: {used}/{eligible}")
    if used < eligible:
        print(
            f"calibration (C.3): {eligible - used} of {eligible} eligible rows did not "
            "reach the fit (no audit or empty reranked shortlist)"
        )

    if len(set(labels)) < 2:
        # Degenerate calibration set: single-class labels, or nothing left after
        # dropping rows with an empty shortlist. Either way the ECE gate did not
        # run, so this must not exit 0 — a skipped gate reported as success lets
        # CI greenwash a live run in which calibration was never checked.
        print(
            "calibration (C.3): need both outcomes in the selection (positive + "
            "hard_negative slices) to fit temperature; got "
            f"{len(labels)} row(s) covering {len(set(labels))} class(es); "
            "FAILED (gate did not run)"
        )
        return 1, None

    scaler = fit_temperature(logit_sets, labels)
    conf_raw = [TemperatureScaler(1.0).confidence(s) for s in logit_sets]
    conf_cal = [scaler.confidence(s) for s in logit_sets]
    ece_raw = expected_calibration_error(conf_raw, labels)
    ece_cal = expected_calibration_error(conf_cal, labels)
    # The gate counts against every eligible positive and hard-negative row in
    # the selection (the slices C.3 fits on). Rows that never reached the fit
    # (no audit, empty shortlist) shrink the denominator silently otherwise,
    # and a hollowed-out set can still print PASS (#1166).
    coverage_ok = used == eligible
    ece_ok = ece_cal < 0.10
    gate_ok = ece_ok and coverage_ok
    print(
        f"calibration (C.3, {used} rows): fitted T={scaler.temperature:.3f}; "
        f"ECE {ece_raw:.3f} (raw, T=1) -> {ece_cal:.3f} (calibrated, in-sample); "
        f"gate ECE<0.10: {'PASS' if gate_ok else 'FAIL'}; "
        f"reached calibration: {used}/{eligible}"
    )
    if not coverage_ok:
        print(
            "calibration (C.3): FAILED (gate denominator incomplete; "
            f"ECE alone {'met' if ece_ok else 'missed'} the bar)"
        )
    return (0 if gate_ok else 1), scaler


def report_decision_accuracy(
    rows: List[GoldenDatasetRow],
    audits: Dict[str, Any],
    scaler: "TemperatureScaler",
    threshold: float,
) -> int:
    """Run the full C.1 -> C.4 decision over the golden set and measure how often
    ``decide()`` lands on the expected auto-link-vs-review call.

    Takes the ``scaler`` already fitted by ``report_calibration`` and the shared
    ``audits``, so the calibration set is derived once and ``T`` is fit once per
    run: this report re-uses both rather than rebuilding the set and fitting its
    own ``T`` off a second rerank pass. For every golden row carrying an expected
    decision: C.3 confidence (top-1 softmax mass) -> ``decide()`` at the auto-link
    threshold. Reports the linked-vs-review accuracy (the meaningful C.4 number at
    this fixed threshold) and, for expected-review rows, how often the
    ``reason_code`` matches too.

    Informational — it does not fail the run: the SafetyGuard flags (adversarial /
    update_ambiguous) are not wired yet, so ``decide()`` sees them as False here and
    reason codes that depend on them lag until that lands; and tuning the threshold
    itself is the Week 7 experiment, so hard-gating it now would be premature.
    """
    from application.utils.librarian.decision_engine import decide
    from application.utils.librarian.schemas import Decision

    selected = [r for r in rows if r.expected.decision is not None]
    graded = [r for r in selected if r.id in audits]
    if len(graded) < len(selected):
        # Informational report, but a silent drop still hides a broken pipeline;
        # say so even when nothing at all could be graded.
        print(
            f"decision (C.4): {len(selected) - len(graded)} of {len(selected)} rows "
            "with an expected decision had no audit and were not graded"
        )
    if not graded:
        if selected:
            print(
                f"decision (C.4): none of the {len(selected)} rows with an expected "
                "decision could be graded (no audits)"
            )
        else:
            print("decision (C.4): no rows with an expected decision in this selection")
        return 0

    dec_match = reason_match = 0
    link_total = link_correct = review_total = review_correct = 0
    for row in graded:
        audit = audits[row.id]
        reranked = [c for c in audit.reranked if c.score_rerank is not None]
        logits = [float(c.score_rerank) for c in reranked]
        cre_ids = [c.cre_id for c in reranked]
        confidence = scaler.confidence(logits) if logits else 0.0
        result = decide(confidence, cre_ids, threshold=threshold)
        matched = result.decision == row.expected.decision
        if matched:
            dec_match += 1
        if row.expected.decision == Decision.linked:
            link_total += 1
            link_correct += matched
        elif row.expected.decision == Decision.review:
            review_total += 1
            review_correct += matched
            if result.reason_code == row.expected.reason_code:
                reason_match += 1

    # Overall agreement plus the two directions split out, because a single
    # accuracy hides the story at an untuned threshold: at tau=0.80 the softmax
    # top-1 mass of a correct-but-close winner is often ~0.5, so many correct
    # positives fall *below* the bar and route to review (the safe direction).
    # Auto-link recall vs review recall makes that visible; W7 tunes tau.
    n = len(graded)
    print(
        f"decision (C.4, {n} rows @ tau={threshold:.2f}): "
        f"overall {dec_match}/{n} ({dec_match / n:.0%})"
    )
    if link_total:
        print(
            f"  auto-link recall (expected-linked rows): "
            f"{link_correct}/{link_total} ({link_correct / link_total:.0%})"
        )
    if review_total:
        print(
            f"  review recall (expected-review rows): "
            f"{review_correct}/{review_total} ({review_correct / review_total:.0%}); "
            f"reason_code match {reason_match}/{review_total} "
            f"({reason_match / review_total:.0%}) "
            f"(SafetyGuard flags not wired — flag-based codes lag)"
        )
    return 0


def main(argv: List[str]) -> int:
    cfg = load_config()
    parser = argparse.ArgumentParser(description="Module C eval harness (W2: C.0)")
    parser.add_argument("--dataset", required=True, help="path to golden_dataset.json")
    parser.add_argument("--slice", help="only evaluate this slice")
    parser.add_argument("--limit", type=int, help="cap number of rows")
    parser.add_argument("--threshold", type=float, default=cfg.link_threshold)
    parser.add_argument("--top_k_retrieval", type=int, default=cfg.top_k_retrieval)
    parser.add_argument("--top_k_rerank", type=int, default=cfg.top_k_rerank)
    parser.add_argument(
        "--no_hub_firewall",
        action="store_true",
        help="disable the leakage firewall (firewall is ON by default)",
    )
    parser.add_argument(
        "--use_live_embeddings",
        action="store_true",
        help="connect to the OpenCRE DB + embedding model and run every live "
        "report: C.1 retrieval recall@k and C.2 rerank top-1 over the positive "
        "slice, the C.3 ECE gate (which sets a nonzero exit status when it fails "
        "or cannot run), and the informational C.4 decision accuracy "
        "(needs an LLM + populated DB)",
    )
    parser.add_argument(
        "--cache_file",
        default="standards_cache.sqlite",
        help="OpenCRE cache DB path for --use_live_embeddings",
    )
    args = parser.parse_args(argv)

    rows = load_dataset(args.dataset)
    if args.slice:
        rows = [r for r in rows if r.slice.value == args.slice]
    if args.limit is not None:
        rows = rows[: args.limit]

    hub = build_stub_hub(rows)
    registry = known_cre_ids(rows)
    firewall_on = not args.no_hub_firewall

    per_slice = Counter(r.slice.value for r in rows)
    validated_per_slice: Counter = Counter()
    correct = 0
    stripped = 0
    explicit_total = 0
    explicit_correct = 0
    for row in rows:
        try:
            section = section_from_queue_row(queue_row_from_golden(row))
        except SectionValidationError:
            continue  # rejected at the boundary; counts against the pass rate
        validated_per_slice[row.slice.value] += 1

        hub_view = firewall(section.text, hub) if firewall_on else hub
        if firewall_on and leaks(section.text, hub):
            stripped += 1
        case_correct = score_case(
            row.expected.cre_ids or [], predict(section, registry, hub_view)
        )
        if case_correct:
            correct += 1
        if row.slice.value == "explicit":
            explicit_total += 1
            if case_correct:
                explicit_correct += 1

    print(f"loaded {len(rows)} golden rows from {args.dataset}")
    print("validation pass rate (C.0 boundary):")
    for slice_name in sorted(per_slice):
        passed = validated_per_slice[slice_name]
        total = per_slice[slice_name]
        print(f"  {slice_name:<14} {passed}/{total} ({passed / total:.0%})")
    print(
        f"hub-firewall: {'ON' if firewall_on else 'OFF'}; "
        f"stripped {stripped} leaking hub entries"
    )
    # A boundary that rejects everything silently un-grades every report below
    # it: nothing reaches the resolver, so the explicit gate has nothing to
    # count, reports PASS-by-vacuum, and the run exits 0. That is the same
    # skipped-gate-reports-success failure the C.3 calibration gate was fixed
    # for, and it is how a knowledge_queue schema drift would slip through.
    validated_total = sum(validated_per_slice.values())
    if rows and not validated_total:
        print(
            f"validation (C.0): 0/{len(rows)} rows validated — the whole golden "
            "set was rejected at the boundary, so no report below this line "
            "graded anything; FAILED (gates did not run). Most likely the "
            "synthetic row shape has drifted from Module B's knowledge_queue"
        )
        return 1

    explicit_expected = per_slice.get("explicit", 0)
    if explicit_expected and not explicit_total:
        print(
            f"explicit slice (C.0.5 resolver): 0/{explicit_expected} reached the "
            "resolver — every explicit row was rejected at the C.0 boundary; "
            "FAILED (gate did not run)"
        )
        return 1
    if explicit_total:
        gate_ok = explicit_correct == explicit_total
        print(
            f"explicit slice (C.0.5 resolver): {explicit_correct}/{explicit_total} "
            f"— gate 100%: {'PASS' if gate_ok else 'FAIL'}"
        )
        if not gate_ok:
            return 1
    calib_status = 0
    if args.use_live_embeddings:
        # Build the live pipeline once (DB + embedding model + cross-encoder), then
        # retrieve + rerank each row once, so the heavy model load *and* the
        # per-pair cross-encoder inference each happen a single time per run no
        # matter how many reports read the shortlists.
        retriever, reranker = _build_live_pipeline(
            args.cache_file,
            args.top_k_retrieval,
            args.threshold,
            args.top_k_rerank,
            cfg.crossencoder_model,
        )
        # Union of what the reports read: the calibration slices, plus any row
        # carrying an expected decision — C.4 grades those and they are not
        # confined to positive/hard_negative.
        audits = live_audits(
            [
                r
                for r in rows
                if r.slice.value in ("positive", "hard_negative")
                or r.expected.decision is not None
            ],
            retriever,
            reranker,
        )
        report_retrieval_recall(rows, audits, args.top_k_retrieval, args.top_k_rerank)
        calib_status, scaler = report_calibration(rows, audits)
        if scaler is not None:
            report_decision_accuracy(rows, audits, scaler, args.threshold)
        else:
            # No fitted T means no honest confidence for C.4 to threshold on.
            # report_calibration has already failed the run.
            print("decision (C.4): skipped — calibration produced no fitted T")
    else:
        print(
            "semantic pipeline (C.1 retrieve + C.2 rerank) + calibration (C.3) + "
            "decision (C.4): wired; recall@k, rerank top-1, the ECE gate, and the "
            "decision accuracy all need --use_live_embeddings (no CRE vectors "
            "offline — seeding from golden text would be leakage)"
        )
    print(f"correct overall (semantic path still stubbed): {correct}/{len(rows)}")
    return calib_status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
