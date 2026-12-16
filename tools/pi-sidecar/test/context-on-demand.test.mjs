import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import test from "node:test";
import { fileURLToPath } from "node:url";

test("真实 Pi 首包只带局部视图，按需查询覆盖未保存末章并保留真实序号", { timeout: 90000 }, async t => {
  const agentDir = await mkdtemp(join(tmpdir(), "dat-context-view-"));
  const requests = [];
  let child;
  const local = createServer(async (req, res) => {
    if (req.url?.startsWith("/api/profiles/")) {
      res.end(JSON.stringify({ parts: { metrics: { metrics: [] } } }));
      return;
    }
    if (req.url?.startsWith("/api/reports/preview")) {
      res.end(JSON.stringify({ chapters: [{ id: "disk-only", title: "DISK_ONLY", sections: [] }] }));
      return;
    }
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    requests.push(body);
    const index = requests.length - 1;
    const call = (name, args, id = `context_${index}`) => ({ name, args, id });
    const next = index === 0 ? call("get_report_structure", { metric: "rare_metric" })
      : index === 1 ? call("get_report_structure", { sectionId: "sec-1" }) : null;
    const event = (part, finish_reason) => "data: " + JSON.stringify({
      id: "context-local", model: "local-check", object: "chat.completion.chunk",
      choices: [{ index: 0, delta: part, finish_reason }],
    }) + "\n\n";
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    if (next) {
      res.end(event({ role: "assistant", tool_calls: [{
        index: 0, id: next.id, type: "function",
        function: { name: next.name, arguments: JSON.stringify(next.args) },
      }] }, null) + event({}, "tool_calls") + "data: [DONE]\n\n");
    } else {
      res.end(event({ role: "assistant", content: "按需结构验收完成" }, null) + event({}, "stop") + "data: [DONE]\n\n");
    }
  });
  t.after(async () => {
    if (child && child.exitCode === null && child.signalCode === null) {
      const exited = once(child, "exit");
      child.kill();
      await exited;
    }
    local.close();
    local.closeAllConnections();
    await rm(agentDir, { recursive: true, maxRetries: 3 });
  });
  local.listen(0, "127.0.0.1");
  await once(local, "listening");
  const endpoint = "http://127.0.0.1:" + local.address().port;
  await writeFile(join(agentDir, "models.json"), JSON.stringify({
    providers: { magpie: {
      baseUrl: endpoint + "/v1", api: "openai-completions", apiKey: "fixture-only",
      models: [{ id: "local-check", name: "Local", input: ["text"], contextWindow: 100000, maxTokens: 2046 }],
    } },
  }));
  child = spawn(process.execPath, [fileURLToPath(new URL("../server.mjs", import.meta.url))], {
    cwd: agentDir, windowsHide: true, stdio: ["ignore", "pipe", "inherit"],
    env: {
      PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, HOME: agentDir, USERPROFILE: agentDir,
      PI_CODING_AGENT_DIR: agentDir, PI_OFFLINE: "1", PI_SKIP_VERSION_CHECK: "1",
      PI_SIDECAR_API: endpoint, PI_SIDECAR_MODEL: "local-check", PI_SIDECAR_PORT: "0",
    },
  });
  let url;
  for await (const line of createInterface({ input: child.stdout, signal: t.signal })) {
    const match = line.match(/listening on (127[.]0[.]0[.]1:[0-9]+)/);
    if (match) {
      url = "http://" + match[1];
      break;
    }
  }
  assert.ok(url, "Pi 对话服务在开始监听前就已退出");
  const draftChapters = Array.from({ length: 30 }, (_, ci) => ({
    id: `ch-${ci + 1}`, title: `章节${ci + 1}`,
    sections: [{
      id: ci === 0 ? "sec-1" : `sec-${ci + 1}`, title: `小节${ci + 1}`,
      blocks: ci === 0
        ? Array.from({ length: 25 }, (_, bi) => ({
          no: bi + 1, type: "table", metric: bi === 24 ? "local_tail" : "common",
          title: bi === 24 ? "HIDDEN_LOCAL_TAIL" : `可见块${bi + 1}`,
        }))
        : [{ no: 3, type: "chart", metric: ci === 29 ? "rare_metric" : "common",
          title: ci === 29 ? "HIDDEN_GLOBAL_LAST" : `普通块${ci + 1}`, config: { secret: "raw_secret" } }],
    }],
  }));
  const res = await fetch(url + "/chat/stream", {
    signal: t.signal, method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      conversationId: "context", profile: "library", text: "找全篇命中 rare_metric 的块",
      context: { profile: "library", draftDirty: true, sectionId: "sec-1", draftChapters },
    }),
  });
  const events = (await res.text()).trim().split("\n").map(line => JSON.parse(line));
  assert.equal(res.status, 200);
  assert.ok(events.some(e => e.delta === "按需结构验收完成"));
  assert.equal(requests.length, 3);
  const systemText = requests[0].messages.filter(m => ["system", "developer"].includes(m.role)).map(m => JSON.stringify(m)).join("\n");
  assert.match(systemText, /合计 30 章、30 节、54 块/);
  assert.match(systemText, /另有 6 章未展开/);
  assert.match(systemText, /当前小节局部索引/);
  assert.match(systemText, /第18块/);
  assert.doesNotMatch(systemText, /第19块|HIDDEN_LOCAL_TAIL|HIDDEN_GLOBAL_LAST|DISK_ONLY/);
  const results = requests[2].messages.filter(m => m.role === "tool").map(m => String(m.content));
  assert.match(results[0], /章节30（ch-30）/);
  assert.match(results[0], /第3块 · chart · rare_metric · HIDDEN_GLOBAL_LAST/);
  assert.doesNotMatch(results[0], /raw_secret|DISK_ONLY/);
  assert.match(results[1], /HIDDEN_LOCAL_TAIL/);
  assert.match(results[1], /第25块/);
});
