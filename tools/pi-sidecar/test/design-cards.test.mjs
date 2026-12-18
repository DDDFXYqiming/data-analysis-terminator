import assert from "node:assert/strict";
import test from "node:test";
import { cardBinding, cardClient, createDesignCards, registerDesignCardTools } from "../design-cards.mjs";
import { turnPolicy } from "../turn-policy.mjs";

const token = "a".repeat(32), turn = "b".repeat(32);
const ctx = {uiCards:{v:1,scope:token},controlId:turn,planMode:"new"};
const plan = {fields:[{name:"month"}],name:"private-draft"};
const sample = {kind:"choice",stepId:"sdk1",value:{title:"借阅量按什么口径？",options:["借阅记录数","去重读者数"]}};
test("交互能力不等于提案权限，只有显式设计开放登记手册，回退仍可文字回答",()=>{
  assert.equal(turnPolicy({context:{...ctx,planMode:undefined}},true).tools.includes("read_design_guide"),false);
  assert.equal(turnPolicy({context:{...ctx,uiCards:undefined}},true).tools.includes("read_design_guide"),false);
  assert.equal(turnPolicy({context:{...ctx,uiCards:{v:2,scope:token}}},true).tools.includes("ask_design_question"),false);
  assert.equal(turnPolicy({context:ctx},true).tools.includes("ask_design_question"),true);
  for (const name of ["request_operation", "update_block", "propose_ledger"]) {
    assert.ok(turnPolicy({profile:"demo"},true).permits(name));
    for (const context of [ctx, {...ctx, planMode:"extend", profilePlan:{...plan, chapters:[]}}, {moduleReference:"terms"}]) {
      assert.ok(!turnPolicy({profile:"demo", context},true).permits(name));
    }
    assert.ok(!turnPolicy({},true).permits(name));
    assert.ok(!turnPolicy({profile:"demo"},false).permits(name));
  }
  const methods = {};
  registerDesignCardTools({registerTool: t=>{methods[t.name]=t}}, {});
  return methods.read_design_guide.execute("x",{id:"../../README.md"}).then(v=>assert.match(v.details.rejected,/只支持登记/));
});
test("明确文字和当前会话/草稿匹配才能消费，错误 ID、篡改文本、失效与重放均无效",()=>{
  let now=10;
  const cards=createDesignCards(()=>now), emitted=[];
  const client=cardClient(ctx,true);
  const scope=cardBinding("a","","extend",plan,client);
  const emit=cards.begin(client,scope,true,card=>{ emitted.push(card); return true });
  assert.equal(emit(sample),true);
  assert.equal(emit(sample),false);
  const card=emitted[0];
  const data={turnId:turn,cardId:card.cardId,optionId:card.options[0].id};
  const text=card.title+"："+card.options[0].label;
  assert.equal(cards.consume(data,"我不同意",scope),false);
  assert.equal(cards.consume(data,text,cardBinding("another","","extend",plan,client)),false);
  assert.equal(cards.consume(data,text,cardBinding("a","","extend",{...plan,title:"手改"},client)),false);
  assert.equal(cards.consume(data,text,scope),true);
  assert.equal(cards.consume(data,text,scope),false);
  cards.begin(client,scope,true,x=>{emitted.push(x);return true})(sample);
  now=emitted[1].expiresAt;
  assert.equal(cards.consume({...data,cardId:emitted[1].cardId,optionId:emitted[1].options[0].id},text,scope),false);
  assert.equal(cards.consume(null,"自由回答",scope),true);
});
