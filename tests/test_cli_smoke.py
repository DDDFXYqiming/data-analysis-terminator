from __future__ import annotations

import pytest
from click.testing import CliRunner

from terminator.cli.commands import cli


@pytest.mark.parametrize("args", [[], ["import"], ["report"], ["run"], ["watch"]])
def test_help(args):
    result = CliRunner().invoke(cli, [*args, "--help"])
    assert result.exit_code == 0, result.output
    assert "Usage" in result.output or "用法" in result.output
