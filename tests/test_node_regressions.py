import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("target", [
    "web/test/backup.test.mjs",
    "web/test/chat-state.test.mjs",
    "web/test/field-labels.test.mjs",
    "web/test/preview-status.test.mjs",
    "web/test/workbench-palette.test.mjs",
    "web/test/pane-layout.test.mjs",
    "web/test/chart-patch.test.mjs",
    "web/test/plan-draft.test.mjs",
    "web/test/import-mapping.test.mjs",
    "web/test/catalog-detail.test.mjs",
    "tools/pi-sidecar/test/turn-context.test.mjs",
    "tools/pi-sidecar/test/tool-visibility.test.mjs",
    "tools/pi-sidecar/test/session-notices.test.mjs",
    "web/test/chat-reply.test.mjs",
])
def test_node_regressions(target):
    node = shutil.which("node")
    if not node:
        pytest.skip("行为测试需要 Node.js")
    script = ROOT / target
    flags = []
    if target.startswith("web/"):
        supports_ts = subprocess.check_output(
            [node, "-p", "process.allowedNodeEnvironmentFlags.has('--experimental-strip-types')"],
            text=True, timeout=10,
        )
        if supports_ts.strip() != "true":
            pytest.skip("前端测试需要支持 TypeScript 的 Node.js")
        flags.append("--experimental-strip-types")
    elif not (script.parents[1] / "node_modules/@earendil-works/pi-coding-agent").is_dir():
        pytest.skip("需先安装 tools/pi-sidecar 依赖")
    subprocess.run([node, *flags, "--test", str(script)], check=True, timeout=110)
