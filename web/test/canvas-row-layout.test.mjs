import assert from "node:assert/strict";
import {test} from "node:test";
import {canPlaceBeside, minimumRowWidth, packCanvasRow, readableCanvasWidth, resizeCanvasRow} from "../src/canvasRowLayout.ts";

test("available width packs contiguous content with gaps and respects ratios unless a column needs its minimum", () => {
  const minima = [140, 140, 320, 500];
  const ratios = [2, 1, 1, 1];
  const wide = packCanvasRow(minima, ratios, 1200);
  assert.equal(wide.lines, 1);
  assert.deepEqual(wide.widths, [186,140,320,500]);
  assert.deepEqual(packCanvasRow([320,240], [3,2], 1018).widths, [600,400]);
  assert.deepEqual(packCanvasRow([140,140,140,140], [1,1,1,1], 510).widths, [246,246,246,246]);
  const narrow = packCanvasRow(minima, ratios, 700);
  assert.equal(narrow.lines, 2);
  assert.equal(narrow.widths[3], 700);
  assert.deepEqual(ratios, [2,1,1,1]);
  assert.equal(minimumRowWidth([140,140,140,140]),614);
  assert.equal(canPlaceBeside([140,140,140,140],613),false);
  assert.equal(canPlaceBeside([140,140,140,140],614),true);
});

test("splitter stops at its current readable floor and responds immediately on reversal", () => {
  const widths = [140,320,140];
  const ratios = [1,1,1];
  const available = 900;
  const before = packCanvasRow(widths,ratios,available).widths;
  const end = resizeCanvasRow(ratios,0,1000,widths,available);
  assert.ok(end.limited);
  const rendered = packCanvasRow(widths,end.result,available);
  assert.ok(rendered.widths[1]>=320);
  const reverse = resizeCanvasRow(end.result,0,-5,widths,available);
  assert.ok(packCanvasRow(widths,reverse.result,available).widths[1]>rendered.widths[1]);
  assert.ok(Math.abs(packCanvasRow(widths,reverse.result,available).widths[2] - before[2]) < 1e-6);
});

test("chart and long numeric table have different readable floors and hidden columns do not restrict insertion", () => {
  const block=(type,config,data=null)=>({type,metric:"example",config,data});
  assert.equal(readableCanvasWidth(block("fields",{})),140);
  assert.equal(readableCanvasWidth(block("chart",{chart_type:"pie"})),240);
  assert.equal(readableCanvasWidth(block("chart",{chart_type:"line"})),320);
  const a = block("table", {rows:"values",columns:[
    {key:"number",label:"到账人民币金额"},
    {key:"name",label:"网点"},
    {key:"hide",label:"这个不显示",header_hidden:true,width_cm:12},
  ]},{values:[{number:"151,220,000,056.69",name:"示例"}]});
  assert.equal(readableCanvasWidth(a),222);
});
