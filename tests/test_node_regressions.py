import shutil
import subprocess
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@cache
def supports_typescript(node):
    return subprocess.check_output(
        [node, "-p", "process.allowedNodeEnvironmentFlags.has('--experimental-strip-types')"],
        text=True, timeout=10,
    ).strip() == "true"


def node_tests():
    return [
        path.relative_to(ROOT).as_posix()
        for folder in ("web/test", "tools/pi-sidecar/test")
        for path in sorted((ROOT / folder).glob("*.test.mjs"))
    ]


@pytest.mark.parametrize("target", node_tests())
def test_node_regressions(target):
    node = shutil.which("node")
    if not node:
        pytest.skip("行为测试需要 Node.js")
    script = ROOT / target
    flags = []
    if target.startswith("web/"):
        if not supports_typescript(node):
            pytest.skip("前端测试需要支持 TypeScript 的 Node.js")
        flags.append("--experimental-strip-types")
    elif not (script.parents[1] / "node_modules/@earendil-works/pi-coding-agent").is_dir():
        pytest.skip("需先安装 tools/pi-sidecar 依赖")
    subprocess.run([node, *flags, "--test", str(script)], check=True, timeout=110)
