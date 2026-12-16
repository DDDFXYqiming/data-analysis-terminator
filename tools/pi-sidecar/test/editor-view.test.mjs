import test from "node:test";
import assert from "node:assert/strict";
import { draftViewLines, LOCAL_BLOCK_LIMIT } from "../context-view.mjs";
import { queryStructure } from "../structure-query.mjs";

const block = (no, type, metric, title) => ({ no, type, metric, title, config: { title, secret: `raw-${no}` } });
const chapters = Array.from({ length: 60 }, (_, chapterIndex) => ({
  id: `ch-${chapterIndex + 1}`,
  title: `章节 ${chapterIndex + 1}`,
  sections: [{
    id: `sec-${chapterIndex + 1}`,
    title: chapterIndex === 0 ? "重复标题" : `小节 ${chapterIndex + 1}`,
    blocks: [
      block(1, "chart", "monthly", "趋势"),
      block(2, "table", "monthly", "明细"),
      block(3, "chart", "total", "总量"),
    ],
  }],
}));
chapters[1].sections[0].title = "重复标题";

test("默认视图只带精准总量、有界章目录和当前小节局部索引", () => {
  const context = { draftDirty: true, sectionId: "sec-1", draftChapters: chapters };
  const text = draftViewLines(context).join("\n");
  assert.match(text, /合计 60 章、60 节、180 块/);
  assert.match(text, /章目录只展示前 24 章，另有 36 章未展开/);
  assert.match(text, /当前小节局部索引/);
  assert.match(text, /第1块 · chart · monthly · 趋势/);
  assert.ok(!text.includes("raw-1"));
  assert.ok(!text.includes("章节 30"));
  assert.ok(!text.includes("小节 3"));
});

test("长小节只展示局部，不把未展示项说成已读", () => {
  const long = [{ id: "ch", title: "章", sections: [{
    id: "sec", title: "长节",
    blocks: Array.from({ length: LOCAL_BLOCK_LIMIT + 5 }, (_, index) => block(index + 1, "table", "m", `块${index + 1}`)),
  }] }];
  const text = draftViewLines({ sectionId: "sec", draftChapters: long }).join("\n");
  assert.match(text, /第18块/);
  assert.ok(!text.includes("第19块"));
  assert.match(text, /还有 5 块未展开/);
  assert.match(text, /不等于已读全篇/);
});

test("按需查询支持同名候选、真实块序号、指标和类型组合与分页", () => {
  const sameName = queryStructure(chapters, { sectionTitle: "重复标题" });
  assert.equal(sameName.matched, 2);
  assert.deepEqual(sameName.items.map(item => item.chapter.id), ["ch-1", "ch-2"]);
  const exact = queryStructure(chapters, { sectionId: "sec-1" });
  assert.equal(exact.items[0].chapter.id, "ch-1");
  assert.deepEqual(exact.items[0].blocks.map(item => item.no), [1, 2, 3]);
  const cross = queryStructure(chapters, { blockType: "chart", metric: "monthly", limit: 10 });
  assert.equal(cross.matched, 60);
  assert.deepEqual(cross.items[0].blocks.map(item => item.no), [1]);
  const tail = queryStructure(chapters, { blockType: "chart", metric: "monthly", offset: 55, limit: 10 });
  assert.equal(tail.items.length, 5);
  assert.equal(tail.hasMore, false);
});

test("合计查询不因目录裁剪而失真，筛选与仅合计冲突时明确拒绝", () => {
  const counts = queryStructure(chapters, { countsOnly: true });
  assert.deepEqual(counts.totals, { chapters: 60, sections: 60, blocks: 180 });
  assert.match(queryStructure(chapters, { countsOnly: true, metric: "monthly" }).error, /不能和定位条件同用/);
});

test("只保留数量的草稿仍报真实块数，不编造索引，缺少字段明确为未知", () => {
  const compact = [
    { id: "a", title: "章", sections: [{ id: "known", title: "已知", blocks: 7 }, { id: "unknown", title: "未知" }] },
  ];
  const local = draftViewLines({ sectionId: "known", draftChapters: compact }).join("\n");
  assert.match(local, /合计 1 章、2 节、块数未知/);
  assert.match(local, /共 7 块；草稿只保留数量/);
  assert.doesNotMatch(local, /共 0 块/);
  const result = queryStructure(compact, { sectionTitle: "已知" });
  assert.equal(result.items[0].section.blockCount, 7);
  assert.deepEqual(result.items[0].blocks, []);
  const unknown = queryStructure(compact, { sectionId: "unknown" });
  assert.equal(unknown.items[0].section.blockCount, null);
});
