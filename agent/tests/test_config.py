import pytest

from sillytherin_agent import config
from sillytherin_agent.config import check_levels


def test_config_toml_loads_with_valid_levels():
    assert config.settings().effort_levels
    assert config.settings().effort_default in config.settings().effort_levels


def test_custom_labels_are_allowed():
    check_levels({"off": "No thinking", "low": "Quick", "high": "Deep"})


def test_unknown_level_is_rejected():
    with pytest.raises(ValueError, match="unknown level"):
        check_levels({"low": "Low", "turbo": "Turbo"})


def test_empty_levels_are_rejected():
    with pytest.raises(ValueError, match="empty"):
        check_levels({})


def test_setup_ok_on_supported_python_with_key():
    from sillytherin_agent.config import setup_problems

    assert setup_problems((3, 11)) == []
    assert setup_problems((3, 13)) == []


def test_setup_rejects_unsupported_python():
    from sillytherin_agent.config import setup_problems

    for version in ((3, 10), (3, 15)):
        [problem] = setup_problems(version)
        assert (
            f"Python {version[0]}.{version[1]} isn't supported" in problem
            and "scripts/setup.sh" in problem
        )


def test_the_app_starts_without_an_openrouter_key() -> None:
    # Changed: setup_problems with no key anywhere
    # Then: no key problem is reported; the Python check is unchanged (AC10)
    from sillytherin_agent.config import setup_problems

    assert setup_problems((3, 11)) == []
    assert all(
        "OPENROUTER_API_KEY" not in problem for problem in setup_problems((3, 15))
    )
