"""Every upload is re-saved before it is stored: same format, upright, no
embedded metadata, the ICC profile and transparency kept, an animation's
first frame only. Every image is made here with Pillow and re-opened from the
stored bytes."""
import io
from unittest.mock import patch

from PIL import ExifTags, Image, ImageCms, features
from PIL.PngImagePlugin import PngInfo

import event_images
import worker_messages
from tests.deferred_worker.test_event_images import HOST, ImageCase

GPS_SECRET = "SECRETDATUM-48.8584N"
CAMERA_SECRET = "SecretCam Model X9"
TEXT_SECRET = "secret-text-chunk"
XMP_SECRET = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description>secret-xmp</rdf:Description></x:xmpmeta>'
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def _exif(orientation=None) -> Image.Exif:
    exif = Image.Exif()
    exif[ExifTags.Base.Model] = CAMERA_SECRET
    exif[ExifTags.Base.Make] = "SecretMaker"
    exif[ExifTags.Base.DateTime] = "2026:11:30 21:15:00"
    exif[ExifTags.IFD.GPSInfo] = {ExifTags.GPS.GPSLatitudeRef: "N", ExifTags.GPS.GPSMapDatum: GPS_SECRET}
    if orientation:
        exif[ExifTags.Base.Orientation] = orientation
    return exif


def _save(image: Image.Image, kind: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, kind, **options)
    return out.getvalue()


class MetadataCase(ImageCase):
    def stored_bytes(self, slot="icon") -> bytes:
        key = self.saved()[f"{slot}_url"].removeprefix(f"https://{HOST}/")
        return self.s3.get_object(Bucket=event_images.constants.IMAGES_BUCKET, Key=key)["Body"].read()

    def stored_object(self, slot="icon") -> dict:
        key = self.saved()[f"{slot}_url"].removeprefix(f"https://{HOST}/")
        return self.s3.get_object(Bucket=event_images.constants.IMAGES_BUCKET, Key=key)

    def assert_no_metadata(self, data: bytes):
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(dict(image.getexif()), {})
            for key in ("exif", "xmp", "XML:com.adobe.xmp", "comment", "Comment", "Description", "photoshop"):
                self.assertNotIn(key, image.info)
            self.assertEqual(getattr(image, "text", {}) or {}, {})
        for secret in (GPS_SECRET.encode(), CAMERA_SECRET.encode(), b"SecretMaker", TEXT_SECRET.encode(),
                       b"secret-xmp", b"2026:11:30", b"Exif\x00\x00"):
            self.assertNotIn(secret, data)


class TestNothingButPixelsIsStored(MetadataCase):
    def test_a_jpeg_with_gps_and_a_camera_loses_all_exif(self):
        upload = _save(Image.new("RGB", (400, 400), "red"), "JPEG", exif=_exif(), comment=TEXT_SECRET.encode())
        self.assertIn(GPS_SECRET.encode(), upload)  # the secret really was in the upload
        self.upload(upload)
        stored = self.stored_bytes()
        self.assert_no_metadata(stored)
        with Image.open(io.BytesIO(stored)) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (400, 400)))
        self.assertEqual(self.stored_object()["ContentType"], "image/jpeg")

    def test_orientation_6_is_stored_upright_with_no_orientation_tag(self):
        wide = Image.new("RGB", (400, 200), "white")
        wide.paste((255, 0, 0), (0, 0, 40, 40))  # a red corner, top left as saved
        self.upload(_save(wide, "JPEG", exif=_exif(orientation=6)), slot="banner")
        with Image.open(io.BytesIO(self.stored_bytes("banner"))) as image:
            self.assertEqual(image.size, (200, 400))
            self.assertNotIn(ExifTags.Base.Orientation, image.getexif())
            # Orientation 6 means "rotate 90° clockwise to view": the red corner ends top right.
            red, green, blue = image.convert("RGB").getpixel((190, 10))
            self.assertGreater(red, 200)
            self.assertLess(green, 60)

    def test_an_icon_is_judged_square_on_its_upright_shape(self):
        result = self.upload(_save(Image.new("RGB", (400, 300)), "JPEG", exif=_exif(orientation=6)))
        self.assertEqual(result, {"content": worker_messages.IMAGE_NOT_SQUARE.format(width=300, height=400)})
        self.assertEqual(self.keys(), [])

    def test_png_text_chunks_and_exif_are_dropped(self):
        info = PngInfo()
        info.add_text("Comment", TEXT_SECRET)
        info.add_itxt("Description", TEXT_SECRET)
        upload = _save(Image.new("RGBA", (300, 300), (0, 0, 255, 128)), "PNG", pnginfo=info, exif=_exif())
        self.assertIn(TEXT_SECRET.encode(), upload)
        self.assertIn(b"eXIf", upload)
        self.upload(upload)
        stored = self.stored_bytes()
        self.assert_no_metadata(stored)
        for chunk in (b"tEXt", b"iTXt", b"zTXt", b"eXIf"):
            self.assertNotIn(chunk, stored)

    def test_a_webp_with_exif_and_xmp_loses_both(self):
        upload = _save(Image.new("RGB", (300, 300), "green"), "WEBP", exif=_exif(), xmp=XMP_SECRET)
        self.assertIn(b"secret-xmp", upload)
        self.upload(upload)
        stored = self.stored_bytes()
        self.assert_no_metadata(stored)
        for chunk in (b"EXIF", b"XMP "):
            self.assertNotIn(chunk, stored)
        self.assertEqual(self.stored_object()["ContentType"], "image/webp")

    def test_the_icc_profile_survives_in_each_format(self):
        for kind, mode in (("PNG", "RGB"), ("JPEG", "RGB"), ("WEBP", "RGB")):
            with self.subTest(kind=kind):
                self.upload(_save(Image.new(mode, (256, 256), "orange"), kind, icc_profile=SRGB, exif=_exif()))
                with Image.open(io.BytesIO(self.stored_bytes())) as image:
                    self.assertEqual((image.format, image.info.get("icc_profile")), (kind, SRGB))
                self.assert_no_metadata(self.stored_bytes())

    def test_transparency_survives_in_png_and_webp(self):
        for kind in ("PNG", "WEBP"):
            with self.subTest(kind=kind):
                image = Image.new("RGBA", (128, 128), (255, 0, 0, 255))
                image.paste((0, 0, 0, 0), (0, 0, 64, 64))
                self.upload(_save(image, kind, lossless=True) if kind == "WEBP" else _save(image, kind))
                with Image.open(io.BytesIO(self.stored_bytes())) as stored:
                    rgba = stored.convert("RGBA")
                    self.assertEqual(rgba.getpixel((10, 10))[3], 0)
                    self.assertEqual(rgba.getpixel((100, 100))[3], 255)

    def test_a_palette_png_with_a_transparent_colour_keeps_it(self):
        image = Image.new("P", (64, 64), 1)
        image.putpalette([0, 0, 0, 255, 0, 0] + [0] * 762)
        image.paste(0, (0, 0, 32, 32))
        self.upload(_save(image, "PNG", transparency=0))
        with Image.open(io.BytesIO(self.stored_bytes())) as stored:
            rgba = stored.convert("RGBA")
            self.assertEqual(rgba.getpixel((5, 5))[3], 0)
            self.assertEqual(rgba.getpixel((50, 50)), (255, 0, 0, 255))

    def test_an_animation_keeps_its_first_frame_only(self):
        kinds = ["PNG"] + (["WEBP"] if features.check("webp") else [])
        for kind in kinds:
            with self.subTest(kind=kind):
                frames = [Image.new("RGB", (128, 128), colour) for colour in ("red", "lime", "blue")]
                upload = _save(frames[0], kind, save_all=True, append_images=frames[1:], duration=100, loop=0)
                with Image.open(io.BytesIO(upload)) as check:
                    self.assertEqual(check.n_frames, 3)  # the upload really was animated
                self.upload(upload)
                with Image.open(io.BytesIO(self.stored_bytes())) as stored:
                    self.assertEqual(getattr(stored, "n_frames", 1), 1)
                    self.assertFalse(getattr(stored, "is_animated", False))
                    red, green, blue = stored.convert("RGB").getpixel((64, 64))
                    self.assertGreater(red, 200)
                    self.assertLess(green + blue, 60)

    def test_dimensions_unchanged_and_the_upload_never_passed_through(self):
        clean_png = _save(Image.new("RGB", (512, 512), "white"), "PNG") + b"trailing bytes after IEND"
        clean_jpeg = _save(Image.new("RGB", (640, 360), "white"), "JPEG", quality=40)
        for slot, upload, kind in (("icon", clean_png, "PNG"), ("banner", clean_jpeg, "JPEG")):
            with self.subTest(kind=kind):
                with patch.object(self.s3, "put_object", wraps=self.s3.put_object) as put:
                    self.upload(upload, slot=slot)
                body = put.call_args.kwargs["Body"]
                self.assertNotEqual(body, upload)
                self.assertEqual(body, self.stored_bytes(slot))
                with Image.open(io.BytesIO(body)) as stored, Image.open(io.BytesIO(upload)) as original:
                    self.assertEqual((stored.format, stored.size), (kind, original.size))

    def test_a_cmyk_jpeg_and_a_16_bit_png_are_stored(self):
        self.upload(_save(Image.new("CMYK", (200, 200), (0, 255, 255, 0)), "JPEG"))
        with Image.open(io.BytesIO(self.stored_bytes())) as stored:
            self.assertEqual((stored.format, stored.mode), ("JPEG", "CMYK"))
        self.upload(_save(Image.new("I;16", (200, 200), 40000), "PNG"))
        with Image.open(io.BytesIO(self.stored_bytes())) as stored:
            self.assertEqual(stored.format, "PNG")

    def test_a_lossless_webp_stays_lossless_and_a_lossy_one_lossy(self):
        art = Image.new("RGB", (96, 96), "white")
        art.paste((12, 34, 56), (10, 10, 50, 50))
        self.upload(_save(art, "WEBP", lossless=True))
        stored = self.stored_bytes()
        self.assertTrue(event_images._is_lossless_webp(stored))
        with Image.open(io.BytesIO(stored)) as image:
            self.assertEqual(image.convert("RGB").getpixel((20, 20)), (12, 34, 56))
        self.upload(_save(art, "WEBP", quality=50))
        self.assertFalse(event_images._is_lossless_webp(self.stored_bytes()))

    def test_a_failed_re_save_stores_and_writes_nothing(self):
        before = self.saved()
        upload = _save(Image.new("RGB", (300, 300)), "PNG")
        with patch.object(event_images.Image.Image, "save", side_effect=OSError("encoder broke")):
            result = self.upload(upload)
        self.assertEqual(result, {"content": worker_messages.IMAGE_RESAVE_FAILED})
        self.assertEqual(self.keys(), [])
        self.assertEqual(self.saved(), before)
