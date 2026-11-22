"""The audit trail: every decision, recorded so that nobody can quietly change it.

Two tables in PostgreSQL:

* `decisions`: what was decided, for whom, from what, by which model, with
  which letter. Personal data lives here, and only here, so it can be erased.
* `audit_chain`: one row per decision, holding no personal data: the
  decision's hash, and a hash that also covers the previous row. Change or
  delete any decision, or any row, and every hash after it stops matching.

Each decision's hash is computed with a random salt kept beside the
decision. Erasing a person's decision deletes its personal fields AND that
salt: the chain stays whole and verifiable, and nothing left in it can be
linked back to the person (EDPB Guidelines 02/2025, paragraphs 52 and 103).

    docker compose exec decider python -m lab.audit verify
    docker compose exec decider python -m lab.audit find A12345678
    docker compose exec decider python -m lab.audit show <app_id>
    docker compose exec decider python -m lab.audit head
    docker compose exec decider python -m lab.audit erase A12345678
"""

import hashlib
import json
import os
import secrets
import sys
import time
from datetime import datetime, timezone

import psycopg
from psycopg.types.json import Jsonb

from lab.data import FEATURES, LABELS, QUESTIONS

DSN = os.environ.get("AUDIT_DSN", "postgresql://lab:lab@postgres:5432/credit")
# How long a decision must be kept before it may be erased. Lab time: 900 s
# stands for the years a lender keeps credit files (the AI Act asks for at
# least six months of logs, Article 26(6); financial law usually asks more).
RETENTION = int(os.environ.get("RETENTION_SECONDS", "900"))
GENESIS = "0" * 64   # what the first row's "previous hash" is
WIDTH = max(len(q) for q in QUESTIONS.values()) + 2   # lines the answers up in `show`

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    app_id        text PRIMARY KEY,
    applicant_ref text,              -- personal: erased on request
    recorded_at   text NOT NULL,     -- ISO 8601, UTC, as hashed
    form_version  text NOT NULL,
    model_version text NOT NULL,
    letter_version text NOT NULL,
    features      jsonb,             -- personal: the 20 answers, as codes
    p_good        double precision,
    decision      text NOT NULL,
    reasons       jsonb,             -- personal: they quote the answers
    letter        text,              -- personal
    salt          bytea,             -- deleted with the personal fields
    erased_at     text
);
CREATE TABLE IF NOT EXISTS audit_chain (
    seq          bigint PRIMARY KEY,   -- 1, 2, 3 ... with no gaps
    app_id       text NOT NULL,
    recorded_at  text NOT NULL,
    record_hash  text NOT NULL,        -- sha256(salt + the decision's content)
    prev_hash    text NOT NULL,        -- the previous row's chain_hash
    chain_hash   text NOT NULL         -- sha256 of this row, previous hash included
);
"""

# The fields a decision's hash covers, in a fixed order: change any one of
# them and the hash changes.
HASHED = ("app_id", "applicant_ref", "recorded_at", "form_version", "model_version",
          "letter_version", "features", "p_good", "decision", "reasons", "letter")


def connect() -> psycopg.Connection:
    # Autocommit: a statement outside a `with conn.transaction()` block is
    # its own transaction, and every block below is a real BEGIN ... COMMIT.
    return psycopg.connect(DSN, autocommit=True)


def init(conn) -> None:
    """Create the two tables if they are not there yet."""
    # Safe to run at every start: CREATE TABLE IF NOT EXISTS changes nothing that exists.
    with conn.transaction():
        conn.execute(SCHEMA)


def record_hash(salt: bytes, record: dict) -> str:
    # Sorted keys and fixed separators: the same content always gives the
    # same text, so the same hash, whichever process computes it.
    content = json.dumps({k: record[k] for k in HASHED}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(salt + content.encode()).hexdigest()


def chain_hash(seq: int, app_id: str, recorded_at: str, rec_hash: str, prev: str) -> str:
    # The previous row's hash is part of this row's: that is what makes it a chain.
    return hashlib.sha256(f"{seq}|{app_id}|{recorded_at}|{rec_hash}|{prev}".encode()).hexdigest()


def append(conn, record: dict) -> int:
    """Record one decision and chain it. Returns its sequence number.

    One transaction: either the decision and its chain row are both stored,
    or neither is. The advisory lock makes appends one at a time, across
    every worker, so two decisions can never claim the same place.
    """
    record = {**record, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="microseconds")}
    salt = secrets.token_bytes(16)
    rec_hash = record_hash(salt, record)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(42)")
        last = conn.execute("SELECT seq, chain_hash FROM audit_chain ORDER BY seq DESC LIMIT 1").fetchone()
        seq, prev = (last[0] + 1, last[1]) if last else (1, GENESIS)
        conn.execute(
            "INSERT INTO decisions (app_id, applicant_ref, recorded_at, form_version, model_version,"
            " letter_version, features, p_good, decision, reasons, letter, salt)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (record["app_id"], record["applicant_ref"], record["recorded_at"], record["form_version"],
             record["model_version"], record["letter_version"], Jsonb(record["features"]),
             record["p_good"], record["decision"], Jsonb(record["reasons"]), record["letter"], salt))
        conn.execute(
            "INSERT INTO audit_chain VALUES (%s,%s,%s,%s,%s,%s)",
            (seq, record["app_id"], record["recorded_at"], rec_hash, prev,
             chain_hash(seq, record["app_id"], record["recorded_at"], rec_hash, prev)))
    return seq


def _decision(conn, app_id: str) -> dict | None:
    # One decision as a dict, or None if the row is gone.
    row = conn.execute(f"SELECT {', '.join(HASHED)}, salt, erased_at FROM decisions WHERE app_id = %s",
                       (app_id,)).fetchone()
    return dict(zip(HASHED + ("salt", "erased_at"), row)) if row else None


def verify(conn, anchor: str | None = None) -> bool:
    """Walk the whole chain; report the first row that does not match."""
    prev, rows, erased = GENESIS, 0, 0
    anchor_seq, anchor_hash = (int(anchor.split(":")[0]), anchor.split(":")[1]) if anchor else (None, None)
    for seq, app_id, at, rec_hash, prev_hash, ch in conn.execute(
            "SELECT * FROM audit_chain ORDER BY seq"):
        rows += 1
        # 1. The row must sit right after the previous one and point at it.
        if seq != rows or prev_hash != prev:
            return _broken(seq, "a row is missing or out of order before this one")
        # 2. The row's own hash must match its content.
        if chain_hash(seq, app_id, at, rec_hash, prev_hash) != ch:
            return _broken(seq, "the chain row itself was changed")
        # 3. The decision it points at must still give the same hash, unless erased.
        decision = _decision(conn, app_id)
        if decision is None:
            return _broken(seq, f"decision {app_id} was deleted")
        if decision["erased_at"]:
            erased += 1
        elif record_hash(bytes(decision["salt"]), decision) != rec_hash:
            return _broken(seq, f"decision {app_id} was changed after it was recorded")
        if anchor_seq == seq and anchor_hash != ch:
            return _broken(seq, "the chain was rewritten since the anchor was taken")
        prev = ch
    if anchor_seq and anchor_seq > rows:
        return _broken(anchor_seq, "rows after this one were removed since the anchor was taken")
    print(f"chain intact: {rows} decisions, {erased} of them erased, head {prev[:16]}...")
    return True


def _broken(seq: int, why: str) -> bool:
    # Only the FIRST break is reported: every row after it fails too.
    print(f"CHAIN BROKEN at row {seq}: {why}")
    return False


def head(conn) -> None:
    """The latest row: write it down somewhere else, and verify against it later."""
    row = conn.execute("SELECT seq, chain_hash, recorded_at FROM audit_chain ORDER BY seq DESC LIMIT 1").fetchone()
    print(f"{row[0]}:{row[1]}  (recorded {row[2]})" if row else "the chain is empty")


def find(conn, applicant_ref: str) -> None:
    """Every decision recorded for one applicant, oldest first."""
    rows = conn.execute("SELECT app_id, recorded_at, decision, model_version FROM decisions"
                        " WHERE applicant_ref = %s ORDER BY recorded_at", (applicant_ref,)).fetchall()
    for row in rows:
        print("  ".join(str(v) for v in row))
    if not rows:
        print("no decision recorded for", applicant_ref)


def show(conn, app_id: str) -> None:
    """Everything recorded about one decision, and whether it still verifies."""
    decision = _decision(conn, app_id)
    link = conn.execute("SELECT seq, record_hash FROM audit_chain WHERE app_id = %s", (app_id,)).fetchone()
    if decision is None or link is None:
        sys.exit(f"no decision {app_id} in the trail")
    for key in HASHED + ("erased_at",):
        value = decision[key]
        if key == "features" and value:
            # The answers as the applicant gave them, in the form's own words.
            print("answers")
            for f in FEATURES:
                shown = LABELS[f][value[f]] if f in LABELS else value[f]
                print(f"  {QUESTIONS[f] + ':':{WIDTH}} {shown}")
            continue
        print(f"{key:15} {json.dumps(value) if isinstance(value, (dict, list)) else value}")
    if decision["erased_at"]:
        print(f"\nrow {link[0]} of the chain: content erased; the chain row and its hash remain")
    else:
        ok = record_hash(bytes(decision["salt"]), decision) == link[1]
        print(f"\nrow {link[0]} of the chain: {'matches what was recorded' if ok else 'DOES NOT MATCH'}")


def erase(conn, applicant_ref: str) -> None:
    """Erase one person's decisions, once their retention period is over."""
    now = time.time()
    # Every decision this applicant ever had, each checked against its own retention.
    rows = conn.execute("SELECT app_id, recorded_at FROM decisions WHERE applicant_ref = %s",
                        (applicant_ref,)).fetchall()
    if not rows:
        sys.exit(f"no decision recorded for {applicant_ref}")
    with conn.transaction():
        for app_id, at in rows:
            kept_until = datetime.fromisoformat(at).timestamp() + RETENTION
            if now < kept_until:
                # A record the lender must keep is not erased on request
                # (GDPR Article 17(3)(b)); it is erased when the duty ends.
                print(f"{app_id}: kept, the lender must keep it for {int(kept_until - now)} s more")
                continue
            conn.execute("UPDATE decisions SET applicant_ref = NULL, features = NULL, reasons = NULL,"
                         " letter = NULL, p_good = NULL, salt = NULL, erased_at = %s WHERE app_id = %s",
                         (datetime.now(timezone.utc).isoformat(timespec="seconds"), app_id))
            print(f"{app_id}: erased (decision, model and form version kept; nothing personal)")


def main(args: list[str]) -> None:
    usage = "usage: python -m lab.audit [verify [<seq>:<hash>] | head | find <ref> | show <app_id> | erase <ref>]"
    with connect() as conn:
        init(conn)
        if args[:1] == ["verify"] and len(args) <= 2:
            sys.exit(0 if verify(conn, args[1] if len(args) == 2 else None) else 1)
        commands = {"head": (head, 1), "find": (find, 2), "show": (show, 2), "erase": (erase, 2)}
        if not args or args[0] not in commands or len(args) != commands[args[0]][1]:
            sys.exit(usage)
        commands[args[0]][0](conn, *args[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
