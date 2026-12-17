import { useRef, useState } from "react";
import { Alert, Button, Input, Select, Space } from "antd";
import type { components } from "../api-types.gen";

type Draft = components["schemas"]["ReportReview"];
type Summary = components["schemas"]["ReadingSummary"];
const initialMonth = (draft: Draft) => draft.archive?.next_month ?? (draft.suggested_months.length === 1 ? draft.suggested_months[0] : "");
const valid = (m:string) => /^20[0-9]{2}-(0[1-9]|1[0-2])$/.test(m);
function monthForm(month:string) {
  const form = new FormData(); form.append("month",month); return form;
}

export default function ReadingPeriods({draft, reports, busy, load}: {
  draft: Draft; reports: Summary[]; busy: boolean; load: (path:string,init?:RequestInit)=>void;
}) {
  const [month,setMonth] = useState(() => initialMonth(draft));
  const [report,setReport] = useState(draft.id);
  const [scope,setScope] = useState<Record<string,string>>({});
  const [destination,setDestination] = useState<Record<string,string>>({});
  const file = useRef<HTMLInputElement>(null);
  const factsFile = useRef<HTMLInputElement>(null);
  const periods = [...new Set([...Object.keys(draft.periods), ...draft.evidence.map(e=>e.month)])].sort().reverse();
  const base = "/" + draft.id;
  const factsAllowed = month === draft.archive?.month || month === draft.archive?.next_month;
  const reserved = draft.archive && (month === draft.archive.month ? report !== draft.id : report === draft.id);
  function pair() {
    const already = draft.periods[month];
    const oldMonth = Object.keys(draft.periods).find(m=>draft.periods[m].id===report);
    if (((already && already.id!==report) || (oldMonth && oldMonth!==month)) &&
        !window.confirm("更换报告月份会让该期数据待重新核对。原件与已确认文字不变。继续？")) return;
    load(base+"/periods", {method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({month,key:report})});
  }
  return <section className="reading-periods" aria-label="材料配对">
    <p>按报告月份归档已选成稿和明细。在同一月份下添加的表是合并范围；系统只统计原始行数，不去重订单，也不写入任何数据源。</p>
    {draft.suggested_months.length>0 && <p>标题或文件名提及 {draft.suggested_months.join("、")}，请核对实际期间</p>}
    <Space wrap>
      <label>归档月份 <input type="month" aria-label="归档月份" value={month} onChange={e=>setMonth(e.target.value)}/></label>
      <Select aria-label="选择要配对的成稿" value={report} onChange={setReport} style={{minWidth:220}}
        options={reports.map(r=>({value:r.id,label:r.name+" · "+r.digest.slice(0,8)}))}/>
      <Button disabled={busy || !valid(month) || Boolean(reserved)} onClick={pair}>配对成稿</Button>
      <Button disabled={busy || !valid(month)} onClick={()=>file.current?.click()}>添加 CSV、Excel 或 ZIP 明细</Button>
      <input type="file" hidden ref={file} aria-label="选择期间明细" accept=".csv,.xlsx,.zip" onChange={e=>{
        const f=e.target.files?.[0]; if (!f) return;
        const form=monthForm(month); form.append("material",f); e.target.value="";
        load(base+"/materials",{method:"POST",body:form});
      }}/>
    </Space>
    {draft.archive&&<div className="reading-period-item">
      <strong>另附期间口径</strong>
      <p>一份表只放所选月份的一行汇总，列为“月份”“首次响应时限（分钟）”“回访满意度（%）”。没有回访材料可留空。此表不计入订单或台账。</p>
      <Space wrap>
        <Button disabled={busy||!factsAllowed} onClick={()=>factsFile.current?.click()}>添加或替换期间口径表</Button>
        <input type="file" hidden ref={factsFile} aria-label="选择期间口径表" accept=".csv,.xlsx" onChange={e=>{
          const f=e.target.files?.[0];e.target.value="";if(!f||!factsAllowed)return;
          const form=new FormData();form.append("revision",String(draft.revision??0));form.append("material",f);
          load(base+"/period-facts/"+month,{method:"PUT",body:form});
        }}/>
        {draft.period_facts?.[month]?.attachment&&<>
          <span>{month} · {draft.period_facts[month].attachment}</span>
          <Button danger disabled={busy} onClick={()=>{
            if(window.confirm("移除口径表会让本期确认待复核；订单附件和原件不变。继续？"))
              load(base+"/period-facts/"+month+"?revision="+(draft.revision??0),{method:"DELETE"});
          }}>移除期间口径表</Button>
        </>}
      </Space>
    </div>}
    {reserved && <p>归档原件只对应 {draft.archive?.month}，下期材料可直接导入，不必先配一份成稿。</p>}
    {periods.length===0 && <p>还没有期间。可先配对成稿，无需附表。</p>}
    {periods.map(m=>{
      const entries = draft.evidence.filter(e=>e.month===m);
      const seen = new Set<string>();
      const first = entries.flatMap(e=>e.tables).find(t=>t.rows>0);
      const basis = first ? [...first.columns].sort().join("\n") : "";
      const notes = new Set<string>();
      const paired = draft.periods[m];
      if (!paired && m!==draft.archive?.next_month) notes.add("未配对成稿");
      else if (paired?.suggested_months.length && !paired.suggested_months.includes(m)) {
        notes.add("成稿标题或文件名提及 "+paired.suggested_months.join("、")+"，与归档月不同");
      }
      if (!entries.length) notes.add("缺少明细，待核对");
      let rows=0;
      for (const entry of entries) for (const table of entry.tables) {
        if (!table.rows) { notes.add("存在空表"); continue; }
        if (seen.has(table.signature)) {notes.add("存在重复表，未重复累计");continue;}
        seen.add(table.signature);
        rows+=table.rows;
        if (table.months.some(n=>n!==m)) notes.add("存在错月或混合月份，请调整归属或替换明细");
        if (table.undated) notes.add("部分行无法确定期间，请检查订单日期列");
        if ([...table.columns].sort().join("\n")!==basis) notes.add("表头不一致，请核对缺列与合并范围");
      }
      return <article key={m} data-month={m}>
        <h4>{m} · {entries.length} 份附件 · {rows.toLocaleString("zh-CN")} 行原始记录</h4>
        <p>{paired ? "成稿："+paired.name+" · "+paired.digest.slice(0,8) : m===draft.archive?.next_month ? "本期待生成" : "未配对成稿"}</p>
        {paired && <Space wrap>
          <label>订单范围（人工核对） <Input aria-label={"订单范围 "+m}
            value={scope[m] ?? draft.scopes[m] ?? ""} maxLength={500}
            onChange={ev=>setScope(old=>({...old,[m]:ev.target.value}))}/></label>
          <Button disabled={busy || scope[m]===undefined || scope[m]===(draft.scopes[m] || "")} onClick={()=>{
            if (!window.confirm("保存后，依赖该期范围的确认项将待复核，原文及其他期决定保留。继续？")) return;
            load(base+"/periods",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({month:m,key:paired.id,scope:scope[m]})});
          }}>保存订单范围</Button>
        </Space>}
        <Alert type={notes.size?"warning":"info"} title={notes.size?[...notes].join("；"):"期间一致，仍待核算统计口径"} />
        {entries.map(e=><section className="reading-period-item" key={e.id}>
          <h5>{e.name}</h5>
          <ul>{e.tables.map((t,i)=><li key={i}>{t.name} · {t.rows.toLocaleString("zh-CN")} 行 · {t.months.join("、") || "期间未识别"}{t.undated>0&&" · "+t.undated+" 行待判定"}</li>)}</ul>
          <Space wrap>
            <input type="month" aria-label={"调整月份 "+e.name} value={destination[e.id] || m}
              onChange={ev=>setDestination(old=>({...old,[e.id]:ev.target.value}))}/>
            <Button disabled={busy || !valid(destination[e.id]||"") || destination[e.id]===m} onClick={()=>{
              if (window.confirm("移动后，两期原始行数和期间检查将更新。已确认文字不变。继续？"))
                load(base+"/materials/"+e.id,{method:"PUT",body:monthForm(destination[e.id])});
            }}>调整归属</Button>
            <Button disabled={busy} danger onClick={()=>{
              if (window.confirm("仅从本草稿移除该附件；同一期将重新核对。继续？"))
                load(base+"/materials/"+e.id,{method:"DELETE"});
            }}>移除</Button>
          </Space>
        </section>)}
      </article>;
    })}
  </section>;
}
