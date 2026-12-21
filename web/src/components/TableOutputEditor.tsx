import { hasLedgerRoute } from "../blockTransfer";
import { useEffect, useState, type ComponentType, type ReactNode } from "react";
import { Button, Checkbox, Input, InputNumber, Modal, Radio, Select } from "antd";
import { fetchOpeningLedgers, type Ledger } from "../api";
import { rowChildrenOf } from "../blockRows";
import { isRow } from "../chartData";
import { joinRankLayout } from "../tableRankWindow";
import type { Block } from "../types";

export type TableOutputContext = { profile: string; ledgers?: Ledger[]; blocks: Block[] };
export type TablePropertyField = ComponentType<{ label: string; children: ReactNode }>;
type Common = {
  block: Block;
  Field: TablePropertyField;
  update: (patch: Record<string, unknown>) => void;
};
type DisplayProps = Common & {
  columns: {key: string; label?: unknown}[];
  provinceMetrics: {id: string; title?: string}[];
};
type LedgerProps = Common & { context: TableOutputContext };

export function TableOutputEditor({ context: { profile, ledgers, blocks }, block, update, Field }: LedgerProps) {
  const cfg = block.config;
  const [saved, setSaved] = useState<Ledger[]>();
  const [failed, setFailed] = useState(false);
  const [name, setName] = useState<string>();
  useEffect(() => {
    if (ledgers) return;
    let active = true;
    setSaved(undefined);
    setFailed(false);
    fetchOpeningLedgers(profile).then(result => { if (active) setSaved(result.ledgers); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [profile, ledgers]);
  const routed = blocks.flatMap(b => b.type === "row" ? rowChildrenOf(b) : [b])
    .filter(b => hasLedgerRoute(b.config));
  const exclusiveNames = new Set(routed.filter(b => !!b.config.cross_ledger || !!b.config.delivery_mode)
    .map(b => String(b.config.ledger_sheet || "").toLowerCase()));
  const names = new Set([
    ...(ledgers ?? saved ?? []).flatMap(l => l.sheets.map(s => s.sheetName.trim() || l.key)),
    ...routed.map(b => String(b.config.ledger_sheet || "")),
  ].filter(Boolean));
  const own = String(cfg.ledger_sheet || "");
  const proposed = name?.trim() || "";
  const exists = (s: string) => [...names].some(n => n.toLowerCase() === s.toLowerCase());
  const error = !proposed ? "请输入工作表名" : /[\\/?*:[\]]|^'|'$/.test(proposed) || proposed.length > 31
    ? "请使用有效的 Excel 工作表名（最多 31 字符）" : exists(proposed) ? "已存在，请从下拉列表选择" : "";
  const route = (sheet: string) => update({ledger_only: true, ledger_sheet: sheet, ledger_append: true});
  return <>
    <Field label="输出位置"><Checkbox disabled={!cfg.ledger_only && (!block.metric || !(ledgers || saved) || cfg.table_rank_window != null)} checked={!!cfg.ledger_only}
      onChange={e => {
        if (!e.target.checked) return update({ledger_only:false});
        if (own) return route(own);
        const stem = String(cfg.title || block.metric || "明细").replace(/[\\/?*:[\]']/g, "").trim().slice(0,26) || "明细";
        let sheet = stem;
        for (let i=2; exists(sheet); i++) sheet = stem + i;
        route(sheet);
      }}>只在 Excel 台账中展示</Checkbox></Field>
    {!!cfg.ledger_only && <>
      <Field label="工作表"><div className="ins-table-actions">
        <Select size="small" aria-label="目标工作表" placeholder="选择工作表" value={own || undefined}
          style={{flex:1,minWidth:0}} options={[...names].map(value => exclusiveNames.has(value.toLowerCase())
            ? {value,label:value+"（独占工作表）",disabled:true} : {value,label:value})} onChange={route}/>
        <Button size="small" onClick={()=>setName("")}>新建工作表</Button>
      </div></Field>
      <p className="ins-hint ins-table-hint">按表格展示条数写入。需要完整明细请选择“不限”。已有工作表在底部追加，不覆盖原内容。</p>
      <Modal title="新建工作表" open={name !== undefined} onCancel={()=>setName(undefined)}
        okText="创建" okButtonProps={{disabled:!!error}} onOk={()=>{if (!error) {route(proposed);setName(undefined);}}}>
        <Input aria-label="新工作表名" value={name} onChange={e=>setName(e.target.value)}/>
        {error && <div className="muted">{error}</div>}
      </Modal>
    </>}
    {cfg.table_rank_window != null && <p className="ins-hint ins-table-hint">排名区间保留在正文。Excel 请另绑同一指标和结果集，独立设置完整范围。</p>}
    <p className="ins-hint ins-table-hint">勾选后不占正文篇幅。本文有 {routed.filter(b => b.config.ledger_only).length} 张表只进台账。</p>
    {failed && !ledgers && <p className="ins-hint ins-table-hint" role="alert">未能读取台账，请重新选择表格后重试。</p>}
  </>;
}

export function CrossLedgerOutputEditor({ context: { profile, ledgers, blocks }, block, update, Field }: LedgerProps) {
  const cfg = block.config;
  const [saved, setSaved] = useState<Ledger[]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (ledgers) return;
    let active = true;
    setSaved(undefined);
    setFailed(false);
    fetchOpeningLedgers(profile).then(result => { if (active) setSaved(result.ledgers); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [profile, ledgers]);
  const route = isRow(cfg.cross_ledger) ? cfg.cross_ledger : {};
  const mode = route.mode === "both" ? "both" : cfg.ledger_only ? "ledger" : "body";
  const own = String(cfg.ledger_sheet || "");
  const names = new Set([
    ...(ledgers ?? saved ?? []).flatMap(l => l.sheets.map(s => s.sheetName.trim() || l.key)),
    ...blocks.flatMap(b => b.type === "row" ? rowChildrenOf(b) : [b])
      .filter(b => b !== block && hasLedgerRoute(b.config))
      .map(b => String(b.config.ledger_sheet || "")),
  ].filter(Boolean).map(s => Array.from(s).slice(0, 31).join("").toLowerCase()));
  const taken = (name: string) => names.has(name.toLowerCase());
  const valid = (name: string) => name && name === name.trim() && name.length <= 31
    && !/[\\/?*:[\]\u0000-\u001f]|^'|'$|^目录\d*$| \(续\d+\)$/u.test(name);
  const nameError = !valid(own) ? "请输入有效的 Excel 工作表名（最多 31 字符）" : taken(own) ? "工作表重名，不会覆盖或追加" : "";
  const labelFields = [
    ["outer", "父组列名", cfg.outer_label || "名称"], ["inner", "子组列名", cfg.sub_label || "子项"],
    ["count", "数量列名", cfg.count_label || "数量"], ["share", "占比列名", cfg.share_label || "组内占比（%）"],
  ] as const;
  const labels = isRow(route.labels) ? route.labels : {};
  const saveRoute = (patch: Record<string, unknown>) => update({ cross_ledger: { ...route, ...patch } });
  const limit = typeof route.limit === "number" ? route.limit : null;
  const child = String(cfg.sub_name || "by_value");
  const rawOuter = block.data?.buckets;
  const parentMeta = block.data?.nested_bucket_coverage;
  const status = block.sample || !Array.isArray(rawOuter) ? "尚未取得真实分组，保存不会自动取数" : (() => {
    const meta = [parentMeta, ...rawOuter.map(b => isRow(b) ? b[child] : undefined)];
    if (meta.some(m => isRow(m) && ["sum_other_doc_count", "doc_count_error_upper_bound"]
      .some(key => typeof m[key] === "number" && m[key] !== 0))) return "上游分组已截断或有计数误差，仅能写出实际返回组合";
    if (meta.some(m => !isRow(m) || typeof m.sum_other_doc_count !== "number"
      || typeof m.doc_count_error_upper_bound !== "number")) return "上游覆盖未知，不代表业务全量";
    return "上游未声明父子桶截断；仍受本次统计口径和入组键限制";
  })();
  return <>
    <Field label="输出位置">
      <Radio.Group aria-label="长交叉表输出位置" value={mode} disabled={!block.metric || !(ledgers || saved)}
        onChange={e => {
          const next = e.target.value;
          if (next === "body") return update({ cross_ledger: undefined, ledger_only: false, ledger_sheet: undefined });
          let name = own;
          if (!valid(name) || taken(name)) {
            const stem = String(cfg.title || block.metric || "交叉明细").replace(/[\\/?*:[\]'\u0000-\u001f]/gu,"").trim().slice(0, 22) || "交叉明细";
            name = stem;
            for (let i = 2; !valid(name) || taken(name); i++) name = stem + "表" + i;
          }
          update({cross_ledger: {...route, mode: next}, ledger_sheet: name, ledger_only: next === "ledger", ledger_append: false});
        }}>
        <Radio value="body">仅正文</Radio>
        <Radio value="both">正文和 Excel</Radio>
        <Radio value="ledger">仅 Excel</Radio>
      </Radio.Group>
    </Field>
    {!!route.mode && <>
      <Field label="目标工作表">
        <Input aria-label="长交叉台账工作表名" size="small" maxLength={31} value={own}
          onChange={e => update({ledger_sheet: e.target.value})} status={nameError ? "error" : undefined}/>
      </Field>
      {nameError && <p role="alert" className="ins-hint">{nameError}</p>}
      <Field label="台账范围">
        <div className="ins-table-actions">
          <InputNumber aria-label="长交叉台账前 N 行" size="small" min={1} max={1048575} precision={0}
            value={limit} onChange={n => saveRoute({limit: n})} placeholder="全部返回行" />
        </div>
      </Field>
      {labelFields.map(([key, label, fallback]) => <Field key={key} label={label}>
        <Input aria-label={label} size="small" maxLength={80} placeholder={String(fallback)}
          value={String(labels[key] ?? "")} onChange={e => {
            const next = {...labels};
            if (e.target.value.trim()) next[key] = e.target.value;
            else delete next[key];
            saveRoute({labels: next});
          }}/>
      </Field>)}
      <Field label="数量单位">
        <Input aria-label="长交叉台账数量单位" size="small" maxLength={20} value={String(route.unit || "")}
          onChange={e => saveRoute({unit:e.target.value})}/>
      </Field>
      <p className="ins-hint">Excel 从已绑定的父组与子组「{child}」逐行展开，不沿用正文前 N。已有同名表不会写入。</p>
      <p className="ins-hint" role="status">{status}</p>
      <p className="ins-hint">若正文还引用这张表的编号，请先明确改成工作表名称，或保留「正文和 Excel」。</p>
    </>}
    {failed && !ledgers && <p className="ins-hint" role="alert">台账名称未读取，请重新打开属性重试。</p>}
  </>;
}

export function TableDisplayEditor({ block, columns, provinceMetrics, update, Field }: DisplayProps) {
  const cfg = block.config;
  const order = isRow(cfg.table_order) ? cfg.table_order : {};
  const mode = isRow(cfg.table_view) ? cfg.table_view.mode : undefined;
  const grouped = mode === "groups";
  const limit = Number(cfg.limit ?? (block.data?.pivotSeries ? 2000 : 200));
  const unlimited = !!cfg.limit_unbounded;
  const province = isRow(cfg.province_column) ? cfg.province_column : {};
  const side = isRow(block.data?._province_lookup) ? block.data._province_lookup : {};
  const types = [...new Set([...columns.map(c => c.key), ...Object.keys((Array.isArray(block.data?.rows) ? block.data.rows[0] : undefined) ?? {})])];
  const provinceOptions = types.map(key => ({value:key,label:String(columns.find(c => c.key === key)?.label || key)}));
  const setProvince = (patch: Record<string, unknown>) => update({province_column:{...province,...patch}});
  const window = isRow(cfg.table_rank_window) ? cfg.table_rank_window : null;
  const rawRows = block.data?.[String(cfg.rows || "")];
  const sourceColumns = block.data?.columns;
  const join = cfg.rows === "rows" ? joinRankLayout(block.data?._join_view) : null;
  const joinKeys = Array.isArray(join?.keys) ? join.keys : [];
  const joinMeasures = Array.isArray(join?.measures) ? join.measures : [];
  const joinCanRank = !join || joinKeys.length === 1 && joinMeasures.includes(order.key);
  const choices = [...new Set(join ? joinKeys.length === 1 ? joinKeys : [] : [
    ...columns.map(c => c.key),
    ...(Array.isArray(sourceColumns) ? sourceColumns.flatMap(c => isRow(c) && typeof c.key === "string" ? [c.key] : []) : []),
    ...(Array.isArray(rawRows) ? rawRows.slice(0, 20).flatMap(row => isRow(row) ? Object.keys(row) : []) : []),
    ...(window?.identity ? [String(window.identity)] : []),
  ])].filter(key => key !== order.key && /^[A-Za-z_][A-Za-z0-9_-]*$/.test(key))
    .map(value => ({value,label:String(columns.find(c=>c.key===value)?.label || value)}));
  const canChooseWindow = !!cfg.rows && !!order.key && joinCanRank && !grouped && !mode && !cfg.ledger_only && !cfg.province_column
    && !cfg.business_rank && !cfg.business_sample_id && !(Array.isArray(cfg.detail_fields) && cfg.detail_fields.length)
    && !block.data?.pivotSeries && !block.data?.calendarSeries && !block.data?.scopeSeries;
  const editWindow = (patch: Record<string,unknown>) => update({table_rank_window:{...window,...patch}});
  return <>
    {!window && <Field label="展示条数">
      <div className="ins-table-actions">
        <InputNumber aria-label="表格展示条数" size="small" min={1} precision={0} disabled={unlimited}
          value={unlimited ? null : limit} onChange={n => { if (n && n >= 1) update({limit:n}); }}/>
        <Checkbox checked={unlimited} onChange={e => update({limit_unbounded:e.target.checked})}>不限</Checkbox>
      </div>
    </Field>}
    {!grouped && <>
      <Field label="排序列">
        <Select size="small" aria-label="表格排序列" style={{width:"100%"}} value={String(order.key || "")}
          options={[{value:"", label:"默认顺序"}, ...columns.map(c => ({value:c.key, label:String(c.label || c.key)}))]}
          onChange={key => update({table_order:key ? {key, direction:order.direction || "desc"} : undefined})}/>
      </Field>
      <Field label="排序方向">
        <Select size="small" aria-label="表格排序方向" style={{width:"100%"}} value={String(order.direction || "desc")}
          disabled={!order.key} options={[{label:"降序",value:"desc"},{label:"升序",value:"asc"}]}
          onChange={direction => update({table_order:{...order,direction}})}/>
      </Field>
      <Field label="表下说明">
        <Checkbox disabled={!!window} checked={!!window || cfg.show_limit_note !== false} onChange={e => update({show_limit_note:e.target.checked})}>
          截断时在表下说明条数和顺序
        </Checkbox>
      </Field>
    </>}
    {grouped && <p className="ins-hint ins-table-hint">仅限制明细行，组内排序和小计按表格展示设置。</p>}
    {!mode && <Field label="正文排名区间">
      <Checkbox checked={!!window} disabled={!window && !canChooseWindow} onChange={e => update({
        table_rank_window:e.target.checked ? {start:1,stop:null,ties:"position",identity:joinKeys[0] ?? ""} : undefined
      })}>只显示排名区间</Checkbox>
    </Field>}
    {join && !joinCanRank && <p className="ins-hint">{joinKeys.length !== 1 ?
      "此关联使用多列身份；排名区间不能省略父键，请改用完整单一编号的上游。" :
      "选择该关联公开的数值排序列后才能配置排名区间。"}</p>}
    {!join && !mode && !window && !canChooseWindow && !cfg.ledger_only &&
      <p className="ins-hint">先选明确结果集和数值排序列。分组小计、跨期明细与下钻不使用排名区间。</p>}
    {window && <>
      <Field label="区间首位"><InputNumber aria-label="排名区间首位" size="small" min={1} max={100000} precision={0}
        value={Number(window.start)} onChange={start=>editWindow({start:start ?? 1})}/></Field>
      <Field label="区间末位"><InputNumber aria-label="排名区间末位" size="small" min={1} max={100000} precision={0}
        placeholder="留空表示末位" value={typeof window.stop === "number" ? window.stop : null}
        onChange={stop=>editWindow({stop})}/></Field>
      <Field label="稳定对象键"><Select aria-label="排名稳定对象键" placeholder="选择一对象一行的唯一列"
        size="small" value={typeof window.identity === "string" && window.identity ? window.identity : undefined}
        options={choices} onChange={identity=>editWindow({identity})}/></Field>
      <Field label="同分规则"><Select aria-label="排名同分规则" size="small" value={String(window.ties)}
        options={[{value:"position",label:"按位置分段 · 同分按对象键"},
          {value:"competition",label:"按名次分段 · 并列不拆，后续跳号"}]}
        onChange={ties=>editWindow({ties})}/></Field>
      <p className="ins-hint">只生成独立正文表，不是续表。必须是一对象一行的完整结果；上游截断、同键重复不排位。</p>
    </>}

    {!window && !mode && !block.data?.pivotSeries && (provinceMetrics.length > 0 || !!province.metric) && <>
      <Field label="主要省份">
        <Select size="small" aria-label="主要省份来源" style={{width:"100%"}} placeholder="添加主要省份列"
          allowClear options={provinceMetrics.map(m=>({value:m.id,label:m.title || m.id}))}
          value={typeof province.metric === "string" ? province.metric : undefined}
          onChange={metric => update({province_column: metric ? {metric, child: types.includes("level2") ? "level2"
            : types.includes("group") ? "group" : "key", parent: types.includes("level1") ? "level1" : "", top:3} : undefined})}/>
      </Field>
      {!!province.metric && <>
        <Field label="二级分类">
          <Select size="small" style={{width:"100%"}} aria-label="二级分类对应列" options={provinceOptions}
            value={String(province.child || "")} onChange={child=>setProvince({child})}/>
        </Field>
        <Field label="上级分类">
          <Select size="small" style={{width:"100%"}} aria-label="上级分类对应列" options={[{value:"",label:"不使用上级分类"},...provinceOptions]}
            value={String(province.parent || "")} onChange={parent=>setProvince({parent})}/>
        </Field>
        <Field label="省份个数">
          <Select size="small" style={{width:"100%"}} aria-label="主要省份个数" options={[{value:3,label:"TOP3"},{value:5,label:"TOP5"}]}
            value={province.top === 5 ? 5 : 3} onChange={top=>setProvince({top})}/>
        </Field>
        <p className="ins-hint ins-table-hint">{String(side.metric !== province.metric ? "新设来源后保存并获取真实数据；已取数时可即时切换 TOP3/5。"
          : side.status || "仅使用同范围同分类的实际结果，不另生成表。")}</p>
      </>}
    </>}
  </>;
}
