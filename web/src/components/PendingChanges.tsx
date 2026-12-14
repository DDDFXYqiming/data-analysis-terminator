import { Button, Tooltip } from "antd";
import type { PendingChange } from "../useDraftOps";

function actionOf(kind: PendingChange["kind"]): "add" | "mod" | "del" {
  if (kind === "addChapter" || kind === "addSection" || kind === "addBlock") return "add";
  if (kind === "deleteChapter" || kind === "deleteSection" || kind === "removeBlock") return "del";
  return "mod";
}

const ACTION_LABEL: Record<"add" | "mod" | "del", { sign: string; word: string }> = {
  add: { sign: "+", word: "新增" },
  mod: { sign: "~", word: "修改" },
  del: { sign: "−", word: "删除" },
};

export function PendingChanges({
  items,
  turns,
  onAccept,
  onReject,
  onAcceptTurn,
  onRejectTurn,
  onUndoRound,
}: {
  items: PendingChange[];
  turns: number[];
  onAccept: (id: string) => void;
  onReject: (id: string) => void;
  onAcceptTurn: (turn: number) => void;
  onRejectTurn: (turn: number) => void;
  onUndoRound: (turn: number) => void;
}) {
  if (items.length === 0) return null;

  return (
    <div className="pending-changes" role="region" aria-label="AI 变更待审">
      <div className="pending-head">
        <b>AI 提议的改动</b>
        <span className="pending-count">{items.length} 项待决定</span>
        <span className="pending-hint">接受后可撤销，全部处理后才能保存</span>
      </div>
      {turns.map((turn) => {
        const group = items.filter((it) => it.turn === turn);
        if (group.length === 0) return null;
        return (
          <div className="pending-group" key={turn}>
            <div className="pending-group-head">
              <span className="pending-turn">第 {turn} 轮</span>
              <span className="pending-group-count">{group.length} 项</span>
              <span className="pending-group-actions">
                <Button size="small" type="primary" onClick={() => onAcceptTurn(turn)}>
                  全部接受
                </Button>
                <Button size="small" onClick={() => onRejectTurn(turn)}>
                  全部拒绝
                </Button>
                {/*
                  「撤销整轮」和「全部拒绝」不是同一件事：前者还要把这一轮
                  里**已经被接受**的改动退回去。所以两个按钮都留着，
                  而不是让用户猜「拒绝」会不会管已经生效的。
                */}
                <Tooltip title="退回这一轮已经接受的改动，并丢弃还没决定的">
                  <Button size="small" type="text" onClick={() => onUndoRound(turn)}>
                    撤销整轮
                  </Button>
                </Tooltip>
              </span>
            </div>
            <ul className="pending-list">
              {group.map((it) => {
                const action = actionOf(it.kind);
                const tag = ACTION_LABEL[action];
                return (
                <li
                  className={`pending-item is-${action}`}
                  key={it.id}
                >
                  <div className="pending-main">
                    <div className="pending-summary">
                      <span
                        className={`pending-badge ${action}`}
                        aria-label={tag.word}
                        title={tag.word}
                      >
                        {tag.sign}
                      </span>
                      {it.summary}
                    </div>
                    {it.fields?.map(({ key, from, to }) => {
                      const format = (v: unknown) => v === undefined ? "（未设置）" : JSON.stringify(v, null, 2);
                      const before = format(from), after = format(to);
                      const invalid = key === "chartType" || (key === "chart_type" &&
                        !["line", "bar", "pie", "area"].includes(String(to)));
                      const diff = <>
                        <span className="pending-before">{before}</span>
                        <span className="pending-arrow">→</span>
                        <span className="pending-after">{after}</span>
                      </>;
                      return (
                        <div className="pending-diff" key={key} style={{ overflowWrap: "anywhere" }}>
                          <b>{key}</b>
                          {before.length + after.length > 90 || [from, to].some(v => v && typeof v === "object")
                            ? <details style={{ minWidth: 0, whiteSpace: "pre-wrap" }}><summary>展开前后值</summary>{diff}</details>
                            : diff}
                          {before === after && <span>未变化</span>}
                          {invalid && <strong>无效图型配置，请使用 chart_type 和支持的图型</strong>}
                        </div>
                      );
                    })}
                    {(it.before !== undefined || it.after !== undefined) && (
                      <div className="pending-diff">
                        <span className="pending-before">{it.before ?? "—"}</span>
                        <span className="pending-arrow">→</span>
                        <span className="pending-after">{it.after ?? "—"}</span>
                      </div>
                    )}
                  </div>
                  <div className="pending-actions">
                    <Button size="small" type="primary" onClick={() => onAccept(it.id)}>
                      接受
                    </Button>
                    <Button size="small" onClick={() => onReject(it.id)}>
                      拒绝
                    </Button>
                  </div>
                </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
