"""Auditor mode: scan pages and exit non-zero when risk is high (for CI or release checks).

    python audit.py --files mockshop/site_a/*.html --fail-on High
    python audit.py --url https://shop.example/cart --fail-on Moderate --json audit.json

Exit codes: 0 = below threshold, 3 = at or above threshold, 2 = could not scan / bad input.
Without GEMINI_API_KEY the provisional (rules-only) score is used and labelled; pass
--require-llm to fail with exit 2 instead.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BANDS = ["Low", "Moderate", "High", "Very high"]
EXIT_OK, EXIT_INPUT, EXIT_RISK = 0, 2, 3


def main(argv: list[str] | None = None, service=None) -> int:
    ap = argparse.ArgumentParser(description="FairClick auditor mode")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--files", nargs="+")
    src.add_argument("--url")
    ap.add_argument("--fail-on", choices=BANDS, default="High", help="fail at or above this band (default High)")
    ap.add_argument("--require-llm", action="store_true", help="exit 2 if the LLM is not available")
    ap.add_argument("--json", help="also write the full report to this file")
    args = ap.parse_args(argv)

    from service import ScanError, get_service
    svc = service or get_service()
    if args.require_llm and svc.llm is None:
        print(f"FairClick audit: LLM required but unavailable ({svc.llm_reason})", file=sys.stderr)
        return EXIT_INPUT
    try:
        if args.url:
            report = svc.scan(url=args.url)
        else:
            report = svc.scan(files=[(Path(f).name, Path(f).read_bytes()) for f in args.files])
    except (ScanError, OSError) as exc:
        print(f"FairClick audit: could not scan: {exc}", file=sys.stderr)
        return EXIT_INPUT
    use_prov = report["mode"] == "rules_only" and report.get("provisional_score")
    sc = report["provisional_score"] if use_prov else report["score"]
    failed = BANDS.index(sc["band"]) >= BANDS.index(args.fail_on)
    label = "provisional, rules only" if use_prov else "verified findings"
    print(f"FairClick audit: score {sc['score']}/100 ({sc['band']}, {label}); threshold {args.fail_on}: "
          f"{'FAIL' if failed else 'pass'}. Findings: {len(report['findings'])} verified, "
          f"{len(report['unexplained'])} unexplained, {report['rejected_count']} rejected. Not legal advice.")
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return EXIT_RISK if failed else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
