import assert from "node:assert/strict";
import { test } from "node:test";
import { annotationLabels, chartAxes, chartMarks, facetBinding, markBinding, placedFacetPoints } from "../src/chartMarks.ts";
import { longSeries } from "../src/longSeries.ts";

const block = { type:"chart", metric:"orders", config:{ chart_type:"bar", rows:"items", label:"key", value:"count", limit:1 },
  data:{ items:[{key:"甲", count:1}, {key:"乙", count:"3"}, {key:"缺失",count:null}] } };

test("only genuine, visible points can be selected and shape changes cannot rebind an annotation", () => {
  const binding = markBinding(block);
  assert.deepEqual(binding, ["orders", "items", "key", "count"]);
  assert.deepEqual(annotationLabels(block,binding), ["甲"]);
  const sorted = {...block,config:{...block.config,chart_options:{value_order:"desc"}}};
  assert.deepEqual(annotationLabels(sorted,binding), ["乙"]);
  assert.deepEqual(annotationLabels({...block,sample:true},binding), []);
  const annotation = {binding,points:[{label:"乙",note:"手工核对 "},{label:"乙",note:"重复标签"}]};
  assert.deepEqual(chartMarks(annotation,binding), [{label:"乙",note:"手工核对"}]);
  assert.deepEqual(chartMarks(annotation,binding,true), [{label:"乙",note:"手工核对 "}]);
  assert.deepEqual(chartMarks(annotation,markBinding({...block,metric:"another"})), []);
  assert.equal(markBinding({...block,config:{...block.config,value:["count","count2"]}}), null);
  assert.deepEqual(chartAxes({value:" Total amount ",unit:"件"}), {category:"",value:"Total amount",unit:"件"});
});

test("facet marks follow the selected series and period, not the horizontal tick alone", () => {
  const items = [
    {site:"North",month:"2026-01",n:20}, {site:"North",month:"2026-02",n:24,pct:20},
    {site:"South",month:"2026-01",n:0}, {site:"South",month:"2026-02",n:7,pct:999},
    {site:"West",month:"2026-01",n:8}, {site:"West",month:"2026-02",n:11,pct:37.5},
  ];
  const config = {chart_type:"line", rows:"items", label:"month", value:"n",
    chart_options:{series_field:"site",line_layout:"facet"},
    chart_annotation:{binding:["stations","items","month","n","site"],change_field:"pct",
      points:[{series:"North",label:"2026-02"},{series:"South",label:"2026-02"}]},
  };
  const resolve = (rows, settings=config) => {
    const block = {type:"chart",metric:"stations",config:settings,data:{items:rows}};
    const plot = longSeries(rows,"month","site","n",true,0);
    return placedFacetPoints(block,facetBinding(block,"site"),plot)
      .map(({series,value,change}) => [series,value,change]);
  };
  const expected = [["North",24,20],["South",7,null]];
  assert.deepEqual(resolve(items), expected);
  assert.deepEqual(resolve([...items.toReversed(),{site:"North",month:"2026-03",n:17}]), expected);
  assert.deepEqual(resolve([...items,{site:"North",month:"2026-02",n:1,pct:60}]),
    [["North",25,null],["South",7,null]]);
  assert.deepEqual(resolve(items,{...config,chart_options:{...config.chart_options,line_layout:"shared"}}), []);
});
