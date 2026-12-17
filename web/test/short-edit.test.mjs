import assert from "node:assert/strict";
import test from "node:test";
import { makeShortEdit } from "../src/shortEdit.ts";

const block = { type: "table", metric: "metric.real", data: null, config: { title: "主题表", columns: [{ key: "name", label: "名称" }, { key: "count", label: "数量", numeric: true }] } };
const chapters = [{ id: "ch", number: 1, title: "章", summary: null, guide: "", sections: [{ id: "sec", title: "小节", renderer: "table_section", metrics: [], intro: "", findings: null, blocks: [block] }] }];

test("前端只给模型短引用，真实 id 留在绑定里", () => {
  const binding = makeShortEdit("demo", "draft-1", chapters, [{ id: "metric.real", title: "真实指标" }], () => "block-1", { sectionId: "sec", idx: 0 });
  assert.equal(binding.selected, "b1");
  assert.deepEqual(binding.blocks[0].columns.map(item => item.ref), ["c1", "c2"]);
  assert.equal(binding.metrics[0].ref, "m1");
  assert.equal(binding.metrics[0].id, "metric.real");
});

test("选区绑定用块身份复核，不把同序号的替换块当成本轮引用", () => {
  const chapters = [{ id: "ch", sections: [{ id: "sec", blocks: [
    { type: "chart", metric: "kept", config: { title: "同序号新块" } },
  ] }] }];
  const byIdentity = identity => makeShortEdit("demo", "draft", chapters, [], () => "block-new",
    { sectionId: "sec", idx: 0, identity });
  assert.equal(byIdentity("block-new").selected, "b1");
  assert.equal(byIdentity("block-old").selected, null);
});
