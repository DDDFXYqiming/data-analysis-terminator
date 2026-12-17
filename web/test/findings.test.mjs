import assert from "node:assert/strict";
import test from "node:test";
import { editableFindings, findingSignature, requiredMetrics } from "../src/findings.ts";
import { savedBlockShape } from "../src/blockPersistence.ts";
import { reduceSelection } from "../src/selection.ts";

test("a legacy finding follows the existing blocks and persists without preview data", () => {
  const original = {title: "速览", paragraph: true, items: [{metric:"a", text:null}]};
  const section = {findings:original, blocks:[{type:"summary", metric:"a", data:{text:"动态值"}, sample:true}]};
  editableFindings({chapters:[{sections:[section]}]});
  assert.equal(section.blocks.length, 2);
  assert.equal(section.blocks[1].sample, true);
  assert.deepEqual(savedBlockShape(section.blocks[1]), {type:"findings", metric:"a", title:"速览", paragraph:true, items:[{}]});
  assert.equal(original.items[0].metric, "a");
  assert.equal(findingSignature(original), findingSignature({items:[{metric:"a"}], paragraph:true,title:"速览"}));
  assert.notEqual(findingSignature(original), findingSignature({...original, title:"外部编辑"}));
});

test("item-level overrides remain dependencies after moving into a row", () => {
  const section = {findings:{items:[{metric:"a"},{metric:"b", text:"{total}"}]}, blocks:[]};
  editableFindings({chapters:[{sections:[section]}]});
  assert.deepEqual(requiredMetrics({type:"row",data:{children:section.blocks}}), ["a","b"]);
});

test("opening an overview only clears the target section selection", () => {
  const state = {section:"b", selections:new Map([["a",0],["b",2]]), panel:"chat"};
  const revised = reduceSelection(state, {type:"overview",id:"a"});
  assert.equal(revised.panel,"inspector");
  assert.deepEqual([...revised.selections], [["b",2]]);
  assert.equal(state.selections.size,2);
});
