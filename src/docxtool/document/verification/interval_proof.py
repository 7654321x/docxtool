"""Compare already-bound semantic intervals, without rendering or IO."""

from dataclasses import dataclass
from enum import Enum


class State(Enum):
    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    NEEDS_MORE_EVIDENCE = "NEEDS_MORE_EVIDENCE"


@dataclass(frozen=True, order=True)
class Owner:
    story: str
    physical_index: int


@dataclass(frozen=True, order=True)
class Key:
    owner: Owner
    property: str
    unit_or_script: str


@dataclass(frozen=True)
class Interval:
    key: Key
    start: int
    end: int
    value: object
    known: bool = True


@dataclass(frozen=True)
class Binding:
    renderer: str
    profile_token: str
    plan_token: str


@dataclass(frozen=True)
class Finding:
    key: Key
    start: int
    end: int
    state: State
    reason: str


def _groups(items, boundaries, *, expected):
    result = {}
    invalid = set()
    for item in items:
        edges = boundaries.get(item.key.owner, ())
        valid = (type(item.start) is int and type(item.end) is int and item.start < item.end
                 and item.start in edges and item.end in edges)
        if not valid or (expected and not item.known):
            invalid.add(item.key)
        result.setdefault(item.key, []).append(item)
    for key, intervals in result.items():
        intervals.sort(key=lambda item: (item.start, item.end))
        if any(a.end > b.start for a, b in zip(intervals, intervals[1:])):
            invalid.add(key)
    if expected and invalid:
        raise ValueError("overlap, unsupported expected value, or unproven expected interval")
    return result, invalid


def verify(expected, actual, *, expected_binding, actual_binding, boundaries):
    """Compare only equal-context, explicitly located semantic evidence.

    A binding is assigned by a trusted adapter before format comparison.
    This comparator deliberately cannot derive bounds, renderer semantics,
    transaction proof, safe XML/COM values, or output release status.
    """
    wanted, _ = _groups(expected, boundaries, expected=True)
    shown, invalid = _groups(actual, boundaries, expected=False)
    output = []
    for key, intervals in wanted.items():
        by_key = shown.get(key, [])
        if expected_binding != actual_binding or key in invalid:
            reason = "wrong_binding" if expected_binding != actual_binding else "ambiguous_actual_span"
            output.extend(Finding(key, item.start, item.end, State.NEEDS_MORE_EVIDENCE, reason)
                          for item in intervals)
            continue
        j = 0
        for target in intervals:
            at = target.start
            while at < target.end:
                while j < len(by_key) and by_key[j].end <= at:
                    j += 1
                obs = by_key[j] if j < len(by_key) else None
                if obs is None or obs.start > at:
                    next_at = target.end if obs is None else min(target.end, obs.start)
                    state, reason = State.NEEDS_MORE_EVIDENCE, "uncovered_interval"
                else:
                    next_at = min(target.end, obs.end)
                    if not obs.known:
                        state, reason = State.NEEDS_MORE_EVIDENCE, "unknown_actual_value"
                    elif type(obs.value) is type(target.value) and obs.value == target.value:
                        state, reason = State.MATCH, "same_value"
                    else:
                        state, reason = State.MISMATCH, "different_value"
                output.append(Finding(key, at, next_at, state, reason))
                at = next_at
    return output
