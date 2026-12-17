from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

STORIES = [
    ("rail", "滨河轨道交通客流观察", "#236588", "客运量", "万人次", "准点率", "%", "高峰候车", "分钟",
     [282,241,308,324,356,382], [97.8,98.6,98.2,97.7,96.8,96.1], [4.1,3.5,4.4,4.6,5.2,5.8],
     "线路", "机场线 环城线 滨江线 科创线", "出行时段", "早高峰 午间 晚高峰 其他",
     "六月客流创新高，准点率却在回落", "二月以后，客流逐月增加。五月和六月候车时间都超过五分钟，新增运力应该先投向哪些时段？",
     "站台之外还有一段路", "客运量按乘车人次记录，同一位乘客往返会计算两次。早晚高峰合计比单条线路的排名更能提示排班压力，但不能据此判断换乘站已经饱和。",
     "先在机场线试行两周高峰加班车，站务组按十五分钟记录滞留人数。若站台排队缩短但换乘通道仍拥堵，下一步调整接驳班次。"),
    ("wind", "海岬风电场运行简报", "#247e76", "上网电量", "万千瓦时", "设备可利用率", "%", "停机时长", "小时",
     [890,940,1130,1040,832,905], [96.1,96.8,97.5,96.0,93.8,97.2], [28,22,17,25,46,19],
     "场区", "北岬 西岭 潮湾 东港", "送出通道", "一号线 二号线 三号线",
     "检修后设备恢复，电量仍低于三月", "六月停机时长降到二十小时以内，但电量没有回到春季高点。复盘时要把设备可用时间与风资源条件分开。",
     "风况与设备要分开判断", "送出通道承载的电量受并网安排影响，不能据此反推单台机组效率。场区排名只用于选择复核顺序。",
     "先复核五月停机台账，再按相同风速区间比较修前修后的功率曲线。把低风速、限电与故障造成的损失分别登记。"),
    ("museum", "长汀博物馆观众研究", "#98603d", "入馆量", "人次", "预约到馆率", "%", "平均停留", "分钟",
     [18300,26500,21300,28400,35200,31600], [83,81,86,88,84,91], [61,57,65,69,63,78],
     "首访展厅", "运河记忆 城市考古 山水长卷 手作工坊", "入馆方式", "个人预约 团队预约 现场登记",
     "参观人数回落，观众却停留得更久", "五月入馆量达到半年高点，六月的平均停留时间则比五月多了十五分钟。场馆接待压力不能只看闸机计数。",
     "从第一站看观展动线", "每位观众只归入最先进入的展厅。工坊首访人数较少，可能与场次和预约容量有关，不能直接推断吸引力较弱。",
     "下月在运河展厅增设一条短路线，保留原来的完整讲解。分时记录两条路线的排队时长和展后问卷，判断是否需要增加导览场次。"),
    ("harbor", "远浦港集装箱周转分析", "#375e83", "吞吐量", "标箱", "按期放行率", "%", "平均堆存", "天",
     [42000,39000,45500,47000,48100,51200], [89,87,91,90,93,95], [5.4,6.1,5.2,4.9,4.6,4.2],
     "作业区", "北港 东堤 南湾 内河港", "集疏运方式", "公路 铁路 水水中转",
     "吞吐量突破五万标箱，堆存时间继续缩短", "二月是周转最慢的月份。此后四个月吞吐量连续上行，平均堆存天数逐月下降。",
     "箱量与泊位效率的区别", "作业区按装卸作业归属，集疏运方式按离港环节归类。两个维度描述同一批箱量，不能相加。吞吐量也不能代替单位泊位作业效率。",
     "对北港试行错峰提箱，单列冷藏箱和普通箱的出场等待。若公路出口的夜间空闲仍高，再小范围增加预约名额。"),
    ("shop", "松野户外零售经营月报", "#317661", "净销售额", "万元", "复购率", "%", "客单价", "元",
     [128,96,145,171,218,193], [21,18,23,26,24,29], [342,318,369,388,421,395],
     "商品系列", "徒步装备 露营家具 越野跑鞋 防晒配件", "成交渠道", "直营门店 自营商城 经销商",
     "大促退潮后，老客贡献值得细看", "六月销售额和客单价都从五月回落，复购率却升到半年最高。降价是否必要，要看老客买了什么。",
     "销售额并不等于毛利", "徒步装备贡献最多，但折扣和退货都会影响利润。复购率按当月购买者去重，无法直接与订单金额相乘估算老客销售额。",
     "先向五月购入徒步装备的老客试推配件组合，保留一组不触达的顾客作对照。结算时同时核对新增毛利和退货率。"),
    ("care", "青禾社区助餐服务评估", "#a35943", "供餐量", "份", "按时送达率", "%", "餐食剩余率", "%",
     [8020,7340,8520,9160,9820,10800], [93,92,94,95,97,96], [8.1,9.2,7.4,6.5,5.1,4.8],
     "供餐站", "梧桐里 青石巷 河畔苑 松涛路", "服务方式", "堂食 送餐上门 自提",
     "供餐突破一万份，剩余率首次低于 5%", "六月供餐继续增长，剩余率降至 4.8%。配送准时率较五月小幅回落，扩大量的同时要把送餐稳定性单独跟踪。",
     "不能从份数推断服务人数", "一位居民可能连续多日用餐。供餐站和服务方式记录的是份数，送达率只衡量送餐上门的订单，不能把堂食纳入其分母。",
     "午餐高峰优先安排行动不便居民的配送，晚餐按前一日预订量分批备餐。每周复盘迟到路线和剩余菜品，避免简单缩减所有站点的备餐。"),
    ("cloud", "云帆开发者平台用量报告", "#34688e", "接口调用", "万次", "请求成功率", "%", "P95 延迟", "毫秒",
     [640,720,810,780,925,1160], [99.5,99.4,99.2,99.6,99.3,98.7], [182,198,226,178,215,307],
     "接口族", "文档检索 数据同步 图片处理 消息推送", "调用入口", "服务端 SDK 网页端 移动端",
     "调用量放大，尾部延迟越过三百毫秒", "四月延迟曾回落至半年最低，六月则伴随请求量抬升而反弹。成功率同步走低，值得先检查重试流量。",
     "平均值会掩盖长尾", "P95 表示约九成五的请求在该时长内完成。各接口的 P95 不能直接相加，调用量较大的接口也未必是最慢的接口。",
     "先对文档检索按缓存命中与否拆分耗时，再把首次请求和重试分开。选择一个非高峰时段做小流量验证，以成功率和 P95 同时恢复作为放量条件。"),
    ("orchard", "澄江果园采后损耗复盘", "#80733e", "入库量", "吨", "一级果率", "%", "运输损耗率", "%",
     [62,76,113,158,205,214], [74,77,81,83,78,86], [6.8,6.1,5.3,4.7,6.2,3.9],
     "产区", "北坡 河谷 东岭 南麓", "品种", "青梨 黄桃 早熟苹果",
     "入库增速放缓，一级果率回升", "五月运输损耗反弹，六月则回落到 4% 以内。一级果率也有所改善，下一步应对照果品成熟度和冷链记录。",
     "同一吨果品有两种归属", "产区和品种都按入库净重统计。一级果率按分选后的合格重量核算，运输损耗率以发车重量为分母，两个比率不能直接相减。",
     "从北坡和河谷各抽取同品种、同成熟度的批次，成对比较预冷时间和运输温度。先明确损耗发生在哪一段，再决定是否增加冷藏车。"),
    ("stage", "白鹭剧院演出季票务观察", "#9c5361", "售票量", "张", "上座率", "%", "平均票价", "元",
     [3120,4250,3610,5290,5680,4820], [68,82,73,85,79,88], [158,186,167,193,172,205],
     "演出类型", "话剧 音乐会 舞剧 儿童剧", "售票渠道", "剧院直售 票务平台 团体购票",
     "六月售票少了，上座率反而更高", "五月售出票数最多，六月平均票价和上座率同时走高。场次数、可售座席和票档结构都可能改变这一关系。",
     "满座与票房是两件事", "上座率按可售座席加权计算。剧种按主节目归类，联票按实际座席拆分。不能因为某类演出售票少，就认定观众不感兴趣。",
     "下季选两场规模接近的话剧，分别测试早鸟票和会员预售。开演前七天比较售出进度，演出后再看实际到场与净票房。"),
]


def distribute(total, weights):
    counts = [round(total * w / sum(weights)) for w in weights]
    counts[-1] += total - sum(counts)
    return counts


def build(story, index):
    (slug, title, color, measure, unit, quality, qunit, cost, cunit, volume, rates, costs,
     dim, groups, channel, paths, headline, lead, caution, reasoning, action) = story
    name = "mock_story_" + slug
    months = [f"2026-{i:02d}" for i in range(1, 7)]
    labels, segments = groups.split(), paths.split()
    total, previous = volume[-1], volume[-2]
    shares = [33+index, 31-index, 21, 15]
    split = distribute(total, shares)
    mix = distribute(total, [46+index, 34-index, 20] if len(segments)==3 else [32, 19, 35, 14])
    goals = [round(n*f) for n,f in zip(split,[.92,1.09,.97,1.18])]
    metrics = []

    def series(key, names, values, targets=None):
        metrics.append(dict(id=slug+"_"+key,module="target_attainment",group_field="group",
                            actual_field="actual",target_field="target",direction="lower",agg="sum",
                            rows=[dict(group=g,actual=a,target=t) for g,a,t in zip(names,values,targets or [None]*len(values),strict=True)]))

    series("volume",months,volume)
    series("quality",months,rates)
    series("cost",months,costs)
    series("split",labels,split,goals)
    series("mix",segments,mix)
    series("weeks",["1–7 日","8–14 日","15–21 日","22–28 日","29–30 日"],
           distribute(total,[21-index%3,22+index%4,27-index%4,23+index%3,7]))

    def text(body):
        return dict(type="text",text=body)

    def row(*blocks,ratios=None):
        return dict(type="row",ratios=ratios or [1]*len(blocks),blocks=list(blocks))

    def chart(key,kind,label,value="actual"):
        return dict(type="chart",metric=slug+"_"+key,rows="rows",label="group",value=value,chart_type=kind,title=label)

    def kpi(key,label,suffix):
        return dict(type="kpi",title=label,metric=slug+"_"+key,rows="rows",period="group",value="actual",
                    unit=suffix,current=months[-1],baseline=months[-2],trend=False,direction="higher" if key!="cost" or slug in ("museum","shop","stage") else "lower")

    def table():
        return dict(type="table", metric=slug+"_split", rows="rows", title=f"六月{dim}核对表（{unit}）",
                    columns=[dict(key="group", label=dim), dict(key="actual", label="实际",format="float"),
                             dict(key="target",label="计划",format="float"),dict(key="gap",label="待补",format="float")])

    def delta(values, suffix):
        diff=values[-1]-values[-2]
        return f"{'增加' if diff>0 else '减少'} {abs(diff):.2f}".rstrip("0").rstrip(".")+suffix

    sections = {}
    chapters = []

    def chapter(key, label, items):
        descriptors=[]
        for sid,title,blocks in items:
            sections[sid]={"blocks":blocks}
            ids = list(dict.fromkeys(b["metric"] for block in blocks for b in block.get("blocks",[block]) if "metric" in b))
            descriptors.append(dict(id=sid, title=title,renderer="table_section",metrics=ids))
        chapters.append(dict(id=key, title=label,number=len(chapters)+1,sections=descriptors))

    peak=volume.index(max(volume))+1
    change=(total/previous-1)*100
    first=max(range(len(mix)),key=mix.__getitem__)
    growth="增长" if change>=0 else "下降"
    gap=sum(max(0,t-v) for t,v in zip(goals,split))
    chapter("opening","经营要点" if slug in ("cloud","shop","stage","harbor") else "本期观察",[
        ("summary",headline,[
            text(f"2026 年 6 月，{measure}为 {total:,} {unit}，较五月{growth} {abs(change):.1f}%。{lead}"),
            row(kpi("volume",measure,unit),kpi("quality",quality,qunit),kpi("cost",cost,cunit)),
            chart("volume",["area","line","bar"][index%3],f"上半年{measure}（{unit}）"),
            text(f"前六个月合计 {sum(volume):,} {unit}。{peak} 月达到 {max(volume):,} {unit}，六月占半年总量的 {total/sum(volume):.1%}。"),
            text("阅读说明：本报告使用脚本生成的虚构数据。月度序列覆盖一至六月，分类图与计划对照只统计六月。"),
        ]),
        ("balance","量的变化与服务表现" if slug not in ("orchard","wind","shop") else "规模之外的两条曲线",[
            text(f"与五月相比，{quality}{delta(rates,' 个百分点')}，{cost}{delta(costs,' 个百分点' if cunit=='%' else ' '+cunit)}。{quality}在 {rates.index(max(rates))+1} 月最高，达到 {max(rates)}%。"),
            row(chart("quality","line",f"{quality}（%）"),chart("cost","bar",f"{cost}（{cunit}）")),
            text(caution+"。"+reasoning),
        ]),
    ])
    chapter("structure","结构与节奏",[
        ("mix",f"{labels[0]}与{labels[1]}贡献了多少",[
            text(f"六月，{labels[0]}和{labels[1]}合计 {sum(split[:2]):,} {unit}，占总量的 {sum(split[:2])/total:.1%}。其中，{labels[0]}比{labels[1]}多 {split[0]-split[1]:,} {unit}。"),
            row(chart("split","bar",f"按{dim}比较（{unit}）"),chart("mix","pie",f"按{channel}看构成")),
            text(f"换一个角度看，{segments[first]}占 {mix[first]/total:.1%}，对应 {mix[first]:,} {unit}。左右两幅图都完整覆盖六月，合计应分别等于 {total:,} {unit}。"),
        ]),
        ("rhythm","六月哪一段最忙",[
            text(f"将六月按七天一段拆开，前四段可以直接比较总量。最后一段只有两天，柱子较短并不意味着需求突然下降。"),
            row(chart("weeks","bar",f"六月分段{measure}（{unit}）"),
                text(f"15 至 21 日共 {metrics[-1]['rows'][2]['actual']:,} {unit}。月末两天日均 {metrics[-1]['rows'][-1]['actual']/2:,.1f} {unit}，全月日均 {total/30:,.1f} {unit}。按全月日均折算，两天的参考量为 {total/15:,.1f} {unit}。"),ratios=[3,2]),
            text(f"复核时还要留意周末、假期和集中活动。按自然日平均只能消除天数差异，不能排除这些因素。"),
        ]),
    ])
    chapter("actions","计划与行动",[
        ("targets",f"整体进度与{dim}缺口",[
            text(f"六月{measure}计划为 {sum(goals):,} {unit}，实际完成 {total/sum(goals):.1%}。逐项核对时，超额部分不能自动抵消其他{dim}的缺口。"),
            row(chart("split","bar",f"六月实绩（{unit}）"),chart("split","bar",f"六月计划（{unit}）","target")),
            text(f"{labels[1]}和{labels[3]}尚未达到计划，两项合计还差 {gap:,} {unit}。下表的待补按每项单独计算，达到计划即记为零。"),
            table(),
            text("下期安排。"+action),
        ]),
    ])
    title=title+"（虚构）"
    outputs={fmt:[dict(key=fmt,filename=name+"."+suffix)] for fmt,suffix in (("markdown","md"),("html","html"),("docx","docx"))}
    return name,dict(
        data=dict(adapter="excel",target_month="2026-06",date_field="date",month_field="month",required_fields=[]),
        metrics=dict(metrics=metrics),
        report=dict(title=title,heading_titles="plain-v1",outputs=outputs,chapters=chapters),
        render=dict(theme=dict(name=name,primary_color=color,publication=["journal","business","paper"][index%3]),
                    docx=dict(numbering=dict(enabled=True,by_chapter=True),table=dict(width="full")),
                    content_templates=dict(report_title=title,sections=sections)))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--replace",action="store_true")
    args=parser.parse_args()
    signatures={}
    covers={}
    for i,story in enumerate(STORIES):
        name,parts=build(story,i)
        values=story[9]
        points=" ".join(f"{4+j*18},{30-round(24*(v-min(values))/(max(values)-min(values)))}" for j,v in enumerate(values))
        covers[name]=dict(title=parts["report"]["title"],line=points,color=story[2],headline=story[16])
        path=ROOT/"profiles"/name
        path.mkdir(exist_ok=True)
        for key,part in parts.items():
            dest=path/(key+".yaml")
            content=yaml.safe_dump(part,allow_unicode=True,sort_keys=False,width=140)
            if dest.exists() and dest.read_text(encoding="utf-8")!=content and not args.replace:
                raise SystemExit(f"{name} 已修改，确认需要重建后加 --replace")
            dest.write_text(content,encoding="utf-8",newline="\n")
        signatures[name]=sha256(json.dumps(parts["metrics"]["metrics"],sort_keys=True).encode()).hexdigest()
    catalog=ROOT/"web/src/storyCatalog.ts"
    catalog.write_text('export const covers: Record<string, {title: string; line: string; color: string; headline: string}> = '+json.dumps(covers,ensure_ascii=False,indent=2)+';'+chr(10), encoding="utf-8", newline=chr(10))
    manifest=ROOT/"src/terminator/api/story_signatures.py"
    manifest.write_text("SIGNATURES = "+json.dumps(signatures,indent=4)+"\n",encoding="utf-8",newline="\n")


if __name__=="__main__":
    main()
