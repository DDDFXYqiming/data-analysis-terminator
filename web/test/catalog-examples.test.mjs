import assert from "node:assert/strict";
import test from "node:test";
import {exampleFor,exampleNames,exampleInput,calculate,rollingMeans} from "../src/catalogExamples.ts";

test("every example computes with defaults and zero input",()=>{
  for(const name of exampleNames) {
    const [kind,question]=exampleFor(name);
    assert.ok(question.endsWith("？"),name);
    const values=exampleInput(kind);
    for(const v of [values,values.map(()=>0)]) {
      const demo=calculate(kind,v);
      assert.ok(demo.result && demo.explanation,name);
      assert.ok(demo.values.every(Number.isFinite),name);
      assert.doesNotMatch(demo.result,/NaN|Infinity/);
    }
  }
  assert.equal(exampleFor("unknown"),undefined);
});
test("groups, rolling periods and key retention react to inputs",()=>{
  const values=[75,25,48,32,54,45];
  assert.deepEqual(calculate("share",values).rows[1],["松林馆","75%","25%","100"]);
  assert.equal(calculate("share",values,1).rows[1].at(-1),"177");
  assert.deepEqual(rollingMeans([32,54,64],3),[null,null,50]);
  assert.equal(calculate("latest",[],0).result,"归档");
  assert.equal(calculate("latest",[],1).result,"登记");
});

test("catalog examples keep input, displayed rows and totals consistent",()=>{
  assert.equal(calculate("unique",[]).result,"3 个不同值");
  assert.equal(calculate("unique",[],0,["R12","R36","R12","R12"]).result,"2 个不同值");
  const values=exampleInput("share");
  assert.deepEqual(calculate("share",values).rows[1],["松林馆","59.02%","40.98%","61"]);
  assert.deepEqual(calculate("matrix",values).rows[1],["松林馆","36","25","61"]);
  assert.equal(calculate("sample",exampleInput("sample")).rows.length,3);
});
