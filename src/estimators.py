"""Small custom estimators.

They live in their own module so that saved (pickled) models can always be
re-loaded: the pickle only stores the class path `src.estimators.<Name>`.
"""
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.utils.class_weight import compute_sample_weight


class BalancedGradientBoosting(GradientBoostingClassifier):
    """GradientBoostingClassifier has no `class_weight` option.

    This subclass applies 'balanced' sample weights during `fit`, which is the
    gradient-boosting equivalent of `class_weight="balanced"`.
    """

    def fit(self, X, y, sample_weight=None):
        if sample_weight is None:
            sample_weight = compute_sample_weight("balanced", y)
        return super().fit(X, y, sample_weight=sample_weight)
