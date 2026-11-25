"""Appearance preferences (v16). Per-user theming persisted in the DB
(db.get_preferences / db.set_preferences) and controlled on /settings.

Defaults are futuristic dark + violet accent. Invalid values are
rejected (400, nothing stored); a POST that only carries briefing_time
leaves the appearance choices untouched (v12 backward compat).
"""
import db


def test_defaults_for_a_fresh_user(user):
    assert db.get_preferences(user) == {
        "theme": "dark",
        "accent": "violet",
        "density": "comfortable",
        "font_size": "standard",
        "layout": "standard",
    }


def test_set_preferences_persists_and_merges(user):
    db.set_preferences(user, {"theme": "light", "accent": "cyan"})
    prefs = db.get_preferences(user)
    assert prefs["theme"] == "light"
    assert prefs["accent"] == "cyan"
    # Untouched keys keep their defaults.
    assert prefs["density"] == "comfortable"
    assert prefs["font_size"] == "standard"
    assert prefs["layout"] == "standard"
    # A second, partial update merges onto the first.
    db.set_preferences(user, {"density": "compact"})
    prefs = db.get_preferences(user)
    assert prefs["theme"] == "light"
    assert prefs["density"] == "compact"


def test_preferences_are_per_user(user):
    other = db.create_or_update_user(
        "other@sdsu.edu", b"dummy-enc")
    db.set_preferences(user, {"theme": "high-contrast"})
    assert db.get_preferences(user)["theme"] == "high-contrast"
    assert db.get_preferences(other)["theme"] == "dark"


def test_invalid_preferences_raise_and_store_nothing(user):
    before = db.get_preferences(user)
    for bad in ({"theme": "neon"}, {"accent": "pink"}, {"layout": "grid"},
                {"density": "tiny"}, {"font_size": "huge"},
                {"not_a_key": "dark"}):
        try:
            db.set_preferences(user, bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad}")
    assert db.get_preferences(user) == before


def test_normalize_drops_unknown_keys_and_bad_values():
    assert db.normalize_preferences(None) == db.PREFERENCE_DEFAULTS
    assert db.normalize_preferences("dark") == db.PREFERENCE_DEFAULTS
    merged = db.normalize_preferences(
        {"theme": "light", "accent": "nope", "surprise": "x"})
    assert merged["theme"] == "light"
    assert merged["accent"] == "violet"  # bad value -> default
    assert "surprise" not in merged


def test_settings_page_shows_current_prefs(authed_client, user):
    db.set_preferences(user, {"theme": "light", "accent": "emerald"})
    r = authed_client.get("/settings")
    assert r.status_code == 200
    assert "<option value='light' selected>Light</option>" in r.text
    assert "<option value='emerald' selected>Emerald</option>" in r.text
    assert "Appearance" in r.text
    # The page itself renders with the user's theme.
    assert "data-theme='light'" in r.text
    assert "data-accent='emerald'" in r.text


def test_settings_save_persists_prefs(authed_client, user):
    r = authed_client.post("/settings", data={
        "briefing_time": "07:00", "theme": "light", "accent": "cyan",
        "density": "compact", "font_size": "large", "layout": "focused",
    }, follow_redirects=False)
    assert r.status_code == 303
    prefs = db.get_preferences(user)
    assert prefs == {"theme": "light", "accent": "cyan",
                     "density": "compact", "font_size": "large",
                     "layout": "focused"}
    assert db.get_user(user)["briefing_time"] == "07:00"


def test_settings_bad_pref_is_400_and_unchanged(authed_client, user):
    before = db.get_preferences(user)
    r = authed_client.post("/settings", data={
        "briefing_time": "08:30", "theme": "neon",
    }, follow_redirects=False)
    assert r.status_code == 400
    assert db.get_preferences(user) == before
    assert db.get_user(user)["briefing_time"] == "08:30"


def test_settings_briefing_time_only_keeps_prefs(authed_client, user):
    db.set_preferences(user, {"theme": "light", "accent": "rose"})
    r = authed_client.post("/settings", data={"briefing_time": "09:00"},
                           follow_redirects=False)
    assert r.status_code == 303
    prefs = db.get_preferences(user)
    assert prefs["theme"] == "light"
    assert prefs["accent"] == "rose"
    assert db.get_user(user)["briefing_time"] == "09:00"


def test_briefing_page_renders_with_user_theme(
        authed_client, user, stubbed_engine):
    db.set_preferences(user, {"theme": "light", "accent": "cyan",
                              "layout": "focused"})
    r = authed_client.get("/briefing")
    assert r.status_code == 200
    assert "data-theme='light'" in r.text
    assert "data-accent='cyan'" in r.text
    assert "data-layout='focused'" in r.text
    # Sidebar shell is present (wide screens) and links to Settings.
    assert "class='sidebar'" in r.text
    assert "href='/settings'" in r.text


def test_signed_out_pages_render_the_default_theme(client):
    r = client.get("/")
    assert r.status_code == 200
    # SIGNUP_HTML is a static string with double-quoted attributes.
    assert 'data-theme="dark"' in r.text
    assert 'data-accent="violet"' in r.text
    r = client.get("/demo")
    assert r.status_code == 200
    # page() emits single-quoted attributes.
    assert "data-theme='dark'" in r.text
