import test from "node:test";
import assert from "node:assert/strict";
import {calendarGrid,cohortGrid} from "../src/stateGrid.ts";
const days=[{date:"2024-02-01",value:0},{date:"2024-02-29",value:4},{date:"2024-02-29",value:3},{date:"2024-03-01",value:1}];
const cfg={cal_from:"2024-02-01",cal_to:"2024-03-01",cal_cutoff:"2024-03-01"};
const day=(a,d)=>{for(const row of a.body){const i=row.cells.findIndex(c=>c.sub===d);if(i>=0)return [a.headers[i],row.cells[i].state,row.cells[i].label]}};
const source=[
  {cohort:"2024-01",age:2,cohort_size:10,retained:0,observation_status:"complete"},
  {cohort:"2024-02",age:2,cohort_size:5,retained:99,observation_status:"pending"},
  {cohort:"2024-01",age:10,cohort_size:10,retained:null,observation_status:"pending"},
  {cohort:"2024-01",age:1,cohort_size:10,retained:4,observation_status:"complete"},
  {cohort:"2024-02",age:1,cohort_size:5,retained:3,observation_status:"complete"},
];
test("calendar keeps leap day, weekday alignment and observation states separate",()=>{
  const mon=calendarGrid({},days,cfg);
  assert.deepEqual(day(mon,"2024-02-01"),["周四","observed","0"]);
  assert.deepEqual(day(mon,"2024-02-02"),["周五","missing","缺记录"]);
  assert.deepEqual(day(mon,"2024-02-29"),["周四","observed","7"]);
  const sun=calendarGrid({},days,{...cfg,cal_cutoff:"2024-02-20",cal_week:"sun"});
  assert.equal(sun.headers[0],"周日");
  assert.deepEqual(day(sun,"2024-03-01"),["周五","pending","待观察"]);
  assert.equal(sun.high,0);
  assert.deepEqual(day(calendarGrid({},[],cfg),"2024-02-01"),["周四","missing","缺记录"]);
});
test("cohort kept count and source status govern rate coloring and age sort",()=>{
  const model=cohortGrid({},source,{});
  assert.deepEqual(model.headers,["第 1 月","第 2 月","第 10 月"]);
  assert.deepEqual(model.body.map(g=>g.cells.map(c=>c.label)),[["40%","0%","待观察"],["60%","待观察","缺记录"]]);
  assert.equal(model.body[0].cells[0].sub,"4/10");
  const counts=cohortGrid({},source,{cohort_display:"count"});
  assert.deepEqual(counts.body[0].cells.map(c=>c.label),["4","0","待观察"]);
  assert.equal(counts.high,4);
  const conflicting=cohortGrid({},[...source,{...source[3],age:4,cohort_size:12}],{});
  assert.equal(conflicting.body[0].cells[0].state,"missing");
  assert.match(conflicting.note,/原人数冲突/);
});
