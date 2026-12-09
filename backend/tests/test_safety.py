from __future__ import annotations

import pytest

from radguard import safety


def test_s1_l1_requires_step3_no_residual_even_at_d5():
    decision = safety.control_level("S1", "L1", "D5")
    assert decision.step == 5
    assert decision.residual_path_available is False


def test_s1_l4_permits_joint_residual():
    decision = safety.control_level("S1", "L4", "D3")
    assert decision.step == 3
    assert decision.residual_path_available is True


def test_detectability_never_lowers_required_control():
    for severity, likelihood in [
        ("S1", "L1"), ("S1", "L4"), ("S2", "L4"), ("S3", "L4"), ("S4", "L1")
    ]:
        base = safety.control_level(severity, likelihood, "D3")
        for d in ("D1", "D2", "D3", "D4", "D5"):
            assert safety.control_level(severity, likelihood, d).step >= base.step


def test_step_caps_at_five():
    assert safety.control_level("S1", "L1", "D5").step == 5


def test_privacy_matrix_has_no_p4():
    matrix = safety.matrix()["privacy"]
    assert all(key.startswith(("P1", "P2", "P3")) for key in matrix)
    with pytest.raises(ValueError):
        safety.control_level("P4", "L1")


def test_residual_only_available_for_s1_p1_high_likelihood():
    assert safety.control_level("P1", "L4", "D3", privacy=True).residual_path_available
    assert not safety.control_level("P1", "L3", "D5", privacy=True).residual_path_available
