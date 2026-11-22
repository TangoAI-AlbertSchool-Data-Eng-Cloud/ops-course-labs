"""The decider: the asynchronous worker that turns a valid form into a decision.

For each application on the queue it
1. asks the scorer for a decision and its reasons,
2. writes the letter from the template (lab/letters.py),
3. records the decision in the audit trail (lab/audit.py),
4. only then releases the decision to the applicant.

Step 3 comes before step 4 on purpose: a decision the lender cannot later
show it made is not released. If the trail cannot record it, the
application goes to a person instead (fail closed).

It is a worker, not an API: nobody waits on it, so its health is measured by
how long applications take to get through, not by request latency.
"""

import json
import os
import threading
import time

import httpx
import psycopg
from prometheus_client import Counter, Gauge, Histogram, start_http_server

from lab import audit, letters
from lab.common import REDIS, degradation_level, fault_on

WORKERS = int(os.environ.get("DECIDER_WORKERS", "4"))
SCORER = os.environ.get("SCORER_URL", "http://scorer:8000")
KEEP_SECONDS = 24 * 3600     # the Redis copy expires after a day; the trail keeps the record

# What the SLIs are computed from. Labels hold a handful of fixed values each.
COMPLETED = Counter("pipeline_completed_total", "Applications leaving the pipeline", ["outcome"])
RELEASED = Counter("decisions_released_total", "Decisions sent to applicants", ["decision", "form_version"])
RECORDS = Counter("audit_records_total", "Attempts to record a decision in the trail", ["result"])
DECISION_TIME = Histogram("application_decision_seconds",
                          "From submission to decision (or to manual review)",
                          buckets=(2, 5, 10, 20, 30, 45, 60, 90, 120, 300))
QUEUE_DEPTH = Gauge("decision_queue_depth", "Applications waiting on the queue")
LEVEL = Gauge("degradation_level", "The degradation level the platform runs at")


def process(conn, http: httpx.Client, app_id: str) -> None:
    key = f"app:{app_id}"
    record = REDIS.hgetall(key)
    if not record:
        return   # expired before anyone got to it: nothing left to decide
    submitted = float(record["submitted_at"])   # set by the gateway, Unix time

    def finish(outcome: str, **fields) -> None:
        # Every application leaves the pipeline through here, exactly once.
        REDIS.hset(key, mapping={"status": outcome, "finished_at": time.time(), **fields})
        REDIS.expire(key, KEEP_SECONDS)
        COMPLETED.labels(outcome).inc()
        # An error has no decision time: the SLI counts it as bad by its absence.
        if outcome != "error":
            DECISION_TIME.observe(time.time() - submitted)

    try:
        level = degradation_level()
        # Level 4: no automated decision at all, people decide.
        if level >= 4:
            return finish("manual_review", reason="degradation level 4")

        features = json.loads(record["features"])
        scored = http.post(f"{SCORER}/score", json={"features": features}).raise_for_status().json()
        decision, reasons = scored["decision"], scored["reasons"]
        # Level 2: no refusal is sent without a person: declines become referrals.
        if level >= 2 and decision == "decline":
            decision = "refer"
        letter = letters.write(decision, reasons)

        try:
            if fault_on("audit-down"):
                raise psycopg.OperationalError("the audit database refused the write")
            audit.append(conn, {
                "app_id": app_id, "applicant_ref": record["applicant_ref"],
                "form_version": record["form_version"], "model_version": scored["model_version"],
                "letter_version": letters.LETTER_VERSION, "features": features,
                "p_good": scored["p_good"], "decision": decision, "reasons": reasons, "letter": letter,
            })
        except psycopg.Error:
            # Not recorded, so not released: a person takes it from here.
            RECORDS.labels("failed").inc()
            return finish("manual_review", reason="the decision could not be recorded")
        RECORDS.labels("recorded").inc()

        RELEASED.labels(decision, record["form_version"]).inc()
        finish("decided", decision=decision, p_good=scored["p_good"],
               model_version=scored["model_version"], letter=letter)
        # Approved loans join the book, which the nightly job re-scores.
        if decision == "approve":
            REDIS.lpush("book", json.dumps(features))
            REDIS.ltrim("book", 0, 19_999)   # keep the book to the last 20,000 loans
            REDIS.zadd("approved", {app_id: time.time()})   # when the loan started
    except Exception as error:  # noqa: BLE001 - any other failure ends the application in error
        finish("error", reason=type(error).__name__)


def worker() -> None:
    conn = None
    with httpx.Client(timeout=10) as http:
        while True:
            # One database connection per thread; reopened if it was lost.
            if conn is None or conn.closed:
                try:
                    conn = audit.connect()
                except psycopg.Error:
                    time.sleep(2)   # the database is not up yet: try again shortly
                    continue
            # Wait up to 5 s for work; several workers share one queue safely.
            item = REDIS.blpop("queue:decisions", timeout=5)
            if item:
                process(conn, http, item[1])


def main() -> None:
    start_http_server(9100)        # Prometheus scrapes this worker on :9100
    # The trail's tables, created once before any worker starts.
    while True:
        try:
            with audit.connect() as conn:
                audit.init(conn)
            break
        except psycopg.Error:
            time.sleep(2)   # PostgreSQL still starting
    for _ in range(WORKERS):
        threading.Thread(target=worker, daemon=True).start()
    # The main thread only reports the queue and the level.
    while True:
        QUEUE_DEPTH.set(REDIS.llen("queue:decisions"))
        LEVEL.set(degradation_level())
        time.sleep(2)


if __name__ == "__main__":
    main()
