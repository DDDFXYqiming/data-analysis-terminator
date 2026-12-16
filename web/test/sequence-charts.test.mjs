import assert from "node:assert/strict";
import test from "node:test";
import { funnelSteps, waterfallSteps } from "../src/sequenceCharts.ts";

test("确认顺序与同一批对象后才计算转化；零分母留下空项", () => {
  const rows = [{step:"付款",step_index:3,count:10}, {step:"浏览",step_index:1,count:100}, {step:"加购",step_index:2,count:40}];
  assert.equal(funnelSteps({},rows,{}).verified,false);
  const cfg = {sequence_confirmed:true};
  const m = funnelSteps({},rows,cfg);
  assert.deepEqual(m.steps.map(x=>x.label),["浏览","加购","付款"]);
  assert.deepEqual(m.steps.map(x=>[x.dropped,x.rate,x.cumulative]), [[null,null,100],[60,40,40],[30,25,10]]);
  const z = funnelSteps({},rows.map(row=>({...row,count:row.step_index===1?100:0})), {...cfg,sequence_incomplete:true});
  assert.equal(z.incomplete,true);
  assert.deepEqual([z.steps[2].rate,z.steps[2].cumulative],[null,0]);
  assert.equal(funnelSteps({step_count:3,final_rate:10},rows,{}).verified,true);
});
test("瀑布保留真实变化和期末，截取不改平账；不替未知部分补造", () => {
  const rows = [{group:"甲",delta:30},{group:"乙",delta:-15},{group:"丙",delta:5}];
  const m = waterfallSteps({before_total:100,after_total:120}, rows, {limit:2});
  assert.deepEqual(m.steps.map(x=>[x.label,x.before,x.after]),[
    ["期初",0,100],["甲",100,130],["乙",130,115],["其余",115,120],["期末",0,120]]);
  assert.equal(waterfallSteps({before_total:100,after_total:121},rows,{}).difference,1);
  assert.equal(waterfallSteps({before_total:100,after_total:120,truncated:true},rows,{limit:2}).steps.length,4);
  assert.equal(waterfallSteps({before_total:5,after_total:-3},[{group:"跨零",delta:-8}],{}).steps[1].after,-3);
});
