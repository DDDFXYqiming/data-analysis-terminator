from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "terminator" / "api" / "settings_routes.py"
FORM = ROOT / "web" / "src" / "components" / "SettingsForm.tsx"
CSS = ROOT / "web" / "src" / "index.css"
OPENAPI = ROOT / "web" / "openapi.json"
GEN = ROOT / "web" / "src" / "api-types.gen.ts"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_effective_includes_es_fields() -> None:
    app = _read(APP)
    assert '"ES_URL": yaml_io.safe_endpoint(live.es_url)' in app
    assert '"ES_INDEX": live.es_index' in app
    assert '"ES_VERIFY_CERTS": live.es_verify_certs' in app


def test_settings_response_model_declares_es_fields() -> None:
    app = _read(APP)
    at = app.find("class SettingsEffectiveModel")
    assert at >= 0
    block = app[at:at + 1200]
    assert "ES_URL: str | None = None" in block
    assert "ES_INDEX: str | None = None" in block
    assert "ES_VERIFY_CERTS: bool | None = None" in block


def test_settings_form_shows_current_es_effective_values() -> None:
    form = _read(FORM)
    assert 'g.key === "es" && payload.effective' in form
    assert "当前生效" in form
    assert 'className="settings-effective"' in form


def test_published_openapi_and_gen_types_know_es_fields() -> None:
    spec = _read(OPENAPI)
    at = spec.find('"SettingsEffectiveModel"')
    block = spec[at:at + 4000]
    for key in ('"ES_URL"', '"ES_INDEX"', '"ES_VERIFY_CERTS"'):
        assert key in block, f"openapi.json 的 SettingsEffectiveModel 缺 {key}"
    gen = _read(GEN)
    at = gen.find("SettingsEffectiveModel: {")
    block = gen[at:at + 1200]
    assert "ES_URL?: string | null" in block
    assert "ES_INDEX?: string | null" in block
    assert "ES_VERIFY_CERTS?: boolean | null" in block


def test_css_for_effective_row() -> None:
    css = _read(CSS)
    assert ".settings-effective {" in css
    assert ".settings-effective code {" in css
