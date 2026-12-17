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
