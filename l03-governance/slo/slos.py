"""The platform's SLOs: the one file to edit.

Each entry is one service level indicator (SLI) and its objective (SLO).
`python slo/build.py` turns this list into the Prometheus rules (SLIs, burn
rates, alerts) and the Grafana dashboard. Never edit those two by hand: the
next build overwrites them.

An SLI here is written as the share of BAD events, `bad / total`, in PromQL,
over a window `{w}`; the build fills `{w}` in for every window it needs.
`(bad or vector(0))`: Prometheus has no series for an event that never
happened, so without it a platform with no errors at all would show no SLI.
Doubled braces `{{ }}` are PromQL's own braces, escaped for Python's format().
"""

TITLE = "Credit platform: SLOs"

# The four families: one question each. Most teams stop at the first one.
FAMILIES = {
    "infrastructure": "Is the system up and fast?",
    "input-validity": "Is what goes into the model what the model expects?",
    "output-quality": "Is what comes out of the model still right?",
    "business-outcome": "Is the business getting what the model is for?",
}

# The approval rate's normal range: (low, high). From the clean run of
# 2026-11-05, measured again on the reworked lab (see the L03 brief):
# five-minute approval rates average about 63%, with a standard deviation
# of about 2.3 points. The band is the mean +/- 3.5 standard deviations.
APPROVAL_BAND = (0.55, 0.71)

# Helper series some SLIs are built on: (name, PromQL). The approval rate
# over five minutes, and 1 when it lies inside the band, 0 when outside
# (`bool` turns a comparison into 0 or 1 instead of filtering it out).
INPUTS = [
    ("slo:approval_rate:ratio_rate5m",
     "sum(rate(decisions_total{decision=\"approve\"}[5m])) / sum(rate(decisions_total[5m]))"),
    ("slo:approval_in_band",
     f"(slo:approval_rate:ratio_rate5m >= bool {APPROVAL_BAND[0]})"
     f" * (slo:approval_rate:ratio_rate5m <= bool {APPROVAL_BAND[1]})"),
]

SLOS = [
    {
        # Infrastructure, for an ASYNCHRONOUS workload: nobody waits on a
        # request, they wait for a decision.
        "name": "decisions-in-time",
        "family": "infrastructure",
        "workload": "async",
        "headline": True,
        "description": "Valid applications decided, or sent to a person, within 60 s",
        "objective": 0.99,
        # Note le="60.0", not "60": the Python client writes bucket bounds as floats.
        # Counted where an application STARTS (accepted by the gateway), not
        # where it ends: one stuck on the queue never ends, and would never count.
        "error_ratio": (
            "clamp_min(1 - sum(rate(application_decision_seconds_bucket{{le=\"60.0\"}}[{w}]))"
            " / sum(rate(http_requests_total{{service=\"gateway\",route=\"/applications\",code=\"202\"}}[{w}])), 0)"
        ),
    },
    {
        # Input validity, at the door: forms the schema refuses. It sees a
        # missing or impossible answer; it cannot see a valid number in the
        # wrong unit (incident I1), which is why the next SLI exists.
        "name": "valid-applications",
        "family": "input-validity",
        "workload": "sync",
        "headline": True,
        "description": "Applications that pass the form's schema",
        "objective": 0.99,
        "error_ratio": (
            "(sum(rate(http_requests_total{{service=\"gateway\",route=\"/applications\",code=\"422\"}}[{w}])) or vector(0))"
            " / sum(rate(http_requests_total{{service=\"gateway\",route=\"/applications\"}}[{w}]))"
        ),
    },
    {
        # Output quality without labels: whether a loan is repaid is known
        # months later, so the SLI watches a proxy now, the approval rate.
        "name": "approval-rate-in-band",
        "family": "output-quality",
        "workload": "sync",
        "headline": True,
        "description": "Five-minute windows whose approval rate stays within the launch band",
        "objective": 0.99,
        # A window-based SLI: each 15-second evaluation is one "event", good
        # if the five-minute approval rate lies in the band (INPUTS above).
        "error_ratio": "1 - avg_over_time(slo:approval_in_band[{w}])",
    },
    {
        # Business outcome: the real answer, and the late one. In the lab a
        # loan's outcome arrives 300 s after approval; at a lender, months.
        "name": "loans-repaid",
        "family": "business-outcome",
        "workload": "async",
        "headline": True,
        "description": "Approved loans repaid, among those whose outcome is known",
        # 91.4% of matured loans are repaid in a clean run. The objective is
        # the lender's risk appetite, set below that: normal months spend
        # about half the budget, a real shift in who is approved spends it all.
        "objective": 0.85,
        # A business outcome lags its cause by months: it opens tickets, it
        # never pages (course decision D45).
        "pages": False,
        "error_ratio": (
            "(sum(rate(loan_outcomes_total{{outcome=\"defaulted\"}}[{w}])) or vector(0))"
            " / sum(rate(loan_outcomes_total[{w}]))"
        ),
    },
    # Not headline SLIs, but each covers what the four above miss.
    {
        # The synchronous API itself. Server errors only: a 422 is the form's
        # problem and has its own SLI; a 404 is the caller's mistake.
        "name": "gateway-available",
        "family": "infrastructure",
        "workload": "sync",
        "headline": False,
        "description": "Gateway requests answered without a server error (5xx)",
        "objective": 0.999,
        "error_ratio": (
            "(sum(rate(http_requests_total{{service=\"gateway\",code=~\"5..\"}}[{w}])) or vector(0))"
            " / sum(rate(http_requests_total{{service=\"gateway\"}}[{w}]))"
        ),
    },
    {
        # The BATCH workload: a run is good if it finishes, and on time. With
        # one run per "night", few events: a lower objective, and slow alerts.
        "name": "batch-on-time",
        "family": "infrastructure",
        "workload": "batch",
        "headline": False,
        "description": "Nightly re-scoring runs that finish, and finish before the deadline",
        "objective": 0.95,
        "error_ratio": (
            "(sum(rate(batch_runs_total{{outcome!=\"success\"}}[{w}])) or vector(0))"
            " / sum(rate(batch_runs_total[{w}]))"
        ),
    },
    {
        # The audit trail is part of the decision: one that cannot be
        # recorded is not released, and goes to a person instead. This SLI
        # counts how often that happens.
        "name": "decisions-recorded",
        "family": "infrastructure",
        "workload": "async",
        "headline": False,
        "description": "Decisions recorded in the audit trail before release",
        "objective": 0.999,
        "error_ratio": (
            "(sum(rate(audit_records_total{{result=\"failed\"}}[{w}])) or vector(0))"
            " / sum(rate(audit_records_total[{w}]))"
        ),
    },
]

# The four graphs under the SLOs: (title, [(query, legend)], unit).
SIGNALS = [
    ("Decisions released (per minute), by form release",
     [("sum by (decision, form_version) (rate(decisions_released_total[5m])) * 60",
       "{{decision}} ({{form_version}})")], None),
    ("Approval rate (5 min) and its band",
     [("slo:approval_rate:ratio_rate5m", "approval rate"),
      (f"vector({APPROVAL_BAND[0]})", "band low"), (f"vector({APPROVAL_BAND[1]})", "band high")],
     "percentunit"),
    ("Forms refused by the schema (per minute)",
     [("sum(rate(http_requests_total{service=\"gateway\",route=\"/applications\",code=\"422\"}[5m])) * 60",
       "refused")], None),
    ("Matured loans (per minute)",
     [("sum by (outcome) (rate(loan_outcomes_total[5m])) * 60", "{{outcome}}")], None),
]
