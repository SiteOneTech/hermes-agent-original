from fastapi import FastAPI
from starlette.testclient import TestClient

from hermes_cli import web_server
from hermes_cli.dashboard_branding import apply_brand_title, dashboard_brand


def _no_env(monkeypatch):
    monkeypatch.delenv("HERMES_BRAND", raising=False)
    monkeypatch.delenv("HERMES_BRAND_SHORT", raising=False)


def _config(monkeypatch, dashboard: dict):
    monkeypatch.setattr(
        "hermes_cli.config.load_config_readonly", lambda *a, **k: {"dashboard": dashboard}
    )


def test_brand_defaults_to_the_fork_identity(monkeypatch):
    _no_env(monkeypatch)
    _config(monkeypatch, {})

    assert dashboard_brand() == {"name": "Zeus Agent", "short": "ZA"}


def test_blank_env_and_config_values_do_not_blank_the_brand(monkeypatch):
    monkeypatch.setenv("HERMES_BRAND", "   ")
    monkeypatch.setenv("HERMES_BRAND_SHORT", "")
    _config(monkeypatch, {"brand": "", "brand_short": "  "})

    assert dashboard_brand() == {"name": "Zeus Agent", "short": "ZA"}


def test_env_overrides_config_and_default(monkeypatch):
    monkeypatch.setenv("HERMES_BRAND", "  Hackerman 253  ")
    monkeypatch.setenv("HERMES_BRAND_SHORT", "H25")
    _config(monkeypatch, {"brand": "Config Brand", "brand_short": "CB"})

    assert dashboard_brand() == {"name": "Hackerman 253", "short": "H25"}


def test_config_brand_used_when_env_is_absent(monkeypatch):
    _no_env(monkeypatch)
    _config(monkeypatch, {"brand": "Hackerman Agent", "brand_short": "HK"})

    assert dashboard_brand() == {"name": "Hackerman Agent", "short": "HK"}


def test_short_falls_back_to_initials_capped_at_three_chars(monkeypatch):
    _no_env(monkeypatch)
    _config(monkeypatch, {"brand": "hackerman two five three"})

    assert dashboard_brand() == {"name": "hackerman two five three", "short": "HTF"}


def test_single_word_brand_abbreviates_to_its_leading_characters(monkeypatch):
    _no_env(monkeypatch)
    _config(monkeypatch, {"brand": "hackerman"})

    assert dashboard_brand() == {"name": "hackerman", "short": "HAC"}


def test_long_short_override_is_clamped(monkeypatch):
    monkeypatch.setenv("HERMES_BRAND_SHORT", "TOOLONG")
    monkeypatch.delenv("HERMES_BRAND", raising=False)
    _config(monkeypatch, {})

    assert dashboard_brand()["short"] == "TOO"


def test_unreadable_config_still_yields_the_default_brand(monkeypatch):
    _no_env(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("config.yaml is not parseable")

    monkeypatch.setattr("hermes_cli.config.load_config_readonly", boom)

    assert dashboard_brand() == {"name": "Zeus Agent", "short": "ZA"}


def test_apply_brand_title_leaves_the_default_title_byte_identical():
    html = "<html><head><title>Zeus Agent - Dashboard</title></head></html>"

    assert apply_brand_title(html, "Zeus Agent") == html


def test_apply_brand_title_escapes_markup_in_the_name():
    html = "<html><head><title>Zeus Agent - Dashboard</title></head></html>"

    out = apply_brand_title(html, "</title><script>alert(1)</script>")

    assert "<script>alert(1)</script>" not in out
    assert "&lt;/title&gt;&lt;script&gt;" in out


def test_apply_brand_title_is_a_noop_without_a_title_element():
    html = "<html><head></head><body>Dashboard</body></html>"

    assert apply_brand_title(html, "Hackerman") == html


def _mount(tmp_path, monkeypatch, *, title: str = "Zeus Agent - Dashboard") -> FastAPI:
    dist = tmp_path / "web_dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        f"<html><head><title>{title}</title></head><body>Dashboard</body></html>",
        encoding="utf-8",
    )
    monkeypatch.setattr(web_server, "WEB_DIST", dist)
    monkeypatch.delenv("HERMES_SERVE_HEADLESS", raising=False)

    app = FastAPI()
    web_server.mount_spa(app)
    return app


def test_served_index_injects_the_default_brand(tmp_path, monkeypatch):
    _no_env(monkeypatch)
    _config(monkeypatch, {})
    app = _mount(tmp_path, monkeypatch)

    response = TestClient(app).get("/chat")

    assert response.status_code == 200
    assert 'window.__HERMES_BRAND__={"name":"Zeus Agent","short":"ZA"};' in response.text
    assert "<title>Zeus Agent - Dashboard</title>" in response.text


def test_served_index_injects_the_env_brand(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_BRAND", "Hackerman 253")
    monkeypatch.setenv("HERMES_BRAND_SHORT", "H25")
    _config(monkeypatch, {})
    app = _mount(tmp_path, monkeypatch)

    response = TestClient(app).get("/chat")

    assert response.status_code == 200
    assert 'window.__HERMES_BRAND__={"name":"Hackerman 253","short":"H25"};' in response.text
    assert "<title>Hackerman 253 - Dashboard</title>" in response.text
    assert "Zeus" not in response.text


def test_webapp_surface_keeps_the_desktop_renderer_title(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_BRAND", "Hackerman 253")
    monkeypatch.delenv("HERMES_BRAND_SHORT", raising=False)
    _config(monkeypatch, {})
    app = _mount(tmp_path, monkeypatch, title="Hermes")
    app.state.ui_surface = "webapp"
    monkeypatch.setattr("gateway.webapp_listener.bundle_stale_reason", lambda _dist: None)

    response = TestClient(app).get("/chat")

    assert response.status_code == 200
    assert "<title>Hermes</title>" in response.text
    assert "Dashboard</title>" not in response.text


def test_served_index_escapes_a_script_closing_brand(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_BRAND", "bad</script><script>alert(1)</script>")
    monkeypatch.delenv("HERMES_BRAND_SHORT", raising=False)
    _config(monkeypatch, {})
    app = _mount(tmp_path, monkeypatch)

    response = TestClient(app).get("/chat")

    assert response.status_code == 200
    assert "bad<\\/script><script>alert(1)<\\/script>" in response.text
    assert "bad</script><script>alert(1)</script>" not in response.text
