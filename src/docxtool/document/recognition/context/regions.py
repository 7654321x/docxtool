"""First pass: whole-document front/body/tail region evidence.

Region boundaries are soft, read-only evidence for paragraph recognition.
They never mutate input paragraphs or replace the Beam's final types.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RegionEvidence:
    region: str
    confidence: float
    evidence: tuple[str, ...] = ()
    ambiguous: bool = False

    def to_diagnostic(self) -> dict:
        return {
            "region": self.region,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "ambiguous": self.ambiguous,
        }


def infer_document_regions(
    features,
    *,
    body_start: int | None,
    front_positions: tuple[int, ...],
    attachment_notes: tuple[tuple[str, ...], ...],
    signature_orgs: tuple[tuple[str, ...], ...],
    signature_dates: tuple[tuple[str, ...], ...],
) -> tuple[RegionEvidence, ...]:
    """Derive monotonic regions from *whole-document* structural anchors.

    A single ambiguous colon cannot close the front, and a bare organization
    at the end is not by itself enough to establish a signature tail.
    """
    length = len(features)
    if not length:
        return ()
    body_boundary = body_start
    if body_boundary is None:
        body_boundary = max(front_positions) + 1 if front_positions else 0
    body_boundary = max(0, min(length, body_boundary))
    tail_candidates = [
        position
        for position in range(body_boundary + 1, length)
        if attachment_notes[position] or signature_orgs[position] or signature_dates[position]
    ]
    tail_boundary = min(tail_candidates) if tail_candidates else length
    regions: list[RegionEvidence] = []
    for position, feature in enumerate(features):
        if position < body_boundary:
            anchored = position in front_positions or bool(
                getattr(feature, "recipient_match", False)
            )
            regions.append(RegionEvidence(
                "front", 0.86 if anchored else 0.60,
                ("before-body-anchor", "front-context") if anchored else ("front-window",),
                ambiguous=not anchored,
            ))
        elif position >= tail_boundary:
            direct = bool(
                attachment_notes[position] or signature_orgs[position] or signature_dates[position]
            )
            regions.append(RegionEvidence(
                "tail", 0.91 if direct else 0.64,
                ("tail-structural-anchor",) if direct else ("following-tail-anchor",),
                ambiguous=not direct,
            ))
        else:
            regions.append(RegionEvidence(
                "body", 0.88 if position == body_boundary and body_start is not None else 0.73,
                ("body-start-anchor",) if position == body_boundary and body_start is not None
                else ("between-body-and-tail",),
            ))
    return tuple(regions)
