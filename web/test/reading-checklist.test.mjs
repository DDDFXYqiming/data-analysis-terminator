import assert from "node:assert/strict";
import test from "node:test";
import { inReadingFilter, readingChecklist, readingTrialSummary } from "../src/readingChecklist.ts";

test("同名小节与表格以原文顺序区分，不把识别数量当作已确认", () => {
  const heading = text => ({level:2,text,kind:"2 级标题",note:""});
  const blocks = [heading("门店排行"), {kind:"表格",text:"订单",rows:[["订单"]],note:""},
    heading("门店排行"),heading("经营建议"),{kind:"图片",text:"",note:"未读取"}];
  const result = readingChecklist(blocks,[2]);
  assert.deepEqual(result.items.map(i=>i.state),["待确认","待确认","已确认","待确认","需处理"]);
  assert.deepEqual([result.headings,result.agreed,result.pictures,result.unreadPictures,result.tables],[3,1,0,1,1]);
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

test("筛选用原文索引，跳过、缺图和失效的确认不会计入当前确认", () => {
  const blocks = [
    {level:1,kind:"标题",text:"旧确认",note:""},
    {kind:"图片",text:"同名",note:"",image:"data:image/jpeg;base64,dGVzdA=="},
    {kind:"图片",text:"同名",note:"无法读取",image:""},
    {level:1,kind:"标题",text:"现确认",note:""},
  ];
  const result=readingChecklist(blocks,[0,2,3],{0:{status:"confirmed",stale:true},1:{status:"skipped"}});
  assert.deepEqual([result.agreed,result.pictures,result.unreadPictures],[1,1,1]);
  assert.deepEqual(["all","issues","pending","confirmed"].map(f=>result.items.filter(i=>inReadingFilter(i.state,f)).map(i=>i.index)),
    [[0,1,2,3],[0,2],[1],[3]]);
});

test("未试算、有差异、无原件口径与材料过期分别呈现，不借用上次结果", () => {
  const June={month:"2026-06",orders:{denominator:10000,rate:"2.31",matches_source:true},rows:{denominator:10001,rate:"2.32",matches_source:false}};
  const July={month:"2026-07",orders:{denominator:10500,rate:"2.30",matches_source:null}};
  assert.equal(readingTrialSummary({periods:[],stale:false}),"尚未试算");
  assert.equal(readingTrialSummary({periods:[{month:"2026-09"}],stale:false}),"投诉率试算：2026-09 · 未得到可核对结果");
  assert.equal(readingTrialSummary({periods:[June],stale:true}),"材料已变化，历史试算待复核");
  assert.match(readingTrialSummary({periods:[June,July]}), /2026-06 · 按订单 2.31%（与原件相符）.*按明细行 2.32%（与原件不符）.*2026-07 · 按订单 2.30%（原件口径未能比对）/);
  assert.match(readingTrialSummary({periods:[June,{month:"2026-07"}]}),/与原件相符.*2026-07 · 未得到可核对结果/);
  assert.doesNotMatch(readingTrialSummary({periods:[June],decision:"orders"}),/按明细行/);
});
