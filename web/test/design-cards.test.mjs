import assert from "node:assert/strict";
import test from "node:test";
import { addDesignCard, parseDesignCard, selectAnswer } from "../src/chat/designCards.ts";
const ID = ch => ch.repeat(32);
const cardInput = { v:1, revision:1, turnId:ID("a"), scope:ID("b"), cardId:ID("c"), stepId:"tool17",
  expiresAt:10, title:"选一个口径", fallback:"可以直接写答案", kind:"choice",
  options:[{id:ID("d"),label:"数记录"},{id:ID("e"),label:"数读者"}] };
test("拒绝未知格式、重复、迟到和串方案卡片；选项只构造可编辑文字",()=>{
  assert.equal(parseDesignCard({...cardInput,v:2}),null);
  assert.equal(parseDesignCard({...cardInput,options:[{id:ID("d"),label:"a".repeat(111)},{id:ID("e"),label:"正常"}]}),null);
  const card=parseDesignCard(cardInput);
  const initial=[];
  assert.strictEqual(addDesignCard(initial,card,ID("f"),ID("a")),initial);
  assert.strictEqual(addDesignCard(initial,card,ID("b"),ID("f")),initial);
  const cards=addDesignCard(initial,card,ID("b"),ID("a"));
  assert.strictEqual(addDesignCard(cards,{...card,revision:1},ID("b"),ID("a")),cards);
  assert.equal(selectAnswer(card,card.options[0]).text,"选一个口径：数记录");
});
