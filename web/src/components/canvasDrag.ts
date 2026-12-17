import "./canvasDrag.css";

import type { Placement as Position } from "../blockRows";
import { canvasRowElement, hasRoomForDrop, NO_ROOM } from "../canvasRowLayout";

type Side = "left" | "right";
type Drop = { id: string; position: Position; child?: number };

export function startCanvasDrag(start: PointerEvent, source: HTMLElement) {
  const sheet = source.closest(".report-sheet");
  const viewport = source.closest(".pane-center");
  if (!sheet || !viewport) return () => null;
  const pane = viewport;
  const handle = (start.target as Element).closest<HTMLElement>("[data-child]");
  const child = handle ? Number(handle.dataset.child) : undefined;
  const cell = handle?.closest<HTMLElement>(".block-row-cell");
  const whole = source.dataset.kind === "row" && !cell;
  const sourceWidth = Number((cell ?? source).dataset.readableWidth);
  const sourceSample = cell ? cell.dataset.sampleBlock === "true" : !!source.querySelector(":scope > .block-sample");
  if (cell) {
    source.dataset.movingChild = "";
    cell.dataset.moving = "";
  }
  const card = document.createElement("div");
  card.className = "canvas-drag-card";
  card.setAttribute("aria-hidden", "true");
  const title = document.createElement("strong");
  title.textContent = whole ? "移动整行" : handle?.dataset.label || source.dataset.label ||
    source.querySelector(".block-subtitle")?.textContent ||
    source.querySelector(".metric-name")?.textContent?.replace(/^ · /, "") || "内容块";
  const kind = document.createElement("span");
  kind.textContent = cell ? "单块" : source.querySelector(".type-name")?.firstChild?.textContent ?? "";
  const icon = document.createElement("span");
  icon.textContent = source.dataset.kind === "table" ? "▦" : source.dataset.kind === "chart" ? "▥" : "☰";
  const feedback = document.createElement("span");
  feedback.className = "canvas-drag-feedback";
  feedback.textContent = NO_ROOM;
  card.append(icon, title, kind, feedback);
  document.body.append(card);
  const { width, height } = card.getBoundingClientRect();
  let target: HTMLElement | null = null;
  let drop: Drop | null = null;
  let pending: Side | null = null;
  let timer: number | undefined;
  let x = start.clientX;
  let y = start.clientY;
  let anchor = y;
  let lastScroll = pane.scrollTop;

  function clearPending() {
    window.clearTimeout(timer);
    pending = null;
    delete card.dataset.pending;
  }

  function clearTarget() {
    if (!target) return;
    delete target.dataset.drop;
    delete target.dataset.dropBlocked;
    delete card.dataset.blocked;
    target.querySelectorAll<HTMLElement>("[data-insert]").forEach(el => delete el.dataset.insert);
  }

  function show(node: HTMLElement | null, position?: Position) {
    if (node !== target) {
      clearTarget();
      target = node;
      clearPending();
    }
    if (node && position !== undefined) {
      if (position !== "before" && position !== "after" && !hasRoomForDrop(node, sourceWidth, node === source, sourceSample)) {
        clearTarget();
        node.dataset.dropBlocked = "";
        card.dataset.blocked = "";
        drop = null;
        return;
      }
      if (node.dataset.drop !== String(position)) {
        clearTarget();
        node.dataset.drop = String(position);
        if (typeof position === "number") {
          const cells = node.querySelectorAll<HTMLElement>(".block-row-cell");
          const at = cells[position] ?? cells[cells.length - 1];
          at.dataset.insert = cells[position] ? "left" : "right";
        }
      }
      drop = { id: node.dataset.sortId!, position, child };
    } else {
      clearTarget();
      drop = null;
    }
  }

  function update(dx = 0, dy = 0) {
    const node = document.elementFromPoint(x, y)?.closest<HTMLElement>(".block-card");
    if (!node || node.parentElement !== sheet || (node === source && !cell)) {
      show(null);
      return;
    }
    const rect = node.getBoundingClientRect();
    const view = pane.getBoundingClientRect();
    const left = Math.max(rect.left, view.left);
    const right = Math.min(rect.right, view.right);
    const top = Math.max(rect.top, view.top);
    const bottom = Math.min(rect.bottom, view.bottom);
    const band = Math.min(52, (bottom - top) * .23);
    const edge = Math.min(100, (right - left) * .2);
    const middle = y > top + band && y < bottom - band;
    if (!whole && middle && node.dataset.kind === "row") {
      const cells = Array.from(canvasRowElement(node)?.querySelectorAll<HTMLElement>(":scope > .block-row-cell") ?? []);
      const boxes = cells.map(el => el.getBoundingClientRect());
      const nearest = boxes.reduce((best, box, i) => {
        const distance = (b: DOMRect) => y < b.top ? b.top - y : Math.max(0, y - b.bottom);
        return best < 0 || distance(box) < distance(boxes[best]) ? i : best;
      }, -1);
      const top = boxes[nearest]?.top;
      const line = boxes.map((box, i) => ({ box, i })).filter(({ box }) => Math.abs(box.top - top) < 3);
      const index = line.find(({ box }) => x < box.left + box.width / 2);
      const slot = index?.i ?? ((line[line.length - 1]?.i ?? -1) + 1);
      clearPending();
      if (!cells.length || (node === source && (slot === child || slot - 1 === child))) show(null);
      else show(node, slot);
      return;
    }
    const canGroup = !whole && middle;
    const side = !canGroup ? null : x < left + edge ? "left" : x > right - edge ? "right" : null;
    const sort = y < top + band ? "before" : y > bottom - band ? "after" :
      source.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING ? "after" : "before";
    if (!side) {
      clearPending();
      show(node, sort);
      return;
    }
    if (!hasRoomForDrop(node, sourceWidth, node === source, sourceSample)) {
      clearPending();
      show(node, side);
      return;
    }
    const horizontal = Math.abs(dx) > Math.abs(dy) && (side === "left" ? dx < -2 : dx > 2);
    if (horizontal || (node === target && (drop?.position === "left" || drop?.position === "right"))) {
      clearPending();
      show(node, side);
      return;
    }
    show(node, sort);
    if (pending === side && Math.abs(y - anchor) < 7 && lastScroll === pane.scrollTop) return;
    clearPending();
    pending = side;
    card.dataset.pending = side;
    anchor = y;
    lastScroll = pane.scrollTop;
    timer = window.setTimeout(() => {
      clearPending();
      show(node, side);
    }, 240);
  }

  function move(event: PointerEvent) {
    if (event.pointerId !== start.pointerId) return;
    const dx = event.clientX - x;
    const dy = event.clientY - y;
    x = event.clientX;
    y = event.clientY;
    const tx = x + width + 24 < innerWidth ? x + 16 : x - width - 16;
    const ty = y + height + 24 < innerHeight ? y + 16 : y - height - 16;
    card.style.transform = "translate(" + Math.max(4, tx) + "px," + Math.max(4, ty) + "px)";
    update(dx, dy);
  }

  const refresh = () => update();
  move(start);
  document.addEventListener("pointermove", move, true);
  document.addEventListener("pointerup", move, true);
  document.addEventListener("scroll", refresh, true);
  window.addEventListener("resize", refresh);
  return () => {
    document.removeEventListener("pointermove", move, true);
    document.removeEventListener("pointerup", move, true);
    document.removeEventListener("scroll", refresh, true);
    window.removeEventListener("resize", refresh);
    const result = target?.isConnected && source.isConnected ? drop : null;
    show(null);
    clearPending();
    delete source.dataset.movingChild;
    if (cell) delete cell.dataset.moving;
    card.remove();
    return result;
  };
}
