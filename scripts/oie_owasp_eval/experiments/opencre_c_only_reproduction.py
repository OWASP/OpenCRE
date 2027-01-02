#!/usr/bin/env python3
"""Public-safe portability adaptation of the actual C-only diagnostic launcher.

Requires owner-authorized frozen graph/queue/cache captures, exact query-vector
checkpoint files, the reviewed fixture and separately applied correctness fixes.
No graph or database preparation, source fetching or model download is performed.
Defaults to no new chat requests; author must independently verify no billing.
This adaptation has only been syntax/CLI checked, not executed against a new DB.
"""

import argparse
import collections
import contextlib
import datetime
import hashlib
import json
import logging
import math
import os
import pathlib
import runpy
import sys
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

EMB = "gemini/gemini-embedding-001"
CHAT = "gemini/gemini-3.5-flash-lite"
ORIGINAL = "orch-b2-d3fend-local-hub-pilot-20270102-03"
EXPANDED = "orch-b2-d3fend-expanded-corrected-20270102-01"
DEV = {
    "D3-AL",
    "D3-MFA",
    "D3-EAL",
    "D3-ACH",
    "D3-SPP",
    "D3-OTP",
    "D3-IRV",
    "D3-DE",
    "D3-EMH",
}
EXPOSED = {
    "D3-ANET",
    "D3-CDP",
    "D3-CS",
    "D3-CP",
    "D3-VTV",
    "D3-ANCI",
    "D3-DKE",
    "D3-FMBV",
    "D3-UGPH",
    "D3-FE",
    "D3-MAN",
    "D3-MENCR",
    "D3-DLV",
    "D3-SFCV",
    "D3-UBA",
    "D3-FC",
    "D3-DNSCE",
    "D3-NPC",
    "D3-DRT",
    "D3-ER",
    "D3-ITF",
}
MODES = {
    "both-on": (
        "cre_b2_d3fend_both_corrected",
        EXPANDED,
        DEV | EXPOSED,
        85,
        133,
        226,
        100,
        "1",
    ),
    "dev-off": (
        "cre_b2_d3fend_prioroff_dev",
        "orch-b2-d3fend-dev-prioroff-20270102-01",
        DEV,
        26,
        148,
        69,
        35,
        "0",
    ),
    "exposed-off": (
        "cre_b2_d3fend_prioroff_heldout",
        "orch-b2-d3fend-exposed-heldout-prioroff-20270102-01",
        EXPOSED,
        59,
        148,
        157,
        75,
        "0",
    ),
}
CODE_HASHES = {
    "application/utils/librarian/pipeline.py": "cc0b6be9fc3ce70c3dff0cd9856c250251072e439c6cc4c11694f769d14bf132",
    "application/utils/librarian/prior_caged_retriever.py": "281f80290caf511eb0de89ec188315c61b050302e9a26953a13f1de1dbded601",
    "application/utils/librarian/factory.py": "1451555bd9fe1337b96a934a7bb3ced477e6e18564ade1eec59b34937b1aacf8",
    "scripts/oie_owasp_eval/fixtures/b2_review/d3fend.json": "e578caa3089332c99eedff7fb86a5a3159c7110f61276235e4902a998c8e1669",
}


class Stop(BaseException):
    """Non-retriable guard, including provider exceptions."""


def require(condition, message):
    if not condition:
        raise Stop(message)


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def valid_vector(v):
    return isinstance(v, list) and len(v) == 3072 and all(math.isfinite(x) for x in v)


def day():
    return datetime.datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()


def local_dsn(var, name):
    """Environment-supplied PostgreSQL DSN, constrained to a local Unix socket."""
    value = os.environ.get(var, "")
    u = urlsplit(value)
    q = parse_qs(u.query, keep_blank_values=True)
    require(
        u.scheme == "postgresql" and u.hostname in (None, "") and u.path == "/" + name,
        var + " must identify the required local capture/clone",
    )
    require(
        set(q) <= {"host", "port"}
        and len(q.get("host", [])) == 1
        and q["host"][0].startswith("/"),
        var + " must use an explicit absolute Unix socket",
    )
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument("--repo", type=pathlib.Path, required=True)
    parser.add_argument(
        "--capture-dir",
        type=pathlib.Path,
        required=True,
        help="owner-authorized exact-query-embedding-checkpoints/, expanded-exact-query-checkpoints-20270102/, expanded-d3fend-query-preflight.json",
    )
    parser.add_argument(
        "--out-dir", type=pathlib.Path, required=True, help="new directory"
    )
    parser.add_argument("--quota-day-pacific", required=True)
    parser.add_argument("--prior-chat-attempts", type=int, required=True)
    parser.add_argument("--max-new-chat", type=int, default=0)
    parser.add_argument("--ack-disposable-clone", action="store_true")
    args = parser.parse_args()
    dbname, run, sections, nrows, ncache, nvec, maxchat, prior = MODES[args.mode]
    ledger = {
        "mode": args.mode,
        "run_id": run,
        "provider_quota_day_pacific": args.quota_day_pacific,
        "chat_attempts": args.prior_chat_attempts,
        "new_chat_attempts": 0,
        "new_embedding_inputs": 0,
        "cached_inputs": 0,
        "cached_unique": 0,
        "status": "preflight",
    }
    out = args.out_dir.resolve()
    created = False

    def save():
        tmp = out / "quota.tmp"
        tmp.write_text(json.dumps(ledger, indent=2) + "\n")
        tmp.chmod(0o600)
        tmp.replace(out / "quota.json")

    try:
        require(
            args.ack_disposable_clone,
            "explicit disposable clone acknowledgement needed",
        )
        require(
            day() == args.quota_day_pacific and 0 <= args.prior_chat_attempts <= 450,
            "Pacific day or ledger mismatch",
        )
        require(
            0 <= args.max_new_chat <= maxchat
            and args.prior_chat_attempts + args.max_new_chat <= 450,
            "chat budget exceeds conservative cap",
        )
        if args.max_new_chat:
            require(
                bool(os.environ.get("GEMINI_API_KEY")),
                "authorized free-project key required",
            )
        repo = args.repo.resolve()
        captures = args.capture_dir.resolve()
        for rel, digest in CODE_HASHES.items():
            require(
                hashlib.sha256((repo / rel).read_bytes()).hexdigest() == digest,
                "frozen source mismatch: " + rel,
            )
        target_dsn = local_dsn("DEV_DATABASE_URL", dbname)
        source_dsn = local_dsn("OPENCRE_CAPTURE_SOURCE_DSN", "cre_prodclone")
        require(target_dsn != source_dsn, "capture and clone must be distinct")
        require(not out.exists(), "output directory must be new")
        out.mkdir(mode=0o700)
        created = True
        save()
        flags = {
            "FLASK_CONFIG": "development",
            "NO_LOAD_GRAPH_DB": "1",
            "CRE_LIBRARIAN_CRE_SUMMARY": "0",
            "CRE_LIBRARIAN_DUAL_INDEX": "1",
            "CRE_LIBRARIAN_MARGIN_GAMMA": "0.85",
            "CRE_LIBRARIAN_RETRIEVER_BACKEND": "pgvector",
            "CRE_LIBRARIAN_STANDARD_RETRIEVAL": "0",
            "CRE_LIBRARIAN_CROSS_ENCODER": "1",
            "CRE_LIBRARIAN_CROSSENCODER_MODEL": "cross-encoder/ms-marco-MiniLM-L-6-v2",
            "CRE_LIBRARIAN_SAFETY_GUARD": "1",
            "CRE_LIBRARIAN_SHORTLIST_JUDGE": "1",
            "CRE_LIBRARIAN_LINK_THRESHOLD": "0.8",
            "CRE_LIBRARIAN_TEMPERATURE": "1.0",
            "CRE_LIBRARIAN_DEVICE": "cpu",
            "CRE_EMBED_MODEL": EMB,
            "CRE_EMBED_DIM": "3072",
            "CRE_VALIDATE_EMBED_DIM_ON_INIT": "0",
            "CRE_LLM_MAX_RETRIES": "0",
            "CRE_LIBRARIAN_EMBED_BATCH_SIZE": "4",
            "CRE_LIBRARIAN_PRIOR_CAGE": prior,
            "CRE_NOISE_FILTER_LLM_MODEL": CHAT,
            "CRE_LIBRARIAN_SHORTLIST_JUDGE_MODEL": CHAT,
            "CRE_LIBRARIAN_SAFETY_GUARD_MODEL": CHAT,
            "CRE_LIBRARIAN_METADATA_MODEL": CHAT,
            "CRE_LIBRARIAN_METADATA_FALLBACK_MODEL": CHAT,
            "CRE_LIBRARIAN_EDITION_REMAP_MODEL": CHAT,
        }
        os.environ.update(flags)
        # Require already-local model files rather than downloading during run.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        sys.path.insert(0, str(repo))
        os.chdir(repo)
        logging.disable(logging.CRITICAL)
        import psycopg2
        from application.utils.librarian.embed_batch import texts_for_retrieval

        c = psycopg2.connect(source_dsn)
        c.set_session(readonly=True, autocommit=False)
        with c.cursor() as q:
            q.execute(
                "select text from knowledge_queue where pipeline_run_id=%s order by created_at,id",
                (ORIGINAL,),
            )
            texts = list(
                dict.fromkeys(
                    t for (body,) in q.fetchall() for t in texts_for_retrieval(body)
                )
            )
        c.close()
        vectors = {}
        for i in range(0, len(texts), 32):
            b = texts[i : i + 32]
            digest = hashlib.sha256(
                json.dumps([EMB, b], ensure_ascii=False, separators=(",", ":")).encode()
            ).hexdigest()
            d = json.loads(
                (
                    captures / "exact-query-embedding-checkpoints" / (digest + ".json")
                ).read_text()
            )
            require(
                d["model"] == EMB
                and d["input_hash"] == digest
                and len(d["vectors"]) == len(b)
                and all(valid_vector(v) for v in d["vectors"]),
                "invalid group checkpoint",
            )
            vectors.update((sha(t), v) for t, v in zip(b, d["vectors"]))
        require(len(vectors) == 70, "original query cache incomplete")
        for f in (captures / "expanded-exact-query-checkpoints-20270102").glob(
            "*.json"
        ):
            d = json.loads(f.read_text())
            require(
                d["model"] == EMB
                and d["input_sha256"] == f.stem
                and valid_vector(d["embedding"])
                and f.stem not in vectors,
                "invalid expanded checkpoint",
            )
            vectors[f.stem] = d["embedding"]
        pre = json.loads(
            (captures / "expanded-d3fend-query-preflight.json").read_text()
        )
        require(
            pre["model"] == EMB
            and set(vectors) == set(pre["reuse_hashes"]) | set(pre["fresh_hashes"])
            and len(vectors) == 226,
            "expanded query cache incomplete",
        )
        c = psycopg2.connect(target_dsn)
        c.set_session(readonly=True, autocommit=False)
        with c.cursor() as q:
            q.execute(
                "select locator_path,text from knowledge_queue where pipeline_run_id=%s and consumed_at is null",
                (run,),
            )
            rows = q.fetchall()
            q.execute(
                "select count(*) from decision_queue where pipeline_run_id=%s", (run,)
            )
            require(q.fetchone()[0] == 0, "target decisions already present")
            q.execute(
                "select current_database(),(select count(*) from cre),(select count(*) from embeddings where doc_type='CRE'),(select count(*) from embeddings where doc_type='Standard'),(select count(*) from oie_llm_cache)"
            )
            require(
                q.fetchone() == (dbname, 522, 522, 69, ncache),
                "target graph/cache differs",
            )
        c.close()
        require(
            len(rows) == nrows
            and {pathlib.Path(path).stem for path, _ in rows} == sections,
            "wrong split/queue",
        )
        allowed = {sha(t) for _, body in rows for t in texts_for_retrieval(body)}
        require(
            len(allowed) == nvec and allowed <= set(vectors),
            "unexpected query input set",
        )
        vectors = {k: v for k, v in vectors.items() if k in allowed}
        with open(os.devnull, "w") as null, contextlib.redirect_stdout(
            null
        ), contextlib.redirect_stderr(null):
            import litellm
        litellm.telemetry = False
        litellm.suppress_debug_info = True
        litellm.num_retries = 0
        actual_chat = litellm.completion
        seen = set()
        window = collections.deque()

        def embedding(model, **kw):
            require(
                model == EMB
                and not any(
                    k in kw
                    for k in (
                        "task_type",
                        "taskType",
                        "dimensions",
                        "output_dimensionality",
                        "api_base",
                        "base_url",
                    )
                ),
                "unexpected embedding model/config",
            )
            raw = kw.get("input")
            docs = raw if isinstance(raw, list) else [raw]
            require(
                bool(docs)
                and all(isinstance(t, str) and sha(t) in vectors for t in docs),
                "uncached input; no new embeddings",
            )
            seen.update(sha(t) for t in docs)
            ledger["cached_inputs"] += len(docs)
            ledger["cached_unique"] = len(seen)
            save()
            from litellm.types.utils import Usage

            return litellm.EmbeddingResponse(
                model=EMB,
                data=[
                    {"object": "embedding", "index": i, "embedding": vectors[sha(t)]}
                    for i, t in enumerate(docs)
                ],
                usage=Usage(prompt_tokens=0, total_tokens=0),
            )

        def chat(model, **kw):
            require(
                model == CHAT
                and day() == args.quota_day_pacific
                and ledger["chat_attempts"] < 450
                and ledger["new_chat_attempts"] < args.max_new_chat,
                "unexpected model/day/chat cap",
            )
            size = (
                len(json.dumps(kw.get("messages"), ensure_ascii=False).encode()) + 128
            )
            require(size <= 100000, "per-input bound")
            while True:
                now = time.monotonic()
                while window and now - window[0][0] >= 61:
                    window.popleft()
                if len(window) < 10 and sum(z[1] for z in window) + size <= 100000:
                    break
                time.sleep(max(0.2, 61 - (now - window[0][0])))
            require(day() == args.quota_day_pacific, "quota day changed")
            window.append((time.monotonic(), size))
            ledger["new_chat_attempts"] += 1
            ledger["chat_attempts"] += 1
            ledger["status"] = "provider attempt"
            save()
            kw["num_retries"] = 0
            try:
                with open(os.devnull, "w") as null, contextlib.redirect_stdout(
                    null
                ), contextlib.redirect_stderr(null):
                    response = actual_chat(model=model, **kw)
            except BaseException as exc:
                ledger["http_status"] = getattr(exc, "status_code", None)
                ledger["error_class"] = type(exc).__name__
                raise Stop("provider error, no retry") from None
            ledger["status"] = "provider success"
            save()
            return response

        litellm.embedding = embedding
        litellm.completion = chat
        litellm.aembedding = lambda *a, **k: require(
            False, "async embedding not permitted"
        )
        litellm.acompletion = lambda *a, **k: require(False, "async chat not permitted")
        from sqlalchemy import text
        from application.cmd.cre_main import db_connect
        from application.utils.librarian.config_loader import load_config
        from application.utils.librarian.factory import build_components
        from application.utils.librarian.envelope_sink import DbEnvelopeSink
        from application.utils.librarian.queue_runner import run_librarian_queue
        import application.utils.librarian.pipeline as pipeline

        def fail_closed_warning(*a, **kw):
            if a and "failed after the C.0" in str(a[0]):
                raise Stop("C per-row error")

        pipeline.logger.warning = fail_closed_warning
        database = db_connect(target_dsn)
        require(
            database.session.execute(text("select current_database()")).scalar()
            == dbname,
            "wrong database",
        )
        cfg = load_config()
        require(
            cfg.margin_gamma == 0.85
            and cfg.temperature == 1.0
            and not cfg.cre_summary
            and cfg.prior_cage == (prior == "1"),
            "flag mismatch",
        )
        components = build_components(database, config=cfg)
        summary = run_librarian_queue(
            database.session,
            run,
            components,
            cfg,
            at=datetime.datetime.now(datetime.timezone.utc),
            sink=DbEnvelopeSink(database.session, run),
            dry_run=False,
        )
        (out / "C-summary.json").write_text(summary.to_json() + "\n")
        require(
            summary.errored == 0
            and summary.persisted == nrows
            and summary.consumed == nrows
            and summary.safety_unevaluated == 0,
            "incomplete C result",
        )
        target = repo / "scripts/oie_owasp_eval/run_b2_pr_mappings.py"
        sys.argv = [
            str(target),
            "--only-fixtures",
            "d3fend",
            "--include-d3fend-no-match",
            "--score-only",
            "--run-id",
            run,
            "--out",
            str(out / "score.json"),
        ]
        try:
            runpy.run_path(str(target), run_name="__main__")
            status = 0
        except SystemExit as exc:
            status = int(exc.code or 0)
        ledger["status"] = "completed" if status == 0 else "score nonzero"
        save()
        return status
    except BaseException as exc:
        ledger["status"] = "stopped safely"
        ledger["error"] = str(exc) if isinstance(exc, Stop) else type(exc).__name__
        if created:
            save()
        print("Stopped safely: " + ledger["error"], file=sys.stderr)
        return 2
    finally:
        os.environ.pop("GEMINI_API_KEY", None)


if __name__ == "__main__":
    sys.exit(main())
