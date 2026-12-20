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

test("声明多列只读明确公开子集，保留业务粒度和真零，不采集可见内部列",async()=>{
  const {composableSets}=await import("../src/projectionInput.ts");
  const region={type:"string",unit:"",nullable:true,group:true};
  const count={type:"integer",unit:"条",nullable:false,group:false};
  const schema={
    rowSets:{quality_detail_rows:{a:region,b:region,count,denom:count,secret:count}},
    composableRowSets:["quality_detail_rows"],
    composableColumns:{quality_detail_rows:["a","b","count","denom"]},
    compositionCoverage:{quality_detail_rows:"complete"},
  };
  const data={quality_detail_rows:[{a:"一",b:"东",count:2,denom:0,secret:999}]};
  const [set]=composableSets(data,schema);
  assert.deepEqual(set.keys,["a","b","count","denom"]);
  assert.equal(set.rows[0].denom,0);
  assert.equal(set.rows[0].secret,undefined);
  assert.equal(set.columns[2].unit,"条");
  assert.equal(set.coverage,"complete");
  assert.deepEqual(composableSets(data,{...schema,composableColumns:{quality_detail_rows:["a","count"]}}),[]);
  assert.deepEqual(composableSets(data,{...schema,composableColumns:{}}),[]);
  assert.equal(composableSets({...data,rowset_coverage:{quality_detail_rows:"complete"}},
    {...schema, compositionCoverage:{}})[0].coverage,"unknown");
  assert.equal(composableSets(data,{...schema,compositionCoverage:{quality_detail_rows:"limited"}})[0].coverage,"limited");
  assert.deepEqual(composableSets(data,{...schema,compositionCoverage:{quality_detail_rows:"unavailable"}}),[]);
});


test("legacy chooser preserves its behaviour, but excludes explicitly display-only columns", () => {
  const data={rows:[{axis:"北",total:0,join_state:"left"}]};
  const shape={rowSets:{rows:{axis:{type:"string"},total:{type:"integer"},join_state:{type:"string"}}}};
  assert.ok(resultSets(data,shape)[0].keys.includes("join_state"));
  const [chosen]=resultSets(data,{...shape,composableRowSets:["rows"],composableColumns:{rows:["axis","total"]}});
  assert.deepEqual(chosen.keys,["axis","total"]);
  assert.deepEqual(chosen.rows,[{axis:"北",total:0}]);
});
