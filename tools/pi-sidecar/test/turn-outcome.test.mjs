import assert from "node:assert/strict";
import test from "node:test";
import { replyTracker, verifiedReply } from "../turn-outcome.mjs";

const claim = "已提交待审提案：把选中表格的标题改为「经营表现汇总」。请在待审清单点击接受。";

test("流式分片不泄露虚假成功，保留建议，正常文字继续流出", () => {
  const state = replyTracker();
  state.begin();
  assert.equal(state.delta("先看趋势。"), "先看趋势。");
  const streamed = Array.from(claim, c => state.delta(c)).join("");
  assert.doesNotMatch(streamed, /已提交|点击接受/);
  assert.match(state.end(claim), /未提交提案。可供参考的标题为「经营表现汇总」/);
  assert.equal(state.final(claim), state.end(claim));
  assert.match(verifiedReply(claim, { historical: true }), /历史操作/);
  const alternate = "我刚提交了一个待审标题提案：「业务分布分析」。它尚未生效；需要你在待审清单中接受，保存仍由你自己操作。";
  const safe = verifiedReply(alternate, {});
  assert.match(safe, /未提交提案。可供参考的标题为「业务分布分析」/);
  assert.doesNotMatch(safe, /刚提交|清单中接受/);
});

test("仅当前轮已送达且同一次成功的修改工具可支持送审，仍不能声称保存", () => {
  const state = replyTracker();
  state.begin();
  state.finish("read", false);
  assert.match(state.end(claim), /只完成了查询/);
  state.sent({ kind: "updateBlock", stepId: "write" });
  state.finish("write", true);
  assert.match(state.end(claim), /工具执行失败/);
  state.sent({ kind: "updateBlock", stepId: "retry" });
  state.finish("retry", false);
  assert.equal(state.end(claim), claim);
  assert.match(state.end("已修改并保存，现已正式生效。"), /只发出了待审建议/);
  assert.match(state.end("提案目前只写入草稿，需要你在待审清单中接受。"), /只发出了待审建议/);
  state.begin();
  assert.match(state.final(claim), /没有调用修改工具/);
  state.sent({ kind: "operation", stepId: "confirm" });
  state.finish("confirm", false);
  assert.match(state.final("已保存到档案。"), /尚未执行正式操作/);
});

test("历史、说明、否定、引文、代码与提问不被改为执行结论", () => {
  for (const example of [
    "上一轮已提交待审提案。你刚才已撤销该改动，本轮没有提交新提案。",
    "建议改为「经营表现汇总」。本轮未提交提案，也没有保存。",
    "“已提交待审提案”是举例。怎么判断是否已提交？",
    "已保存的档案可以再次打开。如果显示已提交，请核对卡片。",
    "我可以帮你保存，但这不是已保存的标志。",
    "本月有 12 家门店提交了一份报表。",
    "> 已提交待审提案。\n\n```text\n已保存。\n```",
  ]) assert.equal(verifiedReply(example, {}), example);
});

test("精确成品只是打开入口，不将列表、失败或刚送达说成已阅读", () => {
  const state = replyTracker();
  const unsupported = "我已经打开了这份成品。报告内容是已经验收。";
  state.begin();
  state.finish("missing", true, "open_report_artifact");
  assert.doesNotMatch(Array.from(unsupported, c => state.delta(c)).join(""), /已经打开|内容是已经验收/);
  assert.equal(state.end(unsupported), "没有打开成品或读取正文，请从历史报告核对准确版本。");
  state.begin();
  state.sent({kind:"archiveSelection",stepId:"found"});
  state.finish("found", false, "open_report_artifact");
  assert.equal(state.end(unsupported), "已准备成品打开入口，请在页面查看。没有读取正文。");
  for (const ordinary of ["你已打开这份成品，可以查看。","已准备打开入口，没有读取正文。","I have prepared the report preview."])
    assert.equal(state.end(ordinary),ordinary);
  state.begin();
  state.sent({kind:"formalProfile",stepId:"approval"});
  state.finish("approval", false, "request_operation");
  assert.match(state.end("档案已经修改。"), /只发出了人工核对请求，尚未执行正式操作/);
});
