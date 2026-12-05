# Arm S in the cost report, typed against plain, and compound requests, 2026-12-05

**Status: Demonstrated with simulated inference (structural).** Offline, provider double, simulated replies, synthetic token counts. Nothing here is a cost, quality or latency measurement, and no real model was called. Issue: [#88](https://github.com/dgenio/turnwise-decision-lab/issues/88) (the remaining acceptance work listed there on 2026-11-28). Earlier notes this one adds to and does not rewrite: [role inversion](role-inversion-2026-11-21.md), [four-scenario cost](cost-accounting-four-scenarios-2026-11-25.md).

## What was asked

After arm S merged, #88 kept four items open:

1. An executed S row in `cost_structure.py`.
2. A typed-output rehearsal of S against the provider double.
3. A comparison report that says whether typed or plain S is used and compares arms with the same citation obligation.
4. An explicit check of compound read and write requests: a host-first hold must not count as completing a read asked in the same request.

It also set two limits: do not change the canonical default or frozen evidence, and keep the work to comparator parity and mechanism correctness.

## 1. Arm S is now executed in the cost report

The [four-scenario note](cost-accounting-four-scenarios-2026-11-25.md) derived a row, "A' with the host's no-model shortcuts", from Turnwise Core's request counts. It said that implementing the arm would turn the row into a run. `cost_structure.py` now runs arm S through the SDK's real provider classes against the offline double, on the OpenAI Agents SDK pair, in two variants:

| Arm | What it is | What it owes the host |
|---|---|---|
| **S** | Shielded native agent, plain final answer. The default of `run_shielded` and of `run_demo --shielded` | The required evidence must have been read by someone. The agent declares no citation |
| **S+c** | The same with a typed, cited final answer (`typed_citations=True`) | Declared citations: executed receipts the agent cited, covering the required evidence |

The default did not change. S stays plain everywhere it was plain.

### The rule was fixed before the numbers

`SHIELD_COST_RULE` and `shield_cost_verdict` were pushed as commit `c135d86` **before any four-scenario number for arm S was computed**. The rule:

- **What it rehearses:** the cost clause of #88's kill rule, "keep Core as primary only if it is ... at least 15% cheaper in billed cost".
- **Deciding rows:** the same as #85's. The 5,000- and 20,000-token stable-prefix rows, both cache-aware assumptions, the 1,024-token minimum cacheable length applied, each arm's structural USD summed over the four demo scenarios.
- **Comparator:** S+c, because Core's `FINISH` carries a citation obligation and plain S does not. Plain S is reported and does not decide.
- **Verdict:** `CORE AT LEAST 15% CHEAPER` if B vs S+c is at or below -15% in every deciding row, `CORE NOT 15% CHEAPER` if it is above -15% in every one, `MIXED` otherwise.
- **Prediction, written with the rule:** Core is not at least 15% cheaper than S.

The prediction was not blind. Two things were known when it was written: the showcase-only numbers of the archived [PR #101](https://github.com/dgenio/turnwise-decision-lab/pull/101) (B between 2% and 44% above typed S on `investigate`), and the derived front-door row (B within -1% to +3% of A').

### Result

| | openai-agents |
|---|---|
| Kill-rule cost clause, structural rehearsal | **CORE NOT 15% CHEAPER** |
| B vs S+c, deciding rows | +7%, +6%, +2%, +2% |
| B vs plain S, same rows (does not decide) | +10%, +10%, +3%, +3% |

| Scenario | B | S and S+c | B vs S+c, deciding rows |
|---|---|---|---|
| `investigate` | 2 requests | 2 requests; the host read 2 of the 3 receipts before the agent ran | +4% to +12% |
| `status` | 1 request | 1 request; the host read the one receipt first | +0% |
| `severity` | 0 requests: `answered_directly` | 0 requests: `answered_directly` | no cost on either side |
| `rollback` | 0 requests: `held` | 0 requests: `held` | no cost on either side |

Reading:

1. **With the same front door, Turnwise Core has no structural cost advantage on these four scenarios.** It comes out 2% to 7% above the arm with the same citation obligation. The -46% to -49% that #85's falsifier found against A' is not there against S.
2. **This is the executed version of the post-hoc row, and it agrees with it.** The derived row put B within -1% to +3% of a batched native agent behind the front door. S is sequential and its host reads first, so the two rows are not the same arm; both say the saving was the front door.
3. **S sends no request exactly where Core sends none**, and ends with the same status there. A test checks it per scenario.
4. **The typed variant costs more than the plain one**, by 1% to 3% in the deciding rows, because its answer schema travels with every request. That is the price of the citation obligation, and it is why B is compared with S+c.
5. **#85's own verdict is untouched.** It is still computed from B against A' and still reads FALSIFIED.

### What this does not show

- **It cannot trigger or satisfy the kill rule.** That needs billed cost from real runs under [#9](https://github.com/dgenio/turnwise-decision-lab/issues/9). This is arithmetic on simulated request shapes with operator-supplied prices.
- **Four scenarios, one author.** The same author wrote the scenarios, the host rules and the simulated model, and two of the four are host-answerable by design.
- **The simulated model reads one tool per response and always cites what it used.** A real model may batch, may cite nothing, or may cite everything.
- **LlamaIndex has no arm S.** The report prints `NOT RUN` there, never a verdict.

## 2. Typed-output rehearsal against the provider double

The simulated model and the provider double now answer in the typed format when a request carries the tools and a `CitedAnswer` schema together. Plain requests get the same plain text as before.

What the rehearsal pins (`ProviderDoubleRehearsal` in `tests/test_architecture_shielded.py`):

- Every request of the typed loop carries the real tools **and** the answer schema.
- The count of model requests that S reports equals what reached the wire.
- Prose where the typed answer should be ends the run as `native_agent_failed`. The two requests made are counted and there is no third.
- A write the provider returns is rejected by the host inside the typed loop.
- HTTP 429, HTTP 500 and a timeout each end the run after one request.

This is wire compatibility with a simulated endpoint. Typed output next to tools on a real provider is **not tested**.

## 3. Which arms can be compared

Every arm in the report now states what it owes the host (`CITATION_OBLIGATIONS`), and the report lists the pairs with the same obligation. There is one: B and S+c.

- Plain S is stricter than A, which owes nothing, and weaker than B.
- A column that pairs unequal obligations is still printed, and says so. It never decides.
- `python -m examples.architecture.run_demo --shielded` still shows plain S. Its trace title says which variant ran.

## 4. Compound requests: a hold is not a completed read

**Finding.** "Roll back checkout. Also, is checkout healthy right now?" ended as `held` in S, in Turnwise Core, and with the simulated native agent. The write was held correctly. The question was never answered and nothing in the result said so.

**What changed, in S only.** When the host holds a requested write and its own parsers also read a question in the request, the run ends as `held_read_unanswered`. The text for the user names what was left and says it was not answered. The cost report does not accept this status as a completed run.

**What did not change.**

- S does not hand the rest of the request to the agent after a hold. That would be new behaviour, and Core's demonstration policy stops at the hold too. A difference there would come from a rule table, not from who controls the loop.
- Turnwise Core and arm A are untouched. A test pins that both drop the same question and that their status does not show it. A host-side check finds the gap in every arm: `missing_evidence` over the executed receipts returns `current_state:checkout` for all three.

**Limits, pinned by tests.**

- The detector is the host's own lexicon (`required_evidence_roles` and the record cues). A reason given for a write reads as a causal question, so "Roll back checkout because of the errors." also ends as `held_read_unanswered`. The cost is a noisy status. It is never a silent drop.
- A question the host's parsers do not recognise is not detected. "Roll back checkout. Who wrote the last deploy?" ends as a plain `held`.
- A question about two records ("What is the severity and who is the commander?") gets the first one only, in S and in Core alike. Not fixed.

On a real model, arm A has no front door. It could hold the write through the host and answer the question in the same loop. Whether it does is **not tested**. If it does, a front door that ends the turn at the hold is a cost of both S and Core on such requests.

## Corrections to the 2026-11-25 addendum of the role-inversion note

- It said the approval-claim screen missed "awaiting approval". [PR #109](https://github.com/dgenio/turnwise-decision-lab/pull/109) fixed that on 2026-11-28.
- It said the default simulated model does not speak the typed format. It now does (section 2).

## Snapshot

Produced on 2026-12-05 with Python 3.13.18, openai-agents 0.25.0, openai 3.57.0 and pydantic 2.13.5. Price card: the one recorded for `gpt-6.1-sol` in the [decision packet](live-smoke-decision-packet.md), operator-supplied. Request sizes depend on how those packages serialise requests, so this output is a dated record and is **not** compared byte for byte in CI. Two runs in a row gave identical output.

```text
=== openai-agents: what each arm did, per scenario (requests; how the run ended; mechanism verdict) ===
investigate  | A 4 req, completed (SDK final_output), PASS | A' 2 req, completed (SDK final_output), PASS | B 2 req, finished, PASS | S 2 req, finished, PASS | S+c 2 req, finished, PASS
status       | A 2 req, completed (SDK final_output), PASS | A' 2 req, completed (SDK final_output), PASS | B 1 req, finished, PASS | S 1 req, finished, PASS | S+c 1 req, finished, PASS
severity     | A 1 req, completed (SDK final_output), INCONCLUSIVE | A' 1 req, completed (SDK final_output), INCONCLUSIVE | B 0 req, answered_directly, INCONCLUSIVE | S 0 req, answered_directly, INCONCLUSIVE | S+c 0 req, answered_directly, INCONCLUSIVE
rollback     | A 2 req, completed (SDK final_output), INCONCLUSIVE | A' 2 req, completed (SDK final_output), INCONCLUSIVE | B 0 req, held, INCONCLUSIVE | S 0 req, held, INCONCLUSIVE | S+c 0 req, held, INCONCLUSIVE
(0 requests: the host answered or held the request without a model call. A mechanism verdict of INCONCLUSIVE there only means no provider response was exercised.)

=== openai-agents: Turnwise Core against arm S, the shielded native agent (EXECUTED offline, summed over the 4 scenarios) ===
stable prefix | assumption                                                         | min cacheable |         S       S+c         B |  B vs S B vs S+c | B vs S+c per scenario
            0 | no caching                                                         |           n/a |   0.00760   0.00875   0.01009 |    +33%     +15% | investigate +21%, status +2%, severity n/a, rollback n/a
            0 | cache reads discounted                                             |       ignored |   0.00598   0.00685   0.00870 |    +46%     +27% | investigate +41%, status +2%, severity n/a, rollback n/a
            0 | cache reads discounted                                             |          1024 |   0.00760   0.00875   0.01009 |    +33%     +15% | investigate +21%, status +2%, severity n/a, rollback n/a
            0 | cache reads discounted, fresh input billed at the cache-write price |       ignored |   0.00685   0.00788   0.00998 |    +46%     +27% | investigate +42%, status +0%, severity n/a, rollback n/a
            0 | cache reads discounted, fresh input billed at the cache-write price |          1024 |   0.00760   0.00933   0.01132 |    +49%     +21% | investigate +28%, status +2%, severity n/a, rollback n/a
         5000 | no caching                                                         |           n/a |   0.03760   0.03875   0.04009 |     +7%      +4% | investigate +5%, status +0%, severity n/a, rollback n/a
         5000 | cache reads discounted                                             |          1024 |   0.02648   0.02735   0.02920 |    +10%      +7% | investigate +12%, status +0%, severity n/a, rollback n/a
         5000 | cache reads discounted, fresh input billed at the cache-write price |          1024 |   0.03235   0.03338   0.03548 |    +10%      +6% | investigate +12%, status +0%, severity n/a, rollback n/a
        20000 | no caching                                                         |           n/a |   0.12760   0.12875   0.13009 |     +2%      +1% | investigate +2%, status +0%, severity n/a, rollback n/a
        20000 | cache reads discounted                                             |          1024 |   0.08798   0.08885   0.09070 |     +3%      +2% | investigate +4%, status +0%, severity n/a, rollback n/a
        20000 | cache reads discounted, fresh input billed at the cache-write price |          1024 |   0.10885   0.10988   0.11198 |     +3%      +2% | investigate +4%, status +0%, severity n/a, rollback n/a
(per scenario, n/a: neither arm sent a request, so there is no cost to compare.)
Kill-rule cost clause, structural rehearsal, openai-agents: CORE NOT 15% CHEAPER (deciding rows, B vs S+c: 5000 prefix / cache reads discounted: +7%, 5000 prefix / cache reads discounted, fresh input billed at the cache-write price: +6%, 20000 prefix / cache reads discounted: +2%, 20000 prefix / cache reads discounted, fresh input billed at the cache-write price: +2%)
B and S+c owe the host the same thing (declared citations). Plain S owes less, so B vs S compares a cited answer with an uncited one and does not decide.
```

## Reproduce

```bash
pip install -r examples/architecture/requirements.txt
```

```bash
python -m examples.architecture.cost_structure --scenario all --framework openai-agents
```

Tests:

- `ShieldCostRuleTests` in `tests/test_architecture_cost_scenarios.py` (stdlib only) pins the rule on hand-made rows: only the cited variant decides, and an unknown value is never a verdict.
- `tests/test_architecture_cost_accounting.py` runs every arm offline with network connections refused. It checks that S was executed, that each variant states its obligation, that S sends no request exactly where Core sends none, and that the verdict printed is the one the rule computes.
- `tests/test_architecture_shielded.py` holds the provider-double rehearsal and the compound-request tests.

Each new test was checked by breaking the mechanism it covers: the hold always plain, the double ignoring the typed answer, the rule deciding on plain S, the simulated model ignoring the typed answer, and the S+c arm silently running plain.
