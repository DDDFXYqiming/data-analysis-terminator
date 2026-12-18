import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import test from "node:test";
import { fileURLToPath } from "node:url";

test("真实 Pi 请求按页读取目录，再按精确名称查详情", { timeout: 90000 }, async t => {
  const agentDir = await mkdtemp(join(tmpdir(), "dat-catalog-"));
  const requests = [];
  let catalogReads = 0;
  let child;
  const metrics = [
    { id: "lib_total", module: "count_total" },
    { id: "lib_month_trend", module: "date_histogram" },
    { id: "lib_month_stats", module: "trend_stats", label: "月度趋势统计" },
    { id: "lib_month_grouped", module: "date_histogram_nested" },
    { id: "lib_org_dist", module: "terms_distribution", aliases: ["分馆分布"] },
  ];
  const modules = [
    { name: "count_total", params: [], output_fields: ["value"], output_shape: "scalar", requires_llm: false, upstream_inputs: [],
      engine_support: { duckdb: { state: "conditional", reason: "测试：沿用同一统计范围" },
        elasticsearch: { state: "direct", reason: "" } } },
    { name: "date_histogram", params: [], output_fields: ["rows"], output_shape: "series", requires_llm: false, upstream_inputs: [] },
    { name: "terms_distribution", params: [], output_fields: ["items"], output_shape: "distribution", requires_llm: false, upstream_inputs: [] },
    { name: "trend_stats", params: [], output_fields: ["rows"], output_shape: "series", requires_llm: false, upstream_inputs: [] },
  ];
  const local = createServer(async (req, res) => {
    if (req.url === "/api/profiles/library") {
      res.end(JSON.stringify({ parts: { metrics: { metrics } } }));
      return;
    }
    if (req.url === "/api/modules") {
      catalogReads++;
      res.end(JSON.stringify({ modules }));
      return;
    }
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    requests.push(body);
    const index = requests.length - 1;
    const result = name => body.messages.filter(m => m.role === "tool").at(-1)?.content ?? "";
    const cursor = text => /cursor="([^"]+)"/.exec(text)?.[1];
    const call = (name, args, id = "call_" + index) => ({ name, args, id });
    let next;
    if (index === 0) next = call("list_metrics", { query: "lib_", limit: 2 });
    else if (index === 1 || index === 2) next = call("list_metrics", { query: "lib_", limit: 2, cursor: cursor(result()) });
    else if (index === 3) next = call("get_metric_definition", { metricId: "lib_month_trend" });
    else if (index === 4) next = call("list_modules", { query: "count", limit: 1 });
    else if (index === 5 || index === 6) next = call("list_modules", { module: "count_total" });
    const event = (part, finish_reason) => "data: " + JSON.stringify({
      id: "chatcmpl-local", model: "local-check", object: "chat.completion.chunk",
      choices: [{ index: 0, delta: part, finish_reason }],
    }) + "\n\n";
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    if (next) {
      res.end(
        event({ role: "assistant", tool_calls: [{
          index: 0, id: next.id, type: "function",
          function: { name: next.name, arguments: JSON.stringify(next.args) },
        }] }, null) + event({}, "tool_calls") + "data: [DONE]\n\n",
      );
    } else {
      res.end(event({ role: "assistant", content: "目录分页验收完成" }, null) + event({}, "stop") + "data: [DONE]\n\n");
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

  child = spawn(process.execPath, [fileURLToPath(new URL("../server.mjs", import.meta.url))], {
    cwd: agentDir, windowsHide: true, stdio: ["ignore", "pipe", "inherit"],
    env: {
      PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, HOME: agentDir, USERPROFILE: agentDir,
      PI_CODING_AGENT_DIR: agentDir, PI_OFFLINE: "1", PI_SKIP_VERSION_CHECK: "1",
      PI_SIDECAR_API: endpoint, PI_SIDECAR_MODEL: "unrelated", PI_SIDECAR_PORT: "0",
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
  const res = await fetch(url + "/chat/stream", {
    signal: t.signal, method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model: "local-check", protocol: "openai-chat", modelToken: "t".repeat(43),
      conversationId: "catalog", profile: "library", context: { dataEngine: "duckdb" }, text: "先看候选再读定义",
    }),
  });
  const events = (await res.text()).trim().split("\n").map(line => JSON.parse(line));
  assert.equal(res.status, 200);
  assert.ok(events.some(e => e.delta === "目录分页验收完成"));
  assert.ok(events.filter(e => e.stepState === "done").every(e => e.stepSummary !== "查询失败，请检查服务状态"));
  assert.equal(requests.length, 8);
  assert.equal(catalogReads, 1);
  assert.equal(events.filter(e => e.stepSummary === "相同条件，已复用本轮目录").length, 1);
  const metricDefinition = requests[0].tools.find(tool => tool.function.name === "list_metrics");
  assert.deepEqual(Object.keys(metricDefinition.function.parameters.properties).toSorted(), ["cursor", "limit", "query"]);
  const moduleDefinition = requests[0].tools.find(tool => tool.function.name === "list_modules");
  assert.deepEqual(Object.keys(moduleDefinition.function.parameters.properties).toSorted(), ["cursor", "limit", "module", "query"]);
  const toolMessages = requests.at(-1).messages.filter(m => m.role === "tool").map(m => String(m.content));
  const metricPages = toolMessages.slice(0, 3);
  assert.ok(metricPages.every(page => /已保存指标目录/.test(page)));
  const listed = metricPages.flatMap(page => [...page.matchAll(/^- ([a-z_]+) · /gm)].map(m => m[1]));
  assert.deepEqual(listed, metrics.map(metric => metric.id));
  assert.equal(new Set(listed).size, metrics.length);
  assert.match(toolMessages[3], /"id": "lib_month_trend"[\s\S]*"calendar_interval": "month"|"module": "date_histogram"/);
  assert.match(toolMessages[6], /本轮已返回相同条件/);
  assert.match(toolMessages[4], /count_total.*有条件支持当前引擎.*沿用同一统计范围/);
  assert.match(toolMessages[5], /"output_fields": \[\s*"value"\s*\]/);
  assert.match(toolMessages[5], /"output_shape": "scalar"/);
});
