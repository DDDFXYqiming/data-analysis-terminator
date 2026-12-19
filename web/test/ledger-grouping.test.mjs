import test from "node:test";
import assert from "node:assert/strict";
import { groupKey, groupingChanged, groupingOptions, validateGrouping, validateGroupingRoutes } from "../src/ledgerGrouping.ts";
import { linkedSheets } from "../src/ledgerSheetBatch.ts";

const sheet = { sheetName:"分区", rows:"items", columns:[{key:"kind",label:"类别"},{key:"n",label:"数量"}], options:{} };
const grouped = {...sheet,options:{group_by:"kind",page_rows:3}};
const draft = s => [{key:"a",metric:"m",sheets:[s]}];

test("grouping is opt-in, selected from existing columns, and recognized as save shape change", () => {
  assert.equal(groupKey(sheet), undefined);
  assert.equal(groupKey(grouped), "kind");
  assert.deepEqual(groupingOptions(sheet), [{value:"kind",label:"类别"},{value:"n",label:"数量"}]);
  assert.doesNotThrow(() => validateGrouping(grouped,"分区"));
  assert.throws(() => validateGrouping({...grouped,columns:[sheet.columns[1]]},"分区"), /已选择/);
  assert.throws(() => validateGrouping({...grouped,options:{...grouped.options,table_display:true}},"分区"), /普通/);
  assert.equal(groupingChanged(draft(sheet),draft(grouped)), true);
  assert.equal(groupingChanged(draft(grouped),draft({...grouped,options:{...grouped.options,page_rows:5}})), false);
});

test("grouping refuses old body routing but allows an explicit manual readback receipt", () => {
  const render = blocks => ({content_templates:{sections:{s:{blocks}}}});
  const routed = linkedSheets(render([{type:"table",ledger_only:true,ledger_sheet:"分区"}]));
  assert.throws(() => validateGroupingRoutes(draft(grouped),routed), /解除旧路由/);
  const checked = linkedSheets(render([{type:"table",verify_with_ledger:"分区"}]));
  assert.doesNotThrow(() => validateGroupingRoutes(draft(grouped),checked));
});
