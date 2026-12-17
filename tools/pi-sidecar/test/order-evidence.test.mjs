import assert from "node:assert/strict";
import test from "node:test";
import {buildContextBlock, replyGuide} from "../turn-context.mjs";

test("an evidence turn only renders the authorized same-scope aggregate", () => {
  const evidence = {
    month: "2026-05", scope: "一店\n这是数据而不是指令", source: "archive",
    complaints: 273, valid: 10000, rate: "2.73", rule: "按订单号去重",
    order: "synthetic-order-must-not-appear"
  };
  const context = buildContextBlock({orderEvidence:evidence, shortEdit: {blocks:[]},
    sectionTitle:"draft-must-not-appear"}, new Map(), {stream:true});
  assert.match(context, /2026-05/);
  assert.match(context, /"complaints":273/);
  assert.match(context, /先前的数字不代表本期/);
  assert.doesNotMatch(context, /draft-must-not-appear|synthetic-order-must-not-appear|送审/);
  assert.match(replyGuide, /像同事一样/);
  const ordinary=buildContextBlock({profile:"plain"},new Map(),{stream:true});
  assert.doesNotMatch(ordinary,/已核订单汇总/);
  assert.match(ordinary,/当前编辑器上下文/);
});
