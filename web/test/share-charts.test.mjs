import assert from "node:assert/strict";
import test from "node:test";
import { donutShares, stackShares } from "../src/shareCharts.ts";

test("组内分母在完整类别上独立计算，零组与负数组不同", () => {
  const rows = [["甲","线上",30],["甲","线下",70],["乙","线上",3],["乙","线下",7],
    ["丙","线上",0],["丙","线下",0],["丁","线上",-1],["丁","线下",2]]
    .map(([category, group, n]) => ({ category, group, n }));
  const result = stackShares({truncated:true}, rows, "category", "group", "n", 0);
  assert.equal(result.partial,true);
  assert.equal(stackShares({buckets:[{group:{sum_other_doc_count:4}}]}, rows, "category", "group", "n", 0).partial,true);
  assert.deepEqual(result.items.map(x => [x.label,x.total,x.problem]), [
    ["甲",100,""],["乙",10,""],["丙",0,"无基数"],["丁",2,"有负值、缺值或无效数值，不适用"]]);
  assert.deepEqual(result.items.slice(0,2).map(x=>x.values.get("线上")/x.total), [.3,.3]);
  assert.equal(stackShares({}, rows, "category", "group", "n", 1).items[0].total,100);
});
test("环形先保留分母、再截取；百分比不虚构总数", () => {
  const rows = [{k:"茶",v:60}, {k:"糕",v:25}, {k:"其余",v:15}];
  const result = donutShares({},rows,"k","v",2,false,true,"");
  assert.equal(result.center,100);
  assert.deepEqual(result.items.map(p => [p.name,p.share]), [["茶",60],["糕",25],["其余（未展示）",15]]);
  assert.equal(donutShares({complete:false},rows,"k","v",2,false,true,"").center,null);
  assert.equal(donutShares({total:150},rows,"k","v",2,false,false,"total").center,150);
  assert.equal(donutShares({},rows,"k","v",2,false,true,"total").center,null);
  const rates = donutShares({total:900}, rows.slice(0,2), "k","v",0,true,false,"total");
  assert.equal(rates.center,null);
  assert.deepEqual(rates.items.map(p=>p.share),[60,25,15]);
  assert.equal(donutShares({}, [{k:"甲",v:0}],"k","v",2,false,true,"").items.length,0);
});
