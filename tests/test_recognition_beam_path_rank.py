"""Equivalence guard for the optimized Beam tie-breaking implementation."""

from __future__ import annotations

import random

from docxtool.document.recognition.decoding.model import _Beam
from docxtool.document.recognition.decoding.pipeline import _prune_beams
from docxtool.document.recognition.model import ParagraphType, SectionKind


def test_ranked_beam_pruning_matches_full_history_comparator() -> None:
    """Different scores, equal scores, duplicate paths, and competing reasons."""
    rng = random.Random(20261008)
    candidate_types = tuple(ParagraphType)[:7]
    beams = [_Beam(0.0, (), (), ())]
    type_ranks = {(0, ""): 0}
    reason_ranks = {(0, ""): 0}

    for _ in range(75):
        children: list[_Beam] = []
        for parent in beams:
            for _ in range(rng.randint(2, 5)):
                kind = rng.choice(candidate_types)
                reason = rng.choice(("a", "b", "c", "same", "same"))
                # Deliberately create many tied scores and duplicate paths.
                score = parent.score + rng.choice((0.0, 0.0, 0.0, 0.5, 1.0))
                children.append(
                    _Beam(
                        score,
                        parent.types + (kind,),
                        parent.reasons + (reason,),
                        parent.sections + (SectionKind.BODY,),
                        type_path_key=(type_ranks[parent.type_path_key], kind.value),
                        reason_path_key=(reason_ranks[parent.reason_path_key], reason),
                    )
                )

        expected = sorted(
            children,
            key=lambda beam: (
                -beam.score,
                tuple(kind.value for kind in beam.types),
                beam.reasons,
            ),
        )[:12]
        beams, type_ranks, reason_ranks = _prune_beams(children, 12)
        # Identity also catches tie order differences that value equality hides.
        assert [id(beam) for beam in beams] == [id(beam) for beam in expected]
