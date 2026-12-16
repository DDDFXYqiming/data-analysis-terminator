import test from "node:test";
import assert from "node:assert/strict";
import {resultSets,sourceReason} from "../src/projectionInput.ts";

test("真实上游只能把可见行集的同一列选作数值",()=>{
  const sets=resultSets({total:5,items:[{category:"甲",n:3,mixed:1},{category:"乙",n:2,mixed:"2"},{category:"新",n:null}]});
  assert.equal(sets.length,1);
  assert.equal(sets[0].key,"items");
  assert.deepEqual(sets[0].numeric,["n"]);
  assert.deepEqual(sets[0].rows[1],{category:"乙",n:2,mixed:"2"});
});
test("标量、模型和循环来源给可读原因",()=>{
  const defs={
    scalar:{module:"aggregate",measures:[{key:"n"}]},
    category:{module:"aggregate",dimensions:[{key:"cat"}]},
    cycle:{module:"result_projection",inputs:{source:"new"}},
    new:{module:"result_projection",inputs:{source:"cycle"}},
    model:{module:"summary"},
  };
  const modules=new Map([
    ["aggregate",{execution:"portable",output_shape:"dynamic",output_fields:["items"]}],
    ["result_projection",{execution:"derived",output_shape:"declared",output_fields:["rows"]}],
    ["summary",{requires_llm:true,output_shape:"dynamic",output_fields:[]}],
  ]);
  assert.match(sourceReason("scalar","new",defs,modules,true),/标量/);
  assert.match(sourceReason("cycle","new",defs,modules,true),/自己的下游/);
  assert.match(sourceReason("model","new",defs,modules,true),/模型/);
  assert.equal(sourceReason("category","new",defs,modules,true),"");
});

test("空行集只采用已声明的字段和类型",()=>{
  const shape={rowSets:{items:{key:{type:"scalar"},count:{type:"integer"}}}};
  assert.deepEqual(resultSets({items:[]}),[]);
  assert.deepEqual(resultSets({items:[]},shape),[{key:"items",count:0,keys:["key","count"],numeric:["count"],rows:[]}]);
  assert.deepEqual(resultSets({items:[{key:"甲",count:null}]},shape)[0].numeric,["count"]);
});
