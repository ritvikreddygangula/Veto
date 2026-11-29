from cel_expr_python import cel

import veto


def test_version_is_string() -> None:
    assert isinstance(veto.__version__, str)


def test_cel_expr_python_evaluates() -> None:
    result = cel.NewEnv(variables={}).compile("1 + 1 == 2").eval()
    assert result.value() is True
