import assert from "node:assert/strict";
import test from "node:test";
import { rankingSuggestion,rankingTable } from "../src/businessRules.ts";

test("对话只能生成待审建议，模糊的‘不算’需先区分排行榜和统计范围",()=>{
  assert.deepEqual(rankingSuggestion("以后开业不满 30 天的门店，别放进正式排名。"),{kind:"ranking",threshold:30,scope:"profile"});
  assert.deepEqual(rankingSuggestion("只这次，营业不足 14 天的门店不参加排名"),{kind:"ranking",threshold:14,scope:"once"});
  assert.deepEqual(rankingSuggestion("以后新店不算"),{kind:"needs_scope"});
  assert.deepEqual(rankingSuggestion("营业不足 30 天而且剔除订单"),{kind:"needs_scope"});
  assert.equal(rankingSuggestion("“以后开业不满30天的门店，别放进排名。”"),null);
  assert.equal(rankingSuggestion("以后开业不满30天的门店，别放进排名。",true),null);
});
test("只在普通匹配榜单投影名次，表本身的有效订单数仍是数值",()=>{
  const data={items:[{shop:"海岸",orders:2260}],businessRanking:{rows:[{row:{shop:"海岸",orders:2260},rank:null,status:"new"}],
    total_orders:10000,threshold:30,new:1,missing:0,rule_version:1,period:"2026-06",store_key:"shop",orders_key:"orders"}};
  const result=rankingTable(data,{rows:"items",columns:[{key:"shop"},{key:"orders"}]});
  assert.deepEqual(result.rows,[{shop:"海岸",orders:2260,rule_rank:"新店单列"}]);
  assert.match(result.note,/规则 v1.*有效订单 10,000/);
  assert.equal(data.items[0].rule_rank,undefined);
  assert.equal(rankingTable(data,{rows:"other"}),undefined);
  assert.equal(rankingTable(data,{rows:"items",detail_fields:["order"]}),undefined);
});
