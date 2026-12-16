import assert from "node:assert/strict";
import test from "node:test";
import { columnLabelFor, mappingLabels, rowLabelFor, tableColumnName } from "../src/ledgerLabels.ts";

test("行组名称与字段名称分开，未知键原样显示", () => {
  assert.equal(rowLabelFor("points"), "趋势数据点");
  assert.equal(rowLabelFor("buckets"), "分组统计");
  assert.equal(rowLabelFor("items"), "明细项");
  for (const key of ["vendor.column".repeat(16), "constructor", "toString", "__proto__"]) {
    assert.equal(rowLabelFor(key), key);
    assert.equal(columnLabelFor(key), key);
  }
});

test("图表按模块区分时间和名称，同名字段保留不同原始键", () => {
  assert.equal(mappingLabels(["key"], "date_histogram").get("key"), "时间");
  assert.equal(mappingLabels(["key"]).get("key"), "名称");
  const keys = ["name", "key", "count", "doc_count", "unknown_key"];
  const labels = mappingLabels(keys);
  assert.deepEqual([...labels.keys()], keys);
  assert.deepEqual([...labels.values()], ["名称（name）", "名称（key）", "数量（count）", "数量（doc_count）", "unknown_key"]);
});

test("重复、空白和超长列名不影响按序号识别具体列", () => {
  const column = { key: "a", label: "订单量" };
  assert.equal(tableColumnName(column, 0), "第 1 列 · 订单量");
  assert.equal(tableColumnName(column, 1), "第 2 列 · 订单量");
  assert.equal(tableColumnName({ key: "time", label: "  " }, 2), "第 3 列 · time");
  assert.equal(tableColumnName({ key: "", label: "长".repeat(128) }, 3), "第 4 列 · " + "长".repeat(128));
});
