"""
Gemini Flow Master E2E Test Suite Runner
Executes all 4 Tiers of requirement-driven opaque-box verification plus Acceptance suites:
- Tier 1: Feature Coverage
- Tier 2: Boundary Value Analysis & Corner Cases
- Tier 3: Pairwise Combinatorial Interactions
- Tier 4: Real-World Application Scenarios
- Acceptance: Chunking & Fallback
- Acceptance: Pipeline Routing

Explicitly excludes discover() so test_tier5_benchmark_and_acceptance.py remains separate.
Aggregates statistics and exits with code 0 on complete pass, non-zero otherwise.
"""
import sys
import time
import unittest
from pathlib import Path

# Ensure project root in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Import e2e_helpers FIRST so import-time app.main logging never touches runtime/gemini_flow.log
import tests.e2e.e2e_helpers  # noqa: F401

from tests.e2e.test_tier1_feature_coverage import TestTier1FeatureCoverage
from tests.e2e.test_tier2_boundary_corner import TestTier2BoundaryCorner
from tests.e2e.test_tier3_pairwise_combinations import TestTier3PairwiseCombinations
from tests.e2e.test_tier4_real_world_scenarios import TestTier4RealWorldScenarios
from tests.e2e.test_acceptance_chunking_and_fallback import TestAcceptanceChunkingAndFallback
from tests.e2e.test_acceptance_pipeline_routing import TestAcceptancePipelineRouting
from tests.e2e.test_auto_learner_e2e import TestAutoLearnerE2E


def run_test_tier(name: str, test_case_class) -> dict:
    """Runs a single test tier and returns summary statistics."""
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromTestCase(test_case_class)

    start_time = time.time()
    runner = unittest.TextTestRunner(verbosity=1, stream=sys.stdout)
    print(f"\n{'=' * 90}")
    print(f"  RUNNING {name.upper()}")
    print(f"{'=' * 90}")

    result = runner.run(suite)
    duration = time.time() - start_time

    failed = len(result.failures)
    errors = len(result.errors)
    skipped = len(getattr(result, "skipped", []))
    passed = result.testsRun - failed - errors - skipped
    return {
        "name": name,
        "total": result.testsRun,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "duration": duration,
        "success": result.wasSuccessful(),
    }


def main():
    print("=" * 90)
    print("  GEMINI FLOW E2E MASTER TEST SUITE (TIERS 1-4 + ACCEPTANCE)")
    print("  Requirement-Driven, Opaque-Box Automated Verification")
    print("=" * 90)

    start_total = time.time()
    suites = [
        ("Tier 1: Feature Coverage", TestTier1FeatureCoverage),
        ("Tier 2: Boundary & Corner Cases", TestTier2BoundaryCorner),
        ("Tier 3: Pairwise Combinations", TestTier3PairwiseCombinations),
        ("Tier 4: Real-World Scenarios", TestTier4RealWorldScenarios),
        ("Acceptance: Chunking & Fallback", TestAcceptanceChunkingAndFallback),
        ("Acceptance: Pipeline Routing", TestAcceptancePipelineRouting),
        ("Auto-Learner & Dictionary E2E", TestAutoLearnerE2E),
    ]

    tier_results = []
    overall_success = True

    for name, test_class in suites:
        res = run_test_tier(name, test_class)
        tier_results.append(res)
        if not res["success"]:
            overall_success = False

    total_duration = time.time() - start_total
    total_tests = sum(r["total"] for r in tier_results)
    total_passed = sum(r["passed"] for r in tier_results)
    total_failed = sum(r["failed"] for r in tier_results)
    total_errors = sum(r["errors"] for r in tier_results)
    total_skipped = sum(r["skipped"] for r in tier_results)

    # Print Summary Table
    print("\n" + "=" * 90)
    print("  E2E TEST EXECUTION SUMMARY TABLE")
    print("=" * 90)
    header = (
        f"{'Suite Name':<36} | {'Total':<5} | {'Pass':<5} | {'Fail':<5} | "
        f"{'Err':<5} | {'Skip':<5} | {'Time(s)':<7} | {'Status'}"
    )
    print(header)
    print("-" * 90)
    for r in tier_results:
        status_str = "[PASS]" if r["success"] else "[FAIL]"
        row = (
            f"{r['name']:<36} | {r['total']:<5} | {r['passed']:<5} | {r['failed']:<5} | "
            f"{r['errors']:<5} | {r['skipped']:<5} | {r['duration']:<7.2f} | {status_str}"
        )
        print(row)
    print("-" * 90)
    final_status = "[ALL PASSED]" if overall_success else "[FAILED]"
    summary_row = (
        f"{'TOTAL':<36} | {total_tests:<5} | {total_passed:<5} | {total_failed:<5} | "
        f"{total_errors:<5} | {total_skipped:<5} | {total_duration:<7.2f} | {final_status}"
    )
    print(summary_row)
    print("=" * 90)

    if overall_success:
        print("\nAll End-to-End tests passed successfully with zero errors!")
        sys.exit(0)
    else:
        print(f"\nTest execution finished with {total_failed} failures and {total_errors} errors.")
        sys.exit(1)


if __name__ == "__main__":
    main()
