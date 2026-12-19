import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildLedgerRowFilter, inspectLedgerRowFilter, ledgerFilterSummary, withLedgerRowFilter,
} from "../src/ledgerRowFilter.ts";

test("ledger row conditions preserve literal text and numeric precision", () => {
  assert.deepEqual(buildLedgerRowFilter({ key: " count ", op: "gte", value: " 0 " }),
    { key: "count", op: "gte", value: "0" });
  assert.equal(buildLedgerRowFilter({ key: "count", op: "lt", value: "123456789012345678" }).value, "123456789012345678");
  assert.equal(buildLedgerRowFilter({ key: "place.0.name", op: "contains", value: " 宁 " }).value, " 宁 ");
  for (const value of ["", "   ", "40%", "Infinity", "NaN", "1e309", "0x20", "1,000"]) {
    assert.equal(buildLedgerRowFilter({ key: "count", op: "gte", value }), null);
  }
  assert.equal(buildLedgerRowFilter({ key: "", op: "contains", value: "宁" }), null);
});

test("editable rules match stored shape and summarize current source fields", () => {
  const options = { row_filter: { key: "count", op: "gte", value: 0 }, columns: ["A"] };
  assert.deepEqual(inspectLedgerRowFilter(options), {
    present: true, editable: true, draft: { key: "count", op: "gte", value: "0" },
  });
  assert.equal(ledgerFilterSummary(options, () => "计数"), "计数 大于或等于（≥） 0");
  assert.deepEqual(inspectLedgerRowFilter({ row_filter: { key: "月.0.数", op: "lt", value: "0.5" } }).draft,
    { key: "月.0.数", op: "lt", value: "0.5" });
});

test("replace and remove preserve sorting, migration and page size", () => {
  const old = { table_display: true, table_order: { key: "count", direction: "asc" },
    page_rows: 2, limit_unbounded: true, row_filter: { key: "count", op: "gte", value: 3 } };
  const rule = { key: "key", op: "contains", value: "北" };
  const updated = withLedgerRowFilter(old, rule);
  assert.deepEqual(updated, { ...old, strict_row_source: true, row_filter: rule });
  const removed = withLedgerRowFilter(updated);
  assert.equal("row_filter" in removed, false);
  assert.equal(removed.strict_row_source, true);
  assert.deepEqual(removed.table_order, old.table_order);
  assert.equal(removed.page_rows, 2);
  assert.equal(old.row_filter.value, 3);
});

test("unsupported filter shapes, advanced views and unsafe JSON integers stay untouched", () => {
  for (const options of [
    { row_filter: null }, { row_filter: { key:"count", op:"unknown", value: "1" } },
    { row_filter: { key:"count", op:"lte", value: true } },
    { row_filter: { key:"count", op:"lte", value: 9007199254740992 } },
    { row_filter: { all: [{ key: "count", op: "gt", value: 0 }] } },
    { row_filter: { key:"count", op:"lte", value: 1, extra: "future" } },
    { nested: "groups", row_filter: { key: "count", op: "gte", value: "0" } },
    { table_view: { mode: "groups" } },
  ]) {
    assert.equal(inspectLedgerRowFilter(options).editable, false);
    assert.deepEqual(withLedgerRowFilter(options), options);
    assert.deepEqual(withLedgerRowFilter(options, { key: "count", op: "gte", value: "5" }), options);
  }
});
