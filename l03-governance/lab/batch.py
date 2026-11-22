"""The nightly job: re-score every approved loan in the book.

A lender re-scores its book so that risk teams see which loans have become
risky since approval. Nobody waits on the job, so its health is not latency:
it is whether it finished, and finished before people needed its result.

In the lab, a "night" lasts BATCH_INTERVAL seconds (300 by default) and the
result is due BATCH_DEADLINE seconds after the start (120 by default).
"""

import json
import os
import time

import httpx
from prometheus_client import Counter, Gauge, start_http_server

from lab.common import REDIS, fault_on

SCORER = os.environ.get("SCORER_URL", "http://scorer:8000")
INTERVAL = int(os.environ.get("BATCH_INTERVAL", "300"))
DEADLINE = int(os.environ.get("BATCH_DEADLINE", "120"))
CHUNK = 500   # loans per request to the scorer

RUNS = Counter("batch_runs_total", "Re-scoring runs, by result", ["outcome"])
LAST_SUCCESS = Gauge("batch_last_success_timestamp_seconds", "When the last run succeeded (Unix time)")
DURATION = Gauge("batch_duration_seconds", "How long the last run took")
ROWS = Counter("batch_rows_scored_total", "Loans re-scored")
AT_RISK = Gauge("book_at_risk_ratio", "Share of the book now scoring below the decline threshold")


def run_once(http: httpx.Client) -> None:
    start = time.time()
    book = [json.loads(item) for item in REDIS.lrange("book", 0, -1)]   # every approved loan
    scores = []
    # The book in chunks: one request for 20,000 loans would time out.
    for i in range(0, len(book), CHUNK):
        if fault_on("batch-fails") and i >= len(book) // 2:
            raise RuntimeError("crashed half-way through the book")
        reply = http.post(f"{SCORER}/score_batch", json={"rows": book[i:i + CHUNK]})
        scores += reply.raise_for_status().json()["p_good"]
        ROWS.inc(len(book[i:i + CHUNK]))
    took = time.time() - start   # seconds, compared with the deadline below
    DURATION.set(took)
    AT_RISK.set(sum(p < 0.45 for p in scores) / len(scores) if scores else 0)
    # Finishing late is a failure of its own: the risk team read stale figures.
    if took > DEADLINE:
        RUNS.labels("late").inc()
    else:
        RUNS.labels("success").inc()
        LAST_SUCCESS.set(time.time())


def main() -> None:
    start_http_server(9100)
    # Until the first success, "last success" is the job's start: a job that
    # never succeeds then shows its age growing, rather than no data at all.
    LAST_SUCCESS.set(time.time())
    # A long timeout: a chunk of 500 loans is slower than one application.
    with httpx.Client(timeout=60) as http:
        while True:
            started = time.time()
            try:
                run_once(http)
            except Exception:  # noqa: BLE001 - a crashed run is recorded and the next one tried
                RUNS.labels("failed").inc()
            # Start the next run one interval after this one started.
            time.sleep(max(0, INTERVAL - (time.time() - started)))


if __name__ == "__main__":
    main()
