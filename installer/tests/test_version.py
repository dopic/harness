"""The two version numbers are documented as locked. Nothing enforced it: `--version`
and `doctor` only warn at runtime, in the repo that already installed the mismatch."""
from pathlib import Path

import harness_cli

CORE_VERSION = Path(__file__).resolve().parent.parent.parent / "core" / "VERSION"


def test_core_and_cli_versions_are_bumped_together():
    assert CORE_VERSION.read_text().strip() == harness_cli.__version__, (
        "core/VERSION and harness_cli.__version__ are locked — bump both, or "
        "`pipx reinstall` silently leaves a repo compiling with the wrong core")


def test_the_version_is_a_release_number():
    """The tag is derived from this string, so a stray newline or a `v` breaks it."""
    v = harness_cli.__version__
    assert v == v.strip() and not v.startswith("v")
    assert [p.isdigit() for p in v.split(".")] == [True, True, True], v
