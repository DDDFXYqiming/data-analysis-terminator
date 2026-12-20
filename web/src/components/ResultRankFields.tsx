import { useMemo, useState } from "react";
import { Button, Select } from "antd";
import { humanError, previewMetric } from "../api";
import { composableSets, sourceReason, type ComposableSet } from "../projectionInput";
import type { ModuleSchema } from "../types";

type Draft = Record<string, unknown>;
type Definitions = Record<string, Draft>;
const str = (value: unknown) => typeof value === "string" ? value : "";
const strs = (value: unknown) => Array.isArray(value) ? value.filter((key): key is string => typeof key === "string") : [];
const values = (keys: string[]) => keys.map(key => ({ value: key, label: key }));

export function useCompleteRows(profile: string, local: boolean, defs: Definitions, modules: ModuleSchema[], owner: string) {
  const schemas = useMemo(() => new Map(modules.map(item => [item.name, item])), [modules]);
  const [sets, setSets] = useState<ComposableSet[]>([]);
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(false);
  const reset = () => { setSets([]); setNote(""); };
  const options = Object.entries(defs).map(([key, def]) => ({
    value: key, label: str(def.title) || key,
    disabled: !!sourceReason(key, owner, defs, schemas, local, new Set(), true)
  }));
  const load = async (source: string) => {
    setLoading(true); reset();
    try {
      const response = await previewMetric(profile, {...defs[source], id: source});
      const data = response.data as Draft | undefined;
      if (response.mock || response.error || response.requiresLLM || !data) {
        setNote("未能读取真实上游：" + humanError(response.error || response.reason || "请确认来源"));
        return [];
      }
      const available = composableSets(data, response.result_schema).filter(item => item.coverage === "complete");
      setSets(available);
      if (!available.length) setNote("上游没有声明且可确认完整的公开行集");
      return available;
    } catch (error) {
      setNote("读取上游失败：" + humanError(error));
      return [];
    } finally {
      setLoading(false);
    }
  };
  return { options, sets, note, loading, load, reset };
}


export function ResultRankFields({profile, local, defs, modules, owner, draft, busy, onChange}: {
  profile: string; local: boolean; defs: Definitions; modules: ModuleSchema[]; owner: string; draft: Draft;
  busy: boolean; onChange: (next: Draft) => void;
}) {
  const [source, setSource] = useState(str(draft.source_id));
  const [rows, setRows] = useState("");
  const [object, setObject] = useState("");
  const [groups, setGroups] = useState<string[]>([]);
  const [value, setValue] = useState("");
  const [periodKey, setPeriodKey] = useState("");
  const [month, setMonth] = useState("");
  const { options, sets, note, loading, load, reset } = useCompleteRows(profile, local, defs, modules, owner);
  const selected = sets.find(item => item.key === rows);
  const grain = selected?.columns.filter(column => column.group).map(column => column.key) ?? [];
  const own = groups.includes(object);
  const monthReady = !periodKey ? !month : groups.includes(periodKey) && /^[0-9]{4}-(0[1-9]|1[0-2])$/.test(month);
  const completeKey = grain.includes(object) && !own && groups.length + 1 === grain.length &&
    groups.every(key => grain.includes(key));
  const numeric = selected?.columns.filter(column => !column.group && ["number", "integer"].includes(column.type)) ?? [];
  const locked = busy || loading;
  const choose = (next: ComposableSet | undefined, useSaved = false) => {
    setRows(next?.key ?? "");
    setObject(useSaved && next?.keys.includes(str(draft.rank_result_object)) ? str(draft.rank_result_object) : "");
    setGroups(useSaved ? strs(draft.rank_result_groups).filter(key => next?.keys.includes(key)) : []);
    setValue(useSaved && next?.numeric.includes(str(draft.rank_result_value)) ? str(draft.rank_result_value) : "");
    setPeriodKey(useSaved ? str(draft.rank_result_period_key) : "");
    setMonth(useSaved ? str(draft.rank_result_month) : "");
  };
  const read = async () => {
    const available = await load(source);
    const saved = source === draft.source_id && available.find(item => item.key === draft.rank_result_rows);
    choose(saved || available[0], !!saved);
  };
  return <fieldset className="measure-options" disabled={locked}>
    <legend>用已保存结果排名</legend>
    <p className="metric-note">选择一份完整结果。分组键与对象键合起来保留原来的一行一键，不再聚合或查询原始数据。</p>
    {!!draft.source_id && <p role="status">当前绑定：{str(draft.source_id)} · {str(draft.rank_result_rows)} ·
      {strs(draft.rank_result_groups).join("、") || "全部"} · {str(draft.rank_result_object)} · {str(draft.rank_result_value)} {str(draft.rank_result_month)}</p>}
    <label>上游指标<Select aria-label="排名上游指标" style={{width:"100%"}} value={source || undefined}
      options={options} disabled={locked} onChange={key => {setSource(key); reset(); choose(undefined);}} /></label>
    <Button size="small" disabled={locked || !options.some(o => o.value === source && !o.disabled)}
      loading={loading} onClick={read}>读取完整排名行集</Button>
    {note && <p role="status">{note}</p>}
    {selected && <>
      <label>上游行集<Select aria-label="排名上游行集" style={{width:"100%"}} value={rows}
        disabled={locked} options={values(sets.map(item => item.key))}
        onChange={key => choose(sets.find(item => item.key === key))} /></label>
      <label>对象键<Select aria-label="排名对象键" style={{width:"100%"}} value={object || undefined}
        disabled={locked} options={values(grain)} onChange={key => {setObject(key); setGroups(groups.filter(g => g !== key));}} /></label>
      <label>组内分组<Select aria-label="排名分组键" mode="multiple" style={{width:"100%"}} value={groups}
        disabled={locked} options={values(grain.filter(key => key !== object))} onChange={setGroups} /></label>
      <label>排名数值<Select aria-label="排名数值列" style={{width:"100%"}} value={value || undefined}
        disabled={locked} options={numeric.map(column => ({ value: column.key, label: column.key + (column.unit ? "（"+column.unit+"）" : "") }))}
        onChange={setValue} /></label>
      <label>单独取一期（可选）<Select aria-label="排名账期键" style={{width:"100%"}} value={periodKey || undefined}
        allowClear disabled={locked} options={values(groups)} onChange={key => {setPeriodKey(key || ""); if (!key) setMonth("");}} /></label>
      {periodKey && <label>账期<input type="month" aria-label="排名指定账期" value={month}
        disabled={locked} onChange={event => setMonth(event.target.value)} /></label>}
      <Button size="small" disabled={locked || !completeKey || !monthReady || !numeric.some(column => column.key === value)}
        onClick={() => onChange({...draft, source_id: source, rank_result_rows: rows, rank_result_object: object,
          rank_result_groups: groups, rank_result_value: value, rank_result_period_key: periodKey || undefined,
          rank_result_month: month || undefined})}>应用排名绑定</Button>
    </>}
  </fieldset>;
}
