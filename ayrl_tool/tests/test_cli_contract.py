"""STATUS-line / exit-code contract tests for run_weekly_auto.py.

launchd and the log-grepping callers depend on the exact STATUS strings
and exit codes, so lock them down with canned WeeklyResults (no CBS, no
SMTP, no notifications).
"""

import sys
from datetime import datetime

import pytest

import run_weekly_auto
import weekly


@pytest.fixture(autouse=True)
def _mute_notify(monkeypatch):
    monkeypatch.setattr(run_weekly_auto, "notify", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _isolated_sent_marker(monkeypatch, tmp_path):
    # Never touch the real marker: a test SENT would record this week as
    # already sent and the next live run would exit DUPLICATE.
    monkeypatch.setattr(run_weekly_auto, "SENT_MARKER_PATH",
                        tmp_path / "last_sent.json")


@pytest.fixture(autouse=True)
def _pin_today_in_season(monkeypatch):
    # With no --week-ending the runner reports the most recent Sunday. Pin
    # "now" to mid-season so the season guard lets these contract tests
    # through whatever the real date is.
    real = weekly.compute_week_window

    def _pinned(week_ending=None, today=None):
        return real(week_ending, today=today or datetime(2026, 5, 18, 3, 0))

    monkeypatch.setattr(weekly, "compute_week_window", _pinned)


@pytest.fixture(autouse=True)
def _clean_argv(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["run_weekly_auto.py"])


def _result(status, **kw):
    res = weekly.WeeklyResult(status=status)
    res.week_label = kw.pop("week_label", "May 17")
    for k, v in kw.items():
        setattr(res, k, v)
    return res


def _run_main(monkeypatch, capsys, result,
              email_ok=True, persist_called=None):
    monkeypatch.setattr(weekly, "run_weekly", lambda **kw: result)
    if email_ok:
        monkeypatch.setattr(weekly, "send_report_email", lambda r: None)
    else:
        def _boom(r):
            raise RuntimeError("Could not read Gmail app password from Keychain.")
        monkeypatch.setattr(weekly, "send_report_email", _boom)
    calls = []
    monkeypatch.setattr(weekly, "persist_balances",
                        lambda r, **kw: calls.append(r) or {})
    with pytest.raises(SystemExit) as exc:
        run_weekly_auto.main()
    out = capsys.readouterr().out
    if persist_called is not None:
        assert bool(calls) == persist_called
    return exc.value.code, out


def test_sent_contract(monkeypatch, capsys):
    res = _result(weekly.STATUS_OK, message="week 'May 17', 2 move rows",
                  total_fees=30.0, xlsx_path=None)
    code, out = _run_main(monkeypatch, capsys, res, persist_called=True)
    assert code == 0
    assert "STATUS: SENT" in out


def test_no_cbs_contract(monkeypatch, capsys):
    res = _result(weekly.STATUS_NO_CBS, message="CBS session unavailable.")
    code, out = _run_main(monkeypatch, capsys, res, persist_called=False)
    assert code == 2
    assert "STATUS: NO_CBS" in out
    assert "STATUS: SENT" not in out


def test_no_data_contract(monkeypatch, capsys):
    res = _result(weekly.STATUS_NO_DATA, message="No FAAB-batch adds")
    code, out = _run_main(monkeypatch, capsys, res, persist_called=False)
    assert code == 3
    assert "STATUS: NO_DATA" in out


def test_qa_fail_contract(monkeypatch, capsys):
    res = _result(weekly.STATUS_QA_FAIL,
                  qa_problems=["Gems units out of range (105)"])
    code, out = _run_main(monkeypatch, capsys, res, persist_called=False)
    assert code == 4
    assert "STATUS: QA_FAIL" in out
    assert "units out of range" in out


def test_email_failure_is_error(monkeypatch, capsys):
    res = _result(weekly.STATUS_OK, total_fees=0.0)
    code, out = _run_main(monkeypatch, capsys, res, email_ok=False,
                          persist_called=False)
    assert code == 1
    assert "STATUS: ERROR" in out


def test_rejected_app_password_is_clean_error(monkeypatch, capsys):
    import smtplib
    res = _result(weekly.STATUS_OK, total_fees=0.0)
    monkeypatch.setattr(weekly, "run_weekly", lambda **kw: res)

    def _rejected(r):
        raise smtplib.SMTPAuthenticationError(535, b"BadCredentials")
    monkeypatch.setattr(weekly, "send_report_email", _rejected)
    calls = []
    monkeypatch.setattr(weekly, "persist_balances",
                        lambda r, **kw: calls.append(r) or {})
    monkeypatch.setattr(run_weekly_auto, "record_sent",
                        lambda *a: calls.append("marker"))
    with pytest.raises(SystemExit) as exc:
        run_weekly_auto.main()
    out = capsys.readouterr().out
    assert exc.value.code == 1
    assert "rejected the app password" in out
    assert "Traceback" not in out
    assert "STATUS: ERROR" in out
    assert not calls          # no sent marker, no persisted balances


@pytest.mark.parametrize("cbs_ok,smtp_ok,code,status", [
    (True, True, 0, "STATUS: CHECK_OK"),
    (True, False, 6, "STATUS: CHECK_FAIL"),
    (False, True, 6, "STATUS: CHECK_FAIL"),
])
def test_check_contract(monkeypatch, capsys, cbs_ok, smtp_ok, code, status):
    import scraper
    monkeypatch.setattr(sys, "argv", ["run_weekly_auto.py", "--check"])
    monkeypatch.setattr(scraper, "session_from_browser",
                        lambda: object() if cbs_ok else None)
    monkeypatch.setattr(scraper, "verify_session", lambda s: True)
    monkeypatch.setattr(weekly, "check_smtp_login",
                        lambda: (smtp_ok, "detail"))

    def _never(**kw):
        raise AssertionError("--check must not run the pipeline")
    monkeypatch.setattr(weekly, "run_weekly", _never)
    with pytest.raises(SystemExit) as exc:
        run_weekly_auto.main()
    assert exc.value.code == code
    assert status in capsys.readouterr().out


def test_check_smtp_login_rejects_bad_password(monkeypatch):
    import smtplib

    class _FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, user, pw):
            raise smtplib.SMTPAuthenticationError(535, b"BadCredentials")
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTP)
    ok, detail = weekly.check_smtp_login(smtp_password="not-the-password")
    assert ok is False
    assert "rejected" in detail


def test_reclass_flag_parsing():
    parsed = run_weekly_auto.parse_reclass(
        ["Gems:Brady Singer:BL", "Bombers:X Y", "badspec"])
    assert parsed == [
        {"team": "Gems", "player": "Brady Singer", "label": "BL"},
        {"team": "Bombers", "player": "X Y", "label": "IL"},
    ]


def test_week_ending_flag_passthrough(monkeypatch, capsys):
    seen = {}

    def _capture(**kw):
        seen.update(kw)
        return _result(weekly.STATUS_NO_DATA, message="nothing")

    monkeypatch.setattr(weekly, "run_weekly", _capture)
    monkeypatch.setattr(sys, "argv",
                        ["run_weekly_auto.py", "--week-ending", "05/17/2026",
                         "--reclass-il", "Gems:Brady Singer:BL"])
    with pytest.raises(SystemExit):
        run_weekly_auto.main()
    assert seen["week_ending"] == "05/17/2026"
    assert seen["reclass"] == [
        {"team": "Gems", "player": "Brady Singer", "label": "BL"}]
    assert seen["dry_run"] is False


@pytest.mark.parametrize("week_ending", ["10/04/2026", "01/03/2027", "03/21/2027"])
def test_season_guard_blocks_offseason(monkeypatch, capsys, week_ending):
    called = []
    monkeypatch.setattr(weekly, "run_weekly", lambda **kw: called.append(kw))
    monkeypatch.setattr(sys, "argv",
                        ["run_weekly_auto.py", "--week-ending", week_ending])
    with pytest.raises(SystemExit) as exc:
        run_weekly_auto.main()
    assert exc.value.code == 3
    assert "STATUS: NO_DATA" in capsys.readouterr().out
    assert not called


@pytest.mark.parametrize("week_ending", ["09/27/2026", "03/28/2027", "09/26/2027"])
def test_season_guard_allows_season_weeks(monkeypatch, capsys, week_ending):
    seen = {}

    def _capture(**kw):
        seen.update(kw)
        return _result(weekly.STATUS_NO_DATA, message="nothing")

    monkeypatch.setattr(weekly, "run_weekly", _capture)
    monkeypatch.setattr(sys, "argv",
                        ["run_weekly_auto.py", "--week-ending", week_ending])
    with pytest.raises(SystemExit):
        run_weekly_auto.main()
    assert seen["week_ending"] == week_ending


def test_email_subject_uses_window_year():
    res = _result(weekly.STATUS_OK, window_start=datetime(2027, 4, 5))
    assert weekly._result_year(res) == 2027
