import test from "node:test";
import assert from "node:assert/strict";
import {chartMatrix} from "../src/chartMatrix.ts";
import {facetMarks} from "../src/longSeries.ts";

const grid = [
  {region: "A", month: "10月", n: 80}, {region: "A", month: "1月", n: 0},
  {region: "B", month: "2月", n: 50}, {region: "B", month: "1月", n: 1},
  {region: "C", month: "10月", n: 3},
];
const view = (items, options, extra = {}) => chartMatrix({...extra, items}, items, {
  row_key: "region", col_key: "month", value: "n", chart_options: options,
});
test("matrix keeps one rank-selected row set, real zero, and unknown cells", () => {
  const items = [...grid, {region: "A", month: "2月", n: 20}];
  const raw = view(items, {matrix_top_n: 2, unit: "件"});
  assert.deepEqual(raw.rows, ["A", "B"]);
  assert.deepEqual(raw.cols, ["1月", "2月", "10月"]);
  assert.deepEqual(raw.values, [[0,20,80],[1,50,null]]);
  const normalized = view(items.reverse(), {matrix_top_n: 2, matrix_scale: "row_percent"});
  assert.deepEqual(normalized.values, [[0,20,80],[null,null,null]]);
  assert.equal(normalized.unit, "%");
  assert.equal(normalized.max, 100);
  assert.match(normalized.note, /1 行分母未知/);
});

test("facet marks respect a real zero and a missing immediate baseline", () => {
  assert.deepEqual(facetMarks([3, null, 0], "extrema").map(m => m.value), [0,3]);
  assert.match(facetMarks([3, null, 0], "latest_change")[0].change, /环比无基数/);
  assert.match(facetMarks([4, 8, 0], "latest_change")[0].change, /-100%/);
  assert.deepEqual(facetMarks([4, 8, null], "latest_change"), []);
});
