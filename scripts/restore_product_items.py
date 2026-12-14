"""Turn the "Bulletins" that ClimWeb's "Add child page" made back into product items.

With 0.1.0a1 (ClimWeb 1.2.3), "Add child page" under a product page offered
"Bulletin". Editors who picked it filled in an ordinary product item form: title,
dates, products. On ClimWeb 1.3.0, which shipped without the app, those pages have a
content type with no model: Wagtail's explorer fails on their product page and they
cannot be edited.

Their product item content is intact, so this script changes their type back to
`products.productitempage`, with everything that records it (revisions, history, page
views...), and deletes their empty bulletin row.

Their products also need their "Product type" set again. ClimWeb's product item form
builds that list by changing the field's definition for the whole server process, and
the Bulletin form reused it: it offered the item types of whichever product was edited
last, often another product's, or a free text field. A type that is not one of the
item's own product is shown under no tab: the public page shows the title only, and
the admin shows the field empty. The script maps each one onto a type of the item's own
product, by the same category and name, else the same name, else the product's only
type. It lists the ones it cannot map: pick them in the admin.

Pages made in the studio (their `doc` is not empty) are not product items: left alone,
see remove_orphan_bulletins.py. Pages already converted by hand can be added with
IDS=5970,5971: whatever still records their old type is moved, and their product
types are mapped the same way.

    # dry run: lists what it would do, rehearses it in a transaction it rolls back
    docker compose exec -T climweb /climweb/web/src/climweb/manage.py shell \
        < restore_product_items.py
    # for real, after a database backup
    docker compose exec -T -e APPLY=1 climweb /climweb/web/src/climweb/manage.py shell \
        < restore_product_items.py
"""
import json
import os

from django.apps import apps
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import connection, transaction
from django.urls import reverse
from wagtail.models import Page, PageLogEntry, ReferenceIndex, Revision, WorkflowState
from wagtail.search import index
from wagtailcache.cache import clear_cache

from climweb.base.models import ProductItemType
from climweb.pages.products.models import ProductItemPage

APPLY = os.environ.get("APPLY") == "1"
IDS = [int(i) for i in os.environ.get("IDS", "").replace(",", " ").split()]
TABLE = "bulletin_studio_bulletinpage"
# Generic rows rebuilt from the page rather than moved to its new type.
REBUILT = {"wagtailsearch.IndexEntry", "wagtailadmin.EditingSession"}


class Rehearsal(Exception):
    """Raised to roll back the dry run."""


def edited_in_studio(ids):
    """The pages whose bulletin row has a document: made in the studio."""
    if not ids or TABLE not in connection.introspection.table_names():
        return set()
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT productitempage_ptr_id FROM {TABLE} "
            "WHERE productitempage_ptr_id = ANY(%s) AND doc <> '{}'::jsonb",
            [ids],
        )
        return {row[0] for row in cursor.fetchall()}


def own_types(page):
    """The item types of the product of the page's product page."""
    product = getattr(page.get_parent().specific, "product", None)
    if product is None:
        return []
    return list(ProductItemType.objects.filter(category__product=product).select_related("category"))


def label(item_type):
    return f"'{item_type.category.name} - {item_type.name}'"


def resolve(stored, types):
    """(the item's own type `stored` stands for or None, how it was found)."""
    own = {str(t.pk): t for t in types}
    if str(stored) in own:
        return own[str(stored)], None
    picked = None
    if str(stored).strip().isdigit():
        picked = ProductItemType.objects.filter(pk=int(stored)).select_related("category__product").first()
    if picked:
        found = f"type #{picked.pk} {label(picked)} of product '{picked.category.product.name}'"
        same = [t for t in types if (t.category.name.casefold(), t.name.casefold())
                == (picked.category.name.casefold(), picked.name.casefold())]
        same = same or [t for t in types if t.name.casefold() == picked.name.casefold()]
    else:
        text = str(stored or "").strip()
        found = f"text {text!r}"
        same = [t for t in types if text.casefold() in (t.name.casefold(), f"{t.category.name} - {t.name}".casefold())]
    if len(same) == 1:
        return same[0], f"{found} -> {label(same[0])}, same name"
    if len(types) == 1:
        return types[0], f"{found} -> {label(types[0])}, the product's only type"
    return None, found


def remap(products, types, notes):
    """Set each block's product type to one of `types`, in place. Returns the
    number of blocks left unresolved; `notes` gets what was done."""
    unresolved = 0
    for block in products or []:
        value = block.get("value") if isinstance(block, dict) else None
        if not isinstance(value, dict) or "product_type" not in value:
            continue
        item_type, how = resolve(value["product_type"], types)
        if item_type is None:
            unresolved += 1
            notes.append(f"NOT MAPPED: {how}")
        elif how:
            value["product_type"] = str(item_type.pk)
            notes.append(how)
    return unresolved


def loads(value):
    return json.loads(value) if isinstance(value, str) else value


def fix_products(page, types, notes):
    """Map the product types of the live row and of every revision."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT products FROM products_productitempage WHERE page_ptr_id = %s", [page.pk])
        products = loads(cursor.fetchone()[0])
        unresolved = remap(products, types, notes)
        cursor.execute(
            "UPDATE products_productitempage SET products = %s::jsonb WHERE page_ptr_id = %s",
            [json.dumps(products), page.pk],
        )
    page_ct = ContentType.objects.get_for_model(Page)
    for revision in Revision.objects.filter(base_content_type=page_ct, object_id=str(page.pk)):
        content = revision.content
        if "products" not in content:
            continue
        stored = content["products"]
        products = loads(stored)
        remap(products, types, [])  # same blocks as the live row, mostly: noted once
        content["products"] = json.dumps(products) if isinstance(stored, str) else products
        Revision.objects.filter(pk=revision.pk).update(content=content)
    return unresolved


def convert(page, bulletin_ct, item_ct):
    """Give the page the product item type, and everything that records it."""
    pid = page.pk
    Page.objects.filter(pk=pid).update(content_type=item_ct)
    for model in apps.get_models():
        for field in model._meta.private_fields:
            if isinstance(field, GenericForeignKey):
                rows = model._base_manager.filter(**{field.ct_field: bulletin_ct, field.fk_field: pid})
                if model._meta.label in REBUILT:
                    rows.delete()
                else:
                    rows.update(**{field.ct_field: item_ct})
    for revision in Revision.objects.filter(content_type=item_ct, object_id=str(pid)):
        revision.content["content_type"] = item_ct.pk
        Revision.objects.filter(pk=revision.pk).update(content=revision.content)
    WorkflowState.objects.filter(content_type=bulletin_ct, object_id=str(pid)).update(content_type=item_ct)
    PageLogEntry.objects.filter(content_type=bulletin_ct, page_id=pid).update(content_type=item_ct)
    ReferenceIndex.objects.filter(content_type=bulletin_ct, object_id=str(pid)).update(content_type=item_ct)
    if TABLE in connection.introspection.table_names():
        with connection.cursor() as cursor:
            # Unknown to Django: left there, it would block deleting the page later.
            cursor.execute(f"DELETE FROM {TABLE} WHERE productitempage_ptr_id = %s", [pid])


def run(to_convert, to_fix, bulletin_ct, item_ct):
    """Convert and map everything; returns [(page, unresolved blocks)]."""
    report = []
    for page in to_convert + to_fix:
        notes = []
        # also on a page converted by hand: whatever it left behind is still to move
        convert(page, bulletin_ct, item_ct)
        unresolved = fix_products(page, own_types(page), notes)
        state = "live" if page.live else "draft"
        done = "converted" if page in to_convert else "already a product item"
        print(f"  #{page.pk} [{state}] {page.title!r} under {page.get_parent().title!r}: {done}")
        for note in notes:
            print(f"      {note}")
        report.append((page, unresolved))
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    return report


def main():
    bulletin_ct = ContentType.objects.filter(app_label="bulletin_studio", model="bulletinpage").first()
    item_ct = ContentType.objects.get_for_model(ProductItemPage)
    orphans = list(Page.objects.filter(content_type=bulletin_ct).order_by("path")) if bulletin_ct else []
    studio = edited_in_studio([page.pk for page in orphans])
    to_convert = [page for page in orphans if page.pk not in studio]
    to_fix = list(Page.objects.filter(pk__in=IDS, content_type=item_ct).exclude(pk__in=[p.pk for p in orphans]))
    for missing in sorted(set(IDS) - {page.pk for page in to_fix + orphans}):
        print(f"IDS: #{missing} is no product item page, skipped.")
    if not to_convert and not to_fix:
        print("No page made by 'Add child page' as a Bulletin. Nothing done.")
        return

    print(f"{len(to_convert)} page(s) to convert into product items, {len(to_fix)} already one (IDS):")
    try:
        with transaction.atomic():
            report = run(to_convert, to_fix, bulletin_ct, item_ct)
            if not APPLY:
                raise Rehearsal
    except Rehearsal:
        print("\nDry run: rehearsed and rolled back, nothing changed.")
        print("Back up the database, then run again with APPLY=1.")
    else:
        for page in to_convert + to_fix:
            index.insert_or_update_object(ProductItemPage.objects.get(pk=page.pk))
        # As ClimWeb's after_edit_page hook does: public pages are cached for hours.
        clear_cache()
        cache.clear()
        print(f"\nDone: {len(to_convert)} converted, {len(to_fix)} already a product item. Site cache cleared.")

    left = [(page, n) for page, n in report if n]
    if left:
        print(f"\n{len(left)} page(s) with a product type to pick by hand in the admin, then publish:")
        for page, n in left:
            print(f"  #{page.pk} {page.title!r}: {n} block(s), {reverse('wagtailadmin_pages:edit', args=[page.pk])}")
    if studio:
        print(f"\n{len(studio)} page(s) made in the studio left alone (see remove_orphan_bulletins.py).")


main()
