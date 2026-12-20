import assert from "node:assert/strict";
import test from "node:test";
import { tableView } from "../src/tableViews.ts";

const raw=()=>({complete:true,rowset_coverage:{rows:"complete"},
  _join_view:JSON.stringify({keys:["period","site","identifier"],measures:["value"]}),units:{value:"项"},
  rows:[{period:"2026-02",site:"北",identifier:"01",value:0},{period:"2026-01",site:"南",identifier:"01",value:2}]});
const form={rows:"rows",table_view:{mode:"join_months",month_key:"period",month_measures:["value"]}};
test("same result retains actual zeros and missing combinations; next month extends stable dynamic columns",()=>{
  const data=raw();
  const before=tableView(data,form,data.rows,data.rows);
  assert.deepEqual(before.rows,[
    {site:"北",identifier:"01","_month_2026-01_value":null,"_month_2026-02_value":0},
    {site:"南",identifier:"01","_month_2026-01_value":2,"_month_2026-02_value":null},
  ]);
  data.rows.unshift({period:"2026-03",site:"南",identifier:"01",value:4});
  const after=tableView(data,form,data.rows,data.rows);
  assert.deepEqual(after.columns.slice(0,-1),before.columns);
  assert.equal(after.columns.at(-1).label,"2026-03 · value（项）");
  assert.equal(after.rows[1]["_month_2026-03_value"],4);
  assert.deepEqual(Object.keys(data.rows[0]),["period","site","identifier","value"]);
});
test("rejects stale or noncanonical month evidence, duplication, undeclared measures, and configured truncation",()=>{
  const project=(data=raw(),c=form)=>tableView(data,c,data.rows,data.rows);
  assert.throws(()=>project({...raw(),rowset_coverage:{}}),/重新取真实数据/);
  assert.throws(()=>project({...raw(),complete:false}),/重新取真实数据/);
  assert.throws(()=>project({...raw(),rows:[{...raw().rows[0],period:"2026-12\n"}]}),/YYYY-MM/);
  assert.throws(()=>project({...raw(),rows:[raw().rows[0],raw().rows[0]]}),/第 1 和 2 行/);
  assert.throws(()=>project(raw(),{...form,table_view:{...form.table_view,month_measures:["secret"]}}),/已发布/);
  assert.throws(()=>project(raw(),{...form,limit:1}),/未裁剪/);
});
