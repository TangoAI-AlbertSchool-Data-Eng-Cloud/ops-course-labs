"""Train the scorer's two models, once, when the image is built.

    python -m lab.train

Two models, because the degradation hierarchy needs a fallback that is
simpler than the main model and fails differently:

* `gbm`: gradient-boosted trees, the model in production;
* `scorecard`: a logistic regression, the classic credit scorecard, used when
  the platform is degraded to level 3.

Training is deterministic (fixed seeds), so every student's lab scores the
same application the same way.
"""

import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.compose import ColumnTransformer

from lab.data import FEATURES, LABELS, NUMERIC, load_rows

MODELS_DIR = Path("/app/models")

# The version each model reports with every decision. A decision that cannot
# be traced back to the model version that made it cannot be explained later.
VERSIONS = {"gbm": "gbm-2026.11.0", "scorecard": "scorecard-2026.11.0"}


def make_models():
    """The two models, untrained. Also used by lab/card.py to re-train them
    on parts of the data and measure them on the rest."""
    # Categorical fields are codes, not quantities: "purpose 4" is not twice
    # "purpose 2". The trees are told so; the scorecard one-hot encodes them.
    categorical = [i for i, f in enumerate(FEATURES) if f in LABELS]
    numeric = [i for i, f in enumerate(FEATURES) if f in NUMERIC]

    gbm = HistGradientBoostingClassifier(
        max_iter=200, learning_rate=0.05, max_depth=3,
        categorical_features=categorical, random_state=7)
    scorecard = make_pipeline(
        ColumnTransformer([
            ("codes", OneHotEncoder(handle_unknown="ignore"), categorical),
            ("numbers", StandardScaler(), numeric),
        ]),
        LogisticRegression(max_iter=1000),
    )
    return gbm, scorecard


def main() -> None:
    rows = load_rows()
    X = np.array([[r[f] for f in FEATURES] for r in rows])
    y = np.array([r["credit_risk"] for r in rows])  # 1 = good, 0 = bad

    # Hold out a fifth to measure each model on rows it never saw.
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=7, stratify=y)

    gbm, scorecard = make_models()
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    card = {}
    for name, model in (("gbm", gbm), ("scorecard", scorecard)):
        model.fit(X_train, y_train)
        auc = roc_auc_score(y_test, model.predict_proba(X_test)[:, 1])
        joblib.dump(model, MODELS_DIR / f"{name}.joblib")
        # A first, minimal record of what was trained: lesson 3 turns this
        # into a model card.
        card[name] = {"version": VERSIONS[name], "holdout_auc": round(float(auc), 3),
                      "train_rows": int(len(y_train)), "test_rows": int(len(y_test))}
        print(f"{name}: holdout AUC {auc:.3f}")

    (MODELS_DIR / "models.json").write_text(json.dumps(card, indent=2))


if __name__ == "__main__":
    main()
