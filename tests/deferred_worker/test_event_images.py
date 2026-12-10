"""The worker half of hand-set images: the download from Discord (mocked at
requests.get), the checks Pillow makes on the real bytes, the bucket (moto S3)
and the record (moto DynamoDB). Every image is made here with Pillow."""
import io
import sys
import re
from unittest.mock import MagicMock, patch

import boto3
import requests
from botocore.exceptions import ClientError
from PIL import Image, features

import event_images
import handler
import startgg_lookup
import tests.record_invariant as record_invariant
import worker_constants
import worker_messages
from tests.deferred_worker.test_startgg_lookup import (BANNER, EVENT_ID, ICON, IMAGES, ORG, URL, _RecordingTable,
                                                       _WorkerCase, bare_names, BARE_NAMES_ALLOWED)

HOST = worker_constants.IMAGES_HOST
BUCKET = worker_constants.IMAGES_BUCKET
UPLOAD = "https://cdn.discordapp.com/attachments/1012345678900020080/1234567891233211234/icon.png?ex=65d903de&hm=ab"
KEY = re.compile(rf"^events/{EVENT_ID}/(icon|banner)-[0-9a-f]{{16}}\.(png|jpg|webp)$")


def picture(kind="PNG", size=(256, 256), mode="RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, "white").save(out, kind)
    return out.getvalue()


def _download(data: bytes, status=200, headers=None) -> MagicMock:
    """A streamed response, as requests.get(stream=True) gives one, used as a context manager."""
    response = MagicMock()
    response.status_code = status
    response.headers = headers or {}
    response.iter_content.side_effect = lambda size: (data[i:i + size] for i in range(0, len(data), size))
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


class _Services:
    def __init__(self, table, s3_client):
        self.dynamodb_table = table
        self.s3_client = s3_client


class ImageCase(_WorkerCase):
    def setUp(self):
        super().setUp()
        self.s3 = boto3.client("s3", region_name="us-east-1")
        self.s3.create_bucket(Bucket=BUCKET)
        self.services = _Services(self.table, self.s3)

    def details(self, slot="icon", url=UPLOAD):
        return {"owner_id": ORG, "event_id": EVENT_ID, "slot": slot, "name": "Frosty Faustings XIX", "url": url}

    def upload(self, data, slot="icon", **download):
        self.mock_get.return_value = _download(data, **download)
        return event_images.handle_image_set(self.details(slot), self.services)

    def keys(self):
        return sorted(o["Key"] for o in self.s3.list_objects_v2(Bucket=BUCKET).get("Contents", []))

    def put_file(self, key, data=b"x"):
        self.s3.put_object(Bucket=BUCKET, Key=key, Body=data)


class TestSetImage(ImageCase):
    def test_each_accepted_format_is_stored_with_its_type_and_cache_header(self):
        formats = [("PNG", "png", "image/png"), ("JPEG", "jpg", "image/jpeg")]
        if features.check("webp"):
            formats.append(("WEBP", "webp", "image/webp"))
        for kind, extension, content_type in formats:
            with self.subTest(kind=kind):
                result = self.upload(picture(kind))
                saved = self.saved()
                key = saved["icon_url"].removeprefix(f"https://{HOST}/")
                self.assertRegex(key, KEY)
                self.assertTrue(key.endswith(f".{extension}"))
                stored = self.s3.get_object(Bucket=BUCKET, Key=key)
                self.assertEqual((stored["ContentType"], stored["CacheControl"]),
                                 (content_type, "public, max-age=31536000, immutable"))
                self.assertEqual(result, {"content": worker_messages.IMAGE_SAVED.format(
                    slot="icon", name="Frosty Faustings XIX", url=saved["icon_url"])})
                self.assertNotEqual(saved["updated_at"], "2026-12-01T00:00:00Z")
                record_invariant.assert_clean(self, saved)
                # The one it replaced is gone: only this format's file is left.
                self.assertEqual(self.keys(), [key])
        call = self.mock_get.call_args
        self.assertEqual(call.args[0], UPLOAD)
        self.assertEqual((call.kwargs["stream"], call.kwargs["allow_redirects"]), (True, False))
        self.assertEqual(call.kwargs["timeout"], event_images.DOWNLOAD_TIMEOUT)

    def test_a_banner_may_be_any_shape(self):
        self.upload(picture(size=(1600, 400)), slot="banner")
        self.assertRegex(self.saved()["banner_url"].removeprefix(f"https://{HOST}/"), KEY)
        self.assertNotIn("icon_url", self.saved())

    def test_replacing_twice_keeps_only_the_last_file(self):
        self.upload(picture())
        first = self.saved()["icon_url"]
        self.upload(picture("JPEG"))
        second = self.saved()["icon_url"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.keys(), [second.removeprefix(f"https://{HOST}/")])

    def test_replacing_start_ggs_image_deletes_nothing(self):
        self.set_saved(icon_url=ICON)
        self.put_file(f"events/{EVENT_ID}/banner-0000000000000000.png")
        self.upload(picture())
        self.assertEqual(len(self.keys()), 2)

    def assert_rejected(self, result, message):
        self.assertEqual(result, {"content": message})
        self.assertEqual(self.keys(), [])
        self.assertNotIn("icon_url", self.saved())
        self.assertEqual(self.saved()["updated_at"], "2026-12-01T00:00:00Z")

    def test_each_rejected_file(self):
        gif = io.BytesIO()
        Image.new("RGB", (64, 64)).save(gif, "GIF")
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64"/></svg>'
        png = picture(size=(512, 512))
        cases = {
            "GIF": (gif.getvalue(), worker_messages.IMAGE_FORMAT),
            "SVG": (svg, worker_messages.IMAGE_FORMAT),
            "text renamed .png": (b"just some text, not an image\n" * 10, worker_messages.IMAGE_FORMAT),
            "empty": (b"", worker_messages.IMAGE_FORMAT),
            "truncated PNG": (png[:len(png) // 2], worker_messages.IMAGE_DAMAGED),
            "truncated JPEG": (picture("JPEG", (512, 512))[:600], worker_messages.IMAGE_DAMAGED),
            "non-square icon": (picture(size=(600, 400)), worker_messages.IMAGE_NOT_SQUARE.format(width=600, height=400)),
            "wider than 4096": (picture(size=(5000, 10), mode="1"),
                                worker_messages.IMAGE_TOO_MANY_PIXELS.format(side=4096)),
        }
        for case, (data, message) in cases.items():
            with self.subTest(case=case):
                self.assert_rejected(self.upload(data), message)

    def test_a_decompression_bomb_is_refused_before_decoding(self):
        too_many = worker_messages.IMAGE_TOO_MANY_PIXELS.format(side=4096)
        # Past the pixel limit (a warning in Pillow) and past twice it (an error): both refused.
        for size in ((4500, 4500), (9000, 9000)):
            with self.subTest(size=size):
                bomb = picture(size=size, mode="1")
                self.assertLess(len(bomb), 2_000_000)  # small on disk, huge in memory
                self.assert_rejected(self.upload(bomb), too_many)

    def test_a_download_larger_than_declared_is_cut_off(self):
        # Discord said 150 KB; the stream keeps going past 2 MB.
        self.assert_rejected(self.upload(b"\x89PNG" + b"\0" * 2_100_000), "That file is larger than 2 MB.")
        self.assert_rejected(self.upload(picture(), headers={"Content-Length": "9000000"}),
                             "That file is larger than 2 MB.")
        # A banner's cap is 5 MB.
        result = self.upload(b"\0" * 5_000_001, slot="banner")
        self.assertEqual(result, {"content": "That file is larger than 5 MB."})

    def test_a_failed_download_changes_nothing(self):
        for case, kwargs in {"forbidden": dict(status=403), "a redirect": dict(status=302)}.items():
            with self.subTest(case=case):
                self.assert_rejected(self.upload(picture(), **kwargs), worker_messages.DOWNLOAD_FAILED)
        self.mock_get.return_value = None
        self.mock_get.side_effect = requests.ConnectionError("discord down")
        self.assert_rejected(event_images.handle_image_set(self.details(), self.services),
                             worker_messages.DOWNLOAD_FAILED)
        self.mock_get.side_effect = requests.Timeout("slow")
        self.assert_rejected(event_images.handle_image_set(self.details(), self.services),
                             worker_messages.DOWNLOAD_FAILED)

    def test_a_url_off_discords_cdn_is_never_fetched(self):
        for url in ("https://evil.example/icon.png", "http://cdn.discordapp.com/x.png",
                    "https://cdn.discordapp.com.evil.example/x.png", "https://user@cdn.discordapp.com/x.png"):
            with self.subTest(url=url):
                result = event_images.handle_image_set(self.details(url=url), self.services)
                self.assertEqual(result, {"content": worker_messages.ATTACHMENT_NOT_DISCORD})
        self.mock_get.assert_not_called()
        self.assertTrue(event_images.is_discord_cdn("https://media.discordapp.net/attachments/1/2/x.png"))

    def test_the_new_file_is_deleted_when_the_record_vanished_mid_upload(self):
        self.mock_get.return_value = _download(picture())
        real_put = self.s3.put_object

        def put_then_remove_the_record(**kwargs):
            real_put(**kwargs)
            self.table.delete_item(Key=self.key())

        with patch.object(self.s3, "put_object", side_effect=put_then_remove_the_record):
            result = event_images.handle_image_set(self.details(), self.services)
        self.assertEqual(result, {"content": worker_messages.IMAGE_EVENT_GONE})
        self.assertEqual(self.keys(), [])
        self.assertIsNone(self.saved())

    def test_a_store_failure_changes_nothing(self):
        self.mock_get.return_value = _download(picture())
        error = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "PutObject")
        with patch.object(self.s3, "put_object", side_effect=error):
            self.assert_rejected(event_images.handle_image_set(self.details(), self.services),
                                 worker_messages.IMAGE_STORE_FAILED)

    def test_without_the_bucket_or_host_it_says_so(self):
        with patch.object(worker_constants, "IMAGES_BUCKET", None):
            result = event_images.handle_image_set(self.details(), self.services)
        self.assertEqual(result, {"content": worker_messages.IMAGES_NOT_SET_UP})
        self.mock_get.assert_not_called()


class TestRemoveImage(ImageCase):
    def hand_set(self, slot="icon"):
        key = f"events/{EVENT_ID}/{slot}-0123456789abcdef.png"
        self.put_file(key)
        url = f"https://{HOST}/{key}"
        self.set_saved(**{f"{slot}_url": url})
        return key, url

    def remove(self, url, slot="icon", **extra):
        details = {**self.details(slot, url), "kind": "standalone", "event_type": "major", "games": ["aacc"],
                   "event_url": URL, "slug": "frosty-faustings-xix-2027", "short_name": None, "hand_set": [], **extra}
        return event_images.handle_image_remove(details, self.services)

    def test_on_a_start_gg_record_start_ggs_image_comes_back(self):
        key, url = self.hand_set()
        self.answer(IMAGES)
        result = self.remove(url)
        self.assertEqual(self.saved()["icon_url"], ICON)
        self.assertEqual(self.keys(), [])
        self.assertEqual(result, {"content": worker_messages.IMAGE_REMOVED_STARTGG_BACK.format(
            slot="icon", name="Frosty Faustings XIX")})
        record_invariant.assert_clean(self, self.saved())

    def test_the_lookup_after_a_removal_gets_the_records_region(self):
        # It rewrites an online record's dates too, so it follows the record's region tags.
        key, url = self.hand_set()
        self.answer(IMAGES)
        real = startgg_lookup.refresh_event
        with patch.object(startgg_lookup, "refresh_event", side_effect=real) as spy:
            self.remove(url, region="emea")
        self.assertEqual(spy.call_args.args[6], "emea")
        self.assertEqual(self.saved()["icon_url"], ICON)

    def test_a_tournament_without_that_image_leaves_none(self):
        key, url = self.hand_set()
        self.answer([{"url": BANNER, "type": "banner"}])
        result = self.remove(url)
        self.assertNotIn("icon_url", self.saved())
        self.assertEqual(result["content"], worker_messages.IMAGE_REMOVED_STARTGG_NONE.format(
            slot="icon", name="Frosty Faustings XIX"))

    def test_a_failed_lookup_still_removes_and_says_why(self):
        key, url = self.hand_set()
        self.mock_post.side_effect = requests.ConnectionError("down")
        result = self.remove(url)
        self.assertNotIn("icon_url", self.saved())
        self.assertEqual(self.keys(), [])
        self.assertIn("I couldn't get start.gg's icon", result["content"])

    def test_the_other_hand_set_image_survives_the_lookup(self):
        _, icon = self.hand_set("icon")
        banner_key, banner = self.hand_set("banner")
        self.answer(IMAGES)
        self.remove(icon, hand_set=["banner_url"])
        self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (ICON, banner))
        self.assertEqual(self.keys(), [banner_key])

    def test_on_a_record_without_a_start_gg_link_nothing_comes_back(self):
        self.set_saved(event_url="https://challonge.com/frosty")
        key, url = self.hand_set()
        result = self.remove(url, event_url="https://challonge.com/frosty", slug=None, short_name=None)
        self.assertNotIn("icon_url", self.saved())
        self.assertEqual(result["content"], worker_messages.IMAGE_REMOVED.format(slot="icon", name="Frosty Faustings XIX"))
        self.mock_post.assert_not_called()

    def test_a_changed_image_is_not_removed(self):
        key, url = self.hand_set()
        result = self.remove(url.replace("0123456789abcdef", "fedcba9876543210"))
        self.assertEqual(result["content"], worker_messages.IMAGE_REMOVE_CHANGED.format(slot="icon"))
        self.assertEqual(self.saved()["icon_url"], url)
        self.assertEqual(self.keys(), [key])


class TestCleanup(ImageCase):
    def test_it_deletes_the_removed_events_files_and_says_nothing(self):
        keys = [f"events/{EVENT_ID}/icon-0123456789abcdef.png", f"events/{EVENT_ID}/banner-0123456789abcdef.png"]
        for key in keys:
            self.put_file(key)
        self.put_file("events/other1/icon-0123456789abcdef.png")
        result = event_images.handle_image_cleanup(
            {"owner_id": ORG, "event_id": EVENT_ID, "keys": keys + ["events/other1/icon-0123456789abcdef.png"]},
            self.services)
        self.assertIsNone(result)
        self.assertEqual(self.keys(), ["events/other1/icon-0123456789abcdef.png"])

    def test_a_failed_delete_only_logs(self):
        error = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "DeleteObject")
        with patch.object(self.s3, "delete_object", side_effect=error), self.assertLogs(level="WARNING") as logs:
            event_images.handle_image_cleanup({"owner_id": ORG, "event_id": EVENT_ID,
                                               "keys": [f"events/{EVENT_ID}/icon-0123456789abcdef.png"]},
                                              self.services)
        self.assertTrue(any("orphan left" in line for line in logs.output))

    def test_the_handler_leaves_the_reply_alone(self):
        body = {"application_id": "1", "token": "t"}
        payload = {"command_name": "image-cleanup", "event_body": body,
                   "details": {"owner_id": ORG, "event_id": EVENT_ID, "keys": []}}
        with patch.object(handler.discord_followup, "edit_original") as edit, \
                patch.object(handler.aws_client, "get_aws_services", return_value=self.services):
            handler._process_record(payload)
        edit.assert_not_called()


class TestTheLookupNeverTouchesAHandSetImage(ImageCase):
    """Every branch of the start.gg lookup and the weekly refresh."""
    def hand_set_both(self):
        icon = f"https://{HOST}/events/{EVENT_ID}/icon-0123456789abcdef.png"
        banner = f"https://{HOST}/events/{EVENT_ID}/banner-0123456789abcdef.png"
        self.set_saved(icon_url=icon, banner_url=banner)
        return icon, banner

    def run_lookup(self, hand_set):
        from tests.deferred_worker.test_startgg_lookup import DETAILS
        return startgg_lookup.handle_startgg_lookup({**DETAILS, "hand_set": hand_set}, self.services)

    def test_success_with_images_leaves_them(self):
        icon, banner = self.hand_set_both()
        self.answer(IMAGES)
        self.run_lookup(["icon_url", "banner_url"])
        self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (icon, banner))
        self.assertEqual(self.saved()["start_at"], "2027-02-14T15:00:00Z")  # the rest was written

    def test_a_tournament_without_images_removes_nothing(self):
        icon, banner = self.hand_set_both()
        self.answer([])
        self.run_lookup(["icon_url", "banner_url"])
        self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (icon, banner))

    def test_a_failed_lookup_writes_nothing(self):
        icon, banner = self.hand_set_both()
        self.mock_post.side_effect = requests.ConnectionError("down")
        self.run_lookup(["icon_url", "banner_url"])
        self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (icon, banner))

    def test_one_hand_set_and_one_from_start_gg(self):
        icon = f"https://{HOST}/events/{EVENT_ID}/icon-0123456789abcdef.png"
        self.set_saved(icon_url=icon, banner_url="https://images.start.gg/images/tournament/1/old-banner.jpg")
        self.answer(IMAGES)
        self.run_lookup(["icon_url"])
        self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (icon, BANNER))

    def test_an_image_set_by_hand_after_the_save_fails_the_write_instead(self):
        # A job queued without knowing (1.2.2's bot, or a /set-icon landing meanwhile).
        icon, banner = self.hand_set_both()
        self.answer(IMAGES)
        result = self.run_lookup([])
        self.assertEqual(result["content"], worker_messages.EVENT_CHANGED)
        self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (icon, banner))
        self.assertNotIn("start_at", self.saved())

    def test_the_weekly_refresh_reads_hand_set_images_from_the_record(self):
        import startgg_refresh
        icon, banner = self.hand_set_both()
        self.answer(IMAGES, slug="frosty-faustings-xix-2027")
        with patch.object(startgg_refresh, "_wait"):
            counts = startgg_refresh.run(self.table)
        self.assertEqual(counts["refreshed"], 1)
        self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (icon, banner))
        self.assertEqual(startgg_lookup.hand_set_fields(self.saved()), ["icon_url", "banner_url"])
        # Without a host configured, nothing counts as hand-set.
        with patch.object(worker_constants, "IMAGES_HOST", None):
            self.assertEqual(startgg_lookup.hand_set_fields(self.saved()), [])

    def test_the_weekly_refresh_with_start_gg_failing_or_imageless(self):
        import startgg_refresh
        icon, banner = self.hand_set_both()
        for case in ("failing", "imageless"):
            with self.subTest(case=case):
                if case == "failing":
                    self.mock_post.side_effect = requests.ConnectionError("down")
                else:
                    self.mock_post.side_effect = None
                    self.answer([])
                with patch.object(startgg_refresh, "_wait"):
                    startgg_refresh.run(self.table)
                self.assertEqual((self.saved()["icon_url"], self.saved()["banner_url"]), (icon, banner))


class TestImageExpressions(ImageCase):
    """No attribute named bare in any new expression (moto doesn't reject reserved words)."""
    def test_set_and_remove_name_every_attribute_through_placeholders(self):
        recording = _RecordingTable(self.table)
        services = _Services(recording, self.s3)
        self.mock_get.return_value = _download(picture())
        event_images.handle_image_set(self.details(), services)
        url = self.saved()["icon_url"]
        event_images.handle_image_remove({**self.details(url=url), "kind": "standalone", "event_type": "major",
                                          "event_url": "https://challonge.com/x"}, services)
        self.assertEqual(len(recording.calls), 2)
        for call in recording.calls:
            for key in ("UpdateExpression", "ConditionExpression"):
                with self.subTest(expression=call[key]):
                    self.assertEqual(bare_names(call[key]) - BARE_NAMES_ALLOWED - {"PK"}, set())
                    self.assertNotIn("PK", re.findall(r"(?<![#:\w])[A-Za-z_]\w*", call[key]))
        self.assertEqual(recording.calls[0]["ExpressionAttributeNames"],
                         {"#image": "icon_url", "#updated": "updated_at", "#pk": "PK"})


class TestWithoutPillow(ImageCase):
    """A missing or broken Pillow in the layer: only image jobs fail."""
    def without_pillow(self):
        patcher = patch.dict(sys.modules, {"PIL": None, "PIL.Image": None})
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.modules.pop("event_images", None)
        self.addCleanup(sys.modules.__setitem__, "event_images", event_images)

    def process(self, command_name, details):
        payload = {"command_name": command_name, "event_body": {"application_id": "1", "token": "t"},
                   "details": details}
        with patch.object(handler.discord_followup, "edit_original") as edit, \
                patch.object(handler.aws_client, "get_aws_services", return_value=self.services):
            handler._process_record(payload)
        return edit

    def test_the_start_gg_lookup_still_runs(self):
        from tests.deferred_worker.test_startgg_lookup import DETAILS
        self.without_pillow()
        self.answer(IMAGES)
        edit = self.process("startgg-lookup", DETAILS)
        self.assertEqual(self.saved()["start_at"], "2027-02-14T15:00:00Z")
        self.assertEqual(self.saved()["icon_url"], ICON)
        self.assertIn("Frosty Faustings XIX", edit.call_args.kwargs["content"])

    def test_an_image_job_answers_and_writes_nothing(self):
        self.without_pillow()
        before = self.saved()
        with self.assertLogs(level="ERROR") as logs:
            edit = self.process("image-set", self.details())
        self.assertEqual(edit.call_args.kwargs["content"], worker_messages.IMAGES_UNAVAILABLE)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.keys(), [])
        self.mock_get.assert_not_called()
        self.assertTrue(any("image jobs unavailable" in line for line in logs.output))
        with self.assertLogs(level="ERROR"):
            edit = self.process("image-cleanup", {"owner_id": ORG, "event_id": EVENT_ID, "keys": []})
        edit.assert_not_called()


class TestOneImageRule(ImageCase):
    """The bot's rule (also the invariant's) and the worker's agree."""
    def test_start_gg_urls_are_judged_the_same_by_the_bot_and_the_worker(self):
        import commands.image.image_helper as image_helper
        import worker_startgg_api
        urls = [
            ICON, f"{ICON}?ehk=abc123&ehkOptimized=xyz", f"{ICON}#frag",
            ICON.replace("https:", "http:"), ICON.replace("images.start.gg", "IMAGES.START.GG"),
            ICON.replace("images.start.gg", "images.start.gg:443"),
            ICON.replace("images.start.gg", "user@images.start.gg"),
            ICON.replace("images.start.gg", "cdn.images.start.gg"),
            ICON.replace("images.start.gg", "images.start.gg.evil.example"),
            ICON + " x", ICON + "\\x", "https://images.start.gg/" + "a" * 2000, "", None,
            f"https://{HOST}/events/{EVENT_ID}/icon-0123456789abcdef.png",
        ]
        for url in urls:
            with self.subTest(url=url):
                worker = worker_startgg_api._image_url(url) is not None
                self.assertEqual(image_helper.is_startgg_image_url(url), worker)
                if url != f"https://{HOST}/events/{EVENT_ID}/icon-0123456789abcdef.png":
                    self.assertEqual(image_helper.check_image_url(url, EVENT_ID), worker)

    def test_the_worker_stores_only_keys_the_bot_and_the_invariant_accept(self):
        import commands.image.image_helper as image_helper
        for slot, kind in (("icon", "PNG"), ("banner", "JPEG")):
            with self.subTest(slot=slot):
                self.upload(picture(kind, (300, 300)), slot=slot)
                url = self.saved()[f"{slot}_url"]
                self.assertTrue(image_helper.check_image_url(url, EVENT_ID))
                self.assertEqual(event_images.stored_key(url, EVENT_ID), image_helper.stored_key(url, EVENT_ID))
                record_invariant.assert_clean(self, self.saved())
        self.assertIsNone(event_images.stored_key(f"https://{HOST}/events/{EVENT_ID}/../x/icon-0123456789abcdef.png",
                                                  EVENT_ID))
