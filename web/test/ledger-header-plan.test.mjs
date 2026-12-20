import { test } from "node:test";
import assert from "node:assert/strict";
import { applyHeaderLedgers, headerFieldChoices, headerMatchFields, headerReplacementFields, headerSuggestion, isHeaderDirectory, parseHeaderMappings, planHeaderLedgers } from "../src/ledgerHeaderPlan.ts";

const headers = new Map([["两个占比",{row:3,cells:[{position:"A",label:"占本区"},{position:"D",label:"占本区"},{position:"F",label:"外部证据"}]}]]);
const definitions = { metric:{module:"declared"} };
const fields = ()=>({groups:new Map([["items",["share","part_share","month"]]]),origins:new Map()});
const item = {sheet:"两个占比",headerRow:3,metric:"metric",rows:"items",range:"all",
  columns:{A:{key:"share",unit:"%"},D:{key:"part_share",unit:"%"},F:{skip:"没有授权底表"}},
  filter:{key:"month",op:"contains",value:"2026-03"},confirmed:true};

test("position-backed duplicate labels stay separate and an imported plan stays unconfirmed",()=>{
  const boxes=parseHeaderMappings(JSON.stringify([item]),["两个占比"]);
  assert.equal(boxes[0].confirmed,false);
  const [row]=planHeaderLedgers(["两个占比"],headers,new Map([["两个占比",item]]),[],new Set(),definitions,fields);
  assert.deepEqual(row.errors,[]);
  assert.match(row.gaps[0],/F.*没有授权底表/);
  const [sheet]=row.ledger.sheets;
  assert.deepEqual(sheet.columns.map(col=>[col.label,col.key]),[["占本区","share"],["占本区","part_share"]]);
  assert.deepEqual(sheet.options.row_filter,item.filter);
  assert.equal(sheet.columns[0].options.note,"单位：%");
});
test("unknown fields, non-existent positions and protected names cannot be committed",()=>{
  const [result]=planHeaderLedgers(["两个占比"],headers,new Map([["两个占比",{...item,rows:"other",
    columns:{Z:{key:"share"},A:{key:"share"}}}]]),[],new Set(["两个占比"]),definitions,fields);
  assert.equal(result.ledger,undefined);
  assert.ok(result.errors.some(e=>e.includes("同名")));
  assert.ok(result.errors.some(e=>e.includes("结果集")));
  assert.ok(result.errors.some(e=>e.includes("列位置")));
  assert.throws(()=>parseHeaderMappings(JSON.stringify([{sheet:"两个占比",sample:"private"}]),["两个占比"]));
});
test("unconfirmed and wholly unmapped sheets never create empty tables",()=>{
  for (const map of [{...item,confirmed:false},{...item,columns:{}}]) {
    const [r]=planHeaderLedgers(["两个占比"],headers,new Map([["两个占比",map]]),[],new Set(),definitions,fields);
    assert.equal(r.ledger,undefined);
  }
});

test("legacy title fallback is also reserved",()=>{
  const draft={key:"old",metric:"metric",options:{},sheets:[{sheetName:"",rows:"items",columns:[],options:{title:"两个占比"}}]};
  const [result]=planHeaderLedgers(["两个占比"],headers,new Map([["两个占比",item]]),[draft],new Set(),definitions,fields);
  assert.ok(result.errors.some(e=>e.includes("同名")));
  assert.equal(result.ledger,undefined);
});

test("replacement names an existing key, preserves its scope and position, and cannot overwrite a referenced sheet",()=>{
  const target=(key,sheetName)=>({key,metric:"metric",options:{title:"归档组"},sheets:[{sheetName,rows:"items",
    columns:[{key:"share",label:"旧占比",options:{format:"0.00"}}],
    options:{page_rows:20,row_filter:{key:"month",op:"contains",value:"2026-03"},limit:5}}]});
  const saved=[target("old","原名"),target("linked","被正文绑定")];
  const make=(old, more={})=>({...item,metric:undefined,rows:undefined,range:undefined,filter:undefined,
    replaceLedger:old,...more});
  const makePlan=(map)=>planHeaderLedgers(["两个占比"],headers,new Map([["两个占比",map]]),saved,
    new Set(["被正文绑定"]),definitions,fields)[0];
  const good=makePlan(make("old"));
  assert.equal(good.ledger.key,"old");
  assert.equal(good.ledger.sheets[0].sheetName,"原名");
  assert.deepEqual(good.ledger.options,saved[0].options);
  assert.deepEqual(good.ledger.sheets[0].options,saved[0].sheets[0].options);
  assert.equal(good.ledger.sheets[0].columns[0].options.format,"0.00");
  assert.deepEqual(headerReplacementFields(undefined,saved[0].sheets[0]),["share"]);
  assert.notEqual(good.ledger.sheets[0].columns[0].label,"旧占比");
  assert.deepEqual(applyHeaderLedgers(saved,[good.ledger]),[good.ledger,saved[1]]);
  assert.match(makePlan(make("linked")).errors.join(),/引用/);
  assert.match(makePlan(make("old",{range:1})).errors.join(),/只改列/);
  assert.equal(parseHeaderMappings(JSON.stringify([make("old")]),["两个占比"])[0].confirmed,false);
});

test("header replacement guards a referenced table by stored ID, not the displayed label",()=>{
  const target={key:"source",metric:"metric",options:{},sheets:[{sheetName:"新显示名",rows:"items",
    columns:[{key:"share",label:"占比",options:{}}],options:{reconciliation_id:"sheet_target"}}]};
  const anchor={key:"anchor",metric:"metric",options:{},sheets:[{sheetName:"核对",rows:"items",columns:[],
    options:{reconciliation:[{actual:{kind:"combine",terms:[{table:"sheet_target",kind:"rows"}]}}]}}]};
  const replace={...item,metric:undefined,rows:undefined,range:undefined,filter:undefined,replaceLedger:"source"};
  const current=[target,anchor];
  const result=planHeaderLedgers(["两个占比"],headers,new Map([["两个占比",replace]]),current,new Set(),definitions,fields)[0];
  assert.match(result.errors.join(),/勾稽引用/);
});


test("system directory targets are blocked without hiding same-prefix business sheets",()=>{
  assert.ok(isHeaderDirectory("目录") && isHeaderDirectory("业务目录") && isHeaderDirectory("目录1"));
  assert.equal(isHeaderDirectory("目录说明"),false);
  const map=new Map([["两个占比",{...item,target:"业务目录"}]]);
  assert.match(planHeaderLedgers(["两个占比"],headers,map,[],new Set(),definitions,fields)[0].errors.join(),/保留名称/);
});
test("only supported labels suggest a binding, repeated headings or semantic units demand explicit choices",()=>{
  const known=headerMatchFields(["site","reading","reading_avg","share","share_all"],
    {dimensions:[{key:"site",label:"站点"}],measures:[
      {key:"reading",label:"本次读数",unit:"°C"},{key:"reading_avg",label:"平均读数"},
      {key:"share",label:"占比",unit:"%"},{key:"share_all",label:"占比",unit:"%"}]},
    [{key:"site",label:"站点编号",options:{}}]);
  const inspect=(label, siblings=[])=>headerSuggestion({position:"A",label},[{position:"A",label},...siblings],known);
  assert.deepEqual(inspect("站点编号").candidates.map(x=>x.key),["site"]);
  assert.equal(inspect("站点").reason,"unique");
  assert.equal(inspect("站点",[{position:"D",label:"站点"}]).reason,"ambiguous");
  assert.equal(inspect("本次读数").reason,"semantic");
  assert.equal(inspect("平均读数").reason,"semantic");
  assert.deepEqual(inspect("占比").candidates.map(x=>x.key),["share","share_all"]);
  assert.equal(inspect("近义词（无证据）").reason,"none");
});


test("saved aggregate fields are declared without reading data or widening another module",()=>{
  const base={groups:new Map(),origins:new Map()};
  const def={module:"aggregate",dimensions:[{key:"station",field:"site"}],measures:[{key:"count",op:"count"}]};
  const found=headerFieldChoices(base,def);
  assert.deepEqual(found.groups.get("items"),["station","count"]);
  assert.equal(found.origins.get("items"),"declared");
  assert.equal(base.groups.size,0);
  assert.equal(headerFieldChoices(base,{...def,module:"unknown"}),base);
  const obs={groups:new Map([["items",["actual"]]]),origins:new Map([["items","observed"]])};
  assert.equal(headerFieldChoices(obs,def),obs);
});
