import unittest
from datetime import datetime, timezone

import commands.event.event_helper as event_helper
import database.models.event as event_model
import utils.bot_messages as bot_messages
from commands.event.event_helper import EventInputError, Pending
from database.models.event import Event

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _event(choice="online-series", **kwargs) -> Event:
    event_type = event_helper.EVENT_TYPES[choice]
    fields = dict(event_id="k7q2mz", owner_id="d100000000000000001", kind=event_type.kind,
                  event_type=event_type.event_type, games=["aacc"], region="north-america", name="Melty Mondays")
    fields.update(kwargs)
    return Event(**fields)


def _pending(choice="online-series", organizer=("123456789012345678", "Melty NA"), **kwargs) -> Pending:
    fields = dict(type_choice=choice, region="north-america", game="aacc", timezone=None,
                  name="Melty Mondays", organizer=organizer)
    fields.update(kwargs)
    return Pending(**fields)


def _submitted(modal: dict, typed: dict) -> dict:
    """The values a submit carries back, keyed by each field's custom_id; `typed` by field key."""
    ids = {c["component"]["custom_id"].split("|", 1)[0]: c["component"]["custom_id"] for c in modal["data"]["components"]}
    return {ids[key]: typed.get(key, "") for key in ids}


class TestChoices(unittest.TestCase):
    def test_regions_are_the_five_in_order(self):
        self.assertEqual(list(event_helper.REGIONS), ["north-america", "latam-north", "south-america", "emea", "asia"])
        with self.assertRaises(EventInputError):
            event_helper.check_region("europe")

    def test_types_are_the_four_kind_and_type_pairs(self):
        pairs = {k: (t.kind, t.event_type, t.label) for k, t in event_helper.EVENT_TYPES.items()}
        self.assertEqual(pairs, {
            "online-series": ("series", "online", "Online series"),
            "online": ("standalone", "online", "Online event"),
            "major": ("standalone", "major", "Major"),
            "regional": ("standalone", "regional", "Regional"),
        })
        for bad in ("series", "", None):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_type(bad)

    def test_a_stored_pair_names_its_choice_and_an_invalid_one_none(self):
        self.assertEqual(event_helper.type_choice_of(_event("major")), "major")
        for kind, event_type in (("series", "major"), (None, "online"), ("standalone", None), ("weekly", "online")):
            with self.subTest(kind=kind, event_type=event_type):
                self.assertIsNone(event_helper.type_choice_of(_event(kind=kind, event_type=event_type)))

    def test_games_are_stored_as_lists_in_one_order(self):
        stored = {k: list(g.games) for k, g in event_helper.GAME_CHOICES.items()}
        self.assertEqual(stored, {"aacc": ["aacc"], "lumina": ["lumina"], "both": ["aacc", "lumina"]})
        self.assertEqual(event_helper.game_choice_of(["lumina", "aacc"]), "both")
        for bad in (None, [], ["twilumina"], ["aacc", "x"], "aacc"):
            with self.subTest(games=bad):
                self.assertIsNone(event_helper.game_choice_of(bad))
        with self.assertRaises(EventInputError):
            event_helper.check_game("twilumina")

    def test_time_zones_fit_one_option_and_every_region_has_one(self):
        self.assertLessEqual(len(event_helper.TIMEZONES), 25)
        self.assertEqual(set(event_helper.REGION_ZONES), set(event_helper.REGIONS))
        self.assertTrue(set(event_helper.REGION_ZONES.values()) <= set(event_helper.TIMEZONES))
        with self.assertRaises(EventInputError):
            event_helper.check_timezone("Mars/Olympus")

    def test_discord_ids(self):
        self.assertEqual(event_helper.check_discord_id("123456789012345678"), "123456789012345678")
        for bad in ("", None, "12a", "1" * 21, "1" * 16, 123):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_discord_id(bad)

    def test_event_refs_name_only_owner_ids_the_bot_writes(self):
        self.assertEqual(event_helper.parse_event_ref("d100000000000000001", "k7q2mz"), ("d100000000000000001", "k7q2mz"))
        for owner in ("d1", "d" + "1" * 21, "x100000000000000001", "100000000000000001", "d" + "1" * 39):
            with self.subTest(owner=owner):
                self.assertIsNone(event_helper.parse_event_ref(owner, "k7q2mz"))


class TestNames(unittest.TestCase):
    def test_a_name_is_plain_text_and_never_blank(self):
        self.assertEqual(event_helper.check_name("  Melty​  \x07Mondays\n"), "Melty Mondays")
        for blank in ("", "   ", "\x07", None):
            with self.subTest(name=blank), self.assertRaises(EventInputError) as caught:
                event_helper.check_name(blank)
            self.assertEqual(str(caught.exception), bot_messages.NAME_BLANK)
        with self.assertRaises(EventInputError):
            event_helper.check_name("x" * 81)
        self.assertEqual(event_helper.check_name("x" * 80), "x" * 80)


class TestLinks(unittest.TestCase):
    def test_allowed_links(self):
        for url in ("https://www.start.gg/tournament/x", "https://start.gg", "https://challonge.com/abc",
                    "https://tonamel.com/competition/x", "https://discord.gg/abc", "https://discord.com/invite/abc",
                    "https://discordapp.com/invite/abc", "HTTPS://START.GG/x"):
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
        self.assertEqual(event_helper.check_link("https://evil.com\\.start.gg/x"), (None, "it has a backslash in it"))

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
                self.assertTrue(event_helper.has_startgg_link(expected))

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
        for url in ("https://www.start.gg/league/melty-league/details", "https://www.start.gg/hub/melty",
                    "https://www.start.gg/user/abc123", "https://www.start.gg/house-party/register"):
            with self.subTest(url=url):
                self.assertIsNone(event_helper.startgg_short_name(url))
                self.assertFalse(event_helper.has_startgg_link(url))
                self.assertEqual(event_helper.normalize_event_url(url), url)


class TestTextFields(unittest.TestCase):
    def test_caps_are_the_designs(self):
        self.assertEqual((event_helper.NAME_MAX, event_helper.FREQUENCY_MAX, event_helper.DESCRIPTION_MAX), (80, 60, 500))

    def test_exactly_at_cap_is_accepted(self):
        fields, notes = event_helper.check_text_fields({"frequency": "f" * 60, "description": "d" * 500}, "series")
        self.assertEqual((len(fields["frequency"]), len(fields["description"])), (60, 500))
        self.assertEqual(notes, [])

    def test_a_standalone_event_has_no_frequency_and_needs_no_link(self):
        fields, _ = event_helper.check_text_fields({"frequency": "ignored", "event_url": ""}, "standalone")
        self.assertNotIn("frequency", fields)
        self.assertIsNone(fields["event_url"])

    def test_empty_optional_fields_become_none(self):
        fields, _ = event_helper.check_text_fields({"frequency": "f", "description": "  "}, "series")
        self.assertEqual((fields["description"], fields["event_url"], fields["community_url"]), (None, None, None))


class TestDates(unittest.TestCase):
    def test_typed_times_are_read_in_the_zone_and_stored_in_utc(self):
        cases = (
            ("2027-01-15 19:00", "America/New_York", False, "2027-01-16T00:00:00Z"),
            ("2027-01-15T19:00", "Asia/Tokyo", False, "2027-01-15T10:00:00Z"),
            ("2027-07-15 19:00", "America/New_York", False, "2027-07-15T23:00:00Z"),  # daylight time
            ("2027-01-15", "America/New_York", False, "2027-01-15T05:00:00Z"),  # a date alone starts at 00:00
            ("2027-01-15", "America/New_York", True, "2027-01-16T04:59:00Z"),  # and ends at 23:59
            # 02:30 doesn't exist on 14 Mar 2027 in New York: zoneinfo's fold=0 reads it as standard time.
            ("2027-03-14 02:30", "America/New_York", False, "2027-03-14T07:30:00Z"),
            # 01:30 happens twice on 7 Nov 2027: fold=0 takes the first (daylight time).
            ("2027-11-07 01:30", "America/New_York", False, "2027-11-07T05:30:00Z"),
        )
        for value, zone, is_end, expected in cases:
            with self.subTest(value=value, zone=zone):
                self.assertEqual(event_helper.parse_local_time(value, zone, is_end), expected)

    def test_anything_else_is_not_a_time(self):
        for value in ("2027-02-30 10:00", "2027-01-15 25:00", "15/01/2027", "2027-1-5 19:00", "tomorrow",
                      "2027-01-15 7pm", "2027-01-15  19:00"):
            with self.subTest(value=value):
                self.assertIsNone(event_helper.parse_local_time(value, "UTC", False))

    def test_the_ends_of_the_calendar_are_not_times_either(self):
        # Moving these to UTC would leave the years Python can hold.
        self.assertIsNone(event_helper.parse_local_time("0001-01-01", "Asia/Tokyo", False))
        self.assertIsNone(event_helper.parse_local_time("9999-12-31", "America/New_York", True))
        self.assertEqual(event_helper.format_local_time("0001-01-01T00:00:00Z", "America/New_York"), "")
        self.assertEqual(event_helper.format_local_time("9999-12-31T23:59:00Z", "Asia/Tokyo"), "")

    def test_stored_times_show_back_in_the_zone_of_the_edit(self):
        self.assertEqual(event_helper.format_local_time("2027-01-16T00:00:00Z", "America/New_York"), "2027-01-15 19:00")
        self.assertEqual(event_helper.format_local_time("2027-01-16T00:00:00Z", "Europe/Paris"), "2027-01-16 01:00")
        for stored in (None, "", "2027-01-16", "soon"):
            with self.subTest(stored=stored):
                self.assertEqual(event_helper.format_local_time(stored, "UTC"), "")

    def test_a_round_trip_through_another_zone_keeps_the_time(self):
        stored = "2027-01-16T00:00:00Z"
        for zone in event_helper.TIMEZONES:
            with self.subTest(zone=zone):
                shown = event_helper.format_local_time(stored, zone)
                self.assertEqual(event_helper.parse_local_time(shown, zone, False), stored)

    def check(self, starts="", ends="", link=False):
        return event_helper.check_dates({"starts": starts, "ends": ends}, "America/New_York", link, now=NOW)

    def test_start_and_end(self):
        self.assertEqual(self.check("2027-01-15 19:00", "2027-01-15 23:00"),
                         ("2027-01-16T00:00:00Z", "2027-01-16T04:00:00Z", []))
        self.assertEqual(self.check("2027-01-15 19:00"), ("2027-01-16T00:00:00Z", "2027-01-16T00:00:00Z", []))

    def test_every_bad_date_has_a_note_and_never_refuses(self):
        start = "2027-01-16T00:00:00Z"
        cases = {
            "no start, no link": (("", "", False), (None, None, [bot_messages.NO_DATES])),
            "no start, a start.gg link": (("", "", True), (None, None, [])),
            "an end alone": (("", "2027-01-15 23:00", True), (None, None, [bot_messages.END_WITHOUT_START])),
            "a bad start": (("soon", "2027-01-15 23:00", False), (None, None, [bot_messages.BAD_START.format(value="soon")])),
            "a bad end": (("2027-01-15 19:00", "late", False), (start, start, [bot_messages.BAD_END.format(value="late")])),
            "an end before the start": (("2027-01-15 19:00", "2027-01-15 18:00", False),
                                        (start, start, [bot_messages.END_BEFORE_START])),
            "a past start": (("2026-11-01 19:00", "", False),
                             ("2026-11-02T00:00:00Z", "2026-11-02T00:00:00Z", [bot_messages.START_PASSED])),
        }
        for case, (args, expected) in cases.items():
            with self.subTest(case=case):
                self.assertEqual(self.check(*args), expected)


class TestCarriedValues(unittest.TestCase):
    def build(self, pending, ref=None, event=None):
        prefix = event_helper.EDIT_MODAL if ref else event_helper.NEW_MODAL
        return event_helper.build_form(prefix, ref, pending, event=event).to_dict()

    def round_trip(self, pending, typed=None, ref=None):
        modal = self.build(pending, ref)
        return event_helper.read_form(modal["data"]["custom_id"], _submitted(modal, typed or {"frequency": "Weekly"}),
                                      with_ref=bool(ref))

    def test_what_the_command_decided_comes_back(self):
        for choice in event_helper.EVENT_TYPES:
            for game in event_helper.GAME_CHOICES:
                with self.subTest(choice=choice, game=game):
                    organizer = None if choice in ("major", "regional") else ("123456789012345678", "Melty NA")
                    pending = _pending(choice, organizer=organizer, game=game, timezone="Asia/Tokyo", region="emea")
                    _, back, left_out, _ = self.round_trip(pending)
                    self.assertEqual((back, left_out), (pending, False))

    def test_names_with_the_separator_accents_japanese_and_emoji_survive(self):
        for name in ("Melty | Mondays", "Mêlée Fête", "メルティ杯 🍵", "a|b|c"):
            with self.subTest(name=name):
                _, back, _, _ = self.round_trip(_pending(name=name, organizer=("1" * 18, "Melty | NA")))
                self.assertEqual((back.name, back.organizer), (name, ("1" * 18, "Melty | NA")))

    def test_a_name_too_long_for_a_field_id_is_refused(self):
        # The field id is "description|" (12) and the name, counted in UTF-16
        # units; each 🍵 is two. 44 of them is the longest emoji-only name.
        for name, units in (("a" + "🍵" * 43, 99), ("🍵" * 44, 100)):
            with self.subTest(units=units):
                modal = self.build(_pending(name=name))
                [carrier] = [c["component"]["custom_id"] for c in modal["data"]["components"]
                             if c["component"]["custom_id"].startswith("description|")]
                self.assertEqual(len(carrier.encode("utf-16-le")) // 2, units)
        for name in ("a" + "🍵" * 44, "🍵" * 80):  # 101 and 172 units
            with self.subTest(name=name[:3]), self.assertRaises(EventInputError) as caught:
                self.build(_pending(name=name))
            self.assertEqual(str(caught.exception), bot_messages.NAME_TOO_LONG_FOR_FORM)

    def test_every_ascii_carried_value_fits_at_its_longest(self):
        modal = self.build(_pending(name="M" * 80, organizer=("9" * 20, "N" * 80)))
        lengths = sorted(len(c["component"]["custom_id"]) for c in modal["data"]["components"])
        self.assertEqual(lengths[-2:], [92, 94])  # description|<80>, community_url|<80>

    def test_a_tampered_name_over_the_cap_is_refused_on_submit(self):
        modal = self.build(_pending())
        values = {"frequency": "Weekly", "description|" + "x" * 81: "", "community_url|Melty NA": ""}
        with self.assertRaises(EventInputError) as caught:
            event_helper.read_form(modal["data"]["custom_id"], values, with_ref=False)
        self.assertIn("longer than 80", str(caught.exception))

    def test_custom_ids_at_their_longest_fit_discords_limit(self):
        ref = event_helper.build_event_ref("d" + "9" * 20, "a" * 20)
        pending = _pending("online-series", organizer=("9" * 20, "N" * 80), name="M" * 80, timezone="Australia/Sydney")
        for modal in (self.build(pending), self.build(pending, ref)):
            self.assertLessEqual(len(modal["data"]["custom_id"]), 100)
            for component in modal["data"]["components"]:
                self.assertLessEqual(len(component["component"]["custom_id"]), 100)
        self.assertEqual(len(self.build(pending, ref)["data"]["custom_id"]), 83)
        self.assertEqual(len(self.build(pending)["data"]["custom_id"]), 39)
        for button in (event_helper.EDIT_DETAILS_BUTTON, event_helper.REMOVE_BUTTON):
            self.assertLessEqual(len(event_helper.build_custom_id(button, ref)), 100)

    def test_a_major_carries_only_the_id_of_an_organizer_given(self):
        modal = self.build(_pending("major", organizer=("1" * 18, "Melty NA")))
        self.assertNotIn("Melty NA", str(modal))
        _, back, left_out, _ = event_helper.read_form(modal["data"]["custom_id"], _submitted(modal, {}), with_ref=False)
        self.assertEqual((back.organizer, left_out), (None, True))

    def test_tampered_values_are_checked_again(self):
        good = self.build(_pending())
        values = _submitted(good, {"frequency": "Weekly"})
        prefix = event_helper.NEW_MODAL
        cases = {
            f"{prefix}|x|0|a|--|{'1' * 18}": bot_messages.PICK_FROM_LIST.format(option="type"),
            f"{prefix}|s|9|a|--|{'1' * 18}": bot_messages.PICK_FROM_LIST.format(option="region"),
            f"{prefix}|s|0|z|--|{'1' * 18}": bot_messages.PICK_FROM_LIST.format(option="game"),
            f"{prefix}|s|0|a|99|{'1' * 18}": bot_messages.PICK_FROM_LIST.format(option="time zone"),
            f"{prefix}|s|0|a|--|{'1' * 16}": bot_messages.PICK_ORGANIZER,
            f"{prefix}|s|0|a|--|notanid": bot_messages.STALE_INTERACTION,
            f"{prefix}|s|0|a|5|{'1' * 18}": bot_messages.STALE_INTERACTION,
            # A 1.1.8 form whose organizer name holds the separator.
            f"{prefix}|o|0|{'1' * 18}|Melty | NA": bot_messages.STALE_INTERACTION,
            f"{prefix}|s|0|a|--|": bot_messages.ORGANIZER_REQUIRED,
            f"{prefix}|s|0|a|--": bot_messages.STALE_INTERACTION,
        }
        for custom_id, expected in cases.items():
            with self.subTest(custom_id=custom_id), self.assertRaises(EventInputError) as caught:
                event_helper.read_form(custom_id, values, with_ref=False)
            self.assertEqual(str(caught.exception), expected)
        custom_id = good["data"]["custom_id"]
        for broken, expected in (({"frequency": "Weekly"}, bot_messages.STALE_INTERACTION),
                                 ({"frequency": "Weekly", "description|  ": "", "community_url|Melty NA": ""}, bot_messages.NAME_BLANK),
                                 ({"frequency": "Weekly", "description|Melty": "", "community_url|": ""}, bot_messages.STALE_INTERACTION)):
            with self.subTest(fields=broken), self.assertRaises(EventInputError) as caught:
                event_helper.read_form(custom_id, broken, with_ref=False)
            self.assertEqual(str(caught.exception), expected)


class TestEventRecord(unittest.TestCase):
    def test_the_owner_comes_from_the_key_whatever_the_attributes_say(self):
        # An item written before the rename carries `organizer_id` and `host_*`, and no `owner_id`.
        legacy = {"PK": "ORG#d1", "SK": "EVENT#k7q2mz", "event_id": "k7q2mz", "organizer_id": "d2",
                  "type": "online", "region": "asia", "name": "Melty Mondays",
                  "host_discord_id": "1", "host_name": "Melty NA", "frequency": "Weekly"}
        event = Event.from_dynamodb(legacy)
        self.assertEqual(event.owner_id, "d1")
        self.assertEqual((event.kind, event.games), (None, None))
        stored = event.to_dynamodb()
        self.assertEqual(stored["owner_id"], "d1")
        for gone in ("organizer_id", "host_discord_id", "host_name", "organizer_discord_id", "kind", "games"):
            self.assertNotIn(gone, stored)

    def test_kind_and_games_are_stored(self):
        stored = _event("online", games=["aacc", "lumina"]).to_dynamodb()
        self.assertEqual((stored["kind"], stored["type"], stored["games"]), ("standalone", "online", ["aacc", "lumina"]))
        self.assertEqual(event_model.GAMES, ("aacc", "lumina"))


class TestDescriptions(unittest.TestCase):
    def test_dates_are_discord_timestamps(self):
        # 12 Dec 2026 18:00 UTC is 1797098400; Discord shows it in each reader's own zone.
        self.assertEqual(event_helper.describe_dates("2026-12-12T18:00:00Z", None), "<t:1797098400:f>")
        self.assertEqual(event_helper.describe_dates("2026-12-12T18:00:00Z", "2026-12-13T18:00:00Z"),
                         "<t:1797098400:f> to <t:1797184800:f>")

    def test_a_stored_value_that_isnt_a_utc_time_shows_as_stored(self):
        for value in ("2026-12-12", "2026-12-12T18:00:00", "soon"):
            with self.subTest(value=value):
                self.assertEqual(event_helper.describe_dates(value, None), value)

    def test_list_lines(self):
        self.assertEqual(event_helper.describe_list_line(_event(frequency="Biweekly")),
                         "- Melty Mondays (North America, Online series, AACC): Biweekly")
        self.assertEqual(event_helper.describe_list_line(_event("major", games=["aacc", "lumina"],
                                                                start_at="2027-02-14T15:00:00Z", end_at="2027-02-17T05:00:00Z")),
                         "- Melty Mondays (North America, Major, AACC + Type Lumina): <t:1802617200:f> to <t:1802840400:f>")
        self.assertEqual(event_helper.describe_list_line(_event("online", games=["lumina"])),
                         "- Melty Mondays (North America, Online event, Type Lumina): no dates yet")

    def test_a_record_the_rules_dont_accept_is_still_named(self):
        broken = _event(kind=None, event_type="online", games=None, region="moon")
        self.assertEqual(event_helper.describe_event(broken), "Melty Mondays (moon, online, no game)")


class TestModal(unittest.TestCase):
    def test_forms_fit_discords_limits(self):
        for choice, count in (("online-series", 4), ("online", 5), ("major", 5), ("regional", 5)):
            with self.subTest(choice=choice):
                organizer = None if choice in ("major", "regional") else ("1" * 18, "Melty NA")
                modal = event_helper.build_form("event-new", None, _pending(choice, organizer=organizer)).to_dict()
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

    def test_every_zone_label_fits_the_starts_description(self):
        for zone, label in event_helper.TIMEZONES.items():
            with self.subTest(zone=zone):
                self.assertLessEqual(len(event_helper.STARTS_HINT.format(zone=label)), 100)


if __name__ == "__main__":
    unittest.main()
