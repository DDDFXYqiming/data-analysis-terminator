import assert from "node:assert/strict";
import test from "node:test";
import { paneLayout } from "../src/paneLayout.ts";

const tabs = ["body", "ledgers", "fields"];
const panes = ["chat", "inspector", "picker", "inspector-empty"];

function check(context, right, expanded) {
  assert.deepEqual(paneLayout(context), {
    bodyView: context.view === "editor" && context.editorTab === "body",
    right,
    expanded,
  }, JSON.stringify(context));
}

test("模块库不显示右栏，即使离开编辑器前已打开对话", () => {
  for (const rightPane of panes) {
    for (const manual of [false, true]) {
      check({ view: "catalog", editorTab: "body", manual, rightPane, hasSection: true }, "hidden", false);
    }
  }
});

for (const editorTab of tabs) {
  const tab = { view: "editor", editorTab };

  test(editorTab + " 在阅读和手动编辑时都能展开对话，无需选中小节", () => {
    for (const manual of [false, true]) {
      for (const hasSection of [false, true]) {
        check({ ...tab, manual, hasSection, rightPane: "chat" }, "chat", true);
      }
    }
  });

  test(editorTab + " 返回阅读模式后，手动面板不再占用展开宽度", () => {
    for (const rightPane of ["picker", "inspector", "inspector-empty"]) {
      check({ ...tab, manual: false, rightPane, hasSection: true }, "inspector-empty", false);
    }
  });

  test(editorTab + " 手动编辑时，属性展开、空栏收起，添加块需要正文小节", () => {
    const manual = { ...tab, manual: true };
    check({ ...manual, rightPane: "inspector", hasSection: true }, "inspector", true);
    check({ ...manual, rightPane: "inspector-empty", hasSection: true }, "inspector-empty", false);
    check({ ...manual, rightPane: "picker", hasSection: false }, "inspector-empty", false);
    const body = editorTab === "body";
    check({ ...manual, rightPane: "picker", hasSection: true }, body ? "picker" : "inspector-empty", body);
  });
}
