from __future__ import annotations

from radguard import graph
from radguard.model import EdgeSemantics

SINGLE = EdgeSemantics.SINGLE_PREDECESSOR
MULTI = EdgeSemantics.MULTI_PREDECESSOR


def _apply_all(edges, additions, semantics):
    current = set(edges)
    for edge in additions:
        result = graph.apply_edge(current, edge, semantics)
        if result.ok:
            current = set(result.edges)
        else:
            return current, result
    return current, None


def test_d10_1_chain_c1_c2_c4():
    edges = {("C1", "C2"), ("C2", "C4")}
    assert graph.candidates(edges, {"C1", "C2", "C4"}) == ["C1"]
    assert graph.in_degree(edges, "C1") == 0
    assert graph.in_degree(edges, "C4") == 1
    assert graph.out_degree(edges, "C2") == 1


def test_d10_2_chain_c2_c1_c4():
    edges = {("C2", "C1"), ("C1", "C4")}
    assert graph.candidates(edges, set()) == ["C2"]


def test_d10_3_fork_multi_predecessor():
    result = graph.apply_edge({("C1", "C2")}, ("C1", "C4"), MULTI)
    assert result.ok
    assert graph.candidates(result.edges, set()) == ["C1"]


def test_d10_4_fork_single_predecessor_violation():
    result = graph.apply_edge({("C1", "C2")}, ("C1", "C4"), SINGLE)
    assert not result.ok
    assert result.violation is graph.Violation.CARDINALITY
    # rejected fact is not in the graph
    assert result.edges == frozenset({("C1", "C2")})
    assert graph.candidates(result.edges, set()) == ["C1"]


def test_d10_5_replacement_replaces_current_successor():
    result = graph.apply_replacement(
        {("C1", "C4")}, ("C1", "C4"), ("C2", "C4"), SINGLE
    )
    assert result.ok
    assert result.edges == frozenset({("C2", "C4")})
    assert graph.candidates(result.edges, set()) == ["C2"]


def test_d10_5_no_current_successor_rejected():
    result = graph.apply_replacement(set(), ("C1", "C4"), ("C2", "C4"), SINGLE)
    assert not result.ok
    assert result.violation is graph.Violation.NO_SUCCESSOR


def test_d10_5_unknown_edge_rejected():
    result = graph.apply_replacement(
        {("C9", "C4")}, ("C1", "C4"), ("C2", "C4"), SINGLE
    )
    assert not result.ok
    assert result.violation is graph.Violation.UNKNOWN_EDGE


def test_d10_6_multi_predecessor_late_edge():
    base = {("C1", "C2"), ("C1", "C4")}
    result = graph.apply_edge(base, ("C2", "C4"), MULTI)
    assert result.ok
    assert graph.candidates(result.edges, set()) == ["C1"]


def test_d10_7_single_predecessor_late_edge_accepted_two_candidates():
    result = graph.apply_edge({("C1", "C4")}, ("C2", "C4"), SINGLE)
    assert result.ok
    assert graph.candidates(result.edges, set()) == ["C1", "C2"]


def test_d10_8_late_edge_into_middle():
    result = graph.apply_edge({("C1", "C4")}, ("C2", "C1"), SINGLE)
    assert result.ok
    assert graph.candidates(result.edges, set()) == ["C2"]


def test_cycle_rejected():
    result = graph.apply_edge({("C1", "C2"), ("C2", "C3")}, ("C3", "C1"), MULTI)
    assert not result.ok
    assert result.violation is graph.Violation.CYCLE


def test_duplicate_edge_is_not_quarantined_as_new():
    result = graph.apply_edge({("C1", "C2")}, ("C1", "C2"), SINGLE)
    assert not result.ok
    assert result.violation is graph.Violation.DUPLICATE
