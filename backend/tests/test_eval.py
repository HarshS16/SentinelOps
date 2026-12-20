"""Regression gate for the evaluation dataset (Phase 8)."""

from eval.runner import run_all


def test_eval_dataset_size_and_accuracy():
    report = run_all()
    m = report["metrics"]
    assert m["total"] >= 50, f"dataset too small: {m['total']}"
    assert m["classified"] > 0
    assert m["top1_accuracy"] is not None and m["top1_accuracy"] >= 0.9, (
        f"top-1 accuracy regressed: {m['top1_accuracy']}"
    )
    # unclassified incidents must not produce confident wrong diagnoses
    assert m["unclassified_correctly_uncertain"] == 1.0
