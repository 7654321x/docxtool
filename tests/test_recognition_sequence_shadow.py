"""Offline sequence-learning Shadow: opt-in, data-safe and non-authoritative."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from docxtool.document.recognition.shadow_sequence import (
    ShadowObservation, observation_from_features, train_shadow, compare_shadow,
)


def row(*tokens):
    return ShadowObservation(tuple(tokens))


def sample(title="heading1"):
    # Only bounded structural categories. Never raw document text or IDs.
    return (
        (row("position:front", "bold:yes", "style:heading1"), title),
        (row("position:body", "bold:no", "style:other"), "body"),
        (row("position:body", "bold:no", "style:other"), "body"),
    )


def test_shadow_is_deterministic_and_keeps_training_data_out_of_weights():
    docs = [sample(), sample(), sample()]
    a = train_shadow(docs, epochs=12)
    b = train_shadow(docs, epochs=12)
    assert a == b
    assert a.predict([r for r, _ in sample()]) == tuple(t for _, t in sample())
    assert all(k[0] in ("emission", "transition") for k, _ in a.weights)
    assert compare_shadow(a, [sample()])["accuracy"] == 1.0
    assert compare_shadow(a, [])["accuracy"] is None


def test_shadow_observes_only_safe_structural_categories():
    features = SimpleNamespace(
        text_length=11, style_name="标题 1", is_centered=True, is_bold=True,
        native_numbering_present=False, heading_shape_level=1,
        title_shape_score=0.9, compact_text="张三个人简历2026-10-11",
    )
    seen = observation_from_features(features, position=0, total=50)
    assert "style:heading1" in seen.features
    assert "front:yes" in seen.features
    assert "position:front" in seen.features
    assert "张三" not in repr(seen)
    with pytest.raises(ValueError, match="SHADOW_UNSAFE_FEATURE"):
        ShadowObservation(("raw:身份证号",))
    with pytest.raises(ValueError, match="SHADOW_UNSAFE_FEATURE"):
        ShadowObservation(("style:johnsmith",))
    with pytest.raises(ValueError, match="SHADOW_UNSAFE_FEATURE"):
        ShadowObservation(("position:private_identifier",))
    with pytest.raises(ValueError, match="SHADOW_POSITION_INVALID"):
        observation_from_features(features, position=51, total=50)


def test_shadow_rejects_non_semantic_labels():
    with pytest.raises(ValueError, match="SHADOW_LABEL_INVALID"):
        train_shadow([((row("style:other"), "张三私人内容"),)])
    with pytest.raises(ValueError, match="SHADOW_LABEL_INVALID"):
        train_shadow([((row("style:other"), "johnsmith"),)])
    with pytest.raises(ValueError, match="SHADOW_TRAINING_DATA_INVALID"):
        train_shadow([])


def test_training_does_not_modify_authoritative_types():
    originals = [SimpleNamespace(type_id="body"), SimpleNamespace(type_id="heading1")]
    before = tuple(p.type_id for p in originals)
    model = train_shadow([sample(), sample()], epochs=10)
    model.predict(tuple(r for r, _ in sample()))
    assert tuple(p.type_id for p in originals) == before
