from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path

SIDE = Path(__file__).resolve().parents[1] / "tools" / "pi-sidecar"


def tool_sources() -> str:
    files = ("editor-tools", "query-tools", "block-tools", "ledger-tools", "plan-tools", "tool-results")
    return "\n".join((SIDE / f"{name}.mjs").read_text(encoding="utf-8") for name in files)


@lru_cache(maxsize=1)
def active_tools() -> dict[str, list[str]]:
    script = """
      import { registeredTools, turnPolicy } from './turn-policy.mjs';
      import assert from 'node:assert/strict';
      const profile = { profile: 'library' };
      const output = { registered: registeredTools };
      assert.equal(new Set(registeredTools).size, registeredTools.length);
      for (const [name, body, stream] of [
        ['edit', profile, true], ['read', profile, false], ['none', {}, true],
        ['reference', { ...profile, context: { moduleReference: 'terms' } }, true],
        ['cards', { context: { planMode: 'new', controlId: '1'.repeat(32),
          uiCards: { v: 1, scope: '2'.repeat(32) } } }, true],
        ['design', { ...profile, context: { planMode: 'new' } }, true],
        ['extend', { ...profile, context: { planMode: 'extend',
          profilePlan: { name: 'demo', fields: [], chapters: [] } } }, true],
      ]) {
        const policy = turnPolicy(body, stream);
        assert.equal(new Set(policy.tools).size, policy.tools.length);
        assert.ok(policy.tools.every(t => registeredTools.includes(t)));
        for (const tool of [...registeredTools, 'unknown_tool']) {
          assert.equal(policy.permits(tool), policy.tools.includes(tool));
        }
        output[name] = policy.tools;
      }
      assert.ok(output.extend.includes('extend_profile_plan') && !output.extend.includes('preview_profile_plan'));
      assert.ok(output.design.includes('preview_profile_plan') && !output.design.includes('extend_profile_plan'));
      console.log(JSON.stringify(output));
    """
    data = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], cwd=SIDE, text=True, encoding="utf-8", timeout=15,
    )
    return json.loads(data)
