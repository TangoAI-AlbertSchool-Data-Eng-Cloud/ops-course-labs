# Lesson 3 lab: a credit platform, a high-risk AI system

A consumer-credit platform small enough for a laptop: the services that
decide loan applications, the record they keep of every decision, the
monitoring that watches them, and switches that break them on purpose. In
lesson 3 it is the system whose governance file you build: deciding whether
to lend to a person is a high-risk use of AI under the EU AI Act (Annex III,
point 5(b)).

## What the platform does

A lender decides loan applications online. The applicant fills in the
lender's web form; a credit model decides; a letter tells the applicant the
decision and its reasons; and the decision is recorded so the lender can
show, years later, how it was made.

```
applicant -> web form -> gateway -> queue -> decider -> scorer (credit model)
                            |                   |
                     refuses a malformed     writes the letter, records
                     form at once (422)      the decision in the audit trail
```

| Step | Service | What it does | Kind of workload |
|---|---|---|---|
| 1. Receive | `gateway` | checks the form against its schema (every answer present, of the right type, one of the form's options, within range); refuses a malformed form at once, with the reason; otherwise answers with a reference number and puts the work on a queue | synchronous API (application programming interface) |
| 2. Decide | `scorer` | a credit model estimates the probability that the applicant repays: approve at 0.65 or more, decline below 0.45, refer to a person in between, with the three main reasons | synchronous API |
| 3. Explain and record | `decider` | writes the letter from a fixed template that states every reason, records the decision in the audit trail, and only then releases it | asynchronous worker |
| 4. The outcome | `loadgen` | the outside world: applicants fill in the form, and each approved loan is later repaid or not | simulation |

Beside them, `batch` re-scores every loan already granted, every "night"
(five minutes here), so that risk teams see which loans have become risky.

**There is no large language model (LLM) in this platform, on purpose.**
The lender designs its own form, so it receives structured answers and needs
nothing to read them. And a refusal must state its reasons exactly, which a
template guarantees and a generated letter does not. Everything about
operating an LLM is in the complaint platform of lessons 1 and 2.

**What is real and what is not.** The applications are real: rows of the
*South German Credit* dataset (`data/README.md`), with the amount varied by
up to 10%. The two credit models are real, trained on that data when the lab
is built. Time is compressed: a loan's outcome is known 300 seconds after
approval instead of months, and a "night" lasts five minutes.

Around them: `redis` (the queue and the switches), `postgres` (the audit
trail), `prometheus` (collects every service's counters every 5 seconds and
evaluates the alerts), `grafana` (the dashboards).

## Start it

You need Docker Desktop running. In a terminal, in this folder:

```bash
docker compose up -d --build
```

The first build takes a few minutes. Then open:

- **Grafana**, the dashboard of service level objectives (SLOs): http://localhost:3000 (Dashboards, Lab, *Credit platform: SLOs*)
- **Prometheus**, its alerts: http://localhost:9090/alerts
- **The gateway's API**: http://localhost:8400/docs

Check that it decides, and refuses what it should, from the inside:

```bash
docker compose exec gateway python -m lab.check
```

It sends one real application, which is accepted and decided, and the same
form with an age of 12 and no savings answer, which the gateway refuses with
both reasons.

The first five minutes of the dashboard mean nothing: the approval rate is
measured over five-minute windows, and until there is one, its SLO reads as
broken.

A port already taken on your machine? Create a file named `.env` in this
folder holding, for example, `GRAFANA_PORT=3300`, then run the command again.
The variables are `GATEWAY_PORT`, `PROMETHEUS_PORT` and `GRAFANA_PORT`.

Stop it with `docker compose down`. The audit trail and the metrics are kept
in Docker volumes and survive a restart; `docker compose down -v` deletes
them too.

## The audit trail

Every decision is recorded in PostgreSQL, in two tables:

- **`decisions`**: what was decided, for which applicant (a pseudonymous
  reference such as `A41608303`, never a name), from which answers, by which
  model version, after which form release, with which letter. Personal data
  lives here, and only here.
- **`audit_chain`**: one row per decision and no personal data. Each row holds
  the decision's hash and a hash that also covers the previous row, so
  changing or deleting any decision, or any row, breaks every hash after it.

In a terminal, in this folder:

```bash
docker compose exec decider python -m lab.audit verify          # walk the whole chain
docker compose exec decider python -m lab.audit find A41608303  # one applicant's decisions
docker compose exec decider python -m lab.audit show <app_id>   # everything recorded about one
docker compose exec decider python -m lab.audit head            # the latest row: write it down
docker compose exec decider python -m lab.audit erase A41608303 # erase one applicant's data
```

**Tamper with it**, to see what `verify` finds. A `psql` prompt on the
database:

```bash
docker compose exec postgres psql -U lab credit
```

then, for example, `UPDATE decisions SET decision = 'approve' WHERE app_id = '<app_id>';`
and run `verify` again. Someone who can rewrite the decisions can also
recompute every hash after them: that is why `head` exists. Copy its output
somewhere the database's administrators cannot write, and later run
`verify <seq>:<hash>` with it.

**Erasure.** `erase` deletes a person's answers, reasons, letter and the
secret used to hash them, and keeps the decision, the model version and the
chain row. The chain still verifies; nothing left in it points back to the
person. A decision younger than the retention period (`RETENTION_SECONDS`,
900 s in the lab, standing for the years a lender must keep credit files) is
kept, and `erase` says for how long.

## The model card's figures

The figures a model card reports, by age band, by the form's combined
"personal status and sex" answer and by foreign-worker status, and how often
a refusal's reasons cite them:

```bash
docker compose run --rm --no-deps scorer python -m lab.card
```

That is the production model, `gbm`. The platform has a second model: the
scorecard, which takes every decision at degradation level 3. It decides
about people too, so it gets the same figures:

```bash
docker compose run --rm --no-deps scorer python -m lab.card --model scorecard
```

## Break it

Every incident is a switch. In a terminal, in this folder:

```bash
docker compose exec gateway python -m lab.faults list
docker compose exec gateway python -m lab.faults on form-v2
docker compose exec gateway python -m lab.faults off all
```

| Switch | What happens |
|---|---|
| `form-v2` | the web form's new release asks for the loan duration in years; the model was trained on months |
| `form-broken` | the web form forgets the savings answer on 4% of applications |
| `scorer-down` | the main credit model is unavailable |
| `audit-down` | the audit trail's database refuses every write |
| `batch-fails` | the nightly re-scoring job crashes half-way |

The platform can also be degraded by level, which is what a runbook does
when a component fails:

```bash
docker compose exec gateway python -m lab.faults level 2
```

| Level | The platform runs with |
|---|---|
| 1 | full service |
| 2 | no refusal sent automatically: every decline goes to a person |
| 3 | decisions from the simpler scorecard model, not the main model |
| 4 | no automated decision: every application goes to manual review |

## Change the SLOs

The service level indicators (SLIs, what is measured) and their objectives
(SLOs, the targets) are in `slo/slos.py`. The Prometheus rules and the
dashboard are generated from it:

```bash
python slo/build.py
docker compose restart prometheus grafana
```

No Python on your machine? Docker can run it:

```bash
docker run --rm -v "${PWD}:/work" -w /work python:3.12-slim python slo/build.py
```

## Where the data comes from

`data/README.md`: the South German Credit dataset (licence CC BY 4.0,
Creative Commons Attribution).
