import { Component, createRef, type MouseEvent, type ReactNode } from "react";
import { blockId } from "../selection";
import { animate, reducedMotion } from "../motion";
import type { Block } from "../types";

type Props = {
  blocks: Block[];
  updated: string | null;
  onEditBlock?: (index: number) => void;
  children: ReactNode;
};

type Snapshot =
  | { cells: string[] }
  | { height: number; offsets: Map<HTMLElement, number> }
  | null;

const cells = (root: HTMLElement) => Array.from(root.querySelectorAll<HTMLElement>(
  ".kpi-value, .block-table tbody td, .rank-count",
));

const cards = (root: HTMLElement) => Array.from(root.querySelectorAll<HTMLElement>(":scope > .block-card"));

export default class ReportSheet extends Component<Props, object, Snapshot> {
  private sheet = createRef<HTMLDivElement>();

  getSnapshotBeforeUpdate(prev: Props): Snapshot {
    const el = this.sheet.current;
    if (!el || prev.blocks === this.props.blocks) return null;
    if (this.props.updated && this.props.updated !== prev.updated && !reducedMotion()) {
      return { cells: cells(el).map(cell => cell.textContent ?? "") };
    }
    if (prev.blocks.length === this.props.blocks.length) return null;
    return { height: el.offsetHeight, offsets: new Map(cards(el).map(row => [row, row.offsetTop])) };
  }

  componentDidUpdate(prev: Props, _state: object, before: Snapshot) {
    const el = this.sheet.current;
    if (!el) return;
    if (this.props.blocks.length > prev.blocks.length) {
      const row = el.querySelector<HTMLElement>(":scope > .block-card.selected");
      const area = el.closest(".pane-center")?.getBoundingClientRect();
      if (row && area && before && "offsets" in before && !before.offsets.has(row)) {
        const rect = row.getBoundingClientRect();
        if (rect.top < area.top || rect.top + 80 > area.bottom) {
          const far = rect.top > area.bottom + area.height || rect.bottom < area.top - area.height;
          row.scrollIntoView({ block: "nearest", behavior: far || reducedMotion() ? "instant" : "smooth" });
        }
      }
    }
    if (!before || reducedMotion()) return;
    if ("cells" in before) {
      const visible = el.closest(".pane-center")?.getBoundingClientRect();
      const changes = cells(el).filter((cell, i) => {
        const text = cell.textContent ?? "";
        if (text === before.cells[i] || !/\d/.test(text)) return false;
        const box = cell.getBoundingClientRect();
        return !visible || (box.top < visible.bottom && box.bottom > visible.top);
      });
      for (const cell of changes) {
        animate(cell, [
          { backgroundColor: "var(--primary-soft)" },
          { backgroundColor: "var(--primary-soft)", offset: .48 },
          { backgroundColor: "transparent" },
        ], 950);
      }
      return;
    }
    const height = el.offsetHeight;
    const positions = cards(el).map(row => ({ row, top: row.offsetTop }));
    animate(el, [{ height: before.height + "px" }, { height: height + "px" }]);
    for (const { row, top } of positions) {
      const from = before.offsets.get(row);
      if (from === undefined) {
        animate(row, [
          { clipPath: "inset(0 0 100%)", opacity: .3 },
          { clipPath: "inset(0)", opacity: 1 },
        ]);
      } else if (from !== top) {
        animate(row, [{ translate: `0 ${from - top}px` }, { translate: "0" }]);
      }
    }
  }

  private readPressCard?: string;

  private editableCard(event: MouseEvent<HTMLDivElement>) {
    const { target, currentTarget: sheet } = event;
    if (!(target instanceof Element) || !sheet.contains(target) ||
        target.closest("button, a, input, textarea, select, summary, label, [contenteditable], [role=button], [role=link], [role=checkbox], [role=combobox], [role=menuitem], [role=slider]")) return;
    const card = target.closest<HTMLElement>(".report-sheet > .block-card[data-sort-id]");
    if (card?.parentElement === sheet) return card.dataset.sortId;
  }

  private plainPress(event: MouseEvent<HTMLDivElement>) {
    return event.button === 0 && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey;
  }

  private noteReadPress = (event: MouseEvent<HTMLDivElement>) => {
    const pressed = this.plainPress(event) ? this.editableCard(event) : undefined;
    if (event.detail === 1) this.readPressCard = pressed;
    else if (this.readPressCard !== pressed) this.readPressCard = undefined;
    else if (pressed && event.detail === 2 && !event.currentTarget.ownerDocument.getSelection()?.toString().trim()) {
      event.preventDefault();
    }
  };

  private editBlock = (event: MouseEvent<HTMLDivElement>) => {
    const { onEditBlock, blocks } = this.props;
    // An expanding/collapsing control can retarget dblclick to the surrounding card.
    const pressed = this.readPressCard;
    this.readPressCard = undefined;
    if (!onEditBlock || !pressed || pressed !== this.editableCard(event) || event.defaultPrevented ||
        !this.plainPress(event)) return;
    if (event.currentTarget.ownerDocument.getSelection()?.toString().trim()) return;
    const index = blocks.findIndex(block => blockId(block) === pressed);
    if (index >= 0) onEditBlock(index);
  };

  render() {
    return <div className="report-sheet" ref={this.sheet}
      onMouseDownCapture={this.props.onEditBlock ? this.noteReadPress : undefined}
      onDoubleClick={this.props.onEditBlock ? this.editBlock : undefined}>{this.props.children}</div>;
  }
}
