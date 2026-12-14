import { useCallback, useEffect, useRef, useState } from "react";

import { COLLAPSED_WIDTH, maxWidthFor } from "../usePaneWidth";

type Props = {
  /** 当前实际宽度。 */
  width: number;
  /** 拖动结束，确定一个新宽度。 */
  onCommit: (width: number) => void;
  /** 拖过阈值，请求收起。 */
  onCollapse: () => void;
  /** 拖动中的实时预览（只改这一帧的显示，不落盘）。 */
  onPreview: (width: number) => void;
  /** 取消时回到这个宽度。 */
  onCancel: () => void;
  minWidth: number;
};

export default function PaneSplitter({
  width,
  onCommit,
  onCollapse,
  onPreview,
  onCancel,
  minWidth,
}: Props) {
  /** 拖动状态。用 ref 而不是 state —— move 每帧都触发，state 会重渲染整棵树。 */
  const drag = useRef<{ startX: number; startW: number; last: number; collapsing: boolean } | null>(
    null,
  );
  /** 仅用于「收起提示」的视觉反馈，低频，用 state 没关系。 */
  const [collapsing, setCollapsing] = useState(false);
  /** #75：拖拽中整条主题色高亮（平时/hover/拖拽三层状态要分得开）。 */
  const [dragging, setDragging] = useState(false);

  const overshoot = 40;

  const rafId = useRef<number | null>(null);
  const pendingX = useRef<number | null>(null);
  /** 转发到 `applyMove`，打破「finish 要用 applyMove、applyMove 又要从 drag 读」的循环。 */
  const applyMoveRef = useRef<((clientX: number) => void) | null>(null);

  /** 吃掉还排在帧里的那一次位移，返回它的坐标。 */
  const drainScheduled = useCallback(() => {
    if (rafId.current !== null) {
      window.cancelAnimationFrame(rafId.current);
      rafId.current = null;
    }
    const x = pendingX.current;
    pendingX.current = null;
    return x;
  }, []);

  const finish = useCallback(
    (cancelled: boolean) => {
      const s = drag.current;
      if (!s) return;
      /*
       * 先把还排在帧里的那一次位移吃掉。
       *
       * `s.last` 只在 `applyMove` 里更新，而拖动现在按动画帧延后 ——
       * 松手前最后一次 `pointermove` 可能还在队列里。不吃掉它，
       * `onCommit(s.last)` 存的是**上一帧**的位置：用户会觉得「松手后
       * 宽度自己回去了几个像素」，而且偏好存下来也是错的。
       */
      const pending = drainScheduled();
      if (pending !== null && !cancelled) applyMoveRef.current?.(pending);
      drag.current = null;
      setCollapsing(false);
      setDragging(false);
      if (cancelled) {
        onCancel(); // 回到拖动前，且不写偏好
        return;
      }
      if (s.collapsing) {
        /*
         * 收起时**不把中间值存成偏好**。用户重新打开右栏要回到拖动前
         * 那个宽度 —— 否则「拖到底收起」会把他精心调过的 480px 变成 300px。
         */
        onCancel();
        onCollapse();
        return;
      }
      onCommit(s.last);
    },
    [onCancel, onCollapse, onCommit],
  );

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();

    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* 拿不到捕获就靠冒泡到 window 的 pointermove 兜底（见下面的 useEffect） */
    }
    drag.current = { startX: event.clientX, startW: width, last: width, collapsing: false };
    setDragging(true);
  };

  /**
   * 处理一次位移。`onPointerMove` 和 window 监听共用这一份逻辑 ——
   * 两处各写一遍必然会漂移（一处夹紧、一处不夹，拖动时就会跳）。
   */
  const applyMove = useCallback(
    (clientX: number) => {
      const s = drag.current;
      if (!s) return;
      // 往左拖 = 加宽，所以位移取反
      const delta = s.startX - clientX;
      const raw = s.startW + delta;
      /*
       * 关键：用 `raw`（未夹紧）判断收起。
       * 夹紧之后永远不会小于 minWidth，`raw < minWidth - overshoot` 永远为假。
       */
      const willCollapse = raw < minWidth - overshoot;
      s.collapsing = willCollapse;
      s.last = raw;
      setCollapsing(willCollapse);
      onPreview(willCollapse ? minWidth : Math.max(minWidth, raw));
    },
    [minWidth, onPreview, overshoot],
  );

  /** 让 `finish` 里那个 ref 指向最新的 `applyMove`。 */
  applyMoveRef.current = applyMove;

  const flushPending = useCallback(() => {
    rafId.current = null;
    const x = pendingX.current;
    pendingX.current = null;
    if (x !== null) applyMoveRef.current?.(x);
  }, []);

  const scheduleMove = useCallback(
    (clientX: number) => {
      pendingX.current = clientX;
      // 这一帧已经排过了：只更新坐标，不排第二个回调
      if (rafId.current !== null) return;
      rafId.current = window.requestAnimationFrame(flushPending);
    },
    [flushPending],
  );

  useEffect(
    () => () => {
      // 组件卸载时别留一个还在排队的回调
      if (rafId.current !== null) window.cancelAnimationFrame(rafId.current);
      rafId.current = null;
      pendingX.current = null;
    },
    [],
  );

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => scheduleMove(event.clientX);
  const onPointerUp = () => finish(false);
  const onPointerCancel = () => finish(true);

  /**
   * 拖动期间把 move/up 挂到 window 上。
   *
   * 为什么不在元素上就够了：`setPointerCapture` 可能失败（见 onPointerDown），
   * 也可能在某些浏览器/输入设备下不生效。**没有捕获时，指针一离开那 8px
   * 宽的分隔线就收不到 move**，拖动直接卡住。
   */
  useEffect(() => {
    // 和元素上的 `onPointerMove` 走同一个 `scheduleMove` —— 一条路径按帧合并，
    // 另一条直接改，两条路径就会时不时跳过合并。
    const onMove = (e: PointerEvent) => scheduleMove(e.clientX);
    const onUp = () => finish(false);
    const onCancel = () => finish(true);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
    };
  }, [scheduleMove, finish]);

  /*
   * 键盘可达。`role="separator"` + `aria-valuenow` 让读屏能报出当前宽度；
   * 没有键盘入口的话，只用键盘的人完全没法调这个宽度。
   */
  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    // Shift 加速：一次 40px，省得按 20 下才从 300 到 500
    const step = event.shiftKey ? 40 : 10;
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      onCommit(Math.max(minWidth, width + step));
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      const next = width - step;
      if (next < minWidth) onCollapse(); // 键盘也能收起
      else onCommit(next);
    } else if (event.key === "Home") {
      event.preventDefault();
      onCommit(minWidth);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onCommit(maxWidthFor(window.innerWidth)); // 双击语义：放到最大
    }
  };

  /*
   * Esc 与失焦都回退。挂在 window 上是因为拖动时焦点在分隔线自己身上，
   * 窗口失焦（切标签页）时 target 已经不确定了。
   *
   * 用 ref 存最新的 finish，这样监听器只挂一次 —— 直接依赖 `finish` 会让
   * 每次重渲染都解绑重绑一遍，拖动过程中重新绑定会有丢事件的窗口。
   */
  const finishRef = useRef(finish);
  finishRef.current = finish;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") finishRef.current(true);
    };
    const onBlur = () => finishRef.current(true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("blur", onBlur);
    };
  }, []);

  return (
    <div
      className={`pane-splitter${collapsing ? " will-collapse" : ""}${dragging ? " is-dragging" : ""}`}
      role="separator"
      aria-orientation="vertical"
      aria-label="调整右栏宽度（双击放到最大）"
      aria-valuenow={Math.round(width)}
      aria-valuemin={minWidth}
      aria-valuemax={Math.round(maxWidthFor(typeof window === "undefined" ? 1182 : window.innerWidth))}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onKeyDown={onKeyDown}
      onDoubleClick={() => onCommit(360)}
      style={{
        /* 收起提示时变红，给一个「松手就收」的视觉预告 */
        background: collapsing ? "var(--primary)" : undefined,
      }}
      title={collapsing ? "松手收起右栏" : "拖动调整宽度，双击复位"}
    >
      <span className="pane-splitter-grip" aria-hidden="true" />
    </div>
  );
}

/** 收起态的窄条 —— 拖动它不该触发任何东西，只是占位。 */
export function CollapsedRailSpacer() {
  return <div className="pane-splitter-spacer" style={{ width: COLLAPSED_WIDTH }} aria-hidden="true" />;
}
