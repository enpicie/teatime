"""/set-icon, /set-banner, /remove-icon, /remove-banner and the Remove button,
driven through bot.py against moto, as Discord would reach them; plus what
images change in the event commands (a changed link, removing an event). The
worker's half is tests/deferred_worker/test_event_images.py."""
from unittest.mock import patch

import commands.event.event_commands as event_commands
import commands.image.image_commands as image_commands
import commands.image.image_helper as image_helper
import constants
import utils.bot_messages as bot_messages
from enums import DiscordCallbackType
from tests.commands.event.test_event_commands import (ADMIN, MAJOR_DETAILS, MAJOR_LINK, ORGANIZER, OTHER,
                                                      SERIES_DETAILS, EventTestCase, _body)

HOST = constants.IMAGES_HOST
STARTGG_ICON = "https://images.start.gg/images/tournament/953720/image-icon.jpg"
STARTGG_BANNER = "https://images.start.gg/images/tournament/953720/image-banner.jpg"
UPLOAD = ("https://cdn.discordapp.com/attachments/1012345678900020080/1234567891233211234/icon.png"
          "?ex=65d903de&is=65c68ede&hm=2481f30dd67f503f54d020ae3b5533b9987fae4e55f2b4e3926e08a3fa3ee24f&")
ATTACHMENT_ID = "1234567891233211234"


def attachment(url=UPLOAD, size=150_000, **extra) -> dict:
    """An attachment object as Discord resolves it (Message Resource, Attachment Structure)."""
    return {"id": ATTACHMENT_ID, "filename": "icon.png", "size": size, "url": url,
            "proxy_url": url.replace("cdn.discordapp.com", "media.discordapp.net"),
            "content_type": "image/png", "width": 512, "height": 512, "ephemeral": True, **extra}


def image_command(name, ref, upload=None, resolved=True, user_id=ORGANIZER, roles=None, dm=False) -> dict:
    options = [{"name": "event", "type": 3, "value": ref}]
    data = {"name": name, "options": options}
    if upload is not None:
        options.append({"name": "image", "type": 11, "value": ATTACHMENT_ID})
        if resolved:
            data["resolved"] = {"attachments": {ATTACHMENT_ID: upload}}
    return _body(user_id, data, 2, roles, dm)


class ImageTestCase(EventTestCase):
    def setUp(self):
        super().setUp()
        self.add_series(details={**SERIES_DETAILS, "event_url": "https://www.start.gg/midweekmelty"})
        self.ref_ = self.ref()
        self.queued()  # the series' own start.gg lookup

    def image(self, name, ref=None, upload=None, **kwargs):
        import bot
        return bot.process_bot_command(image_command(name, ref or self.ref_, upload, **kwargs), self.aws)

    def hand_set_url(self, slot="icon", ref=None, name="0123456789abcdef.png"):
        return f"https://{HOST}/events/{(ref or self.ref_).split('|')[1]}/{slot}-{name}"

    def set_image(self, field, url, ref=None):
        self.table.update_item(Key=self.key(ref or self.ref_), UpdateExpression="SET #f = :u",
                               ExpressionAttributeNames={"#f": field}, ExpressionAttributeValues={":u": url})

    def stored(self, ref=None):
        return self.table.get_item(Key=self.key(ref or self.ref_))["Item"]


class TestSetImage(ImageTestCase):
    def test_owner_gets_saving_and_the_job_carries_the_upload(self):
        for command, slot in (("set-icon", "icon"), ("set-banner", "banner")):
            with self.subTest(command=command):
                response = self.image(command, upload=attachment())
                self.assertEqual(response["data"]["content"], bot_messages.IMAGE_SAVING)
                self.assert_private(response)
                [job] = self.queued()
                self.assertEqual(job["command_name"], "image-set")
                owner_id, event_id = self.ref_.split("|")
                self.assertEqual(job["details"], {"owner_id": owner_id, "event_id": event_id, "slot": slot,
                                                  "name": "Melty Mondays", "url": UPLOAD})
        # The bot itself writes nothing.
        self.assertNotIn("icon_url", self.stored())

    def test_admin_may_set_anyones_image(self):
        response = self.image("set-icon", upload=attachment(), user_id=ADMIN, roles=[])
        self.assertEqual(response["data"]["content"], bot_messages.IMAGE_SAVING)
        self.assertEqual(len(self.queued()), 1)

    def test_refusals_queue_nothing(self):
        unmigrated = self.put_by_hand("old001", type="online", region="north-america", name="Old Weekly")
        cases = {
            "non-owner": (dict(user_id=OTHER), bot_messages.EVENT_NOT_FOUND),
            "no role": (dict(roles=[]), bot_messages.REQUIRE_ORGANIZER_ROLE),
            "a DM": (dict(dm=True), bot_messages.REQUIRE_ORGANIZER_ROLE),
            "unmigrated": (dict(ref=unmigrated), bot_messages.NOT_MIGRATED),
            "no attachment option": (dict(upload=None), bot_messages.ATTACHMENT_MISSING),
            "missing from resolved": (dict(resolved=False), bot_messages.ATTACHMENT_MISSING),
            "wrong host": (dict(upload=attachment(url="https://evil.example/icon.png")),
                           bot_messages.ATTACHMENT_NOT_DISCORD),
            "http": (dict(upload=attachment(url=UPLOAD.replace("https:", "http:"))),
                     bot_messages.ATTACHMENT_NOT_DISCORD),
            "a lookalike host": (dict(upload=attachment(url="https://cdn.discordapp.com.evil.example/x.png")),
                                 bot_messages.ATTACHMENT_NOT_DISCORD),
            "icon over 2 MB": (dict(upload=attachment(size=2_000_001)), "That file is larger than 2 MB."),
            "no size": (dict(upload=attachment(size=None)), "That file is larger than 2 MB."),
        }
        for case, (kwargs, reply) in cases.items():
            kwargs.setdefault("upload", attachment())
            with self.subTest(case=case):
                response = self.image("set-icon", **kwargs)
                self.assertEqual(response["data"]["content"], reply)
                self.assertEqual(self.queued(), [])

    def test_the_banner_cap_is_5_mb(self):
        self.assertEqual(self.image("set-banner", upload=attachment(size=5_000_001))["data"]["content"],
                         "That file is larger than 5 MB.")
        self.assertEqual(self.image("set-banner", upload=attachment(size=4_000_000))["data"]["content"],
                         bot_messages.IMAGE_SAVING)

    def test_without_an_image_host_it_says_so(self):
        with patch.object(constants, "IMAGES_HOST", None):
            response = self.image("set-icon", upload=attachment())
        self.assertEqual(response["data"]["content"], bot_messages.IMAGES_NOT_SET_UP)
        self.assertEqual(self.queued(), [])

    def test_a_failed_dispatch_changes_nothing(self):
        with patch.object(image_commands.deferred_dispatch, "dispatch", side_effect=RuntimeError("sqs down")):
            response = self.image("set-icon", upload=attachment())
        self.assertEqual(response["data"]["content"], bot_messages.IMAGE_DISPATCH_FAILED)

    def test_the_pick_list_is_every_record_that_can_be_edited(self):
        self.add_event("major", name="A Major")
        self.put_by_hand("old001", type="online", region="north-america", name="Old Weekly")
        names = [c["name"] for c in self.choices("set-icon", "event")]
        self.assertEqual(names, ["A Major (North America, Major, AACC)", "Melty Mondays (North America, Online series, AACC)"])


class TestRemoveImage(ImageTestCase):
    def test_a_hand_set_image_asks_first(self):
        self.set_image("icon_url", self.hand_set_url())
        question = self.image("remove-icon")
        self.assertEqual(question["data"]["content"], "Remove the icon of Melty Mondays?")
        remove, cancel = question["data"]["components"][0]["components"]
        self.assertEqual((remove["label"], remove["style"], remove["custom_id"]),
                         ("Remove", 4, f"image-remove|icon|{self.ref_}"))
        self.assertEqual((cancel["label"], cancel["custom_id"]), ("Cancel", "event-cancel"))
        self.assertEqual(self.queued(), [])

    def test_a_start_gg_image_or_none_is_refused(self):
        self.set_image("banner_url", STARTGG_BANNER)
        self.assertEqual(self.image("remove-banner")["data"]["content"], bot_messages.IMAGE_FROM_STARTGG.format(
            name="Melty Mondays", slot="banner"))
        self.assertEqual(self.image("remove-icon")["data"]["content"], bot_messages.IMAGE_NONE.format(
            name="Melty Mondays", slot="icon"))

    def test_remove_queues_the_job_with_what_the_lookup_needs(self):
        icon, banner = self.hand_set_url("icon"), self.hand_set_url("banner")
        self.set_image("icon_url", icon)
        self.set_image("banner_url", banner)
        response = self.press(f"image-remove|icon|{self.ref_}")
        self.assertEqual((response["type"], response["data"]["content"], response["data"]["components"]),
                         (DiscordCallbackType.UPDATE_MESSAGE, bot_messages.REMOVING_IMAGE, []))
        [job] = self.queued()
        self.assertEqual(job["command_name"], "image-remove")
        details = job["details"]
        self.assertEqual((details["slot"], details["url"], details["name"]), ("icon", icon, "Melty Mondays"))
        self.assertEqual((details["short_name"], details["slug"], details["kind"]), ("midweekmelty", None, "series"))
        # The banner is hand-set too: the lookup after the removal must leave it.
        self.assertEqual(details["hand_set"], ["banner_url"])
        # The bot itself writes nothing.
        self.assertEqual(self.stored()["icon_url"], icon)

    def test_cancel_changes_nothing(self):
        self.set_image("icon_url", self.hand_set_url())
        response = self.press("event-cancel")
        self.assertEqual(response["data"]["content"], bot_messages.REMOVE_CANCELLED)
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.stored()["icon_url"], self.hand_set_url())

    def test_the_button_checks_everything_again(self):
        self.set_image("icon_url", self.hand_set_url())
        cases = {
            "non-owner": (dict(user_id=OTHER), bot_messages.EVENT_NOT_FOUND),
            "no role": (dict(roles=[]), bot_messages.REQUIRE_ORGANIZER_ROLE),
        }
        for case, (kwargs, reply) in cases.items():
            with self.subTest(case=case):
                self.assertEqual(self.press(f"image-remove|icon|{self.ref_}", **kwargs)["data"]["content"], reply)
        # Replaced by start.gg's meanwhile: nothing of the organizer's to remove.
        self.set_image("icon_url", STARTGG_ICON)
        response = self.press(f"image-remove|icon|{self.ref_}")
        self.assertEqual(response["data"]["content"], bot_messages.IMAGE_FROM_STARTGG.format(
            name="Melty Mondays", slot="icon"))
        self.assertEqual(response["type"], DiscordCallbackType.UPDATE_MESSAGE)
        self.assertEqual(self.press(f"image-remove|avatar|{self.ref_}")["data"]["content"], bot_messages.STALE_INTERACTION)
        self.assertEqual(self.queued(), [])

    def test_admin_may_remove_and_refusals_on_the_command(self):
        self.set_image("icon_url", self.hand_set_url())
        self.assertIn("Remove the icon", self.image("remove-icon", user_id=ADMIN, roles=[])["data"]["content"])
        unmigrated = self.put_by_hand("old001", type="online", region="north-america", name="Old Weekly")
        for kwargs, reply in ((dict(user_id=OTHER), bot_messages.EVENT_NOT_FOUND),
                              (dict(roles=[]), bot_messages.REQUIRE_ORGANIZER_ROLE),
                              (dict(dm=True), bot_messages.REQUIRE_ORGANIZER_ROLE),
                              (dict(ref=unmigrated), bot_messages.NOT_MIGRATED)):
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                self.assertEqual(self.image("remove-icon", **kwargs)["data"]["content"], reply)


class TestImagesInTheEventCommands(ImageTestCase):
    def test_a_changed_link_clears_start_gg_images_and_keeps_hand_set_ones(self):
        hand_set = self.hand_set_url("icon")
        self.set_image("icon_url", hand_set)
        self.set_image("banner_url", STARTGG_BANNER)
        modal = self.run_command("series-edit", {"series": self.ref_})
        self.submit(modal["data"]["custom_id"], {**SERIES_DETAILS, "event_url": "https://challonge.com/other"})
        saved = self.stored()
        self.assertEqual(saved["icon_url"], hand_set)
        self.assertNotIn("banner_url", saved)

    def test_the_lookup_after_a_save_is_told_which_images_are_hand_set(self):
        self.set_image("banner_url", self.hand_set_url("banner"))
        modal = self.run_command("series-edit", {"series": self.ref_})
        self.submit(modal["data"]["custom_id"], {**SERIES_DETAILS, "event_url": "https://www.start.gg/midweekmelty"})
        [job] = self.queued()
        self.assertEqual(job["details"]["hand_set"], ["banner_url"])

    def test_removing_an_event_queues_the_cleanup_of_its_files(self):
        icon, banner = self.hand_set_url("icon"), self.hand_set_url("banner")
        self.set_image("icon_url", icon)
        self.set_image("banner_url", banner)
        response = self.press(f"event-remove|{self.ref_}")
        self.assertEqual(response["data"]["content"], "Removed Melty Mondays.")
        [job] = self.queued()
        event_id = self.ref_.split("|")[1]
        self.assertEqual((job["command_name"], job["details"]["event_id"]), ("image-cleanup", event_id))
        self.assertEqual(job["details"]["keys"], [icon.split(f"{HOST}/")[1], banner.split(f"{HOST}/")[1]])

    def test_start_gg_images_need_no_cleanup(self):
        self.set_image("icon_url", STARTGG_ICON)
        self.press(f"event-remove|{self.ref_}")
        self.assertEqual(self.queued(), [])

    def test_a_failed_cleanup_never_fails_the_removal(self):
        self.set_image("icon_url", self.hand_set_url())
        with patch.object(event_commands.deferred_dispatch, "dispatch", side_effect=RuntimeError("sqs down")):
            response = self.press(f"event-remove|{self.ref_}")
        self.assertEqual(response["data"]["content"], "Removed Melty Mondays.")
        self.assertEqual(self.events(), [])

    def test_a_major_link_change_still_keeps_a_hand_set_banner(self):
        self.add_event("major", name="A Major")
        ref = self.ref(index=0)
        self.queued()
        banner = self.hand_set_url("banner", ref=ref)
        self.set_image("banner_url", banner, ref=ref)
        modal = self.run_command("event-edit", {"event": ref})
        self.submit(modal["data"]["custom_id"], {**MAJOR_DETAILS, "event_url": f"{MAJOR_LINK}-two"})
        self.assertEqual(self.stored(ref)["banner_url"], banner)


class TestTheImageRule(ImageTestCase):
    def test_both_hosts_and_the_path_rule(self):
        own = f"https://{HOST}/events/k7q2mz/icon-0123456789abcdef.png"
        good = [STARTGG_ICON, own]
        bad = [
            f"https://{HOST}/events/other1/icon-0123456789abcdef.png",   # another record's folder
            f"https://{HOST}/icon.png",                                  # not under events/
            f"https://{HOST}/events/k7q2mz/",                            # a folder, not a file
            f"http://{HOST}/events/k7q2mz/icon.png",
            f"https://user@{HOST}/events/k7q2mz/icon.png",
            f"https://{HOST}:443/events/k7q2mz/icon.png",
            f"https://{HOST}.evil.example/events/k7q2mz/icon.png",
            "https://cdn.discordapp.com/attachments/1/2/icon.png",
            "https://images.start.gg.evil.example/x.png",
            f"https://{HOST}/events/k7q2mz/{'a' * 2000}.png",
            f"https://{HOST}/events/k7q2mz/icon.png?x=1",
            None, 42,
        ]
        for url in good:
            with self.subTest(url=url):
                self.assertTrue(image_helper.check_image_url(url, "k7q2mz"))
        for url in bad:
            with self.subTest(url=url):
                self.assertFalse(image_helper.check_image_url(url, "k7q2mz"))
        self.assertTrue(image_helper.is_hand_set(own))
        self.assertFalse(image_helper.is_hand_set(STARTGG_ICON))
        with patch.object(constants, "IMAGES_HOST", None):
            self.assertFalse(image_helper.is_hand_set(own))
            self.assertFalse(image_helper.check_image_url(own, "k7q2mz"))

    def test_the_invariant_takes_both_hosts_and_refuses_another_records_folder(self):
        import tests.record_invariant as record_invariant
        item = self.stored()
        event_id = item["event_id"]
        for url in (STARTGG_ICON, f"https://{HOST}/events/{event_id}/icon-0123456789abcdef.png"):
            with self.subTest(url=url):
                record_invariant.assert_clean(self, {**item, "icon_url": url})
        with self.assertRaises(AssertionError):
            record_invariant.assert_clean(self, {**item, "icon_url": f"https://{HOST}/events/zzzzzz/icon-1.png"})


class TestAnImageSetDuringAnEditSave(ImageTestCase):
    """The set job lands between the edit save's read and its write. The save
    must not write the old image back: if the old one was hand-set, the set
    job has deleted its file."""
    NEW = f"https://{HOST}/events/EVENT/icon-fedcba9876543210.png"

    def save_with_a_set_landing_in_between(self, ref, command, option, details):
        new = self.NEW.replace("EVENT", ref.split("|")[1])
        real_get = event_commands.db_helper.get_event_or_fail

        def read_then_set(*args):
            found = real_get(*args)
            self.set_image("icon_url", new, ref=ref)  # what the worker's set job writes
            return found

        modal = self.run_command(command, {option: ref})
        with patch.object(event_commands.db_helper, "get_event_or_fail", side_effect=read_then_set):
            response = self.submit(modal["data"]["custom_id"], details)
        return response, new

    def test_the_save_is_refused_and_the_new_image_kept(self):
        before_cases = {"hand-set": self.hand_set_url("icon"), "from start.gg": STARTGG_ICON, "none": None}
        for case, before in before_cases.items():
            with self.subTest(case=case):
                if before:
                    self.set_image("icon_url", before)
                else:
                    self.table.update_item(Key=self.key(self.ref_), UpdateExpression="REMOVE #f",
                                           ExpressionAttributeNames={"#f": "icon_url"})
                stored_before = self.stored()
                response, new = self.save_with_a_set_landing_in_between(
                    self.ref_, "series-edit", "series", {**SERIES_DETAILS, "description": "Changed text"})
                self.assertEqual(response["data"]["content"], bot_messages.FORM_OUT_OF_DATE)
                saved = self.stored()
                # Nothing of the save was written; the record points at the new file, never the old one.
                self.assertEqual(saved, {**stored_before, "icon_url": new})
                self.assertEqual(self.queued(), [])

    def test_an_event_edit_is_held_to_the_same_rule(self):
        self.add_event("major", name="A Major")
        ref = self.ref(index=0)
        self.queued()
        response, new = self.save_with_a_set_landing_in_between(ref, "event-edit", "event", MAJOR_DETAILS)
        self.assertEqual(response["data"]["content"], bot_messages.FORM_OUT_OF_DATE)
        self.assertEqual(self.stored(ref)["icon_url"], new)

    def test_without_a_change_the_save_goes_through_and_names_every_attribute(self):
        self.set_image("icon_url", self.hand_set_url("icon"))
        calls = []
        real_put = self.table.put_item

        def recording_put(**kwargs):
            calls.append(kwargs)
            return real_put(**kwargs)

        modal = self.run_command("series-edit", {"series": self.ref_})
        with patch.object(self.table, "put_item", side_effect=recording_put):
            self.submit(modal["data"]["custom_id"], {**SERIES_DETAILS, "description": "Changed text"})
        self.assertEqual(self.stored()["description"], "Changed text")
        [call] = calls
        self.assertEqual(call["ConditionExpression"],
                         "attribute_exists(#pk) AND #img0 = :img0 AND attribute_not_exists(#img1)")
        self.assertEqual(call["ExpressionAttributeNames"], {"#pk": "PK", "#img0": "icon_url", "#img1": "banner_url"})

    def test_the_read_before_the_save_is_consistent(self):
        calls = []
        real_get = self.table.get_item

        def recording_get(**kwargs):
            calls.append(kwargs)
            return real_get(**kwargs)

        modal = self.run_command("series-edit", {"series": self.ref_})
        with patch.object(self.table, "get_item", side_effect=recording_get):
            self.submit(modal["data"]["custom_id"], SERIES_DETAILS)
        event_reads = [c for c in calls if c["Key"]["SK"].startswith("EVENT#")]
        self.assertTrue(event_reads)
        self.assertTrue(all(c.get("ConsistentRead") is True for c in event_reads))


class TestTheImageRuleExactly(ImageTestCase):
    def test_start_gg_may_carry_a_query_teatimes_host_never(self):
        self.assertTrue(image_helper.check_image_url(f"{STARTGG_ICON}?ehk=abc123&ehkOptimized=xyz", "k7q2mz"))
        own = f"https://{HOST}/events/k7q2mz/icon-0123456789abcdef.png"
        self.assertTrue(image_helper.check_image_url(own, "k7q2mz"))
        for suffix in ("?ehk=abc", "?", "#top", "#"):
            with self.subTest(suffix=suffix):
                self.assertFalse(image_helper.check_image_url(own + suffix, "k7q2mz"))

    def test_teatimes_host_takes_exactly_the_stored_objects_path(self):
        base = f"https://{HOST}/events/k7q2mz"
        good = [f"{base}/icon-0123456789abcdef.png", f"{base}/banner-fedcba9876543210.jpg",
                f"{base}/banner-00000000000000ff.webp"]
        bad = [
            f"{base}/../other1/icon-0123456789abcdef.png",
            f"{base}/./icon-0123456789abcdef.png",
            f"{base}//icon-0123456789abcdef.png",
            f"https://{HOST}/events//k7q2mz/icon-0123456789abcdef.png",
            f"{base}%2Ficon-0123456789abcdef.png",
            f"{base}/%2e%2e/other1/icon-0123456789abcdef.png",
            f"{base}/icon-0123456789abcdef%2Epng",
            f"{base}/icon-0123456789abcdef.png/",
            f"{base}/icon-0123456789ABCDEF.png",
            f"{base}/icon-0123456789abcde.png",
            f"{base}/avatar-0123456789abcdef.png",
            f"{base}/icon-0123456789abcdef.gif",
            f"{base}/icon-0123456789abcdef.svg",
            f"{base}/sub/icon-0123456789abcdef.png",
            f"https://{HOST.upper()}/events/k7q2mz/icon-0123456789abcdef.png",
        ]
        for url in good:
            with self.subTest(url=url):
                self.assertTrue(image_helper.check_image_url(url, "k7q2mz"))
                self.assertEqual(image_helper.stored_key(url, "k7q2mz"), url.split(f"{HOST}/")[1])
        for url in bad:
            with self.subTest(url=url):
                self.assertFalse(image_helper.check_image_url(url, "k7q2mz"))
                self.assertIsNone(image_helper.stored_key(url, "k7q2mz"))
