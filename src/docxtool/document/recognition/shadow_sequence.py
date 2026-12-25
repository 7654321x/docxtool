"""Optional offline structured-perceptron Shadow for document paragraph types.

CRF-inspired first-order sequence scoring, not a CRF or a production classifier.
No model files, network, runtime dependencies, document text or persisted data.
Callers explicitly pass *shape-only* observations and independently labeled
training data; the authoritative Official/Paper decoders never import this.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable, Sequence, Tuple

from .model import ParagraphType


_VALID_LABEL = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_OFFICIAL_LABELS = frozenset(item.value for item in ParagraphType)
_BOOLEAN_BINS = frozenset({"yes", "no"})
_LEVEL_BINS = frozenset({"1", "2", "3", "4", "none"})
_ALLOWED_BINS = {
    "position": frozenset({"front", "body", "tail"}),
    "length": frozenset({"empty", "short", "medium", "long"}),
    "center": _BOOLEAN_BINS,
    "bold": _BOOLEAN_BINS,
    "native": _BOOLEAN_BINS,
    "heading": _LEVEL_BINS,
    "number": _LEVEL_BINS,
    "style": frozenset({"heading1", "heading2", "heading3", "heading4", "other"}),
    "colon": _BOOLEAN_BINS,
    "date": _BOOLEAN_BINS,
    "recipient": _BOOLEAN_BINS,
    "attachment": _BOOLEAN_BINS,
    "signature": _BOOLEAN_BINS,
    "source": _BOOLEAN_BINS,
    "terminal": _BOOLEAN_BINS,
    "front": _BOOLEAN_BINS,
}


def _safe_feature(value: str) -> bool:
    kind, separator, bucket = value.partition(":")
    return bool(separator and bucket in _ALLOWED_BINS.get(kind, ()))
# These are stable semantic *shapes*, not user words or raw paragraph content.
_START = "<START>"


@dataclass(frozen=True)
class ShadowObservation:
    features: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.features or len(self.features) > 32:
            raise ValueError("SHADOW_FEATURE_COUNT_INVALID")
        if any(not _safe_feature(item) for item in self.features):
            raise ValueError("SHADOW_UNSAFE_FEATURE")


def observation_from_features(item, *, position: int, total: int) -> ShadowObservation:
    """Convert pre-extracted physical/structural facts into privacy-safe bins."""
    if total < 1 or not 0 <= position < total:
        raise ValueError("SHADOW_POSITION_INVALID")
    length = int(getattr(item, "text_length", 0) or 0)
    style = str(getattr(item, "style_name", "") or "").strip().casefold()
    style_match = re.fullmatch(r"(?:heading|标题)\s*([1-4])", style)
    native = getattr(item, "native_numbering_level", None)
    heading = getattr(item, "heading_shape_level", None)
    return ShadowObservation((
        "position:" + ("front" if position < 5 else "tail" if position + 5 >= total else "body"),
        "length:" + ("empty" if length == 0 else "short" if length <= 24 else "medium" if length <= 80 else "long"),
        "center:" + ("yes" if getattr(item, "is_centered", False) else "no"),
        "bold:" + ("yes" if getattr(item, "is_bold", False) else "no"),
        "native:" + ("yes" if getattr(item, "native_numbering_present", False) else "no"),
        "heading:" + (str(heading) if heading in (1, 2, 3, 4) else "none"),
        "number:" + (str(native) if native in (1, 2, 3, 4) else "none"),
        "style:" + ("heading" + style_match.group(1) if style_match else "other"),
        "colon:" + ("yes" if getattr(item, "contains_colon", False) else "no"),
        "date:" + ("yes" if getattr(item, "date_match", False) else "no"),
        "recipient:" + ("yes" if getattr(item, "recipient_match", False) else "no"),
        "attachment:" + ("yes" if getattr(item, "attachment_note_match", False) else "no"),
        "signature:" + ("yes" if getattr(item, "signature_org_match", False) else "no"),
        "source:" + ("yes" if getattr(item, "source_note_match", False) else "no"),
        "terminal:" + ("yes" if getattr(item, "ends_with_sentence_punctuation", False) else "no"),
        "front:" + ("yes" if getattr(item, "title_shape_score", 0.0) >= 0.75 else "no"),
    ))


WeightKey = Tuple[str, str, str]


@dataclass(frozen=True)
class ShadowSequenceModel:
    """Compact read-only training result, supplied explicitly by caller."""
    labels: tuple[str, ...]
    weights: tuple[tuple[WeightKey, float], ...]

    def predict(self, observations: Sequence[ShadowObservation]) -> tuple[str, ...]:
        return _decode(observations, self.labels, dict(self.weights))


def _decode(
    observations: Sequence[ShadowObservation],
    labels: tuple[str, ...],
    weights: dict[WeightKey, float],
) -> tuple[str, ...]:
    if not observations:
        return ()
    paths: dict[str, tuple[float, tuple[str, ...]]] = {}
    for row in observations:
        following: dict[str, tuple[float, tuple[str, ...]]] = {}
        for label in labels:
            emission = sum(weights.get(("emission", label, f), 0.0) for f in row.features)
            predecessors = paths.items() if paths else ((_START, (0.0, ())),)
            variants = (
                (score + emission + weights.get(("transition", prev, label), 0.0), sequence + (label,))
                for prev, (score, sequence) in predecessors
            )
            following[label] = min(variants, key=lambda p: (-p[0], p[1]))
        paths = following
    return min(paths.values(), key=lambda p: (-p[0], p[1]))[1]


def train_shadow(
    documents: Iterable[Sequence[tuple[ShadowObservation, str]]],
    *,
    epochs: int = 8,
) -> ShadowSequenceModel:
    """Train deterministic structured perceptron on independently labeled data.

    Use a separate holdout for evaluation. In-sample accuracy is not evidence
    of deployability; no labels or weights influence production recognition.
    """
    examples = [tuple(doc) for doc in documents]
    if not 1 <= epochs <= 50 or not examples or any(not doc for doc in examples):
        raise ValueError("SHADOW_TRAINING_DATA_INVALID")
    labels = tuple(sorted({label for doc in examples for _, label in doc}))
    if any(not _VALID_LABEL.fullmatch(label) or label not in _OFFICIAL_LABELS for label in labels):
        raise ValueError("SHADOW_LABEL_INVALID")
    if len(labels) > 64:
        raise ValueError("SHADOW_LABEL_COUNT_INVALID")
    weights: dict[WeightKey, float] = {}
    for _ in range(epochs):
        for doc in examples:
            observations = tuple(row for row, _gold in doc)
            gold = tuple(gold for _row, gold in doc)
            predicted = _decode(observations, labels, weights)
            if predicted == gold:
                continue
            for types, sign in ((gold, 1.0), (predicted, -1.0)):
                previous = _START
                for row, label in zip(observations, types):
                    for feature in row.features:
                        key = ("emission", label, feature)
                        weights[key] = weights.get(key, 0.0) + sign
                    key = ("transition", previous, label)
                    weights[key] = weights.get(key, 0.0) + sign
                    previous = label
    return ShadowSequenceModel(labels, tuple(sorted(
        (key, value) for key, value in weights.items() if value
    )))


def compare_shadow(
    model: ShadowSequenceModel,
    independently_labeled: Iterable[Sequence[tuple[ShadowObservation, str]]],
) -> dict[str, object]:
    """Only confusion counts; caller owns train/holdout split and gold labels."""
    total = correct = 0
    confusion: dict[tuple[str, str], int] = {}
    for doc in independently_labeled:
        pairs = tuple(doc)
        predictions = model.predict(tuple(row for row, _ in pairs))
        for (_, expected), actual in zip(pairs, predictions):
            total += 1
            correct += actual == expected
            key = (expected, actual)
            confusion[key] = confusion.get(key, 0) + 1
    return {
        "evaluated": total,
        "matched": correct,
        "accuracy": correct / total if total else None,
        "confusion": tuple(sorted((gold, pred, count) for (gold, pred), count in confusion.items())),
    }


__all__ = [
    "ShadowObservation", "ShadowSequenceModel", "observation_from_features",
    "train_shadow", "compare_shadow",
]
