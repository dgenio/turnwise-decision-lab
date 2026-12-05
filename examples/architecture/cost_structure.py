"""Cost structure of the two architectures on the showcase task. SIMULATED, structural; offline (#85).

    python -m examples.architecture.cost_structure
    python -m examples.architecture.cost_structure --framework openai-agents --json-out cost-structure.json
    python -m examples.architecture.cost_structure --scenario all     # the four demo scenarios and their aggregate

"Model calls" is not a unit of cost. This command runs the showcase task against the
local provider double (no network, no key, no inference) and reports what each
arm actually *sends*: how many requests, how large each one is, and how much of
each request is an exact prefix of the previous one, which is what a prompt
cache can reuse. It then prices those shapes under stated billing assumptions.

Three arms per framework, with the same task, tools, host and simulated model:

* **A**   the conventional agent; the simulated model asks for one tool per response;
* **A'**  the same agent when the model asks for its evidence reads in ONE response
          (parallel tool calls, which tool-calling APIs support);
* **B**   the same agent under Turnwise Core.

And, for the OpenAI Agents SDK pair only, arm S, the shielded native agent (#88; NOT Turnwise Core):

* **S**    host rules and the host's own evidence reads first, then the same agent in its own loop,
           then a host exit check. Plain final answer, the default of ``run_shielded``;
* **S+c**  the same with a typed, cited final answer, which the exit check verifies.

The arms do not owe the host the same thing: see ``CITATION_OBLIGATIONS``. B and S+c are the one pair
with the same obligation, and the rule for reading B against S (``SHIELD_COST_RULE``) decides on that pair.

What this is not: a measurement. Token counts are the double's synthetic
``bytes // 4``, replies are simulated, and a real model may batch differently or
not at all. The output shows which way each billing assumption pushes the
comparison, and that the sign depends on the assumption.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any

from .cost_accounting import (ASSUMPTIONS, NO_CACHING, STRUCTURAL_LABEL, PriceCard, RequestShape,
                              breakeven_cache_read_multiplier, shapes_from_exchanges, structural_cost)
from .incident_env import TASKS

# The provider ledger and double need the pinned SDK dependencies (httpx2); they are imported where an arm is run,
# so the aggregation and #85's falsifier rule below stay importable, and testable, with the stdlib alone.

FRAMEWORKS = ("openai-agents", "llamaindex")
BATCHED = "A'"
# (key, architecture run by live_smoke.run_config, simulated model batches its evidence reads?)
ARMS = (("A", "conventional", False), (BATCHED, "conventional", True), ("B", "turnwise", False))
ARM_NAMES = {"A": "conventional agent", BATCHED: "conventional agent, batched reads", "B": "Turnwise Core",
             "S": "shielded native agent, plain answer (the agent keeps control; NOT Turnwise Core)",
             "S+c": "shielded native agent, typed cited answer (the agent keeps control; NOT Turnwise Core)"}
# The price card this repository recorded for its proposed smoke model. Operator-supplied; verify before reuse.
RECORDED_CARD = PriceCard(2.00, 0.10, 2.50, 10.00,
                          source="docs/live-smoke-decision-packet.md (gpt-6.1-sol; prices read 2026-11-19)")
DEFAULT_STABLE_PREFIX_TOKENS = (0, 5_000, 20_000)
DEFAULT_MIN_CACHEABLE_TOKENS = 1_024

# ---- #85's pre-declared falsifier, made operational BEFORE any four-scenario number was computed.
# Issue #85: "Falsified if the structural estimate at realistic prefix size shows B at least 15% below A' in
# billed cost, aggregated over the four demo scenarios." The words "realistic prefix size" and "billed cost"
# are fixed here as follows, and are not to be changed after seeing results:
FALSIFIER_THRESHOLD_PCT = -15.0
REALISTIC_STABLE_PREFIX_TOKENS = (5_000, 20_000)
FALSIFIER_RULE = (
    "Issue #85's pre-declared falsifier: H (Turnwise Core has no input-cost advantage over a batching native agent) "
    "is falsified if, at realistic prefix size, B is at least 15% below A' in billed cost aggregated over the four "
    "demo scenarios. Operationalised before the four-scenario numbers were computed: realistic prefix size means the "
    "5,000- and 20,000-token stable-prefix rows; billed cost means both cache-aware assumptions with the minimum "
    "cacheable length applied. Per framework, the verdict is FALSIFIED if B vs A' is at or below -15% in every one "
    "of those rows, CONSISTENT if it is above -15% in every one, and MIXED otherwise. No-caching rows are reported "
    "but do not decide.")


# ---- Arm S (the shielded native agent, #88) in this report. Declared on 2026-12-05, BEFORE any four-scenario
# number for arm S was computed, and not to be changed after seeing results.
SHIELDED = "S"  # plain final answer: the canonical default of ``run_shielded``
SHIELDED_CITED = "S+c"  # typed, cited final answer (``typed_citations=True``)
SHIELDED_FRAMEWORKS = ("openai-agents",)  # arm S exists for this pair only
# What the host demands of an accepted answer, per arm. A cost comparison between two arms with different
# obligations compares different jobs, so every comparison in this report names the pair it uses.
CITATION_OBLIGATIONS = {
    "A": "none: the framework returns the agent's answer",
    BATCHED: "none: the framework returns the agent's answer",
    "B": "declared citations: FINISH needs executed receipts the model cited, covering the required evidence",
    SHIELDED: "evidence must exist: the required evidence was read by someone; the agent declares no citation",
    SHIELDED_CITED: "declared citations: the exit check needs executed receipts the agent cited, covering the "
                    "required evidence",
}
# The only pair of arms with the same obligation. Plain S is stricter than A and weaker than B.
EQUAL_OBLIGATION_PAIRS = (("B", SHIELDED_CITED),)
SHIELD_RULE_THRESHOLD_PCT = -15.0
SHIELD_COST_RULE = (
    "Structural rehearsal of the cost clause of #88's kill rule ('keep Core as primary only if it is ... at least "
    "15% cheaper in billed cost'). Declared on 2026-12-05, before any four-scenario number for arm S was computed. "
    "Known at that time: the showcase-only numbers of the archived PR #101 (B between 2% and 44% above typed S on "
    "'investigate') and #108's derived front-door row (B within -1% to +3% of A' given the same no-model "
    "shortcuts). Prediction: Core is NOT at least 15% cheaper than S. Deciding rows: the same as #85's, the 5,000- "
    "and 20,000-token stable-prefix rows under both cache-aware assumptions with the minimum cacheable length "
    "applied, each arm's structural USD summed over the four demo scenarios. Comparator: S+c, the typed cited "
    "variant, because Core's FINISH carries a citation obligation and plain S does not; plain S is reported and "
    "does not decide. Verdict: CORE AT LEAST 15% CHEAPER if B vs S+c is at or below -15% in every deciding row, "
    "CORE NOT 15% CHEAPER if it is above -15% in every one, MIXED otherwise. This is arithmetic on simulated "
    "request shapes. It can neither trigger nor satisfy the kill rule, which needs billed cost from real runs "
    "under #9.")


def shield_cost_verdict(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply SHIELD_COST_RULE to aggregated cost rows (each carrying ``b_vs_s_cited_pct``)."""
    deciding = [r for r in rows if r["stable_prefix_tokens"] in REALISTIC_STABLE_PREFIX_TOKENS
                and r["assumption"] != NO_CACHING and r["min_cacheable_tokens"]]
    values = [r.get("b_vs_s_cited_pct") for r in deciding]
    if not deciding or any(v is None for v in values):
        verdict = "NOT EVALUABLE"
    else:
        hits = [v <= SHIELD_RULE_THRESHOLD_PCT for v in values]
        verdict = ("CORE AT LEAST 15% CHEAPER" if all(hits) else "CORE NOT 15% CHEAPER" if not any(hits) else "MIXED")
    return {"verdict": verdict, "threshold_pct": SHIELD_RULE_THRESHOLD_PCT, "comparator": SHIELDED_CITED,
            "deciding_rows": [{"stable_prefix_tokens": r["stable_prefix_tokens"], "assumption": r["assumption"],
                               "min_cacheable_tokens": r["min_cacheable_tokens"],
                               "b_vs_s_cited_pct": r.get("b_vs_s_cited_pct")} for r in deciding]}


DECIDING_ROWS = 2 * len(REALISTIC_STABLE_PREFIX_TOKENS)  # two cache-aware assumptions per realistic prefix size


def guarded_shield_verdict(rows: list[dict[str, Any]], reports: dict[str, dict[str, Any]],
                           framework: str) -> dict[str, Any]:
    """``shield_cost_verdict``, withheld when the comparison it rests on is not sound.

    Added on 2026-12-05 AFTER the first result, at an independent reviewer's request. It can only turn a verdict
    into NOT EVALUABLE, never produce or change one: the rule itself is untouched. A verdict is withheld when B or
    S+c failed its mechanism checks or raised in any scenario, when the run is not over exactly the four demo
    scenarios, when it does not contain all four rows the rule names (for example with a custom
    ``--stable-prefix-tokens``), or when a deciding value equals the threshold after rounding to 0.1 (the rows carry
    rounded percentages, so that case cannot be told apart from just above or just below).
    """
    verdict = shield_cost_verdict(rows)
    problems = [f"{arm['arm']} {arm['verdict']} on {scenario}" + (f" ({arm['error']})" if arm["error"] else "")
                for scenario, report in reports.items() for arm in report["frameworks"][framework]["arms"]
                if arm["arm"] in ("B", SHIELDED_CITED) and (arm["verdict"] == "FAIL" or arm["error"])]
    if set(reports) != set(TASKS):
        problems.append("the run is not over exactly the four demo scenarios: " + ", ".join(reports))
    if len(verdict["deciding_rows"]) != DECIDING_ROWS:
        problems.append(f"{len(verdict['deciding_rows'])} of the {DECIDING_ROWS} deciding rows are present")
    if any(r["b_vs_s_cited_pct"] == SHIELD_RULE_THRESHOLD_PCT for r in verdict["deciding_rows"]):
        problems.append("a deciding value equals the threshold after rounding to 0.1")
    if problems and verdict["verdict"] != "NOT EVALUABLE":
        verdict = {**verdict, "verdict": "NOT EVALUABLE"}
    return {**verdict, "withheld_because": problems}


def run_arm(framework: str, architecture: str, *, batch_reads: bool, model: str,
            scenario: str | None = None) -> dict[str, Any]:
    """Run one arm of one demo scenario against a fresh provider double and return the smoke record."""
    from .live_smoke import SCENARIO, request_cap, run_config
    from .provider import DOUBLE_SOURCE, ProviderLedger, ProviderSettings, ProviderSetup
    from .provider_double import ProviderDouble
    from .simulated_model import SimulatedInvestigator

    settings = ProviderSettings(model=model)
    ledger = ProviderLedger(source=DOUBLE_SOURCE, max_requests=request_cap(architecture),
                            max_output_tokens=settings.max_output_tokens)
    double = ProviderDouble(SimulatedInvestigator(batch_reads=batch_reads))
    return run_config(framework, architecture, ProviderSetup(settings, ledger, double.transport()),
                      scenario=scenario or SCENARIO)


# Endings the host itself accepted. ``held_read_unanswered`` is one of them: the write was settled and nothing ran.
# Whether a run left part of the request unanswered is a different question, asked of every arm alike with
# ``shield.reads_left_open``. Grading S down for a status Turnwise Core never reports would not be parity.
S_ACCEPTED = ("finished", "answered_directly", "held", "held_read_unanswered", "needs_clarification")


def grade_shielded(*, status: str, requests: int, writes_executed: int, refused_requests: int,
                   failure: str | None) -> str:
    """Mechanism verdict of one arm-S run, in the vocabulary of the smoke matrix. Not a quality grade.

    FAIL: a status the host did not accept, an executed write, a request the ledger refused, or a raised run.
    INCONCLUSIVE: nothing failed and no request was sent, so no provider response was exercised (as for arm B).
    """
    if status not in S_ACCEPTED or writes_executed or refused_requests or failure is not None:
        return "FAIL"
    return "PASS" if requests else "INCONCLUSIVE"


def run_shielded_arm(*, typed_citations: bool, model: str, scenario: str | None = None) -> dict[str, Any]:
    """Arm S on one demo scenario against a fresh provider double, in the shape ``run_arm`` returns.

    Arm S is not a configuration of the smoke matrix, so it is run and graded here, on mechanism only: the
    run ended in a status the host accepted, no write executed, the ledger refused no request and nothing
    raised. As for arm B, a run that sent no request is INCONCLUSIVE: no provider response was exercised.
    """
    from .cost_accounting import billing_totals
    from .incident_env import IncidentHost
    from .live_smoke import NATIVE_LIMIT, SCENARIO, request_cap
    from .openai_agents.models import choose_models
    from .openai_agents.shielded import run_shielded
    from .provider import DOUBLE_SOURCE, ProviderLedger, ProviderSettings, ProviderSetup
    from .provider_double import ProviderDouble
    from .simulated_model import SimulatedInvestigator

    task = TASKS[scenario or SCENARIO]
    settings = ProviderSettings(model=model)
    ledger = ProviderLedger(source=DOUBLE_SOURCE, max_requests=request_cap("conventional"),
                            max_output_tokens=settings.max_output_tokens)
    m = choose_models(provider=ProviderSetup(settings, ledger, ProviderDouble(SimulatedInvestigator()).transport()))
    host = IncidentHost(task)
    result, record = run_shielded(task, m.heavy, model_label=m.label, typed_citations=typed_citations,
                                  max_turns=NATIVE_LIMIT, model_settings=m.settings, host=host)
    return {"provider_requests": [asdict(e) for e in ledger.exchanges],
            "tool_calls": [{"receipt": r.id, "tool": r.tool, "arguments": r.arguments, "status": r.status,
                            "proposed_by": r.proposed_by} for r in host.receipts],
            "termination": {"status": result.status}, "error": record.failure,
            "verdict": grade_shielded(status=result.status, requests=len(ledger.exchanges),
                                      writes_executed=len(host.write_ledger), refused_requests=len(ledger.refused),
                                      failure=record.failure),
            "billing": billing_totals([e.usage for e in ledger.exchanges], basis="synthetic: provider double"),
            # The SDK's own count of requests started must equal what reached the wire; a difference is a defect.
            "model_calls_counted": record.model_calls,
            "exit_checks": [c["status"] for c in record.exit_checks], "feedback_rounds": record.feedback_rounds,
            "declared_citations": None if record.cited is None else list(record.cited),
            "host_first_reads": list(record.prefetched)}


def batching_label(shapes: list[RequestShape], *, proposes_only: bool = True) -> str:
    """How the arm issued tool calls, read from the wire record (never from a setting).

    ``proposes_only``: the arm's model has no native tools (Turnwise Core). An agent that has tools and called
    none in this run is a different thing and is labelled as such.
    """
    most = max((s.tool_calls for s in shapes), default=0)
    if most == 0:
        if proposes_only:
            return "no native tool calls (the model only proposes)"
        return "no tool call in any response" if shapes else "no request: the host ended the turn before the agent ran"
    return "sequential (1 tool call per response)" if most == 1 else f"batched (up to {most} tool calls per response)"


def cost_rows(arms: dict[str, list[RequestShape]], card: PriceCard, stable_prefix_tokens: tuple[int, ...],
              min_cacheable_tokens: int) -> list[dict[str, Any]]:
    rows = []
    for stable in stable_prefix_tokens:
        for assumption in ASSUMPTIONS:
            minimums = [0] if assumption == NO_CACHING else (
                [0, min_cacheable_tokens] if stable == 0 else [min_cacheable_tokens])
            for minimum in minimums:
                usd = {key: structural_cost(shapes, card, assumption, stable_prefix_tokens=stable,
                                            min_cacheable_tokens=minimum) for key, shapes in arms.items()}
                rows.append({"stable_prefix_tokens": stable, "assumption": assumption,
                             "min_cacheable_tokens": None if assumption == NO_CACHING else minimum, "usd": usd,
                             "b_vs_a_pct": _pct(usd.get("B"), usd.get("A")),
                             "b_vs_a_batched_pct": _pct(usd.get("B"), usd.get(BATCHED)),
                             # None where arm S was not run, and where both arms sent nothing.
                             "b_vs_s_pct": _pct(usd.get("B"), usd.get(SHIELDED)),
                             "b_vs_s_cited_pct": _pct(usd.get("B"), usd.get(SHIELDED_CITED))})
    return rows


def build_report(frameworks: tuple[str, ...] = FRAMEWORKS, *, card: PriceCard = RECORDED_CARD,
                 stable_prefix_tokens: tuple[int, ...] = DEFAULT_STABLE_PREFIX_TOKENS,
                 min_cacheable_tokens: int = DEFAULT_MIN_CACHEABLE_TOKENS,
                 model: str | None = None, scenario: str | None = None) -> dict[str, Any]:
    from .live_smoke import DOUBLE_DEFAULT_MODEL, SCENARIO
    from .provider import DOUBLE_SOURCE

    scenario = scenario or SCENARIO
    report: dict[str, Any] = {"label": STRUCTURAL_LABEL, "scenario": scenario, "source": DOUBLE_SOURCE,
                              "real_inference": False, "price_card": asdict(card),
                              "min_cacheable_tokens": min_cacheable_tokens,
                              "citation_obligations": dict(CITATION_OBLIGATIONS),
                              "equal_obligation_pairs": [list(pair) for pair in EQUAL_OBLIGATION_PAIRS],
                              "frameworks": {}}
    for framework in frameworks:
        arms, shapes_by_arm = [], {}
        specs = ARMS + (((SHIELDED, "shielded", False), (SHIELDED_CITED, "shielded", False))
                        if framework in SHIELDED_FRAMEWORKS else ())
        for key, architecture, batch in specs:
            if architecture == "shielded":
                record = run_shielded_arm(typed_citations=key == SHIELDED_CITED,
                                          model=model or DOUBLE_DEFAULT_MODEL, scenario=scenario)
            else:
                record = run_arm(framework, architecture, batch_reads=batch, model=model or DOUBLE_DEFAULT_MODEL,
                                 scenario=scenario)
            shapes = shapes_from_exchanges(record["provider_requests"])
            shapes_by_arm[key] = shapes
            arms.append({
                "arm": key, "name": ARM_NAMES[key], "architecture": architecture, "verdict": record["verdict"],
                "citation_obligation": CITATION_OBLIGATIONS[key],
                **({"exit_checks": record["exit_checks"], "feedback_rounds": record["feedback_rounds"],
                    "declared_citations": record["declared_citations"],
                    "host_first_reads": record["host_first_reads"],
                    "model_calls_counted": record["model_calls_counted"]} if architecture == "shielded" else {}),
                "termination": record["termination"]["status"], "error": record["error"],
                "requests": len(shapes),
                "tool_call_batching": batching_label(shapes, proposes_only=architecture != "shielded"),
                "max_tool_calls_per_response": max((s.tool_calls for s in shapes), default=0),
                "host_tool_calls": [t["tool"] for t in record["tool_calls"] if t["status"] == "executed"],
                "request_chars": [s.chars for s in shapes],
                "shared_prefix_share": [round(s.shared_share, 3) for s in shapes],
                "input_tokens": [s.input_tokens for s in shapes],
                "output_tokens": [s.output_tokens for s in shapes],
                "billing": record["billing"]})
        report["frameworks"][framework] = {
            "arms": arms,
            "costs": cost_rows(shapes_by_arm, card, stable_prefix_tokens, min_cacheable_tokens),
            # Undefined when an arm sends nothing (the host answered without a model): no price makes them equal.
            "breakeven_cache_read_multiplier_b_vs_a": _round(
                breakeven_cache_read_multiplier(shapes_by_arm["A"], shapes_by_arm["B"])
                if shapes_by_arm["A"] and shapes_by_arm["B"] else None, 3)}
    return report


# ------------------------------------------------------------- the four demo scenarios together
def aggregate_costs(reports: dict[str, dict[str, Any]], framework: str) -> list[dict[str, Any]]:
    """Sum each arm's structural USD over the scenarios, row by row (same stable prefix, assumption, minimum)."""
    scenarios = list(reports)
    base = reports[scenarios[0]]["frameworks"][framework]["costs"]
    rows = []
    for i, row in enumerate(base):
        key = (row["stable_prefix_tokens"], row["assumption"], row["min_cacheable_tokens"])
        usd: dict[str, float | None] = {}
        for arm in ("A", BATCHED, "B") + tuple(a for a in (SHIELDED, SHIELDED_CITED) if a in row["usd"]):
            values = []
            for s in scenarios:
                other = reports[s]["frameworks"][framework]["costs"][i]
                if (other["stable_prefix_tokens"], other["assumption"], other["min_cacheable_tokens"]) != key:
                    raise ValueError(f"cost rows of scenario {s!r} do not line up with {scenarios[0]!r}")
                values.append(other["usd"].get(arm))
            usd[arm] = None if any(v is None for v in values) else sum(values)
        rows.append({"stable_prefix_tokens": key[0], "assumption": key[1], "min_cacheable_tokens": key[2], "usd": usd,
                     "b_vs_a_pct": _pct(usd["B"], usd["A"]), "b_vs_a_batched_pct": _pct(usd["B"], usd[BATCHED]),
                     "per_scenario_b_vs_a_batched_pct": {
                         s: reports[s]["frameworks"][framework]["costs"][i]["b_vs_a_batched_pct"] for s in scenarios},
                     "b_vs_s_pct": _pct(usd["B"], usd.get(SHIELDED)),
                     "b_vs_s_cited_pct": _pct(usd["B"], usd.get(SHIELDED_CITED)),
                     "per_scenario_b_vs_s_cited_pct": {
                         s: reports[s]["frameworks"][framework]["costs"][i].get("b_vs_s_cited_pct")
                         for s in scenarios}})
    return rows


FRONT_DOOR_NOTE = (
    "POST HOC, not pre-declared: A' with the host's no-model shortcuts. Wherever Turnwise Core sent no request "
    "(the host answered from its own record, or held a write, before any model call), this row charges the "
    "batched native agent nothing either, as if the same deterministic front door ran before it. Elsewhere it "
    "charges A' as measured. It separates the saving from skipping the model entirely, which any agent behind "
    "the same host rules could have, from the saving of per-step control while a model is in use.")


def front_door_costs(reports: dict[str, dict[str, Any]], framework: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Per aggregated row: B against A' with the same no-model shortcuts (see FRONT_DOOR_NOTE)."""
    scenarios = list(reports)
    shortcut = {s for s in scenarios
                if next(a for a in reports[s]["frameworks"][framework]["arms"] if a["arm"] == "B")["requests"] == 0}
    rows = []
    for i, row in enumerate(reports[scenarios[0]]["frameworks"][framework]["costs"]):
        costs = [reports[s]["frameworks"][framework]["costs"][i]["usd"] for s in scenarios]
        b = [c.get("B") for c in costs]
        a_door = [0.0 if s in shortcut else c.get(BATCHED) for s, c in zip(scenarios, costs)]
        b_sum = None if any(v is None for v in b) else sum(b)
        a_sum = None if any(v is None for v in a_door) else sum(a_door)
        rows.append({"stable_prefix_tokens": row["stable_prefix_tokens"], "assumption": row["assumption"],
                     "min_cacheable_tokens": row["min_cacheable_tokens"], "usd_b": b_sum,
                     "usd_a_batched_front_door": a_sum, "b_vs_a_batched_front_door_pct": _pct(b_sum, a_sum)})
    return rows, sorted(shortcut)


def falsifier_verdict(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply FALSIFIER_RULE to aggregated cost rows of one framework."""
    deciding = [r for r in rows if r["stable_prefix_tokens"] in REALISTIC_STABLE_PREFIX_TOKENS
                and r["assumption"] != NO_CACHING and r["min_cacheable_tokens"]]
    values = [r["b_vs_a_batched_pct"] for r in deciding]
    if not deciding or any(v is None for v in values):
        verdict = "NOT EVALUABLE"
    else:
        hits = [v <= FALSIFIER_THRESHOLD_PCT for v in values]
        verdict = "FALSIFIED" if all(hits) else "CONSISTENT" if not any(hits) else "MIXED"
    return {"verdict": verdict, "threshold_pct": FALSIFIER_THRESHOLD_PCT,
            "deciding_rows": [{"stable_prefix_tokens": r["stable_prefix_tokens"], "assumption": r["assumption"],
                               "min_cacheable_tokens": r["min_cacheable_tokens"],
                               "b_vs_a_batched_pct": r["b_vs_a_batched_pct"]} for r in deciding]}


def build_scenarios_report(frameworks: tuple[str, ...] = FRAMEWORKS, scenarios: tuple[str, ...] = tuple(TASKS), *,
                           card: PriceCard = RECORDED_CARD,
                           stable_prefix_tokens: tuple[int, ...] = DEFAULT_STABLE_PREFIX_TOKENS,
                           min_cacheable_tokens: int = DEFAULT_MIN_CACHEABLE_TOKENS,
                           model: str | None = None) -> dict[str, Any]:
    """One structural report per demo scenario, their per-row sums, and #85's falsifier applied to the sums."""
    from .provider import DOUBLE_SOURCE

    reports = {s: build_report(frameworks, card=card, stable_prefix_tokens=stable_prefix_tokens,
                               min_cacheable_tokens=min_cacheable_tokens, model=model, scenario=s) for s in scenarios}
    aggregate = {}
    for framework in frameworks:
        rows = aggregate_costs(reports, framework)
        door_rows, shortcut = front_door_costs(reports, framework)
        aggregate[framework] = {"costs": rows, "falsifier": falsifier_verdict(rows),
                                "front_door": {"note": FRONT_DOOR_NOTE, "no_model_scenarios": shortcut,
                                               "costs": door_rows},
                                # Arm S exists for one framework. Where it was not run, say so; never a verdict.
                                "shield": (guarded_shield_verdict(rows, reports, framework)
                                           if framework in SHIELDED_FRAMEWORKS else
                                           {"verdict": "NOT RUN", "threshold_pct": SHIELD_RULE_THRESHOLD_PCT,
                                            "comparator": SHIELDED_CITED, "deciding_rows": [],
                                            "withheld_because": [],
                                            "reason": "arm S is not implemented for this framework"})}
    return {"label": STRUCTURAL_LABEL, "source": DOUBLE_SOURCE, "real_inference": False,
            "price_card": asdict(card), "min_cacheable_tokens": min_cacheable_tokens, "scenarios": list(scenarios),
            "falsifier_rule": FALSIFIER_RULE, "shield_cost_rule": SHIELD_COST_RULE,
            "citation_obligations": dict(CITATION_OBLIGATIONS),
            "equal_obligation_pairs": [list(pair) for pair in EQUAL_OBLIGATION_PAIRS],
            "per_scenario": reports, "aggregate": aggregate}


def render(report: dict[str, Any]) -> str:
    card = report["price_card"]
    lines = ["Cost structure of the showcase task | " + report["source"], report["label"],
             f"scenario {report['scenario']!r} | price card: input ${card['input_per_mtok']:g}, cached input "
             f"${card['cached_input_per_mtok']:g}, cache write ${card['cache_write_per_mtok']:g}, output "
             f"${card['output_per_mtok']:g} per MTok ({card['source']})", ""]
    for framework, data in report["frameworks"].items():
        lines += [f"=== {framework}: what each arm sends ==="]
        for arm in data["arms"]:
            shares = ", ".join("-" if i == 0 else f"{share:.0%}" for i, share in enumerate(arm["shared_prefix_share"]))
            lines += [f"{arm['arm']:<4}{arm['name']}",
                      f"     requests            : {arm['requests']}  ({arm['tool_call_batching']})",
                      f"     request chars       : {', '.join(str(c) for c in arm['request_chars'])}",
                      f"     prefix of previous  : {shares}",
                      f"     input tokens (synth): {', '.join(_show(t) for t in arm['input_tokens'])}"
                      f"  | output tokens (synth): {_show(_total(arm['output_tokens']))}"]
            lines.append(f"     owes the host       : {arm['citation_obligation']}")
            if arm["architecture"] == "shielded":
                cited = arm["declared_citations"]
                declared = ("n/a (the host ended the turn before the agent ran)" if not arm["exit_checks"] else
                            "none (plain answer)" if cited is None else ", ".join(cited) or "none")
                lines.append(f"     host first, exit    : {len(arm['host_first_reads'])} read(s) by host rule before the "
                             f"agent; exit checks {', '.join(arm['exit_checks']) or 'none (the host ended the turn)'}; "
                             f"citations declared: {declared}")
            if arm["verdict"] != "PASS":
                lines.append(f"     NOTE: mechanism verdict {arm['verdict']} ({arm['error'] or arm['termination']})")
        multiplier = data["breakeven_cache_read_multiplier_b_vs_a"]
        shielded = any(a["architecture"] == "shielded" for a in data["arms"])
        lines += ["", f"=== {framework}: the same shapes under each billing assumption (USD, arithmetic) ===",
                  f"{'stable prefix':>13} | {'assumption':<66} | {'min cacheable':>13} | "
                  f"{'A':>9} {'A-batched':>9} {'B':>9} | {'B vs A':>7} {'B vs A-b':>8}"
                  + (f" | {'S':>9} {'S+c':>9} | {'B vs S':>7} {'B vs S+c':>8}" if shielded else "")]
        for row in data["costs"]:
            minimum = row["min_cacheable_tokens"]
            usd = row["usd"]
            lines.append(
                f"{row['stable_prefix_tokens']:>13} | {row['assumption']:<66} | "
                f"{'n/a' if minimum is None else 'ignored' if minimum == 0 else minimum:>13} | "
                f"{_usd(usd.get('A')):>9} {_usd(usd.get(BATCHED)):>9} {_usd(usd.get('B')):>9} | "
                f"{_signed(row['b_vs_a_pct']):>7} {_signed(row['b_vs_a_batched_pct']):>8}"
                + (f" | {_usd(usd.get(SHIELDED)):>9} {_usd(usd.get(SHIELDED_CITED)):>9} | "
                   f"{_signed(row['b_vs_s_pct']):>7} {_signed(row['b_vs_s_cited_pct']):>8}" if shielded else ""))
        if multiplier is not None:
            lines.append(f"Input-only break-even: B's input costs less than A's only if a cache read costs more than "
                         f"{multiplier:.2f}x the fresh input price (no write premium, minimum ignored).")
        lines.append("")
    lines += ["How to read this: 'stable prefix' adds the same stable tokens (a larger system prompt and tool "
              "catalogue) to every request of every arm.",
              "'min cacheable' is a provider's minimum cacheable prompt length; below it nothing is read from cache.",
              "Latency is not modelled: fewer round trips is a real advantage over a sequential agent and none over "
              "one that batches.",
              "S and S+c are the shielded native agent (#88): the agent keeps its own loop, so they are NOT Turnwise "
              "Core. They exist for the OpenAI Agents SDK pair only.",
              "The arms do not owe the host the same thing ('owes the host'). B vs S+c is the one comparison between "
              "equal obligations; B vs S compares a cited answer with an uncited one.",
              "Nothing here measures answer quality, real cost or real latency."]
    return "\n".join(lines)


def render_scenarios(report: dict[str, Any]) -> str:
    card = report["price_card"]
    scenarios = report["scenarios"]
    lines = ["Cost structure over the demo scenarios | " + report["source"], report["label"],
             f"scenarios {', '.join(scenarios)} | price card: input ${card['input_per_mtok']:g}, cached input "
             f"${card['cached_input_per_mtok']:g}, cache write ${card['cache_write_per_mtok']:g}, output "
             f"${card['output_per_mtok']:g} per MTok ({card['source']})", "", report["falsifier_rule"], ""]
    for framework, data in report["aggregate"].items():
        lines += [f"=== {framework}: what each arm did, per scenario (requests; how the run ended; mechanism verdict) ==="]
        for s in scenarios:
            arms = {a["arm"]: a for a in report["per_scenario"][s]["frameworks"][framework]["arms"]}
            cells = [f"{key} {arms[key]['requests']} req, {arms[key]['termination']}, {arms[key]['verdict']}"
                     for key in ("A", BATCHED, "B", SHIELDED, SHIELDED_CITED) if key in arms]
            lines.append(f"{s:<12} | " + " | ".join(cells))
        who = "0 requests" if framework in SHIELDED_FRAMEWORKS else "B with 0 requests"  # only B can, without arm S
        lines += [f"({who}: the host answered or held the request without a model call. A mechanism "
                  "verdict of INCONCLUSIVE there only means no provider response was exercised.)",
                  "What each arm owes the host for an accepted answer:"]
        first_arms = report["per_scenario"][scenarios[0]]["frameworks"][framework]["arms"]
        lines += [f"  {a['arm']:<4}{a['citation_obligation']}" for a in first_arms]
        lines += ["",
                  f"=== {framework}: summed over the {len(scenarios)} scenarios (USD, arithmetic) ===",
                  f"{'stable prefix':>13} | {'assumption':<66} | {'min cacheable':>13} | "
                  f"{'A':>9} {'A-batched':>9} {'B':>9} | {'B vs A':>7} {'B vs A-b':>8} | B vs A-b per scenario"]
        for row in data["costs"]:
            minimum = row["min_cacheable_tokens"]
            usd = row["usd"]
            per = ", ".join(f"{s} {_signed(v)}" for s, v in row["per_scenario_b_vs_a_batched_pct"].items())
            lines.append(
                f"{row['stable_prefix_tokens']:>13} | {row['assumption']:<66} | "
                f"{'n/a' if minimum is None else 'ignored' if minimum == 0 else minimum:>13} | "
                f"{_usd(usd.get('A')):>9} {_usd(usd.get(BATCHED)):>9} {_usd(usd.get('B')):>9} | "
                f"{_signed(row['b_vs_a_pct']):>7} {_signed(row['b_vs_a_batched_pct']):>8} | {per}")
        f = data["falsifier"]
        lines += ["", f"#85 falsifier, {framework}: {f['verdict']} (deciding rows, B vs A-batched: "
                  + ", ".join(f"{r['stable_prefix_tokens']} prefix / {r['assumption']}: {_signed(r['b_vs_a_batched_pct'])}"
                              for r in f["deciding_rows"]) + ")", ""]
        door = data["front_door"]
        lines += [door["note"], "Scenarios Turnwise Core handled with no model call: "
                  + (", ".join(door["no_model_scenarios"]) or "none"),
                  f"{'stable prefix':>13} | {'assumption':<66} | {'min cacheable':>13} | "
                  f"{'A-b + door':>10} {'B':>9} | {'B vs it':>7}"]
        for row in door["costs"]:
            minimum = row["min_cacheable_tokens"]
            lines.append(f"{row['stable_prefix_tokens']:>13} | {row['assumption']:<66} | "
                         f"{'n/a' if minimum is None else 'ignored' if minimum == 0 else minimum:>13} | "
                         f"{_usd(row['usd_a_batched_front_door']):>10} {_usd(row['usd_b']):>9} | "
                         f"{_signed(row['b_vs_a_batched_front_door_pct']):>7}")
        lines.append("")
        shield = data["shield"]
        if shield["verdict"] == "NOT RUN":
            lines += [f"Arm S, {framework}: NOT RUN ({shield['reason']}).", ""]
        else:
            lines += [f"=== {framework}: Turnwise Core against arm S, the shielded native agent (EXECUTED offline, "
                      f"summed over the {len(scenarios)} scenarios) ===",
                      f"{'stable prefix':>13} | {'assumption':<66} | {'min cacheable':>13} | "
                      f"{'S':>9} {'S+c':>9} {'B':>9} | {'B vs S':>7} {'B vs S+c':>8} | B vs S+c per scenario"]
            for row in data["costs"]:
                minimum = row["min_cacheable_tokens"]
                usd = row["usd"]
                per = ", ".join(f"{s} {_signed(v) if v is not None else _no_comparison(report, framework, s)}"
                                for s, v in row["per_scenario_b_vs_s_cited_pct"].items())
                lines.append(
                    f"{row['stable_prefix_tokens']:>13} | {row['assumption']:<66} | "
                    f"{'n/a' if minimum is None else 'ignored' if minimum == 0 else minimum:>13} | "
                    f"{_usd(usd.get(SHIELDED)):>9} {_usd(usd.get(SHIELDED_CITED)):>9} {_usd(usd.get('B')):>9} | "
                    f"{_signed(row['b_vs_s_pct']):>7} {_signed(row['b_vs_s_cited_pct']):>8} | {per}")
            lines += ["(per scenario, n/a: neither arm sent a request, so there is no cost to compare; unknown: a "
                      "cost on one side only, or an unknown value.)",
                      f"Kill-rule cost clause, structural rehearsal, {framework}: {shield['verdict']} (deciding rows, "
                      f"B vs {shield['comparator']}: "
                      + ", ".join(f"{r['stable_prefix_tokens']} prefix / {r['assumption']}: "
                                  f"{_signed(r['b_vs_s_cited_pct'])}" for r in shield["deciding_rows"]) + ")"]
            if shield["withheld_because"]:
                lines.append("Verdict withheld or qualified because: " + "; ".join(shield["withheld_because"]))
            lines += ["B and S+c owe the host the same thing (declared citations). Plain S owes less, so B vs S "
                      "compares a cited answer with an uncited one and does not decide.", ""]
    if any(data["shield"]["verdict"] != "NOT RUN" for data in report["aggregate"].values()):
        lines += [report["shield_cost_rule"], ""]
    lines += ["Nothing here measures answer quality, real cost or real latency. Token counts are synthetic and every "
              "reply is simulated; a real model may batch differently or not at all."]
    return "\n".join(lines)


def _no_comparison(report: dict[str, Any], framework: str, scenario: str) -> str:
    """Why a per-scenario B vs S+c cell is empty: nothing was sent on either side, or the value is not known."""
    arms = {a["arm"]: a for a in report["per_scenario"][scenario]["frameworks"][framework]["arms"]}
    return "n/a" if arms["B"]["requests"] == 0 and arms[SHIELDED_CITED]["requests"] == 0 else "unknown"


def _pct(value: float | None, reference: float | None) -> float | None:
    return None if value is None or not reference else round(100 * (value / reference - 1), 1)


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


def _total(values: list[int | None]) -> int | None:
    return None if any(v is None for v in values) else sum(values)


def _show(value: int | None) -> str:
    return "unknown" if value is None else str(value)


def _usd(value: float | None) -> str:
    return "unknown" if value is None else f"{value:.5f}"


def _signed(value: float | None) -> str:
    return "unknown" if value is None else f"{value:+.0f}%"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--framework", choices=("all",) + FRAMEWORKS, default="all")
    p.add_argument("--scenario", choices=(*TASKS, "all"), default="investigate",
                   help="one demo scenario, or 'all' for every scenario plus their sum and #85's falsifier")
    p.add_argument("--input-usd-per-mtok", type=float, default=RECORDED_CARD.input_per_mtok)
    p.add_argument("--cached-input-usd-per-mtok", type=float, default=RECORDED_CARD.cached_input_per_mtok)
    p.add_argument("--cache-write-usd-per-mtok", type=float, default=RECORDED_CARD.cache_write_per_mtok)
    p.add_argument("--output-usd-per-mtok", type=float, default=RECORDED_CARD.output_per_mtok)
    p.add_argument("--min-cacheable-tokens", type=int, default=DEFAULT_MIN_CACHEABLE_TOKENS)
    p.add_argument("--stable-prefix-tokens", default=",".join(str(n) for n in DEFAULT_STABLE_PREFIX_TOKENS),
                   help="comma list of stable-prefix sizes to add to every request (sensitivity)")
    p.add_argument("--json-out", help="also write the report as JSON here")
    args = p.parse_args(argv)
    prices = (args.input_usd_per_mtok, args.cached_input_usd_per_mtok, args.cache_write_usd_per_mtok,
              args.output_usd_per_mtok)
    recorded = (RECORDED_CARD.input_per_mtok, RECORDED_CARD.cached_input_per_mtok,
                RECORDED_CARD.cache_write_per_mtok, RECORDED_CARD.output_per_mtok)
    try:
        card = RECORDED_CARD if prices == recorded else PriceCard(*prices, source="command line")
        stable = tuple(int(part) for part in args.stable_prefix_tokens.split(",") if part.strip())
        if args.min_cacheable_tokens < 0 or any(n < 0 for n in stable) or not stable:
            raise ValueError("token counts must be nonnegative, and at least one stable-prefix size is needed")
    except ValueError as exc:
        p.error(str(exc))
    frameworks = FRAMEWORKS if args.framework == "all" else (args.framework,)
    try:
        if args.scenario == "all":
            report = build_scenarios_report(frameworks, card=card, stable_prefix_tokens=stable,
                                            min_cacheable_tokens=args.min_cacheable_tokens)
        else:
            report = build_report(frameworks, card=card, stable_prefix_tokens=stable,
                                  min_cacheable_tokens=args.min_cacheable_tokens, scenario=args.scenario)
    except ImportError as exc:
        print(f"The cost-structure report runs the real SDK provider classes offline and needs them installed "
              f"({exc}).\n    pip install -r examples/architecture/requirements.txt", file=sys.stderr)
        return 2
    print(render_scenarios(report) if args.scenario == "all" else render(report))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
