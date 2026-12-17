import assert from "node:assert/strict";
import test from "node:test";
import { addLedgerSheet, ledgerDirectoryLines, newLedgerBase, selectLedgerColumns } from "../ledger-selection.mjs";

import { registerLedgerTools } from "../ledger-tools.mjs";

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
  assert.match(text, /add_ledger_sheet/);
  assert.doesNotMatch(text, /freeze|#,##0|width|raw-secret-row/);
});

test("追加工作表复制来源行和选项、保留旧表并可按顺序选列", () => {
  const result = addLedgerSheet(snapshot, {
    ledgerKey: "branch_monthly", sourceSheetName: "分馆明细", sheetName: "精简明细", columns: ["branch", "total"],
  });
  assert.equal(result.error, undefined);
  assert.equal(result.config.metric, config.branch_monthly.metric);
  assert.equal(result.config.sheets.length, 3);
  assert.deepEqual(result.config.sheets.slice(0, 2), config.branch_monthly.sheets);
  assert.deepEqual(result.config.sheets[2], {
    sheet_name: "精简明细", rows: "points", options: { freeze: true },
    columns: [config.branch_monthly.sheets[1].columns[1], config.branch_monthly.sheets[1].columns[2]],
  });
  assert.deepEqual(result.columns, ["branch", "total"]);
  assert.equal(config.branch_monthly.sheets.length, 2);
  const all = addLedgerSheet(snapshot, { ledgerKey: "branch_monthly", sourceSheetName: "汇总", sheetName: "汇总副本" });
  assert.equal(all.error, undefined);
  assert.deepEqual(all.config.sheets[2].columns, config.branch_monthly.sheets[0].columns);
  assert.deepEqual(all.config.sheets[2].options, { freeze: true });
});

test("追加工作表拒绝跨台账、未知列、重名与无效 Excel 表名并保留候选", () => {
  const p = overrides => ({ ledgerKey: "branch_monthly", sourceSheetName: "分馆明细", sheetName: "新表", ...overrides });
  assert.match(addLedgerSheet(snapshot, p({ ledgerKey: "other" })).error, /不能唯一确定.*数据/);
  assert.match(addLedgerSheet(snapshot, p({ ledgerKey: "missing" })).error, /branch_monthly、other/);
  assert.match(addLedgerSheet(snapshot, p({ sourceSheetName: "不存在" })).error, /汇总.*分馆明细/);
  assert.match(addLedgerSheet(snapshot, p({ columns: ["month", "invented"] })).error, /invented.*月份（month）/);
  assert.match(addLedgerSheet(snapshot, p({ sheetName: "分馆明细" })).error, /同名/);
  assert.match(addLedgerSheet(snapshot, p({ sheetName: "a/b" })).error, /不能含/);
  assert.match(addLedgerSheet(snapshot, p({ sheetName: "'名" })).error, /单引号/);
  assert.match(addLedgerSheet(snapshot, p({ sheetName: "长".repeat(32) })).error, /31/);
});

test("新建台账需要冻结的完整草稿与相同磁盘版本，两处占用都不能覆盖", () => {
  const revision = "a".repeat(64);
  const current = { ...snapshot, revision };
  const saved = { revision, ledgers: [{ key: "saved-only" }] };
  assert.deepEqual(newLedgerBase(current, "new-book", saved), { baseText: current.text, baseRevision: revision });
  assert.match(newLedgerBase(current, "other", saved).error, /已存在.*不能覆盖/);
  assert.match(newLedgerBase(current, "saved-only", saved).error, /已存在.*不能覆盖/);
  assert.match(newLedgerBase(current, "new-book", { ...saved, revision: "b".repeat(64) }).error, /版本已变化/);
  assert.match(newLedgerBase({ ...current, status: "loading" }, "new-book", saved).error, /尚未读取完整/);
  assert.match(newLedgerBase(current, "new-book", undefined).error, /无法核对/);
});

test("旧宽提案无法吞掉非首本的兄弟工作表，真正新建仍送审一次", async () => {
  const tools = new Map();
  const proposals = [];
  const revision = "a".repeat(64);
  const current = { ...snapshot, revision };
  const registerTool = tool => tools.set(tool.name, tool);
  const ctx = {
    profileRef: { value: "mock" }, draftRef: { ledger: current },
    get: async path => path.endsWith("/ledgers")
      ? { revision, ledgers: [{ key: "branch_monthly" }, { key: "other" }] }
      : { parts: { metrics: { metrics: [{ id: "other_metric" }] } } },
    emitOp: op => { proposals.push(op); return true; },
  };
  registerLedgerTools({ registerTool }, ctx);
  const broad = tools.get("propose_ledger");
  const shape = { metric: "other_metric", sheets: [{ sheetName: "一张表", rows: "items", columns: [{ key: "id" }] }] };
  const refused = await broad.execute("old-broad", { ...shape, ledgerKey: "other" });
  assert.ok(refused.details.rejected);
  assert.match(refused.content[0].text, /select_ledger_columns/);
  assert.deepEqual(proposals, []);
  await broad.execute("new-book", { ...shape, ledgerKey: "new-book" });
  assert.equal(proposals.length, 1);
  assert.equal(proposals[0].isNew, true);
  assert.equal(proposals[0].baseText, current.text);
  assert.equal(proposals[0].baseRevision, revision);
  assert.equal(proposals[0].config.sheets[0].sheet_name, "一张表");
});
