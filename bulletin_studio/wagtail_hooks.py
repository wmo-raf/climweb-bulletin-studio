import re
from importlib.metadata import PackageNotFoundError, version

from django.contrib import messages
from django.contrib.auth.models import Permission
from django.shortcuts import redirect
from django.urls import include, path, reverse
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.menu import MenuItem
from wagtail.models import Page

from . import urls as bulletin_studio_urls
from .models import BulletinPage


@hooks.register("register_admin_urls")
def register_bulletin_studio_urls():
    return [
        path("bulletin-studio/", include((bulletin_studio_urls, "bulletin_studio"))),
    ]


@hooks.register("register_permissions")
def register_studio_settings_permission():
    # Wagtail's group editor lists it: an administrator gives the studio's settings to
    # whom they choose. Its "Settings" section is not in Wagtail's menu, nor this model.
    return Permission.objects.filter(content_type__app_label="bulletin_studio",
                                     codename="change_studiosettings")


PRE_RELEASES = {"a": "alpha", "b": "beta", "rc": "RC"}


def menu_label(release):
    """"Bulletin Studio (alpha 2)" while the package is a pre-release: whoever opens
    it knows it is not finished, and which one the site runs."""
    pre = re.search(r"(a|b|rc)(\d+)$", release or "")
    if not pre:
        return _("Bulletin Studio")
    # lazy: the menu is built once, then shown in each admin's language
    return format_lazy("{} ({} {})", _("Bulletin Studio"), PRE_RELEASES[pre[1]], pre[2])


def installed_release():
    try:
        return version("climweb-bulletin-studio")
    except PackageNotFoundError:
        return None


@hooks.register("register_admin_menu_item")
def register_bulletin_studio_menu_item():
    # Single entry -> the JS app, which does its own routing (dashboard, editor)
    # behind the hash. Nothing else to hang off the Wagtail menu.
    return MenuItem(menu_label(installed_release()), reverse("bulletin_studio:app"),
                    icon_name="doc-full", order=200)


UNRENDERED = _("This bulletin has not been composed yet: open it in Bulletin Studio to "
               "review and publish it.")
TEMPLATE = _("A template is not published: it is the starting point of its issues, "
             "which Bulletin Studio publishes.")


def _refused(page):
    """Why `page` may not go online, or None. A template, which would be listed among
    its product's items and lead to a 404 (`BulletinPage.serve`). An issue whose html
    the studio never rendered - one the server prepared: its public page would be blank.
    It goes online from the studio, which renders it."""
    if not (isinstance(page, Page) and issubclass(page.specific_class or Page, BulletinPage)):
        return None  # every page publication passes here: no query for the others
    page = page.specific
    if page.is_template:
        return TEMPLATE
    if not page.get_latest_revision_as_object().html.strip():
        return UNRENDERED
    return None


@hooks.register("before_publish_page")
def keep_unpublishable_bulletin_offline(request, page):
    if reason := _refused(page):
        messages.error(request, reason)
        return redirect("wagtailadmin_pages:edit", page.pk)


@hooks.register("before_bulk_action")
def keep_unpublishable_bulletins_offline(request, action_type, objects, action_class_instance):
    if action_type == "publish" and (reason := next(filter(None, map(_refused, objects)), None)):
        messages.error(request, reason)
        return redirect(getattr(action_class_instance, "next_url", None) or "wagtailadmin_explore_root")
