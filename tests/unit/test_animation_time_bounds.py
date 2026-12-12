"""Reject misleading animations from failed/partial transient solutions."""
import pytest
from comsol_mcp.core.animation import _validate_requested_times, ExportError

@pytest.mark.parametrize("bad", [4.0, -0.1, float("nan"), float("inf")])
def test_incomplete_solution_rejected(bad):
    with pytest.raises(ExportError, match="outside the stored"):
        _validate_requested_times([0, bad], {"solution_kind":"transient","values":[0,0.0002]})

def test_interpolated_times_and_comsol_expressions():
    _validate_requested_times([0, "0.5", "2[s]", 4+1e-12], {"solution_kind":"transient","values":[0,2,4]})

def test_empty_transient_rejected():
    with pytest.raises(ExportError, match="no stored"):
        _validate_requested_times([0], {"solution_kind":"transient","values":[]})

def test_frequency_not_interpreted_as_time():
    _validate_requested_times([0], {"solution_kind":"frequency","values":[100,200]})
