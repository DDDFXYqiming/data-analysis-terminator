import assert from "node:assert/strict";
import test from "node:test";
import { planDeliveryRoute, routeBlocks } from "../src/deliveryRouting.ts";
import { hasLedgerRoute, routedLedgerSheets } from "../src/blockTransfer.ts";

const chart = { type:"chart", metric:"m", config:{title:"月趋势",chart_type:"bar",rows:"rows",label:"month",value:"count"} };
const intro = {type:"text", metric:"", config:{text:"见{figure_no:月趋势}，纯手写月趋势勿改。"}};
const finding = {type:"findings", metric:"", config:{items:[{text:"见{{figure_ref:月趋势}}得到结论"},{text:"继续公开"}]}};
const other = {type:"text", metric:"", config:{text:"另一章 {figure_no:月趋势}，不承担本章含义"}};
const sections = [
  {id:"a",chapter:"one",title:"本期",blocks:[chart]},
  {id:"b",chapter:"one",title:"后文",blocks:[intro,finding]},
  {id:"c",chapter:"two",title:"另章",blocks:[other]},
];
const ident = b => [chart,intro,finding,other].indexOf(b).toString();
const edit = {id:"0",mode:"ledger",title:"月趋势",sheet:"趋势原行"};

test("existing explicit refs are scoped to the chapter and the selected output",()=>{
  const preview = planDeliveryRoute(sections, edit, ident, []);
  assert.equal(preview.impacts.length,2);
  assert.equal(preview.error,undefined);
  assert.equal(preview.impacts[0].after,"见Excel 工作表「趋势原行」，纯手写月趋势勿改。");
  assert.equal(intro.config.text,"见{figure_no:月趋势}，纯手写月趋势勿改。");
  const plan=planDeliveryRoute(sections,edit,ident,[],"rewrite");
  assert.deepEqual(Object.keys(plan.updates),["a","b"]);
  assert.equal(plan.updates.a[0].metric,chart.metric);
  assert.equal(plan.updates.a[0].config.chart_type,"bar");
  assert.equal(plan.updates.b[1].config.items[0].text,"见Excel 工作表「趋势原行」得到结论");
  assert.equal(plan.updates.b[0].config.text,preview.impacts[0].after);
  const hidden=planDeliveryRoute(sections,{...edit,mode:"hidden"},ident,[],"hide");
  assert.equal(hidden.updates.b[0].config.delivery_mode,"hidden");
  assert.deepEqual(hidden.updates.b[1].config.items,[{text:"继续公开"}]);
  assert.match(planDeliveryRoute(sections,{...edit,mode:"hidden"},ident,[],"rewrite").error,/没有目标工作表/);
});
test("reject ambiguous names, coincident workbook names, and keep group members available for explicit choices",()=>{
  assert.match(planDeliveryRoute(sections,edit,ident,["趋势原行"]).error,/重名/);
  const twin={...chart};
  const ambiguous=[{...sections[0],blocks:[chart,twin]},...sections.slice(1)];
  assert.match(planDeliveryRoute(ambiguous,edit,b=>b===twin?"twin":ident(b),[]).error,/不唯一/);
  const group={type:"row",metric:"",config:{blocks:[{...chart.config,metric:"m",type:"chart"},intro.config]}};
  assert.deepEqual(routeBlocks([{...sections[0],blocks:[group]}],()=>"g").map(b=>b.id),["g","g/0","g/1"]);
});


test("confirmation and worksheet collision checks share one route predicate",()=>{
  const both={ delivery_mode:"both", ledger_sheet:"趋势原行" };
  const hidden={delivery_mode:"hidden", ledger_only:true, ledger_sheet:"旧表" };
  assert.equal(hasLedgerRoute(both),true);
  assert.equal(hasLedgerRoute(hidden),false);
  assert.equal(hasLedgerRoute({cross_ledger:{mode:"both"}}),true);
  assert.deepEqual(routedLedgerSheets({type:"chart",config:both}),["趋势原行"]);
  assert.deepEqual(routedLedgerSheets({type:"row",config:{delivery_mode:"hidden",blocks:[{type:"chart",...both}]}}),[]);
});
