"""Unit tests for the batched grounded shortlist judge (stub LLM — no network).

judge_shortlist() makes one LLM call per section; the batched path sends several
sections per call, so the call count drops by the batch size.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.utils.librarian.shortlist_judge import (
    DEFAULT_JUDGE_BATCH_SIZE,
    ShortlistJudgeCache,
    build_judge_batch_prompt,
    cache_key,
    judge_batch_size,
    judge_shortlist_batch,
    parse_judge_batch_json,
)


def _cands(prefix: str, n: int = 3) -> list[dict]:
    return [{"cre_id": f"{prefix}-{i}", "name": f"{prefix} {i}"} for i in range(n)]


class JudgeBatchSizeTest(unittest.TestCase):
    def test_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CRE_LIBRARIAN_SHORTLIST_JUDGE_BATCH_SIZE", None)
            self.assertEqual(judge_batch_size(), DEFAULT_JUDGE_BATCH_SIZE)

    def test_env_override_and_clamp(self) -> None:
        with mock.patch.dict(
            os.environ, {"CRE_LIBRARIAN_SHORTLIST_JUDGE_BATCH_SIZE": "32"}
        ):
            self.assertEqual(judge_batch_size(), 32)
        with mock.patch.dict(
            os.environ, {"CRE_LIBRARIAN_SHORTLIST_JUDGE_BATCH_SIZE": "0"}
        ):
            self.assertEqual(judge_batch_size(), 1)  # never zero
        with mock.patch.dict(
            os.environ, {"CRE_LIBRARIAN_SHORTLIST_JUDGE_BATCH_SIZE": "junk"}
        ):
            self.assertEqual(judge_batch_size(), DEFAULT_JUDGE_BATCH_SIZE)


class ParseJudgeBatchJsonTest(unittest.TestCase):
    def test_maps_each_section_to_its_own_allowlist(self) -> None:
        raw = json.dumps({"0": ["a-1"], "1": ["b-2", "b-3"]})
        out = parse_judge_batch_json(
            raw, {"0": ["a-1", "a-2"], "1": ["b-1", "b-2", "b-3"]}
        )
        self.assertEqual(out, {"0": ["a-1"], "1": ["b-2", "b-3"]})

    def test_drops_ids_from_another_sections_list(self) -> None:
        # 'b-1' is section 1's candidate, not section 0's — must not leak across.
        raw = json.dumps({"0": ["b-1", "a-1"]})
        out = parse_judge_batch_json(raw, {"0": ["a-1", "a-2"], "1": ["b-1"]})
        self.assertEqual(out, {"0": ["a-1"]})

    def test_respects_max_picks(self) -> None:
        raw = json.dumps({"0": ["a-1", "a-2", "a-3", "a-4"]})
        out = parse_judge_batch_json(
            raw, {"0": ["a-1", "a-2", "a-3", "a-4"]}, max_picks=2
        )
        self.assertEqual(out, {"0": ["a-1", "a-2"]})

    def test_missing_section_is_absent_not_empty_list(self) -> None:
        raw = json.dumps({"0": ["a-1"]})
        out = parse_judge_batch_json(raw, {"0": ["a-1"], "1": ["b-1"]})
        self.assertNotIn("1", out)

    def test_bad_json_and_non_dict(self) -> None:
        self.assertEqual(parse_judge_batch_json("not json", {"0": ["a-1"]}), {})
        self.assertEqual(
            parse_judge_batch_json("[1,2,3]", {"0": ["a-1"], "1": ["b-1"]}), {}
        )

    def test_single_section_bare_list_is_tolerated(self) -> None:
        out = parse_judge_batch_json('["a-1", "zzz"]', {"0": ["a-1"]})
        self.assertEqual(out, {"0": ["a-1"]})

    def test_wrapper_and_fences(self) -> None:
        raw = '```json\n{"0": {"cre_ids": ["a-1", "a-1"]}}\n```'
        out = parse_judge_batch_json(raw, {"0": ["a-1"]})
        self.assertEqual(out, {"0": ["a-1"]})


class BuildJudgeBatchPromptTest(unittest.TestCase):
    def test_each_section_carries_its_own_candidates(self) -> None:
        system, user = build_judge_batch_prompt(
            [("0", "focus zero", _cands("a")), ("1", "focus one", _cands("b"))],
            max_picks=2,
        )
        self.assertIn("1–2", system)
        self.assertIn("focus zero", user)
        self.assertIn("focus one", user)
        self.assertIn("a-0", user)
        self.assertIn("b-0", user)
        # Section keys must be present for the model to answer per section.
        self.assertIn('"section": "0"', user)
        self.assertIn('"section": "1"', user)


class JudgeShortlistBatchTest(unittest.TestCase):
    def test_one_call_per_batch_not_per_section(self) -> None:
        calls: list[str] = []

        def llm(system: str, user: str) -> str:
            calls.append(user)
            payload = json.loads(
                user.split("Sections:\n", 1)[1].split("\n\nRespond", 1)[0]
            )
            return json.dumps(
                {item["section"]: [item["candidates"][0]["cre_id"]] for item in payload}
            )

        requests = [(f"focus {i}", _cands(f"s{i}")) for i in range(10)]
        out = judge_shortlist_batch(requests, llm_fn=llm, batch_size=5, max_picks=1)

        self.assertEqual(len(calls), 2, "10 sections at batch_size=5 is two calls")
        self.assertEqual(out, [[f"s{i}-0"] for i in range(10)])

    def test_results_keep_input_order_even_when_model_reorders(self) -> None:
        def llm(system: str, user: str) -> str:
            # Answer in reverse key order on purpose.
            payload = json.loads(
                user.split("Sections:\n", 1)[1].split("\n\nRespond", 1)[0]
            )
            return json.dumps(
                {
                    item["section"]: [item["candidates"][0]["cre_id"]]
                    for item in reversed(payload)
                }
            )

        requests = [(f"focus {i}", _cands(f"s{i}")) for i in range(4)]
        out = judge_shortlist_batch(requests, llm_fn=llm, batch_size=4, max_picks=1)
        self.assertEqual(out, [[f"s{i}-0"] for i in range(4)])

    def test_skipped_section_fails_open(self) -> None:
        def llm(system: str, user: str) -> str:
            payload = json.loads(
                user.split("Sections:\n", 1)[1].split("\n\nRespond", 1)[0]
            )
            # Answer only the first section of the batch.
            first = payload[0]
            return json.dumps({first["section"]: [first["candidates"][0]["cre_id"]]})

        requests = [(f"focus {i}", _cands(f"s{i}")) for i in range(3)]
        out = judge_shortlist_batch(requests, llm_fn=llm, batch_size=3, max_picks=1)
        self.assertEqual(out[0], ["s0-0"])
        self.assertEqual(out[1], [])
        self.assertEqual(out[2], [])

    def test_llm_error_fails_open_for_whole_batch(self) -> None:
        def llm(system: str, user: str) -> str:
            raise RuntimeError("network down")

        requests = [(f"focus {i}", _cands(f"s{i}")) for i in range(4)]
        out = judge_shortlist_batch(requests, llm_fn=llm, batch_size=4)
        self.assertEqual(out, [[], [], [], []])

    def test_cache_hits_skip_the_llm(self) -> None:
        calls = {"n": 0}

        def llm(system: str, user: str) -> str:
            calls["n"] += 1
            payload = json.loads(
                user.split("Sections:\n", 1)[1].split("\n\nRespond", 1)[0]
            )
            return json.dumps(
                {item["section"]: [item["candidates"][0]["cre_id"]] for item in payload}
            )

        requests = [(f"focus {i}", _cands(f"s{i}")) for i in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            cache = ShortlistJudgeCache(disk_dir=Path(tmp))
            first = judge_shortlist_batch(
                requests, llm_fn=llm, cache=cache, batch_size=2, max_picks=1
            )
            after_first = calls["n"]
            second = judge_shortlist_batch(
                requests, llm_fn=llm, cache=cache, batch_size=2, max_picks=1
            )

        self.assertEqual(first, second)
        self.assertEqual(after_first, 2)
        self.assertEqual(calls["n"], after_first, "second pass must be served by cache")

    def test_batch_keys_number_from_zero_after_a_cache_hit(self) -> None:
        requests = [(f"focus {i}", _cands(str(i) * 3)) for i in range(4)]
        cache = ShortlistJudgeCache()
        cache.put(
            cache_key(
                requests[0][0],
                [c["cre_id"] for c in requests[0][1]],
                max_picks=1,
            ),
            ["000-0"],
        )
        seen_keys: list[list[str]] = []

        def llm(system: str, user: str) -> str:
            # Answer from 0 like the example in the system prompt.
            payload = json.loads(
                user.split("Sections:\n", 1)[1].split("\n\nRespond", 1)[0]
            )
            seen_keys.append([item["section"] for item in payload])
            return json.dumps(
                {
                    str(i): [item["candidates"][0]["cre_id"]]
                    for i, item in enumerate(payload)
                }
            )

        out = judge_shortlist_batch(
            requests, llm_fn=llm, cache=cache, batch_size=8, max_picks=1
        )

        self.assertEqual(seen_keys, [["0", "1", "2"]])
        self.assertEqual(out, [["000-0"], ["111-0"], ["222-0"], ["333-0"]])

    def test_each_batch_is_numbered_from_zero(self) -> None:
        seen_keys: list[list[str]] = []

        def llm(system: str, user: str) -> str:
            payload = json.loads(
                user.split("Sections:\n", 1)[1].split("\n\nRespond", 1)[0]
            )
            seen_keys.append([item["section"] for item in payload])
            return json.dumps(
                {
                    str(i): [item["candidates"][0]["cre_id"]]
                    for i, item in enumerate(payload)
                }
            )

        requests = [(f"focus {i}", _cands(f"s{i}")) for i in range(4)]
        out = judge_shortlist_batch(requests, llm_fn=llm, batch_size=2, max_picks=1)

        self.assertEqual(seen_keys, [["0", "1"], ["0", "1"]])
        self.assertEqual(out, [[f"s{i}-0"] for i in range(4)])

    def test_lone_section_uses_single_call_path(self) -> None:
        seen: list[str] = []

        def llm(system: str, user: str) -> str:
            seen.append(system)
            return '["a-0"]'

        out = judge_shortlist_batch(
            [("focus", _cands("a"))], llm_fn=llm, batch_size=8, max_picks=1
        )
        self.assertEqual(out, [["a-0"]])
        # The single-call prompt says "a JSON array", the batched one says "object".
        self.assertIn("JSON array", seen[0])

    def test_empty_query_or_missing_candidates_never_call_llm(self) -> None:
        def llm(system: str, user: str) -> str:
            raise AssertionError("should not call")

        out = judge_shortlist_batch(
            [("", _cands("a")), ("focus", []), ("focus", [{"name": "no id"}])],
            llm_fn=llm,
            batch_size=8,
        )
        self.assertEqual(out, [[], [], []])


if __name__ == "__main__":
    unittest.main()
