"""Grounded shortlist judge: LLM picks top-1..N CRE ids from a provided list only.

Module C lever C — not a freeform linker. The model may only return ids that
appear in the retrieval shortlist; invented ids are dropped. Failures (bad JSON,
network, empty allowlist) return ``[]`` so the pipeline keeps its existing rank.
Default N is 3 (score top_k); override via ``max_picks`` / env.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

LlmFn = Callable[[str, str], str]  # (system, user) -> raw text

DEFAULT_TOP_N = 15
DEFAULT_CACHE_DIR = "tmp/oie_shortlist_judge_cache"  # legacy; use optional_disk_dir


def _system_prompt(max_picks: int) -> str:
    n = max(1, int(max_picks))
    return (
        "You are a grounded CRE shortlist judge for OpenCRE. "
        "Given a standards section focus text and a fixed list of candidate CREs, "
        f"pick the 1–{n} best matching CRE ids. "
        "Return ONLY a JSON array of cre_id strings drawn from the provided list. "
        "Do not invent ids. Do not return names, objects, or commentary."
    )


_SYSTEM = _system_prompt(3)


def _strip_fences(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def parse_judge_json(
    raw: str, allowlist: Sequence[str], *, max_picks: int = 3
) -> List[str]:
    """Parse LLM output to 1–N cre_ids present in ``allowlist`` (order preserved)."""
    allowed = {str(a) for a in allowlist if a}
    if not allowed:
        return []
    cap = max(1, int(max_picks))
    try:
        data = json.loads(_strip_fences(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []

    if isinstance(data, dict):
        # Tolerate {"cre_ids": [...]} / {"ids": [...]} wrappers.
        for key in ("cre_ids", "ids", "chosen", "picks"):
            if key in data and isinstance(data[key], list):
                data = data[key]
                break
        else:
            return []

    if not isinstance(data, list):
        return []

    out: List[str] = []
    seen: set = set()
    for item in data:
        cid = str(item).strip() if item is not None else ""
        if not cid or cid in seen or cid not in allowed:
            continue
        seen.add(cid)
        out.append(cid)
        if len(out) >= cap:
            break
    return out


def build_judge_prompt(
    query_text: str,
    candidates: Sequence[Mapping[str, Any]],
    *,
    max_picks: int = 3,
) -> tuple:
    """Return ``(system, user)`` for the grounded judge call."""
    rows = []
    for c in candidates:
        cid = str(c.get("cre_id") or "").strip()
        if not cid:
            continue
        name = str(c.get("name") or c.get("cre_name") or "").strip()
        rows.append({"cre_id": cid, "name": name})
    n = max(1, int(max_picks))
    user = (
        "Section focus:\n"
        f"{(query_text or '').strip()}\n\n"
        f"Candidates (choose 1–{n} cre_id values from this list only):\n"
        f"{json.dumps(rows, ensure_ascii=False)}\n\n"
        'Respond with a JSON array, e.g. ["123-456", "789-012"].'
    )
    return _system_prompt(n), user


def cache_key(
    query_text: str, candidate_ids: Sequence[str], *, max_picks: int = 3
) -> str:
    blob = json.dumps(
        {
            "q": (query_text or "").strip(),
            "ids": list(candidate_ids),
            "max_picks": int(max_picks),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


class ShortlistJudgeCache:
    """Memory + Postgres (``oie_llm_cache``) + optional disk for judged id lists."""

    def __init__(
        self,
        disk_dir: Optional[Path] = None,
        database: Optional[object] = None,
    ) -> None:
        self.memory: Dict[str, List[str]] = {}
        self.disk_dir = disk_dir
        self.database = database

    def get(self, key: str) -> Optional[List[str]]:
        if key in self.memory:
            return list(self.memory[key])
        getter = (
            getattr(self.database, "get_oie_llm_cache", None) if self.database else None
        )
        if callable(getter):
            try:
                from application.utils.librarian.llm_response_cache import (
                    KIND_SHORTLIST_JUDGE,
                )

                data = getter(KIND_SHORTLIST_JUDGE, key)
            except Exception:  # noqa: BLE001
                logger.debug("shortlist judge DB cache read failed", exc_info=True)
                data = None
            if isinstance(data, list):
                ids = [str(x) for x in data]
                self.memory[key] = ids
                return list(ids)
        if self.disk_dir is not None:
            path = self.disk_dir / f"{key}.json"
            if path.is_file():
                try:
                    data = json.loads(path.read_text())
                except (OSError, ValueError, json.JSONDecodeError):
                    return None
                if isinstance(data, list):
                    ids = [str(x) for x in data]
                    self.memory[key] = ids
                    return list(ids)
        return None

    def put(self, key: str, ids: Sequence[str]) -> None:
        stored = list(ids)
        self.memory[key] = stored
        putter = (
            getattr(self.database, "put_oie_llm_cache", None) if self.database else None
        )
        if callable(putter):
            try:
                from application.utils.librarian.llm_response_cache import (
                    KIND_SHORTLIST_JUDGE,
                )

                putter(KIND_SHORTLIST_JUDGE, key, stored)
            except Exception:  # noqa: BLE001
                logger.debug("shortlist judge DB cache write failed", exc_info=True)
        if self.disk_dir is not None:
            try:
                self.disk_dir.mkdir(parents=True, exist_ok=True)
                (self.disk_dir / f"{key}.json").write_text(json.dumps(stored, indent=2))
            except OSError:
                logger.debug("shortlist judge cache write failed", exc_info=True)


def default_litellm_fn(model: Optional[str] = None) -> LlmFn:
    """LiteLLM completion → text (same stack as edition_remap / Module B)."""
    from application.prompt_client.litellm_router import system_user_fn

    model_name = model or os.environ.get(
        "CRE_LIBRARIAN_SHORTLIST_JUDGE_MODEL",
        os.environ.get("CRE_NOISE_FILTER_LLM_MODEL", "gemini/gemini-2.5-flash-lite"),
    )
    return system_user_fn(model_name, temperature=0.0)


def default_cache_dir() -> Optional[Path]:
    """Opt-in disk dir only (empty/unset env → no disk; use Postgres)."""
    from application.utils.librarian.llm_response_cache import (
        KIND_SHORTLIST_JUDGE,
        optional_disk_dir,
    )

    return optional_disk_dir(KIND_SHORTLIST_JUDGE)


def candidates_from_audit(
    audit: Any, *, top_n: int = DEFAULT_TOP_N
) -> List[Dict[str, str]]:
    """Build ``[{cre_id, name}, ...]`` from ``audit.candidates`` (top ``top_n``)."""
    out: List[Dict[str, str]] = []
    cands = getattr(audit, "candidates", None) or []
    for c in cands[:top_n]:
        cid = getattr(c, "cre_id", None) or (
            c.get("cre_id") if isinstance(c, Mapping) else None
        )
        if not cid:
            continue
        name = (
            getattr(c, "cre_name", None)
            if not isinstance(c, Mapping)
            else c.get("cre_name") or c.get("name")
        )
        out.append({"cre_id": str(cid), "name": str(name or "")})
    return out


def judge_max_picks() -> int:
    """``CRE_LIBRARIAN_SHORTLIST_JUDGE_MAX_PICKS`` (default 3; capped to [1, 5])."""
    raw = os.environ.get("CRE_LIBRARIAN_SHORTLIST_JUDGE_MAX_PICKS", "3")
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return 3
    return max(1, min(5, n))


def judge_shortlist(
    query_text: str,
    candidates: Sequence[Mapping[str, Any]],
    llm_fn: Optional[LlmFn] = None,
    *,
    cache: Optional[ShortlistJudgeCache] = None,
    top_n: int = DEFAULT_TOP_N,
    max_picks: Optional[int] = None,
) -> List[str]:
    """Ask the LLM for 1–N cre_ids from ``candidates``; validate against allowlist.

    Returns ``[]`` on missing input, LLM errors, or invalid JSON (fail-open).
    """
    cap = judge_max_picks() if max_picks is None else max(1, min(5, int(max_picks)))
    rows = [
        {
            "cre_id": str(c.get("cre_id") or "").strip(),
            "name": str(c.get("name") or c.get("cre_name") or ""),
        }
        for c in candidates[:top_n]
        if str(c.get("cre_id") or "").strip()
    ]
    if not rows or not (query_text or "").strip():
        return []

    allowlist = [r["cre_id"] for r in rows]
    key = cache_key(query_text, allowlist, max_picks=cap)
    if cache is not None:
        hit = cache.get(key)
        if hit is not None:
            # Re-validate against current allowlist (cache may be stale).
            return [cid for cid in hit if cid in set(allowlist)][:cap]

    fn = llm_fn
    if fn is None:
        try:
            fn = default_litellm_fn()
        except Exception:  # noqa: BLE001
            logger.warning("shortlist judge: cannot build default LLM", exc_info=True)
            return []

    system, user = build_judge_prompt(query_text, rows, max_picks=cap)
    try:
        raw = fn(system, user)
        chosen = parse_judge_json(raw, allowlist, max_picks=cap)
    except Exception:  # noqa: BLE001
        logger.warning(
            "shortlist judge LLM failed; keeping existing rank", exc_info=True
        )
        return []

    if cache is not None and chosen:
        cache.put(key, chosen)
    return chosen


def judge_enabled() -> bool:
    """Env kill-switch; default on so live factory runs use the judge."""
    return os.environ.get("CRE_LIBRARIAN_SHORTLIST_JUDGE", "1").strip().lower() not in (
        "0",
        "false",
        "off",
        "no",
    )


# --- batched judge -------------------------------------------------------------------
# judge_shortlist() makes one LLM call per section. Batching the sections follows the
# same shape as noise_filter.llm_classifier.classify_batch and divides the call count
# by the batch size.

DEFAULT_JUDGE_BATCH_SIZE = 8


def judge_batch_size() -> int:
    """``CRE_LIBRARIAN_SHORTLIST_JUDGE_BATCH_SIZE`` (default 8). ``1`` disables batching."""
    raw = (os.environ.get("CRE_LIBRARIAN_SHORTLIST_JUDGE_BATCH_SIZE") or "").strip()
    if not raw:
        return DEFAULT_JUDGE_BATCH_SIZE
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_JUDGE_BATCH_SIZE
    return max(1, n)


def build_judge_batch_prompt(
    items: Sequence[tuple],
    *,
    max_picks: int = 3,
) -> tuple:
    """Return ``(system, user)`` asking for one verdict per section.

    ``items`` is a sequence of ``(index, query_text, candidates)``. Give the
    indices as ``"0".."n-1"`` for this batch: the response is a JSON object keyed
    by those indices, so a short or reordered answer can be matched back per
    section instead of shifting every verdict by one.
    """
    n = max(1, int(max_picks))
    payload = []
    for idx, query_text, candidates in items:
        rows = []
        for c in candidates:
            cid = str(c.get("cre_id") or "").strip()
            if not cid:
                continue
            rows.append(
                {
                    "cre_id": cid,
                    "name": str(c.get("name") or c.get("cre_name") or "").strip(),
                }
            )
        payload.append(
            {
                "section": str(idx),
                "focus": (query_text or "").strip(),
                "candidates": rows,
            }
        )

    system = (
        "You are a grounded CRE shortlist judge for OpenCRE. "
        "You are given several standards sections, each with its own fixed candidate list. "
        f"For EACH section pick the 1–{n} best matching cre_id values, drawn only from that "
        "section's candidate list. Return ONLY a JSON object mapping the section key to an "
        'array of cre_id strings, e.g. {"0": ["123-456"], "1": ["789-012", "345-678"]}. '
        "Do not invent ids. Do not return names, objects, or commentary. "
        "Return a key for every section given."
    )
    user = (
        "Sections:\n"
        f"{json.dumps(payload, ensure_ascii=False)}\n\n"
        "Respond with the JSON object described in the system prompt."
    )
    return system, user


def parse_judge_batch_json(
    raw: str,
    per_section_allowlists: Mapping[str, Sequence[str]],
    *,
    max_picks: int = 3,
) -> Dict[str, List[str]]:
    """Parse a batched verdict into ``{section_key: [cre_id, ...]}``.

    Missing or malformed sections are simply absent from the result; the caller keeps
    the existing rank for those, exactly like a failed single call.
    """
    cap = max(1, int(max_picks))
    out: Dict[str, List[str]] = {}
    try:
        data = json.loads(_strip_fences(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return out
    if not isinstance(data, dict):
        # Tolerate a bare list only when there is exactly one section.
        if isinstance(data, list) and len(per_section_allowlists) == 1:
            only = next(iter(per_section_allowlists))
            allowed = {str(a) for a in per_section_allowlists[only] if a}
            picks = [str(x).strip() for x in data if x is not None]
            out[only] = [p for p in picks if p in allowed][:cap]
        return out

    for key, picks in data.items():
        skey = str(key).strip()
        allowlist = per_section_allowlists.get(skey)
        if allowlist is None:
            continue
        allowed = {str(a) for a in allowlist if a}
        if not allowed:
            continue
        if isinstance(picks, dict):
            for k in ("cre_ids", "ids", "chosen", "picks"):
                if isinstance(picks.get(k), list):
                    picks = picks[k]
                    break
            else:
                continue
        if not isinstance(picks, list):
            continue
        seen: set = set()
        chosen: List[str] = []
        for item in picks:
            cid = str(item).strip() if item is not None else ""
            if not cid or cid in seen or cid not in allowed:
                continue
            seen.add(cid)
            chosen.append(cid)
            if len(chosen) >= cap:
                break
        if chosen:
            out[skey] = chosen
    return out


def judge_shortlist_batch(
    requests: Sequence[tuple],
    llm_fn: Optional[LlmFn] = None,
    *,
    cache: Optional["ShortlistJudgeCache"] = None,
    top_n: int = DEFAULT_TOP_N,
    max_picks: Optional[int] = None,
    batch_size: Optional[int] = None,
) -> List[List[str]]:
    """Judge many sections with one LLM call per ``batch_size`` sections.

    ``requests`` is a sequence of ``(query_text, candidates)``. Returns one verdict list
    per request, **in input order**, so callers can zip it against their own loop. A
    request with no candidates, an empty focus, or a section the model skipped gets
    ``[]`` — the same fail-open contract as :func:`judge_shortlist`.
    """
    cap = judge_max_picks() if max_picks is None else max(1, min(5, int(max_picks)))
    n_batch = judge_batch_size() if batch_size is None else max(1, int(batch_size))

    results: List[List[str]] = [[] for _ in requests]
    pending: List[tuple] = []  # (position, key, query, rows)

    # 1. Serve cache hits, collect misses.
    for pos, (query_text, candidates) in enumerate(requests):
        rows = [
            {
                "cre_id": str(c.get("cre_id") or "").strip(),
                "name": str(c.get("name") or c.get("cre_name") or ""),
            }
            for c in list(candidates)[:top_n]
            if str(c.get("cre_id") or "").strip()
        ]
        if not rows or not (query_text or "").strip():
            continue
        allowlist = [r["cre_id"] for r in rows]
        key = cache_key(query_text, allowlist, max_picks=cap)
        if cache is not None:
            hit = cache.get(key)
            if hit is not None:
                allowed = set(allowlist)
                results[pos] = [cid for cid in hit if cid in allowed][:cap]
                continue
        pending.append((pos, key, query_text, rows))

    if not pending:
        return results

    fn = llm_fn
    if fn is None:
        try:
            fn = default_litellm_fn()
        except Exception:  # noqa: BLE001
            logger.warning(
                "shortlist judge batch: cannot build default LLM", exc_info=True
            )
            return results

    # 2. Group misses into batches, keyed by position for a stable mapping.
    for start in range(0, len(pending), n_batch):
        chunk = pending[start : start + n_batch]
        if len(chunk) == 1:
            # A lone section costs the same either way — reuse the single-call path so
            # its prompt and parsing stay byte-identical to judge_shortlist().
            pos, key, query_text, rows = chunk[0]
            system, user = build_judge_prompt(query_text, rows, max_picks=cap)
            try:
                chosen = parse_judge_json(
                    fn(system, user), [r["cre_id"] for r in rows], max_picks=cap
                )
            except Exception:  # noqa: BLE001
                logger.warning(
                    "shortlist judge LLM failed; keeping existing rank", exc_info=True
                )
                continue
            results[pos] = chosen
            if cache is not None and chosen:
                cache.put(key, chosen)
            continue

        # Number the sections 0..len(chunk)-1 within each batch: the model answers
        # from 0 like the system-prompt example, so absolute input positions would
        # leave later batches unmapped (and on a cache hit the first batch too).
        items = [
            (str(i), query_text, rows)
            for i, (_pos, _key, query_text, rows) in enumerate(chunk)
        ]
        allowlists = {
            str(i): [r["cre_id"] for r in rows]
            for i, (_pos, _key, _q, rows) in enumerate(chunk)
        }
        system, user = build_judge_batch_prompt(items, max_picks=cap)
        try:
            parsed = parse_judge_batch_json(fn(system, user), allowlists, max_picks=cap)
        except Exception:  # noqa: BLE001
            logger.warning(
                "shortlist judge batch failed for %s sections; keeping existing rank",
                len(chunk),
                exc_info=True,
            )
            continue

        for i, (pos, key, _query_text, _rows) in enumerate(chunk):
            chosen = parsed.get(str(i)) or []
            results[pos] = chosen
            if cache is not None and chosen:
                cache.put(key, chosen)

    return results


__all__ = [
    "DEFAULT_CACHE_DIR",
    "DEFAULT_JUDGE_BATCH_SIZE",
    "DEFAULT_TOP_N",
    "LlmFn",
    "ShortlistJudgeCache",
    "build_judge_batch_prompt",
    "build_judge_prompt",
    "cache_key",
    "candidates_from_audit",
    "default_cache_dir",
    "default_litellm_fn",
    "judge_batch_size",
    "judge_enabled",
    "judge_max_picks",
    "judge_shortlist",
    "judge_shortlist_batch",
    "parse_judge_batch_json",
    "parse_judge_json",
]
