import { savedBlockShape } from "../src/blockPersistence.ts";
import assert from "node:assert/strict";
import test from "node:test";
import { blockPatchProblem, chartTypes } from "../../tools/pi-sidecar/block-patch.mjs";
import {
  chartAvailability, chartShapeOf, chartShapePatch, chartShapes, chartToTablePatch, tableToChartPatch,
} from "../src/chartCapabilities.ts";

const table = {
  type: "table", metric: "loans",
  config: { columns: [{ key: "key" }, { key: "count" }], chart_options: { color: "blue" } },
  data: { items: [{ key: "文学", count: 2 }, { key: "历史", count: 1 }] },
};

test("AI 工具接受的四种基础图形均可在编辑器选择、保存和回读", () => {
  assert.deepEqual([...chartTypes].sort(), ["area", "bar", "line", "pie"]);
  const shapes = new Set(chartShapes.map(shape => shape.value));
  for (const shape of chartTypes) {
    assert.ok(shapes.has(shape));
    const chart = { ...table, ...tableToChartPatch(table, shape) };
    assert.equal(chartAvailability(chart)[shape].enabled, true);
    assert.equal(chart.config.chart_type, shape);
    assert.equal(blockPatchProblem(chartShapePatch(shape, table.config)), null);
    const stored = savedBlockShape(chart);
    assert.equal(stored.type, "chart");
    assert.equal(chartShapeOf({ config: stored }), shape);
    assert.deepEqual(chartToTablePatch(chart).config, table.config);
  }
});

test("横向条形图使用 bar 和方向选项，换回折线保留无关样式", () => {
  const bar = tableToChartPatch(table, "barh");
  assert.equal(chartShapeOf(bar), "barh");
  assert.equal(bar.config.chart_type, "bar");
  assert.deepEqual(bar.config.chart_options, { color: "blue", vertical: true });
  const line = chartShapePatch("line", bar.config);
  assert.equal(line.chart_type, "line");
  assert.deepEqual(line.chart_options, { color: "blue", vertical: false });
  assert.equal(bar.config.chart_options.vertical, true);
});

test("不把缺少分组和行列数据的普通表格当成堆叠或热力图", () => {
  const available = chartAvailability(table);
  for (const shape of ["stack", "heat", "line_anomaly"]) {
    assert.equal(available[shape].enabled, false);
    assert.ok(available[shape].reason);
  }
});

test("工具拒绝未知值和伪装成单个字符串的数组", () => {
  for (const value of [["line"], ["bar"], null, {}, 42, "barh", "unknown"]) {
    const reason = blockPatchProblem({ chart_type: value });
    assert.match(reason, /chart_type/);
    assert.match(reason, /字符串/);
    for (const type of chartTypes) assert.ok(reason.includes(type));
  }
});

test("驼峰键会给出具体改法，其余合法配置不受影响", () => {
  const corrections = { chartType: "chart_type", chartOptions: "chart_options", emptyText: "empty_text" };
  for (const [key, expected] of Object.entries(corrections)) {
    const reason = blockPatchProblem({ [key]: "value" });
    assert.ok(reason.includes(key) && reason.includes(expected));
    assert.match(reason, /读不到/);
  }
  assert.equal(blockPatchProblem({ rows: "items", custom_note: "ok", empty_text: "空" }), null);
});

test("预览带回的旧类型不能覆盖切换结果，往返后保留原表列", () => {
  const original = { ...table, config: { ...table.config, type: "table" } };
  const converted = { ...original, ...tableToChartPatch(original, "barh") };
  const stored = savedBlockShape(converted);
  assert.equal(stored.type, "chart");
  assert.equal(stored.chart_type, "bar");
  assert.equal(stored.chart_options.vertical, true);
  assert.equal(stored.metric, "loans");
  const reopened = { ...converted, config: stored };
  const back = savedBlockShape({ ...reopened, ...chartToTablePatch(reopened) });
  assert.equal(back.type, "table");
  assert.deepEqual(back.columns, original.config.columns);
});

test("并排子块也按当前类型和指标保存，排除运行时取数结果", () => {
  const stale = { ...table, type: "chart", config: { type: "table", metric: "old", data: { test: true }, sample: true } };
  const row = savedBlockShape({ type: "row", metric: "", config: { blocks: [stale, { type: "text", text: "ok" }], ratios: [2, 1] } });
  assert.deepEqual(row, { type: "row", blocks: [{ type: "chart", metric: "loans" }, { type: "text", text: "ok" }], ratios: [2, 1] });
});

test("日历已指定完整范围时，真实空结果仍可显示缺记录",()=>{
  const block={type:"chart",data:{rows:[]},config:{rows:"rows",chart_type:"calendar",cal_from:"2024-02-01",cal_to:"2024-03-01"}};
  assert.equal(chartAvailability(block).calendar.enabled,true);
  assert.equal(chartAvailability({...block,config:{...block.config,cal_to:""}}).calendar.enabled,false);
});
