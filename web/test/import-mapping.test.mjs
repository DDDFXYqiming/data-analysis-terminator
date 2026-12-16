import assert from "node:assert/strict";
import test from "node:test";
import { duplicateTargets, splitMappingRows } from "../src/importMapping.ts";

const row = (source, target, status, extra = {}) => ({
  source, target, status, candidates: target ? [target] : [], required: false, ...extra,
});

const overridesOf = (rows) => Object.fromEntries(rows.map((r) => [r.source, r.status === "ambiguous" ? "" : r.target]));

test("有推荐值的行默认折叠，只把需要确认的行摆到前面（#50）", () => {
  const rows = [
    row("loan_date", "loan_date", "exact"),
    row("分馆名称", "branch_name", "alias"),
    row("Loan Days", "loan_days", "normalized"),
    row("神秘列", "", "unmatched"),
  ];
  const overrides = overridesOf(rows);
  const { needsConfirm, autoMatched } = splitMappingRows(rows, overrides);
  assert.deepEqual(needsConfirm.map((r) => r.source), ["神秘列"]);
  assert.deepEqual(autoMatched.map((r) => r.source), ["loan_date", "分馆名称", "Loan Days"]);
});

test("有冲突的行必须确认：两列指向同一个字段", () => {
  const rows = [
    row("loan_date", "loan_date", "exact"),
    row("借阅日期", "loan_date", "alias"),
  ];
  const overrides = { loan_date: "loan_date", 借阅日期: "loan_date" };
  assert.deepEqual([...duplicateTargets(overrides)], ["loan_date"]);
  const { needsConfirm, autoMatched } = splitMappingRows(rows, overrides);
  assert.equal(needsConfirm.length, 2, "两列都进确认区");
  assert.equal(autoMatched.length, 0);
});

test("用户手动改过的行进确认区，即使改成了另一个有推荐值的字段", () => {
  const rows = [row("loan_date", "loan_date", "exact"), row("借阅时间", "loan_time", "alias")];
  const overrides = { loan_date: "loan_date", 借阅时间: "loan_date" };
  const { needsConfirm } = splitMappingRows(rows, overrides);
  assert.deepEqual(needsConfirm.map((r) => r.source), ["loan_date", "借阅时间"]);
});

test("用户手动指了未对应的列 → 进确认区，其余照旧折叠", () => {
  const rows = [row("loan_date", "loan_date", "exact"), row("神秘列", "", "unmatched")];
  const overrides = { loan_date: "loan_date", 神秘列: "reader_type" };
  const { needsConfirm, autoMatched } = splitMappingRows(rows, overrides);
  assert.deepEqual(needsConfirm.map((r) => r.source), ["神秘列"]);
  assert.deepEqual(autoMatched.map((r) => r.source), ["loan_date"]);
});

test("用户明确「不使用这一列」→ 进确认区显示为未对应", () => {
  const rows = [row("loan_date", "loan_date", "exact"), row("多余列", "", "unmatched")];
  const overrides = { loan_date: "loan_date", 多余列: "" };
  const { needsConfirm } = splitMappingRows(rows, overrides);
  assert.deepEqual(needsConfirm.map((r) => r.source), ["多余列"]);
});

test("ambiguous 状态（后端没给推荐）不进自动组", () => {
  const rows = [row("loan_date", "", "ambiguous", { candidates: ["loan_date", "loan_time"] })];
  const { needsConfirm, autoMatched } = splitMappingRows(rows, { loan_date: "" });
  assert.equal(autoMatched.length, 0);
  assert.deepEqual(needsConfirm.map((r) => r.source), ["loan_date"]);
});

test("空行集 / undefined 不炸", () => {
  assert.deepEqual(splitMappingRows(undefined, {}), { needsConfirm: [], autoMatched: [] });
  assert.deepEqual(splitMappingRows([], {}), { needsConfirm: [], autoMatched: [] });
});
