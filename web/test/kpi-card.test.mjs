import assert from "node:assert/strict";
import test from "node:test";
import { kpiCard } from "../src/kpiCard.ts";

const rows = [["2026-06-05",5], ["2026-06-01",1], ["2026-06-04",4], ["2026-06-02",2]]
  .map(([day, n]) => ({day, n, team:"A"}));
const cfg = {period:"day", value:"n", trend:true, points:4};

test("周期卡乱序对齐、按分组填空档，不用上一期填缺失末点", () => {
  const withOther = [...rows, {day:"2026-06-05", n:999,team:"B"}];
  assert.match(kpiCard(withOther, cfg).problem, /同一周期有多行/);
  const scoped = {...cfg,group_field:"team", group_value:"A"};
  const card = kpiCard(withOther, scoped);
  assert.deepEqual(card.points.map(p => p[1]), [2,null,4,5]);
  assert.equal(card.now,5);
  const missing = kpiCard([...rows.slice(1), {...rows[0],n:null}], scoped);
  assert.equal(missing.now,null);
  assert.equal(missing.points.at(-1)[1],null);
  assert.deepEqual(kpiCard(rows,{...cfg,trend:false}).points,[]);
});
test("对照评价不改变升降，零不当成缺失，基期 0 不算增长率", () => {
  const data = [{t:"1月",n:10}, {t:"2月",n:8}, {t:"3月",n:0}, {t:"4月",n:null}];
  const fields = {period:"t",value:"n",current:"2月",baseline:"1月",direction:"lower"};
  const card = kpiCard(data,fields);
  assert.deepEqual([card.now, card.delta, card.rate, card.verdict], [8,-2,-20,"改善"]);
  assert.equal(kpiCard(data,{...fields,direction:"higher"}).verdict,"变差");
  assert.equal(kpiCard(data,{...fields,baseline:"3月"}).rate,null);
  assert.equal(kpiCard(data,{...fields,current:"3月",baseline:"4月"}).now,0);
});
