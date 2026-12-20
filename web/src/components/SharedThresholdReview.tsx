import {useEffect, useState} from "react";
import { SharedBindingEditor } from "./SharedBindingEditor";
import {Alert, Button, Space, Spin} from "antd";
import {
  type SharedMutation, type SharedPreview, type ThresholdTest, describeThreshold, sharedConfirm,
  sharedPreview, sharedSourceLabel, sharedStatus, sharedTargets,
} from "../businessRules";

export default function SharedThresholdReview({profile,onChanged}: {profile:string;onChanged:()=>void}) {
  const [open,setOpen]=useState(false);
  const [edit,setEdit]=useState<"new" | "replace">();
  const [bindingsRevision, refreshBindings]=useState(0);
  const [targets,setTargets]=useState<Awaited<ReturnType<typeof sharedTargets>>>();
  const [rule,setRule]=useState("");
  const [status,setStatus]=useState<Awaited<ReturnType<typeof sharedStatus>>>();
  const [test,setTest]=useState<ThresholdTest>({op:"gt",value:0});
  const [number,setNumber]=useState("0");
  const [preview,setPreview]=useState<SharedPreview>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [saved,setSaved]=useState("");
  const [revision,setRevision]=useState(0);
  const activeTarget=targets?.rules.find(row=>row.id===rule);

  useEffect(()=>{
    if(!open)return;
    const ctl=new AbortController();
    void sharedTargets(profile,ctl.signal).then(value=>{
      if(ctl.signal.aborted)return;
      setTargets(value);
      setRule(current=>value.rules.some(x=>x.id===current)?current:value.rules[0]?.id??"");
    }).catch(reason=>{if(!ctl.signal.aborted)setError(String(reason.message??reason));});
    return ()=>ctl.abort();
  },[open,profile,bindingsRevision]);

  useEffect(()=>{
    if(!rule||!open)return;
    const ctl=new AbortController();
    setStatus(undefined);setPreview(undefined);
    void sharedStatus(profile,rule,ctl.signal).then(value=>{
      if(ctl.signal.aborted)return;
      setStatus(value);
      const criterion=value.active?.target.test??activeTarget?.baseline;
      if(criterion){setTest(criterion);setNumber(String(criterion.value));}
    }).catch(reason=>{if(!ctl.signal.aborted)setError(String(reason.message??reason));});
    return ()=>ctl.abort();
  },[open,profile,rule,revision,activeTarget,bindingsRevision]);

  async function dryRun(mutation:SharedMutation) {
    if(!rule||busy)return;
    setBusy(true);setError("");setSaved("");setPreview(undefined);
    try {setPreview(await sharedPreview(profile,rule,mutation));}
    catch(reason) {setError(reason instanceof Error?reason.message:String(reason));}
    finally {setBusy(false);}
  }

  async function confirm() {
    if(!preview||busy)return;
    setBusy(true);setError("");setSaved("");
    try {
      const result=await sharedConfirm(profile,rule,preview.token);
      setSaved(`已确认共享规则 v${result.version}，请按新口径取数。`);
      setPreview(undefined);setRevision(n=>n+1);onChanged();
    } catch(reason) {
      setError(reason instanceof Error?reason.message:String(reason));setPreview(undefined);
    } finally {setBusy(false);}
  }

  return <details onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>共享数值规则</summary>
    {open&&<section aria-label="共享数值规则">
      <p>只用本方案有权读取的本地或既有 ES 原始数值；不按相同数字猜绑定，只有预计算标签时不能换口径。</p>
      {error&&<Alert type="error" showIcon message={error}/>}
      {saved&&<p role="status">{saved}</p>}
      {!targets&&!error&&<Spin size="small"/>}
      {targets?.reason&&<p role="status">{targets.reason}</p>}
      {targets?.candidates && Object.keys(targets.candidates).length>0 && <Space>
        <Button size="small" disabled={busy || !!edit} onClick={()=>setEdit("new")}>新增共享规则绑定</Button>
        {!!activeTarget && <Button size="small" disabled={busy || !!edit} onClick={()=>setEdit("replace")}>调整所选规则绑定</Button>}
      </Space>}
      {edit && targets?.candidates && <SharedBindingEditor key={edit+":"+rule} profile={profile}
        prior={edit==="replace"?activeTarget:undefined} candidates={targets.candidates}
        versions={edit==="replace"?(status?.history ?? []).filter(row=>row.enabled).map(row=>row.version):[]}
        onClosed={()=>setEdit(undefined)} onSaved={id=>{
          setEdit(undefined);setRule(id);setSaved("共享绑定已保存。旧批准不会扩展到新目标。");
          refreshBindings(n=>n+1);onChanged();
        }}/>}
      {!!targets?.rules.length&&<Space direction="vertical">
        <label>选择共享规则{" "}
          <select aria-label="选择共享规则" value={rule} disabled={busy} onChange={e=>{setRule(e.target.value);setSaved("");setError("");}}>
            {targets.rules.map(row=><option value={row.id} key={row.id}>{row.label} · {row.field} / {row.unit}</option>)}
          </select>
        </label>
        {activeTarget&&status&&<>
          <p>{sharedSourceLabel(status)} · 当前{status.active ? ` v${status.active.version}：${describeThreshold(status.active.target.test)}` : `方案初始口径：${describeThreshold(activeTarget.baseline)}`} {activeTarget.unit}</p>
          <Space wrap>
            <label>比较条件{" "}
              <select aria-label="共享规则比较条件" value={test.op} disabled={busy}
                onChange={e=>{setTest(old=>({...old,op:e.target.value as ThresholdTest["op"]}));setPreview(undefined);}}>
                <option value="gt">严格大于 &gt;</option><option value="gte">大于或等于 ≥</option>
                <option value="lt">严格小于 &lt;</option><option value="lte">小于或等于 ≤</option>
              </select>
            </label>
            <label>数值阈值{" "}
              <input aria-label="共享规则数值阈值" type="number" min={-1e12} max={1e12} step="any" value={number} disabled={busy}
                onChange={e=>{setNumber(e.target.value);setPreview(undefined);}}/> {activeTarget.unit}
            </label>
            <Button disabled={busy||number.trim()===""||!Number.isFinite(Number(number))}
              onClick={()=>void dryRun({action:"apply",decision:{scope:"profile",targets:[profile],shared_test:{op:test.op,value:Number(number)}}})}>预览共享阈值</Button>
          </Space>
          <ul aria-label="已确认的共享条件版本">
            {status.history.filter(x=>x.enabled).map(x=><li key={x.version}>
              v{x.version} · {describeThreshold(x.target.test)} {activeTarget.unit}{" "}
              {x.version!==status.active?.version&&<Button disabled={busy} size="small"
                onClick={()=>void dryRun({action:"restore",previous:x.version})}>预览恢复共享规则 v{x.version}</Button>}
              {x.version===status.active?.version&&<Button disabled={busy} size="small"
                onClick={()=>void dryRun({action:"disable",previous:x.version})}>预览停用共享规则</Button>}
            </li>)}
          </ul>
          <details>
            <summary>核对已绑定、对照与旧项</summary>
            {activeTarget.bindings.map(row=><div key={row.metric+"/"+row.measure}>
              {row.metric}/{row.measure}（分母 {row.denominator}） · {row.mode==="follow"?"跟随":row.mode==="baseline"?"基准对照":`固定 v${row.version}`}
              {status.references[row.metric]?.length?<>：{status.references[row.metric].map(v=>v.kind+" "+v.label).join("；")}</>:null}
            </div>)}
            {status.unbound.length>0&&<p>同字段但未绑定、不会自动改动：{status.unbound.map(row=>row.metric+"/"+row.measure).join("；")}</p>}
          </details>
        </>}
      </Space>}
      {preview&&<section aria-label="共享规则影响预览">
        <Alert type="info" showIcon message={`来源：${sharedSourceLabel(preview)}。新旧使用同一快照，确认前不改指标及旧成品。缺失不进入有效分母。`}/>
        <table>
          <thead><tr><th>已绑定指标 / 度量</th><th>调整前命中 / 有效</th><th>调整后命中 / 有效</th><th>经过范围筛选后未入分母</th><th>条件变化</th></tr></thead>
          <tbody>{preview.before.map((old,i)=>{
            const next=preview.after[i];
            return <tr key={old.metric+"/"+old.measure}>
              <td>{old.metric}/{old.measure}{old.mode!=="follow"?" · 对照":""}</td>
              <td>{old.hits??"—"} / {old.denom}</td><td>{next.hits??"—"} / {next.denom}</td><td>{next.excluded}</td>
              <td>{old.text} → {next.text}</td>
            </tr>;
          })}</tbody>
        </table>
        <Space>
          <Button disabled={busy} onClick={()=>setPreview(undefined)}>取消共享规则预览</Button>
          <Button type="primary" loading={busy} onClick={()=>void confirm()}>确认共享规则</Button>
        </Space>
      </section>}
    </section>}
  </details>;
}
