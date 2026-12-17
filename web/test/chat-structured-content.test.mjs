import assert from "node:assert/strict";
import { test } from "node:test";
import { chatCsv, remarkStructuredContent } from "../src/chat/chatStructuredContent.ts";

function bare(value, enabled = true) {
  const old = {type: "paragraph", children: [{type: "text", value}]};
  const root = {type: "root", children: [old]};
  remarkStructuredContent({enabled})(root, {value});
  return root.children[0];
}

function fence(value, lang) {
  const code = {type: "code", lang, value};
  remarkStructuredContent()({type: "root", children: [{type: "blockquote", children: [code]}]}, {value: ""});
  return code;
}

test("独立的 JSON 集合高亮，保留大整数、重复键以及原始文本", () => {
  const value = '{"样本":9007199254740993,"样本":3,"期间":["一月","二月"]}';
  assert.deepEqual(bare(value), {type: "code", lang: "json", value});
  assert.equal(bare('[{"地域":"北区"}]').lang, "json");
  assert.equal(bare('["尚未完…"]').lang, "json");
  assert.equal(bare('{"尚未完":').type, "paragraph");
});

test("只识别明确的 YAML 结构，保留普通说明和项目列表", () => {
  const value = "报告:\n  样本: 12\n  档案: 虚构\n  范围:\n    - 北区";
  assert.deepEqual(bare(value), {type: "code", lang: "yaml", value});
  assert.equal(bare("说明: 今天正常\n备注: 明天检查").type, "paragraph");
  assert.equal(bare("- 五月\n- 六月").type, "paragraph");
  assert.equal(fence("报告类型: 经营\n统计期间: 六月").lang, "yaml");
});

test("无标签 CSV 和已有 CSV 共用有界表格，复用引用规则", () => {
  const value = '门店,订单,备注\n北区,42,"甲,乙"\n南区,63,正常';
  assert.deepEqual(bare(value), {type: "code", lang: "csv", value});
  assert.deepEqual(chatCsv(value), [["门店","订单","备注"],["北区","42","甲,乙"],["南区","63","正常"]]);
  assert.equal(fence("姓名,班组\n小北,甲班").lang, "csv");
  assert.equal(bare("甲,乙,丙\n丁,戊").type, "paragraph");
  assert.equal(bare("主题,主题\n北区,10").type, "paragraph");
  assert.equal(bare("你好,今天见\n记得,带材料").type, "paragraph");
  assert.equal(chatCsv("区域,数值\n" + "北区,1\n".repeat(251)), undefined);
});

test("不抢显式语言、未知代码或混排 Markdown，不提前改造流式半成品", () => {
  assert.equal(fence('{"期次":6}', "text").lang, "text");
  assert.equal(fence("console.log(42)").lang, undefined);
  assert.equal(fence('{"期次":6}').lang, "json");
  assert.equal(bare("# 正常需求\n\n正文与表格:\n\n| 甲 | 乙 |\n| --- | --- |\n| 1 | 2 |").type, "paragraph");
  assert.equal(bare('{"正在流式发送":true}', false).type, "paragraph");
  assert.equal(bare('{"超限":"' + "长".repeat(60_000) + '"}').type, "paragraph");
});

test("在同一回复中最多探测十六个未标代码块", () => {
  const blocks = Array.from({length: 17}, () => ({type: "code", value: '{"期次":6}'}));
  remarkStructuredContent()({type: "root", children: blocks}, {value: ""});
  assert.equal(blocks.filter(block => block.lang === "json").length, 16);
  assert.equal(blocks[16].lang, undefined);
});
