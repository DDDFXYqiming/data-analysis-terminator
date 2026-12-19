import assert from "node:assert/strict";
import { test } from "node:test";
import { annotationLabels, chartAxes, chartMarks, markBinding } from "../src/chartMarks.ts";

const block = { type:"chart", metric:"orders", config:{ chart_type:"bar", rows:"items", label:"key", value:"count", limit:1 },
  data:{ items:[{key:"甲", count:1}, {key:"乙", count:"3"}, {key:"缺失",count:null}] } };

test("only genuine, visible points can be selected and shape changes cannot rebind an annotation", () => {
  const binding = markBinding(block);
  assert.deepEqual(binding, ["orders", "items", "key", "count"]);
  assert.deepEqual(annotationLabels(block,binding), ["甲"]);
  const sorted = {...block,config:{...block.config,chart_options:{value_order:"desc"}}};
  assert.deepEqual(annotationLabels(sorted,binding), ["乙"]);
  assert.deepEqual(annotationLabels({...block,sample:true},binding), []);
  const annotation = {binding,points:[{label:"乙",note:"手工核对 "},{label:"乙",note:"重复标签"}]};
  assert.deepEqual(chartMarks(annotation,binding), [{label:"乙",note:"手工核对"}]);
  assert.deepEqual(chartMarks(annotation,binding,true), [{label:"乙",note:"手工核对 "}]);
  assert.deepEqual(chartMarks(annotation,markBinding({...block,metric:"another"})), []);
  assert.equal(markBinding({...block,config:{...block.config,value:["count","count2"]}}), null);
  assert.deepEqual(chartAxes({value:" Total amount ",unit:"件"}), {category:"",value:"Total amount",unit:"件"});
});
