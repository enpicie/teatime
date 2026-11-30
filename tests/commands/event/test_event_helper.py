import unittest
from datetime import date, datetime, timezone
from zoneinfo import available_timezones

import commands.event.event_helper as event_helper
from commands.event.event_helper import EventInputError
from database.models.event import MAJOR, SERIES, Event


def _series(start="2026-12-07", time="20:00", zone="America/New_York", every="week") -> Event:
    return Event(event_id="k7q2mz", organizer_id="d1", event_type=SERIES, region="north-america",
                 name="Melty Mondays", host="Melty NA", date=start, time=time, timezone=zone, every=every)


def _major(start="2026-12-12", end=None) -> Event:
    return Event(event_id="a1b2c3", organizer_id="d1", event_type=MAJOR, region="asia",
                 name="Evo Japan", host="Evo", date=start, end=end)


def _utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


class TestScheduleRules(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(event_helper.check_date(" 2026-12-07 "), "2026-12-07")
        for bad in ("2026-02-30", "2026-1-7", "07/12/2026", "", None, "2026-12-07T00:00", "２０２６-12-07"):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_date(bad)

    def test_times(self):
        self.assertEqual(event_helper.check_time("00:00"), "00:00")
        self.assertEqual(event_helper.check_time("23:59"), "23:59")
        for bad in ("24:00", "8:00", "20:60", "8pm", "", None, "20:00:00"):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_time(bad)

    def test_timezones(self):
        self.assertEqual(event_helper.check_timezone("Asia/Tokyo"), "Asia/Tokyo")
        self.assertEqual(event_helper.check_timezone("asia/tokyo"), "Asia/Tokyo")
        for bad in ("Mars/Olympus", "", None, "../etc/passwd", "localtime", "EST5"):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_timezone(bad)

    def test_regions_are_the_sites_five_tabs_in_order(self):
        self.assertEqual(list(event_helper.REGIONS), ["north-america", "latam-north", "south-america", "emea", "asia"])
        with self.assertRaises(EventInputError):
            event_helper.check_region("europe")

    def test_every_values(self):
        self.assertEqual(list(event_helper.EVERY), ["week", "2-weeks", "month", "month-last"])
        with self.assertRaises(EventInputError):
            event_helper.check_every("day")

    def test_major_end_not_before_start(self):
        event_helper.check_major_dates("2026-12-12", "2026-12-12")
        event_helper.check_major_dates("2026-12-12", None)
        with self.assertRaises(EventInputError):
            event_helper.check_major_dates("2026-12-12", "2026-12-11")


class TestLinks(unittest.TestCase):
    def test_allowed_links(self):
        for url in ("https://www.start.gg/tournament/x", "https://start.gg", "https://challonge.com/abc",
                    "https://tonamel.com/competition/x", "https://discord.gg/abc", "https://discord.com/invite/abc",
                    "HTTPS://START.GG/x"):
            with self.subTest(url=url):
                self.assertEqual(event_helper.check_link(url), (url, None))

    def test_refused_links(self):
        for url in ("http://start.gg/x", "javascript:alert(1)", "https://start.gg.evil.com/x",
                    "https://evilstart.gg/x", "https://user@start.gg/x", "https://start.gg:8443/x",
                    "https://example.com/?u=https://start.gg", "//start.gg/x", "https://start.gg/a b",
                    "https://start.gg/" + "x" * 200, "https://[::1/"):
            with self.subTest(url=url):
                link, reason = event_helper.check_link(url)
                self.assertIsNone(link)
                self.assertTrue(reason)

    def test_empty_link_is_no_link(self):
        self.assertEqual(event_helper.check_link(""), (None, None))


class TestTextFields(unittest.TestCase):
    def test_caps_are_the_designs(self):
        self.assertEqual((event_helper.NAME_MAX, event_helper.HOST_MAX, event_helper.ABOUT_MAX), (80, 60, 500))

    def test_exactly_at_cap_is_accepted(self):
        fields, notes = event_helper.check_text_fields({"name": "n" * 80, "host": "h" * 60, "about": "a" * 500})
        self.assertEqual((len(fields["name"]), len(fields["host"]), len(fields["about"])), (80, 60, 500))
        self.assertEqual(notes, [])

    def test_empty_optional_fields_become_none(self):
        fields, _ = event_helper.check_text_fields({"name": "n", "host": "h", "about": "  "})
        self.assertEqual((fields["about"], fields["register_url"], fields["community_url"]), (None, None, None))


class TestNextDate(unittest.TestCase):
    def test_weekly(self):
        series = _series("2026-12-07")
        self.assertEqual(event_helper.next_date(series, _utc(2026, 12, 1, 12)), date(2026, 12, 7))
        # Before the anchor date, earlier sessions still count.
        self.assertEqual(event_helper.next_date(series, _utc(2026, 11, 20, 12)), date(2026, 11, 23))
        # On the day, before the session (20:00 New York is 01:00 UTC next day).
        self.assertEqual(event_helper.next_date(series, _utc(2026, 12, 14, 23)), date(2026, 12, 14))
        # On the day, after the session.
        self.assertEqual(event_helper.next_date(series, _utc(2026, 12, 15, 2)), date(2026, 12, 21))

    def test_every_two_weeks_keeps_the_anchors_weeks(self):
        series = _series("2026-12-07", every="2-weeks")
        self.assertEqual(event_helper.next_date(series, _utc(2026, 12, 8, 12)), date(2026, 12, 21))
        self.assertEqual(event_helper.next_date(series, _utc(2026, 11, 25, 12)), date(2026, 12, 7))

    def test_monthly_same_week(self):
        series = _series("2026-12-05", every="month")  # 1st Saturday
        self.assertEqual(event_helper.next_date(series, _utc(2026, 12, 10, 12)), date(2027, 1, 2))
        self.assertEqual(event_helper.next_date(series, _utc(2027, 1, 3, 12)), date(2027, 2, 6))

    def test_fifth_week_counts_as_last(self):
        series = _series("2026-12-29", every="month")  # 5th Tuesday
        self.assertEqual(event_helper.next_date(series, _utc(2027, 1, 1, 12)), date(2027, 1, 26))

    def test_monthly_last(self):
        series = _series("2026-12-01", every="month-last")  # a Tuesday
        self.assertEqual(event_helper.next_date(series, _utc(2026, 12, 2, 12)), date(2026, 12, 29))
        self.assertEqual(event_helper.next_date(series, _utc(2027, 1, 30, 12)), date(2027, 2, 23))

    def test_major(self):
        self.assertEqual(event_helper.next_date(_major("2026-12-12", "2026-12-13"), _utc(2026, 12, 13, 12)), date(2026, 12, 12))
        self.assertIsNone(event_helper.next_date(_major("2026-12-12", "2026-12-13"), _utc(2026, 12, 14, 12)))
        self.assertIsNone(event_helper.next_date(_major("2026-12-12"), _utc(2026, 12, 13, 12)))


class TestDescriptions(unittest.TestCase):
    def test_series_schedules(self):
        cases = {
            "week": "Every Monday, 20:00 America/New_York",
            "2-weeks": "Every other Monday, 20:00 America/New_York",
            "month": "The 1st Monday of each month, 20:00 America/New_York",
            "month-last": "The last Monday of each month, 20:00 America/New_York",
        }
        for every, expected in cases.items():
            with self.subTest(every=every):
                self.assertEqual(event_helper.describe_schedule(_series(every=every)), expected)

    def test_major_dates(self):
        self.assertEqual(event_helper.describe_schedule(_major("2026-12-12")), "Sat 12 Dec 2026")
        self.assertEqual(event_helper.describe_schedule(_major("2026-12-12", "2026-12-13")),
                         "Sat 12 Dec 2026 to Sun 13 Dec 2026")


class TestModal(unittest.TestCase):
    def test_modal_has_five_fields_within_discords_limits(self):
        modal = event_helper.build_event_modal("event-new-series|x", "New series").to_dict()
        self.assertEqual(modal["type"], 9)
        rows = modal["data"]["components"]
        self.assertEqual(len(rows), 5)
        for row in rows:
            [field] = row["components"]
            self.assertEqual(row["type"], 1)
            self.assertEqual(field["type"], 4)
            self.assertLessEqual(len(field["label"]), 45)
            self.assertLessEqual(field["max_length"], 4000)
        self.assertLessEqual(len(modal["data"]["title"]), 45)

    def test_longest_add_custom_id_fits_discords_limit(self):
        longest_zone = max(available_timezones(), key=len)
        custom_id = event_helper.build_custom_id(event_helper.NEW_SERIES_MODAL, "north-america", "2026-12-07",
                                                 "20:00", longest_zone, "month-last")
        self.assertLessEqual(len(custom_id), 100)


if __name__ == "__main__":
    unittest.main()
