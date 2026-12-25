"""Public-recognition semantic equivalence after per-paragraph candidate reuse."""
from __future__ import annotations

import json

from docxtool.document.recognition import RecognitionConfig
from docxtool.document.recognition.decoding.pipeline import apply_recognition
from docxtool.document.recognition.candidates import DEFAULT_PROVIDERS


def _doc(count):
    from types import SimpleNamespace

    paras = []
    for i in range(count):
        text = (
            "关于有关工作的通知" if i == 0 else
            "川办〔2026〕8号" if i == 1 else
            "一、重点工作" if i % 23 == 0 else
            "一是加强学习。抓好落实。" if i % 17 == 0 else
            "围绕主要问题持续改进有关工作。"
        )
        paras.append(SimpleNamespace(
            text=text, original_text=text, type_id="body",
            features=SimpleNamespace(
                paragraph_index=i, alignment="", style_name="",
                bold=False, font_size_pt=None,
            ),
            meta={}, inline_tokens=[],
        ))
    return SimpleNamespace(paragraphs=paras, tables=[], doc_mode="NORMAL")


def _snapshot(document):
    return json.dumps({
        "types": [p.type_id for p in document.paragraphs],
        "metadata": [p.meta for p in document.paragraphs],
        "diagnostics": document.recognition_diagnostics,
    }, sort_keys=True, ensure_ascii=False, default=str)


def test_candidate_cache_same_result_as_uncached_providers(monkeypatch):
    from docxtool.document.recognition.decoding import pipeline

    actual = pipeline._candidates
    calls = []
    def wrapped(*args, **kwargs):
        calls.append(True)
        return actual(*args, **kwargs)
    monkeypatch.setattr(pipeline, "_candidates", wrapped)

    cached = _doc(200)
    apply_recognition(cached, RecognitionConfig(enable_diagnostics=True))
    cached_calls = len(calls)
    calls.clear()
    uncached = _doc(200)
    # A *list* disables default-registry caching; no side-effects suppressed.
    apply_recognition(
        uncached, RecognitionConfig(enable_diagnostics=True),
        providers=list(DEFAULT_PROVIDERS),
    )
    assert _snapshot(cached) == _snapshot(uncached)
    assert cached_calls < len(calls)
    assert cached_calls > 0




def test_default_cache_does_not_conflate_different_recent_type_histories(monkeypatch):
    """The bundled glossary provider reads more than previous_type."""
    from dataclasses import replace

    from docxtool.document.recognition.decoding import pipeline
    from docxtool.document.recognition.model import ParagraphType

    data = _doc(3)
    data.paragraphs[2].text = "术语：解释说明。"
    data.paragraphs[2].original_text = data.paragraphs[2].text
    real_prune = pipeline._prune_beams
    real_candidates = pipeline._candidates
    calls = []
    prune_count = 0

    def inject_two_histories(beams, width):
        nonlocal prune_count
        prune_count += 1
        selected, type_ranks, reason_ranks = real_prune(beams, width)
        if prune_count == 2:
            base = selected[0]
            return [
                replace(
                    base,
                    recent_types=(ParagraphType.GLOSSARY_ITEM, ParagraphType.BODY),
                    score=base.score + 0.1,
                ),
                replace(
                    base,
                    recent_types=(ParagraphType.BODY, ParagraphType.BODY),
                ),
            ], type_ranks, reason_ranks
        return selected, type_ranks, reason_ranks

    def record_candidates(*args, **kwargs):
        context = args[2]
        result = real_candidates(*args, **kwargs)
        if context.index == 2:
            calls.append((context.previous_types, tuple(c.paragraph_type for c in result)))
        return result

    monkeypatch.setattr(pipeline, "_prune_beams", inject_two_histories)
    monkeypatch.setattr(pipeline, "_candidates", record_candidates)
    apply_recognition(data, RecognitionConfig())

    assert len(calls) == 2, "default provider cache must distinguish recent histories"
    by_history = dict(calls)
    assert ParagraphType.GLOSSARY_ITEM in by_history[
        (ParagraphType.GLOSSARY_ITEM, ParagraphType.BODY)
    ]
    assert ParagraphType.GLOSSARY_ITEM not in by_history[
        (ParagraphType.BODY, ParagraphType.BODY)
    ]


def test_history_is_equivalent_without_detailed_trace():
    cached = _doc(75)
    reference = _doc(75)
    config = RecognitionConfig(enable_diagnostics=False)
    apply_recognition(cached, config)
    apply_recognition(reference, config, providers=list(DEFAULT_PROVIDERS))
    assert _snapshot(cached) == _snapshot(reference)
