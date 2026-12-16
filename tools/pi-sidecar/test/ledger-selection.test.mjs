import assert from "node:assert/strict";
import test from "node:test";
import { ledgerDirectoryLines, selectLedgerColumns } from "../ledger-selection.mjs";

const config = {
  branch_monthly: {
    metric: "lib_branch_monthly",
    title: "分馆月报",
    sheets: [
      {
        sheet_name: "汇总",
        rows: "rows",
        options: { freeze: true },
        columns: [{ key: "month", label: "月份", options: { width: 12 } }, { key: "total", label: "借阅量", options: { format: "0" } }],
      },
      {
        sheet_name: "分馆明细",
        rows: "points",
        options: { freeze: true },
        columns: [
          { key: "month", label: "月份", options: { width: 14 } },
          { key: "branch", label: "分馆", options: { width: 22 } },
          { key: "total", label: "借阅量", options: { format: "#,##0" } },
          { key: "share", label: "占比", options: { format: "0.0%" } },
        ],
      },
    ],
  },
  other: {
    metric: "other_metric", sheets: [{ sheet_name: "数据", rows: "items", columns: [{ key: "id", label: "编号" }] }],
  },
};
const snapshot = { profile: "mock", status: "ready", revision: "rev-1", dirty: true, text: JSON.stringify(config) };

test("选择已有列只替换目标表列，保留顺序、标签选项、行来源及其他表", () => {
  const result = selectLedgerColumns(snapshot, { ledgerKey: "branch_monthly", sheetName: "分馆明细", columns: ["share", "month"] });
  assert.equal(result.error, undefined);
  assert.deepEqual(result.removed, ["branch", "total"]);
  assert.equal(result.reordered, true);
  const next = result.config;
  assert.equal(next.metric, "lib_branch_monthly");
  assert.equal(next.title, "分馆月报");
  assert.deepEqual(next.sheets[0], config.branch_monthly.sheets[0]);
  assert.deepEqual(next.sheets[1], {
    sheet_name: "分馆明细", rows: "points", options: { freeze: true },
    columns: [config.branch_monthly.sheets[1].columns[3], config.branch_monthly.sheets[1].columns[0]],
  });
  assert.deepEqual(result.config.sheets[0], config.branch_monthly.sheets[0]);
  assert.equal(config.branch_monthly.sheets.length, 2);
  assert.deepEqual(config.branch_monthly.sheets[1].columns.map(c => c.key), ["month", "branch", "total", "share"]);
});

test("未知目标、未知列、重复和空选择明确拒绝并给候选", () => {
  const p = (ledgerKey = "branch_monthly", sheetName = "分馆明细", columns = ["month"]) => ({ ledgerKey, sheetName, columns });
  assert.match(selectLedgerColumns(snapshot, p("missing")).error, /branch_monthly、other/);
  assert.match(selectLedgerColumns(snapshot, p(undefined, "missing")).error, /汇总.*分馆明细/);
  assert.match(selectLedgerColumns(snapshot, p(undefined, undefined, ["month", "invented"])).error, /invented.*月份（month）/);
  assert.match(selectLedgerColumns(snapshot, p(undefined, undefined, ["month", "month"])).error, /重复/);
  assert.match(selectLedgerColumns(snapshot, p(undefined, undefined, [])).error, /至少.*保留一列/);
  assert.match(selectLedgerColumns(snapshot, p(undefined, undefined, ["month", "branch", "total", "share"])).error, /完全一致/);
});

test("同名工作表、未加载或损坏快照不被当作新增或唯一目标", () => {
  const doubled = structuredClone(config);
  doubled.branch_monthly.sheets.push(structuredClone(doubled.branch_monthly.sheets[1]));
  const text = JSON.stringify(doubled);
  assert.match(selectLedgerColumns({ ...snapshot, text }, { ledgerKey: "branch_monthly", sheetName: "分馆明细", columns: ["month"] }).error, /多个候选/);
  assert.match(selectLedgerColumns(null, { ledgerKey: "new_ledger", sheetName: "Sheet1", columns: ["a"] }).error, /尚未读取完整/);
  assert.match(selectLedgerColumns({ profile: "mock", status: "invalid" }, { ledgerKey: "new_ledger", sheetName: "Sheet1", columns: ["a"] }).error, /尚未读取完整/);
  assert.match(selectLedgerColumns({ ...snapshot, text: "{" }, { ledgerKey: "branch_monthly", sheetName: "汇总", columns: ["month"] }).error, /无法读取/);
});

test("模型目录只列定位信息，不含自由选项和数据行", () => {
  const text = ledgerDirectoryLines(snapshot).join("\n");
  assert.match(text, /含未保存改动/);
  assert.match(text, /branch_monthly/);
  assert.match(text, /分馆明细/);
  assert.match(text, /借阅量/);
  assert.match(text, /select_ledger_columns/);
  assert.doesNotMatch(text, /freeze|#,##0|width|raw-secret-row/);
});
