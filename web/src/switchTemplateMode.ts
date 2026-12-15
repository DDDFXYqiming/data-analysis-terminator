import { flushSync } from "react-dom";

let active: ViewTransition | undefined;

export function switchTemplateMode(editing: boolean, change: () => void) {
  if (!document.startViewTransition || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    change();
    return;
  }

  active?.skipTransition();
  const root = document.documentElement;
  root.dataset.templateTransition = editing ? "enter" : "exit";
  const transition = document.startViewTransition(() => flushSync(change));
  active = transition;
  void transition.ready.catch(() => {});
  void transition.finished.finally(() => {
    if (active !== transition) return;
    delete root.dataset.templateTransition;
    active = undefined;
  });
}
