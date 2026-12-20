"""Evaluation runner: scores the deterministic analysis pipeline against the
labeled scenario dataset. Mirrors the production path:
collect_evidence -> build_agent_findings -> analyze_root_causes -> generate_remediation.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# ensure backend root is importable when run as a script
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("SHOPFLOW_LIVE", "off")

from app.agents import analysis, telemetry  # noqa: E402
from eval.scenarios import build_dataset  # noqa: E402


def run_scenario(scenario: dict) -> dict:
    incident = scenario["incident"]
    evidence = telemetry.collect_evidence(incident)
    # evidence dicts need ids like the DB-backed pipeline assigns
    for i, e in enumerate(evidence):
        e.setdefault("id", f"ev-{i:03d}")
    findings = analysis.build_agent_findings(incident, evidence)
    rca = analysis.analyze_root_causes(incident, evidence, findings)
    rem = analysis.generate_remediation(rca)

    hyps = rca.hypotheses or []
    top3 = [h.get("cause_id") for h in hyps[:3]]
    expected = scenario["expected_cause"]

    if expected is None:
        # unclassified: pass if the analyzer stayed uncertain
        correct = rca.needs_more_evidence or (hyps and hyps[0].get("confidence", 1) < 0.7)
        top1_hit = None
    else:
        top1_hit = bool(hyps) and hyps[0].get("cause_id") == expected
        correct = top1_hit

    return {
        "id": incident["id"],
        "kind": scenario["kind"],
        "expected": expected,
        "top1_cause": hyps[0].get("cause_id") if hyps else None,
        "top3_causes": top3,
        "top1_confidence": hyps[0].get("confidence") if hyps else 0.0,
        "diagnosis": rca.diagnosis,
        "needs_more_evidence": rca.needs_more_evidence,
        "evidence_count": len(evidence),
        "remediation_title": rem["title"] if rem else None,
        "correct": bool(correct),
        "top1_hit": top1_hit,
    }


def run_all() -> dict:
    results = [run_scenario(s) for s in build_dataset()]
    classified = [r for r in results if r["expected"] is not None]
    unclassified = [r for r in results if r["expected"] is None]

    def rate(rs, pred):
        return round(sum(1 for r in rs if pred(r)) / len(rs), 4) if rs else None

    metrics = {
        "total": len(results),
        "classified": len(classified),
        "unclassified": len(unclassified),
        "top1_accuracy": rate(classified, lambda r: r["top1_hit"]),
        "top3_accuracy": rate(classified, lambda r: r["expected"] in r["top3_causes"]),
        "unclassified_correctly_uncertain": rate(unclassified, lambda r: r["correct"]),
        "mean_top1_confidence": round(
            sum(r["top1_confidence"] for r in classified) / len(classified), 4) if classified else None,
        "remediation_generated_rate": rate(results, lambda r: r["remediation_title"] is not None),
        "needs_more_evidence_rate": rate(results, lambda r: r["needs_more_evidence"]),
    }

    # per-kind breakdown
    by_kind: dict[str, dict] = {}
    for kind in {r["kind"] for r in results}:
        rs = [r for r in results if r["kind"] == kind and r["expected"] is not None]
        if rs:
            by_kind[kind] = {
                "count": len(rs),
                "top1_accuracy": rate(rs, lambda r: r["top1_hit"]),
            }
    metrics["by_kind"] = by_kind
    return {"metrics": metrics, "results": results}


def main() -> int:
    report = run_all()
    out_dir = Path(__file__).resolve().parent / "results"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "latest.json"
    import json
    out_path.write_text(json.dumps(report, indent=2))

    m = report["metrics"]
    print(f"Eval: {m['total']} scenarios ({m['classified']} classified, {m['unclassified']} unclassified)")
    print(f"  top-1 accuracy:            {m['top1_accuracy']:.1%}")
    print(f"  top-3 accuracy:            {m['top3_accuracy']:.1%}")
    print(f"  unclassified->uncertain:   {m['unclassified_correctly_uncertain']:.1%}")
    print(f"  mean top-1 confidence:     {m['mean_top1_confidence']:.2f}")
    print(f"  remediation generated:     {m['remediation_generated_rate']:.1%}")
    print(f"  needs-more-evidence rate:  {m['needs_more_evidence_rate']:.1%}")
    for kind, bm in m["by_kind"].items():
        print(f"  [{kind}] n={bm['count']} top1={bm['top1_accuracy']:.1%}")

    misses = [r for r in report["results"]
              if r["expected"] is not None and not r["top1_hit"]]
    if misses:
        print(f"\n{len(misses)} misses:")
        for r in misses[:15]:
            print(f"  {r['id']}: expected={r['expected']} got={r['top1_cause']} "
                  f"(conf={r['top1_confidence']})")
    print(f"\nReport written to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
