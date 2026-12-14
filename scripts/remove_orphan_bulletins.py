"""Delete the Bulletin Studio pages of a ClimWeb site that no longer has the app.

ClimWeb 1.3.0 shipped without `bulletin_studio`. On a site upgraded from 1.2.3, its
bulletins (templates, issues, and the empty ones "Add child page" could make in
0.1.0a1) stay in the database with a content type that has no model any more. Then
Wagtail's explorer fails on their product page ("'NoneType' object has no attribute
'preview_modes'"), and they cannot be edited or deleted from the admin.

This script deletes those pages, with their product item rows, bulletin rows and
what points at them (revisions, search index entries, page views), and Wagtail logs
each deletion in its site history. Run it in ClimWeb's shell: it does not depend on
the package, which is not installed there. By default it is a dry run: it lists the
pages, rehearses the deletion in a transaction it rolls back, and changes nothing.

    # dry run
    docker compose exec -T climweb /climweb/web/src/climweb/manage.py shell \
        < remove_orphan_bulletins.py
    # delete, after a database backup
    docker compose exec -T -e APPLY=1 climweb /climweb/web/src/climweb/manage.py shell \
        < remove_orphan_bulletins.py

It keeps the `bulletin_studio_*` tables, their migration records and the content
type, so the app can be installed again later and carry on from its migrations. It
keeps the images the studio put in the library (forecast maps, flash captures).
On a site where `bulletin_studio` is installed, it does nothing: there the pages
are deleted from the studio or Wagtail's explorer.
"""
import logging
import os

from django.apps import apps
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import connection, transaction
from wagtail.models import Page
from wagtailcache.cache import clear_cache

APPLY = os.environ.get("APPLY") == "1"
TABLE = "bulletin_studio_bulletinpage"


class Rehearsal(Exception):
    """Raised to roll back the dry run's deletion."""


def bulletin_rows(ids):
    """{page id: (is_template, never opened, block count, html length)} from the
    app's own table. A page "Add child page" made has the default `doc`, `{}`: the
    studio writes its blocks as soon as it opens one."""
    if TABLE not in connection.introspection.table_names():
        return {}
    with connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT productitempage_ptr_id, is_template, doc = '{{}}'::jsonb,
                       CASE WHEN jsonb_typeof(doc->'blocks') = 'array'
                            THEN jsonb_array_length(doc->'blocks') ELSE 0 END,
                       length(html)
                FROM {TABLE} WHERE productitempage_ptr_id = ANY(%s)""",
            [ids],
        )
        return {row[0]: row[1:] for row in cursor.fetchall()}


def describe(page, row):
    parent = page.get_parent()
    if row is None:
        kind, content = "?", f"no row in {TABLE}"
    else:
        is_template, never_opened, blocks, html = row
        kind = "template" if is_template else "issue"
        if never_opened:
            content = "never opened in the studio (made by 'Add child page')"
        else:
            content = f"{blocks} blocks, html {html} chars"
    state = "live" if page.live else "draft"
    return f"  #{page.id} [{state}, {kind}] {page.title!r} under #{parent.id} {parent.title!r}: {content}"


def tied_to_model(ct):
    """Rows tied to a bulletin page by a generic foreign key on its exact content
    type: revisions, search index entries, ClimWeb's page views. Django's delete
    reaches them through the page's model, which is missing, so they would stay
    behind. Every page of that type is deleted, so every such row goes. The site
    history is no generic foreign key: kept, as Wagtail keeps a deleted page's."""
    for model in apps.get_models():
        for field in model._meta.private_fields:
            if isinstance(field, GenericForeignKey):
                rows = model._base_manager.filter(**{field.ct_field: ct})
                if rows.exists():
                    yield model, rows


def delete(ct, pages, ids):
    """Delete the pages and every row tied to them, then check the foreign keys
    now rather than at commit, so the dry run sees what the real run would."""
    with connection.cursor() as cursor:
        if TABLE in connection.introspection.table_names():
            # Unknown to Django now, so its delete would leave these rows behind,
            # pointing at product item rows that no longer exist.
            cursor.execute(f"DELETE FROM {TABLE} WHERE productitempage_ptr_id = ANY(%s)", [ids])
        for _model, rows in list(tied_to_model(ct)):
            rows.delete()
        for page in pages:
            page = Page.objects.filter(pk=page.pk).first()
            if page is None:  # already gone with an ancestor
                continue
            page.delete()  # Wagtail logs it in the site history
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def report_other_orphans(ct):
    """Pages of other content types whose model is missing too (another removed app,
    the earlier bulletin_studio_plugin...): they break the explorer the same way.
    Reported, not touched."""
    used = Page.objects.exclude(content_type=ct).values_list("content_type", flat=True).distinct()
    for other in ContentType.objects.filter(pk__in=used):
        if other.model_class() is None:
            count = Page.objects.filter(content_type=other).count()
            print(f"Note: {count} page(s) of {other.app_label}.{other.model}, whose model is "
                  "missing too, were not touched.")


def main():
    if apps.is_installed("bulletin_studio"):
        print("bulletin_studio is installed: its pages work. Delete them from the studio "
              "or Wagtail's explorer. Nothing done.")
        return

    ct = ContentType.objects.filter(app_label="bulletin_studio", model="bulletinpage").first()
    pages = list(Page.objects.filter(content_type=ct).order_by("path")) if ct else []
    if not pages:
        print("No Bulletin Studio page on this site. Nothing done.")
        report_other_orphans(ct)
        return

    ids = [page.pk for page in pages]
    rows = bulletin_rows(ids)
    print(f"{len(pages)} Bulletin Studio page(s), their model is missing:")
    for page in pages:
        print(describe(page, rows.get(page.pk)))
    tied = [f"{qs.count()} {model._meta.verbose_name_plural}" for model, qs in tied_to_model(ct)]
    if tied:
        print(f"Deleted with them: {', '.join(tied)}.")

    descendants = [
        child for page in pages for child in Page.objects.descendant_of(page).exclude(pk__in=ids)
    ]
    if descendants:
        print(f"{len(descendants)} other page(s) under them, deleted with them:")
        for page in descendants:
            print(f"  #{page.id} {page.title!r} ({page.content_type})")

    if not APPLY:
        # Wagtail logs "Page deleted" for each page, rolled back or not.
        logging.getLogger("wagtail").setLevel(logging.WARNING)
    try:
        with transaction.atomic():
            delete(ct, pages, ids)
            if not APPLY:
                raise Rehearsal
    except Rehearsal:
        print("\nDry run: the deletion was rehearsed and rolled back, nothing changed.")
        print("Back up the database, then run again with APPLY=1 to delete.")
    else:
        # After the commit, as ClimWeb's own after_delete_page hook does: the
        # product pages' public listings are cached for hours in production.
        clear_cache()
        cache.clear()
        left = Page.objects.filter(content_type=ct).count()
        print(f"\nDeleted {len(pages)} page(s), {left} left. Site cache cleared.")

    report_other_orphans(ct)


main()
