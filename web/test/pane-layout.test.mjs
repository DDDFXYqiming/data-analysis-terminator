import assert from "node:assert/strict";
import test from "node:test";
import { canvasGeometry, paneGeometry, paneLayout } from "../src/paneLayout.ts";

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

test("缩放改变画布宽度，不改变排版宽度；超过可用空间时横向滚动", () => {
  for (const width of [940, 1180, 1440]) {
    const base = Math.max(width, 1180);
    for (const scale of [.5, .75, 1, 1.5, 2]) {
      assert.deepEqual(canvasGeometry(width, scale, false), {
        paperWidth: base, effectiveZoom: scale, scrollX: base * scale > width,
      });
    }
    const fit = canvasGeometry(width, "fit", false);
    assert.equal(fit.paperWidth * fit.effectiveZoom, width);
    assert.equal(fit.scrollX, false);
  }
});

test("沉浸阅读保留纸宽，极窄窗口保留最小比例", () => {
  assert.deepEqual(canvasGeometry(1500, "fit", true), { paperWidth: 1180, effectiveZoom: 1, scrollX: false });
  assert.deepEqual(canvasGeometry(320, "fit", false), { paperWidth: 1180, effectiveZoom: .5, scrollX: true });
});

const tabs = ["body", "ledgers", "fields"];
const panes = ["chat", "inspector", "picker", "inspector-empty"];

function check(context, right, expanded) {
  assert.deepEqual(paneLayout({ floatingChatOpen: false, ...context }), {
    bodyView: context.view === "editor" && context.editorTab === "body",
    right,
    expanded,
    chatOpen: right === "chat" || !!context.floatingChatOpen,
  }, JSON.stringify(context));
}

test("模块库只显示对话，不显示编辑器的属性或添加面板", () => {
  for (const rightPane of panes) {
    for (const manual of [false, true]) {
      check({ view: "catalog", editorTab: "body", manual, rightPane, hasSection: true },
        rightPane === "chat" ? "chat" : "hidden", rightPane === "chat");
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

test("浮动对话不占右栏，在编辑器可与属性共存，也可在模块库展开", () => {
  const context = { view: "editor", editorTab: "body", rightPane: "inspector", hasSection: true, floatingChatOpen: true };
  check({ ...context, manual: true }, "inspector", true);
  check({ ...context, manual: false }, "inspector-empty", false);
  check({ ...context, manual: true, view: "catalog" }, "hidden", false);
});

test("停靠对话时适宽重排，桌面字号和缩放值不随面板收放改变", () => {
  for (let screen = 1154; screen <= 2400; screen += 4) {
    const dock = paneGeometry(screen, 800, true);
    if (!dock.canSideBySide) continue;
    const available = screen - dock.outlineWidth - 8 - dock.width - 64;
    for (const width of [available, available + dock.width / 2, available + dock.width]) {
      assert.deepEqual(canvasGeometry(width, "fit", false), {
        paperWidth: width, effectiveZoom: 1, scrollX: false,
      });
    }
  }
});
