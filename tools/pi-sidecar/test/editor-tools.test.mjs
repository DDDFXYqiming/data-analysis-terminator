import assert from "node:assert/strict";
import test from "node:test";
import { buildTools } from "../editor-tools.mjs";
import { registerDesignCardTools } from "../design-cards.mjs";
import { registeredTools, turnPolicy } from "../turn-policy.mjs";
import { queryStructure } from "../structure-query.mjs";

function registry() {
  const profile = { value: "demo", signal: new AbortController().signal };
  const tools = new Map();
  const events = new Map();
  const proposals = [];
  const policy = turnPolicy({ profile: profile.value }, true);
  const pi = {
    on: (name, handler) => events.set(name, handler),
    registerTool(tool) {
      assert.ok(!tools.has(tool.name));
      tools.set(tool.name, tool);
    },
  };
  const draft = { permits: policy.permits };
  buildTools(pi, profile, { emit: op => proposals.push(op) }, draft);
  registerDesignCardTools(pi, draft);
  const call = (name, input) => tools.get(name).execute("step", input);
  return { tools, profile, call, events, proposals };
}

test("各组工具注册一次，方案查询共享同轮在途读取，完成后读取最新值", async t => {
  const { tools, profile, call, proposals } = registry();
  assert.deepEqual([...tools.keys()].sort(), [...registeredTools].sort());
  let requests = 0;
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(new URL(url).pathname, "/api/profiles/demo");
    assert.equal(init.signal, profile.signal);
    assert.equal(init.method ?? "GET", "GET");
    const metrics = [{ id: "orders", module: "terms_distribution", size: ++requests }];
    return Response.json({ parts: { metrics: { metrics } } });
  });
  const definition = () => call("get_metric_definition", { metricId: "orders" });
  const [list, first] = await Promise.all([call("list_metrics", {}), definition()]);
  assert.match(list.content[0].text, /orders/);
  assert.equal(JSON.parse(first.content[0].text).size, 1);
  assert.equal(requests, 1);
  assert.equal(JSON.parse((await definition()).content[0].text).size, 2);
  assert.deepEqual(proposals, []);
});

test("上一轮的失败不能复用或清除下一轮的请求", async t => {
  const { profile, call, events } = registry();
  const reads = [];
  t.mock.method(globalThis, "fetch", (url, { signal }) => new Promise((resolve, reject) => {
    reads.push({ resolve, signal, reject });
  }));
  const read = () => call("get_metric_definition", { metricId: "orders" });
  const old = read();
  profile.signal = new AbortController().signal;
  const next = read();
  assert.equal(reads.length, 2);
  assert.notEqual(reads[0].signal, reads[1].signal);
  reads[0].reject(new Error("stale"));
  await assert.rejects(old, /stale/);
  const joined = read();
  assert.equal(reads.length, 2);
  reads[1].resolve(Response.json({ parts: { metrics: { metrics: [{ id: "orders" }] } } }));
  assert.deepEqual(await joined, await next);
  profile.signal = AbortSignal.abort();
  assert.equal(events.get("tool_call")({ toolName: "list_metrics" }).block, true);
  await assert.rejects(read(), { name: "AbortError" });
  assert.equal(reads.length, 2);
});

test("分页只构造命中页的块，保留原序号、跨页总数和未知块数", () => {
  const copies = [];
  const sections = Array.from({ length: 30 }, (_, i) => ({
    id: String(i), blocks: [{ type: "text" }, { type: "chart", get title() { copies.push(i); return String(i); } }],
  }));
  sections.push({ id: "unknown" });
  const chapters = [{ id: "c", sections }];
  const result = queryStructure(chapters, { blockType: "chart", offset: 12, limit: 2 });
  assert.deepEqual(copies, [12, 13]);
  assert.equal(result.matched, 30);
  assert.equal(result.hasMore, true);
  assert.deepEqual(result.totals, { chapters: 1, sections: 31 });
  assert.deepEqual(result.items.map(i => [i.section.position, i.blocks[0].no]), [[13, 2], [14, 2]]);
  assert.deepEqual(queryStructure(chapters, { offset: 31 }).items, []);
});
