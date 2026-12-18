import assert from "node:assert/strict";
import { test } from "node:test";
import { chapterPrefix, outlineHeadings, saveHeadingTitles, sectionPrefix } from "../src/headingNumbering.ts";

test("移章与章内移节从位置编号，摘要不计数，正文数字保留", () => {
  const part = (id, title) => ({id, title, headingTitle: title});
  const ch = (id, number, title, sections) => ({...part(id, title), number, sections});
  const input = [
    ch("summary", 0, "摘要", [part("intro", "本期摘要")]),
    ch("b", 8, "2026年趋势", [part("b1", "1.1 指标口径")]),
    ch("a", 1, "总量与趋势", [part("trend", "月度趋势"), part("total", "总量概览")]),
  ];
  const output = outlineHeadings(input);
  assert.deepEqual(output.map(x => [x.id, x.number, x.title, x.sections.map(s => s.title)]), [
    ["summary", 0, "摘要", ["本期摘要"]],
    ["b", 1, "一、2026年趋势", ["1.1 1.1 指标口径"]],
    ["a", 2, "二、总量与趋势", ["2.1 月度趋势", "2.2 总量概览"]],
  ]);
  assert.equal(input[1].number, 8);
  assert.equal(chapterPrefix(11), "十一、");
  assert.equal(chapterPrefix(20), "二十、");
  assert.equal(sectionPrefix(0, 2), "");
  assert.deepEqual(outlineHeadings(output), output);
});

test("显式保存仅迁移精确旧标题，保留节点内容及后来同字面作者标题", () => {
  const raw = {chapters: [
    {id: "summary", number: 0, title: "摘要", sections: []},
    {id: "overview", number: 8, title: "一、总量与趋势", sections: [
      {id: "total", title: "1.1 口径", renderer: "table_section", metrics: ["count"]},
      {id: "trend", title: "1.2 月度趋势"},
    ]},
  ]};
  const preview = [{id: "overview", headingTitle: "总量与趋势", legacyTitle: "一、总量与趋势", sections: [
    {id: "total", headingTitle: "总量概览", legacyTitle: "1.1 总量概览"},
    {id: "trend", headingTitle: "月度趋势", legacyTitle: "1.2 月度趋势"},
  ]}];
  saveHeadingTitles(raw, preview);
  assert.equal(raw.heading_titles, "plain-v2");
  assert.equal(raw.chapters[1].number, 1);
  assert.equal(raw.chapters[1].title, "总量与趋势");
  assert.deepEqual(raw.chapters[1].sections, [
    {id: "total", title: "1.1 口径", renderer: "table_section", metrics: ["count"]},
    {id: "trend", title: "月度趋势"},
  ]);
  raw.chapters[1].sections[1].title = "1.2 月度趋势";
  saveHeadingTitles(raw, preview);
  assert.equal(raw.chapters[1].sections[1].title, "1.2 月度趋势");
});


test("旧章未声明 number 时保持不编号，新章从第一章开始", () => {
  const original = [
    {id: "intro", title: "2026.12 导语", sections: [{id: "intro", title: "1.1 指标口径"}]},
    {id: "new", number: 9, title: "新章节", sections: [{id: "new", title: "正文"}]},
  ];
  const output = outlineHeadings(original);
  assert.deepEqual(output.map(ch => [ch.number, ch.title, ch.sections[0].title]), [
    [0, "2026.12 导语", "1.1 指标口径"],
    [1, "一、新章节", "1.1 正文"],
  ]);
  const report = {chapters: original};
  saveHeadingTitles(report, []);
  assert.equal(Object.prototype.hasOwnProperty.call(report.chapters[0], "number"), false);
  assert.equal(report.chapters[1].number, 1);
});

test("只在显式保存时迁移从旧 plain-v1 方案识别的前缀", () => {
  const raw = {heading_titles:"plain-v1", chapters:[{id:"ops", number:2, title:"二、经营", sections:[
    {id:"b", title:"（二）分类"}, {id:"a", title:"（一）总量"},
  ]}]};
  const server = [{id:"ops",legacyTitle:"二、经营",headingTitle:"经营",sections:[
    {id:"a",legacyTitle:"（一）总量",headingTitle:"总量"},
    {id:"b",legacyTitle:"（二）分类",headingTitle:"分类"},
  ]}];
  saveHeadingTitles(raw,server);
  assert.equal(raw.heading_titles,"plain-v2");
  assert.deepEqual(raw.chapters,[{id:"ops",number:1,title:"经营",sections:[
    {id:"b",title:"分类"},{id:"a",title:"总量"},
  ]}]);
  raw.chapters[0].sections[1].title="（一）总量";
  saveHeadingTitles(raw,server);
  assert.equal(raw.chapters[0].sections[1].title,"（一）总量");
});
