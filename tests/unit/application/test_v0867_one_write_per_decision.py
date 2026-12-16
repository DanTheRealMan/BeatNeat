"""One decision is written once at a time, and is free again however its write ended."""

import pytest

from beatneat.application.metadata_mutation import MetadataMutationError, _writing_decision


def test_a_second_write_of_the_same_decision_is_refused_until_the_first_ended() -> None:
    with _writing_decision("one"), _writing_decision("two"):
        with (
            pytest.raises(MetadataMutationError, match="already used") as refused,
            _writing_decision("one"),
        ):
            pytest.fail("the second write started")
        assert "Restart" not in str(refused.value) and refused.value.kind == "approval_changed"
        with pytest.raises(MetadataMutationError), _writing_decision("one"):
            pytest.fail("the refusal freed the first write's place")
    for error in (RuntimeError, KeyboardInterrupt):
        with pytest.raises(error), _writing_decision("one"):
            raise error
    with _writing_decision("one"):
        pass
