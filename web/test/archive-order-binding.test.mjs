import { strict as assert } from "node:assert";
import test from "node:test";
import {
  archiveOrderBinding, ARCHIVE_ORDER_BINDING_INVALID, ARCHIVE_ORDER_BINDING_UNAVAILABLE,
} from "../src/archiveOrderBinding.ts";

const block = (type, metric, text, data, sample=false) => ({ type, metric, config: { text }, data, sample });
const fields = (b, ids) => archiveOrderBinding(b, ids)?.filter(p => "field" in p).map(({index,...p}) => p);
test("只识别经归档同版使用的指标和字段、百分号与真实零", () => {
  assert.deepEqual(fields(block("template","history_complaint_pct","本期 {shown}；会议写的 2.31%",{shown:"2.31%"})),
    [{state:"ready",field:"rate",amount:2.31,text:"2.31%"}]);
  assert.deepEqual(fields(block("text","history_order_conversion","{rate:pct}，{convertedObjects}/{baseObjects}",
    {rate:2.31,convertedObjects:0,baseObjects:"10,000"})), [
      {state:"ready",field:"rate",amount:2.31,text:"2.31%"},
      {state:"ready",field:"complaints",amount:0,text:"0"},
      {state:"ready",field:"valid",amount:10000,text:"10,000"},
    ]);
});
test("失效绑定不暴露原字段也不把人工文字或普通模板自动当成证据", () => {
  assert.equal(archiveOrderBinding(block("text","history_complaint_pct","人工认为 2.31%",{})),null);
  assert.equal(archiveOrderBinding(block("template","ordinary","本期 {shown}",{shown:"2.31%"})),null);
  for (const b of [
    block("text","ordinary","{rate:pct}",{rate:2.31}),
    block("template","history_complaint_pct","本期 {shown}",{}),
    block("template","history_complaint_pct","本期 {shown}",{shown:"0.0231"}),
    block("template","history_complaint_pct","本期 {shown}",{shown:"101%"}),
  ]) assert.equal(fields(b)[0].text,ARCHIVE_ORDER_BINDING_INVALID);
  assert.equal(fields(block("template","history_complaint_pct","{shown}",null),new Set())[0].state,"invalid");
});
test("待取数、示例和异常不是有效值，也不假报绑定路径已丢失", () => {
  for (const b of [
    block("template","history_complaint_pct","{shown}",null),
    block("template","history_complaint_pct","{shown}",{shown:"2.31%"},true),
    block("template","history_complaint_pct","{shown}",{_error:"temporary"}),
  ]) assert.deepEqual(fields(b),[{state:"waiting",field:"rate",text:ARCHIVE_ORDER_BINDING_UNAVAILABLE}]);
});

test("门店引用只锚定经选择的完整数字跨度，正文任意改动使旧引用失效", async()=>{
  const {boundTextSignature,orderNumberSpans,storedOrderNumber}=await import("../src/archiveOrderBinding.ts");
  const text="人工全区 2.35%；滨江店 3.10%，其他统计 10,000";
  const spans=orderNumberSpans(text);
  assert.deepEqual(spans.map(s=>s.text),["2.35%","3.10%","10,000"]);
  const attachment={...spans[1],month:"2026-06",store:"a".repeat(32),field:"rate",datasetVersion:1,
    valid:2000,complaints:62,textSignature:boundTextSignature(text)};
  const prose={...block("text","",text,null),config:{text,archive_order_number:attachment}};
  assert.deepEqual(storedOrderNumber(prose),{binding:attachment,attached:true});
  assert.deepEqual(storedOrderNumber({...prose,config:{...prose.config,text:text.replace("滨江","错店")}}),
    {binding:null,attached:true});
  assert.deepEqual(storedOrderNumber({...prose,config:{...prose.config,archive_order_number:{...attachment,store:""}}}),
    {binding:null,attached:true});
});
