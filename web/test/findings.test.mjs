import assert from "node:assert/strict";
import test from "node:test";
import { editableFindings, findingItems, findingSignature, findingText, requiredMetrics, retainedFindingSources } from "../src/findings.ts";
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

test("legacy finding reads server-resolved data without saving or rewriting old source", () => {
  const finding = {items:[{metric:"rank",text:"占比 {items.0.share_pct:pct}"}]};
  const row = {metric:"rank",source:finding.items[0].text,text:"占比 42.00%",issues:[]};
  const section = {findings:finding, findingsData:{_findingPreview:[row]}, blocks:[]};
  editableFindings({chapters:[{sections:[section]}]});
  const block = section.blocks[0];
  assert.equal(findingText(block, findingItems(block)[0], 0), row);
  const changed = {...findingItems(block)[0],text:"数量 {items.0.count}"};
  assert.equal(findingText(block, changed, 0).text, "数量 〔保存后核对字段〕");
  assert.equal(findingText(block, {...findingItems(block)[0], metric:"other"}, 0).text, "占比 〔保存后核对字段〕");
  assert.deepEqual(savedBlockShape(block), {type:"findings", metric:"rank", items:[{text:row.source}]});
});

test("cross-metric references join saved dependencies and unsaved copy hides missing units", () => {
  const item = {text:"累计 {total}，末月 {last-2026::items.0.count:fixed2}条"};
  const block = {type:"findings", metric:"volume", config:{items:[item]}, data:null};
  assert.deepEqual(requiredMetrics(block), ["volume","last-2026"]);
  assert.equal(findingText(block, item, 0).text, "累计 〔保存后核对字段〕，末月 〔保存后核对字段〕");
});

test("body and table notes add explicit metric dependencies but ledger-only notes do not", () => {
  const original = {type:"table", metric:"table", config:{note:"显示 {facts::items.0.count}%"}, data:null};
  assert.deepEqual(requiredMetrics(original), ["table", "facts"]);
  assert.deepEqual(requiredMetrics({...original, config:{...original.config, ledger_only:true}}), ["table"]);
});

test("changing the default metric lists only finding items retaining that prior source", () => {
  const before = {type:"findings", metric:"old", config:{items:[
    {text:"{total}条"},
    {metric:"old",text:"保留这个来源 {total}条"},
    {text:"继续对照 {old::total}条与 {new::total}条"},
    {metric:"other",text:"这个来源没有变 {total}条"},
  ]}};
  const after = {...before, metric:"new"};
  assert.deepEqual(retainedFindingSources(before,after), [{metric:"old",items:[2,3]}]);
  assert.deepEqual(retainedFindingSources(before,before), []);
  assert.deepEqual(requiredMetrics(after), ["new","old","other"]);
});

test("changing one finding indicates old explicit references without adjusting other items", () => {
  const before = {type:"findings",metric:"parent",config:{items:[
    {metric:"old",text:"明确对照 {{old::items.0.count}}条；本条 {total}"},
    {metric:"old",text:"无意改变第二条"},
  ]}};
  const [a,b] = before.config.items;
  const after = {...before,config:{items:[{...a,metric:"new"},b]}};
  assert.deepEqual(retainedFindingSources(before,after), [{metric:"old",items:[1]}]);
  assert.deepEqual(retainedFindingSources(before,{...before,config:{items:[b]}}), []);
  assert.deepEqual(retainedFindingSources(before,{...before,config:{items:[{...a,text:"{old::size}"},b]}}), []);
});
