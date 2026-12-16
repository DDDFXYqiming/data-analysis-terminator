"""读取实际的 Pi 工具策略，避免再复制一份会与 JS 漂移的名单。"""
from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path

SIDE = Path(__file__).resolve().parents[1] / "tools" / "pi-sidecar"


@lru_cache(maxsize=1)
def active_tools() -> dict[str, list[str]]:
    # turn-policy 是无依赖 ES 模块；不用安装 SDK 或访问任何服务。
    script = """
      import { registeredTools, turnPolicy } from './turn-policy.mjs';
      import assert from 'node:assert/strict';
      const profile = { profile: 'library' };
      const output = { registered: registeredTools };
      assert.equal(new Set(registeredTools).size, registeredTools.length);
      for (const [name, body, stream] of [
        ['edit', profile, true], ['read', profile, false], ['none', {}, true],
        ['reference', { ...profile, context: { moduleReference: 'terms' } }, true],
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
