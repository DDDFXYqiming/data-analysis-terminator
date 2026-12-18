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
import { buildContextBlock, replyGuide } from "../turn-context.mjs";

test("试跑摘要只参与授权轮及该轮的工具调用，普通对话历史保留", { timeout: 90000 }, async (t) => {
  const agentDir = await mkdtemp(join(tmpdir(), "dat-turn-"));
  const requests = [];
  let child;
  let pendingRead;
  let overlapped = false;
  const local = createServer(async (req, res) => {
    if (req.url === "/api/profiles/library" || req.url === "/api/reports/preview?profile=library&structure=true") {
      const respond = () => res.end(JSON.stringify({ parts: { metrics: { metrics: [] } }, chapters: [] }));
      if (!pendingRead) {
        const timer = setTimeout(respond, 2500);
        pendingRead = () => {
          overlapped = !res.writableEnded;
          clearTimeout(timer);
          if (overlapped) respond();
        };
      } else {
        pendingRead();
        respond();
      }
      return;
    }
    assert.equal(req.url, "/internal/model/v1/chat/completions");
    assert.equal(req.headers.authorization, "Bearer " + "t".repeat(43));
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const { messages, model } = JSON.parse(raw);
    assert.equal(model, "local-check");
    requests.push(messages);
    const useTool = requests.length === 1;
    const delta = useTool
      ? { tool_calls: ["list_metrics", "get_report_structure"].map((name, index) => ({
        index, id: `call_${index}`, type: "function", function: { name, arguments: "{}" },
      })) }
      : { content: "已收到" };
    const event = (part, finish_reason) => "data: " + JSON.stringify({
      id: "chatcmpl-local", model: "local-check", object: "chat.completion.chunk",
      choices: [{ index: 0, delta: part, finish_reason }],
    }) + "\n\n";
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.end(event({ role: "assistant", ...delta }, null) + event({}, useTool ? "tool_calls" : "stop") + "data: [DONE]\n\n");
  });
  t.after(async () => {
    if (child && child.exitCode === null && child.signalCode === null) {
      const exited = once(child, "exit");
      child.kill();
      await exited;
    }
    local.close();
    await rm(agentDir, { recursive: true, maxRetries: 3 });
  });
  local.listen(0, "127.0.0.1");
  await once(local, "listening");
  const endpoint = "http://127.0.0.1:" + local.address().port;
  await writeFile(join(agentDir, "models.json"), JSON.stringify({
    providers: { dat: { baseUrl: "http://127.0.0.1:1", api: "openai-completions", models: [{ id: "local-check" }] } },
  }));
  await writeFile(join(agentDir, "SYSTEM.md"), "EXTERNAL_PI_INSTRUCTION");
  await writeFile(join(agentDir, "settings.json"), '{"defaultThinkingLevel":"high"}');
  const script = fileURLToPath(new URL("../server.mjs", import.meta.url));
  child = spawn(process.execPath, [script], {
    cwd: agentDir, windowsHide: true, stdio: ["ignore", "pipe", "inherit"],
    env: {
      PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, HOME: agentDir, USERPROFILE: agentDir,
      PI_CODING_AGENT_DIR: agentDir, PI_OFFLINE: "1", PI_SKIP_VERSION_CHECK: "1",
      PI_SIDECAR_API: endpoint, PI_SIDECAR_MODEL: "unrelated", PI_SIDECAR_PORT: "0",
    },
  });
  const output = createInterface({ input: child.stdout, signal: t.signal });
  let url;
  for await (const line of output) {
    const ready = line.match(/listening on (127[.]0[.]0[.]1:[0-9]+)/);
    if (ready) {
      url = "http://" + ready[1];
      break;
    }
  }
  assert.ok(url, "Pi 对话服务在开始监听前就已退出");
  async function ask(path, text, trialSummary, shortEdit) {
    const res = await fetch(url + path, {
      signal: t.signal, method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
      model: "local-check", protocol: "openai-chat", modelToken: "t".repeat(43),
        conversationId: "review", profile: "library", text,
        context: { blockMetric: "loans", trialSummary, shortEdit },
      }),
    });
    const body = await res.text();
    assert.equal(res.status, 200, body);
    assert.match(body, /已收到/);
  }
  const trial = { metric: "loans", recordCount: 73159 };
  await ask("/chat/stream", "第一问", trial);
  assert.equal(overlapped, true);
  const unknown = await fetch(url + "/chat/stream", {
    signal: t.signal, method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ conversationId: "review", text: "不要转发", model: "unregistered" }),
  });
  assert.equal(unknown.status, 400);
  assert.match((await unknown.json()).error, /没有改用其他模型/);
  assert.equal(requests.length, 2);
  assert.ok(!JSON.stringify(requests).includes("EXTERNAL_PI_INSTRUCTION"));
  await ask("/chat", "第二问");
  await ask("/chat/stream", "第三问", { expired: true });
  await ask("/chat", "第四问", { metric: "loans", recordCount: 58261 });
  await ask("/chat/stream", "第五问");
  assert.equal(requests.length, 6);
  assert.deepEqual(requests[1].slice(-2).map(m => m.role), ["tool", "tool"]);
  for (const messages of requests) {
    const users = messages.filter(m => m.role === "user");
    assert.doesNotMatch(JSON.stringify(users), /当前编辑器上下文|不要转发|73159|58261/);
    const system = messages.filter(m => ["system", "developer"].includes(m.role));
    assert.equal(system.length, 1);
    assert.equal(system[0].content.split(replyGuide).length, 2);
    assert.match(JSON.stringify(system), /当前编辑器上下文/);
  }
  const occurrences = value => requests.map(r => JSON.stringify(r).split(value).length - 1);
  assert.deepEqual(occurrences("73159"), [1, 1, 0, 0, 0, 0]);
  assert.deepEqual(occurrences("58261"), [0, 0, 0, 0, 1, 0]);
  assert.deepEqual(occurrences("当前编辑器上下文"), [1, 1, 1, 1, 1, 1]);
  assert.match(JSON.stringify(requests[3]), /试跑引用已失效/);
  assert.match(JSON.stringify(requests[3]), /第一问/);
  assert.match(JSON.stringify(requests[3]), /第二问/);
  const blocks = [{ ref: "b2", blockIndex: 2, blockType: "text", metric: "", columns: [] }];
  await ask("/chat", "第六问", undefined, { selected: "b2", blocks, metrics: [] });
  assert.match(JSON.stringify(requests.at(-1).at(-1)), /本轮选区 b2.*未绑定任何指标/);
  await ask("/chat", "第七问");
  assert.doesNotMatch(JSON.stringify(requests.at(-1)), /本轮选区 b2/);
});

test("用真实选区区分待审和属性，累计列不是累计线的必要条件", () => {
  const selected = {
    ref: "b5", blockType: "chart", blockIndex: 1, sectionTitle: "调用结构", title: "本月接口调用", metric: "api_split", columns: [],
  };
  const context = {
    blockConfig: { chart_type: "pareto", mixed_a: "count", pareto_complete: true }, blockMetric: "api_split",
    shortEdit: { selected: "b5", blocks: [selected], metrics: [{ id: "api_split", ref: "m1", label: "接口请求" }] },
  };
  const streaming = buildContextBlock(context, new Map(), { stream: true });
  assert.match(streaming, /我可送审改标题；属性可调图表类型、字段映射/);
  assert.match(streaming, /没有累计列，只要可核实全量也能算累计占比；未核实不保证/);
  assert.match(streaming, /试跑汇总.*实际数据时应说明无法确认/);
  assert.match(streaming, /b5 = .*本月接口调用/);
  assert.match(streaming, /"metricId":"api_split"/);
  assert.doesNotMatch(streaming, /核对兼容后换指标/);
  const nonStreaming = buildContextBlock(context, new Map());
  assert.match(nonStreaming, /属性可调图表类型、字段映射/);
  assert.doesNotMatch(nonStreaming, /我可送审/);
  const table = { ...selected, blockType: "table", columns: [
    { ref: "c1", label: "接口" }, { ref: "c2", label: "调用量" },
  ] };
  const tableText = buildContextBlock({ ...context, shortEdit: { ...context.shortEdit, blocks: [table] } }, new Map(), { stream: true });
  assert.match(tableText, /我可送审改标题、选择或重排已有列；属性可调选择指标、配置表格列/);
  assert.doesNotMatch(tableText, /累计贡献图|核对兼容后换指标|属性可调图表类型/);
  assert.match(tableText, /c2 = 调用量/);
  const noSelection = buildContextBlock({ ...context, shortEdit: { ...context.shortEdit, selected: null } }, new Map(), { stream: true });
  assert.doesNotMatch(noSelection, /本块：|累计贡献图/);
});

test("操作回执保留最近的唯一状态，超长历史不能挤掉最新回执", () => {
  const rows = Array.from({ length: 40 }, (_, i) => ({ id: "item-" + i, title: "update-" + i }));
  const prompt = draftReceipts => buildContextBlock({ draftReceipts }, new Map(), { stream: true });
  const text = prompt([...rows, { id: "item-39", title: "newest" }]);
  assert.ok(!text.includes("update-9") && !text.includes("update-39"));
  assert.ok(text.includes("update-10") && text.indexOf("update-10") < text.indexOf("newest"));
  const limited = prompt([{ id: "very-long", title: "x".repeat(9000) }, rows[39]]);
  assert.ok(!limited.includes("very-long") && limited.includes("update-39"));
});
