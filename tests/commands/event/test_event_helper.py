import unittest
from datetime import datetime, timezone

import commands.event.event_helper as event_helper
import database.models.event as event_model
import utils.bot_messages as bot_messages
from commands.event.event_helper import EventInputError
from commands.models.discord_event import DiscordEvent
from commands.models.modal_response import SelectField
from database.models.event import Event

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
ORGANIZER = "100000000000000001"


def _event(kind="series", event_type="online", **kwargs) -> Event:
    fields = dict(event_id="k7q2mz", owner_id=f"d{ORGANIZER}", kind=kind, event_type=event_type, games=["aacc"],
                  region="north-america", name="Melty Mondays", organizer_discord_id=ORGANIZER,
                  organizer_name="Melty NA")
    if (kind, event_type) == ("standalone", "online"):
        fields["timezone"] = "America/New_York"
    fields.update(kwargs)
    return Event(**fields)


class TestChoices(unittest.TestCase):
    def test_regions_are_the_five_in_order(self):
        self.assertEqual(list(event_helper.REGIONS), ["north-america", "latam-north", "south-america", "emea", "asia", "oce"])
        with self.assertRaises(EventInputError):
            event_helper.check_region("europe")

    def test_event_add_offers_the_three_standalone_types(self):
        self.assertEqual({k: t.label for k, t in event_helper.EVENT_TYPES.items()},
                         {"online": "Online", "major": "Major", "regional": "Regional"})
        for bad in ("series", "online-series", "", None):
            with self.subTest(value=bad), self.assertRaises(EventInputError):
                event_helper.check_event_type(bad)

    def test_the_four_kind_and_type_pairs_have_labels(self):
        self.assertEqual(event_helper.TYPE_LABELS, {
            ("series", "online"): "Online series", ("standalone", "online"): "Online event",
            ("standalone", "major"): "Major", ("standalone", "regional"): "Regional",
        })

    def test_games_are_stored_as_lists_in_one_order(self):
        stored = {k: list(g.games) for k, g in event_helper.GAME_CHOICES.items()}
        self.assertEqual(stored, {"aacc": ["aacc"], "lumina": ["lumina"], "both": ["aacc", "lumina"]})
        self.assertEqual(event_helper.game_choice_of(["lumina", "aacc"]), "both")
        for bad in (None, [], ["twilumina"], ["aacc", "x"], "aacc"):
            with self.subTest(games=bad):
                self.assertIsNone(event_helper.game_choice_of(bad))
        with self.assertRaises(EventInputError):
            event_helper.check_game("twilumina")

    def test_time_zones_fit_one_select_and_every_region_has_one(self):
        self.assertLessEqual(len(event_helper.TIMEZONES), 25)
        self.assertEqual(set(event_helper.REGION_ZONES), set(event_helper.REGIONS))
        self.assertTrue(set(event_helper.REGION_ZONES.values()) <= set(event_helper.TIMEZONES))
        with self.assertRaises(EventInputError):
            event_helper.check_timezone("Mars/Olympus")

    def test_event_refs_name_only_owner_ids_the_bot_writes(self):
        self.assertEqual(event_helper.parse_event_ref(f"d{ORGANIZER}", "k7q2mz"), (f"d{ORGANIZER}", "k7q2mz"))
        for owner in ("d1", "d" + "1" * 21, "x100000000000000001", ORGANIZER):
            with self.subTest(owner=owner):
                self.assertIsNone(event_helper.parse_event_ref(owner, "k7q2mz"))


class TestCompleteRecords(unittest.TestCase):
    def test_a_record_with_a_pair_games_region_and_organizer_is_complete(self):
        for kind, event_type in event_helper.TYPE_LABELS:
            with self.subTest(kind=kind, event_type=event_type):
                self.assertTrue(event_helper.is_complete(_event(kind, event_type)))

    def test_an_online_event_needs_a_zone_it_knows(self):
        for zone in (None, "", "Mars/Base"):
            with self.subTest(zone=zone):
                self.assertFalse(event_helper.is_complete(_event("standalone", "online", timezone=zone)))

    def test_anything_missing_makes_it_incomplete(self):
        for missing in ({"kind": None}, {"games": None}, {"games": ["x"]}, {"region": "moon"},
                        {"organizer_discord_id": None}, {"organizer_name": ""}, {"kind": "series", "event_type": "major"},
                        {"timezone": "UTC"}):
            with self.subTest(missing=missing):
                self.assertFalse(event_helper.is_complete(_event(**missing)))


class TestNamesAndOrganizers(unittest.TestCase):
    def test_a_name_is_plain_text_and_never_blank(self):
        self.assertEqual(event_helper.check_name("  Melty​  \x07Mondays\n"), "Melty Mondays")
        for blank in ("", "   ", "\x07", None):
            with self.subTest(name=blank), self.assertRaises(EventInputError) as caught:
                event_helper.check_name(blank)
            self.assertEqual(str(caught.exception), bot_messages.NAME_BLANK)
        with self.assertRaises(EventInputError):
            event_helper.check_name("x" * 81)
        self.assertEqual(event_helper.check_name("x" * 80), "x" * 80)

    def test_the_organizer_is_the_person_saving(self):
        self.assertEqual(event_helper.organizer_of(ORGANIZER, " Melty\x07 NA "), (ORGANIZER, "Melty NA"))
        self.assertEqual(event_helper.organizer_of(ORGANIZER, "N" * 90), (ORGANIZER, "N" * 80))
        self.assertEqual(event_helper.organizer_of(ORGANIZER, ""), (ORGANIZER, ORGANIZER))
        for bad in ("1" * 16, "1" * 21, "12a", None):
            with self.subTest(user_id=bad), self.assertRaises(EventInputError):
                event_helper.organizer_of(bad, "Melty NA")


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
        fields, notes = event_helper.check_text_fields({"frequency": "f" * 60, "description": "d" * 500}, "series", "online")
        self.assertEqual((len(fields["frequency"]), len(fields["description"])), (60, 500))
        self.assertEqual(notes, [])

    def test_an_online_event_never_has_a_community_link(self):
        fields, notes = event_helper.check_text_fields({"community_url": "https://discord.gg/x"}, "standalone", "online")
        self.assertIsNone(fields["community_url"])
        self.assertNotIn("frequency", fields)
        self.assertEqual(notes, [])

    def test_a_major_needs_an_event_link_and_keeps_a_community_link(self):
        with self.assertRaises(EventInputError):
            event_helper.check_text_fields({"event_url": " "}, "standalone", "major")
        fields, _ = event_helper.check_text_fields(
            {"event_url": "https://www.start.gg/tournament/x/details", "community_url": "https://discord.gg/x"},
            "standalone", "regional")
        self.assertEqual((fields["event_url"], fields["community_url"]),
                         ("https://www.start.gg/tournament/x", "https://discord.gg/x"))

    def test_empty_optional_fields_become_none(self):
        fields, _ = event_helper.check_text_fields({"frequency": "f", "description": "  "}, "series", "online")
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

    def test_stored_times_show_back_in_a_zone(self):
        self.assertEqual(event_helper.format_local_time("2027-01-16T00:00:00Z", "America/New_York"), "2027-01-15 19:00")
        self.assertEqual(event_helper.format_local_time("2027-01-16T00:00:00Z", "Europe/Paris"), "2027-01-16 01:00")
        for stored in (None, "", "2027-01-16", "soon"):
            with self.subTest(stored=stored):
                self.assertEqual(event_helper.format_local_time(stored, "UTC"), "")

    def test_a_round_trip_through_any_zone_keeps_the_time(self):
        stored = "2027-01-16T00:00:00Z"
        for zone in event_helper.TIMEZONES:
            with self.subTest(zone=zone):
                shown = event_helper.format_local_time(stored, zone)
                self.assertEqual(event_helper.parse_local_time(shown, zone, False), stored)

    def check(self, starts="", ends="", link=False, zone="America/New_York"):
        return event_helper.check_dates({"starts": starts, "ends": ends}, zone, link, now=NOW)

    def test_start_and_end(self):
        self.assertEqual(self.check("2027-01-15 19:00", "2027-01-15 23:00"),
                         ("2027-01-16T00:00:00Z", "2027-01-16T04:00:00Z", []))
        self.assertEqual(self.check("2027-01-15 19:00", zone="Asia/Tokyo"),
                         ("2027-01-15T10:00:00Z", "2027-01-15T10:00:00Z", []))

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


class TestFormIds(unittest.TestCase):
    def test_new_form_ids_carry_the_choices_and_the_name_back(self):
        for name in ("Melty Mondays", "Melty | Mondays", "Mêlée Fête", "メルティ杯 🍵", "a|b|c"):
            with self.subTest(name=name):
                series = event_helper.new_series_form_id("emea", "both", name)
                self.assertEqual(event_helper.read_new_series(series), ("emea", "both", name))
                event = event_helper.new_event_form_id("major", "asia", "lumina", name)
                self.assertEqual(event_helper.read_new_event(event), ("major", "asia", "lumina", name))

    def test_ids_at_their_longest_fit_discords_limit(self):
        name = "M" * 80
        self.assertEqual(len(event_helper.new_series_form_id("asia", "both", name)), 95)
        self.assertEqual(len(event_helper.new_event_form_id("regional", "asia", "both", name)), 96)
        longest = _event("standalone", "regional", owner_id="d" + "9" * 20, event_id="a" * 20)
        self.assertEqual(len(event_helper.edit_event_form_id(longest)), 55)
        self.assertEqual(len(event_helper.edit_series_form_id(_event(owner_id="d" + "9" * 20, event_id="a" * 20))), 54)
        for button in (event_helper.EDIT_DETAILS_BUTTON, event_helper.REMOVE_BUTTON):
            self.assertLessEqual(len(event_helper.build_custom_id(button, "d" + "9" * 20, "a" * 20)), 100)

    def test_a_name_too_long_for_the_id_is_refused(self):
        # "event-new|o|0|a|" is 16 UTF-16 units, so a name of 84 units fits: 42 emoji (two units each).
        for name, fits in (("🍵" * 42, True), ("a" + "🍵" * 41, True), ("a" + "🍵" * 42, False), ("🍵" * 80, False)):
            with self.subTest(units=len(name.encode("utf-16-le")) // 2):
                if fits:
                    event_helper.new_event_form_id("online", "emea", "aacc", name)
                else:
                    with self.assertRaises(EventInputError) as caught:
                        event_helper.new_event_form_id("online", "emea", "aacc", name)
                    self.assertEqual(str(caught.exception), bot_messages.NAME_TOO_LONG_FOR_FORM)
        # "series-new|0|a|" is 15: 85 units, still 42 emoji.
        event_helper.new_series_form_id("emea", "aacc", "a" + "🍵" * 42)
        with self.assertRaises(EventInputError):
            event_helper.new_series_form_id("emea", "aacc", "🍵" * 43)

    def test_tampered_ids_are_checked_again(self):
        cases = {
            "event-new|x|0|a|Name": bot_messages.PICK_FROM_LIST.format(option="type"),
            "event-new|o|9|a|Name": bot_messages.PICK_FROM_LIST.format(option="region"),
            "event-new|o|0|z|Name": bot_messages.PICK_FROM_LIST.format(option="game"),
            "event-new|o|0|a|  ": bot_messages.NAME_BLANK,
            "event-new|o|0|a|" + "x" * 81: "Event name is longer than 80 characters, so I changed nothing.",
            "event-new|o|0|a": bot_messages.STALE_INTERACTION,
            # 1.1.8 forms: event-new|<type>|<region>|<organizer id>|<organizer name>.
            "event-new|o|0|100000000000000001|Melty NA": bot_messages.STALE_INTERACTION,
            "event-new|o|0|100000000000000001|Melty | NA": bot_messages.STALE_INTERACTION,
        }
        for custom_id, expected in cases.items():
            with self.subTest(custom_id=custom_id), self.assertRaises(EventInputError) as caught:
                event_helper.read_new_event(custom_id)
            self.assertEqual(str(caught.exception), expected)
        for custom_id in ("series-new|0|a", "series-new|00|a|Name"):
            with self.subTest(custom_id=custom_id), self.assertRaises(EventInputError) as caught:
                event_helper.read_new_series(custom_id)
            self.assertEqual(str(caught.exception), bot_messages.STALE_INTERACTION)
        # A 1.1.8 edit form: event-save|<owner>|<id>|<type>|<region>|<organizer id>|<name>.
        with self.assertRaises(EventInputError) as caught:
            event_helper.read_edit_event(f"event-save|d{ORGANIZER}|k7q2mz|o|0|{ORGANIZER}|Me")
        self.assertEqual(str(caught.exception), bot_messages.STALE_INTERACTION)


class TestEventRecord(unittest.TestCase):
    def test_the_owner_comes_from_the_key_whatever_the_attributes_say(self):
        legacy = {"PK": "ORG#d1", "SK": "EVENT#k7q2mz", "event_id": "k7q2mz", "organizer_id": "d2",
                  "type": "online", "region": "asia", "name": "Melty Mondays",
                  "host_discord_id": "1", "host_name": "Melty NA", "frequency": "Weekly"}
        event = Event.from_dynamodb(legacy)
        self.assertEqual(event.owner_id, "d1")
        self.assertEqual((event.kind, event.games), (None, None))
        stored = event.to_dynamodb()
        for gone in ("organizer_id", "host_discord_id", "host_name", "organizer_discord_id", "kind", "games"):
            self.assertNotIn(gone, stored)

    def test_kind_and_games_are_stored(self):
        stored = _event("standalone", "online", games=["aacc", "lumina"]).to_dynamodb()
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

    def test_records_are_named_by_name_region_type_and_games(self):
        self.assertEqual(event_helper.describe_event(_event()), "Melty Mondays (North America, Online series, AACC)")
        self.assertEqual(event_helper.describe_event(_event("standalone", "major", games=["aacc", "lumina"])),
                         "Melty Mondays (North America, Major, AACC + Type Lumina)")
        broken = _event(kind=None, event_type="online", games=None, region="moon")
        self.assertEqual(event_helper.describe_event(broken), "Melty Mondays (moon, online, no game)")


class TestForms(unittest.TestCase):
    def forms(self):
        yield "series", event_helper.build_series_form("series-new|0|a|M").to_dict(), 4
        for event_type, count in (("online", 5), ("major", 3), ("regional", 3)):
            yield event_type, event_helper.build_event_form("event-new|o|0|a|M", event_type, "emea").to_dict(), count

    def test_forms_fit_discords_limits(self):
        for name, modal, count in self.forms():
            with self.subTest(form=name):
                self.assertEqual(modal["type"], 9)
                self.assertLessEqual(len(modal["data"]["title"]), 45)
                labels = modal["data"]["components"]
                self.assertEqual(len(labels), count)
                for label in labels:
                    self.assertEqual(label["type"], 18)
                    self.assertLessEqual(len(label["label"]), 45)
                    self.assertLessEqual(len(label.get("description", "")), 100)
                    self.assertLessEqual(len(label["component"]["custom_id"]), 100)

    def test_the_series_event_link_explains_region_tags(self):
        for modal in (event_helper.build_series_form("series-new|0|a|M").to_dict(),
                      event_helper.build_series_form("series-save|d1|abc123", _event()).to_dict()):
            [link] = [c for c in modal["data"]["components"] if c["component"]["custom_id"] == "event_url"]
            self.assertEqual(link["description"], event_helper.SERIES_LINK_HINT)

    def test_the_time_zone_field_is_a_required_single_select_on_the_regions_zone(self):
        modal = event_helper.build_event_form("event-new|o|4|a|M", "online", "asia").to_dict()
        [zone] = [c for c in modal["data"]["components"] if c["component"]["custom_id"] == "timezone"]
        select = zone["component"]
        self.assertEqual(zone["label"], "Time zone")
        self.assertEqual((select["type"], select["min_values"], select["max_values"], select["required"]), (3, 1, 1, True))
        self.assertEqual(len(select["options"]), 21)
        self.assertEqual([o["value"] for o in select["options"] if o.get("default")], ["Asia/Tokyo"])
        for option in select["options"]:
            self.assertLessEqual(max(len(option["label"]), len(option["value"])), 100)

    def test_a_select_field_reads_back_from_a_submit(self):
        # The shape Discord's Component Reference gives for a String Select in a modal submit.
        body = {"member": {"user": {"id": ORGANIZER}}, "data": {"custom_id": "x", "components": [
            {"type": 18, "id": 1, "component": {"type": 3, "id": 2, "custom_id": "timezone", "values": ["UTC"]}},
            {"type": 18, "id": 3, "component": {"type": 3, "id": 4, "custom_id": "empty", "values": []}},
            {"type": 18, "id": 5, "component": {"type": 4, "id": 6, "custom_id": "starts", "value": "2027-01-15"}},
        ]}}
        self.assertEqual(DiscordEvent(body).get_modal_values(),
                         {"timezone": "UTC", "empty": "", "starts": "2027-01-15"})
        self.assertEqual(SelectField("z", "Zone", [("a", "A"), ("b", "B")]).to_dict()["component"]["options"],
                         [{"label": "A", "value": "a"}, {"label": "B", "value": "b"}])


if __name__ == "__main__":
    unittest.main()
