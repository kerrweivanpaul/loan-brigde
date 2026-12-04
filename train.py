import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split

MODELS = Path(__file__).resolve().parent.parent / 'models'
FEATURES = ['burden', 'momo_ratio', 'salaried', 'self', 'farmer', 'verified']


def make_data(n=8000, seed=7):
    rng = np.random.default_rng(seed)
    burden = np.clip(rng.normal(0.55, 0.3, n), 0.05, 1.5)
    momo = np.clip(rng.normal(0.7, 0.35, n), 0, 1.5)
    emp = rng.choice(['salaried', 'self', 'farmer', 'other'], n, p=[0.25, 0.45, 0.15, 0.15])
    verified = rng.integers(0, 5, n)
    lti = np.clip(rng.lognormal(-1.8, 0.6, n), 0.01, 3)

    X = np.column_stack([burden, momo, emp == 'salaried', emp == 'self', emp == 'farmer', verified]).astype(float)
    z = (0.9 - 3.4 * (burden - 0.55) + 1.1 * (momo - 0.7) + 0.8 * (emp == 'salaried')
         + 0.3 * (emp == 'self') + 0.1 * (emp == 'farmer') + 0.45 * (verified - 2.4)
         + rng.normal(0, 0.6, n))
    y = (rng.random(n) < 1 / (1 + np.exp(-z))).astype(int)
    return X, y, np.column_stack([burden, momo, lti])


def train():
    MODELS.mkdir(exist_ok=True)
    X, y, A = make_data()

    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=1)
    clf = LogisticRegression(C=10, max_iter=1000).fit(Xtr, ytr)
    auc = roc_auc_score(yte, clf.predict_proba(Xte)[:, 1])

    iso = IsolationForest(n_estimators=200, contamination=0.03, random_state=1).fit(A)

    joblib.dump(clf, MODELS / 'credit_model.joblib')
    joblib.dump(iso, MODELS / 'anomaly_model.joblib')
    meta = {'features': FEATURES, 'mean': X.mean(axis=0).tolist(), 'auc': round(float(auc), 3)}
    (MODELS / 'meta.json').write_text(json.dumps(meta, indent=2))
    print('Credit model AUC:', meta['auc'])
    return meta


if __name__ == '__main__':
    train()
