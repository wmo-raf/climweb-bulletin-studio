"""Admin page + JSON store for the Bulletin Studio JS app.

The JS app is the whole UI: `app()` renders the Wagtail admin shell with a mount
point, everything else is what its store needs (pick a product, list, read, save,
publish, delete). All views sit behind `require_admin_access` and keep Django's
CSRF check - the app sends `X-CSRFToken` from the mount point's data attribute.

Saving writes a Wagtail draft revision; publishing is an explicit action, so the
public page keeps serving the last published `html` while an issue is reworked.
"""
import json
import os
import re
from datetime import date, datetime, time
from functools import lru_cache

import nh3
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Min
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from PIL import Image as PILImage
from wagtail.admin.auth import require_admin_access
from wagtail.images import get_image_model
from wagtail.images.forms import get_image_form
from wagtail.models import Collection, Page, Revision
from wagtailcache.cache import clear_cache

from climweb.base.models import OrganisationSetting
from climweb.pages.products.models import ProductPage

from . import periods
from .forecast import MAPS_COLLECTION
from .models import BULLETIN, FLASH, KINDS, BulletinPage, StudioSettings

MAX_BODY = 5 * 1024 * 1024  # a bulletin is text + image references, not a payload dump
MAX_SETTINGS = 64 * 1024  # a few choices and colours
COVER = re.compile(r"[a-z0-9-]{0,32}")  # a template's cover, a name of the studio's
# Who may change the studio's settings, which every bulletin follows: superusers, and
# the groups an administrator gives it to (Wagtail's group editor lists it).
CHANGE_SETTINGS = "bulletin_studio.change_studiosettings"

# What goes into a bulletin, and what the picker shows. Renditions are files on
# disk, so the urls stay valid in the published html snapshot.
IMAGE_RENDITION = "width-1200"
IMAGE_THUMB = "fill-160x120"
IMAGE_PAGE = 24
# The image of each flash publication, as the studio captured it: the one its page
# shows and its link preview. Out of the picker, like the forecast maps.
FLASH_COLLECTION = "Media flashes"
# The organisation's logo and flag, at the head of the printed bulletin: some 15 mm
# high at most, so 240 px keeps them sharp on paper (renditions never upscale).
LETTERHEAD_RENDITION = "height-240"
# A product's image (its introduction image, the thumbnail ClimWeb's product menu shows),
# beside its templates in the studio, in a disc up to 48 px wide.
PRODUCT_RENDITION = "fill-96x96"
# A template's image in place of its drawing, on the studio's home: the drawings' page
# (112 x 148) at twice its definition.
COVER_RENDITION = "fill-224x296"
# The photos a bulletin's header can lie on: as wide as the editor's page at twice its
# definition, more than paper needs. A smaller original would show blurred across it.
BACKGROUND_RENDITION = "width-1600"
BACKGROUND_MIN_WIDTH = 1200

# Point this at a running `npm run dev` (e.g. http://localhost:5180) to serve the
# frontend from Vite with HMR instead of the bundle vendored under static/.
DEV_SERVER = os.environ.get("BULLETIN_STUDIO_DEV_SERVER", "").rstrip("/")

# The rendered html comes from the browser, so it is untrusted input even though
# only staff reach these views: sanitize on write, never on read. The editor emits
# `bs-*` classes and inline styles only - no script, no event handlers, ever.
ALLOWED_TAGS = {
    "div", "p", "span", "a", "br", "hr", "strong", "em", "u", "s",
    "h1", "h2", "h3", "h4", "ul", "ol", "li", "blockquote",
    "img", "figure", "figcaption", "table", "thead", "tbody", "tr", "th", "td",
}
# Maps are declarative placeholders the frontend hydrates: the html carries the
# layer, the frozen date and the framing as data-*, never a line of script.
ALLOWED_ATTR_PREFIXES = {"data-"}
ALLOWED_ATTRS = {
    "*": {"class", "style"},
    "a": {"href", "target"},  # nh3 sets rel="noopener noreferrer" itself
    "img": {"src", "alt", "width", "height"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
}


@require_admin_access
def app(request):
    return render(request, "bulletin_studio/app.html", {
        "dev_server": DEV_SERVER,
        # the site's: the drafts are prepared on it, whatever the admin user's own zone
        "time_zone": settings.TIME_ZONE,
        "letterhead": _letterhead(request),
        # read at startup, like the letterhead: a block added or rendered needs them at once
        "studio_settings": json.dumps(StudioSettings.load(request_or_site=request).values),
        "can_change_settings": request.user.has_perm(CHANGE_SETTINGS),
        # no forecastmanager, no forecast blocks: the app leaves them out of its palette
        **({"forecast_url": reverse("bulletin_studio:forecast"),
            "forecast_cities_url": reverse("bulletin_studio:forecast_cities")}
           if apps.is_installed("forecastmanager") else {}),
    })


def _letterhead(request):
    """The identity ClimWeb's navbar shows, from Settings > Organisation: logo, flag
    and the text beside them, and the office's accounts its footer lists. The studio
    prints the first above the bulletin, the accounts (with the site) at its end, but
    keeps them out of the document: the public page has the navbar and the footer
    already, and a change in the settings reaches every PDF printed after it."""
    try:
        organisation = OrganisationSetting.for_request(request)
    except Exception:  # no Site for this host: a plain PDF, but the studio opens
        return {}
    social = [
        {"name": account.value.get("name") or "", "url": account.value["full_url"],
         # an icon of the admin's sprite, as a service's
         "icon": account.value.get("icon") if _admin_icon_exists(account.value.get("icon")) else None}
        for account in organisation.social_media_accounts or [] if account.value.get("full_url")]
    return {
        "logo": _rendition_url(organisation.logo, LETTERHEAD_RENDITION),
        # a light one, for a dark ground: a flash may lay its identity over a map or a
        # satellite image. ClimWeb's footer logo (its footer is the site's primary
        # colour), else its CMS logo ("a white transparent logo preferably")
        "logo_light": _rendition_url(organisation.footer_logo or organisation.cms_logo,
                                     LETTERHEAD_RENDITION),
        "flag": _rendition_url(organisation.country_flag, LETTERHEAD_RENDITION),
        # the navbar's text beside the logo, else the organisation's name (ClimWeb
        # before 1.2.1 has no logo_append)
        "text": getattr(organisation, "logo_append", None) or organisation.name,
        "social": json.dumps(social) if social else "",
    }


@lru_cache(maxsize=None)
def _admin_icons():
    """The icons of the admin's sprite, which the studio draws a service's icon from
    (`#icon-<name>`): every icon registered with Wagtail, ClimWeb's humanitarian ones
    included. None if this Wagtail does not say."""
    try:
        from wagtail.admin.icons import get_icons  # the sprite's markup, built once too
    except ImportError:
        return None
    return frozenset(re.findall(r'id="icon-([^"]+)"', get_icons()))


def _admin_icon_exists(name):
    # a service's icon is a name typed or picked in the admin: one that matches no icon
    # of the sprite would draw nothing
    icons = _admin_icons()
    return bool(name) and (icons is None or name in icons)


def _rendition_url(image, spec):
    # a file gone from disk must not keep the studio from opening
    try:
        return image.get_rendition(spec).url if image else None
    except Exception:
        return None


def _ms(dt):
    return int(dt.timestamp() * 1000) if dt else None


def _day(value):
    """An issue's date: ProductItemPage.date, which defaults to `timezone.now` - a
    datetime on a page just created, a date once read back from the database."""
    if isinstance(value, datetime):  # stored in the site's zone, as Django does
        value = (timezone.localdate(value, timezone.get_default_timezone())
                 if timezone.is_aware(value) else value.date())
    return value.isoformat() if value else None


def _site_now():
    """The site's wall clock, naive: `draft_at` is set in it and the draft task reads it
    (`issues.create_drafts`), whatever the admin's own zone."""
    return timezone.localtime(timezone=timezone.get_default_timezone()).replace(tzinfo=None)


class _Related:
    """What `_meta` tells of pages beyond their own row - their product page, their
    template, a template's issues and its next draft - fetched for all of them at once.
    The studio lists every bulletin, an archive that grows by an issue a day per daily
    template: a query or two per page would grow with it. One page is a list of one."""

    def __init__(self, pages, parent=None):
        # a page's path is its parent's plus one step
        self.parents = {parent.path: parent} if parent else {}
        paths = {p.path[:-Page.steplen] for p in pages} - self.parents.keys()
        self.parents.update((p.path, p) for p in Page.objects.filter(path__in=paths))
        # What tells pages apart in the studio, where their kind alone did not: the sector
        # of their product (its primary service, a "Service area") and the product's
        # image. One query for all products, and one for the images' renditions.
        products = (ProductPage.objects.filter(pk__in=[p.pk for p in self.parents.values()])
                    .select_related("service", "introduction_image")
                    .prefetch_related("introduction_image__renditions"))
        self.product_images, self.services = {}, {}
        for product in products:
            self.product_images[product.pk] = _rendition_url(product.introduction_image, PRODUCT_RENDITION)
            self.services[product.pk] = {
                "name": product.service.name,
                "icon": product.service.icon if _admin_icon_exists(product.service.icon) else None,
                # the site's order of its services, its menus' (null: unset)
                "order": product.service.order}

        # An issue's template is in the list already when the list is the studio's: all of them.
        templates = [p for p in pages if p.is_template]
        self.titles = {p.pk: p.title for p in templates}
        others = {p.source_template_id for p in pages} - self.titles.keys() - {None}
        self.titles.update(Page.objects.filter(pk__in=others).values_list("pk", "title"))

        # Wagtail keeps no creation date: a page's first revision is when it was made (the
        # studio saves one as it makes a page, `issues.create_issue` too). One query for all.
        # `purge_revisions` would move it to the oldest revision kept; ClimWeb never runs it.
        self.created = {int(pk): created for pk, created in Revision.page_revisions
                        .filter(object_id__in=[str(p.pk) for p in pages]).order_by()
                        .values_list("object_id").annotate(Min("created_at"))}

        self.issue_counts = dict(
            BulletinPage.objects.filter(source_template__in=templates).order_by()
            .values_list("source_template").annotate(Count("pk"))) if templates else {}

        # The next draft of each template that prepares them, skipping the periods done as
        # `issues.create_drafts` decides it: prepared once already (a draft deleted by
        # hand stays deleted), or an issue of the period exists, made by hand or not -
        # the current period's, or one made ahead of time.
        now = _site_now()
        starts = {p.pk: periods.period(p.cadence, now.date())[0] for p in templates if p.draft_at}
        made = set(BulletinPage.objects
                   .filter(source_template__in=starts.keys(), date__gte=min(starts.values()))
                   .values_list("source_template", "date")) if starts else set()
        self.next_drafts = {}
        for template in templates:
            if template.pk not in starts:
                continue
            next_one = periods.next_draft(
                template.cadence, template.draft_at, now,
                lambda start, t=template: (t.pk, start) in made or bool(t.last_draft and start <= t.last_draft))
            if next_one:
                at, first, last = next_one
                self.next_drafts[template.pk] = {
                    "at": f"{at:%Y-%m-%dT%H:%M}", "start": first.isoformat(), "end": last.isoformat()}


def _meta(page, parent=None, request=None, related=None):
    """Dashboard listing shape - no doc, the list view never renders it. `related`: what
    the list fetched for all its pages; a single page fetches its own."""
    related = related or _Related([page], parent)
    parent = related.parents[page.path[:-Page.steplen]]
    template = page.source_template_id
    return {
        "id": page.pk,
        "title": page.title,
        "kind": page.kind,
        "isTemplate": page.is_template,
        # the period the issue covers: its forecast maps, "issue date" blocks and date
        # fields follow it. No `validUntil` for a single day.
        "date": _day(page.date),
        "validUntil": _day(page.valid_until),
        "cadence": page.cadence,
        "draftAt": f"{page.draft_at:%H:%M}" if page.draft_at else None,
        # A template's drawing on the studio's home; empty: the studio picks one
        "cover": page.cover,
        # and its image, in place of the drawing: null without one
        "coverImage": _cover_image(page),
        # A template's: when the task prepares its next issue (site time, as `draftAt`)
        # and the period it covers. Null: it prepares none.
        "nextDraft": related.next_drafts.get(page.pk),
        # The template an issue was made from. Null for a template, a bulletin made
        # without one, and an issue whose template was deleted.
        "template": ({"id": template, "title": related.titles[template]}
                     if template in related.titles else None),
        "issueCount": related.issue_counts.get(page.pk, 0),
        "parent": parent.pk,
        "parentTitle": parent.title,
        # null when the product has none
        "productImage": related.product_images.get(parent.pk),
        # the product's sector; its icon null when the admin has no icon of that name
        "service": related.services.get(parent.pk),
        "blockCount": page.block_count,
        "createdAt": _ms(related.created.get(page.pk) or page.first_published_at),
        "updatedAt": _ms(page.latest_revision_created_at or page.last_published_at),
        "publishedAt": _ms(page.last_published_at),
        # An issue the draft task prepared, waiting for someone; null if made by hand.
        "preparedAt": _ms(page.prepared_at),
        "live": page.live,
        "hasUnpublishedChanges": page.has_unpublished_changes,
        # the request caches the sites' root paths, which every page's url needs
        "url": page.get_url(request) if page.live and not page.is_template else None,
    }


def _cover_image(page):
    """A template's image in place of its drawing: its id, and a thumbnail the size of the
    drawings. Null without one, and when its file is gone: the drawing is back."""
    if not page.cover_image_id:
        return None
    url = _rendition_url(page.cover_image, COVER_RENDITION)
    return {"id": page.cover_image_id, "url": url} if url else None


def _full(page, parent=None, request=None):
    return {**_meta(page, parent, request), "doc": page.doc}


def _backgrounds(parent):
    """The photos a page's header can lie on, behind its colour: the banner of its
    service's page (ClimWeb's Services section), then its product's image - both shown
    full width on the site, large enough to cross a header. As renditions, like the
    images of a bulletin: their urls survive in the html of a published page."""
    from climweb.pages.services.models import ServicePage

    product = (ProductPage.objects.filter(pk=parent.pk)
               .select_related("service", "introduction_image").first())
    if not product:
        return []
    service_page = (ServicePage.objects.filter(service=product.service)
                    .select_related("banner_image").first())
    found = []
    for source, image, name in (
            ("service", service_page and service_page.banner_image, product.service.name),
            ("product", product.introduction_image, product.title)):
        if not image or image.width < BACKGROUND_MIN_WIDTH or any(f["id"] == image.pk for f in found):
            continue
        if src := _rendition_url(image, BACKGROUND_RENDITION):
            found.append({"source": source, "name": name, "id": image.pk, "src": src})
    return found


def _read_body(request):
    """Parse and validate an editor payload. Returns a dict or raises ValueError."""
    if len(request.body) > MAX_BODY:
        raise ValueError("payload too large")
    try:
        data = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("invalid JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")

    title = data.get("title", "")
    if not isinstance(title, str) or len(title) > 255:
        raise ValueError("title must be a string of at most 255 characters")

    doc = data.get("doc", {})
    if not isinstance(doc, dict):
        raise ValueError("doc must be an object")

    html = data.get("html", "")
    if not isinstance(html, str):
        raise ValueError("html must be a string")

    body = {}  # a template's settings; absent: left as they are
    if "cadence" in data:
        if data["cadence"] not in periods.CADENCES:
            raise ValueError(f"cadence must be one of {', '.join(periods.CADENCES)}")
        body["cadence"] = data["cadence"]
    if "draftAt" in data:
        draft_at = data["draftAt"]
        try:
            draft_at = time.fromisoformat(draft_at) if draft_at else None
        except (TypeError, ValueError) as exc:
            raise ValueError("draftAt must be HH:MM or empty") from exc
        # The drafts are prepared every quarter of an hour: a time in between would
        # wait for the next run, and one after 23:45 would never come.
        body["draft_at"] = draft_at and draft_at.replace(minute=draft_at.minute - draft_at.minute % 15,
                                                         second=0, microsecond=0)
    if "cover" in data:
        # the name of one of the studio's drawings, which only the studio knows
        if not isinstance(data["cover"], str) or not COVER.fullmatch(data["cover"]):
            raise ValueError("cover must be a name of at most 32 lowercase letters, digits and dashes")
        body["cover"] = data["cover"]
    if "coverImage" in data:
        image_id = data["coverImage"]
        if image_id is not None and not (
                type(image_id) is int and get_image_model().objects.filter(pk=image_id).exists()):
            raise ValueError("coverImage must be the id of an image of the library, or null")
        body["cover_image_id"] = image_id

    # ClimWeb's "Effective from", for a bulletin made without template (`_date_refused`).
    # Absent: unchanged.
    day = None
    if "date" in data:
        try:
            day = date.fromisoformat(data["date"])
        except (TypeError, ValueError) as exc:
            raise ValueError("date must be YYYY-MM-DD") from exc

    kind = data.get("kind", BULLETIN)  # read at creation only: then fixed
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")

    # The image a shared link shows (ClimWeb's `search_image`, its og:image): the
    # studio picks it - a bulletin's first image, a flash's capture. Absent: unchanged.
    share = {}
    if "shareImage" in data:
        image_id = data["shareImage"]
        if image_id is not None and not (
                type(image_id) is int and get_image_model().objects.filter(pk=image_id).exists()):
            raise ValueError("shareImage must be the id of an image of the library, or null")
        share["search_image_id"] = image_id

    return {
        "settings": body,
        "share": share,
        "title": title,
        "kind": kind,
        "date": day,
        "doc": doc,
        "html": nh3.clean(html, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS,
                          generic_attribute_prefixes=ALLOWED_ATTR_PREFIXES),
        "is_template": bool(data.get("isTemplate", False)),
        "parent": data.get("parent"),
    }


def _date_refused(page):
    """Why the studio may not set `page`'s date, or None. Only a bulletin made without
    template has a date of its own: an issue covers a period of its template's cadence,
    which sets its date, its end and its title, and a template has no period at all."""
    if page.is_template:
        return "a template has no date: each of its issues covers a period of its cadence"
    if page.source_template_id or page.valid_until:
        return "an issue's date is the period it covers, set by its template's cadence"
    return None


def map_settings(request):
    """Everything a map needs that is *not* part of the bulletin: where geomanager
    serves its layer catalogue, the admin boundary tiles, and the country bounds.

    Kept out of the document on purpose - these follow the site, not the issue.
    Same sources as climweb's own dashboard maps (dashboards.DashboardMap reads
    them the same way), so a bulletin map frames like the dashboards do."""
    from adminboundarymanager.models import AdminBoundarySettings

    # Root-relative urls throughout: the studio, the site and geomanager share an
    # origin, and absolute ones would depend on the Wagtail Site being configured
    # with the right host and port (it rarely is in dev).
    try:
        abm = AdminBoundarySettings.for_request(request)
        boundary_tiles_url = abm.boundary_tiles_url
        bounds = abm.combined_countries_bounds
    except Exception:
        boundary_tiles_url, bounds = None, None

    try:
        datasets_url = reverse("datasets-list")
    except NoReverseMatch:  # geomanager not installed
        datasets_url = None

    return {"datasetsUrl": datasets_url, "boundaryTilesUrl": boundary_tiles_url, "bounds": bounds}


def _layer_categories():
    """The catalogue's categories (Rainfall, Satellite…), which its datasets reference by
    id: the map picker filters on them, and a flash's "Satellite image" starter opens on
    the satellite one, recognised by its icon (the Data Helper's `satellite-dish`)."""
    from geomanager.models import Category

    return [
        {"id": c.pk, "title": c.title, "icon": c.icon or None}
        for c in Category.objects.filter(active=True, public=True).order_by("order", "pk")
    ]


def _clear_site_cache():
    """ClimWeb caches its public pages (wagtail-cache, hours in production) and
    clears them from Wagtail's `after_edit_page`/`after_delete_page` hooks, which
    only Wagtail's own page editor fires. The studio publishes and deletes outside
    it, so it clears the same caches itself: otherwise a republished issue keeps
    serving its old html, a deleted one stays online and the product listing
    misses new issues until the cache expires."""
    clear_cache()
    cache.clear()


@require_admin_access
@require_http_methods(["GET"])
def map_config(request):
    # the categories only here: the public page draws maps, it never picks a layer
    config = map_settings(request)
    config["categories"] = _layer_categories() if config["datasetsUrl"] else []
    return JsonResponse(config)


@require_admin_access
@require_http_methods(["GET", "PUT"])
def studio_settings(request):
    """The studio's settings (`StudioSettings`), stored as the JS sends them: an
    object, which the JS completes and checks itself when it reads it."""
    stored = StudioSettings.load(request_or_site=request)
    if request.method == "PUT":
        if not request.user.has_perm(CHANGE_SETTINGS):
            return JsonResponse({"error": "you may not change the studio's settings"}, status=403)
        if len(request.body) > MAX_SETTINGS:
            return JsonResponse({"error": "payload too large"}, status=400)
        try:
            values = json.loads(request.body or b"null")
        except (json.JSONDecodeError, UnicodeDecodeError):
            values = None
        if not isinstance(values, dict):
            return JsonResponse({"error": "expected a JSON object"}, status=400)
        stored.values = values
        stored.save()
    return JsonResponse(stored.values)


@require_admin_access
@require_http_methods(["GET"])
def product_pages(request):
    """The products a bulletin can live under - the editor picks one when it
    creates a template, and every issue made from that template inherits it."""
    return JsonResponse(
        [{"id": p.pk, "title": p.title} for p in ProductPage.objects.all()], safe=False)


@require_admin_access
@require_http_methods(["GET", "POST"])
def bulletins(request):
    if request.method == "POST":
        try:
            body = _read_body(request)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        try:
            parent = ProductPage.objects.get(pk=body["parent"])
        except (ProductPage.DoesNotExist, TypeError, ValueError):
            return JsonResponse({"error": "parent must be the id of a product page"}, status=400)

        # live=False must be set *before* add_child, or Wagtail publishes the page.
        page = BulletinPage(doc=body["doc"], html=body["html"], kind=body["kind"],
                            is_template=body["is_template"], live=False, **body["share"])
        if body["date"]:
            if refused := _date_refused(page):
                return JsonResponse({"error": refused}, status=400)
            page.date = body["date"]
        if page.is_template:
            for field, value in body["settings"].items():
                setattr(page, field, value)
        page.apply_title(body["title"], parent=parent)
        parent.add_child(instance=page)
        page.save_revision(user=request.user)
        return JsonResponse(_full(page, parent, request), status=201)

    # the templates' cover images and their renditions, in two queries for all
    pages = list(BulletinPage.objects.select_related("cover_image")
                 .prefetch_related("cover_image__renditions").order_by("-latest_revision_created_at"))
    related = _Related(pages)
    return JsonResponse([_meta(p, request=request, related=related) for p in pages], safe=False)


@require_admin_access
@require_http_methods(["GET", "PUT", "DELETE"])
def bulletin(request, pk):
    page = get_object_or_404(BulletinPage, pk=pk)

    if request.method == "DELETE":
        was_live = page.live
        page.delete()
        if was_live:
            _clear_site_cache()
        return HttpResponse(status=204)

    if request.method == "PUT":
        try:
            body = _read_body(request)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        if body["date"]:
            if refused := _date_refused(page):
                return JsonResponse({"error": refused}, status=400)
            page.date = body["date"]
        page.doc, page.html = body["doc"], body["html"]
        # in the revision like the html: the link preview changes when the page is published
        for field, value in body["share"].items():
            setattr(page, field, value)
        page.apply_title(body["title"])
        if page.is_template:
            for field, value in body["settings"].items():
                setattr(page, field, value)
        # A page that was never published has no public version to protect, so the
        # row follows the draft and the dashboard stays in sync. Once live, only
        # the revision moves until someone publishes. A template has no public
        # version at all, and the draft task reads its row - and the language of
        # whoever saved it last, for the issues' titles.
        if not page.live or page.is_template:
            page.save()
        page.save_revision(user=request.user)
        return JsonResponse(_full(page, request=request))

    # The editor opens the draft, not the published version. What is the page's rather
    # than a revision's comes from the row: when it was last published, and the last
    # period the draft task prepared (the task writes the row alone).
    latest = page.get_latest_revision_as_object()
    latest.last_published_at, latest.last_draft = page.last_published_at, page.last_draft
    parent = page.get_parent()
    # what the editor offers, on opening only: not with every save
    return JsonResponse({**_full(latest, parent, request), "backgrounds": _backgrounds(parent)})


@require_admin_access
@require_http_methods(["POST"])
def new_issue(request, pk):
    """A new issue of this template, made on the server: the one of the period that
    contains `{date}` (from the body, today by default), its forecast maps frozen, its
    title in the admin's language - see `issues`."""
    from .issues import create_issue

    template = get_object_or_404(BulletinPage, pk=pk, is_template=True)
    try:
        data = json.loads(request.body or b"{}")
        day = date.fromisoformat(data["date"]) if data.get("date") else None
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError, AttributeError):
        return JsonResponse({"error": "expected {date: YYYY-MM-DD} or nothing"}, status=400)
    issue = create_issue(template, day, user=request.user)
    return JsonResponse(_full(issue, request=request), status=201)


@require_admin_access
@require_http_methods(["POST"])
def publish(request, pk):
    page = get_object_or_404(BulletinPage, pk=pk)
    if page.is_template:
        raise Http404
    if not page.get_latest_revision_as_object().html.strip():
        # an issue the server prepared, never rendered by the studio: nothing to show
        return JsonResponse({"error": "nothing to publish: the bulletin has no content yet"},
                            status=400)
    (page.get_latest_revision() or page.save_revision()).publish()
    _clear_site_cache()
    page.refresh_from_db()
    return JsonResponse(_meta(page, request=request))


def _animated(image):
    """An animated GIF: an animated flash's capture, or one an author uploaded. Asked
    of Pillow itself: Willow's Pillow plugin answers no to every image."""
    if not image.file.name.lower().endswith(".gif"):
        return False
    with image.open_file() as f:
        return getattr(PILImage.open(f), "is_animated", False)


def _image(image):
    # An animated GIF is served as uploaded: without Wand (ClimWeb has none), Wagtail
    # renders it through Pillow, as a PNG of its first frame. The original file stays
    # on disk as long as the image, like a rendition.
    if _animated(image):
        url, width, height = image.file.url, image.width, image.height
    else:
        rendition = image.get_rendition(IMAGE_RENDITION)
        url, width, height = rendition.url, rendition.width, rendition.height
    return {
        "id": image.pk,
        "title": image.title,
        "url": url,
        "width": width,
        "height": height,
        "thumb": image.get_rendition(IMAGE_THUMB).url,
        "alt": image.description or "",
    }


def _collection(name):
    """A collection of the library, under the root, made on first use."""
    root = Collection.get_first_root_node()
    return root.get_children().filter(name=name).first() or root.add_child(name=name)


@require_admin_access
@require_http_methods(["GET", "POST"])
def images(request):
    """The bulletin's images are ClimWeb images: uploading here puts them in the
    site's own library, and the picker browses what is already there. A flash's
    capture (`purpose=flash`) goes to a collection of its own.

    Validation is Wagtail's own image form - it checks the real file format, not
    the extension, and enforces WAGTAILIMAGES_MAX_UPLOAD_SIZE."""
    Image = get_image_model()

    if request.method == "POST":
        if not request.user.has_perm("wagtailimages.add_image"):
            return JsonResponse({"error": "not allowed to add images"}, status=403)
        data = request.POST.copy()
        # made before the form, which counts the collections the user may add to
        target = (_collection(FLASH_COLLECTION) if data.get("purpose") == FLASH
                  else Collection.get_first_root_node())
        form = get_image_form(Image)(data, request.FILES, instance=Image(), user=request.user)
        # The form asks for a collection as soon as the user may add to more than one
        # (the forecast maps make a second): the studio has no such field.
        if "collection" in form.fields and not data.get("collection"):
            allowed = form.fields["collection"].queryset
            data["collection"] = (target if allowed.filter(pk=target.pk).exists() else allowed.first()).pk
        if not form.is_valid():
            first = next(iter(form.errors.values()))[0]
            return JsonResponse({"error": first}, status=400)
        image = form.save(commit=False)
        image.uploaded_by_user = request.user
        image.save()
        form.save_m2m()
        return JsonResponse(_image(image), status=201)

    q = request.GET.get("q", "").strip()
    qs = Image.objects.all()
    if q:
        qs = qs.filter(title__icontains=q)
    else:
        # The forecast maps promoted day after day, and the flashes' captures, would
        # push the site's own images off the list. A search still finds them.
        qs = qs.exclude(collection__name__in=[MAPS_COLLECTION, FLASH_COLLECTION])
    return JsonResponse([_image(i) for i in qs.order_by("-created_at")[:IMAGE_PAGE]], safe=False)


@require_admin_access
@require_http_methods(["GET", "POST"])
def forecast(request):
    """The forecast around the studio's blocks. GET: the site's day, forecastmanager's
    hours and conditions. POST draws the map of rows as the studio shows them,
    corrections included - {date, label, rows, preset?, promote?}: a template's
    preview comes back as a data url, an issue's map (`promote`) as a library image,
    which the block freezes. Only on a meteorological ClimWeb."""
    if not apps.is_installed("forecastmanager"):
        raise Http404
    from .forecast import library

    if request.method == "GET":
        return JsonResponse(library.options())

    try:
        data = json.loads(request.body or b"{}")
        day = date.fromisoformat(data["date"])
        label = str(data.get("label") or "")[:100]
        rows, preset, promote = data["rows"], data.get("preset", library.PRESETS[0]), bool(data.get("promote"))
    except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError, ValueError, AttributeError):
        return JsonResponse({"error": "expected {date: YYYY-MM-DD, label, rows: [...]}"}, status=400)
    if promote and not request.user.has_perm("wagtailimages.add_image"):
        return JsonResponse({"error": "not allowed to add images"}, status=403)
    try:
        png = library.draw(day, label, rows, preset)
    except ValueError as exc:  # rows not a list, unknown preset, no country boundary
        return JsonResponse({"error": str(exc)}, status=400)
    if not promote:
        return JsonResponse({"url": library.data_url(png)})
    return JsonResponse(_image(library.promote(png, day, label, user=request.user)))


@require_admin_access
@require_http_methods(["GET"])
def forecast_cities(request):
    """The city forecasts of one date at the published hour nearest to `period`: the
    rows an issue freezes (`table`, null while nothing is published that day), and
    every city, for the city forecast block's choice. Only on a meteorological ClimWeb."""
    if not apps.is_installed("forecastmanager"):
        raise Http404
    from .forecast import cities

    try:
        day = date.fromisoformat(request.GET["date"])
        period = time.fromisoformat(request.GET["period"])
    except (KeyError, ValueError):
        return JsonResponse({"error": "expected ?date=YYYY-MM-DD&period=HH:MM"}, status=400)
    return JsonResponse({"cities": cities.all_cities(), "table": cities.table(day, period)})
