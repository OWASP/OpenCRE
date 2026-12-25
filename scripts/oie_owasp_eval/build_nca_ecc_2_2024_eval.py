#!/usr/bin/env python3
"""Build NCA ECC-2:2024 Module A sources for the B2 eval (gold is provisional).

Gold (CRE answer key, provisional; IDs, short titles and links only)::

  application/tests/fixtures/owasp_mappings/nca_ecc_2_2024.json

Sources (one file per control, parsed from NCA's public PDF)::

  scripts/oie_owasp_eval/fixtures/b2_sources/nca_ecc_2_2024/<SECTION_ID>.txt

The Saudi National Cybersecurity Authority (NCA) publishes the Essential
Cybersecurity Controls (ECC-2:2024) as a PDF with no explicit reuse licence, so
the control text is **not** committed: this script downloads the PDF from NCA's
site and writes the per-control source files locally (that folder is
git-ignored). Run it before ``run_b2_pr_mappings.py`` when scoring this fixture.

Usage::

  PYTHONPATH=. python scripts/oie_owasp_eval/build_nca_ecc_2_2024_eval.py
  PYTHONPATH=. python scripts/oie_owasp_eval/build_nca_ecc_2_2024_eval.py --pdf ECC-2-2024-EN.pdf
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLD = (
    ROOT
    / "application"
    / "tests"
    / "fixtures"
    / "owasp_mappings"
    / "nca_ecc_2_2024.json"
)
DEFAULT_SOURCES = (
    ROOT / "scripts" / "oie_owasp_eval" / "fixtures" / "b2_sources" / "nca_ecc_2_2024"
)
# English edition of ECC-2:2024, linked from
# https://nca.gov.sa/en/regulatory-documents/controls-list/ecc/
PDF_URL = (
    "https://cdn.nca.gov.sa/api/files/public/upload/"
    "86e09090-44e4-481f-bc28-355673607654_ECC--2024-EN.pdf"
)
PDF_CACHE = ROOT / "tmp" / "oie_owasp_eval" / "nca_ecc_2_2024_en.pdf"
USER_AGENT = "OpenCRE-NCA-ECC-EvalSources/1.0"
STANDARD_NAME = "NCA ECC-2:2024"

# Control ids look like 2-2-3; sub-controls (2.2.3.1, or 2-5-3-9) stay in the body.
_CONTROL_RE = re.compile(r"^\s*([1-4]-\d{1,2}-\d{1,2})(?![-.\d])\s*(.*)$")
# Subdomain headers look like "2-2 Identity and Access Management" (one is "1.7 ...").
_SUBDOMAIN_RE = re.compile(r"^\s*([1-4])[-.](\d{1,2})(?![-.\d])\s+([A-Z].*?)\s*$")
_RESET_LINES = {"Objective", "Controls"}
_DOMAIN_NAMES = {
    "Cybersecurity Governance",
    "Cybersecurity Defense",
    "Cybersecurity Resilience",
    "Third-Party and Cloud Computing Cybersecurity",
}


def _is_page_noise(line: str) -> bool:
    """Running headers/footers repeated on every PDF page."""
    s = line.strip()
    if not s:
        return True
    if s == "Essential Cybersecurity Controls" or s.startswith(
        "Document classification"
    ):
        return True
    if s.isdigit():
        return True
    # Arabic classification marks in the footer carry no ASCII letters.
    if not re.search(r"[A-Za-z0-9]", s):
        return True
    stripped = re.sub(r"^\d+\s*|\s*\d+$", "", s)
    return stripped in _DOMAIN_NAMES


def parse_ecc_text(text: str) -> List[Dict[str, str]]:
    """Split ECC text into controls: ``[{section_id, subdomain_id, subdomain, body}]``.

    Only the main body is read; everything from the last ``Appendices`` heading on
    (terms, the ECC-1 to ECC-2 change table, which repeats old control ids) is
    dropped. Subdomain titles come from the body headers; a later header for the
    same id wins over the domains overview table near the start.
    """
    lines = text.split("\n")
    cut = [i for i, line in enumerate(lines) if line.strip() == "Appendices"]
    if cut:
        lines = lines[: cut[-1]]

    titles: Dict[str, str] = {}
    bodies: Dict[str, List[str]] = {}
    order: List[str] = []
    current: Optional[str] = None
    for line in lines:
        m = _CONTROL_RE.match(line)
        if m:
            current = m.group(1)
            if current not in bodies:
                bodies[current] = []
                order.append(current)
            if m.group(2).strip():
                bodies[current].append(m.group(2))
            continue
        s = _SUBDOMAIN_RE.match(line)
        if s and not s.group(3).startswith(tuple(_RESET_LINES)):
            title = s.group(3)
            # Overview table rows carry two headers on one line: keep the first.
            title = re.split(r"\s+[1-4]-\d{1,2}\s+", title)[0].strip()
            titles[f"{s.group(1)}-{int(s.group(2))}"] = title
            current = None
            continue
        if line.strip() in _RESET_LINES:
            current = None
            continue
        if current and not _is_page_noise(line):
            bodies[current].append(line)

    out: List[Dict[str, str]] = []
    for sid in order:
        sub_id = sid.rsplit("-", 1)[0]
        body = re.sub(r"\s+", " ", " ".join(bodies[sid])).strip()
        out.append(
            {
                "section_id": sid,
                "subdomain_id": sub_id,
                "subdomain": titles.get(sub_id, ""),
                "body": body,
            }
        )
    return out


def extract_pdf_text(pdf: Path) -> str:
    from pypdf import PdfReader  # requirements-dev

    return "\n".join(page.extract_text() or "" for page in PdfReader(str(pdf)).pages)


def ensure_pdf(cache: Path = PDF_CACHE, url: str = PDF_URL) -> Path:
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.is_file() and cache.stat().st_size > 100_000:
        return cache
    print(f"GET {url}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        cache.write_bytes(resp.read())
    return cache


def write_sources(
    gold: Sequence[Mapping[str, object]],
    controls: Sequence[Mapping[str, str]],
    dest: Path,
) -> Dict[str, object]:
    """Write ``<section_id>.txt`` with the B2 identity header for each gold row."""
    dest.mkdir(parents=True, exist_ok=True)
    by_id = {c["section_id"]: c for c in controls}
    written = 0
    missing: List[str] = []
    for row in gold:
        sid = str(row["section_id"])
        ctrl = by_id.get(sid)
        if not ctrl or not ctrl["body"]:
            missing.append(sid)
            continue
        section = str(row.get("section") or sid)
        text = (
            f"Source: {sid}\n"
            f"Section-ID: {sid}\n"
            f"Section: {section}\n"
            f"Standard: {STANDARD_NAME}\n\n"
            f"{ctrl['subdomain_id']} {ctrl['subdomain']}\n\n{ctrl['body']}\n"
        )
        (dest / f"{sid}.txt").write_text(text, encoding="utf-8")
        written += 1
    return {"written": written, "missing": missing}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--out-sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument(
        "--pdf",
        type=Path,
        default=None,
        help="Use a local copy of the ECC-2:2024 English PDF instead of downloading it.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    pdf = args.pdf or ensure_pdf()
    controls = parse_ecc_text(extract_pdf_text(pdf))
    print(f"parsed {len(controls)} controls from {pdf}", flush=True)
    gold = json.loads(args.gold.read_text(encoding="utf-8"))
    stats = write_sources(gold, controls, args.out_sources)
    print(json.dumps({"sources_dir": str(args.out_sources), **stats}, indent=2))
    extra = sorted(
        {c["section_id"] for c in controls} - {r["section_id"] for r in gold}
    )
    if extra:
        print(f"warning: controls without gold rows: {extra}", file=sys.stderr)
    return 1 if stats["missing"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
