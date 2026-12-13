from datetime import date

from app.services.analytics import build_report, csv_report


def test_period_and_midnight_mean_and_missing_days():
    rows = [
        ('2026-12-10', '23:50', '07:50', 480),
        ('2026-12-11', '00:10', '07:10', 420),
        ('2026-11-01', '23:00', '07:00', 480),
    ]
    report = build_report(rows, date(2026, 12, 12), days=7)
    assert report['sample_count'] == 2
    assert report['average_start'] == '00:00'
    assert report['average_end'] == '07:30'
    assert report['average_minutes'] == 450
    assert report['deficit_minutes'] == 60
    assert len(report['calendar']) == 7
    assert list(report['calendar'].values())[-1] is None


def test_csv_handles_empty_report():
    assert csv_report([]).decode('utf-8-sig').splitlines() == [
        'Дата;Начало;Окончание;Минуты'
    ]


def test_dates_are_grouped_in_configured_timezone():
    from zoneinfo import ZoneInfo
    from app.services.analytics import records_in_period

    rows = [("2026-12-10", "2026-12-10T23:00:00+00:00", "2026-12-11T07:00:00+00:00", 480)]
    day = date(2026, 12, 11)
    assert list(records_in_period(rows, day, day, ZoneInfo("Europe/Moscow")))[0][0] == "2026-12-11"
