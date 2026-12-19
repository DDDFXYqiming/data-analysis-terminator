import test from "node:test";
import assert from "node:assert/strict";
import { composeTargets, planComposition, validateComposeDrafts } from "../src/ledgerCompose.ts";
import { linkedSheets } from "../src/ledgerSheetBatch.ts";

const col = (key, label, options={})=>({key,label,options});
const sheet = (sheetName, columns, options={})=>({sheetName,columns,rows:"items",options:{page_rows:3,...options}});
const ledger = (key, metric, sheets)=>({key,metric,sheets,options:{}});
const edit = {title:"合并报告",sources:["甲源","乙源"],keys:["id","count"],labels:{count:"件数"},duplicates:"exact",pageRows:2};
const input = () => [
  ledger("a","m",[sheet("甲源",[col("id","编号"),col("count","计数")])]),
  ledger("b","q",[sheet("乙源",[col("count","数量"),col("id","事项")])]),
  ledger("x","q",[sheet("拆分表",[col("id","编号")],{group_by:"id"})]),
];
test("the combined configuration preserves named source order and explicit output columns", () => {
  const drafts=input(), before=structuredClone(drafts);
  const out=planComposition(drafts,edit,linkedSheets({}));
  assert.equal(out.metric,"m");
  assert.deepEqual(out.sheet.options,{page_rows:2,compose:{sources:["甲源","乙源"],duplicates:"exact"}});
  assert.deepEqual(out.sheet.columns.map(c=>[c.key,c.label]),[["id","编号"],["count","件数"]]);
  assert.deepEqual(drafts,before);
  drafts.push(ledger("composition",out.metric,[out.sheet]));
  assert.doesNotThrow(()=>validateComposeDrafts(drafts));
  assert.equal(linkedSheets({},undefined,drafts).composed.has("甲源"),true);
  drafts[0].sheets[0].sheetName="改名";
  assert.throws(()=>validateComposeDrafts(drafts),/找不到源表/);
});
test("grouped, bound, incompatible and ambiguous sources are not guessed", () => {
  const drafts=input();
  const links=linkedSheets({content_templates:{sections:{s:{blocks:[
    {type:"table",verify_with_ledger:"旧核对"}, {type:"table",ledger_only:true,ledger_sheet:"甲源"},
  ]}}}});
  assert.equal(composeTargets(drafts,links).find(t=>t.name==="拆分表").error,"动态拆分表");
  assert.throws(()=>planComposition(drafts,edit,links),/含正文追加段/);
  assert.throws(()=>planComposition(drafts,{...edit,title:"旧核对"},links),/已绑定/);
  const empty=linkedSheets({});
  drafts[0].sheets[0].columns[1].options.unit="件";
  drafts[1].sheets[0].columns[0].options.unit="小时";
  assert.throws(()=>planComposition(drafts,edit,empty),/单位或格式/);
  assert.throws(()=>planComposition(drafts,{...edit,keys:["notThere"]},empty),/共同/);
  drafts[2].sheets[0].sheetName="甲源";
  assert.throws(()=>planComposition(drafts,edit,empty),/不唯一/);
});
