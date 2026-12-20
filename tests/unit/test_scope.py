"""Operation scope validation tests."""

import pytest

from beatneat.domain.scope import OperationScope


def test_operation_scope_rejects_empty_scope() -> None:
    """An operation must name at least one root or selected file."""
    with pytest.raises(ValueError, match="at least one root"):
        OperationScope(roots=())
