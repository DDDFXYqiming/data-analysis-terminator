import assert from "node:assert/strict";
import test from "node:test";
import { planDeliveryRoute } from "../src/deliveryRouting.ts";
import { planBlockTransfer } from "../src/blockTransfer.ts";

const chart = { type:"chart", metric:"m", config:{title:"月趋势",chart_type:"bar",rows:"rows",label:"month",value:"count"} };
const evidence = { type:"evidence_paragraphs", metric:"other", config:{
  paragraph_text:"见{figure_ref:月趋势}，仅手写：Excel 工作表「趋势原行」。",
}};
const layout = [
  {id:"a",chapter:"one",title:"图表",blocks:[chart]},
  {id:"b",chapter:"one",title:"逐项",blocks:[evidence]},
  {id:"c",chapter:"two",title:"另章",blocks:[]},
];
const identify = b => b.type === "chart" ? "chart" : "evidence";
const edit = {id:"chart",mode:"ledger",title:"月趋势",sheet:"趋势原行"};

test("existing transfer guard also sees the exact figure marker in a paragraph slot", () => {
  assert.match(planBlockTransfer(layout, { source:"a", destination:"c", mode:"move", blocks:["chart"], before:null },
    identify).error,/编号引用只在同一章节/);
});

test("only confirmed references acquire a stable sheet identity that survives a second rename", () => {
  const route = planDeliveryRoute(layout, edit, identify, [], "rewrite");
  assert.equal(route.impacts.length,1);
  const generated = route.updates.a[0].config.delivery_sheet_ref_id;
  assert.match(generated,/^[0-9a-f]{32}$/);
  assert.equal(route.updates.b[0].config.paragraph_text,
    "见{sheet_ref:" + generated + "}，仅手写：Excel 工作表「趋势原行」。");
  const saved = layout.map(s => ({...s, blocks:route.updates[s.id] || s.blocks}));
  const rename = {...edit, sheet:"替代页签"};
  const preview = planDeliveryRoute(saved, rename, identify, []);
  assert.equal(preview.impacts.length,1);
  assert.equal(preview.impacts[0].after,"见Excel 工作表「替代页签」，仅手写：Excel 工作表「趋势原行」。");
  assert.deepEqual(preview.manualSheets,["逐项"]);
  const accepted = planDeliveryRoute(saved, rename, identify, [],"rewrite");
  assert.equal(accepted.updates.a[0].config.delivery_sheet_ref_id,generated);
  assert.equal(accepted.updates.b, undefined);
  const hidden = planDeliveryRoute(saved, {...edit, mode:"hidden"}, identify, [],"hide");
  assert.equal(hidden.updates.b[0].config.delivery_mode,"hidden");
});
