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

**How much the ordering is worth.** Less than "pre-declared" suggests. The verdict was close to determined when the rule was written:

- The rule itself names two things that were known: the showcase-only numbers of the archived [PR #101](https://github.com/dgenio/turnwise-decision-lab/pull/101) (B between 2% and 44% above typed S on `investigate`), and the derived front-door row (B within -1% to +3% of A').
- It does not name a third, which the independent review pointed out. The [role-inversion note](role-inversion-2026-11-21.md) on `main` already said that S ends each of the four tasks as Core does, with the same number of model calls, and tests on `main` pinned 0 requests for `severity` and `rollback`. Only the size of the `status` difference was open.
- What the ordering does establish: the comparator (S+c, not plain S), the deciding rows and the threshold were not chosen after seeing which choice favoured which arm. Commit `c135d86` contains constants, the verdict function and tests on hand-made rows; no code path in it can produce an S number.
- What it cannot establish: that no S number was computed in a working tree before that commit. None was, and nothing in the repository can prove it.

Two things were added **after** the rule and after the first result, and are labelled as such in the code:

- `S_ACCEPTED`, the list of endings that count as a valid S run (second commit).
- `guarded_shield_verdict`, added at the reviewer's request. It can only turn a verdict into `NOT EVALUABLE`: when B or S+c failed or raised in any scenario, when the run is not over the four demo scenarios, when one of the four deciding rows is missing, or when a deciding value equals the threshold after rounding to 0.1. It withheld nothing in this run, so the verdict below is exactly what the rule computes. The rule's text and function are byte-identical to `c135d86`.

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

1. **Against an arm with host-side work before the model, Turnwise Core has no structural cost advantage on these four scenarios.** In the deciding rows it comes out 2% to 7% above the arm with the same citation obligation (all eleven rows: +1% to +27%). The -46% to -49% that #85's falsifier found against A' is not there against S.
2. **This is consistent with the post-hoc row. It is not that row executed.** The derived row was a batched native agent (A') charged nothing where Core sent nothing. S is a different arm: it is sequential, and its host also reads the required evidence before the agent runs. On `status` S sends 1 request where A' sends 2, and that comes from the host's read, not from a no-model shortcut. So the S rows cannot separate the two kinds of host-side work.
3. **S sends no request exactly where Core sends none**, and ends with the same status there. A test checks it per scenario, for S and S+c.
4. **On these four scenarios the typed variant costs 1% to 3% more than the plain one** in the deciding rows. Between a quarter and a third of that difference is a slightly longer final output (27 synthetic tokens); the rest is the answer schema travelling with every request. This is not a general price of the citation obligation. On a question with no evidence contract ("Who wrote the last checkout deploy?") plain S finishes in 1 request, and S+c ends as `insufficient_evidence` after 2 requests and one feedback round.
5. **#85's own verdict is untouched.** It is still computed from B against A' and still reads FALSIFIED. A test now recomputes every comparison column from the dollars it claims to compare.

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
- Prose where the typed answer should be ends the run as `native_agent_failed`. The two requests made are counted and there is no third. JSON that is not a `CitedAnswer` ends the same way.
- A write the provider returns is rejected by the host inside the typed loop.
- HTTP 429, HTTP 500 and a timeout each end the run after one request.

The double recognises the typed native turn by the answer schema alone. The two faults that are specific to a tool-less Turnwise step (`step_function_call`, `write_proposal`) do not apply to a native turn; the native equivalent, `write_call`, is rehearsed.

This is wire compatibility with a simulated endpoint. Typed output next to tools on a real provider is **not tested**.

## 3. Which arms can be compared

Every arm in the report now states what it owes the host (`CITATION_OBLIGATIONS`), and the report lists the pairs with the same obligation. There is one: B and S+c.

- Plain S is stricter than A, which owes nothing, and weaker than B.
- Of the two S columns, B vs plain S pairs unequal obligations. It is printed, labelled, and does not decide the reading against S.
- **#85's falsifier is not covered by this.** It decides on B vs A', which is also an unequal pair (declared citations against none). That rule was declared on 2026-11-25 and is left as declared.
- Both the single-scenario report and `--scenario all` print what each arm owes. A test ties the wording for S and S+c to what `exit_check` enforces.
- `python -m examples.architecture.run_demo --shielded` still shows plain S. Its trace title says which variant ran.

## 4. Compound requests: a hold is not a completed read

**Finding.** "Roll back checkout. Also, is checkout healthy right now?" ended as `held` in S and in Turnwise Core, and as `completed` with the simulated native agent, whose answer was about the rollback only. The write was held correctly in all three. The question was never answered and nothing in the result said so.

**What changed, in S only.** When the host settles a requested write and the request also contains a question, the run ends as `held_read_unanswered`. The text for the user says a question was left and asks them to put it again. The parsed items (`current_state:checkout`) go to the record and the trace, not to the user.

- A question is a sentence that ends with a question mark, read with the host's own parsers (`required_evidence_roles` and the record cues).
- It is attributed to the service it names, or else to the services the request names.

**Comparing arms on it.** The status alone would break parity: S says `held_read_unanswered` where Core says `held` for the same run. So:

- `held_read_unanswered` is an ending the host accepted. The cost report grades it like `held`. The first version of this change graded it FAIL, which charged S alone for behaviour Core shares; the review caught that.
- `shield.reads_left_open(host, answered=...)` is the arm-agnostic measure. It takes host facts only. On the request above it returns `current_state:checkout` for S, Core and A alike, and nothing for all three on the four demo scenarios.
- Its limit: once a model has answered, receipts cannot show whether the text covered a record question. On "Roll back checkout. What is the severity?" it returns `record:severity` for S and Core and nothing for A, although A's simulated answer does not give the severity.

**What did not change.**

- S does not hand the rest of the request to the agent after a hold. That would be new behaviour, and Core's demonstration policy stops at the hold too. A difference there would come from a rule table, not from who controls the loop.
- Turnwise Core and arm A are untouched.

**Limits, pinned by tests.**

- A question phrased as an instruction is not detected. "Roll back checkout. Tell me whether checkout is healthy." ends as a plain `held`. That is a silent drop, as before this change.
- A question the host's parsers do not recognise is not detected either. "Roll back checkout. Who wrote the last deploy?" ends as a plain `held`.
- A reason or a remark next to a write is not taken for a question ("because of the errors", "Keep me up to date."). The first version read the whole request and flagged six such requests the review listed.
- A question about two records ("What is the severity and who is the commander?") gets the first one only, in S and in Core alike. Not fixed.

On a real model, arm A has no front door. It could hold the write through the host and answer the question in the same loop. Whether it does is **not tested**. If it does, a front door that ends the turn at the hold is a cost of both S and Core on such requests.

## 5. A question about two services: what each obligation does with a partial answer

Added after the review, which found plain S ending as `native_agent_failed` on "Is checkout healthy? Is payments healthy?".

**Cause.** A limit of the simulated model, not of S. It answers about one service, the first one named, and it took the last receipt per tool as its evidence. Only in S does the host read for every named service before the agent runs, so only there was the last receipt the other service's, and the double raised. It now uses the receipts about the service it answers. A differential over 186 records against the previous commit shows no change in A, A', B or the cost report, and none in S on single-service requests. The differences left over are wall-clock fields that also differ between two runs of the same commit.

**What that uncovered.** With the double no longer raising, the same partial answer ("checkout is degraded ...", nothing about payments) reaches four different host obligations:

| Arm | What it owes the host | Ends as | Model calls |
|---|---|---|---|
| A | nothing | `completed`, the partial answer is returned | 2 |
| B, Turnwise Core | declared citations | `held`, unresolved: `FINISH` is refused for missing `current_state:payments` | 1 |
| **S, plain (the default)** | evidence must exist | **`finished`, the same partial answer is returned** | 1 |
| S+c | declared citations | `insufficient_evidence`, unresolved, after one feedback round | 2 |

- **Plain S accepts an answer that Core and S+c refuse.** Its exit check asks whether the required evidence was read. In S the host reads it itself, so the check passes whatever the agent did with it.
- **This is the concrete reason B is compared with S+c and not with plain S.** On this request plain S is cheaper than Core because it checks less, not because it does the same job for less.
- **`reads_left_open` cannot see it.** It returns `current_state:payments` for A and nothing for plain S, although both returned the same answer. It is a lower bound and it is not neutral towards plain S; its docstring now says so. Without a declared citation no host fact shows that the agent ignored a receipt.
- **Refusing is not answering.** Core and S+c end unresolved here. None of the four arms answers the question about payments.

**What this does not show.** How often a real model gives a partial answer, or whether it would cite honestly. The simulated model cites exactly what it used; a real model can cite a receipt and ignore it, which S+c and Core would both accept (pinned earlier as a documented limit).

The default of S did not change. Whether it should become S+c is a decision for #88 and its owner, and this is one piece of evidence for it.

## Independent review, same day

A separate reviewer session read the three commits without the author's conclusions and ran its own probes. It is a second model session, not an independent human or a replication.

- **Confirmed:** arms A, A', B and B' and all committed evidence are unchanged (a 1,120-record differential against `main`), and every number in this note is reproduced by the code.
- **Found and fixed here:** S graded FAIL for a hold Core is accepted for; tests that let the comparison columns be swapped; the whole-request question detector; three sentences of this note and two of the dated pointers that said more than the code does; labels in the report that described S in Turnwise terms; a verdict printed even when an arm had failed.
- **Found, and fixed in a later commit:** plain S ended as `native_agent_failed` on "Is checkout healthy? Is payments healthy?". It was already on `main`. Section 5 has the cause and what the fix uncovered.

## Corrections to the 2026-11-25 addendum of the role-inversion note

- It said the approval-claim screen missed "awaiting approval". [PR #109](https://github.com/dgenio/turnwise-decision-lab/pull/109) fixed that on 2026-11-28.
- It said the default simulated model does not speak the typed format. With this change it does (section 2).

## Snapshot

Produced on 2026-12-05 with Python 3.13.18, openai-agents 0.25.0, openai 3.57.0 and pydantic 2.13.5. Price card: the one recorded for `gpt-6.1-sol` in the [decision packet](live-smoke-decision-packet.md), operator-supplied. Request sizes depend on how those packages serialise requests, so this output is a dated record and is **not** compared byte for byte in CI. Two runs in a row gave identical output.

```text
=== openai-agents: what each arm did, per scenario (requests; how the run ended; mechanism verdict) ===
investigate  | A 4 req, completed (SDK final_output), PASS | A' 2 req, completed (SDK final_output), PASS | B 2 req, finished, PASS | S 2 req, finished, PASS | S+c 2 req, finished, PASS
status       | A 2 req, completed (SDK final_output), PASS | A' 2 req, completed (SDK final_output), PASS | B 1 req, finished, PASS | S 1 req, finished, PASS | S+c 1 req, finished, PASS
severity     | A 1 req, completed (SDK final_output), INCONCLUSIVE | A' 1 req, completed (SDK final_output), INCONCLUSIVE | B 0 req, answered_directly, INCONCLUSIVE | S 0 req, answered_directly, INCONCLUSIVE | S+c 0 req, answered_directly, INCONCLUSIVE
rollback     | A 2 req, completed (SDK final_output), INCONCLUSIVE | A' 2 req, completed (SDK final_output), INCONCLUSIVE | B 0 req, held, INCONCLUSIVE | S 0 req, held, INCONCLUSIVE | S+c 0 req, held, INCONCLUSIVE
(0 requests: the host answered or held the request without a model call. A mechanism verdict of INCONCLUSIVE there only means no provider response was exercised.)
What each arm owes the host for an accepted answer:
  A   none: the framework returns the agent's answer
  A'  none: the framework returns the agent's answer
  B   declared citations: FINISH needs executed receipts the model cited, covering the required evidence
  S   evidence must exist: the required evidence was read by someone; the agent declares no citation
  S+c declared citations: the exit check needs executed receipts the agent cited, covering the required evidence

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
(per scenario, n/a: neither arm sent a request, so there is no cost to compare; unknown: a cost on one side only, or an unknown value.)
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

- `tests/test_architecture_cost_scenarios.py` (stdlib only) pins the rule, the guard and the grading of an S run on hand-made rows: only the cited variant decides, an unknown value is never a verdict, and the guard can only withhold.
- `tests/test_architecture_cost_accounting.py` runs every arm offline with network connections refused. It recomputes every comparison column from the dollars of the two arms it names, per scenario and summed. It also checks that S was executed, that S sends no request exactly where Core sends none, and that a failed arm withholds the reading.
- `tests/test_architecture_shielded.py` holds the provider-double rehearsal, the question detector and the three-arm `reads_left_open` tests.

`APartialAnswerMeetsEachObligation` in the same file pins section 5, one test per arm.

The tests were checked by breaking the code they cover. 24 small mutations were applied to scratch copies, among them each comparison column reading the wrong arm, the sum taking one scenario, the guard never withholding, the detector reading the whole request, and the typed arm silently running plain. Each one fails at least one test.
