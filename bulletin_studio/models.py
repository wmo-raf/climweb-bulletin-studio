"""The bulletin as a ClimWeb product item.

A bulletin is a page under a `ProductPage`: `is_template=True` marks the starting
point an editor duplicates, the others are the issues, which ClimWeb's products
machinery lists and filters natively (year/month filters read `date`).

`doc` is the JS editor's own JSON, kept opaque - the block schema belongs to the
frontend. `html` is what that editor rendered from it, and the only thing the
public page serves, so there is no Python renderer to keep in sync with the JS.
"""
from django.db import models
from django.http import Http404
from django.utils.functional import cached_property
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from wagtail.admin.forms import WagtailAdminPageForm
from wagtail.contrib.settings.models import BaseGenericSetting
from wagtail.images import get_image_model_string

from climweb.pages.products.models import ProductItemPage

from . import periods
from .public import split_header, summary

# What the studio composes: a bulletin (a document, printed as a PDF) or a media flash
# (one square image for social networks, and its post text).
BULLETIN, FLASH = "bulletin", "flash"
KINDS = (BULLETIN, FLASH)


def unique_child_slug(parent, base, exclude_pk=None):
    """A slug unique among `parent`'s children - Wagtail enforces sibling unicity."""
    base = base or "bulletin"
    slug, n = base, 1
    siblings = parent.get_children()
    if exclude_pk:
        siblings = siblings.exclude(pk=exclude_pk)
    while siblings.filter(slug=slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


class BulletinPage(ProductItemPage):
    # The native ProductItemPage form reads `parent.product.product_item_types` to
    # rebuild the `products` StreamField, which we don't use - the plain page form
    # skips it. Editing happens in the JS studio anyway, not in the page editor.
    base_form_class = WagtailAdminPageForm
    template = "bulletin_studio/bulletin_page.html"
    parent_page_types = ["products.ProductPage"]
    subpage_types = []
    # Made in the studio only: "Add child page" would open the plain product item form
    # (title, dates, ClimWeb's `products` StreamField) and leave an empty bulletin.
    is_creatable = False

    doc = models.JSONField(default=dict, blank=True)
    html = models.TextField(blank=True, default="")
    is_template = models.BooleanField(default=False, verbose_name=_("Template"))
    # Set when the template is made, then fixed: its issues take it. Only the studio
    # tells a bulletin from a flash - their doc, their html and their page are alike.
    kind = models.CharField(max_length=10, default=BULLETIN, editable=False,
                            choices=[(k, k) for k in KINDS])
    # The template an issue was made from, so the draft task knows whether the period's
    # exists. Nothing else follows the link: editing a template changes no issue.
    source_template = models.ForeignKey(
        "self", null=True, blank=True, editable=False, on_delete=models.SET_NULL,
        related_name="issues")
    # A template only. The period each of its issues covers - a day, a dekad, a month
    # (`periods`): their `date`, `valid_until` and title follow it.
    cadence = models.CharField(max_length=10, default=periods.DAILY, editable=False,
                               choices=[(c, c) for c in periods.CADENCES])
    # On the first day of each period at this time (site time, a quarter of an hour), a
    # draft issue is prepared from it - see `issues.create_drafts`. None: never.
    draft_at = models.TimeField(null=True, blank=True, editable=False)
    # A template only. Its cover: the name of one of the drawings the studio keeps
    # (`covers.ts`), which the studio's home shows to start an issue from. Python never
    # reads it; empty, or a name the studio no longer knows, it picks one by kind and
    # cadence.
    cover = models.CharField(max_length=32, blank=True, default="", editable=False)
    # A template only, in place of its drawing: an image of the library, uploaded from the
    # studio or picked there. Deleted from the library, the template has its drawing back.
    cover_image = models.ForeignKey(get_image_model_string(), null=True, blank=True, editable=False,
                                    on_delete=models.SET_NULL, related_name="+")
    # The first day of the last period prepared: a draft deleted by hand stays deleted.
    last_draft = models.DateField(null=True, blank=True, editable=False)
    # An issue only: when the draft task prepared it, for the studio to tell the editors
    # what is waiting for them. None: made by hand.
    prepared_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = _("Bulletin")
        verbose_name_plural = _("Bulletins")

    @property
    def block_count(self):
        blocks = self.doc.get("blocks") if isinstance(self.doc, dict) else None
        return len(blocks) if isinstance(blocks, list) else 0

    def apply_title(self, title, parent=None):
        """The title comes from the editor. The slug follows it until the first
        publication, then freezes so public URLs stay stable."""
        self.title = title.strip() or str(_("Untitled bulletin"))
        if not self.live:
            parent = parent or self.get_parent()
            self.slug = unique_child_slug(parent, slugify(self.title), exclude_pk=self.pk)

    # ClimWeb's list of a product's items (its ProductPage) shows each with an image and
    # a line of text, both read from `products`, its StreamField, which a bulletin leaves
    # empty: without these it is listed with the placeholder and no text.
    @property
    def products_listing_image(self):
        # the image of a shared link, which the studio picks: a bulletin's first image or
        # forecast map, a flash's capture
        return self.search_image

    @cached_property
    def listing_summary(self):
        # also ClimWeb's og:description, when the page has no search description
        return summary(self.html)

    def get_context(self, request, *args, **kwargs):
        from .views import _letterhead, map_settings

        context = super().get_context(request, *args, **kwargs)
        # the share and PDF buttons go between the two
        context["header"], context["body"] = split_header(self.html)
        # printed above the bulletin, as the studio's PDF
        context["letterhead"] = _letterhead(request)
        # Maps hydrate client-side: the document carries the layer, the frozen date
        # and the legend, the site supplies the admin boundaries around them.
        context["has_map"] = "bs-map" in self.html
        if context["has_map"]:
            context["map"] = map_settings(request)
        return context

    def serve(self, request, *args, **kwargs):
        # A template is a starting point, not an issue: it has no public page even
        # if someone publishes it by hand from the Wagtail explorer.
        if self.is_template:
            raise Http404
        return super().serve(request, *args, **kwargs)


class StudioSettings(BaseGenericSetting):
    """The studio's settings, the same for every bulletin and flash of the site: what a
    block takes when it is added (the basemap), how a kind of block shows (the colours
    of the city forecasts). Edited in the studio's Settings section, not in Wagtail's
    Settings menu, and opaque like a bulletin's `doc`: the JS completes what it reads,
    so a setting added later needs no migration."""

    values = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = _("Bulletin Studio settings")
