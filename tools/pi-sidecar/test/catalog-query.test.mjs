import test from "node:test";
import assert from "node:assert/strict";
import { catalogPage, CatalogQueryError } from "../catalog-query.mjs";

const secret = Buffer.from("fixture-catalog-secret");
const items = [
  { id: "lib_total", module: "count_total", label: "借阅总量" },
  { id: "lib_month_trend", module: "date_histogram", label: "月度趋势" },
  { id: "lib_month_stats", module: "trend_stats", label: "月度比较" },
  { id: "other", module: "terms_distribution", title: "分馆月度分布" },
];
const page = options => catalogPage({ items, kind: "metrics", secret, binding: { profile: "library" }, ...options });

test("候选按精确、前缀、包含排序并支持模块与别名", () => {
  assert.deepEqual(page({ query: "月度" }).items.map(x => x.id), ["lib_month_trend", "lib_month_stats", "other"]);
  assert.deepEqual(page({ query: "date_histogram" }).items.map(x => x.id), ["lib_month_trend"]);
  assert.deepEqual(page({ query: "lib_total" }).items.map(x => x.id), ["lib_total"]);
});

test("连续游标无重复无遗漏并说明后续数量", () => {
  const first = page({ query: "lib_", limit: 2 });
  assert.equal(first.total, 4);
  assert.equal(first.matched, 3);
  assert.equal(first.offset, 0);
  assert.equal(first.end, 2);
  assert.equal(first.hasMore, true);
  const second = page({ query: "lib_", limit: 2, cursor: first.nextCursor });
  assert.deepEqual([...first.items, ...second.items].map(x => x.id), ["lib_total", "lib_month_trend", "lib_month_stats"]);
  assert.equal(second.hasMore, false);
  assert.equal(second.nextCursor, null);
});

test("篡改、跨查询、跨档案或目录变化都拒绝旧游标", () => {
  const { nextCursor } = page({ query: "lib_", limit: 1 });
  assert.throws(() => page({ query: "lib_", limit: 1, cursor: nextCursor.slice(0, -1) + "x" }), CatalogQueryError);
  assert.throws(() => page({ query: "lib_month", limit: 1, cursor: nextCursor }), CatalogQueryError);
  assert.throws(() => page({ query: "lib_", limit: 2, cursor: nextCursor }), CatalogQueryError);
  assert.throws(() => catalogPage({ items, kind: "metrics", query: "lib_", limit: 1, cursor: nextCursor, secret, binding: { profile: "cafe" } }), CatalogQueryError);
  assert.throws(() => page({ query: "lib_", limit: 1, cursor: nextCursor, items: [...items, { id: "new", module: "count_total" }] }), CatalogQueryError);
});

test("空目录和零命中不伪造候选，默认无参兼容", () => {
  assert.deepEqual(page({ items: [], query: "x" }).items, []);
  assert.equal(page({ query: "不存在" }).matched, 0);
  assert.equal(page({ limit: 50 }).offset, 0);
  assert.equal(page({ limit: 50 }).items.length, items.length);
});
