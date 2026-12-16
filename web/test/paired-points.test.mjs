import assert from "node:assert/strict";
import test from "node:test";
import { bubbleDiameter, pairedPoints } from "../src/pairedPoints.ts";

test("逐行配对，不合并同 X、区分零值和缺值，保留重合记录数", () => {
  const rows = [{a:1,b:2}, {a:1,b:5}, {a:3,b:0}, {a:null,b:4}, {a:1,b:2}];
  let p = pairedPoints(rows,{scatter_x:"a",scatter_y:"b",limit:3});
  assert.deepEqual(p.shown.map(v => [v.x,v.y,v.overlap]),[[1,2,2],[1,5,1],[3,0,1]]);
  assert.deepEqual([p.accepted,p.rejected,p.partial],[4,1,true]);
  p = pairedPoints(rows,{scatter_x:"b",scatter_y:"a"});
  assert.deepEqual(p.shown.map(v => [v.x,v.y]),[[2,1],[5,1],[0,3],[2,1]]);
});
test("半径按面积平方根缩放，负大小与空大小不丢掉二维配对", () => {
  const rows = [1,4,9,0,-1,null].map((s,a) => ({a,b:a,s}));
  const p = pairedPoints(rows,{scatter_x:"a",scatter_y:"b",scatter_size:"s"});
  assert.equal(p.scale,9);
  assert.deepEqual(p.shown.map(v => v.size),[1,4,9,0,-1,null]);
  assert.deepEqual(p.shown.slice(0,3).map(v => bubbleDiameter(v.size,p.scale) / 2),[6,12,18]);
  assert.equal(pairedPoints(rows,{scatter_x:"a",scatter_y:"b",scatter_size:"s",scatter_size_cap:4}).clipped,1);
});
