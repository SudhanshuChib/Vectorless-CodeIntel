"""Model training and scoring."""

import pandas as pd


class BaseModel:
    """Common model interface."""

    def fit(self, df: pd.DataFrame) -> None:
        raise NotImplementedError

    def predict(self, df: pd.DataFrame) -> pd.Series:
        raise NotImplementedError


class ThresholdModel(BaseModel):
    """Trivial threshold-based classifier."""

    def __init__(self, threshold: float) -> None:
        self.threshold = threshold
        self.is_fitted = False

    def fit(self, df: pd.DataFrame) -> None:
        self.is_fitted = True

    def predict(self, df: pd.DataFrame) -> pd.Series:
        return (df.iloc[:, 0] > self.threshold).astype(int)


def train_model(features: pd.DataFrame, threshold: float) -> ThresholdModel:
    """Instantiate and fit a ThresholdModel."""
    model = ThresholdModel(threshold)
    model.fit(features)
    return model


async def score_async(model: ThresholdModel, df: pd.DataFrame) -> pd.Series:
    """Async wrapper around predict for streaming use cases."""
    return model.predict(df)
