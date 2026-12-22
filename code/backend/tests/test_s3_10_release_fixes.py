"""#138: a disconnect keeps the choices, erase waits for the scheduled sync, error pages."""

from __future__ import annotations

import json

import pytest

from canvas_getter import schedule
from canvas_getter.setup import SyncChoices
from canvas_getter.user import User
from canvas_getter.web.server import WebServer
from fakes import TOKEN, URL, FakeCanvas

SECRET = "s" * 64


@pytest.fixture(autouse=True)
def lock_home(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "home_dir", lambda: tmp_path / "home")


@pytest.fixture
def user(tmp_path) -> User:
    user = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    user.save_choices(SyncChoices(courses=[101], parts={"files"}, schedule="daily", past_terms=True))
    return user


def _server(user: User):
    user.storage_path.mkdir(parents=True, exist_ok=True)
    server = WebServer(user.storage_path, secret=SECRET, user=user)
    return server, server.app.test_client()


def test_choices_survive_a_disconnect_with_the_key_gone_and_schedule_off(user):
    assert user.disconnect()
    assert not user.config_file.exists()
    for path in user.config_file.parent.iterdir():
        assert TOKEN not in path.read_text()
    with FakeCanvas():
        assert user.connect_canvas(URL, TOKEN)
    choices = user.load_choices()
    assert (choices.courses, choices.parts, choices.past_terms) == ([101], {"files"}, True)
    assert choices.schedule == "off"
    assert not user.choices_file.exists()


def test_erase_after_a_disconnect_leaves_no_choices(user):
    user.disconnect()
    assert user.choices_file.exists()
    assert user.delete_all_data()
    assert not user.choices_file.exists()


def test_the_connect_page_says_an_expired_key_needs_no_disconnect(user):
    _, client = _server(user)
    assert "You do not need to disconnect" in client.get(f"/{SECRET}/setup/connect").text


def test_erase_waits_for_the_scheduled_sync_and_releases_its_own_lock(user):
    server, client = _server(user)
    form = {"csrf_token": server.csrf_token, "confirm": "yes"}
    held = schedule.acquire_lock()
    assert held is not None
    page = client.post(f"/{SECRET}/erase", data=form, follow_redirects=True).text
    assert "automatic sync is running, so nothing was erased" in page
    assert user.config_file.exists() and user.storage_path.is_dir()
    schedule.release_lock(held)
    client.post(f"/{SECRET}/erase", data=form)
    assert not user.config_file.exists()
    assert schedule.acquire_lock() is not None


def test_an_old_tab_gets_a_styled_page_that_says_what_to_do(user):
    _, client = _server(user)
    response = client.post(f"/{SECRET}/disconnect", data={"csrf_token": "old"})
    assert response.status_code == 403
    assert "was restarted" in response.text and "nothing was changed" in response.text
    assert f'href="/{SECRET}/setup"' in response.text and "style.css" in response.text
    assert user.config_file.exists()


@pytest.mark.parametrize("path", ["/", "/wrong/", "/wrong/setup", f"/{SECRET[:-1]}/"])
def test_a_request_without_the_private_code_is_never_told_it(user, path):
    _, client = _server(user)
    response = client.get(path)
    assert response.status_code == 403
    assert "<h1>" in response.text and SECRET not in response.text


def test_a_missing_page_and_a_crash_have_a_link_home(user, monkeypatch):
    server, client = _server(user)
    missing = client.get(f"/{SECRET}/nothing-here")
    assert missing.status_code == 404 and f'href="/{SECRET}/"' in missing.text

    def crash():
        raise RuntimeError(json.dumps("boom"))
    monkeypatch.setattr(server, "folder_problem", crash)
    broken = client.get(f"/{SECRET}/")
    assert broken.status_code == 500
    assert "Something went wrong" in broken.text and f'href="/{SECRET}/"' in broken.text
    assert "boom" not in broken.text


def test_a_search_that_breaks_does_not_say_there_are_no_matches(user, monkeypatch):
    server, client = _server(user)

    class Broken:
        def search(self, *args, **kwargs):
            raise RuntimeError("damaged index")

        def meaning_off_reason(self):
            return None
    monkeypatch.setattr(server, "_search_index", Broken)
    page = client.get(f"/{SECRET}/search?q=exam").text
    assert "Search is not working right now" in page and "Nothing in your archive" not in page
