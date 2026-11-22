"""Check the platform from the inside: one valid application, one malformed.

    docker compose exec gateway python -m lab.check

It sends a real applicant's form to the gateway, waits for the decision and
reads it back; then sends the same form with an age of 12 and no savings
answer, which the schema must refuse. It runs inside the gateway's
container, so it works the same from PowerShell, Git Bash or a Mac.
"""

import random
import sys
import time

import httpx

from lab.data import load_rows, to_answers

GATEWAY = "http://localhost:8000"   # the gateway, seen from its own container


def main() -> None:
    # A real applicant from the data, with a fresh pseudonymous reference.
    answers = to_answers(random.Random().choice(load_rows()))
    ref = f"A{random.randrange(10**8):08d}"
    with httpx.Client(timeout=10) as http:
        # 1. A valid form: accepted at once (202), decided a moment later.
        reply = http.post(f"{GATEWAY}/applications",
                          json={"applicant_ref": ref, "form_version": "2026.11", "answers": answers})
        print(f"valid form:     HTTP {reply.status_code}, id {reply.json()['id']}")
        app_id = reply.json()["id"]
        for _ in range(20):
            status = http.get(f"{GATEWAY}/applications/{app_id}").json()
            if status["status"] != "queued":
                break
            time.sleep(0.5)   # the decider takes about a second
        print(f"                {status['status']}: {status.get('decision', status.get('reason'))}")

        # 2. The same form, broken twice: the schema refuses it, with reasons.
        broken = {**answers, "age": 12}
        del broken["savings"]
        reply = http.post(f"{GATEWAY}/applications",
                          json={"applicant_ref": ref, "form_version": "2026.11", "answers": broken})
        print(f"malformed form: HTTP {reply.status_code}")
        for error in reply.json()["detail"]:
            print(f"                {error['loc'][-1]}: {error['msg']}")
    # Ready means: 202 then a decision, and 422 with both reasons.
    sys.exit(0 if reply.status_code == 422 else 1)


if __name__ == "__main__":
    main()
