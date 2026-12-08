"""A new issue of a template, made on the server: by "New bulletin" in the studio, and
by the draft task (`create_drafts`, every quarter of an hour).

The issue is a draft covering one period of the template's cadence (`periods`): its
`date` and `valid_until` are that period's, its title names it, its `doc` is the
template's with the forecast frozen from the period's first day, and its `html` is
empty: only the studio renders html, and it does when someone publishes (the publish
guard in `wagtail_hooks` keeps an unrendered issue offline). So the only parts of the
document Python knows are the forecast (`doc.forecast`, and the forecast map and city
forecast blocks reading it), and how columns nest blocks - nothing about layout.
"""
import copy
import logging
from datetime import datetime, timedelta

from django.apps import apps
from django.conf import settings
from django.utils import timezone, translation
from django.utils.formats import date_format

from . import periods
from .models import BulletinPage

logger = logging.getLogger(__name__)


def walk(blocks):
    """Every block of a document, those inside columns included."""
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue
        yield block
        if block.get("type") == "columns":
            for column in block.get("columns") or []:
                yield from walk(column)


FORECAST_BLOCKS = ("forecast", "cities")
# what the blocks held of the forecast before it moved to `doc.forecast`
LEGACY_KEYS = {"forecast": ("period", "date", "version", "periodLabel"),
               "cities": ("period", "date", "periodLabel", "units", "rows", "version")}
# what an issue keeps of the forecast of a day: `cities.table`
DAY_KEYS = ("date", "period", "periodLabel", "units", "rows", "version")


def day_offset(block):
    try:
        return max(0, int(block.get("dayOffset") or 0))
    except (TypeError, ValueError):
        return 0


def signature(day, label):
    """What a map was drawn from: the office's forecast (its version), the name of the
    hour, the forecaster's corrections. The studio offers to redraw a map whose
    signature is no longer its forecast's - the same string in `forecast.ts`."""
    corrected = sorted(f"{row.get('slug')}={row.get('symbol') or ''}"
                       for row in day.get("rows") or [] if isinstance(row, dict) and row.get("office"))
    return f"{day.get('version')}|{label}|{','.join(corrected)}"


def freeze_forecast(doc, day, user=None):
    """Freeze into `doc` the forecast of the template's hour (`doc.forecast.period`) for
    each day its blocks show (`day + dayOffset`): `doc.forecast.days`, which the city
    forecast blocks lay out, and from which each forecast block's map is drawn and
    promoted into the library. A day with nothing published yet stays out: the studio
    fills it when the issue is opened, if it has come since."""
    blocks = [b for b in walk(doc.get("blocks")) if b.get("type") in FORECAST_BLOCKS]
    stored = doc.get("forecast") if isinstance(doc.get("forecast"), dict) else {}
    # a template made before the hour was the document's: its blocks' first
    period = stored.get("period") or next(
        (b["period"] for b in blocks if isinstance(b.get("period"), str)), None)
    label = stored.get("label") if isinstance(stored.get("label"), str) else ""
    for block in blocks:
        for key in LEGACY_KEYS[block["type"]]:
            block.pop(key, None)
        if block["type"] == "forecast":
            # whatever a template carries, an issue only shows the map of its own date
            block.update(src=None, imageId=None, drawn=None)
    if not blocks:
        return
    days = {}
    doc["forecast"] = {"period": period, "label": label, "days": days}
    if not apps.is_installed("forecastmanager"):
        return
    try:
        period_time = datetime.strptime(period, "%H:%M").time()
    except (TypeError, ValueError):  # no hour chosen yet
        return

    from .forecast import cities, library
    from .views import IMAGE_RENDITION

    for offset in sorted({day_offset(b) for b in blocks}):
        found = cities.table(day + timedelta(days=offset), period_time)
        if found:
            days[str(offset)] = {key: found[key] for key in DAY_KEYS}
    drawn = {}  # one map per day and preset, whatever the blocks showing it
    for block in blocks:
        found = days.get(str(day_offset(block)))
        preset = block.get("preset") or library.PRESETS[0]
        if block["type"] != "forecast" or not found or preset not in library.PRESETS:
            continue
        shown = label.strip() or found["periodLabel"]
        key = (found["date"], preset)
        if key not in drawn:
            target = datetime.strptime(found["date"], "%Y-%m-%d").date()
            try:
                drawn[key] = library.promote(library.draw(target, shown, found["rows"], preset),
                                             target, shown, user=user)
            except ValueError:  # no country boundary: the studio says so on opening
                logger.warning("Forecast map: could not draw the map of %s", found["date"], exc_info=True)
                drawn[key] = None
        image = drawn[key]
        if image:
            block.update(src=image.get_rendition(IMAGE_RENDITION).url, imageId=image.pk,
                         drawn=signature(found, shown))


def issue_title(title, cadence, start, end=None):
    """"Météo journalière — 5 octobre 2026", "Bulletin mensuel — octobre 2026",
    "Bulletin décadaire — 1 octobre 2026 – 10 octobre 2026": the period in the active
    language, the admin's (Wagtail activates it in the views, `create_drafts` the
    template author's). Django's own formats only, so no catalog of ours: a range
    repeats the month and year, as "1–10 octobre" would need rules for each language."""
    end = end or start
    if cadence == periods.MONTHLY:
        label = date_format(start, "YEAR_MONTH_FORMAT")
    elif end != start:
        label = f"{date_format(start, 'DATE_FORMAT')} – {date_format(end, 'DATE_FORMAT')}"
    else:
        label = date_format(start, "DATE_FORMAT")
    return f"{title} — {label}"


def create_issue(template, day=None, user=None, prepared=False):
    """The issue of `template` for the period containing `day` (today, for the site), as
    a draft under the same product page. `prepared`: by the draft task, which the studio
    tells the editors (`prepared_at`), rather than by someone's "New bulletin"."""
    # the settings from the row, which the draft task reads too; the document from the
    # latest revision, which the studio saves
    start, end = periods.period(
        template.cadence, day or timezone.localdate(timezone=timezone.get_default_timezone()))
    cadence, kind, template = template.cadence, template.kind, template.get_latest_revision_as_object()
    doc = copy.deepcopy(template.doc) if isinstance(template.doc, dict) else {}
    freeze_forecast(doc, start, user=user)

    parent = template.get_parent()
    # live=False must be set *before* add_child, or Wagtail publishes the page.
    issue = BulletinPage(doc=doc, html="", kind=kind, is_template=False, live=False, date=start,
                         valid_until=end if end != start else None, cadence=cadence,
                         source_template_id=template.pk,
                         prepared_at=timezone.now() if prepared else None)
    issue.apply_title(issue_title(template.title, cadence, start, end), parent=parent)
    parent.add_child(instance=issue)
    issue.save_revision(user=user)
    return issue


def author_language(template):
    """The admin language of whoever last saved the template: a draft the task prepares
    has no admin of its own to follow."""
    revision = template.latest_revision
    if revision is None or revision.user is None:
        return settings.LANGUAGE_CODE
    from wagtail.users.models import UserProfile

    return UserProfile.get_for_user(revision.user).get_preferred_language()


def create_drafts(now=None):
    """The issue of the current period of each template set to prepare one, once its time
    has come on the period's first day (site time). Once a period per template: not when
    an issue of it exists already (made by hand, say), nor again after its draft was
    deleted."""
    now = timezone.localtime(now, timezone.get_default_timezone())
    made = []
    for template in BulletinPage.objects.filter(is_template=True, draft_at__isnull=False):
        start = periods.due(template.cadence, template.draft_at, now.replace(tzinfo=None))
        if start is None or (template.last_draft and template.last_draft >= start):
            continue
        try:
            if not template.issues.filter(date=start).exists():
                with translation.override(author_language(template)):
                    made.append(create_issue(template, start, prepared=True))
        except Exception:  # the next run tries again; the other templates go on
            logger.exception("Draft: could not prepare the issue of %s of %r", start, template.title)
            continue
        BulletinPage.objects.filter(pk=template.pk).update(last_draft=start)
    if made:
        logger.info("Draft: %s", ", ".join(issue.title for issue in made))
    return made
