import assert from "node:assert/strict";
import test from "node:test";
import { readingChecklist } from "../src/readingChecklist.ts";

test("同名小节与表格以原文顺序区分，不把识别数量当作已确认", () => {
  const heading = text => ({level:2,text,kind:"2 级标题",note:""});
  const blocks = [heading("门店排行"), {kind:"表格",text:"订单",rows:[["订单"]],note:""},
    heading("门店排行"),heading("经营建议"),{kind:"图片",text:"",note:"未读取"}];
  const result = readingChecklist(blocks,[2]);
  assert.deepEqual(result.items.map(i=>i.state),["待确认","待确认","已确认","待确认","需处理"]);
  assert.deepEqual([result.headings,result.agreed,result.pictures,result.tables],[3,1,1,1]);
  assert.equal(result.items[1].question,"门店按什么排序？");
  assert.equal(result.items[3].question,"下个月保留这段话吗？");
  assert.equal(result.items[4].question,"未读取");
});

test("暂时跳过与待复核均不计为已确认，只有有效决定进预览", () => {
  const blocks = ["比率","排行","经营建议"].map(text=>({level:2,text,kind:"2 级标题",note:""}));
  const result = readingChecklist(blocks,[2],{0:{status:"confirmed",stale:true},1:{status:"skipped"}});
  assert.deepEqual(result.items.map(i=>i.state),["待复核","暂时跳过","已确认"]);
  assert.equal(result.agreed,1);
});
