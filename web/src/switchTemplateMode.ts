import { flushSync } from "react-dom";
import { reducedMotion } from "./motion";

let active: ViewTransition | undefined;

export function switchTemplateMode(editing: boolean, change: () => void) {
  transition("templateTransition", editing ? "enter" : "exit", change);
}

export function switchPane(sideBySide: boolean, change: () => void) {
  transition("paneTransition", sideBySide ? "split" : "overlay", change);
}

export function shareSurface(kind: "report" | "module", source: HTMLElement, change: () => void) {
  transition("sharedTransition", kind, change, source);
}

function transition(
  key: "templateTransition" | "paneTransition" | "sharedTransition",
  value: string, change: () => void, source?: HTMLElement,
) {
  if (!document.startViewTransition || reducedMotion()) {
    change();
    return;
  }

  active?.skipTransition();
  const root = document.documentElement;
  delete root.dataset.motionLive;
  delete root.dataset.templateTransition;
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
  void transition.finished.finally(() => {
    if (active !== transition) return;
    if (source) delete source.dataset.motionOrigin;
    delete root.dataset.motionLive;
    delete root.dataset[key];
    active = undefined;
  });
}
