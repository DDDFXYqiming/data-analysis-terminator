import assert from "node:assert/strict";
import test from "node:test";
import { fitZoom, paneGeometry, paneLayout } from "../src/paneLayout.ts";

test("窄屏覆盖，宽屏保留画布，收起后复位为 44", () => {
  for (let screen = 320; screen <= 3840; screen++) {
    for (const preferred of [300, 360, 800, 4000]) {
      const pane = paneGeometry(screen, preferred, true);
      const room = screen - pane.outlineWidth - 8 - 598;
      assert.equal(pane.canSideBySide, room >= 300);
      assert.equal(pane.overlay, !pane.canSideBySide);
      assert.equal(pane.width, pane.canSideBySide
        ? Math.min(preferred, screen * .45, room)
        : Math.min(preferred, Math.max(300, screen - pane.outlineWidth - 24)));
      assert.equal(paneGeometry(screen, preferred, false).width, 44);
      assert.equal(paneGeometry(screen, preferred, false).openWidth, pane.width);
    }
  }
});

test("适宽只跟随有效的宽高约束，保持缩放边界", () => {
  for (const width of [0, 320, 590, 900, 1180, 1920]) {
    for (const height of [0, 120, 121, 500, 615, 800]) {
      assert.equal(fitZoom(width, height), width <= 0 ? 1 :
        Math.min(1, Math.max(.5, Math.min(width / 1180, height > 120 ? height / 615 : 1))));
    }
  }
});

const tabs = ["body", "ledgers", "fields"];
const panes = ["chat", "inspector", "picker", "inspector-empty"];

function check(context, right, expanded) {
  assert.deepEqual(paneLayout({ floatingChatOpen: false, ...context }), {
    bodyView: context.view === "editor" && context.editorTab === "body",
    right,
    expanded,
    chatOpen: right === "chat" || (context.view === "editor" && !!context.floatingChatOpen),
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

test("浮动对话不占右栏：可以与编辑属性共存，预览和模块库仍按原布局", () => {
  const context = { view: "editor", editorTab: "body", rightPane: "inspector", hasSection: true, floatingChatOpen: true };
  check({ ...context, manual: true }, "inspector", true);
  check({ ...context, manual: false }, "inspector-empty", false);
  check({ ...context, manual: true, view: "catalog" }, "hidden", false);
});
