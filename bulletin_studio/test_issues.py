"""An issue made on the server from a template: a draft of one period of the
template's cadence, its forecast maps frozen, kept offline until the studio has
rendered it."""
import io
import json
import tempfile
from datetime import date, datetime, time
from types import SimpleNamespace
from unittest import mock, skipUnless

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from PIL import Image as PILImage
from wagtail import hooks
from wagtail.images import get_image_model
from wagtail.models import Page, Revision
from wagtail.users.models import UserProfile

from climweb.base.models.snippets import Product, ServiceCategory
from climweb.pages.products.models import ProductIndexPage, ProductItemPage, ProductPage
from climweb.pages.services.models import ServiceIndexPage, ServicePage

from .issues import create_drafts, issue_title
from .models import BulletinPage
from .tests import PNG
from .wagtail_hooks import TEMPLATE

DAY = date(2026, 10, 5)


class IssueTestCase(TestCase):
    blocks = []
    forecast = None

    def setUp(self):
        # Straight under the root: ClimWeb main cannot create a HomePage in a test
        # database (CLAUDE.md), and the studio does not need one.
        index = ProductIndexPage(title="Products", slug="products-issues")
        Page.objects.get(depth=1).add_child(instance=index)
        product = ProductPage(
            title="Daily", slug="daily", service=ServiceCategory.objects.create(name="Bulletins", icon=""),
            product=Product.objects.create(name="Daily"),
            introduction_title="Daily", introduction_text="<p>Daily</p>")
        index.add_child(instance=product)

        self.admin = get_user_model().objects.create_superuser("admin", "a@example.com", "pw")
        self.client.force_login(self.admin)
        self.template = self.post(reverse("bulletin_studio:bulletins"), {
            "title": "Daily weather", "html": "", "isTemplate": True,
            "doc": {"blocks": self.blocks, **({"forecast": self.forecast} if self.forecast else {})},
            "parent": product.pk}).json()

    def post(self, url, body):
        return self.client.post(url, json.dumps(body), content_type="application/json")

    def new_issue(self, body=None, template=None):
        return self.post(reverse("bulletin_studio:new_issue", args=[template or self.template["id"]]), body or {})


class IssueTests(IssueTestCase):
    blocks = [{"id": "d", "type": "date", "date": "2026-01-01", "issueDate": True, "align": "left"},
              {"id": "t", "type": "text", "preset": "text", "state": None}]

    def test_an_issue_is_a_dated_draft_of_the_template(self):
        response = self.new_issue({"date": "2026-10-05"})
        self.assertEqual(response.status_code, 201)
        issue = response.json()
        self.assertEqual((issue["isTemplate"], issue["live"], issue["date"], issue["validUntil"]),
                         (False, False, "2026-10-05", None))
        self.assertEqual(issue["title"], issue_title("Daily weather", "daily", DAY))
        self.assertEqual(issue["parent"], self.template["parent"])
        self.assertEqual(issue["doc"]["blocks"], self.blocks, "the date block shows the page's date itself")

        page = BulletinPage.objects.get(pk=issue["id"])
        self.assertEqual(page.source_template_id, self.template["id"])
        self.assertEqual(page.html, "", "only the studio renders html")
        self.assertTrue(page.slug.startswith("daily-weather-"), page.slug)

        today = self.new_issue().json()
        self.assertEqual(today["date"], timezone.localdate().isoformat())
        self.assertEqual(self.new_issue(template=issue["id"]).status_code, 404, "an issue is no template")
        self.assertEqual(self.new_issue({"date": "05/10/2026"}).status_code, 400)

    def test_title_in_the_admin_language(self):
        # an English site, an admin working in French (ClimWeb capitalises French months)
        profile = UserProfile.get_for_user(self.admin)
        profile.preferred_language = "fr"
        profile.save()
        with override_settings(LANGUAGE_CODE="en"):
            self.assertRegex(self.new_issue({"date": "2026-10-05"}).json()["title"],
                             r"^Daily weather — 5 [oO]ctobre 2026$")

    def test_the_issue_covers_a_period_of_the_cadence(self):
        template = BulletinPage.objects.get(pk=self.template["id"])
        for cadence, day, period, title in [
            ("dekadal", "2026-10-14", ("2026-10-11", "2026-10-20"), "Oct. 11, 2026 – Oct. 20, 2026"),
            ("dekadal", "2026-02-25", ("2026-02-21", "2026-02-28"), "Feb. 21, 2026 – Feb. 28, 2026"),
            ("monthly", "2026-10-14", ("2026-10-01", "2026-10-31"), "October 2026"),
        ]:
            BulletinPage.objects.filter(pk=template.pk).update(cadence=cadence)
            with override_settings(LANGUAGE_CODE="en"):
                issue = self.new_issue({"date": day}).json()
            self.assertEqual((issue["date"], issue["validUntil"]), period)
            self.assertEqual(issue["title"], f"Daily weather — {title}")

    def test_an_unrendered_issue_stays_offline(self):
        issue = self.new_issue({"date": "2026-10-05"}).json()
        publish = reverse("bulletin_studio:publish", args=[issue["id"]])
        self.assertEqual(self.client.post(publish).status_code, 400)

        request = RequestFactory().post("/")
        request.session = {}
        request._messages = FallbackStorage(request)
        page = Page.objects.get(pk=issue["id"])  # a plain Page, as the explorer lists them
        bulk = SimpleNamespace(next_url="/admin/pages/")
        [refused] = [r for fn in hooks.get_hooks("before_bulk_action")
                     if (r := fn(request, "publish", [page], bulk))]
        self.assertEqual(refused.url, "/admin/pages/")
        [refused] = [r for fn in hooks.get_hooks("before_publish_page") if (r := fn(request, page.specific))]
        self.assertEqual(refused.status_code, 302)

        # the studio renders it, then it can go online
        self.client.put(reverse("bulletin_studio:bulletin", args=[issue["id"]]), json.dumps({
            "title": issue["title"], "doc": issue["doc"], "html": "<p>Sunny</p>", "isTemplate": False,
        }), content_type="application/json")
        page = Page.objects.get(pk=issue["id"])
        self.assertFalse([r for fn in hooks.get_hooks("before_publish_page") if (r := fn(request, page.specific))])
        self.assertEqual(self.client.post(publish).status_code, 200)
        self.assertTrue(BulletinPage.objects.get(pk=issue["id"]).live)


class ListingTests(IssueTestCase):
    """A published issue is one of its product's items: ClimWeb's product page lists it
    among the others, with an image and a line of text as they have."""

    def admin_request(self):
        request = RequestFactory().post("/")
        request.session = {}
        request._messages = FallbackStorage(request)
        return request

    def test_listed_among_the_classic_items(self):
        image = get_image_model().objects.create(
            title="map", file=SimpleUploadedFile("map.png", PNG, content_type="image/png"))
        issue = self.new_issue({"date": "2026-10-05"}).json()
        self.client.put(reverse("bulletin_studio:bulletin", args=[issue["id"]]), json.dumps({
            "title": issue["title"], "doc": issue["doc"], "isTemplate": False, "shareImage": image.pk,
            "html": '<div class="bs-header"><h1>Daily</h1></div><p class="bs-p">Sunny all day</p>',
        }), content_type="application/json")
        product = ProductPage.objects.get(pk=self.template["parent"])
        classic = ProductItemPage(title="Seasonal outlook", date=date(2026, 10, 6), products=[])
        product.add_child(instance=classic)
        self.assertEqual(list(product.all_products), [classic.specific], "neither the template nor a draft")

        self.client.post(reverse("bulletin_studio:publish", args=[issue["id"]]))
        product = ProductPage.objects.get(pk=product.pk)  # all_products is cached
        self.assertEqual([p.pk for p in product.all_products], [classic.pk, issue["id"]], "newest first")
        item = product.all_products[1]
        self.assertEqual((item.products_listing_image, item.listing_summary), (image, "Sunny all day"))
        self.assertEqual(item.get_meta_description(), "Sunny all day", "a shared link's text too")

    def test_a_template_is_never_published(self):
        page = Page.objects.get(pk=self.template["id"])  # a plain Page, as the explorer lists them
        request = self.admin_request()
        [refused] = [r for fn in hooks.get_hooks("before_publish_page") if (r := fn(request, page.specific))]
        self.assertEqual(refused.status_code, 302)
        bulk = SimpleNamespace(next_url="/admin/pages/")
        [refused] = [r for fn in hooks.get_hooks("before_bulk_action")
                     if (r := fn(request, "publish", [page], bulk))]
        self.assertEqual(refused.url, "/admin/pages/")
        self.assertEqual([str(m) for m in request._messages], [str(TEMPLATE)] * 2)


class FlashTests(IssueTestCase):
    """A media flash is a bulletin of another kind: one square image and its post text,
    made from a template and published the same way."""

    def put(self, pk, **body):
        page = self.client.get(reverse("bulletin_studio:bulletin", args=[pk])).json()
        return self.client.put(reverse("bulletin_studio:bulletin", args=[pk]), json.dumps({
            "title": page["title"], "doc": page["doc"], "html": "<p>Rain</p>",
            "isTemplate": page["isTemplate"], **body}), content_type="application/json")

    def test_a_flash_template_makes_flashes(self):
        self.assertEqual(self.template["kind"], "bulletin", "a bulletin unless said otherwise")
        flash = self.post(reverse("bulletin_studio:bulletins"), {
            "title": "Heavy rain", "kind": "flash", "doc": {"blocks": []}, "html": "",
            "isTemplate": True, "parent": self.template["parent"]}).json()
        self.assertEqual(flash["kind"], "flash")
        issue = self.new_issue({"date": "2026-10-05"}, template=flash["id"]).json()
        self.assertEqual(issue["kind"], "flash")
        self.assertEqual(issue["title"], issue_title("Heavy rain", "daily", DAY))

        self.assertEqual(self.put(issue["id"], kind="bulletin").json()["kind"], "flash", "fixed once made")
        self.assertEqual(self.post(reverse("bulletin_studio:bulletins"), {
            "title": "x", "kind": "poster", "doc": {}, "html": "", "isTemplate": True,
            "parent": self.template["parent"]}).status_code, 400)

    def test_the_studio_picks_the_image_of_a_shared_link(self):
        first, second = (get_image_model().objects.create(
            title=name, file=SimpleUploadedFile(f"{name}.png", PNG, content_type="image/png"))
            for name in ("first", "second"))
        pk = self.new_issue({"date": "2026-10-05"}).json()["id"]

        self.assertEqual(self.put(pk, shareImage=first.pk).status_code, 200)
        self.client.post(reverse("bulletin_studio:publish", args=[pk]))
        # ClimWeb's og:image: the page's own search image before its product's
        self.assertEqual(BulletinPage.objects.get(pk=pk).get_meta_image(), first)

        # once online, a draft changes the preview of the link only when it is published
        self.put(pk, shareImage=second.pk)
        self.assertEqual(BulletinPage.objects.get(pk=pk).search_image, first)
        self.client.post(reverse("bulletin_studio:publish", args=[pk]))
        self.assertEqual(BulletinPage.objects.get(pk=pk).search_image, second)

        self.put(pk)  # absent: left as it is
        self.assertEqual(BulletinPage.objects.get(pk=pk).latest_revision.as_object().search_image, second)
        for wrong in (10 ** 6, True, "1"):
            self.assertEqual(self.put(pk, shareImage=wrong).status_code, 400, wrong)
        self.put(pk, shareImage=None)
        self.client.post(reverse("bulletin_studio:publish", args=[pk]))
        self.assertIsNone(BulletinPage.objects.get(pk=pk).search_image)


class DraftTests(IssueTestCase):
    def put(self, pk, **extra):
        page = self.client.get(reverse("bulletin_studio:bulletin", args=[pk])).json()
        return self.client.put(reverse("bulletin_studio:bulletin", args=[pk]), json.dumps({
            "title": page["title"], "doc": page["doc"], "html": "", "isTemplate": page["isTemplate"],
            **extra}), content_type="application/json")

    def test_a_template_sets_its_cadence_and_its_time_by_the_quarter_hour(self):
        pk = self.template["id"]
        self.assertEqual((self.template["cadence"], self.template["draftAt"]), ("daily", None))
        self.assertEqual(self.put(pk, draftAt="06:10").json()["draftAt"], "06:00")
        self.assertEqual(BulletinPage.objects.get(pk=pk).draft_at, time(6))
        self.assertEqual(self.put(pk, cadence="dekadal").json()["draftAt"], "06:00", "absent: unchanged")
        self.assertEqual(BulletinPage.objects.get(pk=pk).cadence, "dekadal")
        self.assertIsNone(self.put(pk, draftAt="").json()["draftAt"])
        self.assertEqual(self.put(pk, draftAt="25:00").status_code, 400)
        self.assertEqual(self.put(pk, cadence="weekly").status_code, 400)

        issue = self.new_issue().json()
        self.assertEqual(issue["cadence"], "dekadal", "the template's")
        self.assertEqual(self.put(issue["id"], draftAt="06:00", cadence="monthly").json()["cadence"], "dekadal",
                         "only templates have settings")

    def test_a_template_keeps_the_cover_the_studio_picks(self):
        pk = self.template["id"]
        self.assertEqual(self.template["cover"], "", "none yet: the studio picks one by kind and cadence")
        self.assertEqual(self.put(pk, cover="weekly").json()["cover"], "weekly")
        self.assertEqual(self.put(pk, cadence="dekadal").json()["cover"], "weekly", "absent: unchanged")
        listed = next(p for p in self.client.get(reverse("bulletin_studio:bulletins")).json() if p["id"] == pk)
        self.assertEqual(listed["cover"], "weekly", "the home reads it from the list")
        for wrong in ("Weekly", "a cover", "x" * 33, 3, None):
            self.assertEqual(self.put(pk, cover=wrong).status_code, 400, wrong)
        self.assertEqual(self.put(pk, cover="").json()["cover"], "", "back to the studio's choice")

        made = self.post(reverse("bulletin_studio:bulletins"), {
            "title": "Radar", "doc": {}, "html": "", "isTemplate": True, "kind": "flash", "cover": "radar",
            "parent": self.template["parent"]}).json()
        self.assertEqual(made["cover"], "radar", "a template made from a starter takes its cover")
        issue = self.new_issue(template=made["id"]).json()
        self.assertEqual(self.put(issue["id"], cover="rgb").json()["cover"], "", "only templates have a cover")

    def test_a_template_can_take_an_image_in_place_of_its_drawing(self):
        pk = self.template["id"]
        listed = lambda: {p["id"]: p for p in self.client.get(reverse("bulletin_studio:bulletins")).json()}  # noqa: E731
        self.assertIsNone(self.template["coverImage"])
        image = get_image_model().objects.create(
            title="Sahel", file=SimpleUploadedFile("sahel.png", PNG, content_type="image/png"))
        cover = self.put(pk, coverImage=image.pk, cover="weekly").json()
        self.assertEqual(cover["coverImage"]["id"], image.pk)
        self.assertRegex(cover["coverImage"]["url"], r"^/media/images/sahel[^/]*\.fill-224x296\.png$")
        self.assertEqual(cover["cover"], "weekly", "the drawing stays, for when the image goes")
        self.assertEqual(self.put(pk, cadence="dekadal").json()["coverImage"], cover["coverImage"], "absent: unchanged")
        self.assertEqual(listed()[pk]["coverImage"], cover["coverImage"], "the home reads it from the list")
        for wrong in (image.pk + 1000, "1", True, [image.pk]):
            self.assertEqual(self.put(pk, coverImage=wrong).status_code, 400, wrong)
        self.assertIsNone(self.put(pk, coverImage=None).json()["coverImage"], "back to the drawing")

        self.put(pk, coverImage=image.pk)
        issue = self.new_issue({"date": "2026-10-05"}).json()
        self.assertIsNone(issue["coverImage"], "issues do not copy it")
        self.assertIsNone(self.put(issue["id"], coverImage=image.pk).json()["coverImage"], "only templates have one")
        image.delete()
        self.assertIsNone(self.client.get(reverse("bulletin_studio:bulletin", args=[pk])).json()["coverImage"], "deleted from the library: the drawing is back")

    def test_one_draft_a_day_once_its_time_has_come(self):
        at = lambda d, h, m=0: timezone.make_aware(datetime(2026, 10, d, h, m))  # noqa: E731
        BulletinPage.objects.filter(pk=self.template["id"]).update(draft_at=time(6))

        self.assertEqual(create_drafts(at(5, 5, 59)), [])
        [draft] = create_drafts(at(5, 6))
        self.assertEqual((draft.date, draft.valid_until, draft.source_template_id, draft.live, draft.html),
                         (DAY, None, self.template["id"], False, ""))
        self.assertEqual(create_drafts(at(5, 6, 15)), [], "once a day")
        draft.delete()
        self.assertEqual(create_drafts(at(5, 6, 30)), [], "a draft deleted by hand stays deleted")

        [tomorrow] = create_drafts(at(6, 6))
        self.assertEqual(tomorrow.date, date(2026, 10, 6))

        # an issue of the day made by hand beforehand: no second one
        BulletinPage.objects.filter(pk=self.template["id"]).update(draft_at=time(7))
        self.new_issue({"date": "2026-10-07"})
        self.assertEqual(create_drafts(at(7, 7)), [])
        self.assertEqual(BulletinPage.objects.filter(source_template_id=self.template["id"]).count(), 2)

    def test_a_dekad_on_the_1st_the_11th_and_the_21st(self):
        at = lambda m, d, h: timezone.make_aware(datetime(2026, m, d, h))  # noqa: E731
        BulletinPage.objects.filter(pk=self.template["id"]).update(cadence="dekadal", draft_at=time(8))

        self.assertEqual(create_drafts(at(10, 11, 7)), [])
        [draft] = create_drafts(at(10, 11, 8))
        self.assertEqual((draft.date, draft.valid_until), (date(2026, 10, 11), date(2026, 10, 20)))
        self.assertEqual(create_drafts(at(10, 15, 8)), [], "once a dekad")
        # the worker was down on the 21st: the next morning still gets its dekad
        [late] = create_drafts(at(10, 22, 3))
        self.assertEqual((late.date, late.valid_until), (date(2026, 10, 21), date(2026, 10, 31)))
        self.assertEqual(create_drafts(at(11, 1, 7)), [])
        self.assertEqual(create_drafts(at(11, 1, 8))[0].date, date(2026, 11, 1))

    def test_a_draft_in_the_language_of_the_template_author(self):
        profile = UserProfile.get_for_user(self.admin)
        profile.preferred_language = "fr"
        profile.save()
        BulletinPage.objects.filter(pk=self.template["id"]).update(cadence="monthly", draft_at=time(8))
        with override_settings(LANGUAGE_CODE="en"):
            [draft] = create_drafts(timezone.make_aware(datetime(2026, 10, 1, 8)))
        self.assertRegex(draft.title, r"^Daily weather — [oO]ctobre 2026$")


def ms(dt):
    return int(dt.timestamp() * 1000)


class NavigationTests(IssueTestCase):
    """What the studio's navigation shows of each page: the template an issue was made
    from, a template's issues and its next draft, when an issue was prepared and when
    it was published."""

    def put(self, pk, **extra):
        page = self.client.get(reverse("bulletin_studio:bulletin", args=[pk])).json()
        return self.client.put(reverse("bulletin_studio:bulletin", args=[pk]), json.dumps({
            "title": page["title"], "doc": page["doc"], "html": "<p>Sunny</p>",
            "isTemplate": page["isTemplate"], **extra}), content_type="application/json")

    def read(self, pk):
        return self.client.get(reverse("bulletin_studio:bulletin", args=[pk])).json()

    def listed(self):
        return {p["id"]: p for p in self.client.get(reverse("bulletin_studio:bulletins")).json()}

    def one_off(self, **extra):
        return self.post(reverse("bulletin_studio:bulletins"), {
            "title": "Heat wave", "doc": {}, "html": "<p>Hot</p>", "isTemplate": False,
            "parent": self.template["parent"], **extra})

    def test_an_issue_names_its_template_and_a_template_counts_its_issues(self):
        pk = self.template["id"]
        self.assertEqual((self.template["template"], self.template["issueCount"]), (None, 0))
        issue = self.new_issue({"date": "2026-10-05"}).json()
        self.assertEqual(issue["template"], {"id": pk, "title": "Daily weather"})
        self.assertEqual(issue["issueCount"], 0, "only a template has issues")
        self.new_issue({"date": "2026-10-06"})
        one_off = self.one_off().json()
        self.assertEqual(one_off["template"], None, "made without template")

        self.assertEqual(self.read(pk)["issueCount"], 2)
        listed = self.listed()
        self.assertEqual(listed[pk]["issueCount"], 2)
        self.assertEqual(listed[issue["id"]]["template"], {"id": pk, "title": "Daily weather"})
        self.assertEqual(listed[one_off["id"]]["template"], None)

        # the template renamed: its issues say so, their own titles stay
        self.put(pk, title="Daily forecast")
        self.assertEqual(self.read(issue["id"])["template"]["title"], "Daily forecast")
        # deleted: its issues stay, without it
        self.client.delete(reverse("bulletin_studio:bulletin", args=[pk]))
        self.assertIsNone(self.read(issue["id"])["template"])
        self.assertIsNone(self.listed()[issue["id"]]["template"])

    def test_a_page_shows_the_image_of_its_product(self):
        # the product's introduction image, its thumbnail in ClimWeb's product menu
        pk = self.template["id"]
        self.assertIsNone(self.template["productImage"], "a product without image")
        image = get_image_model().objects.create(
            title="Rain", file=SimpleUploadedFile("rain.png", PNG, content_type="image/png"))
        ProductPage.objects.filter(pk=self.template["parent"]).update(introduction_image=image)
        thumb = self.read(pk)["productImage"]
        self.assertRegex(thumb, r"^/media/images/rain[^/]*\.fill-96x96\.png$")
        issue = self.new_issue({"date": "2026-10-05"}).json()
        self.assertEqual(self.listed()[pk]["productImage"], thumb)
        self.assertEqual(self.listed()[issue["id"]]["productImage"], thumb, "its issues share it")

    def test_a_header_can_lie_on_the_photo_of_its_service_or_product(self):
        # the banner of the service's page in ClimWeb's Services, then the product's
        # image: large ones only, offered when the editor opens the page
        pk = self.template["id"]
        self.assertEqual(self.read(pk)["backgrounds"], [], "neither has one")

        def photo(name, width):
            data = io.BytesIO()
            PILImage.new("RGB", (width, 40), "teal").save(data, "PNG")
            return get_image_model().objects.create(
                title=name, file=SimpleUploadedFile(f"{name}.png", data.getvalue(), content_type="image/png"))

        product = ProductPage.objects.filter(pk=self.template["parent"])
        product.update(introduction_image=photo("thumb", 600))
        self.assertEqual(self.read(pk)["backgrounds"], [], "too small to cross a header")

        field, sky = photo("field", 2000), photo("sky", 1300)
        product.update(introduction_image=field)
        index = ServiceIndexPage(title="Services", slug="services")
        Page.objects.get(depth=1).add_child(instance=index)
        index.add_child(instance=ServicePage(
            title="Bulletins", slug="bulletins", service=product.get().service, banner_title="Bulletins",
            banner_image=sky, introduction_title="Bulletins", introduction_text="<p>Bulletins</p>"))
        found = self.read(pk)["backgrounds"]
        self.assertEqual([(b["source"], b["name"], b["id"]) for b in found],
                         [("service", "Bulletins", sky.pk), ("product", "Daily", field.pk)])
        self.assertRegex(found[1]["src"], r"^/media/images/field[^/]*\.width-1600\.png$")
        self.assertNotIn("backgrounds", self.listed()[pk], "not in the list")

        # one photo for both: offered once
        ServicePage.objects.update(banner_image=field)
        self.assertEqual([b["source"] for b in self.read(pk)["backgrounds"]], ["service"])

    def test_a_page_names_the_sector_of_its_product(self):
        # the product's primary service, a "Service area" of ClimWeb's snippets
        pk = self.template["id"]
        issue = self.new_issue({"date": "2026-10-05"}).json()
        self.assertEqual(self.template["service"], {"name": "Bulletins", "icon": None, "order": None}, "no icon")
        service = ProductPage.objects.get(pk=self.template["parent"]).service
        for icon, shown in (("cog", "cog"), ("no-such-icon", None)):
            service.icon, service.order = icon, 2
            service.save()
            self.assertEqual(self.read(pk)["service"], {"name": "Bulletins", "icon": shown, "order": 2}, icon)
            self.assertEqual(self.listed()[issue["id"]]["service"]["icon"], shown, "its issues share it")

    def test_when_a_page_was_made(self):
        # Wagtail keeps no creation date: the page's first revision, which later saves
        # leave alone
        pk = self.template["id"]
        revisions = Revision.page_revisions.filter(object_id=str(pk))
        made = ms(revisions.get().created_at)
        self.assertEqual(self.template["createdAt"], made)
        self.put(pk, title="Daily forecast")
        self.assertEqual(revisions.count(), 2)
        self.assertEqual(self.read(pk)["createdAt"], made)
        self.assertEqual(self.listed()[pk]["createdAt"], made)
        issue = self.new_issue({"date": "2026-10-05"}).json()
        self.assertGreaterEqual(issue["createdAt"], made)
        self.assertEqual(self.listed()[issue["id"]]["createdAt"], issue["createdAt"])

    def test_when_an_issue_was_prepared_and_published(self):
        BulletinPage.objects.filter(pk=self.template["id"]).update(draft_at=time(6))
        [draft] = create_drafts(timezone.make_aware(datetime(2026, 10, 5, 6)))
        self.assertEqual(self.read(draft.pk)["preparedAt"], ms(draft.prepared_at))
        by_hand = self.new_issue({"date": "2026-10-06"}).json()
        self.assertIsNone(by_hand["preparedAt"], "made by hand")
        self.assertIsNone(self.one_off().json()["preparedAt"])

        self.assertIsNone(self.listed()[draft.pk]["publishedAt"])
        self.put(draft.pk)  # the studio renders it
        published = self.client.post(reverse("bulletin_studio:publish", args=[draft.pk])).json()
        page = BulletinPage.objects.get(pk=draft.pk)
        self.assertEqual(published["publishedAt"], ms(page.last_published_at))
        self.assertEqual(published["preparedAt"], ms(draft.prepared_at), "still prepared by the task")
        # a draft saved since: the read opens the revision, the dates are the page's
        self.put(draft.pk, title="Reworked")
        self.assertEqual(self.read(draft.pk)["publishedAt"], ms(page.last_published_at))
        self.assertEqual(self.listed()[draft.pk]["publishedAt"], ms(page.last_published_at))

    def test_the_next_draft_of_a_template(self):
        pk = self.template["id"]
        now = lambda m, d, h, mi=0: mock.patch(  # noqa: E731
            "bulletin_studio.views._site_now", return_value=datetime(2026, m, d, h, mi))
        self.assertIsNone(self.template["nextDraft"], "no time set: no draft")
        self.put(pk, draftAt="06:00")

        with now(10, 5, 5):
            self.assertEqual(self.read(pk)["nextDraft"],
                             {"at": "2026-10-05T06:00", "start": "2026-10-05", "end": "2026-10-05"})
        with now(10, 5, 7, 5):  # its time has passed, the worker is behind
            self.assertEqual(self.listed()[pk]["nextDraft"]["at"], "2026-10-05T07:15")
        create_drafts(timezone.make_aware(datetime(2026, 10, 5, 7, 5)))
        with now(10, 5, 7, 10):
            self.assertEqual(self.read(pk)["nextDraft"],
                             {"at": "2026-10-06T06:00", "start": "2026-10-06", "end": "2026-10-06"})
            # deleted by hand, it stays deleted: the task is done with the day
            BulletinPage.objects.get(source_template_id=pk).delete()
            self.assertEqual(self.read(pk)["nextDraft"]["start"], "2026-10-06", "the row's last draft")
            self.assertEqual(self.listed()[pk]["nextDraft"]["start"], "2026-10-06")

        # a dekad made by hand before its time counts
        self.put(pk, cadence="dekadal")
        with now(10, 11, 5):
            self.assertEqual(self.listed()[pk]["nextDraft"],
                             {"at": "2026-10-11T06:00", "start": "2026-10-11", "end": "2026-10-20"})
            issue = self.new_issue({"date": "2026-10-11"}).json()
            self.assertEqual(self.listed()[pk]["nextDraft"],
                             {"at": "2026-10-21T06:00", "start": "2026-10-21", "end": "2026-10-31"})
            self.assertIsNone(self.listed()[issue["id"]]["nextDraft"], "an issue prepares nothing")
            # and so does the next one, made ahead of time: the task will skip it too
            self.new_issue({"date": "2026-10-21"})
            self.assertEqual(self.read(pk)["nextDraft"]["start"], "2026-11-01")

    def test_the_list_queries_do_not_grow_with_the_bulletins(self):
        url = reverse("bulletin_studio:bulletins")

        def queries():
            self.client.get(url)  # the caches a publication clears, filled again
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.client.get(url).status_code, 200)
            return len(captured)

        cover = lambda name: get_image_model().objects.create(  # noqa: E731
            title=name, file=SimpleUploadedFile(f"{name}.png", PNG, content_type="image/png"))
        BulletinPage.objects.filter(pk=self.template["id"]).update(draft_at=time(6), cover_image=cover("one"))
        first = self.new_issue({"date": "2026-10-05"}).json()["id"]
        self.put(first)
        self.client.post(reverse("bulletin_studio:publish", args=[first]))
        few = queries()

        second = self.post(reverse("bulletin_studio:bulletins"), {
            "title": "Monthly", "doc": {}, "html": "", "isTemplate": True, "cadence": "monthly",
            "draftAt": "08:00", "parent": self.template["parent"], "coverImage": cover("two").pk}).json()["id"]
        for day in ("2026-10-06", "2026-10-07"):
            self.new_issue({"date": day})
        self.new_issue({"date": "2026-10-01"}, template=second)
        published = self.one_off().json()["id"]
        self.client.post(reverse("bulletin_studio:publish", args=[published]))
        self.one_off()
        self.assertEqual(BulletinPage.objects.count(), 8)
        self.assertEqual(queries(), few)


class OneOffTests(IssueTestCase):
    """A bulletin made without template: its date ("Effective from") is its own, where an
    issue's is the period its template's cadence sets."""

    def create(self, **extra):
        return self.post(reverse("bulletin_studio:bulletins"), {
            "title": "Heat wave", "doc": {}, "html": "<p>Hot</p>", "isTemplate": False,
            "parent": self.template["parent"], **extra})

    def put(self, pk, **extra):
        page = self.client.get(reverse("bulletin_studio:bulletin", args=[pk])).json()
        return self.client.put(reverse("bulletin_studio:bulletin", args=[pk]), json.dumps({
            "title": page["title"], "doc": page["doc"], "html": "<p>Hot</p>",
            "isTemplate": page["isTemplate"], **extra}), content_type="application/json")

    def test_a_date_of_its_own(self):
        made = self.create(date="2026-10-05")
        self.assertEqual(made.status_code, 201)
        bulletin = made.json()
        self.assertEqual((bulletin["date"], bulletin["validUntil"]), ("2026-10-05", None))
        self.assertEqual(self.create().json()["date"], timezone.localdate().isoformat(), "today by default")

        pk = bulletin["id"]
        self.assertEqual(self.put(pk, date="2026-10-07").json()["date"], "2026-10-07")
        self.assertEqual(BulletinPage.objects.get(pk=pk).date, date(2026, 10, 7))
        self.assertEqual(self.put(pk).json()["date"], "2026-10-07", "absent: unchanged")

        for wrong in ("07/10/2026", "2026-10-32", "", None, 20261007):
            response = self.put(pk, date=wrong)
            self.assertEqual(response.status_code, 400, wrong)
            self.assertIn("date must be YYYY-MM-DD", response.json()["error"])
            self.assertEqual(self.create(date=wrong).status_code, 400, wrong)
        self.assertEqual(BulletinPage.objects.get(pk=pk).date, date(2026, 10, 7))

    def test_online_the_date_waits_for_the_publication(self):
        pk = self.create(date="2026-10-05").json()["id"]
        self.client.post(reverse("bulletin_studio:publish", args=[pk]))
        self.assertEqual(self.put(pk, date="2026-10-07").json()["date"], "2026-10-07")
        page = BulletinPage.objects.get(pk=pk)
        self.assertEqual(page.date, date(2026, 10, 5), "the public page keeps its date")
        self.assertEqual(page.latest_revision.as_object().date, date(2026, 10, 7))
        self.client.post(reverse("bulletin_studio:publish", args=[pk]))
        self.assertEqual(BulletinPage.objects.get(pk=pk).date, date(2026, 10, 7))

    def test_an_issue_and_a_template_keep_their_period(self):
        template = self.template["id"]
        BulletinPage.objects.filter(pk=template).update(cadence="dekadal")
        issue = self.new_issue({"date": "2026-10-14"}).json()["id"]
        for pk in (issue, template):
            response = self.put(pk, date="2026-10-15")
            self.assertEqual(response.status_code, 400)
            self.assertIn("cadence", response.json()["error"])
        self.assertEqual(BulletinPage.objects.get(pk=issue).date, date(2026, 10, 11))
        self.assertEqual(self.create(date="2026-10-15", isTemplate=True).status_code, 400)

        # its template deleted, an issue still covers its dekad
        self.client.delete(reverse("bulletin_studio:bulletin", args=[template]))
        self.assertEqual(self.put(issue, date="2026-10-15").status_code, 400)


@skipUnless(apps.is_installed("forecastmanager"), "forecastmanager is not installed")
class ForecastIssueTests(IssueTestCase):
    """The forecast of the template's hour, frozen once per day its blocks show, and
    each forecast map drawn from it."""
    forecast = {"period": "06:00", "label": "Matin", "days": {"0": "a template freezes nothing"}}

    def map(self, **recipe):
        return {"id": "f", "type": "forecast", "preset": "bulletin", "dayOffset": 0,
                "src": None, "imageId": None, "drawn": None, "alt": "", "caption": "", **recipe}

    def cities(self, **recipe):
        return {"id": "g", "type": "cities", "dayOffset": 0, "cities": ["ouagadougou"], "columns": 2, **recipe}

    def setUp(self):
        from .forecast.test_cities import publish_city_forecasts
        from .forecast.test_library import add_country

        self.blocks = [
            {"id": "c", "type": "columns", "ratios": [1], "columns": [[self.map()]]},
            self.map(dayOffset=1),  # nothing published for the 6th yet
            self.map(preset="../../secrets"),
            self.map(src="/media/stale.png", imageId=99, drawn="old"),
            # as blocks held the forecast before the document did
            self.cities(period="06:00", rows=[{"slug": "ouagadougou"}], version="old"),
        ]
        publish_city_forecasts()
        add_country()
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        media_root = override_settings(MEDIA_ROOT=media.name)
        media_root.enable()
        self.addCleanup(media_root.disable)
        super().setUp()

    def save(self, doc):
        """The template's document as the studio saves it: an issue copies its latest revision."""
        url = reverse("bulletin_studio:bulletin", args=[self.template["id"]])
        response = self.client.put(url, json.dumps({"title": "Daily weather", "doc": doc, "html": "",
                                                    "isTemplate": True}), content_type="application/json")
        self.assertEqual(response.status_code, 200)

    def test_the_issue_freezes_the_forecast_of_its_date(self):
        from .forecast.cities import table
        from .issues import signature

        doc = self.new_issue({"date": "2026-10-05"}).json()["doc"]
        expected = table(DAY, time(6))
        self.assertEqual(doc["forecast"]["period"], "06:00")
        self.assertEqual(doc["forecast"]["label"], "Matin")
        self.assertEqual(list(doc["forecast"]["days"]), ["0"], "nothing published for the 6th")
        self.assertEqual(doc["forecast"]["days"]["0"], {key: expected[key] for key in (
            "date", "period", "periodLabel", "units", "rows", "version")}, "every city's row: the studio picks")

        blocks = doc["blocks"]
        in_column, next_day, bad_preset, stale, cities = blocks[0]["columns"][0][0], *blocks[1:]
        self.assertTrue(in_column["src"].startswith("/media/images/"), "a rendition of the library image")
        image = get_image_model().objects.get(pk=in_column["imageId"])
        self.assertEqual(image.title, "Forecast map — 2026-10-05 — Matin", "the template's name of the hour")
        self.assertEqual(in_column["drawn"], signature(doc["forecast"]["days"]["0"], "Matin"))
        self.assertEqual(in_column["drawn"], f"{expected['version']}|Matin|", "no correction yet")
        self.assertEqual((stale["src"], stale["imageId"]), (in_column["src"], in_column["imageId"]),
                         "never what the template carried; the same day, the same image")
        for empty in (next_day, bad_preset):
            self.assertEqual((empty["src"], empty["imageId"], empty["drawn"]), (None, None, None))
        self.assertEqual(cities, self.cities(), "the forecast is the document's now")

        template = BulletinPage.objects.get(pk=self.template["id"])
        self.assertEqual(template.doc["blocks"][3]["src"], "/media/stale.png", "the template is untouched")

    def test_the_nearest_hour_and_the_offices_name(self):
        self.save({"blocks": [self.map()], "forecast": {"period": "14:00", "label": ""}})
        doc = self.new_issue({"date": "2026-10-05"}).json()["doc"]
        self.assertEqual(doc["forecast"]["period"], "14:00", "the template's hour")
        self.assertEqual(doc["forecast"]["days"]["0"]["period"], "06:00", "the nearest published")
        image = get_image_model().objects.get(pk=doc["blocks"][0]["imageId"])
        self.assertEqual(image.title, "Forecast map — 2026-10-05 — Journalière")

    def test_a_template_made_before_the_document_had_an_hour(self):
        self.save({"blocks": [self.cities(period="06:00")]})
        doc = self.new_issue({"date": "2026-10-05"}).json()["doc"]
        self.assertEqual((doc["forecast"]["period"], doc["forecast"]["label"]), ("06:00", ""))
        self.assertIn("0", doc["forecast"]["days"])

    def test_no_hour_no_forecast(self):
        self.save({"blocks": [self.map()]})
        doc = self.new_issue({"date": "2026-10-05"}).json()["doc"]
        self.assertEqual(doc["forecast"], {"period": None, "label": "", "days": {}})
        self.assertIsNone(doc["blocks"][0]["src"])
