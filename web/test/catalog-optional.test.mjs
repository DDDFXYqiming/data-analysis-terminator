import assert from "node:assert/strict";
import test from "node:test";
import { formModule, moduleEntryNotes, omittedFormParams, sourceRestriction, usableModule } from "../src/catalogInfo.ts";

const base = { name: "old_es", params: [], requires_llm: false, upstream_inputs: [], execution: "elasticsearch",
  engine_support: { duckdb: { state: "unavailable", reason: "Requires Elasticsearch" },
    elasticsearch: { state: "direct", reason: "" } } };
const optional = { key: "nested", type: "object", required: false, formOmit: "省略后不显示分组", formOmitChangesShape: true };
test("form entry allows only an explicit omission, not optional by default", () => {
  assert.equal(usableModule({ ...base, params: [optional] }), true);
  assert.equal(usableModule({ ...base, params: [{ ...optional, formOmit: undefined }] }), false);
  assert.equal(usableModule({ ...base, params: [{ ...optional, required: true }] }), false);
  assert.equal(usableModule({ ...base, params: [{ ...optional, key: "field" }] }), false);
  assert.equal(usableModule({ ...base, params: [{ key: "points", type: "array", itemType: "number" }] }), false);
  assert.equal(usableModule({ ...base, params: [{ key: "fields", type: "array", itemType: "string" }] }), true);
  assert.equal(usableModule({ ...base, requires_llm: true, params: [optional] }), false);
  assert.equal(usableModule({ ...base, upstream_inputs: ["facts"], params: [optional] }), false);
  assert.match(sourceRestriction({ ...base, params: [optional] }, true), /Elasticsearch/);
});
test("shape changes are disclosed; projected fields cannot go into the form draft", () => {
  const operator = { key: "operator", type: "enum", options: ["missing", "exists", "range"], formOptions: ["missing", "exists"] };
  const schema = { ...base, params: [optional, operator] };
  assert.deepEqual(omittedFormParams(schema), [optional]);
  assert.deepEqual(moduleEntryNotes(schema), ["高级项可留空", "省略后不显示分组"]);
  assert.deepEqual(formModule(schema).params, [{ ...operator, options: ["missing", "exists"] }]);
  assert.deepEqual(schema.params[1].options, ["missing", "exists", "range"]);
});

test("日期嵌套聚合支持分类控件，不放开任意对象", () => {
  const param = { ...optional, key: "sub_agg" };
  const schema = { ...base, name: "date_histogram_nested", params: [param] };
  assert.deepEqual(formModule(schema).params, [param]);
  assert.deepEqual(omittedFormParams(schema), []);
  assert.equal(usableModule(schema), true);
  assert.equal(usableModule({ ...base, params: [{ ...param, formOmit: undefined }] }), false);
  assert.equal(usableModule({ ...base, params: [{ key: "enabled", type: "boolean" }] }), true);
});

test("the module catalog's engine capability does not guess from the old execution label", () => {
  const adapted = { ...base, engine_support: { ...base.engine_support,
    duckdb: { state: "conditional", reason: "Uses a declared scalar field" } } };
  assert.equal(sourceRestriction(adapted, true), "");
  assert.equal(sourceRestriction(base, false), "");
  assert.match(sourceRestriction(base, true), /Elasticsearch/);
  assert.ok(moduleEntryNotes(adapted).includes("Uses a declared scalar field"));
});
