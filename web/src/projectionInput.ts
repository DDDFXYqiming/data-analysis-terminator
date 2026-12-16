import type { ModuleSchema } from "./types.ts";
export const rowSetKeys = ["rows", "items", "buckets", "points", "detail_rows", "summary_rows", "series_rows", "groupRows", "branchRows", "auditRows"] as const;
type Defs=Record<string, Record<string,unknown>>;
type Row=Record<string,unknown>;
export type RowSet={ key:string; count:number; keys:string[]; numeric:string[]; rows:Row[] };
const isRecord=(v:unknown): v is Row => Boolean(v)&&typeof v==="object"&&!Array.isArray(v);
const keyType=(v:unknown)=>v==null||typeof v==="string"||typeof v==="boolean"||(typeof v==="number"&&Number.isFinite(v));

export function sourceReason(id:string,derivedId:string,defs:Defs,modules:Map<string,ModuleSchema>,local:boolean,visited=new Set<string>(),allowScalar=false):string{
  if(id===derivedId||visited.has(id))return "不能引用自己或自己的下游";
  const def=defs[id];
  if(!def)return "已删除或当前方案没有此指标";
  const module=modules.get(String(def.module??""));
  if(!module)return "未找到模块定义";
  if(module.requires_llm)return "需要模型，不能直接试跑";
  if(local&&module.execution==="elasticsearch")return "需要 Elasticsearch；当前方案使用本地文件";
  const slots=isRecord(def.inputs)?Object.values(def.inputs):[];
  for(const input of slots){
    if(typeof input!=="string")return "上游引用不完整";
    const err=sourceReason(input,derivedId,defs,modules,local,new Set([...visited,id]),allowScalar);
    if(err && err!=="只提供标量，不返回可投影的行集")return err;
  }
  if(!allowScalar && def.module==="aggregate" && (!Array.isArray(def.dimensions)||def.dimensions.length===0))return "只提供标量，不返回可投影的行集";
  if(!allowScalar && module.output_shape==="declared" && !module.output_fields.some(k=>rowSetKeys.some(r=>r===k)))
    return "只提供标量，不返回可投影的行集";
  return "";
}

export function resultSets(data:Row, schema?:Row|null):RowSet[] {
  const sets = isRecord(schema?.rowSets) ? schema.rowSets : {};
  return rowSetKeys.flatMap(k=>{
    const raw=data[k];
    if(!Array.isArray(raw)||!raw.every(isRecord))return [];
    const fields = sets[k];
    const declared = isRecord(fields) ? Object.entries(fields).filter(([,v]) => isRecord(v)) : [];
    if(!raw.length && !declared.length)return [];
    const numbers = new Set(declared.filter(([,v]) => isRecord(v) && (v.type==="integer" || v.type==="number")).map(([s]) => s));
    const found=new Map<string,{scalar:boolean;numeric:boolean;valid:number}>();
    if(!raw.length)for(const [s] of declared)found.set(s,{scalar:true,numeric:numbers.has(s),valid:0});
    for(const row of raw)for(const [s,v] of Object.entries(row)){
      const item=found.get(s)??{scalar:true,numeric:true,valid:0};
      if(v!=null){
        item.valid++;
        item.scalar&&=keyType(v);
        item.numeric&&=typeof v==="number"&&Number.isFinite(v);
      }
      found.set(s,item);
    }
    return [{key:k,count:raw.length,keys:[...found].filter(([,p])=>p.scalar).map(([s])=>s),
             numeric:[...found].filter(([s,p])=>p.numeric&&(p.valid>0||numbers.has(s))).map(([s])=>s),rows:raw.slice(0,5)}];
  });
}
