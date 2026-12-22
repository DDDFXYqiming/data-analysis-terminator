import { flushSync } from "react-dom";
import { reducedMotion } from "./motion";
import { reverseOffset } from "./transitionTiming";

let active: ViewTransition | undefined;

export function switchTemplateMode(editing: boolean, change: () => void) {
  transition("templateTransition", editing ? "enter" : "exit", change);
}

type Workspace = "home" | "editor" | "catalog";
const order: Record<Workspace, number> = { home: 0, editor: 1, catalog: 2 };

export function switchWorkspace(from: Workspace, to: Workspace, change: () => void) {
  if (from === to) {
    change();
    return Promise.resolve();
  }
  return transition("workspaceTransition", order[to] > order[from] ? "enter" : "exit", change);
}

export function switchPane(sideBySide: boolean, change: () => void) {
  // An action such as quoting a module may open chat as part of navigation.
  const { workspaceTransition, motionLive } = document.documentElement.dataset;
  if (workspaceTransition && motionLive === undefined) return change();
  transition("paneTransition", sideBySide ? "split" : "overlay", change);
}

export function shareSurface(kind: "module", source: HTMLElement, change: () => void) {
  transition("sharedTransition", kind, change, source);
}

function transition(
  key: "templateTransition" | "workspaceTransition" | "paneTransition" | "sharedTransition",
  value: string, change: () => void, source?: HTMLElement,
) {
  if (!document.startViewTransition || reducedMotion()) {
    change();
    return Promise.resolve();
  }

  const root = document.documentElement;
  const reversingSweep = (key === "templateTransition" || key === "workspaceTransition") &&
    root.dataset[key] && root.dataset[key] !== value;
  const reversingPane = key === "paneTransition" && value === "split" && root.dataset[key] === value;
  const previous = active && (reversingSweep || reversingPane) ? document.getAnimations().find(animation =>
    animation instanceof CSSAnimation && (reversingPane
      ? animation.animationName === "dat-drawer-in" || animation.animationName === "dat-drawer-out"
      : animation.animationName === "template-sweep")) : undefined;
  const offset = reverseOffset(previous?.effect?.getComputedTiming());
  active?.skipTransition();
  root.style.removeProperty("--sweep-offset");
  root.style.removeProperty("--pane-offset");
  if (offset) root.style.setProperty(reversingPane ? "--pane-offset" : "--sweep-offset", String(-offset));
  delete root.dataset.motionLive;
  delete root.dataset.templateTransition;
  delete root.dataset.workspaceTransition;
  delete root.dataset.paneTransition;
  delete root.dataset.sharedTransition;
  document.querySelector("[data-motion-origin]")?.removeAttribute("data-motion-origin");
  if (source) source.dataset.motionOrigin = value;
  root.dataset[key] = value;
  const transition = document.startViewTransition(() => {
    flushSync(change);
    if (active === transition) root.dataset.motionLive = "";
  });
  active = transition;
  void transition.ready.catch(() => {});
  const finish = () => {
    if (active !== transition) return;
    if (source) delete source.dataset.motionOrigin;
    root.style.removeProperty("--sweep-offset");
    root.style.removeProperty("--pane-offset");
    delete root.dataset.motionLive;
    delete root.dataset[key];
    active = undefined;
  };
  return transition.finished.then(finish, finish);
}
