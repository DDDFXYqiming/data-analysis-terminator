const specs = {
  action_plan:["action","高频问题下一步由谁跟进？"],
  aggregate:["sum","三个时段共借出多少册？"],
  anomaly_province:["rate","本地区异常记录占多少？"],
  calendar_accumulation:["acc","到每月末累计借出多少册？"],
  calendar_comparison:["change","本月比上月增长了多少？"],
  calendar_rolling:["rolling","平滑短期波动后趋势如何？"],
  calendar_series:["series","没有借阅的月份也能保留吗？"],
  case_calculation:["case","按借阅次数怎样划分活跃度？"],
  category_anomaly_series:["trend","破损登记逐月在增加吗？"],
  category_concentration:["concentration","借阅集中在少数类别吗？"],
  chapter_summary:["summary","怎样概括本章借阅变化？"],
  checklist:["check","哪些数据项需要核对？"],
  classification_matrix:["matrix","各馆按渠道统计各借出多少册？"],
  classified_distribution:["bars","归类后哪种借阅最多？"],
  cohort_retention:["retention","首月读者次月回访率是多少？"],
  column_quality:["missing","读者编号有多少缺失？"],
  configurable_daily_overall:["daily","今天三个时段合计多少借阅？"],
  configurable_ranked_group:["rank","哪家分馆今天最忙？"],
  count_total:["count","今天共有多少条记录？"],
  cumulative_contribution:["pareto","前几个类别覆盖多少借阅？"],
  daily_anomaly_warning:["warning","哪些分馆达到预警线？"],
  daily_top_problems:["problem","今天哪类反馈最频繁？"],
  daily_two_chapter_summary:["summary","日报如何同时交代量和变化？"],
  date_histogram:["trend","每月的借阅量怎么变？"],
  date_histogram_nested:["matrix","本月各馆两种渠道借出多少册？"],
  date_range:["range","记录最早和最晚是哪天？"],
  direct_standardization:["weighted","统一人群权重后比率是多少？"],
  directional_contribution:["delta","哪些分馆拉动了增长？"],
  duplicate_groups:["duplicate","哪些相同内容需要排查？"],
  duration_percentiles:["median","一半借阅在多少天内归还？"],
  emotion_dist:["sentiment","反馈中哪种情绪最多？"],
  entity_scale:["unique","共涉及多少位不同读者？"],
  entry_channel_funnel:["funnel","线上入口有多少人完成借阅？"],
  event_retention:["retention","注册后次日活跃占比是多少？"],
  explicit_distinct:["unique","多次到馆算几位读者？"],
  filter_count:["filter","借期超过限期的记录有几笔？"],
  filtered_share:["rate","本馆续借记录占多少？"],
  filters:["bands","借期按长短分布如何？"],
  group_quality:["rate","这一组不合格记录占多少？"],
  group_share:["share","各馆到馆和线上借阅各占多少？"],
  history_compare:["change","与历史同期相差多少？"],
  issue_summary:["problem","最值得跟进的是哪类问题？"],
  latest_key_rows:["latest","一单多次更新，该留哪条？"],
  lookup_reconcile:["match","哪些馆号在字典里查不到？"],
  low_volume_catalog:["low","哪些分馆的借阅量偏低？"],
  metric_formula:["ratio","两个已有指标怎样算出人均值？"],
  monthly_comparison:["change","借阅量环比变化多少？"],
  monthly_target_comparison:["target","本月已完成计划的百分之几？"],
  multi_level_anomaly:["warning","哪家分馆触发了预警？"],
  multidimensional_breakdown:["matrix","本月各馆各渠道借出多少册？"],
  nested_terms:["matrix","各馆借阅来自哪些渠道？"],
  nested_top_hits:["sample","分组后能看到哪些原始记录？"],
  object_conversion:["conversion","预约后实际借阅的比例是多少？"],
  ordered_funnel:["funnel","从访问到借阅还剩多少人？"],
  pairwise_correlation:["corr","两组数据的相关系数是多少？"],
  period_decomposition:["delta","总增量能拆到各馆吗？"],
  period_quality:["missing","本期缺失了几条记录？"],
  period_summary:["summary","如何写一句本期概览？"],
  pivot_matrix:["matrix","把渠道转为列后怎样比较？"],
  rank_correlation:["spearman","两个排名的顺序一致吗？"],
  rank_movement:["movement","哪些分馆的名次上升了？"],
  region_catalog:["rank","分馆按数量如何排列？"],
  region_flags:["warning","哪些分馆需要重点核查？"],
  region_month:["matrix","本月各馆借阅渠道构成如何？"],
  result_projection:["project","如何只保留报告需要的列？"],
  root_causes:["reason","读者反馈的原因可以怎样归纳？"],
  row_formula:["ratio","如何按行计算人均借阅量？"],
  sample_records:["sample","能抽几条记录看原文吗？"],
  scope_share:["share","各馆线上借阅占本馆多少？"],
  sliding_window_warning:["burst","给定时间窗口内最多出现几次？"],
  source_cleaning:["clean","哪些馆名需要清理首尾空格？"],
  source_key_audit:["audit","编号能唯一标识每一行吗？"],
  stats_range:["stats","借期最短和最长各多少天？"],
  subcategory_objects:["unique","同一类别涉及多少不同对象？"],
  subcategory_regions:["rank","该子类主要来自哪些分馆？"],
  subcategory_series:["change","子类本期比上期增加多少？"],
  subcategory_topics:["problem","该子类最常出现哪个主题？"],
  suggestions:["action","怎样把反馈转成建议？"],
  summary_overall_analysis:["summary","不同月份的结果怎么概括？"],
  target_attainment:["target","借阅目标的完成度如何？"],
  terminology_check:["terms","结论用词能在原文中找到吗？"],
  terms_distribution:["bars","哪一类图书借得最多？"],
  terms_nested:["matrix","各馆到馆和线上分别借多少？"],
  time_slot_distribution:["bands","借期超过限期的有几笔？"],
  top_hits_by_term:["sample","每组取几条记录作参考？"],
  top_topics:["problem","哪些反馈主题最常见？"],
  topic_assessment:["action","重点主题可以如何治理？"],
  topic_coverage:["coverage","已识别出主题的反馈占多少？"],
  topic_facts:["problem","主题各自命中了多少条？"],
  topic_hotspots:["problem","本地最突出的反馈是什么？"],
  trend_stats:["trend","峰值在哪个月出现？"],
  within_group_rank:["rank","同一片区各分馆如何排名？"],
} as const;

export type ExampleKind = (typeof specs)[keyof typeof specs][0];
export function exampleFor(name: string) {
  return Object.prototype.hasOwnProperty.call(specs,name) ? specs[name as keyof typeof specs] : undefined;
}
export const exampleNames = Object.keys(specs);
export type Plot = "line" | "bars" | "stack" | "text" | "number" | "table";
export type Example = {
  plot: Plot; labels: string[]; values: number[]; result: string; explanation: string;
  rows?: string[][]; suffix?: string;
};
export const percent = (part:number, total:number) => total ? (100*part/total).toLocaleString("zh-CN",{maximumFractionDigits:2})+"%" : "无基数";
export const numbers = [36,25,48,32,54,45];
export const libraries = ["松林馆","北岸馆","桂园馆"];
export const genres = ["科普","文史","艺术"];
export const periods = ["一月","二月","三月","四月","五月","六月"];
export const totalOf = (values:number[]) => values.reduce((a,b)=>a+b,0);
export const rollingMeans = (values:number[], width:number) =>
  values.map((_,i) => i+1<width ? null : totalOf(values.slice(i+1-width,i+1))/width);
export function exampleInput(kind: ExampleKind) {
  if (["rolling","trend","acc","share","matrix"].includes(kind)) return [...numbers];
  if (["rate","retention","conversion","coverage"].includes(kind)) return [32,18];
  if (kind === "target") return [72,90];
  if (kind === "ratio") return [84,12];
  if (kind === "weighted") return [12,24];
  if (kind === "funnel") return [96,65,42];
  if (["median","stats","bands","filter"].includes(kind)) return [3,8,12,18,24];
  if (kind === "burst") return [1,4,7,22,24];
  if (kind === "range") return [4,9,23];
  if (kind === "series") return [18,0,29,32,47,0];
  if (kind === "change" || kind === "summary") return [86,109];
  return [42,27,18];
}

const fmt = (n:number) => n.toLocaleString("zh-CN", {maximumFractionDigits:2});
const idx = (v:number[]) => v.map((_,i)=>i).sort((a,b)=>v[b]-v[a]);
export function calculate(kind:ExampleKind, v:number[], option=0, words=wordInput(kind)): Example {
  const [a,b,c] = v;
  const sum = totalOf(v);
  const peak = idx(v)[0];
  const result = (plot: Plot, labels:string[], value:string, explanation:string, values=v, rows?:string[][]):Example =>
    ({plot, labels, values, result:value, explanation, rows});
  const short = (value:string, note:string, labels= libraries) => result("number",labels,value,note);
  const ordered = [...v].sort((x,y)=>x-y);
  const day = v.map((_,i)=>"记录 "+(i+1));
  const old = [26,34,15];
  switch(kind) {
    case "share": case "matrix": {
      const labels = option ? ["到馆","线上"] : libraries;
      const cells = option ? [[v[0],v[2],v[4]],[v[1],v[3],v[5]]] : [[v[0],v[1]],[v[2],v[3]],[v[4],v[5]]];
      const rows = cells.map((row,i)=>[labels[i], ...row.map(n=>kind==="share"?percent(n,totalOf(row)):fmt(n)),fmt(totalOf(row))]);
      const best = idx(cells.map(totalOf))[0];
      return result("table",labels,kind==="share" ? (option?"渠道内分馆占比":"馆内渠道占比") : labels[best]+" · "+totalOf(cells[best])+" 册",
        kind==="share"?"每行以该组总量为分母，分组切换后重新计算。":"同一批记录按行列交叉汇总，每行末尾为小计。",
        cells.map(totalOf),[[option?"渠道":"分馆",...(option?libraries:["到馆","线上"]),"合计"],...rows]);
    }
    case "rolling": {
      const n = option+2;
      const series = rollingMeans(v,n);
      return result("line",periods,"六月均值 "+fmt(series[5]!),"按最近 "+n+" 个月求平均，未满窗口留空。",
        series.slice(n-1) as number[],[["月份","借阅","移动均值"],...v.map((x,i)=>[periods[i],fmt(x),series[i]===null?"—":fmt(series[i]!)])]);
    }
    case "latest": {
      const keep = option===0?2:0;
      return result("text",[],words[keep],"按同一单号的更新时间选择，其他版本不计入结果。",[],[["时间","借阅状态","处理"],...words.map((w,i)=>[["08:15","11:40","16:05"][i],w,i===keep?"保留":"排除"])]);
    }
    case "unique": case "duplicate": case "audit": case "match": case "clean": case "missing": {
      const labels = words.map((_,i)=>"第 "+(i+1)+" 行");
      const valid = words.filter(Boolean);
      const repeated = valid.filter((w,i)=>valid.indexOf(w)!==i);
      const extra = new Set(repeated).size;
      const dict = ["B17","C28"];
      const rows = words.map((w,i)=>[labels[i],w||"空",kind==="clean"?w.trim()||"空":!w?"缺失":kind==="match"?dict.includes(w)?"已匹配":"未匹配":kind==="missing"?"完整":repeated.includes(w)?"重复":"唯一"]);
      const title = kind==="unique"?new Set(valid).size+" 个不同值":kind==="duplicate"?extra+" 组重复":
        kind==="audit"? (extra||valid.length<words.length?"不能作主键":"未发现冲突"):
        kind==="match"?valid.filter(w=>!dict.includes(w)).length+" 个未匹配":kind==="clean"?words.filter(w=>w!==w.trim()).length+" 处修整":words.length-valid.length+" 行缺失";
      return result("text",labels,title,kind==="match"?"与馆号字典 B17、C28 比对。":kind==="clean"?"去除两端空格，原值保留。":kind==="duplicate"?"演示完全相同的文本分组，不估算近似重复。":"只核对示例中的非空值，缺失单独标明。",[],[["记录","原值",kind==="clean"?"清洗值":"校验"],...rows]);
    }
    case "trend":case "series":case "acc":
      return result("line",periods,kind==="acc"?"累计 "+sum:periods[peak]+"最高 · "+v[peak],
        kind==="acc"?"逐月累加，前期数据计入后续各月。":"按月汇总，保留完整的时间顺序。",kind==="acc"?v.map((_,i)=>totalOf(v.slice(0,i+1))):v);
    case "change":case "summary":
      return result(kind==="summary"?"text":"number",["基期","本期"],kind==="summary"?"本期借阅 "+b+" 册，较上期"+(b===a?"持平":(b>a?"增加":"减少")+Math.abs(b-a)+" 册。"):a?"变化 "+percent(b-a,a):"基期为零",kind==="summary"?"示例按固定句式描述两期差额，未调用模型。":"用两期差额除以基期，基期为零不算增幅。");
    case "target":case "ratio":
      return result("number",kind==="target"?["实际","目标"]:["册数","人数"],b?(kind==="target"?"达成 "+percent(a,b):fmt(a/b)+" 册 / 人"):"分母为零",kind==="target"?"示例按越高越好计算，待补 "+Math.max(0,b-a)+" 册。":"用借阅册数除以人数。");
    case "weighted":return short(percent((a+b)/2,100),"两个群体各占一半权重，比率按百分数输入。",["甲组 %","乙组 %"]);
    case "rate":case "retention":case "conversion":case "coverage":
      return result("stack",kind==="retention"?["回访","未回访"]:kind==="conversion"?["已转化","未转化"]:kind==="coverage"?["已识别","未识别"]:["符合","其余"],percent(a,sum),"第一组数量 ÷ 两组合计，两组互斥。");
    case "funnel":
      return result("bars",["访问","预约","借阅"],a>=b&&b>=c?"转化 "+percent(c,a):"请检查步骤顺序","按相同对象逐步筛选，末步人数除以首步人数。");
    case "terms":return result("text",[],words[1] && words[0].includes(words[1])?"命中原文":"未命中","示例按字面检索，不作语义推断。",[]);
    case "reason":case "action": {
      const issue=words[0].includes("借")?"借还流程":words[0].includes("座")?"阅览空间":"待人工分类";
      return result("text",[],kind==="reason"?issue:issue==="阅览空间"?"空间组 · 核查座位周转":issue==="借还流程"?"服务组 · 核查借还队列":"转人工复核","虚构摘录按“借、座”两个关键词演示归类，仅展示写法。",[]);
    }
    case "range":return short("第 "+ordered[0]+" 至 "+ordered[2]+" 日","同一月份，取最早和最晚记录。",day);
    case "median":case "stats":
      return short(kind==="median"?"中位 "+ordered[2]+" 天":ordered[0]+" – "+ordered[4]+" 天","将借期从短到长排序，取"+(kind==="median"?"中间一项。":"最小和最大值。"),day);
    case "filter":case "bands":{
      const threshold=option?14:7;
      const hits=v.filter(n=>n>threshold).length;
      return result(kind==="bands"?"stack":"number",["限期内","超过"],hits+" 笔超期","借期严格大于 "+threshold+" 天计为超期。",[v.length-hits,hits]);
    }
    case "burst":{
      const span=option?10:5;
      const peakCount=Math.max(...v.map(x=>v.filter(n=>n>=x&&n<x+span).length));
      return short(peakCount+" 次集中出现","各记录为相对分钟数。演示 "+span+" 分钟内最多发生次数，左闭右开。",day);
    }
    case "check":case "case":case "low":case "warning":{
      const cap=option?40:30;
      const flag=(x:number)=>kind==="low"?x<cap:x>=cap;
      const hits=v.filter(flag).length;
      const label=kind==="case"?"活跃":"关注";
      return result("table",libraries,hits+" 项"+label,(kind==="low"?"低于 ":"达到 ")+cap+" 次标作"+label+"。",v,[["分馆","次数","标记"],...v.map((x,i)=>[libraries[i],fmt(x),flag(x)?label:"普通"])]);
    }
    case "spearman":case "corr":{
      const ranks=(data:number[])=>data.map(n=>1+data.filter(x=>x>n).length+(data.filter(x=>x===n).length-1)/2);
      const center=(data:number[])=>data.map(x=>x-totalOf(data)/data.length);
      const x=center(kind==="spearman"?ranks(old):old),y=center(kind==="spearman"?ranks(v):v);
      const r=totalOf(x.map((n,i)=>n*y[i]))/(Math.hypot(...x)*Math.hypot(...y));
      return short(Number.isFinite(r)?fmt(r):"无变化，无法计算","与基准序列 "+old.join("、")+(kind==="spearman"?" 比较名次相关性，并列取平均名次。":" 计算线性相关系数。相关不代表因果。"));
    }
    case "movement":case "delta": {
      const changes=v.map((x,i)=>kind==="movement"?old.filter(y=>y>old[i]).length-v.filter(y=>y>x).length:x-old[i]);
      return result("table",libraries,kind==="movement"?libraries[peak]+" 居首":"总变化 "+totalOf(changes),"对照上期与本期。正数表示增加或名次提升。",v,[["分馆","上期","本期",kind==="movement"?"名次变化":"差额"],...v.map((x,i)=>[libraries[i],fmt(old[i]),fmt(x),fmt(changes[i])])]);
    }
    case "sample":case "project":{
      const n=option?3:2;
      return result("table",libraries,"展示 "+n+" 条",kind==="sample"?"从当前组按原顺序取前几条记录。":"仅展示选定的分馆和册数两列。",v,[["分馆","册数"],...v.slice(0,n).map((x,i)=>[libraries[i],fmt(x)])]);
    }
    case "concentration":return short(sum?"HHI "+totalOf(v.map(n=>(n/sum)**2)).toFixed(4):"无基数","各类别占比的平方求和，按 0 到 1 表示。",genres);
    case "count":case "sum":case "daily":return short(fmt(sum)+(kind==="count"?" 条":" 册"),"三个时段互不重叠，合计各时段记录。",["上午","下午","晚间"]);
    case "bars":case "pareto":case "rank":case "problem":case "sentiment":{
      const labels=kind==="problem"?["排队","缺书","噪声"]:kind==="sentiment"?["正向","中性","负向"]:kind==="rank"?libraries:genres;
      const order=idx(v);
      return result(kind==="sentiment"?"stack":"bars",order.map(i=>labels[i]),kind==="pareto"?"前两类 "+percent(sum-ordered[0],sum):labels[peak]+" · "+v[peak],kind==="pareto"?"按数量降序，累计前两类占全部的比例。":"按数量排序，首项占比 "+percent(v[peak],sum)+"。",order.map(i=>v[i]));
    }
  }
}

export function wordInput(kind: ExampleKind):string[] {
  switch(kind) {
    case "latest":return ["登记","延期","归档"];
    case "terms":return ["借书排队时间长","排队"];
    case "action":case "reason":return ["座位紧张，找不到空位"];
    case "match": return ["B17","F32","C28"];
    case "duplicate":return ["借还慢","排队久","借还慢"];
    case "clean":return [" 松林馆 ","北岸馆 ","桂园馆"];
    case "missing":return ["B17","","C28"];
    case "audit":case "unique":return ["R12","R36","R12","R81"];
    default:return [];
  }
}
