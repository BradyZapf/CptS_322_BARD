"""#136: the light OCR engine, the student's pick, the one-click setup, the time limit. Engines and downloads are fakes; one test really reads with RapidOCR where
it is installed."""

from __future__ import annotations

import io
import threading

import pytest

from canvas_getter import cli, models, ocr, schedule, setup
from canvas_getter.user import User
from canvas_getter.web import extras
from canvas_getter.web.server import WebServer
from fakes import TOKEN, URL, FakeCanvas, FakeOcr, mixed_pdf, scanned_pdf

REAL_LIGHT_INSTALLED = ocr._light_installed  # before conftest's no_real_ocr replaces it
REAL_FIND_ENGINE = ocr.find_engine
WAIT = 30


@pytest.fixture(autouse=True)
def safe_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(schedule, "home_dir", lambda: home)
    monkeypatch.setenv("CANVAS_GETTER_MODEL_DIR", str(tmp_path / "models"))


@pytest.fixture
def computer(monkeypatch):
    """What this computer has; each test changes it."""
    now = {"light": True, "extra": False, "model": False}
    monkeypatch.setattr(ocr, "_light_installed", lambda: now["light"])
    monkeypatch.setattr(ocr, "_extra_installed", lambda: now["extra"])
    monkeypatch.setattr(ocr, "model_downloaded", lambda: now["model"])
    monkeypatch.setattr(ocr, "find_engine", REAL_FIND_ENGINE)
    return now


@pytest.fixture
def user(tmp_path) -> User:
    u = User(tmp_path / "Canvas Getter", tmp_path / "cfg" / "config.json")
    with FakeCanvas():
        assert u.connect_canvas(URL, TOKEN)
    return u


def web(user: User):
    user.storage_path.mkdir(parents=True, exist_ok=True)
    server = WebServer(user.storage_path, secret="s" * 64, user=user)
    client = server.app.test_client()

    def post(action: str, **form):
        return client.post(f"/{server.secret}/{action}", data={"csrf_token": server.csrf_token, **form})

    def get(path: str) -> str:
        answer = client.get(f"/{server.secret}/{path}")
        assert answer.status_code == 200
        return answer.data.decode()
    return server, post, get


# ------------------------------------------------------------------ which engine


@pytest.mark.parametrize("light, extra, model, saved, chosen", [
    (True, False, False, "", "light"),
    (True, True, True, "", "accurate"),  # a Python install that already used it
    (True, True, True, "light", "light"),
    (True, True, False, "", "light"),
    (True, True, False, "accurate", ""),  # picked, not set up: scans wait
    (True, False, False, "accurate", "light"),  # this copy cannot have it
    (False, True, True, "light", "accurate"),
    (False, False, False, "", ""),
])
def test_the_picked_engine_is_the_one_used(computer, light, extra, model, saved, chosen):
    computer.update(light=light, extra=extra, model=model)
    assert ocr.chosen_engine(saved) == chosen


def test_a_setup_that_did_not_finish_is_not_used(computer):
    computer.update(extra=True, model=True)
    ocr.record_check(ocr.ACCURATE, False)  # the app closed mid-download
    assert ocr.chosen_engine("accurate") == "" and extras.engine_state("accurate") == "failed"
    ocr.record_check(ocr.ACCURATE, True)
    assert ocr.chosen_engine("accurate") == "accurate" and extras.engine_state("accurate") == "ready"


def test_ready_needs_a_passed_check(computer):
    assert extras.engine_state("light") == "needed"
    ocr.record_check(ocr.LIGHT, False)
    assert extras.engine_state("light") == "failed"


def test_the_pick_is_saved_beside_the_config_and_junk_is_ignored(tmp_path):
    config = tmp_path / "config.json"
    assert ocr.saved_engine(config) == ""
    ocr.save_engine(config, "on")
    assert ocr.saved_engine(config) == ""
    ocr.save_engine(config, "accurate")
    assert ocr.saved_engine(config) == "accurate"


# ------------------------------------------------------------------ the page


def test_the_page_offers_both_and_light_has_nothing_to_download(computer, user):
    computer.update(extra=True)
    _, _, get = web(user)
    page = " ".join(get("setup/settings").split())
    assert "Set up Light (nothing to download)" in page and "Download (about 1.7 GB)" in page
    assert "about 56% of handwritten words" in page and "4.5 GB of memory" in page
    assert 'value="off" checked' in page


def test_the_installed_app_has_light_and_says_accurate_comes_later(computer, user, monkeypatch):
    monkeypatch.setattr(extras, "installed_app", lambda: True)
    _, post, get = web(user)
    page = get("setup/settings")
    assert 'value="accurate"' not in page
    assert "much better on handwriting, is coming in a later update." in page
    assert post("setup/download", kind="ocr", engine="accurate").status_code == 409


def test_a_download_with_no_room_says_so_before_it_starts(computer, monkeypatch):
    computer.update(extra=True)
    monkeypatch.setattr(extras.shutil, "disk_usage", lambda where: type("D", (), {"free": 10})())
    monkeypatch.setattr(ocr, "download_and_check", lambda *a, **k: pytest.fail("it downloaded"))
    lines: list[str] = []
    assert extras._download_ocr(lines.append, lambda line: None) is False
    assert "not enough free disk space" in lines[-1] and "Click Download again" in lines[-1]
    assert ocr.checked("accurate") is False


def test_one_click_saves_the_pick_turns_ocr_on_and_checks_it(computer, user, monkeypatch):
    ran = []
    monkeypatch.setattr(ocr, "check_light", lambda say: ran.append(1) or ocr.record_check("light", True) or 0)
    server, post, get = web(user)
    assert post("setup/download", kind="ocr", engine="light").status_code == 303
    assert server.download_job.wait("ocr", WAIT)
    assert ran and user.load_choices().ocr is True and ocr.saved_engine(user.config_file) == "light"
    assert ">Ready.</p>" in get("setup/settings")
    assert "Light (adds a few seconds per scanned page)" in " ".join(get("setup/first-sync").split())


def test_first_sync_says_when_the_setup_is_still_running(computer, user):
    computer.update(extra=True)
    gate = threading.Event()
    server, post, get = web(user)
    server.download_job = extras.DownloadJob({"ocr": lambda say, progress: gate.wait(WAIT), "meaning": None})
    try:
        post("setup/download", kind="ocr", engine="accurate")
        page = " ".join(get("setup/first-sync").split())
        assert "still being set up" in page and "Start sync without reading scans" in page
        assert 'data-status-url=' in page
    finally:
        gate.set()


def test_saving_off_turns_it_off_and_keeps_the_pick(computer, user):
    ocr.save_engine(user.config_file, "light")
    user.save_choices(setup.SyncChoices(ocr=True))
    _, post, _get = web(user)
    post("setup/settings", part="files", every="off", ocr="off")
    assert user.load_choices().ocr is False and ocr.saved_engine(user.config_file) == "light"


# ------------------------------------------------------------------ the sync


def sync_with(user: User, fc: FakeCanvas, monkeypatch) -> str:
    monkeypatch.setattr(cli, "User", lambda: user)
    assert cli.main(["sync"]) == 0  # what the scheduler runs
    return "".join(p.read_text(encoding="utf-8") for p in user.storage_path.rglob("*.md"))


def test_scans_skipped_during_setup_are_read_later_without_downloading_again(computer, user, monkeypatch):
    computer.update(extra=True, model=False)
    ocr.save_engine(user.config_file, "accurate")
    user.save_choices(setup.SyncChoices(ocr=True))
    with FakeCanvas() as fc:
        fc.course(1).file("notes.pdf", scanned_pdf())
        monkeypatch.setattr(user, "load_connection", lambda: fc.connection())
        assert "Photosynthesis" not in sync_with(user, fc, monkeypatch)
        computer.update(model=True)
        downloads = fc.download_count() if hasattr(fc, "download_count") else None
        monkeypatch.setattr(ocr, "find_engine", lambda saved="": FakeOcr("Photosynthesis lecture notes, page one"))
        assert "Photosynthesis" in sync_with(user, fc, monkeypatch)
        assert downloads is None or fc.download_count() == downloads


def test_the_scheduled_sync_uses_the_picked_engine(computer, user, monkeypatch):
    seen = []
    monkeypatch.setattr(ocr, "find_engine", lambda saved="": seen.append(saved) or ocr.MissingOcr())
    ocr.save_engine(user.config_file, "light")
    user.save_choices(setup.SyncChoices(ocr=True))
    with FakeCanvas() as fc:
        fc.course(1).page("Welcome", "<p>Hi.</p>")
        monkeypatch.setattr(user, "load_connection", lambda: fc.connection())
        sync_with(user, fc, monkeypatch)
    assert seen == ["light"]


# ------------------------------------------------------------------ the real light engine


def test_the_light_engine_really_reads_a_drawn_scan(computer, monkeypatch):
    if not REAL_LIGHT_INSTALLED():
        pytest.skip("RapidOCR is not installed on this computer")
    monkeypatch.setattr(ocr, "_light_installed", REAL_LIGHT_INSTALLED)
    lines: list[str] = []
    assert ocr.check_light(lines.append) == 0, lines
    assert ocr.checked("light") is True


# ------------------------------------------------------------------ page numbers and the header


@pytest.mark.parametrize("engine, label", [("rapidocr", " Read by: Light."),
                                           ("xiaomi-ocr", " Read by: Accurate.")])
def test_every_page_of_an_ocr_pdf_is_numbered_and_the_header_names_the_engine(tmp_path, engine, label):
    path = tmp_path / "mixed.pdf"
    path.write_bytes(mixed_pdf("A typed page about osmosis"))
    reader = FakeOcr("A scanned page about photosynthesis")
    reader.name = engine
    f = models.CourseFile(item_id=1, title="mixed", course_code="DEMO-101", file_name=path.name,
                          local_path=path.name)
    assert f.extract_text(path, reader) is True
    md = (tmp_path / "mixed.pdf.md").read_text(encoding="utf-8")
    assert md.startswith(models.OCR_HEADER + label + "\n\n[page 1]\n")
    assert "\n[page 2]\n" in md
    assert models.split_ocr_header(md) == (True, f.text)
    f.check_still_readable(path, reader)
    assert f.status_reason == models.OCR_REASON  # the longer header still means "made by OCR"


def test_the_old_header_still_counts_and_page_lines_are_not_letters(tmp_path):
    assert models.split_ocr_header(f"{models.OCR_HEADER}\n\nwords") == (True, "words")
    assert models.split_ocr_header("> Text read from a scan\nwords")[0] is False
    path = tmp_path / "scan.pdf"
    path.write_bytes(scanned_pdf())
    f = models.CourseFile(item_id=1, title="scan", course_code="DEMO-101", file_name=path.name,
                          local_path=path.name)
    f.extract_text(path, FakeOcr("ab"))  # "[page 1]" must not push it over the letter minimum
    assert not (tmp_path / "scan.pdf.md").exists()


# ------------------------------------------------------------------ the time limit and resume


class Pages:
    """An engine that reads page after page and counts what it was asked for."""

    name = "rapidocr"

    def __init__(self):
        self.read = 0

    def read_image(self, image, timeout=None):
        self.read += 1
        return f"Lecture words about osmosis, reading number {self.read}"


def scan_of(tmp_path, pages: int):
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.append(PdfReader(io.BytesIO(scanned_pdf())))
    path = tmp_path / "long.pdf"
    writer.write(path)
    return path


def course_file(path):
    return models.CourseFile(item_id=1, title="long", course_code="DEMO-101", file_name=path.name,
                             local_path=path.name)


def pages_of_a_minute(engine, budget):
    clock = iter(range(0, 10_000_000, 60)).__next__  # every look at the clock is a minute later
    return ocr.OcrReader(engine, budget=budget, clock=clock)


def test_a_long_pdf_stops_at_the_limit_and_goes_on_without_rereading(tmp_path):
    pytest.importorskip("pypdfium2", reason="needs the [ocr] extra")
    path, engine = scan_of(tmp_path, 5), Pages()
    f = course_file(path)
    assert f.extract_text(path, pages_of_a_minute(engine, 120)) is True
    md = (tmp_path / "long.pdf.md").read_text(encoding="utf-8")
    assert engine.read == 2 and "[page 3]\n(not read yet)" in md
    assert f.status_reason == "3 pages waiting for the next sync" and not models.is_partly_read(f)
    assert ocr.waiting_in(tmp_path.parent) == (1, 3) or ocr.unfinished(path) == 3

    f = course_file(path)
    assert f.check_still_readable(path, pages_of_a_minute(engine, None)) is True
    md = (tmp_path / "long.pdf.md").read_text(encoding="utf-8")
    assert engine.read == 5 and "not read yet" not in md and "reading number 1\n" in md
    assert f.status_reason == models.OCR_REASON
    assert ocr.unfinished(path) == 0 and not (tmp_path / ocr.PAGES_DIR).exists()


def test_with_no_time_left_nothing_is_lost_and_turning_ocr_off_keeps_what_was_read(tmp_path):
    pytest.importorskip("pypdfium2", reason="needs the [ocr] extra")
    path = scan_of(tmp_path, 3)
    f = course_file(path)
    assert f.extract_text(path, pages_of_a_minute(Pages(), 0)) is False
    assert f.status == models.FileStatus.SAVED and ocr.unfinished(path) == 3
    f.check_still_readable(path, pages_of_a_minute(Pages(), 60))
    f = course_file(path)
    assert f.check_still_readable(path, ocr.MissingOcr("off")) is False
    assert "number 1" in (tmp_path / "long.pdf.md").read_text(encoding="utf-8")
    assert f.status_reason == "2 pages waiting for the next sync"


def test_a_changed_file_starts_over(tmp_path):
    path = scan_of(tmp_path, 2)
    ocr.save_pages(path, [0, 1], {0: "old words"})
    assert ocr.load_pages(path) == {0: "old words"}
    path.write_bytes(path.read_bytes() + b" ")
    assert ocr.load_pages(path) == {} and ocr.unfinished(path) == 0


def test_current_courses_are_read_before_past_ones():
    from canvas_getter.sync import SyncCoursework
    from fakes import course

    past, current = course(2), course(1)

    class Connection:
        def get_courses(self, term=None, all_terms=False):
            return [past, current]

    class Index:
        def done_courses(self):
            return {}

        def graded_courses(self, version):
            return set()
    sync = SyncCoursework.__new__(SyncCoursework)
    sync.connection, sync.index, sync._onetime_ids = Connection(), Index(), set()
    sync.choices = setup.SyncChoices(courses=[past.course_id, current.course_id])
    chosen = sync._choose_courses([current], report=None)
    assert [c.course_id for c in chosen] == [current.course_id, past.course_id]


@pytest.mark.parametrize("pages, engine, limit, every, words", [
    (0, "light", 60, "daily", "shows after a sync that reads scans. This computer reads 100 pages in about 4 minutes"),
    (100, "light", 60, "daily", "About 100 pages waiting, about 4 minutes of reading: about 1 day at 1 hour a day."),
    (2900, "accurate", 60, "daily", "about 24 hours of reading: about 25 days at 1 hour a day."),
    (2900, "accurate", 180, "weekly", "about 9 weeks at 3 hours a week."),
    (2900, "accurate", 60, "off", "about 25 syncs of 1 hour each."),
    (2900, "accurate", 0, "daily", "About 2,900 pages waiting, about 24 hours of reading."),
])
def test_the_estimate_in_words(pages, engine, limit, every, words):
    text = extras.estimate(pages, engine, limit, every)
    assert words in text
    assert ("probably not a good fit" in text) == (pages == 2900)


def test_the_estimate_shows_only_when_reading_scans_is_on(computer, user):
    _, post, get = web(user)
    assert 'id="ocr-estimate"' not in get("setup/settings") + get("setup/first-sync")
    post("setup/settings", part="files", every="off", ocr="light", ocr_limit="180")
    assert ocr.saved_limit(user.config_file) == 180
    assert 'id="ocr-estimate"' in get("setup/settings") and 'id="ocr-estimate"' in get("setup/first-sync")
    assert '<option value="180" selected>3 hours</option>' in get("setup/settings")


def test_the_limit_is_one_hour_unless_picked(tmp_path):
    config = tmp_path / "config.json"
    assert ocr.saved_limit(config) == 60
    ocr.save_limit(config, 0)
    assert ocr.saved_limit(config) == 0
    ocr.save_limit(config, 7)
    assert ocr.saved_limit(config) == 0


# ------------------------------------------------------------------ a failure partway through


class FailsOn(Pages):
    def __init__(self, bad: int):
        super().__init__()
        self.bad, self.asked = bad, 0

    def read_image(self, image, timeout=None):
        self.asked += 1
        if self.asked == self.bad:
            raise ValueError("broken page")
        return super().read_image(image, timeout)


def test_a_page_that_fails_later_keeps_the_finished_ones_and_is_reported(tmp_path):
    pytest.importorskip("pypdfium2", reason="needs the [ocr] extra")
    from canvas_getter.sync import SyncCoursework

    archive = tmp_path / "archive"
    archive.mkdir()
    data = scan_of(tmp_path, 4).read_bytes()
    with FakeCanvas() as fc:
        fc.course(1).file("long.pdf", data)
        first = SyncCoursework(fc.connection(), archive, ocr=pages_of_a_minute(Pages(), 60)).sync()
        assert not any("long.pdf" in what for what, _ in first.missed)  # waiting is not an error
        engine = FailsOn(2)  # the second page it is asked for now: page 3
        report = SyncCoursework(fc.connection(), archive, ocr=pages_of_a_minute(engine, None)).sync()
        (md,) = archive.rglob("long*.pdf.md")
        text = md.read_text(encoding="utf-8")
        assert engine.asked == 3 and text.count("reading number") == 3 and "[page 3]\n(not read)" in text
        (why,) = [reason for what, reason in report.missed if "long.pdf" in what]
        assert why == "1 of 4 pages not read: OCR failed (ValueError)"
        again = SyncCoursework(fc.connection(), archive, ocr=pages_of_a_minute(FailsOn(1), None)).sync()
        assert any(reason == why for _, reason in again.missed)
        assert md.read_text(encoding="utf-8") == text and ocr.waiting_in(archive) == (0, 0)


def test_every_passage_of_a_long_page_keeps_its_page_number():
    from canvas_getter.semantic import split_text

    long = " ".join(f"Sentence {n} about osmosis in cells." for n in range(80))
    passages = split_text(models.page_marked(["A short first page.", long]))
    assert passages[0].startswith("[page 1]") and len(passages) > 3
    assert all(p.startswith("[page 2]") for p in passages[1:]), passages[1:]
