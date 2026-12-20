export type RankingContract = { metric:string;shop:string;orders:string;min_days:string;max_days:string };
export type RulePurpose = "ranking"|"exception";
export type RuleScope = "once"|"profile"|"general";
export type RuleSourceAnchor = {conversation:string;marker:string};
export type RuleMutation = {reason?:string} & (
  | {action:"apply";decision:{scope:RuleScope;threshold:number;targets:string[];orders_above?:number}}
  | {action:"disable"|"restore";previous:number});
export type RuleRange = {start?:string;end?:string};
type RuleVersion = {version:number;scope:RuleScope;period:string;threshold:number;enabled:boolean;operation:string;created:number;orders_above?:number|null};
type Rank = {row:Record<string,unknown>;status:"ranked"|"new"|"missing";rank:number|null};
export type Ranking = {rows:Rank[];total_orders:number;ranked:number;new:number;missing:number;threshold:number|null};
export type RulePreview = {
  period:string;token:string;rule_version:number;sourceLinked?:boolean;
  impact:Record<string,{before:Ranking;after:Ranking;dataset_version:number;overridden:boolean;alerts?:{id:string;title:string;reference:string;detail:string}[]}>;
};
type Available = {targets:{contract:RankingContract;label:string;compatible_profiles:string[]}[];period:string;reason?:string|null};
type Status = {period:string;version:number;active:RuleVersion|null;history:RuleVersion[]};

export const scopes: Record<RuleScope,string> = {once:"仅本期",profile:"当前方案",general:"通用规则"};
async function call<T>(profile:string, action:string, data?:unknown, signal?:AbortSignal):Promise<T>{
  const res=await fetch("/api/business-rules/"+encodeURIComponent(profile)+"/"+action,{
    cache:"no-store",signal,...(data===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}),
  });
  const result=await res.json().catch(()=>null);
  if(!res.ok)throw new Error(typeof result?.detail==="string"?result.detail:"未能完成本次业务规则操作");
  return result as T;
}
export const targetsFor=(profile:string,signal:AbortSignal)=>call<Available>(profile,"targets",undefined,signal);
export const statusOf=(profile:string,contract:RankingContract,range:RuleRange,signal:AbortSignal,purpose:RulePurpose="ranking")=>
  call<Status>(profile,"status",{contract,purpose,...range},signal);
export const previewRule=(profile:string,contract:RankingContract,range:RuleRange,mutation:RuleMutation,signal:AbortSignal,purpose:RulePurpose="ranking",source?:RuleSourceAnchor)=>
  call<RulePreview>(profile,"preview",{contract,purpose,...range,mutation,...(source ? {source} : {})},signal);
export const confirmRule=(profile:string,contract:RankingContract,range:RuleRange,token:string,signal:AbortSignal,purpose:RulePurpose="ranking")=>
  call<RuleVersion>(profile,"confirm",{contract,purpose,...range,token},signal);

export function rankingTable(data:Record<string,unknown>|null,config:Record<string,unknown>){
  const supplied=data?.businessRanking;
  if(!supplied||typeof supplied!=="object"||config.business_ranking===false||
    (config.rows!==undefined&&config.rows!==""&&config.rows!=="items")||config.nested||
    config.row_filter||config.table_order||config.table_view||config.detail_fields||data?.pivotSeries)return undefined;
  const rank=supplied as Ranking&{review?:string;rule_version:number;period:string;store_key:string;orders_key:string};
  if(rank.review)return {review:rank.review==="营业字段必须明确核准为天；小时或未声明单位的数字不能使用天数门槛"
    ? rank.review : "门店排行规则需要人工核对，未将旧排名显示为已应用"};
  if(!Array.isArray(rank.rows))return undefined;
  const keys=Array.isArray(config.columns)?new Set(config.columns.filter(c=>c?.key&&!c.header_hidden).map(c=>c.key)):null;
  if(keys?.size&&(!keys.has(rank.store_key)||!keys.has(rank.orders_key)))return undefined;
  return {rows:rank.rows.map(r=>({...r.row,rule_rank:r.rank??(r.status==="new"?"新店单列":"缺依据，待人工核对")})),
    column:{key:"rule_rank",label:"正式名次",number_display:{kind:"raw"}},
    note:`规则 v${rank.rule_version} · ${rank.period||"本次数据"} · ${rank.threshold} 天以下单列 ${rank.new} 家，缺依据 ${rank.missing} 家；全部范围有效订单 ${rank.total_orders.toLocaleString("en-US")}，不因单列减少。`};
}

export type ChatRuleSuggestion = {kind:"ranking";threshold:number;scope:RuleScope;source?:RuleSourceAnchor} | {kind:"needs_scope"};

/** Only directly typed requests are eligible; the result is a review shortcut, never a write. */
export function rankingSuggestion(text:string,hasAttachments=false):ChatRuleSuggestion|null {
  if(hasAttachments || !text || text.length>180 || /[“”「」`{}]|用户说|示例|引用/.test(text))return null;
  const plain=text.trim();
  if(/^(?:以后|今后|下次|这次|本期)?\s*(?:新开店|新店|开业不足的门店)[不别]算[。！!？?\s]*$/.test(plain))return {kind:"needs_scope"};
  const [match]=plain.match(/(?:营业|开业|经营)\s*(?:未满|不满|不到|少于|不足)\s*([1-9]\d{0,3})\s*天/)??[];
  if(!match)return null;
  const threshold=Number(match.match(/\d+/)?.[0]);
  if(!Number.isInteger(threshold)||threshold>3650)return null;
  if(/(?:剔除|排除|不算)(?:其|这些|新店的)?(?:订单|销量)|(?:不计|不纳入)(?:入)?总量/.test(plain))return {kind:"needs_scope"};
  if(!/(?:排名|榜单|排行|参排)/.test(plain)||!/(?:单列|不(?:参加|参与|纳入|计入|算进|放进|进)|别(?:算进|放进)|不要(?:参加|参与|纳入|计入|放进|进))/.test(plain))
    return {kind:"needs_scope"};
  return {kind:"ranking",threshold,scope:/本期|这次|本月|仅此/.test(plain)?"once":"profile"};
}

export type TermChoice = {id:string;label:string};
export type TermMapping = {section:string;source:string;preferred:string;avoid_unsupported_causality:boolean};
export type TermPreview = {period:string;token:string;before:string;after:string;warnings:string[];overridden:boolean};
export type TermVersion = Omit<RuleVersion,"threshold"> & {terminology:TermMapping|null};
type TermMutation = {reason?:string} & (
  | {action:"apply";decision:{scope:"once"|"profile";targets:string[];terminology:TermMapping}}
  | {action:"disable"|"restore";previous:number});
export const termTargets=(profile:string,signal:AbortSignal)=>
  call<{sections:TermChoice[];period:string}>(profile,"terminology/targets",undefined,signal);
export const termStatus=(profile:string,section:string,signal:AbortSignal)=>
  call<{active:TermVersion|null;history:TermVersion[];period:string}>(profile,"terminology/status",{contract:{section}},signal);
export const termPreview=(profile:string,section:string,mutation:TermMutation,sample:string,signal:AbortSignal)=>
  call<TermPreview>(profile,"terminology/preview",{contract:{section},mutation,sample},signal);
export const termConfirm=(profile:string,section:string,token:string,signal:AbortSignal)=>
  call<{version:number}>(profile,"terminology/confirm",{contract:{section},token},signal);

export type SampleTarget = {block:{section:string;block_id:string;metric:string;shop_key_field:string};ranking:RankingContract};
type SampleSummary = {total_orders:number;subtable_orders:number;excluded_shops:number;unverified:number};
type SamplePreview = {token:string;period:string;before:SampleSummary;after:SampleSummary};
export const sampleTargets=(profile:string,signal:AbortSignal)=>
  call<{targets:{target:SampleTarget;label:string}[];period:string;reason?:string}>(profile,"sample/targets",undefined,signal);
export const sampleStatus=(profile:string,target:SampleTarget,signal:AbortSignal)=>
  call<Pick<Status,"period"|"active"|"history">>(profile,"sample/status",{target},signal);
export const samplePreview=(profile:string,target:SampleTarget,mutation:RuleMutation,signal:AbortSignal)=>
  call<SamplePreview>(profile,"sample/preview",{target,mutation},signal);
export const sampleConfirm=(profile:string,target:SampleTarget,token:string,signal:AbortSignal)=>
  call<RuleVersion>(profile,"sample/confirm",{target,token},signal);
export function isSampleTable(config:Record<string,unknown>){
  return (config.rows===undefined||config.rows===null||config.rows===""||config.rows==="items")
    && !["nested","row_filter","table_order","table_view","detail_fields","province_column","ledger_only"].some(k=>
      Array.isArray(config[k])?(config[k] as unknown[]).length>0 : !!config[k]);
}
export function sampleTable(data:Record<string,unknown>|null,config:Record<string,unknown>,metric?:string){
  const id=config.business_sample_id;
  if(typeof id!=="string"||!isSampleTable(config)||data?.pivotSeries)return undefined;
  const values=data?.businessSubtables as Record<string,(SampleSummary&{metric:string;rows?:Record<string,unknown>[];rule_version:number;review?:string})>|undefined;
  const sample=values&&Object.prototype.hasOwnProperty.call(values,id)?values[id]:undefined;
  if(!sample||sample.metric!==metric)return undefined;
  if(sample.review)return {review:sample.review};
  if(!Array.isArray(sample.rows))return undefined;
  return {rows:sample.rows,note:`子表规则 v${sample.rule_version} · 本表有效订单 ${sample.subtable_orders.toLocaleString("en-US")} / 全区 ${sample.total_orders.toLocaleString("en-US")} · 排除 ${sample.excluded_shops} 家，${sample.unverified} 家缺营业天数依据，仍保留。`};
}

export type DecisionHistory = {
  version:number; purpose:"ranking"|"sample"|"exception"|"terminology"|"shared_threshold"; scope:RuleScope;
  period:string; threshold:number|null; ordersAbove:number|null; terminology:TermMapping|null;
  operation:"apply"|"restore"|"disable"; enabled:boolean; restoredFrom:number|null; confirmedAt:number|null;
  target:{metric?:string;section?:string;block?:{section:string;block_id:string};rule_id?:string;field?:string;unit?:string;test?:ThresholdTest|null};
  scopeLabel:string; shared:boolean; confirmationId:string|null; confirmedBy:string|null; reason:string; confirmPeriod:string; sourceState:"restricted"|"not_recorded"|"shared"|"unverified";
};
type RuleUse = {period:string; location:string; metric:string; sourceVersion?:number; sourceRevision?:string; output:"html"|"docx"|"ledger"|"markdown"|"narrative"};
type RuleReport = {name:string;title:string;generatedAt:string;uses:RuleUse[];files:{rel:string;name:string}[]};
type RuleOriginal = {status:"not_recorded"|"restricted"|"unavailable"} | {status:"available";text:string;at:string|null};
export const decisionsFor=(profile:string,before:number|undefined,signal:AbortSignal)=>
  call<{decisions:DecisionHistory[];before:number|null}>(profile,"decisions"+(before ? "?before="+before : ""),undefined,signal);
export const decisionDetail=(profile:string,version:number,signal:AbortSignal)=>
  call<DecisionHistory & {previous:DecisionHistory|null;reports:RuleReport[]}>(profile,"decisions/"+version,undefined,signal);
export const ruleOriginal=(profile:string,version:number,signal:AbortSignal)=>
  call<RuleOriginal>(profile,"decisions/"+version+"/source",undefined,signal);

export type ThresholdTest = {op:"gt"|"gte"|"lt"|"lte";value:number};
export type SharedSlot = {metric:string;measure:string;denominator:string;mode:"follow"|"baseline"|"fixed";version:number|null};
export type SharedDeclared = {id:string;label:string;field:string;unit:string;baseline:ThresholdTest;bindings:SharedSlot[]};
type SharedImpact = SharedSlot & {hits:number|null;denom:number;excluded:number;text:string};
type SharedReferences = Record<string,{kind:string;label:string}[]>;
type SharedUnbound = {metric:string;measure:string}[];
export type SharedMutation = {action:"apply";decision:{scope:"profile";targets:string[];shared_test:ThresholdTest}}
  | {action:"restore"|"disable";previous:number};
export type SharedSource = {dataVersion:number|null; sourceRevision?:string};
export const sharedSourceLabel = (source:SharedSource) => source.sourceRevision
  ? `ES 来源 ${source.sourceRevision}` : source.dataVersion == null ? "来源版本未核实" : `数据 v${source.dataVersion}`;
export type SharedPreview = SharedSource & {token:string;before:SharedImpact[];after:SharedImpact[];
  references:SharedReferences;unbound:SharedUnbound;period:string};
const thresholdOperators = {gt:">",gte:"≥",lt:"<",lte:"≤"};
export const describeThreshold=(test?:ThresholdTest|null)=>test?`${thresholdOperators[test.op]} ${test.value}`:"条件不可用";
export type BindingCandidate = {metric:string;title:string;measure:string;denominator:string;owner?:string|null};
export const sharedTargets=(profile:string,signal?:AbortSignal)=>call<{rules:SharedDeclared[];reason:string|null;candidates?:Record<string,BindingCandidate[]>}>(profile,"shared/targets",undefined,signal);
export const sharedStatus=(profile:string,rule:string,signal?:AbortSignal)=>
  call<{active:DecisionHistory|null;history:DecisionHistory[];references:SharedReferences;unbound:SharedUnbound} & SharedSource>(profile,"shared/status",{rule},signal);
export const sharedPreview=(profile:string,rule:string,mutation:SharedMutation)=>
  call<SharedPreview>(profile,"shared/preview",{rule,mutation});
export const sharedConfirm=(profile:string,rule:string,token:string)=>
  call<{version:number}>(profile,"shared/confirm",{rule,token});
