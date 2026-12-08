"""The forecast map of an issue, drawn from the rows the studio shows - corrections
included - and promoted into the Wagtail library once per version; the API the studio
reads the hours and conditions through."""
import base64
import hashlib
import io
import json
import tempfile
from datetime import date
from unittest import mock, skipUnless

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.files.images import ImageFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image as PILImage
from wagtail.images import get_image_model

DAY = date(2026, 10, 5)


def png(color):
    out = io.BytesIO()
    PILImage.new("RGB", (40, 30), color).save(out, "PNG")
    return out.getvalue()


def add_country():
    from adminboundarymanager.models import AdminBoundary

    square = MultiPolygon(Polygon(((-6, 9), (3, 9), (3, 15), (-6, 15), (-6, 9))), srid=4326)
    AdminBoundary.objects.create(level=0, gid_0="BF", name_0="Burkina Faso", geom=square)


def ouaga(**values):
    return {"slug": "ouagadougou", "name": "Ouagadougou", "symbol": "clearsky_day",
            "tmax": 35.6, "tmin": 24.4, "temp": None, **values}


@skipUnless(apps.is_installed("forecastmanager"), "forecastmanager is not installed")
class ForecastLibraryTests(TestCase):
    def setUp(self):
        from .test_cities import publish_city_forecasts

        publish_city_forecasts()
        add_country()
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        media_root = override_settings(MEDIA_ROOT=media.name)
        media_root.enable()
        self.addCleanup(media_root.disable)

        self.client.force_login(
            get_user_model().objects.create_superuser("admin", "a@example.com", "pw"))
        self.url = reverse("bulletin_studio:forecast")

    def post(self, body):
        return self.client.post(self.url, json.dumps(body), content_type="application/json")

    def test_the_rows_are_checked_against_the_site(self):
        from bulletin_studio.forecast.library import collection_of

        fc = collection_of(DAY, "Matin", [
            ouaga(name="Renamed", tmax=float("inf")),
            {"slug": "bobo-dioulasso", "symbol": "../../etc/passwd", "temp": "hot"},
            {"slug": "atlantis", "symbol": "rain"},
            "nonsense", {"name": "no slug"},
        ])
        self.assertEqual(fc["date"], "2026-10-05")
        first, second = (f["properties"] for f in fc["features"])
        self.assertEqual(first, {"effective_period_label": "Matin", "city": "Ouagadougou",
                                 "city_slug": "ouagadougou", "condition": "clearsky_day",
                                 "air_temperature_min": 24.4},
                         "the site's name, numbers only")
        self.assertIsNone(second["condition"], "a symbol the site does not have")
        self.assertNotIn("air_temperature", second)
        self.assertEqual(fc["features"][0]["geometry"]["coordinates"], [-1.5, 12.4])
        with self.assertRaises(ValueError):
            collection_of(DAY, "", {"rows": []})

    def test_a_correction_changes_the_map(self):
        from bulletin_studio.forecast.library import draw

        sunny = draw(DAY, "Matin", [ouaga()])
        self.assertTrue(sunny.startswith(b"\x89PNG"))
        self.assertEqual(draw(DAY, "Matin", [ouaga()]), sunny, "the same rows, the same map")
        self.assertNotEqual(draw(DAY, "Matin", [ouaga(symbol="rain")]), sunny)
        self.assertNotEqual(draw(DAY, "Après-midi", [ouaga()]), sunny, "the name of the hour is on it")
        with self.assertRaises(ValueError):
            draw(DAY, "Matin", [ouaga()], preset="../../secrets")

    def test_the_date_is_in_the_admins_language(self):
        from django.utils import translation
        from django.utils.formats import date_format

        from bulletin_studio.forecast.library import collection_of
        from bulletin_studio.forecast.snapshots import render_collection

        fc = collection_of(DAY, "Matin", [ouaga()])
        written = {}
        for language in ("fr", "en"):
            with translation.override(language):
                # ClimWeb's own catalog and formats, as in the issues' titles
                written[language] = date_format(DAY, "DATE_FORMAT")
                self.assertIn(f"Burkina Faso — {written[language]}", render_collection(fc)[0])
        self.assertEqual(written["en"], "Oct. 5, 2026")
        self.assertIn("ctobre", written["fr"])
        with translation.override("ar"):
            self.assertIn("Burkina Faso — 05/10/2026", render_collection(fc)[0],
                          "figures only: cairosvg would break the Arabic month")

    def test_the_boundaries_are_simplified_once(self):
        from bulletin_studio.forecast import render
        from bulletin_studio.forecast.library import draw

        with mock.patch.object(render, "base_layer", wraps=render.base_layer) as base_layer:
            draw(DAY, "Matin", [ouaga()])
            draw(DAY, "Matin", [ouaga(symbol="rain")])
            self.assertEqual(base_layer.call_count, 1)
            add_country()  # new boundaries
            draw(DAY, "Matin", [ouaga()])
            self.assertEqual(base_layer.call_count, 2)

    def test_a_version_is_promoted_once(self):
        from bulletin_studio.forecast.library import promote

        image = promote(png("red"), DAY, "Matin")
        self.assertEqual(image.title, "Forecast map — 2026-10-05 — Matin")
        self.assertEqual(image.collection.name, "Forecast maps")
        self.assertEqual((image.width, image.height), (40, 30))
        self.assertEqual(image.file_hash, hashlib.sha1(png("red")).hexdigest())
        self.assertEqual(promote(png("red"), DAY, "Matin"), image, "same map, same image")
        newer = promote(png("blue"), DAY, "Matin")  # a correction
        self.assertNotEqual(newer, image)
        with image.open_file() as f:
            self.assertEqual(f.read(), png("red"), "the image an issue froze is untouched")

    def test_options(self):
        body = self.client.get(self.url).json()
        self.assertEqual(body["periods"], [{"time": "06:00", "label": "Journalière"},
                                           {"time": "12:00", "label": "12:00"}],
                         "every hour of forecastmanager")
        self.assertEqual([c["label"] for c in body["conditions"]], ["Rain", "Clear sky"])
        self.assertRegex(body["today"], r"^\d{4}-\d\d-\d\d$")

    def test_draws_through_the_api(self):
        rows = [ouaga(symbol="rain")]
        preview = self.post({"date": "2026-10-05", "label": "Matin", "rows": rows}).json()
        prefix = "data:image/png;base64,"
        self.assertTrue(preview["url"].startswith(prefix), "a template's preview: kept nowhere")
        self.assertEqual(get_image_model().objects.count(), 0)

        response = self.post({"date": "2026-10-05", "label": "Matin", "rows": rows, "promote": True})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["url"].startswith("/media/images/"), "a rendition of the library image")
        image = get_image_model().objects.get(pk=body["id"])
        self.assertEqual(image.file_hash,
                         hashlib.sha1(base64.b64decode(preview["url"][len(prefix):])).hexdigest(),
                         "the map the preview showed")

        for bad in ({"date": "tomorrow", "rows": []}, {"date": "2026-10-05"},
                    {"date": "2026-10-05", "rows": {}},
                    {"date": "2026-10-05", "rows": [], "preset": "../../secrets"}):
            self.assertEqual(self.post(bad).status_code, 400, bad)

    def test_without_boundaries(self):
        from adminboundarymanager.models import AdminBoundary

        AdminBoundary.objects.all().delete()
        response = self.post({"date": "2026-10-05", "label": "Matin", "rows": [ouaga()]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("boundary", response.json()["error"])

    def test_promoting_takes_the_right_to_add_images(self):
        from django.contrib.auth.models import Group, Permission

        editor = get_user_model().objects.create_user("editor", "e@example.com", "pw")
        editors = Group.objects.create(name="Forecasters")
        editors.permissions.add(Permission.objects.get(codename="access_admin"))
        editor.groups.add(editors)
        self.client.force_login(editor)
        body = {"date": "2026-10-05", "label": "Matin", "rows": [ouaga()]}
        self.assertEqual(self.post(body).status_code, 200, "a preview adds nothing")
        self.assertEqual(self.post({**body, "promote": True}).status_code, 403)

    def test_image_picker_leaves_the_maps_to_a_search(self):
        self.post({"date": "2026-10-05", "label": "Matin", "rows": [ouaga()], "promote": True})
        get_image_model().objects.create(title="Logo", file=ImageFile(io.BytesIO(png("green")), name="logo.png"))
        images = reverse("bulletin_studio:images")
        self.assertEqual([i["title"] for i in self.client.get(images).json()], ["Logo"])
        self.assertEqual([i["title"] for i in self.client.get(images, {"q": "forecast"}).json()],
                         ["Forecast map — 2026-10-05 — Matin"])

    def test_no_forecast_block_without_forecastmanager(self):
        app = reverse("bulletin_studio:app")
        self.assertContains(self.client.get(app), f'data-forecast-url="{self.url}"')
        installed = apps.is_installed
        with mock.patch.object(apps, "is_installed", lambda name: name != "forecastmanager" and installed(name)):
            self.assertNotContains(self.client.get(app), "data-forecast-url")
            self.assertEqual(self.client.get(self.url).status_code, 404)
