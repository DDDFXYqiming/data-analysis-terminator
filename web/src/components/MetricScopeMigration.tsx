import { useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Select, Space, Tag, message } from "antd";
import { applyMetricScope, humanError, loadMetricScopes, previewMetricScope } from "../api";
import type { components } from "../api-types.gen";

type Catalog = components["schemas"]["ScopeCatalog"];
type Preview = components["schemas"]["ScopePreviewResult"];
type Mapping = components["schemas"]["FieldMapping"];
type InputState = { concept: string; old: string; official: string; oldBasis: string; officialBasis: string };
const blank: InputState = { concept: "", old: "", official: "", oldBasis: "", officialBasis: "" };
type Choice = "switch" | "keep";

export default function MetricScopeMigration({ profile, blocked, close, onSaved }: {
  profile: string; blocked: boolean; close: () => void; onSaved: (profile: string) => Promise<void>;
}) {
  const [catalog, setCatalog] = useState<Catalog>();
  const [input, setInput] = useState<InputState>(blank);
  const [fields, setFields] = useState<Mapping[]>([]);
  const [actual, setActual] = useState<Preview>();
  const [preview, setPreview] = useState<Preview>();
  const [choice, setChoice] = useState<Record<string, Choice>>({});
  const [busy, setBusy] = useState<"loading" | "preview" | "saving">("loading");
  const [idle, setIdle] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const c = new AbortController();
    setBusy("loading"); setIdle(false); setError("");
    loadMetricScopes(profile, c.signal).then(data => {
      if (!c.signal.aborted) setCatalog(data);
    }).catch(err => { if (!c.signal.aborted) setError(humanError(err)); })
      .finally(() => { if (!c.signal.aborted) setIdle(true); });
    return () => c.abort();
  }, [profile, reload]);

  const invalidate = (evidence = false) => {
    setPreview(undefined); setChoice({}); setError("");
    if (evidence) { setActual(undefined); setFields([]); }
  };
  const change = (key: keyof InputState, value: string) => {
    setInput(old => ({ ...old, [key]: value }));
    invalidate(key === "old" || key === "official");
  };
  const prepared = Boolean(catalog && input.old && input.official && input.old !== input.official
    && input.concept.trim() && input.oldBasis.trim() && input.officialBasis.trim());
  const sw = Object.keys(choice).filter(key => choice[key] === "switch");
  const ke = Object.keys(choice).filter(key => choice[key] === "keep");

  const getPreview = async (reuse: boolean) => {
    if (!idle || blocked || !prepared || !catalog) return;
    setIdle(false); setBusy("preview"); invalidate();
    try {
      const data = await previewMetricScope(profile, { ...input, revision: catalog.revision,
        fields: fields.filter(row => row.old && row.new),
        ...(reuse && actual ? { proof: actual.proof } : {}) });
      setActual(data); setPreview(data);
    } catch (err) {
      setError(humanError(err));
    } finally {
      setIdle(true);
    }
  };
  const apply = async () => {
    if (!idle || blocked || !preview || !catalog) return;
    setIdle(false); setBusy("saving"); setError("");
    try {
      const outcome = await applyMetricScope(profile,
        { revision: catalog.revision, preview: preview.preview, switch: sw, keep: ke });
      message.success(`已登记口径，切换 ${outcome.switched} 处，设为对照 ${outcome.kept} 处`);
      try { await onSaved(profile); }
      catch { message.warning("已保存，请重新打开方案核对页面"); }
      close();
    } catch (err) {
      setError(humanError(err));
    } finally {
      setIdle(true);
    }
  };

  const options = (side: "oldFields" | "officialFields") => Object.entries(actual?.[side] || {}).map(([path, item]) =>
    ({ value:path, label:`${path} · ${item.type}${item.number == null ? "" : ` · ${item.number}`}` }));
  const field = (at: number, side: "old" | "new", value: string) => {
    setFields(rows => rows.map((row, i) => i===at ? { ...row, [side]: value } : row)); invalidate();
  };
  const metricOptions = catalog?.metrics.map(item => ({ value:item.id, label:`${item.label}（${item.id}）` }));
  return <Modal title="核对和切换统计口径" open width={900} destroyOnHidden
    onCancel={() => { if (idle) close(); }} footer={<Space wrap>
      <Button disabled={!idle} onClick={close}>关闭</Button>
      <Button type="primary" loading={!idle && busy === "saving"} disabled={!idle || !preview || blocked}
        onClick={() => void apply()}>
        {sw.length ? `确认切换 ${sw.length} 处并保存` : "确认登记，不批量替换"}
      </Button>
    </Space>}>
    <p>先写明两侧的适用范围和分母，再选择实际可对应的字段。即使名称或数值相同，也不会自动替换</p>
    {blocked && <Alert type="warning" title="当前方案有待保存或正运行的修改，暂不能切换" />}
    {error && <Alert type="error" role="alert" title={error}
      action={<Button size="small" disabled={!idle} onClick={() => { invalidate(true); setReload(n => n+1); }}>重新读取方案</Button>} />}
    <fieldset disabled={!idle || blocked}>
      <div><label>已登记口径 <Select<string> aria-label="已登记口径" placeholder="选择已登记口径" size="small"
        style={{minWidth:220}} options={catalog?.registrations.map(o => ({ value:o.name,label:o.name }))}
        onChange={name => {
          const data=catalog?.registrations.find(o => o.name===name); if (!data) return;
          setInput({ concept:data.name,old:data.old,official:data.official,oldBasis:data.oldBasis,officialBasis:data.officialBasis });
          invalidate(true); setFields(data.fields);
        }}/></label></div>
      <div><label>口径名称 <Input aria-label="口径名称" size="small" maxLength={100} value={input.concept}
        onChange={event => change("concept",event.target.value)}/></label></div>
      <div><label>原口径指标 <Select<string> aria-label="原口径指标" value={input.old || undefined} style={{minWidth:250}}
        options={metricOptions} showSearch={{optionFilterProp:"label"}} onChange={id => change("old",id)}/></label></div>
      <div><label>原口径的范围与分母 <Input aria-label="原口径的范围与分母" size="small" maxLength={500}
        value={input.oldBasis} onChange={event => change("oldBasis",event.target.value)}/></label></div>
      <div><label>正式口径指标 <Select<string> aria-label="正式口径指标" value={input.official || undefined} style={{minWidth:250}}
        options={metricOptions} showSearch={{optionFilterProp:"label"}} onChange={id => change("official",id)}/></label></div>
      <div><label>正式口径的范围与分母 <Input aria-label="正式口径的范围与分母" size="small" maxLength={500}
        value={input.officialBasis} onChange={event => change("officialBasis",event.target.value)}/></label></div>
      <p>主动试跑只查这两个指标及其上游，可能扫描数据，不运行模型</p>
      <Button loading={!idle && busy === "preview"} disabled={!prepared || !idle || blocked}
        onClick={() => void getPreview(false)}>试跑两侧并查找引用</Button>
      {actual && <>
        <h3>确认旧字段与正式字段的对应</h3>
        {fields.map((row,i) => <Space key={i} wrap>
          <Select<string> aria-label={`旧字段 ${i+1}`} showSearch={{optionFilterProp:"label"}}
            placeholder="旧字段" value={row.old || undefined} options={options("oldFields")}
            style={{minWidth:235}} onChange={value => field(i,"old",value)}/>
          <span>→</span>
          <Select<string> aria-label={`正式字段 ${i+1}`} showSearch={{optionFilterProp:"label"}}
            placeholder="正式字段" value={row.new || undefined} options={options("officialFields")}
            style={{minWidth:235}} onChange={value => field(i,"new",value)}/>
          <Button size="small" onClick={() => { setFields(items => items.filter((_,j)=>i!==j)); invalidate(); }}>移除映射 {i+1}</Button>
        </Space>)}
        <p><Space wrap>
          <Button size="small" disabled={fields.length>=100} onClick={() => {setFields(items=>[...items,{old:"",new:""}]);invalidate();}}>
            添加字段映射
          </Button>
          <Button size="small" type="primary" disabled={!prepared || !idle || blocked || fields.some(row=>!row.old || !row.new)}
            onClick={() => void getPreview(true)}>核对映射影响</Button>
        </Space></p>
      </>}
      {preview && <section aria-label="统计口径影响清单">
        <h3>引用清单（已选替换 {sw.length} 处，新增对照 {ke.length} 处）</h3>
        <p>没有勾选的位置不动。手写口径和模型说明仍须人工核对，标为「对照」不会改它的取数</p>
        <div style={{maxHeight:"48vh",overflow:"auto"}}>
          {preview.uses.map(item => <div key={item.id} aria-label={item.label} className="dry-run-sheet">
            <strong>{item.label} · {item.area}</strong>{" "}
            <Tag color={item.state==="ready" ? "success" : undefined}>
              {item.state==="ready" ? "可明确切换" : item.state==="comparison" ? "保留为旧口径对照" : "待人工核实"}
            </Tag>
            <p>{item.detail}</p>
            {(item.state==="ready" || item.mayCompare) && <select
              aria-label={`${item.label} 处理方式`} style={{minWidth:210}}
              value={choice[item.id] ?? "none"} onChange={event => {
                const next=event.target.value;
                setChoice(old => {
                  const copy={...old};
                  if (next==="switch" || next==="keep") copy[item.id]=next;
                  else delete copy[item.id];
                  return copy;
                });
              }}>
              <option value="none">不改变</option>
              {item.state==="ready" && <option value="switch">切换为正式口径</option>}
              {item.mayCompare && item.state!=="comparison" && <option value="keep">保留为旧口径对照</option>}
            </select>}
          </div>)}
        </div>
      </section>}
    </fieldset>
  </Modal>;
}
