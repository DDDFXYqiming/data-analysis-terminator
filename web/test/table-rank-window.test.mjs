import { test } from "node:test";
import assert from "node:assert/strict";
import { tableRankWindow } from "../src/tableRankWindow.ts";

const data = {engine:"duckdb",complete:true,approximate:false,groups:5,items:[
  {id:"002",label:"同名",amount:6},{id:"001",label:"同名",amount:6},{id:"X",amount:7},
  {id:"Z",amount:0},{id:"M",amount:null},
]};
const cfg = {rows:"items",table_order:{key:"amount",direction:"desc"},table_rank_window:{
  identity:"id",ties:"competition",start:1,stop:2,
}};
const apply = (params={}, source=data, filter=null) => tableRankWindow(source, {
  ...cfg, table_rank_window: {...cfg.table_rank_window,...params},
}, filter);

test("competition, ordinal and empty-gap semantics agree on actual stable identities", () => {
  const head=apply();
  assert.deepEqual(head.rows.map(r=>r.id),["X","001","002"]);
  assert.match(head.note,/空白 1 个，不按 0/);
  assert.deepEqual(apply({start:3, stop:null}).rows.map(r=>r.id),["Z"]);
  assert.match(apply({start:3, stop:3}).note,/跳号空档/);
  const positional=apply({ties:"position"});
  assert.deepEqual(positional.rows.map(r=>r.id),["X","001"]);
  assert.match(positional.note,/边界有同分/);
  assert.match(apply({start:19,stop:null}).note,/结果不足/);
});

test("the preview uses no fallback rows or unknown/truncated scope", () => {
  for (const meta of [{complete:false},{groups:1},{truncated:true},{engine:null},{rowset_coverage:{items:"limited"}}]) {
    const out=apply({}, {...data,...meta});
    assert.deepEqual(out.rows,[]);
    assert.match(out.note,/未对部分结果排位/);
  }
  assert.match(apply({}, {rows:data.items}).note,/未回退/);
  assert.match(apply({}, {...data,items:Array(5).fill(data.items[0])}).note,/稳定对象键/);
  assert.equal(apply({},data,row=>row.amount>=6).rows.length,3);
  assert.deepEqual(tableRankWindow(data,cfg,null,true).rows,[]);
});
