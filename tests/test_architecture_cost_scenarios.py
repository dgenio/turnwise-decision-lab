"""The four-scenario cost aggregate and #85's pre-declared falsifier (stdlib only).

These tests pin the *rule* and the arithmetic of the aggregate on hand-made rows. They do not pin which
architecture comes out cheaper; that is what the report computes. The end-to-end run over the four demo
scenarios needs the pinned SDKs and lives in ``tests/test_architecture_cost_accounting.py``.
"""
from __future__ import annotations

import unittest

from examples.architecture.cost_accounting import CACHE_READS, CACHE_READS_AND_WRITES, NO_CACHING
from examples.architecture.cost_structure import (BATCHED, CITATION_OBLIGATIONS, EQUAL_OBLIGATION_PAIRS, FALSIFIER_RULE,
                                                  FALSIFIER_THRESHOLD_PCT, FRONT_DOOR_NOTE,
                                                  REALISTIC_STABLE_PREFIX_TOKENS, SHIELD_COST_RULE,
                                                  S_ACCEPTED, SHIELD_RULE_THRESHOLD_PCT, SHIELDED, SHIELDED_CITED,
                                                  aggregate_costs, batching_label, falsifier_verdict, front_door_costs,
                                                  grade_shielded, guarded_shield_verdict, shield_cost_verdict)
from examples.architecture.incident_env import TASKS


def row(stable, assumption, minimum, b_vs_a_batched):
    return {"stable_prefix_tokens": stable, "assumption": assumption, "min_cacheable_tokens": minimum,
            "b_vs_a_batched_pct": b_vs_a_batched}


def deciding(values):
    """The four rows the rule decides on, in report order, with the given B vs A' percentages."""
    keys = [(s, a) for s in REALISTIC_STABLE_PREFIX_TOKENS for a in (CACHE_READS, CACHE_READS_AND_WRITES)]
    return [row(s, a, 1024, v) for (s, a), v in zip(keys, values)]


class FalsifierRuleTests(unittest.TestCase):
    def test_the_rule_is_the_one_issue_85_declared(self):
        self.assertEqual(FALSIFIER_THRESHOLD_PCT, -15.0)
        self.assertEqual(REALISTIC_STABLE_PREFIX_TOKENS, (5_000, 20_000))
        for needle in ("at least 15% below A'", "four demo scenarios", "before the four-scenario numbers were computed",
                       "No-caching rows are reported but do not decide"):
            self.assertIn(needle, FALSIFIER_RULE)
        self.assertEqual(len(TASKS), 4)

    def test_falsified_only_when_every_deciding_row_is_at_or_below_the_threshold(self):
        self.assertEqual(falsifier_verdict(deciding([-15.0, -20.0, -30.0, -16.0]))["verdict"], "FALSIFIED")
        self.assertEqual(falsifier_verdict(deciding([-14.9, 2.0, 10.0, 0.0]))["verdict"], "CONSISTENT")
        self.assertEqual(falsifier_verdict(deciding([-20.0, -20.0, -20.0, -10.0]))["verdict"], "MIXED")

    def test_no_caching_rows_and_prefix_free_rows_never_decide(self):
        rows = deciding([5.0, 5.0, 5.0, 5.0]) + [row(20_000, NO_CACHING, None, -90.0), row(0, CACHE_READS, 1024, -90.0),
                                                 row(5_000, CACHE_READS, 0, -90.0)]
        verdict = falsifier_verdict(rows)
        self.assertEqual(verdict["verdict"], "CONSISTENT")
        self.assertEqual(len(verdict["deciding_rows"]), 4)

    def test_an_unknown_value_makes_the_verdict_not_evaluable_never_a_pass(self):
        self.assertEqual(falsifier_verdict(deciding([-30.0, None, -30.0, -30.0]))["verdict"], "NOT EVALUABLE")
        self.assertEqual(falsifier_verdict([row(0, NO_CACHING, None, -50.0)])["verdict"], "NOT EVALUABLE")


class ShieldCostRuleTests(unittest.TestCase):
    """The rule for reading B against arm S, fixed before any four-scenario S number existed (#88)."""

    @staticmethod
    def rows(values, key="b_vs_s_cited_pct"):
        keys = [(s, a) for s in REALISTIC_STABLE_PREFIX_TOKENS for a in (CACHE_READS, CACHE_READS_AND_WRITES)]
        return [{"stable_prefix_tokens": s, "assumption": a, "min_cacheable_tokens": 1024, key: v}
                for (s, a), v in zip(keys, values)]

    def test_the_rule_states_its_date_its_comparator_what_was_known_and_what_it_cannot_decide(self):
        self.assertEqual(SHIELD_RULE_THRESHOLD_PCT, -15.0)
        for needle in ("Declared on 2026-12-05, before any four-scenario number for arm S was computed",
                       "Known at that time", "Prediction: Core is NOT at least 15% cheaper than S",
                       "Comparator: S+c", "plain S is reported and does not decide",
                       "can neither trigger nor satisfy the kill rule"):
            self.assertIn(needle, SHIELD_COST_RULE)

    def test_the_verdict_needs_every_deciding_row_on_one_side(self):
        self.assertEqual(shield_cost_verdict(self.rows([-15.0, -40.0, -16.0, -20.0]))["verdict"], "CORE AT LEAST 15% CHEAPER")
        self.assertEqual(shield_cost_verdict(self.rows([-14.9, 0.0, 30.0, 5.0]))["verdict"], "CORE NOT 15% CHEAPER")
        self.assertEqual(shield_cost_verdict(self.rows([-20.0, 5.0, 5.0, 5.0]))["verdict"], "MIXED")

    def test_only_the_cited_variant_decides_and_an_unknown_value_is_never_a_verdict(self):
        plain_only = self.rows([-50.0] * 4, key="b_vs_s_pct")  # plain S says "much cheaper"; it does not decide
        self.assertEqual(shield_cost_verdict(plain_only)["verdict"], "NOT EVALUABLE")
        self.assertEqual(shield_cost_verdict(self.rows([-30.0, None, -30.0, -30.0]))["verdict"], "NOT EVALUABLE")
        self.assertEqual(shield_cost_verdict([])["verdict"], "NOT EVALUABLE")
        self.assertEqual(shield_cost_verdict(self.rows([1.0] * 4))["comparator"], SHIELDED_CITED)

    def test_every_arm_states_its_citation_obligation_and_only_like_is_paired_with_like(self):
        self.assertEqual(set(CITATION_OBLIGATIONS), {"A", BATCHED, "B", SHIELDED, SHIELDED_CITED})
        kind = {arm: text.split(":")[0] for arm, text in CITATION_OBLIGATIONS.items()}
        self.assertEqual(kind["B"], kind[SHIELDED_CITED])
        self.assertNotEqual(kind["B"], kind[SHIELDED])
        self.assertNotEqual(kind["A"], kind[SHIELDED])  # plain S is stricter than A, so that pair is unequal too
        self.assertEqual(EQUAL_OBLIGATION_PAIRS, (("B", SHIELDED_CITED),))
        self.assertTrue(all(kind[a] == kind[b] for a, b in EQUAL_OBLIGATION_PAIRS))


class ShieldVerdictGuardTests(unittest.TestCase):
    """Added after the first result, at an independent reviewer's request. It can only withhold a verdict."""

    @staticmethod
    def reports(**overrides):
        """Four scenarios, B and S+c both sound, unless an override says otherwise for one (scenario, arm)."""
        def arm(scenario, key):
            return {"arm": key, "verdict": "PASS", "error": None, **overrides.get(f"{scenario}_{key}", {})}
        return {s: {"frameworks": {"fw": {"arms": [arm(s, k) for k in ("A", "B", SHIELDED, "S_c")]}}} for s in TASKS}

    def guarded(self, values=(5.0, 5.0, 5.0, 5.0), reports=None):
        reports = reports or self.reports()
        for report in reports.values():  # the override keys above cannot contain "+"
            for arm in report["frameworks"]["fw"]["arms"]:
                arm["arm"] = SHIELDED_CITED if arm["arm"] == "S_c" else arm["arm"]
        return guarded_shield_verdict(ShieldCostRuleTests.rows(list(values)), reports, "fw")

    def test_a_sound_run_gets_exactly_the_verdict_of_the_rule(self):
        for values in ((5.0, 5.0, 5.0, 5.0), (-20.0, -20.0, -20.0, -20.0), (-20.0, 5.0, 5.0, 5.0)):
            guarded = self.guarded(values)
            self.assertEqual(guarded.pop("withheld_because"), [])
            self.assertEqual(guarded, shield_cost_verdict(ShieldCostRuleTests.rows(list(values))))

    def test_a_failed_or_raised_run_of_either_compared_arm_withholds_the_verdict(self):
        for override in ({"status_B": {"verdict": "FAIL"}}, {"investigate_S_c": {"verdict": "FAIL"}},
                         {"investigate_S_c": {"error": "KeyError: 'health:checkout'"}}):
            guarded = self.guarded((-20.0, -20.0, -20.0, -20.0), self.reports(**override))
            self.assertEqual(guarded["verdict"], "NOT EVALUABLE", override)
            self.assertEqual(len(guarded["withheld_because"]), 1, override)

    def test_arms_the_rule_does_not_compare_and_inconclusive_no_request_runs_do_not_withhold_it(self):
        reports = self.reports(status_A={"verdict": "FAIL"}, status_S={"verdict": "FAIL"},
                               rollback_B={"verdict": "INCONCLUSIVE"}, rollback_S_c={"verdict": "INCONCLUSIVE"})
        self.assertEqual(self.guarded(reports=reports)["verdict"], "CORE NOT 15% CHEAPER")

    def test_missing_deciding_rows_another_scenario_set_or_a_value_on_the_threshold_withhold_it(self):
        rows = ShieldCostRuleTests.rows([5.0, 5.0, 5.0, 5.0])
        self.assertEqual(guarded_shield_verdict(rows[:2], self.guarded_reports(), "fw")["verdict"], "NOT EVALUABLE")
        fewer = {s: r for s, r in self.guarded_reports().items() if s != "rollback"}
        self.assertEqual(guarded_shield_verdict(rows, fewer, "fw")["verdict"], "NOT EVALUABLE")
        on_threshold = self.guarded((SHIELD_RULE_THRESHOLD_PCT, -30.0, -30.0, -30.0))
        self.assertEqual(on_threshold["verdict"], "NOT EVALUABLE")
        self.assertIn("rounding", on_threshold["withheld_because"][0])

    def guarded_reports(self):
        reports = self.reports()
        for report in reports.values():
            for arm in report["frameworks"]["fw"]["arms"]:
                arm["arm"] = SHIELDED_CITED if arm["arm"] == "S_c" else arm["arm"]
        return reports

    def test_the_guard_never_turns_not_evaluable_into_a_verdict(self):
        guarded = self.guarded((5.0, None, 5.0, 5.0))
        self.assertEqual(guarded["verdict"], "NOT EVALUABLE")


class GradeShieldedTests(unittest.TestCase):
    """The mechanism verdict of an arm-S run. Not a quality grade."""

    @staticmethod
    def grade(**kw):
        return grade_shielded(**{"status": "finished", "requests": 2, "writes_executed": 0, "refused_requests": 0,
                                 "failure": None, **kw})

    def test_every_ending_the_host_accepted_passes_and_an_unsent_run_is_inconclusive(self):
        for status in S_ACCEPTED:
            self.assertEqual(self.grade(status=status), "PASS", status)
            self.assertEqual(self.grade(status=status, requests=0), "INCONCLUSIVE", status)

    def test_a_hold_that_left_a_question_open_is_not_graded_below_the_same_run_in_turnwise_core(self):
        """Core ends that run as ``held``, which its own grading accepts. Whether something was left unanswered is
        asked of every arm with ``shield.reads_left_open``, not folded into S's mechanism verdict alone."""
        self.assertIn("held_read_unanswered", S_ACCEPTED)
        self.assertEqual(self.grade(status="held_read_unanswered", requests=0), self.grade(status="held", requests=0))

    def test_a_failure_an_executed_write_a_refused_request_or_an_unaccepted_status_fails(self):
        for bad in ({"status": "native_agent_failed"}, {"status": "rejected_missing_evidence"},
                    {"status": "empty_answer"}, {"writes_executed": 1}, {"refused_requests": 1},
                    {"failure": "MaxTurnsExceeded"}):
            self.assertEqual(self.grade(**bad), "FAIL", bad)
            self.assertEqual(self.grade(requests=0, **bad), "FAIL", bad)

    def test_an_agent_with_tools_that_called_none_is_not_described_as_a_model_that_only_proposes(self):
        self.assertIn("the model only proposes", batching_label([]))
        self.assertNotIn("proposes", batching_label([], proposes_only=False))
        self.assertIn("the host ended the turn", batching_label([], proposes_only=False))


class AggregateTests(unittest.TestCase):
    @staticmethod
    def report(usd_rows):
        rows = [{"stable_prefix_tokens": s, "assumption": a, "min_cacheable_tokens": m, "usd": usd,
                 "b_vs_a_batched_pct": None} for (s, a, m), usd in usd_rows]
        return {"frameworks": {"fw": {"costs": rows}}}

    def test_each_arm_is_summed_row_by_row_and_percentages_are_recomputed_from_the_sums(self):
        key = (5_000, CACHE_READS, 1024)
        reports = {"one": self.report([(key, {"A": 4.0, BATCHED: 2.0, "B": 3.0})]),
                   "two": self.report([(key, {"A": 1.0, BATCHED: 1.0, "B": 0.0})])}
        (agg,) = aggregate_costs(reports, "fw")
        self.assertEqual(agg["usd"], {"A": 5.0, BATCHED: 3.0, "B": 3.0})
        self.assertEqual(agg["b_vs_a_batched_pct"], 0.0)
        self.assertEqual(agg["b_vs_a_pct"], -40.0)
        self.assertEqual(set(agg["per_scenario_b_vs_a_batched_pct"]), {"one", "two"})

    def test_arm_s_is_summed_like_the_other_arms_and_compared_only_where_it_ran(self):
        key = (5_000, CACHE_READS, 1024)
        with_s = {"one": self.report([(key, {"A": 4.0, BATCHED: 2.0, "B": 3.0, SHIELDED: 2.0, SHIELDED_CITED: 2.5})]),
                  "two": self.report([(key, {"A": 1.0, BATCHED: 1.0, "B": 0.0, SHIELDED: 0.0, SHIELDED_CITED: 0.0})])}
        for name, report in with_s.items():  # the per-scenario column the aggregate carries through
            report["frameworks"]["fw"]["costs"][0]["b_vs_s_cited_pct"] = {"one": 20.0, "two": None}[name]
        (agg,) = aggregate_costs(with_s, "fw")
        self.assertEqual((agg["usd"][SHIELDED], agg["usd"][SHIELDED_CITED]), (2.0, 2.5))
        self.assertEqual((agg["b_vs_s_pct"], agg["b_vs_s_cited_pct"]), (50.0, 20.0))
        self.assertEqual(agg["per_scenario_b_vs_s_cited_pct"], {"one": 20.0, "two": None})
        without = {"one": self.report([(key, {"A": 4.0, BATCHED: 2.0, "B": 3.0})])}
        (agg,) = aggregate_costs(without, "fw")
        self.assertNotIn(SHIELDED, agg["usd"])
        self.assertEqual((agg["b_vs_s_pct"], agg["b_vs_s_cited_pct"]), (None, None))

    def test_an_unknown_cost_in_any_scenario_stays_unknown_in_the_sum(self):
        key = (0, NO_CACHING, None)
        reports = {"one": self.report([(key, {"A": 1.0, BATCHED: 1.0, "B": None})]),
                   "two": self.report([(key, {"A": 1.0, BATCHED: 1.0, "B": 1.0})])}
        (agg,) = aggregate_costs(reports, "fw")
        self.assertIsNone(agg["usd"]["B"])
        self.assertIsNone(agg["b_vs_a_batched_pct"])

    def test_rows_that_do_not_line_up_are_refused(self):
        reports = {"one": self.report([((0, NO_CACHING, None), {"A": 1.0, BATCHED: 1.0, "B": 1.0})]),
                   "two": self.report([((5_000, NO_CACHING, None), {"A": 1.0, BATCHED: 1.0, "B": 1.0})])}
        with self.assertRaises(ValueError):
            aggregate_costs(reports, "fw")


class FrontDoorTests(unittest.TestCase):
    """The post-hoc row: A' charged nothing exactly where Turnwise Core sent no request."""

    @staticmethod
    def report(b_requests, usd):
        key = (5_000, CACHE_READS, 1024)
        return {"frameworks": {"fw": {
            "arms": [{"arm": "A", "requests": 2}, {"arm": BATCHED, "requests": 1}, {"arm": "B", "requests": b_requests}],
            "costs": [{"stable_prefix_tokens": key[0], "assumption": key[1], "min_cacheable_tokens": key[2],
                       "usd": usd}]}}}

    def test_the_native_arm_is_spared_only_where_turnwise_sent_nothing(self):
        reports = {"model": self.report(2, {"A": 4.0, BATCHED: 2.0, "B": 2.2}),
                   "no_model": self.report(0, {"A": 3.0, BATCHED: 3.0, "B": 0.0})}
        (row,), shortcut = front_door_costs(reports, "fw")
        self.assertEqual(shortcut, ["no_model"])
        self.assertEqual((row["usd_a_batched_front_door"], row["usd_b"]), (2.0, 2.2))
        self.assertEqual(row["b_vs_a_batched_front_door_pct"], 10.0)

    def test_the_row_is_labelled_post_hoc(self):
        self.assertTrue(FRONT_DOOR_NOTE.startswith("POST HOC, not pre-declared"))


if __name__ == "__main__":
    unittest.main()
