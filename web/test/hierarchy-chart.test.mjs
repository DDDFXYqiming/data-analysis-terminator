import assert from "node:assert/strict";
import test from "node:test";
import { flattened, hierarchy } from "../src/hierarchyChart.ts";

test("叶子路径隔离、只排除显式小计，保留零和负值说明", () => {
  const cfg = {chart_type:"treemap",hier_parent:"p",hier_child:"c",hier_value:"n",hier_mark_field:"type"};
  const rows = [
    {p:"东",c:"线上",n:30},{p:"东",c:"门店",n:20},{p:"西",c:"线上",n:50},{p:"东",n:50,type:"subtotal"},
    {p:"西",c:"空档",n:0},{p:"西",c:"修正",n:-1},
  ];
  const n=hierarchy({},rows,cfg);
  assert.deepEqual([n.root.value,n.subtotal,n.invalid,n.zero],[100,1,1,1]);
  const online=flattened(n.root).filter(x=>x.name==="线上");
  assert.deepEqual(online.map(x=>[x.id,x.value,x.parentValue]),[['["东","线上"]',30,50],['["西","线上"]',50,50]]);
});
test("聚焦后使用原分母，空层级不是现有同名节点", () => {
  const cfg={chart_type:"sunburst",hier_parent:"p",hier_child:"c",hier_leaf:"b",hier_value:"n"};
  const rows=[{p:"食品",c:"果",b:"甲",n:30},{p:"食品",c:"果",b:"乙",n:10},{p:"食品",c:"茶",b:"甲",n:20},
    {p:"日用",c:"纸",b:"丙",n:40},{p:"食品",c:"果",n:5},{p:"食品",c:"果",b:"未分类（空值）",n:1}];
  const n=hierarchy({truncated:true},rows,cfg);
  assert.equal(n.root.value,106);
  assert.equal(n.blanks,1);
  assert.equal(n.partial,true);
  const missing=flattened(n.root).filter(x=>x.name==="未分类（空值）");
  assert.equal(missing.length,2);
  assert.notEqual(missing[0].id,missing[1].id);
  assert.equal(missing[0].parentValue,46);
});
