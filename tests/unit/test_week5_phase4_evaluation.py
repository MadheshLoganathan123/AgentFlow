import pytest

from tests.eval.run_evaluation import DATASET_PATH, evaluate_mvp, render_markdown_report


@pytest.mark.asyncio
async def test_multi_sector_evaluation_harness_and_thresholds():
    """Verify fixed multi-sector evaluation set measures all Section 7 metrics cleanly."""
    assert DATASET_PATH.exists()
    results = await evaluate_mvp(DATASET_PATH)

    assert results["sector_count"] >= 5
    assert results["candidate_count"] >= 5
    assert results["raw_job_count"] >= 14

    m = results["metrics"]
    assert m["profile_extraction_field_accuracy"] >= 0.85
    assert m["job_deduplication_precision"] == 1.0
    assert m["ranking_relevance_at_5"] >= 0.80
    assert m["ranking_relevance_at_10"] >= 0.90
    assert m["match_explanation_completeness"] == 1.0
    assert m["unsupported_claim_rate"] == 0.0
    assert m["citation_validity"] == 1.0
    assert m["source_coverage"] == 1.0
    assert m["application_readiness_blocker_accuracy"] == 1.0
    assert m["duplicate_submission_prevention_rate"] == 1.0
    assert m["workflow_recovery_rate_after_restart"] == 1.0
    assert m["e2e_completion_without_db_repair_rate"] == 1.0
    assert m["median_workflow_duration_ms"] >= 0.0

    md = render_markdown_report(results)
    assert "AgentFlow MVP — Automated Evaluation Report" in md
    assert "Section 7 Benchmark Results (Measured)" in md
