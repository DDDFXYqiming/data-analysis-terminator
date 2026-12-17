type Row=Record<string,unknown>;
const record=(v:unknown):v is Row=>!!v&&typeof v==="object"&&!Array.isArray(v);
export function aggregateCoverage(data:unknown):string {
  if(!record(data)||!record(data.groupCoverage)||!record(data.fullMeasureTotals))return "";
  const q=data.groupCoverage;
  if(typeof q.all!=="number"||typeof q.listed!=="number")return "";
  const titles=record(data.labels)?data.labels:{};
  const units=record(data.units)?data.units:{};
  const totals=Object.entries(data.fullMeasureTotals).map(([k,v])=>{
    const title=String(titles[k]||k);
    return title+" "+(typeof v==="number"?String(v)+String(units[k]||""):"无有效值");
  });
  return "完整分组 "+q.all+" · 指标返回 "+q.listed+" 组"+
    (q.listed<q.all?"（仅限制展示，非来源截断）":"")+" · 空维度保留为独立分组"+
    (totals.length?" · 全量可加度量："+totals.join("、"):"");
}
