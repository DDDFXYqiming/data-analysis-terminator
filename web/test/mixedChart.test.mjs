import test from "node:test";
import assert from "node:assert/strict";
import {mixedChart} from "../src/mixedChart.ts";

const combo={chart_type:"combo",mixed_label:"month",mixed_a:"orders",mixed_b:"rate",mixed_a_unit:"单",mixed_b_scale:"ratio"};
const p={chart_type:"pareto",mixed_label:"name",mixed_a:"count",pareto_complete:true};
const rows=[{name:"乙",count:30,rate:.8},{name:"丁",count:5,rate:1},{name:"甲",count:50,rate:.5},{name:"丙",count:15,rate:.95}];
test("mixed chart retains explicit axes and gaps as magnitudes change",()=>{
  const x=mixedChart({},[{month:"一月",orders:1,rate:.2},{month:"二月",orders:2,rate:null}],combo);
  assert.deepEqual(x.series.map(s=>[s.axis,s.kind,s.unit,s.values]),[[0,"bar","单",[1,2]],[1,"line","%",[20,null]]]);
  const y=mixedChart({},[{month:"一月",orders:100,rate:20}],{...combo,mixed_b_scale:"percent"});
  assert.deepEqual(y.series[1].values,[20]);
  assert.match(mixedChart({},[{month:"一月",orders:1,rate:.2}],{...combo,mixed_b_axis:"left"}).problem,/单位不一致/);
});
test("Pareto sorts raw contributions; top N does not reset full denominator",()=>{
  const x=mixedChart({},rows,p);
  assert.deepEqual(x.labels,["甲","乙","丙","丁"]);
  assert.deepEqual(x.series[1].values,[50,80,95,100]);
  assert.equal(x.cross,1);
  assert.equal(mixedChart({},rows,{...p,pareto_threshold:90}).cross,2);
  const y=mixedChart({},rows,{...p,pareto_threshold:90,limit:2});
  assert.deepEqual(y.series[1].values,[50,80]);
  assert.match(y.note,/90% 未在可见范围内达标/);
});
test("Pareto does not normalize unknown, zero or invalid cumulative data",()=>{
  assert.deepEqual(mixedChart({truncated:true},rows,p).series[1].values,[null,null,null,null]);
  assert.match(mixedChart({},[{name:"零",count:0}],p).note,/总量为零/);
  assert.deepEqual(mixedChart({count:100,truncated:true},[rows[0],rows[2]],{...p,pareto_total:"count"}).series[1].values,[50,80]);
  assert.deepEqual(mixedChart({truncated:true},[rows[0],rows[2]],{...p,pareto_rate:"rate",pareto_rate_scale:"ratio"}).series[1].values,[50,80]);
  assert.match(mixedChart({},[{...rows[0],rate:40}, {...rows[2],rate:50}],{...p,pareto_rate:"rate"}).note,/不单调/);
});
