import json
import re
from pathlib import Path

import joblib
import numpy as np

from .train import FEATURES, MODELS, train

LABELS = ['Repayment burden', 'Mobile money inflow', 'Salaried', 'Self-employed',
          'Farmer', 'Identity checks passed']
NIN_RE = re.compile(r'^C[MF][0-9A-Z]{12}$')


def nin_ok(value):
    return bool(NIN_RE.match(str(value or '').replace(' ', '').upper()))


def num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def build_features(a):
    income = num(a.get('income'))
    months = num(a.get('tenure'), 12) or 12
    amount = num(a.get('amount'))
    debt = num(a.get('debt'))
    momo = num(a.get('momo'))

    payment = amount * (1 + 0.24 * months / 12) / months
    burden = min((payment + debt) / income, 1.5) if income else 1.5
    momo_ratio = min(momo / income, 1.5) if income else 0.0
    lti = min(amount / (income * 12), 3.0) if income else 3.0
    verified = (int(nin_ok(a.get('nin'))) + int(num(a.get('idQ')) >= 15)
                + int(bool(a.get('selfieTs'))) + int(bool(a.get('loc'))))
    emp = a.get('emp')

    row = {'burden': burden, 'momo_ratio': momo_ratio, 'salaried': int(emp == 'salaried'),
           'self': int(emp == 'self'), 'farmer': int(emp == 'farmer'), 'verified': verified}
    return row, payment, [burden, momo_ratio, lti]


class CreditModel:
    def __init__(self):
        if not (MODELS / 'credit_model.joblib').exists():
            train()
        self.clf = joblib.load(MODELS / 'credit_model.joblib')
        self.iso = joblib.load(MODELS / 'anomaly_model.joblib')
        self.mean = np.array(json.loads((MODELS / 'meta.json').read_text())['mean'])

    def score(self, application):
        row, payment, anomaly_row = build_features(application)
        x = np.array([[row[k] for k in FEATURES]], dtype=float)
        p = float(self.clf.predict_proba(x)[0][1])
        contrib = self.clf.coef_[0] * (x[0] - self.mean)
        parts = [{'name': LABELS[i], 'value': round(float(contrib[i]), 3)} for i in range(len(FEATURES))]
        unusual = int(self.iso.predict([anomaly_row])[0]) == -1
        return {'score': int(round(300 + 550 * p)), 'probability': round(p, 4),
                'parts': parts, 'payment': int(round(payment)), 'unusual': unusual}
