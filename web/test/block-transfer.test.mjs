import assert from "node:assert/strict";
import test from "node:test";
import { planBlockTransfer } from "../src/blockTransfer.ts";
import { requiredMetrics } from "../src/findings.ts";

const block = (type, config, metric = "") => ({ type, metric, config, data: null });
const ids = new WeakMap();
let id = 0;
const identity = b => {
  if (!ids.has(b)) ids.set(b, String(++id));
  return ids.get(b);
};
const section = (id, chapter, blocks) => ({ id, chapter, title: id, blocks });
const chart = block("chart", { title: "趋势", rows: "items", chart_type: "line" }, "flow");
const findings = block("findings", { items: [{ text: "见{figure_ref:趋势}", metric: "flow" }, { text: "{total}", metric: "volume" }] });
const ledger = block("table", { ledger_only: true, ledger_append: true, ledger_sheet: "全量", rows: "items",
  columns: [{ key: "key", label: "分类" }], sort: { by: "count", order: "desc" } }, "flow");
const options = (b, destination, mode = "move") =>
  ({ source: "a", destination, blocks: [identity(b)], mode, before: null });

test("moves into another section atomically and keeps same-chapter numbered references", () => {
  const table = block("table", { title: "别的表" });
  const sections = [section("a", "1", [chart, findings]), section("b", "1", [table])];
  const result = planBlockTransfer(sections, options(chart, "b"), identity);
  assert.equal(result.index, 1);
  assert.deepEqual(result.updates, { a: [findings], b: [table,chart] });
  assert.deepEqual(sections[0].blocks, [chart, findings]);
});

test("blocks newly missing or ambiguous references and same-title retargeting", () => {
  const other = block("chart", { title: "趋势" }, "other");
  const sections = [section("a", "1", [chart, findings]), section("b", "1", []), section("c", "2", [other])];
  assert.match(planBlockTransfer(sections, options(chart, "c"), identity).error, /会失效/);
  assert.match(planBlockTransfer(sections, options(chart, "b", "copy"), identity).error, /同名图表/);
  assert.match(planBlockTransfer(sections, options(findings, "c"), identity).error, /另一块同名内容/);
});

test("copy a self-contained row across chapters, preserve layout and fields and isolate worksheet", () => {
  const row = block("row", { ratios: [1, 2, 3], blocks: [
    { ...chart.config, type: chart.type, metric: chart.metric },
    { ...findings.config, type: findings.type },
    { ...ledger.config, type: ledger.type, metric: ledger.metric, province_column: { metric: "province" } },
  ] });
  const sections = [section("a", "1", [row]), section("c", "2", [])];
  const result = planBlockTransfer(sections, options(row, "c", "copy"), identity, ["全量（副本）"]);
  assert.equal(result.updates.a, undefined);
  assert.deepEqual(result.newSheets, ["全量（副本2）"]);
  const duplicate = result.updates.c[0];
  assert.deepEqual(duplicate.config.ratios, row.config.ratios);
  assert.deepEqual(duplicate.config.blocks.slice(0,2), row.config.blocks.slice(0,2));
  assert.notEqual(duplicate.config.blocks[1], row.config.blocks[1]);
  assert.deepEqual(duplicate.config.blocks[2], { ...row.config.blocks[2], ledger_sheet: "全量（副本2）" });
  assert.deepEqual([...new Set(requiredMetrics(duplicate))], ["flow", "volume", "province"]);
});

test("batch reorder in one section keeps original relative order, validates anchor and rejects no-op", () => {
  const spare = block("table", { title: "定位表" });
  const unrelated = block("table", { title: "无关表" });
  const sections = [section("a", "1", [chart, spare, findings, unrelated])];
  const request = { source: "a", destination: "a", mode: "move", blocks: [identity(findings), identity(chart)], before: identity(unrelated) };
  const result = planBlockTransfer(sections, request, identity);
  assert.deepEqual(result.updates.a, [spare, chart, findings, unrelated]);
  assert.equal(result.index, 1);
  assert.deepEqual(sections[0].blocks, [chart, spare, findings, unrelated]);
  assert.match(planBlockTransfer(sections, {...request, before: identity(chart)}, identity).error, /插入位置已变化/);
  assert.match(planBlockTransfer(sections, {...request, blocks: [identity(unrelated)], before: null}, identity).error, /顺序没有变化/);
  assert.match(planBlockTransfer(sections, {...request, blocks: ["stale", identity(chart)]}, identity).error, /所选内容块已变化/);
});

test("chart and its finding can move or copy between chapters as a batch but fail as a partial batch", () => {
  const sections = [section("a", "1", [chart, findings]), section("c", "2", [])];
  const request = { ...options(chart, "c"), blocks: [identity(findings), identity(chart)] };
  const moved = planBlockTransfer(sections, request, identity);
  assert.deepEqual(moved.updates, { a: [], c: [chart, findings] });
  const copied = planBlockTransfer(sections, {...request, mode: "copy"}, identity);
  assert.deepEqual(copied.updates.c, [chart, findings]);
  assert.notEqual(copied.updates.c[0], chart);
  assert.equal(copied.updates.a, undefined);
  assert.match(planBlockTransfer(sections, options(chart, "c"), identity).error, /会失效/);
});

test("copying multiple ledger blocks allocates distinct names across the entire move", () => {
  const other = block("table", {...ledger.config}, "other");
  const sections = [section("a", "1", [ledger, other]), section("b", "1", [])];
  const plan = planBlockTransfer(sections,
    {...options(ledger, "b", "copy"), blocks: [identity(ledger), identity(other)]}, identity, ["全量（副本）"]);
  assert.deepEqual(plan.newSheets, ["全量（副本2）", "全量（副本3）"]);
  assert.deepEqual(plan.updates.b.map(item => item.config.ledger_sheet), plan.newSheets);
  assert.deepEqual(sections[0].blocks.map(item => item.config.ledger_sheet), ["全量", "全量"]);
});
