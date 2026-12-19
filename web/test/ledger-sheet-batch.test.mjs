import test from "node:test";
import assert from "node:assert/strict";
import {
  commonColumnKeys, linkedSheets, linkedWorksheetShapeChanged, planSheetBatch, sheetNamesChanged, targetSheets, validateLinkedSheetNames,
} from "../src/ledgerSheetBatch.ts";

const c = (key, label = key) => ({ key, label, options: { format: "text" } });
const s = (sheetName, columns = [c("id", "编号"), c("count", "计数")]) => ({
  sheetName, columns, rows: "totals.by_group", options: {
    limit: 6, page_rows: 2, row_filter: { key: "count", op: "gt", value: 0 }, limit_unbounded: false,
  },
});
const l = (key, metric, sheets) => ({ key, metric, options: { category: "业务" }, sheets });
const blank = (selected = ["0:1"]) => ({ selected, prefix: "", sheetMove: "keep" });
const original = () => [l("账簿", "q", [s("首表"), s("乙表"), s("丙表")]), l("地区", "u", [s("外表"), s("地区表")])];

test("batch numbers follow original order and keep relative order within their own ledgers", () => {
  const input = original();
  const prior = structuredClone(input);
  const plan = planSheetBatch(input, { ...blank(["1:1", "0:2", "0:1"]), sequence: 9, prefix: "2.3",
    sheetMove: "first", column: { key: "count", label: "办理件数", move: "first" } }, linkedSheets({}));
  assert.equal(plan.changed, true);
  assert.deepEqual(plan.preview.map(p => [p.before, p.name, p.oldPosition, p.position]), [
    ["乙表", "2.3 09 乙表", 2, 1], ["丙表", "2.3 10 丙表", 3, 2], ["地区表", "2.3 11 地区表", 2, 1],
  ]);
  assert.deepEqual(plan.drafts.map(x => x.sheets.map(t => t.sheetName)), [
    ["2.3 09 乙表", "2.3 10 丙表", "首表"], ["2.3 11 地区表", "外表"],
  ]);
  assert.equal(plan.drafts[0].sheets[0].options, input[0].sheets[1].options);
  assert.equal(plan.drafts[0].sheets[0].rows, input[0].sheets[1].rows);
  assert.equal(plan.drafts[1].metric, "u");
  assert.equal(plan.drafts[1].options, input[1].options);
  assert.deepEqual(plan.drafts[0].sheets[0].columns.map(x => [x.key, x.label]), [["count", "办理件数"], ["id", "编号"]]);
  assert.deepEqual(input, prior);
});

test("common columns require an exact unique key in every selected sheet", () => {
  const input = original();
  input[1].sheets[1].columns = [c("id"), c("other")];
  const links = linkedSheets({});
  const selected = ["0:1", "1:1"];
  assert.deepEqual(commonColumnKeys(targetSheets(input).filter(t => selected.includes(t.id))), ["id"]);
  assert.throws(() => planSheetBatch(input, { ...blank(selected), prefix: "可用",
    column: { key: "count", label: "数值", move: "first" } }, links), /地区表.*缺少唯一/);
  assert.deepEqual(input[0].sheets.map(t => t.sheetName), ["首表", "乙表", "丙表"]);
  assert.throws(() => planSheetBatch(input, { ...blank(), column: { key: "count", label: "编号", move: "last" } }, links), /已有列名/);
  assert.equal(planSheetBatch(input, blank(), links).drafts, input);
  assert.throws(() => planSheetBatch(input, blank(["0:8"]), links), /重新选择/);
});

test("a new workbook name must not collide or quietly truncate", () => {
  const input = original();
  input[1].sheets[0].sheetName = "a 乙表";
  assert.throws(() => planSheetBatch(input, { ...blank(), prefix: "A" }, linkedSheets({})), /重复/);
  assert.throws(() => planSheetBatch(input, { ...blank(), prefix: "段".repeat(30) }, linkedSheets({})), /31/);
  assert.throws(() => planSheetBatch(input, { ...blank(), prefix: "🧾".repeat(15) }, linkedSheets({})), /31/);
  assert.throws(() => planSheetBatch(input, { ...blank(), prefix: "销售/" }, linkedSheets({})), /非法/);
  assert.throws(() => planSheetBatch(input, { ...blank(["0:1","0:2"]), sequence: 9999 }, linkedSheets({})), /序号/);
  input[0].sheets[1].sheetName = "业务 (续3)";
  assert.throws(() => planSheetBatch(input, { ...blank(), prefix: "本月" }, linkedSheets({})), /保留名称/);
});

test("saved and unsaved direct checks and append targets protect physical names", () => {
  const saved = { content_templates: { sections: { s: { blocks: [
    { type: "row", blocks: [{ type: "table", verify_with_ledger: "乙表" }] },
    { type: "table", ledger_only: true, ledger_sheet: "新 丙表" },
  ] } } } };
  const body = { next: [{ type: "row", config: { blocks: [
    { type: "table", config: { ledger_only: true, ledger_sheet: "地区表" } },
  ] } }] };
  const links = linkedSheets(saved, body);
  assert.throws(() => planSheetBatch(original(), { ...blank(), prefix: "新" }, links), /成品核对绑定/);
  assert.throws(() => planSheetBatch(original(), { ...blank(["0:2"]), prefix: "新" }, links), /仅台账目标/);
  assert.throws(() => planSheetBatch(original(), { ...blank(["1:1"]), prefix: "新" }, links), /仅台账追加/);
  assert.equal(planSheetBatch(original(), { ...blank(), sheetMove: "first",
    column: { key: "count", label: "总数", move: "first" } }, links).changed, true);
  const recovered = planSheetBatch(original(), { ...blank(), prefix: "恢复" }, linkedSheets({})).drafts;
  assert.equal(sheetNamesChanged(original(), recovered), true);
  assert.throws(() => validateLinkedSheetNames(original(), recovered, links), /保留该工作表名称/);
  const unsupported = { ...blank(), column: { key: "count", label: "总|数", move: "keep" } };
  assert.throws(() => planSheetBatch(original(), unsupported, links), /普通文本/);
  const recoveredLabel = planSheetBatch(original(), unsupported, linkedSheets({})).drafts;
  assert.equal(linkedWorksheetShapeChanged(original(), recoveredLabel), true);
  assert.throws(() => validateLinkedSheetNames(original(), recoveredLabel, links), /普通文本/);
  const ordered = planSheetBatch(original(), { ...blank(), sheetMove: "last" }, links).drafts;
  assert.equal(sheetNamesChanged(original(), ordered), false);
  assert.doesNotThrow(() => validateLinkedSheetNames(original(), ordered, links));
});
