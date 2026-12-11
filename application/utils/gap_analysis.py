from cre_logging import get_logger

logger = get_logger(__name__)

import os
import requests
import time
from typing import Any, Dict, List, Optional, Tuple
from application.utils import redis
from flask import json as flask_json
import json
from application.defs import cre_defs as defs


PENALTIES = {
    "RELATED": 2,
    "CONTAINS_UP": 2,
    "CONTAINS_DOWN": 1,
    "LINKED_TO": 0,
    "AUTOMATICALLY_LINKED_TO": 0,
    "SAME": 0,
}

GAP_ANALYSIS_TIMEOUT = "129600s"  # 36 hours
PRELOAD_MAX_FAILURES = 10
PRELOAD_POLL_SECONDS = 30
PRELOAD_REQUEST_TIMEOUT_SECONDS = 60
OPENCRE_STANDARD_NAME = "OpenCRE"
OPENCRE_OVERLAP_LINK_TYPES = (
    defs.LinkTypes.LinkedTo,
    defs.LinkTypes.AutomaticallyLinkedTo,
)


def make_resources_key(array: List[str]):
    return " >> ".join(array)


def make_subresources_key(standards: List[str], key: str) -> str:
    return str(make_resources_key(standards)) + "->" + key


def gap_analysis_cache_key_is_primary(cache_key: str) -> bool:
    """Primary directed-standard rows use ``A >> B``; drill-down rows append ``->...``."""
    marker = " >> "
    idx = cache_key.find(marker)
    if idx < 0:
        return False
    # Subresource keys are ``A >> B->nodeKey``; only inspect text after the pair.
    suffix = cache_key[idx + len(marker) :]
    return "->" not in suffix


def primary_gap_analysis_payload_is_material(ga_object: Optional[str]) -> bool:
    """
    True when a stored GA payload has a non-empty object at ``result`` (main cache rows).

    Empty ``{"result": {}}`` placeholders must not count as a cached gap analysis.
    """
    if not ga_object or not isinstance(ga_object, str):
        return False
    try:
        parsed = json.loads(ga_object)
    except json.JSONDecodeError:
        return False
    res = parsed.get("result")
    if res is None:
        return False
    if isinstance(res, dict):
        return len(res) > 0
    if isinstance(res, list):
        return len(res) > 0
    return bool(res)


def should_persist_primary_gap_analysis_cache(
    ga_object: str,
    existing_ga_object: Optional[str] = None,
) -> bool:
    """
    True when a primary GA SQL cache write should be applied.

    Non-material empty ``{"result": {}}`` payloads must not be inserted and must
    not overwrite an existing material row.
    """
    if primary_gap_analysis_payload_is_material(ga_object):
        return True
    if existing_ga_object is None:
        return False
    if primary_gap_analysis_payload_is_material(existing_ga_object):
        return False
    return False


def get_path_score(path):
    score = 0
    previous_id = path["start"].id
    for step in path["path"]:
        penalty_type = step["relationship"]

        if step["relationship"] == "CONTAINS":
            penalty_type = f"CONTAINS_{get_relation_direction(step, previous_id)}"
        penalty = PENALTIES[penalty_type]
        score += penalty
        step["score"] = penalty
        previous_id = get_next_id(step, previous_id)
    return score


def get_relation_direction(step, previous_id):
    if step["start"].id == previous_id:
        return "UP"
    return "DOWN"


def get_next_id(step, previous_id):
    if step["start"].id == previous_id:
        return step["end"].id
    return step["start"].id


def _link_type_to_path_relationship(ltype: defs.LinkTypes) -> str:
    """Map a link type to the path relationship label stored in GA cache rows."""
    if ltype == defs.LinkTypes.AutomaticallyLinkedTo:
        return "AUTOMATICALLY_LINKED_TO"
    return "LINKED_TO"


def _opencre_overlap_link_sort_key(link: defs.Link) -> int:
    """Prefer manual CRE links over automatic links when ordering overlap paths."""
    if link.ltype == defs.LinkTypes.LinkedTo:
        return 0
    if link.ltype == defs.LinkTypes.AutomaticallyLinkedTo:
        return 1
    return 2


def _build_direct_link_path(
    start_document: defs.Document,
    end_document: defs.Document,
    *,
    ltype: defs.LinkTypes = defs.LinkTypes.LinkedTo,
) -> Dict[str, Any]:
    """Build a single-hop GA path between two documents with the given link type."""
    segment_start = start_document.shallow_copy()
    if segment_start.doctype != defs.Credoctypes.CRE.value:
        segment_start.id = ""
    return {
        "end": end_document.shallow_copy(),
        "path": [
            {
                "start": segment_start,
                "end": end_document.shallow_copy(),
                "relationship": _link_type_to_path_relationship(ltype),
                "score": 0,
            }
        ],
        "score": 0,
    }


def _add_direct_link_result(
    grouped_paths: Dict[str, Dict[str, Any]],
    start_document: defs.Document,
    end_document: defs.Document,
    *,
    ltype: defs.LinkTypes = defs.LinkTypes.LinkedTo,
) -> None:
    """Insert one direct link path into grouped GA results, skipping duplicates."""
    shared_paths = grouped_paths.setdefault(
        start_document.id,
        {
            "start": start_document.shallow_copy(),
            "paths": {},
            "extra": 0,
        },
    )["paths"]
    path_key = end_document.id
    if path_key in shared_paths:
        return
    shared_paths[path_key] = _build_direct_link_path(
        start_document, end_document, ltype=ltype
    )


def build_direct_cre_overlap_map_analysis(
    standards: List[str],
    standards_hash: str,
    collection: Any,
) -> Optional[Dict[str, Any]]:
    """Compute one-step OpenCRE links (manual and automatic) for a standard pair."""
    if len(standards) < 2:
        return None

    base_standard = standards[0]
    compare_standard = standards[1]
    base_is_opencre = base_standard == OPENCRE_STANDARD_NAME
    compare_is_opencre = compare_standard == OPENCRE_STANDARD_NAME
    if not base_is_opencre and not compare_is_opencre:
        return None

    standard_name = compare_standard if base_is_opencre else base_standard
    standard_nodes = collection.get_nodes(name=standard_name)
    if not standard_nodes:
        return None

    grouped_paths: Dict[str, Dict[str, Any]] = {}
    for standard_node in standard_nodes:
        cre_links = [
            link
            for link in (standard_node.links or [])
            if link.ltype in OPENCRE_OVERLAP_LINK_TYPES
            and link.document.doctype == defs.Credoctypes.CRE.value
        ]
        for link in sorted(cre_links, key=_opencre_overlap_link_sort_key):
            linked_document = link.document
            if base_is_opencre:
                _add_direct_link_result(
                    grouped_paths,
                    linked_document,
                    standard_node,
                    ltype=link.ltype,
                )
            else:
                _add_direct_link_result(
                    grouped_paths,
                    standard_node,
                    linked_document,
                    ltype=link.ltype,
                )

    if not grouped_paths:
        return None

    result = {"result": grouped_paths}
    collection.add_gap_analysis_result(
        cache_key=standards_hash, ga_object=flask_json.dumps(result)
    )
    return result


def opencre_direct_pairs(standard_names: List[str]) -> List[List[str]]:
    """Directed OpenCRE pairs for every real standard name."""
    pairs: List[List[str]] = []
    for name in sorted({str(s).strip() for s in standard_names if str(s).strip()}):
        if name == OPENCRE_STANDARD_NAME:
            continue
        pairs.append([OPENCRE_STANDARD_NAME, name])
        pairs.append([name, OPENCRE_STANDARD_NAME])
    return pairs


def missing_opencre_direct_pairs(collection: Any) -> List[List[str]]:
    """Return OpenCRE-directed standard pairs that are not yet cached."""
    missing: List[List[str]] = []
    for pair in opencre_direct_pairs(collection.standards()):
        cache_key = make_resources_key(pair)
        if not collection.gap_analysis_exists(cache_key):
            missing.append(pair)
    return missing


def backfill_opencre_direct_pairs(collection: Any, *, refresh: bool = False) -> int:
    """Populate SQL cache rows for OpenCRE map analysis pairs (manual + automatic links)."""
    pairs = opencre_direct_pairs(collection.standards())
    if refresh:
        todo = pairs
        logger.info("OpenCRE direct GA backfill: refreshing all pairs=%s", len(todo))
    else:
        todo = missing_opencre_direct_pairs(collection)
        if not todo:
            logger.info("OpenCRE direct GA backfill: no missing pairs")
            return 0
        logger.info("OpenCRE direct GA backfill: missing_pairs=%s", len(todo))

    written = 0
    for pair in todo:
        cache_key = make_resources_key(pair)
        if build_direct_cre_overlap_map_analysis(pair, cache_key, collection):
            written += 1
    logger.info(
        "OpenCRE direct GA backfill: wrote=%s remaining=%s",
        written,
        len(missing_opencre_direct_pairs(collection)),
    )
    return written


def perform(standards: List[str], database):
    return run_gap_pair(standards[0], standards[1], database)


def _backend_name_from_database(database: Any) -> str:
    try:
        bind = getattr(getattr(database, "session", None), "bind", None)
        if bind is None:
            return "unknown"
        url = getattr(bind, "url", None)
        if url is None:
            return "unknown"
        if hasattr(url, "get_backend_name"):
            return str(url.get_backend_name())
        return str(url).split("://", 1)[0].lower()
    except Exception:
        return "unknown"


def run_gap_pair(
    importing_name: str,
    peer_name: str,
    database: Any,
    *,
    require_postgres: bool = False,
    sleep_seconds: int = 10,
    max_compute_retries: int = 2,
):
    """Compute/fetch one directed GA pair with cache + Redis lock coordination."""
    from application.database import db

    backend_name = _backend_name_from_database(database)
    if require_postgres and backend_name not in ("postgresql", "postgres"):
        raise RuntimeError(
            f"Pair GA scheduling requires Postgres backend, got {backend_name or 'unknown'}"
        )

    standards = [importing_name, peer_name]
    standards_hash = make_resources_key(standards)

    # Fast path: cached in SQL, no Redis/lock needed.
    if database.gap_analysis_exists(standards_hash):
        res = database.get_gap_analysis_result(standards_hash)
        if res is None:
            return {"result": {}}
        return json.loads(res) if isinstance(res, str) else res

    conn = redis.connect()
    lock_key = f"lock:ga:{standards_hash}"
    attempts = 0

    def _is_transient_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        transient_markers = (
            "deadlock detected",
            "could not serialize access",
            "connection reset",
            "temporarily unavailable",
            "service unavailable",
            "timeout",
        )
        if any(m in msg for m in transient_markers):
            return True
        mod = exc.__class__.__module__.lower()
        return "neo4j" in mod or "redis" in mod

    while True:
        # Another process may have populated cache while we were waiting for lock.
        if database.gap_analysis_exists(standards_hash):
            res = database.get_gap_analysis_result(standards_hash)
            if res is None:
                return {"result": {}}
            return json.loads(res) if isinstance(res, str) else res

        acquired = conn.setnx(lock_key, "1")
        if acquired:
            conn.expire(lock_key, 129600)
            try:
                logger.info(f"Calculating gap analysis for {standards_hash}")
                db.gap_analysis(
                    neo_db=database.neo_db,
                    node_names=standards,
                    cache_key=standards_hash,
                )
                res = database.get_gap_analysis_result(standards_hash)
                if res is None:
                    return {"result": {}}
                return json.loads(res) if isinstance(res, str) else res
            except Exception as exc:
                attempts += 1
                if _is_transient_error(exc) and attempts <= max_compute_retries:
                    wait_s = int(os.environ.get("CRE_GA_RETRY_BACKOFF_SECONDS", "2"))
                    logger.warning(
                        "Transient GA error for %s (attempt %s/%s): %s",
                        standards_hash,
                        attempts,
                        max_compute_retries,
                        exc,
                    )
                    time.sleep(wait_s)
                    continue
                raise
            finally:
                conn.delete(lock_key)
        else:
            logger.info(
                f"Gap analysis for {standards_hash} is being calculated by another worker. Waiting..."
            )
            time.sleep(sleep_seconds)


def schedule(standards: List[str], database):
    res = perform(standards, database)
    # the api endpoint returns json.dumps({"result": ...}) or similar. Let's make it compatible.
    return {"result": res.get("result") if isinstance(res, dict) else res}


def preload(target_url: str) -> List[str]:
    """
    Poll map_analysis until every standard pair is cached or given up on.

    A pair still running under the same job id is left alone, since GA jobs may
    run for GAP_ANALYSIS_TIMEOUT. A pair counts a failure on a non-200 response,
    on a 200 with neither result nor job id, and when its job id changes, because
    map_analysis enqueues a new job when the last one ended without a result (or
    its in-flight key expired). Seeing the same job again clears the count. After
    PRELOAD_MAX_FAILURES failures in a row a pair is dropped, so one bad pair
    cannot block the run forever. A request error, a timeout, or a body that is
    not a JSON object also counts as a failure for that pair only.

    Returns the dropped pairs as ``A->B`` strings.
    """
    standards_request = requests.get(
        f"{target_url}/rest/v1/standards", timeout=PRELOAD_REQUEST_TIMEOUT_SECONDS
    )
    standards = standards_request.json()

    def poll_pair(sa: str, sb: str) -> Tuple[bool, Optional[str]]:
        """Returns (cached, job_id)."""
        try:
            res = requests.get(
                f"{target_url}/rest/v1/map_analysis?standard={sa}&standard={sb}",
                timeout=PRELOAD_REQUEST_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            logger.warning("%s->%s request failed: %s", sa, sb, exc)
            return False, None
        if res.status_code != 200:
            logger.warning("%s->%s returned %s", sa, sb, res.status_code)
            return False, None

        try:
            tojson = res.json()
        except ValueError:
            logger.warning("%s->%s returned 200 with a body that is not JSON", sa, sb)
            return False, None
        if not isinstance(tojson, dict):
            logger.warning("%s->%s returned 200 with a non-object JSON body", sa, sb)
            return False, None
        if tojson.get("result"):
            return True, None
        if tojson.get("job_id"):
            logger.info("%s->%s waiting", sa, sb)
            return False, tojson["job_id"]
        logger.warning(
            "%s->%s returned 200 but has no 'result' or 'job_id' key", sa, sb
        )
        return False, None

    waiting = [(sa, sb) for sa in standards for sb in standards if sa != sb]
    failures: Dict[Tuple[str, str], int] = {pair: 0 for pair in waiting}
    last_job_ids: Dict[Tuple[str, str], str] = {}
    dropped: List[str] = []

    while waiting:
        for pair in list(waiting):
            cached, job_id = poll_pair(*pair)
            if cached:
                waiting.remove(pair)
                continue

            previous_job_id = last_job_ids.get(pair)
            if job_id:
                last_job_ids[pair] = job_id
                if previous_job_id is None or previous_job_id == job_id:
                    # A job that is still alive clears earlier blips, so ten
                    # scattered 503s cannot drop a healthy long-running job.
                    failures[pair] = 0
                    continue

            failures[pair] += 1
            if failures[pair] >= PRELOAD_MAX_FAILURES:
                logger.warning(
                    "%s->%s failed %s times, dropping it",
                    pair[0],
                    pair[1],
                    failures[pair],
                )
                waiting.remove(pair)
                dropped.append(f"{pair[0]}->{pair[1]}")

        if waiting:
            logger.info("calculating %s gap analyses", len(waiting))
            time.sleep(PRELOAD_POLL_SECONDS)

    if dropped:
        logger.error(
            "map analysis preload gave up on %s pairs: %s",
            len(dropped),
            ", ".join(dropped),
        )
    else:
        logger.info("map analysis preloaded successfully")
    return dropped
