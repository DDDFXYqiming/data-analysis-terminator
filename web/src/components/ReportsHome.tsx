import { useState } from "react";
import { Button, Empty, Input, Spin } from "antd";
import {
  ArrowRightOutlined, FileTextOutlined, MessageOutlined, PlusOutlined,
  SearchOutlined, SettingOutlined,
} from "@ant-design/icons";
import { shareSurface } from "../switchTemplateMode";
import type { ProfileMeta } from "../types";
import "./ReportsHome.css";

type Props = {
  profiles: ProfileMeta[];
  status: "loading" | "ready" | "error";
  current: string;
  unsaved: boolean;
  onRetry: () => void;
  onOpen: (name: string) => void;
  onNew: () => void;
  onDesign: () => void;
  onSettings: () => void;
};

const example = (profile: ProfileMeta) => profile.name.startsWith("mock_");

export default function ReportsHome({
  profiles, status, current, unsaved, onRetry, onOpen, onNew, onDesign, onSettings,
}: Props) {
  const [search, setSearch] = useState("");
  const term = search.trim().toLocaleLowerCase();
  const matches = profiles.filter(p => !term || [p.name, p.description].some(
    text => text?.toLocaleLowerCase().includes(term),
  ));
  const create = <Button type="primary" icon={<PlusOutlined />} onClick={onNew}>新建报告</Button>;

  const group = (samples: boolean) => {
    const rows = matches.filter(p => example(p) === samples);
    if (!rows.length) return null;
    return (
      <section className="report-shelf" aria-label={samples ? "示例报告" : "报告档案"}>
        <h2>{samples ? "示例报告" : "报告档案"} <span>{rows.length}</span></h2>
        {samples && <p>使用虚构数据，适合熟悉模板和编辑流程。</p>}
        <div className="report-grid">
          {rows.map(p => {
            const active = current === p.name;
            const title = p.description || p.name;
            return (
              <button type="button" className="report-card" key={p.name}
                onClick={event => {
                  if (unsaved && !active) onOpen(p.name);
                  else shareSurface("report", event.currentTarget, () => onOpen(p.name));
                }} aria-label={`${active ? "继续" : "打开"}${title}（${p.name}）`}>
                <span className="report-mark"><FileTextOutlined /></span>
                {samples && <span className="report-sample">示例</span>}
                <strong>{title}</strong>
                <span className="report-id">{p.name}</span>
                <span className="report-link">
                  {active ? "继续编辑" : "打开报告"} <ArrowRightOutlined />
                  {active && unsaved && <em>未保存或待审</em>}
                </span>
              </button>
            );
          })}
        </div>
      </section>
    );
  };

  return (
    <div className="reports-home">
      <header className="app-header">
        <div className="brand">DAT</div>
        <span className="nav-divider" />
        <span>报告工作台</span>
        <div className="spacer" />
        <Button type="text" icon={<SettingOutlined />} onClick={onSettings}>系统配置</Button>
      </header>
      <main className="reports-main">
        <div className="reports-intro">
          <div>
            <h1>我的报告</h1>
            <p>选择要打开的报告，或从一份新报告开始。</p>
          </div>
          <div className="report-start">
            <Button onClick={onDesign} icon={<MessageOutlined />}>AI 设计新报告</Button>
            {create}
          </div>
        </div>
        {current && unsaved && (
          <button type="button" className="report-resume" onClick={() => onOpen(current)}>
            返回「{profiles.find(p => p.name === current)?.description || current}」继续处理未保存的改动或提案
            <ArrowRightOutlined />
          </button>
        )}
        {status === "loading" ? (
          <p className="report-list-loading" role="status"><Spin size="small" /> 正在读取报告列表…</p>
        ) : status === "error" ? (
          <Empty description="报告列表读取失败，请检查服务后重试。"><Button onClick={onRetry}>重新读取</Button></Empty>
        ) : profiles.length === 0 ? (
          <Empty description="还没有报告。可以新建空白报告，也可以从 Excel 或 CSV 提取字段。"/>
        ) : <>
          <Input className="report-search" prefix={<SearchOutlined />} allowClear
            placeholder="搜索报告标题或档案标识" aria-label="搜索报告" value={search}
            onChange={event => setSearch(event.target.value)} />
          {!matches.length && <Empty description="没有匹配的报告"><Button onClick={() => setSearch("")}>显示全部</Button></Empty>}
          {group(false)}
          {group(true)}
        </>}
      </main>
    </div>
  );
}
