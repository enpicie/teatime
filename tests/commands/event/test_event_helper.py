import unittest

import commands.event.event_helper as event_helper
from commands.event.event_helper import EventInputError
from database.models.event import MAJOR, ONLINE, REGIONAL, Event


def _event(event_type=ONLINE, **kwargs) -> Event:
    fields = dict(event_id="k7q2mz", owner_id="d1", event_type=event_type, region="north-america",
                  name="Melty Mondays")
    fields.update(kwargs)
    return Event(**fields)


class TestChoices(unittest.TestCase):
    def test_regions_are_the_sites_five_tabs_in_order(self):
        self.assertEqual(list(event_helper.REGIONS), ["north-america", "latam-north", "south-america", "emea", "asia"])
        with self.assertRaises(EventInputError):
            event_helper.check_region("europe")

    def test_types(self):
        self.assertEqual(list(event_helper.TYPES), [ONLINE, MAJOR, REGIONAL])
        for bad in ("series", "", None):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_type(bad)

    def test_discord_ids(self):
        self.assertEqual(event_helper.check_discord_id("123456789012345678"), "123456789012345678")
        for bad in ("", None, "12a", "1" * 21, 123):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_discord_id(bad)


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

    def test_backslash_links_are_refused(self):
        # A browser opens this as evil.com, though it reads as a start.gg subdomain.
        link, reason = event_helper.check_link("https://evil.com\\.start.gg/x")
        self.assertIsNone(link)
        self.assertEqual(reason, "it has a backslash in it")

    def test_discordapp_invite_links_are_allowed(self):
        url = "https://discordapp.com/invite/abc"
        self.assertEqual(event_helper.check_link(url), (url, None))

    def test_empty_link_is_no_link(self):
        self.assertEqual(event_helper.check_link(""), (None, None))

    def test_startgg_tournament_links_are_trimmed_to_the_slug(self):
        expected = "https://www.start.gg/tournament/frosty-faustings-xix-2027"
        for url in ("https://www.start.gg/tournament/frosty-faustings-xix-2027",
                    "https://www.start.gg/tournament/frosty-faustings-xix-2027/details",
                    "https://start.gg/tournament/frosty-faustings-xix-2027/register",
                    "https://www.start.gg/tournament/Frosty-Faustings-XIX-2027/events/mbaacc/overview?a=1#x",
                    "https://www.start.gg/tournament/frosty-faustings-xix-2027/"):
            with self.subTest(url=url):
                self.assertEqual(event_helper.normalize_event_url(url), expected)

    def test_other_links_are_not_startgg_tournaments(self):
        for url in ("https://challonge.com/tournament/x", "https://www.start.gg/hub/x", "https://www.start.gg/tournament/",
                    "https://www.start.gg/", "https://smash.start.gg/tournament/x", None, ""):
            with self.subTest(url=url):
                self.assertIsNone(event_helper.startgg_slug(url))
        self.assertEqual(event_helper.normalize_event_url("https://challonge.com/x"), "https://challonge.com/x")

    def test_startgg_short_links_are_trimmed_to_the_short_name(self):
        expected = "https://www.start.gg/house-party"
        for url in ("https://www.start.gg/house-party", "https://start.gg/house-party",
                    "https://www.start.gg/House-Party/details", "https://www.start.gg/house-party/?x=1#y"):
            with self.subTest(url=url):
                self.assertEqual(event_helper.startgg_short_name(url), "house-party")
                self.assertIsNone(event_helper.startgg_slug(url))
                self.assertEqual(event_helper.normalize_event_url(url), expected)
        self.assertEqual(event_helper.startgg_short_name("https://www.start.gg/melty_weekly"), "melty_weekly")

    def test_tournament_links_and_other_sites_are_not_short_links(self):
        for url in ("https://www.start.gg/tournament/frosty-faustings-xix-2027", "https://www.start.gg/tournament/",
                    "https://www.start.gg/", "https://start.gg", "https://smash.start.gg/house-party",
                    "https://challonge.com/house-party", "https://www.start.gg/house%20party",
                    "https://www.start.gg/" + "x" * 101, None, ""):
            with self.subTest(url=url):
                self.assertIsNone(event_helper.startgg_short_name(url))

    def test_other_start_gg_pages_are_kept_as_typed(self):
        # A league, hub or user page has more to its path than a short link.
        for url in ("https://www.start.gg/league/melty-league/details", "https://www.start.gg/hub/melty",
                    "https://www.start.gg/user/abc123", "https://www.start.gg/house-party/register"):
            with self.subTest(url=url):
                self.assertIsNone(event_helper.startgg_short_name(url))
                self.assertEqual(event_helper.normalize_event_url(url), url)


class TestTextFields(unittest.TestCase):
    def test_caps_are_the_designs(self):
        self.assertEqual((event_helper.NAME_MAX, event_helper.FREQUENCY_MAX, event_helper.DESCRIPTION_MAX), (80, 60, 500))

    def test_exactly_at_cap_is_accepted(self):
        fields, notes = event_helper.check_text_fields(
            {"name": "n" * 80, "frequency": "f" * 60, "description": "d" * 500}, ONLINE)
        self.assertEqual((len(fields["name"]), len(fields["frequency"]), len(fields["description"])), (80, 60, 500))
        self.assertEqual(notes, [])

    def test_dated_types_have_no_frequency(self):
        fields, _ = event_helper.check_text_fields(
            {"name": "n", "frequency": "ignored", "event_url": "https://www.start.gg/tournament/x"}, MAJOR)
        self.assertNotIn("frequency", fields)

    def test_empty_optional_fields_become_none(self):
        fields, _ = event_helper.check_text_fields({"name": "n", "frequency": "f", "description": "  "}, ONLINE)
        self.assertEqual((fields["description"], fields["event_url"], fields["community_url"]), (None, None, None))


class TestCustomIds(unittest.TestCase):
    def test_longest_pending_custom_id_fits_discords_limit_and_reads_back(self):
        ref = event_helper.build_event_ref("d" + "9" * 20, "abcdef")
        custom_id = event_helper.build_pending_custom_id(event_helper.EDIT_MODAL, ref, ONLINE, "latam-north",
                                                         ("9" * 20, "N" * 32))
        self.assertLessEqual(len(custom_id), 100)
        owner_id, event_id, *pending = event_helper.split_custom_id(custom_id, 6)
        event_type, region, (organizer_discord_id, organizer_name), left_out = event_helper.parse_pending(*pending)
        self.assertEqual((owner_id, event_id, event_type, region, organizer_discord_id, left_out),
                         ("d" + "9" * 20, "abcdef", ONLINE, "latam-north", "9" * 20, False))
        self.assertTrue(organizer_name.startswith("N"))

    def test_a_long_organizer_name_is_trimmed_to_fit(self):
        custom_id = event_helper.build_pending_custom_id(event_helper.NEW_MODAL, None, ONLINE, "asia", ("1", "x" * 200))
        self.assertEqual(len(custom_id), 100)

    def test_a_major_or_regional_carries_no_organizer_only_whether_one_was_given(self):
        for event_type in (MAJOR, REGIONAL):
            with self.subTest(event_type=event_type):
                given = event_helper.build_pending_custom_id(event_helper.NEW_MODAL, None, event_type, "asia", ("1", "Melty NA"))
                self.assertNotIn("Melty", given)
                self.assertEqual(event_helper.parse_pending(*event_helper.split_custom_id(given, 4)),
                                 (event_type, "asia", None, True))
                none = event_helper.build_pending_custom_id(event_helper.NEW_MODAL, None, event_type, "asia", None)
                self.assertEqual(event_helper.parse_pending(*event_helper.split_custom_id(none, 4)),
                                 (event_type, "asia", None, False))

    def test_an_online_event_must_carry_an_organizer(self):
        custom_id = event_helper.build_pending_custom_id(event_helper.NEW_MODAL, None, ONLINE, "asia", None)
        with self.assertRaises(EventInputError):
            event_helper.parse_pending(*event_helper.split_custom_id(custom_id, 4))


class TestEventRecord(unittest.TestCase):
    def test_the_owner_comes_from_the_key_whatever_the_attributes_say(self):
        # An item written before the rename carries `organizer_id` and `host_*`, and no `owner_id`.
        legacy = {"PK": "ORG#d1", "SK": "EVENT#k7q2mz", "event_id": "k7q2mz", "organizer_id": "d2",
                  "type": ONLINE, "region": "asia", "name": "Melty Mondays",
                  "host_discord_id": "1", "host_name": "Melty NA", "frequency": "Weekly"}
        event = Event.from_dynamodb(legacy)
        self.assertEqual(event.owner_id, "d1")
        self.assertEqual((event.organizer_discord_id, event.organizer_name), (None, None))
        stored = event.to_dynamodb()
        self.assertEqual(stored["owner_id"], "d1")
        for gone in ("organizer_id", "host_discord_id", "host_name", "organizer_discord_id", "organizer_name"):
            self.assertNotIn(gone, stored)


class TestDescriptions(unittest.TestCase):
    def test_dates_are_discord_timestamps(self):
        # 12 Dec 2026 18:00 UTC is 1797098400; Discord shows it in each reader's own zone.
        self.assertEqual(event_helper.describe_dates("2026-12-12T18:00:00Z", None), "<t:1797098400:f>")
        self.assertEqual(event_helper.describe_dates("2026-12-12T18:00:00Z", "2026-12-12T18:00:00Z"), "<t:1797098400:f>")
        self.assertEqual(event_helper.describe_dates("2026-12-12T18:00:00Z", "2026-12-13T18:00:00Z"),
                         "<t:1797098400:f> to <t:1797184800:f>")

    def test_a_stored_value_that_isnt_a_utc_time_shows_as_stored(self):
        # A time with no offset would be read in the Lambda's zone, so it isn't converted.
        for value in ("2026-12-12", "2026-12-12T18:00:00", "soon"):
            with self.subTest(value=value):
                self.assertEqual(event_helper.describe_dates(value, None), value)

    def test_list_lines(self):
        self.assertEqual(event_helper.describe_list_line(_event(frequency="Biweekly")),
                         "- Melty Mondays (North America, Online): Biweekly")
        self.assertEqual(event_helper.describe_list_line(_event(MAJOR, start_at="2027-02-14T15:00:00Z", end_at="2027-02-17T05:00:00Z")),
                         "- Melty Mondays (North America, Major): <t:1802617200:f> to <t:1802840400:f>")
        self.assertEqual(event_helper.describe_list_line(_event(REGIONAL)),
                         "- Melty Mondays (North America, Regional): no dates yet")


class TestModal(unittest.TestCase):
    def test_modals_fit_discords_limits(self):
        for event_type, count in ((ONLINE, 5), (MAJOR, 4), (REGIONAL, 4)):
            with self.subTest(event_type=event_type):
                modal = event_helper.build_event_modal("event-new|x", event_type).to_dict()
                self.assertEqual(modal["type"], 9)
                self.assertLessEqual(len(modal["data"]["title"]), 45)
                labels = modal["data"]["components"]
                self.assertEqual(len(labels), count)
                for label in labels:
                    self.assertEqual(label["type"], 18)
                    self.assertLessEqual(len(label["label"]), 45)
                    self.assertLessEqual(len(label.get("description", "")), 100)
                    self.assertEqual(label["component"]["type"], 4)
                    self.assertLessEqual(label["component"]["max_length"], 4000)


if __name__ == "__main__":
    unittest.main()
