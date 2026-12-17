import test from "node:test";
import assert from "node:assert/strict";
import {histogram,boxplot} from "../src/distributionChart.ts";
const hist={chart_type:"histogram",hist_value:"v"};
const box={chart_type:"boxplot",box_label:"team",box_low:"low",box_q1:"q1",box_median:"median",box_q3:"q3",box_high:"high",box_outliers:"out"};
const raw=[0,9,10,20,30,null].map(v=>({v}));
test("histogram preserves continuous numeric bins and excludes final endpoint",()=>{
  const x=histogram({},raw,hist);
  assert.deepEqual(x.bins.map(b=>b.n),[2,1,1]);
  assert.match(x.note,/范围外 1 · 缺失 1/);
  assert.deepEqual(histogram({},raw.filter(r=>r.v!==10),hist).bins.map(b=>b.n),[2,0,1]);
  assert.match(histogram({},raw,{...hist,hist_width:0}).problem,/箱宽/);
  const y=histogram({},[{v:.3},{v:.4}],{...hist,hist_start:.1,hist_width:.1});
  assert.deepEqual(y.bins.map(x=>x.n),[0,0,1]);
  assert.equal(y.bins[2].label,"[0.3, 0.4)");
});
test("preaggregated histogram uses bucket counts and does not hide malformed/open bins",()=>{
  const cfg={hist_source:"buckets",hist_valid_total:"stats.count",hist_all_total:"total"};
  const r=[{from:20,to:30,doc_count:1},{from:0,to:10,doc_count:2},{from:10,to:20,doc_count:1}];
  const x=histogram({stats:{count:5},total:6},r,cfg);
  assert.deepEqual(x.bins.map(b=>b.n),[2,1,1]);
  assert.match(x.note,/范围外 1 · 缺失 1/);
  const gap=r.slice(0,2);
  assert.match(histogram({},gap,cfg).problem,/未返回/);
  assert.deepEqual(histogram({},gap,{...cfg,hist_fill_empty:true}).bins.map(b=>b.n),[2,0,1]);
  assert.match(histogram({truncated:true},gap,cfg).problem,/缺桶/);
  assert.match(histogram({},[r[0],{from:0,doc_count:8}],cfg).problem,/开口桶/);
  assert.match(histogram({},[r[0],{from:5,to:20,doc_count:2}],cfg).problem,/不等宽|不对齐/);
});
test("boxplot consumes given summaries and preserves constant median and real outliers",()=>{
  const a={team:"甲",low:1,q1:2,median:3,q3:4,high:6,out:[10]};
  const b={team:"乙",low:3,q1:3,median:3,q3:3,high:3};
  const x=boxplot({},[a,b],box);
  assert.deepEqual(x.groups.map(g=>[g.stats,g.out]), [[[1,2,3,4,6],[10]],[[3,3,3,3,3],[]]]);
  const invalid=boxplot({},[{...a,q3:2},b],box);
  assert.match(invalid.errors[0],/甲.*五数顺序/);
  assert.deepEqual(invalid.groups.map(g=>g.name),["乙"]);
  assert.deepEqual(boxplot({},[a],{...box,box_outliers:""}).groups[0].out,[]);
});
