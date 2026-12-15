"""Contract tests using synthetic data, not historical study traces."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from turnwise_lab.parity import SCHEMA_VERSION, audit, main


EXAMPLE = Path(__file__).parents[1] / "fixtures" / "benchmark-parity-example.json"


class ParityTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.a, self.b = self.data["arms"]

    def fail_reason(self, needle):
        report = audit(self.data)
        self.assertFalse(report["structural_parity_passed"])
        self.assertTrue(any(needle in x for x in report["blockers"]), report)

    def test_equal_access_with_different_policy_cost_is_structurally_valid(self):
        report = audit(self.data)
        self.assertTrue(report["structural_parity_passed"], report)
        self.assertEqual(report["arm_summaries"]["decision_controlled"]["recorded_events"]["decision"], 1)
        self.assertIsNone(report["arm_summaries"]["heavy_only"]["billed_usd_if_complete"])

    def test_mismatched_permissions_are_never_waivable(self):
        self.b["permissions"] = ["write"]
        self.data["declared_treatments"] = [{"field": "permissions", "reason": "not permitted"}]
        self.fail_reason("non-negotiable parity mismatch in permissions")

    def test_differing_implicit_retrieval_requires_predeclaration(self):
        self.b["document_access_mode"] = "implicit_retrieval"
        self.fail_reason("document_access_mode differs without a declared treatment")
        self.data["declared_treatments"] = [{"field": "document_access_mode", "reason": "document selection ablation"}]
        report = audit(self.data)
        self.assertTrue(report["structural_parity_passed"], report)
        self.assertTrue(report["declared_treatments"])

    def test_unreceipted_document_in_generation_prompt_is_blocked(self):
        self.b["events"][-1]["prompt_source_ids"].append("rb-timeouts")
        self.fail_reason("model saw sources without earlier retrieval/tool/initial-context receipt")

    def test_prior_retrieval_receipt_allows_document_in_prompt(self):
        self.b["events"].insert(2, {"kind": "retrieval", "source_ids": ["rb-timeouts"],
                                     "duration_ms": 3, "billed_usd": None})
        self.b["declared_event_counts"]["retrieval"] = 1
        self.b["events"][-1]["prompt_source_ids"].append("rb-timeouts")
        self.assertTrue(audit(self.data)["structural_parity_passed"])

    def test_unknown_source_is_blocked(self):
        self.b["events"][1]["source_ids"] = ["confidential-other-service"]
        self.fail_reason("unknown/unavailable source ids")

    def test_unmeasured_decision_compute_is_blocked(self):
        del self.b["events"][0]["duration_ms"]
        self.fail_reason("finite nonnegative duration_ms required")

    def test_receipt_count_is_checked(self):
        self.b["declared_event_counts"]["decision"] = 2
        self.fail_reason("decision receipt count 1 != declared 2")

    def test_equivalent_step_count_is_not_assumed(self):
        self.b["max_tool_calls"] = 2
        self.fail_reason("non-negotiable parity mismatch in max_tool_calls")

    def test_cannot_claim_zero_provider_bills_from_unknown_cost(self):
        for e in self.b["events"]:
            e["billed_usd"] = None
        self.assertIsNone(audit(self.data)["arm_summaries"]["decision_controlled"]["billed_usd_if_complete"])


class ParityRejectionTests(unittest.TestCase):
    """Every way a manifest is refused, one mutation per test. A preflight that passes a malformed
    manifest, or crashes on one, is worse than none: the blocker text is the contract."""

    def setUp(self):
        self.data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.a, self.b = self.data["arms"]

    def blockers(self):
        report = audit(self.data)
        self.assertFalse(report["structural_parity_passed"], report)
        return report["blockers"]

    def assertBlocked(self, needle):
        found = self.blockers()
        self.assertTrue(any(needle in x for x in found), found)

    # -- manifest shape -------------------------------------------------------------------------------
    def test_wrong_schema_version_is_blocked(self):
        self.data["schema_version"] = "v0"
        self.assertBlocked(f"schema_version must be {SCHEMA_VERSION}")

    def test_fewer_than_two_arms_returns_early_with_no_summaries(self):
        for arms in (None, "x", [], [self.a]):
            with self.subTest(arms=arms):
                self.data["arms"] = arms
                report = audit(self.data)
                self.assertFalse(report["structural_parity_passed"])
                self.assertIn("at least two arms required", report["blockers"])
                self.assertEqual(report["arm_summaries"], {})

    def test_non_object_arm_is_blocked(self):
        self.data["arms"] = [self.a, "decision_controlled"]
        self.assertBlocked("each arm must be an object")

    def test_arm_ids_must_be_unique_non_empty_strings(self):
        for bad in ("heavy_only", "  ", "", None, 7):
            with self.subTest(second_id=bad):
                self.b["id"] = bad
                self.assertBlocked("arm ids must be unique, non-empty strings")

    def test_declared_treatments_must_be_a_list_of_valid_objects(self):
        self.data["declared_treatments"] = {"field": "cache_regime"}
        self.assertBlocked("declared_treatments must be a list")
        self.data["declared_treatments"] = ["cache_regime"]
        self.assertBlocked("declared_treatments entries must be objects")

    def test_treatment_needs_a_permitted_field_and_a_reason(self):
        for declaration in ({"field": "approval_policy", "reason": "x"},   # a fixed field is never a treatment
                            {"field": "cache_regime", "reason": ""},
                            {"field": "cache_regime", "reason": "   "},
                            {"field": "cache_regime"},
                            {"reason": "no field"}):
            with self.subTest(declaration=declaration):
                self.data["declared_treatments"] = [declaration]
                self.assertBlocked("treatment needs a permitted field and a non-empty predeclared reason")

    def test_duplicate_treatment_declaration_is_blocked(self):
        self.data["declared_treatments"] = [{"field": "cache_regime", "reason": "one"},
                                            {"field": "cache_regime", "reason": "two"}]
        self.assertBlocked("duplicate treatment declaration for cache_regime")

    # -- declared setup -------------------------------------------------------------------------------
    def test_missing_setup_field_is_blocked(self):
        del self.b["principal"]
        self.assertBlocked("decision_controlled: missing setup field principal")

    def test_fixed_field_mismatch_cannot_be_waived_by_declaring_it(self):
        self.b["approval_policy"] = "writes_auto_approved"
        self.data["declared_treatments"] = [{"field": "approval_policy", "reason": "faster"}]
        found = self.blockers()
        self.assertTrue(any("non-negotiable parity mismatch in approval_policy" in x for x in found), found)

    def test_undeclared_cache_regime_difference_is_blocked_and_declared_one_is_reported(self):
        self.b["cache_regime"] = "cold"
        self.assertBlocked("cache_regime differs without a declared treatment")
        self.data["declared_treatments"] = [{"field": "cache_regime", "reason": "cache ablation"}]
        report = audit(self.data)
        self.assertTrue(report["structural_parity_passed"], report)
        self.assertEqual(report["declared_treatments"],
                         ["decision_controlled: cache_regime differs from heavy_only (predeclared: cache ablation)"])

    def test_access_lists_are_compared_as_unordered_multisets(self):
        self.a["capabilities"], self.b["capabilities"] = ["x", "y"], ["y", "x"]
        self.assertTrue(audit(self.data)["structural_parity_passed"])
        self.b["permissions"] = ["read", "read"]  # same members, different multiplicity
        self.assertBlocked("non-negotiable parity mismatch in permissions")

    def test_access_fields_must_be_arrays_of_strings_and_audit_never_raises(self):
        for field in ("permissions", "capabilities", "available_documents", "available_tool_facts",
                      "host_facts", "initial_context_sources"):
            for bad in (None, 5, "read", [None], [1, "read"], [["read"]]):
                with self.subTest(field=field, bad=bad):
                    arms = copy.deepcopy(self.data["arms"])
                    for index in (0, 1):  # as the baseline arm and as the compared arm
                        self.data["arms"] = copy.deepcopy(arms)
                        self.data["arms"][index][field] = bad
                        self.assertBlocked(f"{field} must be an array of source/permission ids")
                    self.data["arms"] = arms

    def test_limits_must_be_positive_integers(self):
        for field in ("max_tool_calls", "max_wall_ms"):
            for bad in (0, -1, True, 1.5, "5", None):
                with self.subTest(field=field, bad=bad):
                    self.b[field] = bad
                    self.assertBlocked(f"decision_controlled: {field} must be a positive integer")

    # -- receipts -------------------------------------------------------------------------------------
    def test_events_and_complete_declared_counts_are_required(self):
        del self.b["declared_event_counts"]["model"]
        self.assertBlocked("decision_controlled: events and complete declared_event_counts")
        self.assertNotIn("decision_controlled", audit(self.data)["arm_summaries"])

    def test_events_must_be_a_list_and_counts_an_object(self):
        self.b["events"] = {"kind": "model"}
        self.assertBlocked("decision_controlled: events and complete declared_event_counts")
        self.b["events"] = []
        self.b["declared_event_counts"] = ["model"]
        self.assertBlocked("decision_controlled: events and complete declared_event_counts")

    def test_declared_counts_must_be_non_negative_integers(self):
        for bad in (-1, True, 1.0, "1", None):
            with self.subTest(bad=bad):
                self.b["declared_event_counts"]["workflow"] = bad
                self.assertBlocked("declared_event_counts.workflow must be a nonnegative integer")

    def test_event_must_be_an_object_with_a_known_kind(self):
        self.b["events"].append("tool")
        self.assertBlocked("decision_controlled: event[3] must be an object")
        self.b["events"][-1] = {"kind": "teleport", "duration_ms": 1, "billed_usd": None}
        self.assertBlocked("event[3]: invalid work kind 'teleport'")

    def test_duration_must_be_finite_and_non_negative(self):
        for bad in (-1, True, "5", None, float("inf"), float("nan")):
            with self.subTest(bad=bad):
                self.b["events"][1]["duration_ms"] = bad
                self.assertBlocked("event[1]: finite nonnegative duration_ms required")

    def test_billed_usd_must_be_a_non_negative_number_or_null(self):
        for bad in (-0.01, True, "0.1", float("inf")):
            with self.subTest(bad=bad):
                self.b["events"][1]["billed_usd"] = bad
                self.assertBlocked("event[1]: billed_usd must be a nonnegative number or null")

    def test_billed_usd_is_summed_only_when_every_event_reports_it(self):
        for event, usd in zip(self.b["events"], (0.25, 0.5, 0.125)):
            event["billed_usd"] = usd
        summary = audit(self.data)["arm_summaries"]["decision_controlled"]
        self.assertEqual(summary["billed_usd_if_complete"], 0.875)
        del self.b["events"][0]["billed_usd"]  # absent is unmeasured, never 0
        summary = audit(self.data)["arm_summaries"]["decision_controlled"]
        self.assertIsNone(summary["billed_usd_if_complete"])

    def test_token_fields_are_required_for_decision_context_and_model_events(self):
        for key in ("input_tokens_new", "input_tokens_cached", "output_tokens"):
            for bad in (-1, True, 1.5, "3", None):
                with self.subTest(key=key, bad=bad):
                    self.b["events"][2][key] = bad
                    self.assertBlocked(f"event[2]: {key} must be a nonnegative integer (0 for rules)")
            self.b["events"][2][key] = 0
        del self.b["events"][0]["output_tokens"]
        self.assertBlocked("event[0]: output_tokens must be a nonnegative integer (0 for rules)")

    def test_context_events_carry_token_counts_like_decision_and_model_events(self):
        context = {"kind": "context", "duration_ms": 2, "billed_usd": None, "input_tokens_new": 7,
                   "input_tokens_cached": 0, "output_tokens": 0}
        self.b["events"].insert(1, context)
        self.b["declared_event_counts"]["context"] = 1
        report = audit(self.data)
        self.assertTrue(report["structural_parity_passed"], report)
        self.assertEqual(report["arm_summaries"]["decision_controlled"]["input_tokens_new"], 57)
        del context["output_tokens"]
        self.assertBlocked("event[1]: output_tokens must be a nonnegative integer (0 for rules)")

    def test_token_and_duration_totals_are_reported_per_arm(self):
        summary = audit(self.data)["arm_summaries"]["decision_controlled"]
        self.assertEqual((summary["input_tokens_new"], summary["input_tokens_cached"], summary["output_tokens"]),
                         (50, 100, 21))
        self.assertEqual(summary["sum_event_durations_ms_not_wall"], 50)
        self.assertEqual(summary["wall_ms"], 50)
        self.assertEqual(summary["recorded_events"], {"decision": 1, "tool": 1, "model": 1})

    def test_source_ids_must_be_a_list_of_strings_but_may_be_empty(self):
        for bad in (None, "errors:checkout", [None], [["errors:checkout"]]):
            with self.subTest(bad=bad):
                self.b["events"][1]["source_ids"] = bad
                self.assertBlocked("event[1]: source_ids must be a list (possibly empty)")
        self.b["events"][1]["source_ids"] = []
        self.b["events"][2]["prompt_source_ids"] = ["incident-id"]
        self.assertTrue(audit(self.data)["structural_parity_passed"])

    def test_workflow_and_retrieval_events_are_held_to_the_same_source_rule(self):
        for kind in ("workflow", "retrieval"):
            with self.subTest(kind=kind):
                self.b["events"][1] = {"kind": kind, "duration_ms": 1, "billed_usd": None,
                                       "source_ids": ["confidential-other-service"]}
                self.assertBlocked("event[1]: unknown/unavailable source ids ['confidential-other-service']")

    def test_prompt_source_ids_must_be_a_list_of_strings(self):
        for bad in (None, "incident-id", [None]):
            with self.subTest(bad=bad):
                self.b["events"][2]["prompt_source_ids"] = bad
                self.assertBlocked("event[2]: model prompt_source_ids must be a list")

    def test_initial_context_sources_are_receipts_independently_of_host_facts(self):
        for arm in (self.a, self.b):
            arm["host_facts"] = []  # so "incident-id" is visible only through initial_context_sources
        self.assertTrue(audit(self.data)["structural_parity_passed"])
        for arm in (self.a, self.b):
            arm["initial_context_sources"] = []
        self.assertBlocked("model saw sources without earlier retrieval/tool/initial-context receipt: ['incident-id']")

    def test_host_facts_are_receipts_independently_of_initial_context_sources(self):
        for arm in (self.a, self.b):
            arm["initial_context_sources"] = []  # so "incident-id" is visible only through host_facts
        report = audit(self.data)
        self.assertTrue(report["structural_parity_passed"], report)

    def test_initial_context_counts_as_a_receipt_but_only_for_declared_sources(self):
        self.b["events"][2]["prompt_source_ids"] = ["rb-timeouts"]  # available to the arm, never retrieved
        self.assertBlocked("model saw sources without earlier retrieval/tool/initial-context receipt: ['rb-timeouts']")
        self.b["events"][2]["prompt_source_ids"] = ["incident-id", "errors:checkout"]
        self.assertTrue(audit(self.data)["structural_parity_passed"])

    def test_a_receipt_after_the_model_call_does_not_license_the_prompt(self):
        self.b["events"].append({"kind": "retrieval", "source_ids": ["rb-timeouts"], "duration_ms": 1,
                                 "billed_usd": None})
        self.b["declared_event_counts"]["retrieval"] = 1
        self.b["events"][2]["prompt_source_ids"].append("rb-timeouts")
        self.assertBlocked("model saw sources without earlier retrieval/tool/initial-context receipt")

    # -- limits ---------------------------------------------------------------------------------------
    def test_observed_tool_and_workflow_calls_may_not_exceed_the_declared_limit(self):
        self.a["max_tool_calls"] = self.b["max_tool_calls"] = 1
        self.b["events"].insert(1, {"kind": "workflow", "duration_ms": 1, "billed_usd": None,
                                    "source_ids": ["errors:checkout"]})
        self.b["declared_event_counts"]["workflow"] = 1
        self.assertBlocked("decision_controlled: observed tool/workflow calls exceed max_tool_calls")

    def test_wall_ms_must_be_finite_non_negative_and_within_the_limit(self):
        for bad in (-1, True, "5", None, float("inf"), float("nan")):
            with self.subTest(bad=bad):
                self.b["wall_ms"] = bad
                self.assertBlocked("decision_controlled: finite nonnegative wall_ms required")
        self.b["wall_ms"] = self.b["max_wall_ms"] + 1
        self.assertBlocked("decision_controlled: wall_ms exceeds max_wall_ms")
        self.b["wall_ms"] = self.b["max_wall_ms"]
        self.assertTrue(audit(self.data)["structural_parity_passed"])


class ParityCliTests(unittest.TestCase):
    def run_cli(self, manifest):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["parity", str(path)]), contextlib.redirect_stdout(out):
                try:
                    main()
                    code = 0
                except SystemExit as exc:
                    code = exc.code
        return code, json.loads(out.getvalue())

    def test_passing_manifest_prints_the_report_and_exits_zero(self):
        code, report = self.run_cli(json.loads(EXAMPLE.read_text(encoding="utf-8")))
        self.assertEqual(code, 0)
        self.assertTrue(report["structural_parity_passed"])
        self.assertEqual(report["blockers"], [])

    def test_blocked_manifest_prints_the_blockers_and_exits_one(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["arms"][1]["permissions"] = ["write"]
        code, report = self.run_cli(data)
        self.assertEqual(code, 1)
        self.assertFalse(report["structural_parity_passed"])
        self.assertTrue(any("permissions" in blocker for blocker in report["blockers"]), report)

    def test_malformed_manifest_exits_one_with_a_report_not_a_traceback(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["arms"][0]["host_facts"] = None
        code, report = self.run_cli(data)
        self.assertEqual(code, 1)
        self.assertTrue(any("host_facts must be an array" in blocker for blocker in report["blockers"]), report)


if __name__ == "__main__":
    unittest.main()
