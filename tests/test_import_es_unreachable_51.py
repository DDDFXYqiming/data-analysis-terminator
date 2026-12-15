"""ES 连不上时不再只说「先启动 ES」（issue #51）。

现象：ES 没启动时导入报「Elasticsearch 连不上，先启动 ES 再导入」——用户不知道
ES 是什么、装在哪、怎么启动。

查下来 `/api/settings/test-connection?kind=es` 早就存在（设置弹窗里的「测试 ES 连接」），
但导入弹窗打开时不探活，等到点「开始导入」才 503。

改法（`web/src/components/ImportDataModal.tsx` + App 传 `onOpenSettings`）：
- 弹窗一打开就 `testConnection("es", {})` 探活；
- 连不上时弹窗顶部显示 `.import-check-item.blocking` 指引：
  「数据源（Elasticsearch）连不上，现在导入会失败。」+ 人话解释（它是按字段查询的数据库、
  档案的统计和报告都从这里取数）+ 检查地址（默认 http://127.0.0.1:9200）/是否启动 + 诊断原文；
- 指引里带「去设置里检查数据源」按钮，点了关掉导入弹窗并打开设置弹窗；
- ES 正常时不显示任何东西（不误报）。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODAL = ROOT / "web" / "src" / "components" / "ImportDataModal.tsx"
APP = ROOT / "web" / "src" / "App.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_import_modal_probes_es_on_open() -> None:
    src = _read(MODAL)
    assert 'testConnection("es", {})' in src
    assert "setEsCheck" in src


def test_es_down_shows_actionable_guidance() -> None:
    src = _read(MODAL)
    at = src.index("数据源（Elasticsearch）连不上")
    chunk = src[max(0, at - 300): at + 900]
    assert "import-check-item blocking" in chunk
    assert "http://127.0.0.1:9200" in chunk
    assert "诊断：" in chunk
    assert "去设置里检查数据源" in chunk


def test_guidance_only_when_check_failed() -> None:
    src = _read(MODAL)
    assert "esCheck && !esCheck.ok" in src, "可达时不许显示"
    assert "esCheck.ok" not in src.replace("esCheck && !esCheck.ok", ""), "不要有第二处误判"


def test_app_wires_settings_shortcut() -> None:
    app = _read(APP)
    assert "onOpenSettings={() => { setImportOpen(false); setSettingsOpen(true); }}" in app
