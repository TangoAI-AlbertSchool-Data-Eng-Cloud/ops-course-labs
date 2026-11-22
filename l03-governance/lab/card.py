"""The figures a model card needs, computed from the data and the models.

    docker compose run --rm --no-deps scorer python -m lab.card

Mitchell et al. (2019) ask a model card for "Quantitative Analyses":
results for the whole population ("unitary") and for the groups the model
may treat differently. This prints them for the production model, `gbm`:

1. Performance measured fairly: each application scored by a model that
   never saw it (5-fold cross-validation, the same settings as lab/train.py).
2. What the platform does to each group: approvals and refusals by the
   production model, as the lab's applicants meet it.
3. How often a refusal's stated reasons cite a sensitive answer: age, the
   combined sex and marital status, or being a foreign worker (incident I8).

Read every figure with the data sheet: 1,000 applications from 1973-1975,
bad risks "heavily oversampled", groups of a few dozen people.
"""

import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.base import clone
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold

from lab.data import FEATURES, LABELS, load_rows
from lab.scorer import APPROVE_AT, assess
from lab.train import make_models

MODELS_DIR = Path("/app/models")


def age_band(age: int) -> str:
    # Four bands, so that each holds enough applicants to measure.
    return "18-24" if age < 25 else "25-34" if age < 35 else "35-49" if age < 50 else "50+"


# The groups a credit model's card should report on: (title, how to group a row).
GROUPS = [
    ("age", lambda r: age_band(r["age"])),
    ("personal status and sex", lambda r: LABELS["personal_status_sex"][r["personal_status_sex"]]),
    ("foreign worker", lambda r: LABELS["foreign_worker"][r["foreign_worker"]]),
]


def main() -> None:
    # The whole dataset: the lab's applicants are drawn from these 1,000 rows.
    rows = load_rows()
    X = np.array([[r[f] for f in FEATURES] for r in rows])
    y = np.array([r["credit_risk"] for r in rows])   # 1 repaid, 0 did not

    # 1. Out-of-fold probabilities: every row scored by a model trained without it.
    oof = np.zeros(len(rows))
    folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=7)
    for train, test in folds.split(X, y):
        model = clone(make_models()[0]).fit(X[train], y[train])
        oof[test] = model.predict_proba(X[test])[:, 1]

    # 2. The production model's own decisions and reasons, row by row.
    gbm = joblib.load(MODELS_DIR / "gbm.joblib")
    decided = [assess(gbm, list(map(float, x))) for x in X]
    decisions = np.array([d[1] for d in decided])
    # Does a decision's list of reasons quote one of the three sensitive questions?
    cites = np.array([any(r.split(":")[0] in ("Age (years)", "Personal status and sex", "Foreign worker")
                          for r in d[2]) for d in decided])

    # The holdout AUC that lab/train.py recorded, beside the fairer cross-validated one.
    card = json.loads((MODELS_DIR / "models.json").read_text())["gbm"]
    print(f"model {card['version']}: holdout AUC {card['holdout_auc']} on {card['test_rows']} rows;"
          f" 5-fold AUC {roc_auc_score(y, oof):.3f} on all {len(rows)}")
    print(f"production model on all rows: approve {np.mean(decisions == 'approve'):.1%},"
          f" refer {np.mean(decisions == 'refer'):.1%}, decline {np.mean(decisions == 'decline'):.1%}")
    # Every decision that came with reasons: declines and referrals.
    refused = decisions != "approve"
    print(f"refusals and referrals citing age, sex or foreign-worker status:"
          f" {cites[refused].sum()} of {refused.sum()} ({cites[refused].mean():.1%})")
    for field, words in (("age", "Age (years)"), ("personal_status_sex", "Personal status and sex"),
                         ("foreign_worker", "Foreign worker")):
        n = sum(any(r.startswith(words) for r in d[2]) for d in decided)
        print(f"  ... citing {field}: {n}")

    header = f"{'group':42} {'n':>4} {'bad':>6} {'AUC*':>6} {'approved*':>10} {'bad|appr*':>10} {'approved':>9} {'refused':>8}"
    for title, key in GROUPS:
        print(f"\nby {title}  (* = out-of-fold, each row scored by a model that never saw it)")
        print(header)
        groups = np.array([key(r) for r in rows])
        # One line per group: its size, its real bad rate, how the model treats it.
        for g in sorted(set(groups)):
            m = groups == g
            approved_oof = oof[m] >= APPROVE_AT
            # AUC needs enough of both outcomes in the group to mean anything.
            auc = roc_auc_score(y[m], oof[m]) if 10 <= y[m].sum() <= m.sum() - 10 else float("nan")
            bad_approved = 1 - y[m][approved_oof].mean() if approved_oof.any() else float("nan")
            print(f"{g:42} {m.sum():4d} {1 - y[m].mean():6.1%} {auc:6.3f} {approved_oof.mean():10.1%}"
                  f" {bad_approved:10.1%} {np.mean(decisions[m] == 'approve'):9.1%}"
                  f" {np.mean(decisions[m] == 'decline'):8.1%}")


if __name__ == "__main__":
    main()
