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

test("真实 Pi 请求限定本轮工具：历史只读、并发 409、拒绝编辑不发提案", { timeout: 90000 }, async t => {
  const dir = await mkdtemp(join(tmpdir(), "dat-tools-"));
  const model = [];
  const backend = [];
  let started;
  let resume;
  const firstRequest = new Promise(resolve => { started = resolve; });
  const gate = new Promise(resolve => { resume = resolve; });
  // 只连接临时目录内声明的本地模型和模拟历史接口，绝不生成或保存报告。
  const fixture = createServer(async (req, res) => {
    if (req.url !== "/v1/chat/completions") {
      backend.push([req.method, req.url]);
      res.setHeader("Content-Type", "application/json");
      res.end(JSON.stringify({ entries: [], chapters: [] }));
      return;
    }
    let data = "";
    for await (const chunk of req) data += chunk;
    model.push(JSON.parse(data));
    const first = model.length === 1;
    if (first) {
      started();
      await gate;
    }
    const delta = first ? { tool_calls: [
      { index: 0, id: "read_history", type: "function", function: { name: "list_reports", arguments: "{}" } },
      { index: 1, id: "reject_edit", type: "function", function: {
        name: "update_block", arguments: JSON.stringify({ sectionId: "absent", blockIndex: 1, patch: { title: "无效" } }),
      } },
    ] } : { content: "本轮完成" };
    const event = (value, finish_reason) => "data: " + JSON.stringify({
      id: "chatcmpl-fixture", model: "test-tools", object: "chat.completion.chunk",
      choices: [{ index: 0, delta: value, finish_reason }],
    }) + "\n\n";
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.end(event({ role: "assistant", ...delta }, null) + event({}, first ? "tool_calls" : "stop") + "data: [DONE]\n\n");
  });
  let child;
  t.after(async () => {
    resume();
    if (child && child.exitCode == null && child.signalCode == null) {
      const stopped = once(child, "exit");
      child.kill();
      await stopped;
    }
    fixture.close();
    fixture.closeAllConnections();
    await rm(dir, { recursive: true, maxRetries: 3 });
  });
  fixture.listen(0, "127.0.0.1");
  await once(fixture, "listening");
  const api = "http://127.0.0.1:" + fixture.address().port;
  await writeFile(join(dir, "models.json"), JSON.stringify({ providers: { magpie: {
    baseUrl: api + "/v1", api: "openai-completions", apiKey: "fixture-only",
    models: [{ id: "test-tools", name: "Local", input: ["text"], contextWindow: 100000, maxTokens: 1024 }],
  } } }));
  child = spawn(process.execPath, [fileURLToPath(new URL("../server.mjs", import.meta.url))], {
    cwd: dir, stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
    env: {
      PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, HOME: dir, USERPROFILE: dir,
      PI_CODING_AGENT_DIR: dir, PI_OFFLINE: "1", PI_SKIP_VERSION_CHECK: "1",
      PI_SIDECAR_API: api, PI_SIDECAR_MODEL: "test-tools", PI_SIDECAR_PORT: "0",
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
  assert.ok(url);
  const ask = (path, context) => fetch(url + path, {
    signal: t.signal, method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ conversationId: "tools", text: "测试请求", profile: "library", context }),
  });
  const first = ask("/chat/stream", { draftChapters: [] });
  // 等待模型收到第一轮后再发请求，不靠 sleep 猜测两轮是否重叠。
  await Promise.race([firstRequest, once(child, "exit", { signal: t.signal }).then(() => assert.fail("侧车提前退出"))]);
  const busy = await ask("/chat", {});
  assert.equal(busy.status, 409);
  const conflict = await busy.json();
  assert.equal(conflict.reason, "busy");
  assert.match(conflict.error, /收尾/);
  assert.equal(model.length, 1);
  resume();
  const reply = await first;
  assert.equal(reply.status, 200);
  const events = (await reply.text()).trim().split("\n").map(line => JSON.parse(line));
  assert.ok(events.some(e => e.tool === "list_reports" && e.stepState === "done"));
  assert.ok(events.some(e => e.tool === "update_block" && e.stepState === "failed" && e.stepError));
  assert.ok(!events.some(e => e.draftOp));
  const history = model[1].messages.find(m => m.role === "tool" && m.tool_call_id === "read_history");
  assert.match(JSON.stringify(history), /没有生成过成品/);
  assert.match(JSON.stringify(history), /request_operation.*申请确认/);
  const readonly = await ask("/chat", {});
  assert.equal(readonly.status, 200);
  assert.match(await readonly.text(), /本轮完成/);
  const reference = await ask("/chat/stream", { moduleReference: "terms_distribution" });
  assert.equal(reference.status, 200);
  assert.match(await reference.text(), /本轮完成/);
  assert.equal(model.length, 4);
  const exposed = model.map(r => r.tools.map(t => t.function.name));
  for (const name of ["list_reports", "list_report_files"]) {
    assert.ok(exposed.slice(0, 3).every(names => names.includes(name)));
  }
  for (const name of ["update_block", "propose_ledger", "request_operation"]) {
    assert.ok(exposed[0].includes(name) && exposed[1].includes(name));
    assert.ok(!exposed[2].includes(name));
  }
  assert.deepEqual(exposed[3].toSorted(), ["check_metric_plan", "list_modules"]);
  assert.deepEqual(backend, [["GET", "/api/reports/history?profile=library"]]);
});
