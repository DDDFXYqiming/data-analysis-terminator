import test from "node:test";
import assert from "node:assert/strict";
import {bulletChart} from "../src/bulletChart.ts";
const cfg={bullet_label:"store",bullet_actual:"actual",bullet_target:"target",bullet_lo:"lo",bullet_hi:"hi"};
const rows=[{store:"甲",actual:80,target:100,lo:75,hi:110},{store:"乙",actual:120,target:90,lo:70,hi:99}];
test("bullet axis includes excess, per-row targets, and source bands",()=>{
  const h=bulletChart({},rows,cfg);
  assert.equal(h.max,120);
  assert.deepEqual(h.bars.map(b=>[b.name,b.actual,b.target,b.delta,b.need,b.status,b.lo,b.hi]),
    [["甲",80,100,-20,20,"未达",75,110],["乙",120,90,30,0,"达标",70,99]]);
  const low=bulletChart({},rows,{...cfg,bullet_direction:"lower",bullet_sort:"gap"});
  assert.deepEqual(low.bars.map(b=>[b.name,b.delta,b.need,b.status]),[["乙",30,30,"未达"],["甲",-20,0,"达标"]]);
});
test("missing targets do not erase actuals; zero target and negatives stay on the axis",()=>{
  const c=bulletChart({},[{store:"甲",actual:80},{store:"乙",actual:-12,target:0}, {store:"丙",actual:0,target:0,lo:5,hi:4}],cfg);
  assert.equal(c.min,-12);
  assert.equal(c.max,80);
  assert.deepEqual(c.bars.map(b=>[b.actual,b.target,b.need,b.status,b.lo]),[
    [80,null,null,"无目标",null],[-12,0,12,"未达",null],[0,0,0,"达标",null]]);
  assert.match(c.note,/区间缺失或颠倒/);
});
