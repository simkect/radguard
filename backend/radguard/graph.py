"""Provider event graph (P-40).

Edge direction is normative: ``A -> B`` means **A supersedes B**.  Therefore:

* predecessor of A = B (A replaces B)
* successor of B = A (B is superseded by A)
* outgoing edges of A = the predecessors A supersedes
* incoming edges of A = the successors that supersede A
* graph candidate = the unique current node with **no incoming edges** (DR-05)
* single-predecessor semantics = **at most one outgoing edge** per node
* multi-predecessor semantics = a DAG with unbounded out-degree

The module is deliberately pure so the reconstruction can be replayed from
facts without touching the database.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from .model import EdgeSemantics


class Violation(str, Enum):
    NONE = "none"
    DUPLICATE = "duplicate"
    CARDINALITY = "cardinality"
    CYCLE = "cycle"
    UNKNOWN_EDGE = "unknown_edge"
    NO_SUCCESSOR = "no_successor"
    TARGET_MISMATCH = "target_mismatch"


@dataclass(frozen=True)
class EdgeResult:
    ok: bool
    edges: frozenset[tuple[str, str]]
    violation: Violation
    reason: str = ""


def _out_degree(edges: Iterable[tuple[str, str]], node: str) -> int:
    return sum(1 for s, _p in edges if s == node)


def _in_degree(edges: Iterable[tuple[str, str]], node: str) -> int:
    return sum(1 for _s, p in edges if p == node)


def _reachable(edges: Iterable[tuple[str, str]], start: str, goal: str) -> bool:
    """True when ``goal`` is reachable from ``start`` following edge direction."""
    seen: set[str] = set()
    stack = [start]
    edge_list = list(edges)
    while stack:
        n = stack.pop()
        if n == goal:
            return True
        if n in seen:
            continue
        seen.add(n)
        for s, p in edge_list:
            if s == n:
                stack.append(p)
    return False


def validate_edge(
    edges: Iterable[tuple[str, str]],
    edge: tuple[str, str],
    semantics: EdgeSemantics,
) -> EdgeResult:
    current = frozenset(edges)
    succ, pred = edge
    if succ == pred:
        return EdgeResult(False, current, Violation.CYCLE, "self-supersession is not a valid edge")
    if edge in current:
        return EdgeResult(False, current, Violation.DUPLICATE, "edge already recorded")
    if _reachable(current, pred, succ):
        # adding succ -> pred creates pred -> ... -> succ -> pred
        return EdgeResult(False, current, Violation.CYCLE, "edge would create a cycle")
    if semantics == EdgeSemantics.SINGLE_PREDECESSOR and _out_degree(current, succ) >= 1:
        return EdgeResult(
            False,
            current,
            Violation.CARDINALITY,
            "single-predecessor semantics allows at most one outgoing edge",
        )
    return EdgeResult(True, current | {edge}, Violation.NONE)


def apply_edge(
    edges: Iterable[tuple[str, str]],
    edge: tuple[str, str],
    semantics: EdgeSemantics,
) -> EdgeResult:
    """Apply a provider ``supersedes`` fact.  Rejection never mutates the graph."""
    return validate_edge(edges, edge, semantics)


def apply_replacement(
    edges: Iterable[tuple[str, str]],
    old_edge: tuple[str, str],
    new_edge: tuple[str, str],
    semantics: EdgeSemantics,
    *,
    allow_add_by_replace: bool = False,
) -> EdgeResult:
    """Apply a provider ``replaces`` fact (9.3 / D.10.5).

    ``old_edge`` must be the **current successor edge** of the replaced reading.
    A ``replaces`` fact never retracts a supersession link implicitly.
    """
    current = frozenset(edges)
    old_succ, pred = old_edge
    new_succ, new_pred = new_edge
    if new_pred != pred:
        return EdgeResult(False, current, Violation.TARGET_MISMATCH, "replacement target differs")
    if old_edge in current:
        base = current - {old_edge}
        check = validate_edge(base, new_edge, semantics)
        if not check.ok:
            return EdgeResult(False, current, check.violation, check.reason)
        return EdgeResult(True, check.edges, Violation.NONE)

    has_successor = any(p == pred for (_s, p) in current)
    if not has_successor:
        if allow_add_by_replace:
            check = validate_edge(current, new_edge, semantics)
            if not check.ok:
                return EdgeResult(False, current, check.violation, check.reason)
            return EdgeResult(True, check.edges, Violation.NONE)
        return EdgeResult(
            False,
            current,
            Violation.NO_SUCCESSOR,
            "reading has no current successor to replace",
        )
    return EdgeResult(
        False,
        current,
        Violation.UNKNOWN_EDGE,
        "named edge is not the current successor edge",
    )


def candidates(edges: Iterable[tuple[str, str]], nodes: Iterable[str]) -> list[str]:
    """Structural tips (indegree 0), independent of eligibility/quarantine."""
    edge_set = frozenset(edges)
    node_set = set(nodes)
    for s, p in edge_set:
        node_set.add(s)
        node_set.add(p)
    return sorted(n for n in node_set if _in_degree(edge_set, n) == 0)


def in_degree(edges: Iterable[tuple[str, str]], node: str) -> int:
    return _in_degree(edges, node)


def out_degree(edges: Iterable[tuple[str, str]], node: str) -> int:
    return _out_degree(edges, node)


def describe(edges: Iterable[tuple[str, str]], nodes: Iterable[str]) -> dict[str, object]:
    edge_set = frozenset(edges)
    return {
        "edges": sorted(edge_set),
        "in_degree": {n: _in_degree(edge_set, n) for n in sorted(nodes)},
        "out_degree": {n: _out_degree(edge_set, n) for n in sorted(nodes)},
        "candidates": candidates(edge_set, nodes),
    }
