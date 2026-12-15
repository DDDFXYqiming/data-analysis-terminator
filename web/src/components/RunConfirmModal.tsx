import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Modal, Tag } from "antd";
import type { MetricCheck, ProfileDetail, SourceCheck } from "../api";

export interface RunConfirmProps {
  open: boolean;
  profile: string;
  /** 已加载的档案详情；null 表示还在读 */
  detail: ProfileDetail | null;
  source: SourceCheck | null;
  checkError: string;
  onRetry: () => void;
  metrics: MetricCheck | null;
  /** 画布上有没有未保存的改动 */
  dirty: boolean;
  /** 正在提交（防重复点击） */
  submitting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  /** #42：输出格式没配时「去配置输出格式」的入口（打开正文输出设置弹窗） */
  onOpenOutputSettings?: () => void;
}

/** 从 data part 里取一个字符串字段，取不到给空串。 */
function pick(data: Record<string, unknown> | null | undefined, key: string): string {
  const value = data?.[key];
  if (value == null) return "";
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
}

export default function RunConfirmModal({
  open, profile, detail, source, metrics, dirty, submitting, onCancel, onConfirm, checkError, onRetry,
  onOpenOutputSettings,
}: RunConfirmProps) {
  const data = useMemo(() => {
    const parts = detail?.parts as Record<string, Record<string, unknown> | null> | undefined;
    return parts?.data ?? null;
  }, [detail]);

  const title = useMemo(() => {
    const parts = detail?.parts as Record<string, Record<string, unknown> | null> | undefined;
    const report = parts?.report;
    const t = report?.title;
    if (typeof t !== "string" || !t.trim()) return profile;
    if (!t.includes("{report_period}")) return t;
    const period = source?.profile === profile && source.reportPeriod;
    return t.split("{report_period}").join(period || "").trim() +
      (period ? "" : "（报告期以生成结果为准）");
  }, [detail, profile, source]);

  const indexPath = pick(data, "es_index");
  const adapter = pick(data, "adapter");
  const targetMonth = pick(data, "target_month");
  const dateField = pick(data, "date_field") || pick(data, "month_field");
  const loaded = detail !== null;
  const checking = !loaded || !source || source.profile !== profile;
  const issue = checkError || (checking ? ""
    : !source.reachable ? "连接不到数据源，请检查 Elasticsearch 服务"
    : source.indexExists === false ? "索引不存在，请先从「档案」导入数据"
    : source.index && source.indexExists === null ? "索引状态未知，请检查连接和访问权限"
    : "");

  // 正文输出由 report.outputs 决定，render 里的样式不意味着会生成文件。
  const outputs = useMemo(() => {
    const parts = detail?.parts as Record<string, Record<string, unknown> | null> | undefined;
    const files = parts?.report?.outputs as Record<string, unknown[]> | undefined;
    const render = parts?.render;
    const out: string[] = [];
    if (files?.markdown?.length) out.push("Markdown");
    if (files?.html?.length) out.push("HTML");
    if (files?.docx?.length) out.push("Word");
    type Sheet = { ledger_only?: boolean; ledger_sheet?: string; metric?: string };
    const templates = render?.content_templates as { sections?: Record<string, { blocks?: Sheet[] }> } | undefined;
    if (Object.keys(render?.ledgers ?? {}).length || Object.values(templates?.sections ?? {}).some(
      section => Array.isArray(section?.blocks) && section.blocks.some(b => b?.ledger_only && b.ledger_sheet && b.metric)
    )) out.push("Excel 台账");
    // #42：没配任何输出格式时不再显示「未配置」——那看着像报错，用户不敢点确认。
    // 返回空数组，由渲染处换成「按当前配置不运行不会生成文件」+ 配置入口。
    return out;
  }, [detail]);

  // 关窗时把「刚刚确认过」的状态清掉，下次打开重新看。
  const [ackDirty, setAckDirty] = useState(false);
  const blocked = checking || Boolean(issue) || (dirty && !ackDirty);
  useEffect(() => {
    if (!open) setAckDirty(false);
  }, [open]);

  return (
    <Modal
      open={open}
      title="确认本次运行"
      onCancel={submitting ? undefined : onCancel}
      maskClosable={!submitting}
      width={520}
      destroyOnHidden
      footer={[
        (issue || checking) && (
          <div key="check" role="status" className={issue ? "run-confirm-bad" : "run-confirm-dim"}>
            {issue || "正在核对档案和数据源…"}
            {issue && <Button type="link" size="small" disabled={submitting} onClick={onRetry}>重新检查</Button>}
          </div>
        ),
        <Button key="cancel" onClick={onCancel} disabled={submitting}>
          取消
        </Button>,
        <Button
          key="run"
          type="primary"
          loading={submitting}
          disabled={blocked}
          onClick={() => { if (!blocked) onConfirm(); }}
        >
          确认运行
        </Button>,
      ]}
    >
      {!loaded ? (
        <Alert type={checkError ? "error" : "info"} showIcon title={checkError || "正在读取档案信息…"} />
      ) : (
        <div className="run-confirm">
          <dl className="run-confirm-list">
            <dt>报告</dt>
            <dd>{title}</dd>

            <dt>档案</dt>
            <dd>
              <code>{profile}</code>
              {adapter ? <span className="run-confirm-dim"> （{adapter}）</span> : null}
            </dd>

            <dt>数据源</dt>
            <dd>
              {indexPath ? (
                <code>{indexPath}</code>
              ) : (
                // 没配索引是合法状态（走 mock / 文件源），但不能显示空白让人以为坏了
                <span className="run-confirm-unknown">未指定索引（按档案配置读取）</span>
              )}
            </dd>

            <dt>统计范围</dt>
            <dd>
              {targetMonth ? (
                <>
                  目标月份 <strong>{targetMonth}</strong>
                  {dateField ? <span className="run-confirm-dim"> · 按 {dateField} 取数</span> : null}
                </>
              ) : (
                <span className="run-confirm-unknown">档案未声明目标月份</span>
              )}
            </dd>

            <dt>输出格式</dt>
            <dd>
              {outputs.length ? (
                outputs.map((name) => <Tag key={name}>{name}</Tag>)
              ) : detail === null ? (
                <span className="run-confirm-unknown">读取中…</span>
              ) : (
                /* #42：「未配置」像报错 → 说清楚是「按当前配置不生成文件」，并给去改配置的入口 */
                <span className="run-confirm-empty-outputs">
                  按当前配置不生成文件（只跑数，不写 Markdown / HTML / Word）
                  <Button
                    type="link"
                    size="small"
                    onClick={() => {
                      onCancel();
                      onOpenOutputSettings?.();
                    }}
                  >
                    去配置输出格式
                  </Button>
                </span>
              )}
            </dd>

            <dt>数据源状态</dt>
            <dd>
              {source === null ? (
                <span className="run-confirm-unknown">{checkError || "检查中…"}</span>
              ) : !source.reachable ? (
                <span className="run-confirm-bad">Elasticsearch 连不上，请先启动 ES</span>
              ) : source.missingFields.length ? (
                <span className="run-confirm-bad">
                  缺必填字段的类型声明：{source.missingFields.join("、")}
                </span>
              ) : source.indexExists === false ? (
                <span className="run-confirm-bad">
                  索引 <code>{source.index}</code> 不存在，请先导入数据
                </span>
              ) : (
                <>
                  {source.indexExists === true ? (
                    <span className="run-confirm-ok">
                      索引 <code>{source.index}</code> 已就绪
                    </span>
                  ) : (
                    <span className="run-confirm-unknown">无法确认索引状态</span>
                  )}
                  {/* 「没配类型」是提醒不是拦截：报告照样能跑，只是建指标时
                      分不出维度/度量。放在第二行，不抢索引状态的位置。 */}
                  {!source.typesDeclared ? (
                    <div className="run-confirm-unknown">
                      档案未声明字段类型（不影响运行，但建指标时无法区分维度/度量）
                    </div>
                  ) : null}
                </>
              )}
            </dd>

            <dt>模型调用</dt>
            <dd>
              {source === null ? (
                <span className="run-confirm-unknown">{checkError || "检查中…"}</span>
              ) : source.llmMetrics.length ? (
                <>
                  会调用{source.llmModel ? <code> {source.llmModel}</code> : "模型（名称未取到）"}
                  <div className="run-confirm-dim">
                    涉及 {source.llmMetrics.length} 个指标：{source.llmMetrics.slice(0, 3).join("、")}
                    {source.llmMetrics.length > 3 ? " 等" : ""}
                  </div>
                </>
              ) : (
                <span className="run-confirm-ok">本次不调用模型</span>
              )}
            </dd>

            <dt>匹配条数</dt>
            <dd>
              {/* 这里刻意不显示数字：命中条数要另发 ES 查询，核对阶段不许取数。
                  写「运行后可见」比显示一个可能被当成「本期条数」的全库总数安全。 */}
              <span className="run-confirm-unknown">运行后可见（核对阶段不统计条数）</span>
            </dd>
          </dl>

          {metrics && (metrics.findings.length > 0 || metrics.checked.fields?.esMappingAvailable === false) ? (
            <div className="run-confirm-precheck">
              {metrics.findings.map((f, i) => (
                <Alert
                  key={`${f.kind}-${f.target}-${i}`}
                  type={f.severity === "blocking" ? "error" : f.severity === "warning" ? "warning" : "info"}
                  showIcon
                  message={f.message}
                  description={
                    <div className="run-confirm-precheck-fix">
                      {f.where && f.where.length > 0 ? <p>出处：{f.where.join("；")}</p> : null}
                      {f.fix ? <p>改法：{f.fix}</p> : null}
                    </div>
                  }
                />
              ))}
              {!issue && !checking && metrics.findings.some((f) => f.severity === "blocking") ? (
                <p className="run-confirm-precheck-note">
                  这些是<b>阻断项</b>：跑下去对应的小节会是空的。仍然可以运行，但建议先改掉。
                </p>
              ) : null}
            </div>
          ) : null}

          {dirty ? (
            <Alert
              type="warning"
              showIcon
              message="有未保存的改动"
              description={
                <div className="run-confirm-dirty">
                  <p>这次运行读的是<b>磁盘上的配置</b>，画布上未保存的改动不会生效。</p>
                  <label className="run-confirm-ack">
                    <input
                      type="checkbox"
                      checked={ackDirty}
                      onChange={(event) => setAckDirty(event.target.checked)}
                    />
                    我知道，仍要按已保存的配置运行
                  </label>
                </div>
              }
            />
          ) : null}
        </div>
      )}
    </Modal>
  );
}
