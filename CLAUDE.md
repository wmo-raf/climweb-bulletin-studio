# CLAUDE.md

## Project Overview

`climweb-bulletin-studio` — a ClimWeb app, shipped as a pip package, that hosts the
Bulletin Studio JS editor inside the ClimWeb admin and publishes what it composes into
ClimWeb's Products section.

ClimWeb ships it like `climweb-dataset-helper`: pinned in `climweb/requirements/base.in`,
listed in ClimWeb's `INSTALLED_APPS`. Until that ClimWeb change is released, sites add it
through `CLIMWEB_ADDITIONAL_APPS`, and the two must never be combined: a duplicate app
label stops Django at startup. `climweb_dev` (ClimWeb main) already lists it, so this dev
stack no longer sets `CLIMWEB_ADDITIONAL_APPS`.

**It depends on ClimWeb** (`climweb.pages.products`), like geomanager does: there is no
bare-Wagtail mode, and no sandbox — development happens against the real ClimWeb image
(`docker-compose.dev.yml`).

Predecessors, both worth reading before changing anything here:
- `../bulletin-studio-plugin` — the ClimWeb *plugin* attempt (Django-rendered slot
  templates, locked structure, rule-based generation from geomanager, `docs/SPECIFICATION.md`).
  Superseded: the JS editor replaces the slot machinery, and geomanager's REST API replaces
  the Python data extraction. The spec still describes the intended product.
- `../bulletin-studio-js` — the frontend (Vue 3 + Lexical). Source of truth for the UI and
  for the layout; its `dist/` is vendored here by `sync-frontend.sh`.
- `../climweb` — the ClimWeb source, and where `climweb_dev:latest` is built from.

## Architecture

`BulletinPage(ProductItemPage)` under a `ProductPage`. `is_template=True` marks the
starting point an editor duplicates; issues are its siblings, published as real product
items. The template is a point of departure only: an issue records `source_template` (the
draft task needs to know whether the period's exists), but nothing propagates either way.

A template's `cadence` (daily, dekadal, monthly — `periods.py`, pure) sets the period each
issue covers: the one that begins, so the dekadal of the 11th is the outlook of the 11th to
the 20th. No "previous period" mode and no weekly cadence: not needed yet.

Issues are made on the server (`issues.create_issue`, behind "New bulletin" and the draft
task) for the period containing a day: the template's `doc` copied, its forecast frozen
from the period's first day (`doc.forecast.days`, one per `dayOffset` its blocks show) and
its forecast maps drawn from it, the page
`date` ("Effective from") and `valid_until` ("Effective until", None for a single day) set
to the period, `cadence` copied, and `html` left empty. The title is "{template} —
{period}" from Django's own date formats (a range repeats month and year: "1–10 octobre"
would need rules per language). Only the studio renders html; it does on every publish.
The forecast (`doc.forecast`, and the two blocks reading it) and how columns nest blocks
are the only parts of the document Python knows.

Dates follow the **admin's** language, not the site's: the title and the date written on
the forecast map in the views through
Wagtail's `require_admin_access` (the user's preferred language), in the draft task the
preferred language of whoever last saved the template (`author_language`, from the latest
revision's user — hence `save_revision(user=request.user)`). Both with ClimWeb's own
formats and catalog ("8 Décembre 2026", capital included); the map's in figures for a
right-to-left language (`snapshots.map_date`): cairosvg does no text shaping, and writes
Arabic backwards in separate letters — the template's name of the hour and the city names
alike, which nothing works around yet. The studio formats its own
dates in the admin's language too: the "issue date" blocks, and the inserted dates
(`{start}`, `{end}`, `{period}`, `{previous}`, `{published}`, `{number}` in the banner's
eyebrow, title, subtitle and badges, and in image captions), which the document keeps as
fields and the JS fills at display and render time — Python never reads them. `{previous}`
is the period before the issue's, of the same cadence: the past dekad an agrometeorological
bulletin reviews before its outlook. `{number}` is the period's rank in its year (dekad
1–36, month, day of year): the "No. 28" of a dekadal bulletin.

Starting points ("New template") live in the JS (`templates.ts`). The dekadal
agrometeorological one follows the review of 17 countries' bulletins ("10-day agromet
bulletin: country review and ClimWeb template", Oct 2026): page 1 is enough on its own
(key messages, a small rainfall map, the outlook in one line, three actions), then the
maps that support it (rainfall and its anomaly with a legend in words, season so far,
temperature, crop water and vegetation, outlook), advice as a table by region and sector,
three optional sections (crops and markets, hydrology, seasonal context) and sources,
station table and contacts. Its sentences are written, `[brackets]` marking what each
issue replaces (catalogue strings carry `**bold**` and `|`-separated table rows). Its
maps are image blocks whose captions give their period (`{previous}`, `{period}`),
observed or forecast, and the Data Helper catalogue product that fills them.

They are not geomanager map blocks yet. The map block draws the Data Helper's **WMS**
layers now (see Maps below), but an author picks the layer and its date by hand: binding a
template's map to a catalogue product needs the block keyed on `layerName` (the
catalogue's `product_code`, e.g. `layer_chirps-dekad_2.0_10d`; dataset UUIDs and localised
titles differ per site), with its time following the issue's period.

The drafts: a template's `draft_at` (set in the studio, site time, floored to the quarter
hour) makes the beat task `create_daily_drafts` (`bulletin-studio-daily-drafts`, every 15
minutes, registered on ClimWeb's app through `settings.CELERY_APP`; "daily" in both names
predates the other cadences and stays, beat's DatabaseScheduler keeps renamed rows) prepare
the issue of the current period once that time has passed on its first day — or later in
the period, if the worker was stuck, but never a period gone by. Once a period per
template: `last_draft` keeps a draft deleted by hand from coming back, and an issue of the
period made by hand counts. A human always publishes. An issue the task prepares carries
`prepared_at`: the studio's home lists those as notifications (the bell counts them) until
they are published. A template's `nextDraft` in the API says when the next one comes and
which period it covers (`periods.next_draft`, skipping every period whose issue exists or
was prepared — the same rule as the task).

Navigation (JS, `router.ts`): home, templates (a tree by service by default, or a list
sorted by creation, last change, name, type or service; view, filter and sort in the hash),
a template and its issues, bulletins (filters in the hash), the settings, the editor; "New publication" opens one dialog from anywhere — an
issue of a template for the current, next or another period, or a **one-off** bulletin or
flash without template, from a starting layout. A template's own "New issue" / "New flash"
(its row, its page, its editor) skips it and makes the current period's at once: the
dialog shows only when that issue exists already, or to say an error. A one-off is a non-template page with no
`source_template` and no `valid_until`: the only page whose `date` the studio may set
(`views._date_refused`), an issue's being its period's. An issue whose template was
deleted looks the same, and is listed "without template". The list endpoint feeds all of
it — `template`, `publishedAt`, `preparedAt`, `issueCount`, `nextDraft`, `createdAt` per
page, fetched in a constant number of queries (`views._Related`): the archive grows by an
issue a day per daily template. Wagtail keeps no creation date: `createdAt` is the page's
first revision (the studio and `create_issue` save one as they make it).

The home (`HomePage.vue`) follows the "Bulletin module: template thumbnails" mock-up (Dec
2026): the drafts waiting for review, then two cards. Bulletins: the figures, and the
**covers** of the templates, bulletins then flashes: a click on one makes its issue of the
current period (the path of "New issue"). Templates: what they are,
and their covers, which open them. Then what remains to publish and the latest
publications. A cover is a drawing of a page in miniature (`covers.ts`, `Cover.vue`), a
template's own setting like its cadence: picked in its editor's Settings tab
(`CoverSettings.vue`), stored as a name (`cover`, a column of `BulletinPage`, in the list
endpoint) that Python checks for shape only and never reads. A starter gives the template
it makes its own (the layouts the generic page); a template without one, or with a name the
JS no longer draws, takes its cadence's (a bulletin) or the photo (a flash). Or an image
of its own in place of the drawing, uploaded from that tab or picked in the library
(`ImageLibrary.vue`, the image block's picker too): `cover_image`, a foreign key to the
library's image (deleted there, the drawing is back), `coverImage` in the list endpoint
(its id and a `fill-224x296` rendition, the drawings' page at twice its definition; the
list prefetches them). The drawing stays chosen under it, and still says a flash's medium
on the home. Issues copy neither.

The studio's Settings section (`#/settings`, `SettingsPage.vue`) holds the site's own
settings, the same for every bulletin and flash (a flash's identity is its template's).
Two kinds: defaults, which a block takes when it is added (the basemap of maps and
animations; the main colour, a header's background in a bulletin's starting layouts and
in a header added; blocks already placed keep theirs), then a section per kind of block for how
it shows (the colours of the city forecasts' maximum and minimum temperatures), which
rendering follows. Those colours are written into the html (`--bs-tmax`/`--bs-tmin` on
`.bs-cities`, read by content.css), so a published page keeps those of its publication
until the next. `StudioSettings` stores them (a `BaseGenericSetting`, one per
installation, kept out of Wagtail's Settings menu) as an opaque JSON object, like `doc`:
`settings.ts` completes and checks what it reads (`settingsOf`: a retired basemap, a
colour that is not one, fall back on the default), so a setting added later needs no
migration. The studio reads them at startup (`data-settings`) and saves them through
`api/settings/`, edited on a copy that "Save" sends: they apply to everyone. Changing them
takes `change_studiosettings` — superusers, and the groups an administrator gives it to in
Wagtail's group editor (`register_permissions`); the others read them.

The main colour is picked as in the header, from swatches: the palette of the "Bulletin
Studio header colour palette proposal" (Dec 2026, from the survey of the 30 reachable
ClimWeb sites, `colors.PALETTE`) — thirteen colours in three families (blues, teals and
greens, warm and neutrals; each a dark one then a light one), no background, and a custom
one. Each comes with its text, as the proposal pairs them (`ink` and `sub` in the palette,
`colors.headerInk`): white and a pale of its hue on a dark one, a dark ink of its hue on a
light one, ocean blue on the page without background; the Seychelles blue keeps white, as
the proposal asked, at 2.4:1. The title, first line and badges take the one, the summary
the other. A colour outside the palette follows the rule: white and a pale of it on a dark
one, slate on a light one. The editor, the settings' swatches ("Aa") and preview, the
published html (inline `color` and `--bs-sub` on the header, marked `bs-header-ink`:
content.css keeps its old opacities for headers published before) and the PDF footer all
follow it, with a warning when the summary falls under 4.5:1 (`headerContrast`). Its
default is the old header green (`HEADER_BG`), not in the palette: a site that chose
nothing sees nothing change. A flash's header never takes "no background"
(`settings.headerBg`), and its starters keep their own dark colours. The header's own
swatches are the old ones still; the proposal's "Near-black text" switch and "site colour"
swatch are not done.

A template is recognised by its product's image (`productImage`): the product page's
`introduction_image`, the thumbnail ClimWeb's product menu shows, as a square rendition. The
studio puts it in the round tile in place of the icon of its kind (`KindTile`, templates
list and page); a product without image keeps the icon.

Left of that tile, on every row of the studio, the page's sector (`service`, `ServiceIcon`):
its product page's primary service, a "Service area" of ClimWeb's snippets
(`ServiceCategory`), more general than the product. Its icon is only a name, of an icon
registered with Wagtail (the OCHA humanitarian ones included: `agriculture`, `heavy-rain`,
`heatwave`…), which the JS draws from the admin's own sprite (`<use href="#icon-…">`), loaded
in every admin page already. A name matching no icon of the sprite (`views._admin_icons`)
comes as null, and the studio shows the sector's initial. The templates tree groups by
sector in the site's order of its services (`order`, its menus'), then by name.

A bulletin's header can lie on a photo, under its colour, which becomes a veil (thick on
the text's side, a mask on the colour, `content.css`): the banner of its service's page
(ClimWeb's Services section, `ServicePage.banner_image`; a `ServiceCategory` has no image)
or its product's image, both shown full width on the site. Only those 1200 px wide or
more, as a `width-1600` rendition: `backgrounds` in the page's GET only, the editor's on
opening, never in the list. The header stores the image's id and rendition url (`image`),
like an image block: the url survives in the published html, a photo deleted from the
library breaks it. Not in a flash, whose backdrop is a map or an image already.
Nor its "transparent" colour (`bg: 'transparent'`, `colors.TRANSPARENT`): a bulletin's
header without colour writes ocean blue on the page, white with a shadow on its photo,
with no veil; the PDF footer, which takes the header's colour, is then light grey.

The Python side is deliberately thin: a menu entry, one page model (and two settings),
one public template, ten JSON endpoints. Anything about blocks, layout or rendering belongs in the JS app:

- `doc` — the editor's JSON, stored opaquely (no Python mirror to keep in sync)
- `html` — what the editor rendered from it, and the **only** content the public page
  serves, at the width of ClimWeb's own pages: its `section .container` (75vw on a
  laptop, 90vw on a phone, as its product pages), whose margins are the document's
  (`--bs-pad: 0px` — a length, `calc()` adds it). The header that opens it spans the
  window like ClimWeb's banners, its text on the container's line; an image, map or
  forecast map alone on its line keeps the width the author saw in the studio (880 px,
  centred), not the container's (`bulletin_page.html`; content.css leaves the width to
  the host page). Right under that header, where a reader sees them without scrolling
  past the bulletin, ClimWeb's share buttons (`{% share_buttons %}`, as on its news;
  the networks are its `ONLINE_SHARE_CONFIG` setting, not the admin) and a PDF button;
  at the top when the html opens with something else (a flash). The server cuts the
  html there (`public.split_header`, the sanitizer's html being well formed), so no
  script moves anything once the page shows. The office's own accounts (Settings >
  Organisation) are in ClimWeb's footer, and at the end of the studio's PDF (below).

  The public PDF is the browser printing that page (`print()`, ClimWeb's "Download
  PDF" for its title): `@media print` in the template hides ClimWeb's chrome and the
  buttons, and lays the bulletin on A4 as the studio does — the letterhead above it,
  the header across the page, no paper margin (the main's padding, cloned on every
  page), maps, figures, tables and cities never cut, maps stretched to their frame (no
  redraw). Not the studio's footer band: putting it at the bottom of the last page
  takes `print.ts`'s measure, which the public page does not load.

The PDF is the browser printing the studio. Above the bulletin it prints the identity
ClimWeb's navbar shows, from Settings > Organisation (`views._letterhead`): logo,
`logo_append` text (else the organisation's name) and country flag. At the bottom of its
last page, a footer band in the colour of the bulletin's header (its text that of the
header's title): the organisation's name, and under "Contact" one below the other
the site (the admin's own host, as a flash's foot) and the office's accounts ClimWeb's
footer lists (`social_media_accounts`), each icon beside its address written out
(`links.shortUrl`, facebook.com/…): on paper an icon leads nowhere; in the PDF they are
links. The "PDF" preview shows both, the footer right after the last block. Never in
`doc` or `html`: the public page has the navbar and the footer already, and a change in
the settings reaches every PDF printed after it.

Printing cannot put an element at the bottom of the last page only (a fixed one repeats
on every page), so `print.ts` measures on `beforeprint` (the PDF button and Ctrl+P
both fire it): the print layout on screen (`html.bs-printing`), the bulletin poured into
columns one A4 page high, where Chrome breaks it as it breaks pages; the spacer before the
footer gets the room left on the last page less 6 mm (a zoom or another browser laying
out a line differently must not send the footer alone to a new page; a shadow carries the
band to the edge), or that plus the next page if the footer no longer fits — a page
holding the footer alone. Set, read and undone in one task, nothing shows and the maps
keep their size.

Page breaks get a 12 mm margin above and below (`--break-y`), but `@page` stays at 0 (any
paper margin lets Chrome print its own header and footer, URL and date, in it): it is
`.bs-page`'s padding, repeated on every page by `box-decoration-break: clone`. Its first
child climbs back into it on page 1 (the letterhead has its own), the footer's shadow
covers it on the last. The measure therefore sets the columns on `.bs-page`'s parent, so
the padding repeats in each column as on paper.

The maps: a WebGL canvas keeps the size of its last render, and a map's frame is not as
wide on screen as on paper (an empty band beside it, or the map cropped). The PDF button
(`store.exportPdf`) therefore puts the print layout on screen, waits for the maps to
redraw in it (`print.preparePrint`, 8 s at most, `map.ts` imported on demand: the entry
must never import the map chunk statically), prints, and restores (`finishPrint`, also on
`afterprint`). Ctrl+P cannot wait: the canvas is stretched to its frame (`object-fit:
cover`, no distortion). On paper, no zoom buttons; the attribution stays (the basemap's
licence).

Two things keep the measure true:
- every print rule is written `@variant print` (style.css), which emits it both under
  `@media print` and under `.bs-printing`; Tailwind's `print:` utilities too (the variant
  is redefined). A rule left in a bare `@media print` is invisible to the measure.
- transitions are off while measuring (`.bs-measuring`): the canvas has `transition-all`,
  and its padding would still read the screen value. Maps, forecast maps and cities are
  `break-inside: avoid` like images and tables: a map cut in two does not read, and the
  columns would carry it whole where printing slices it.

The one exception to "thin" is images: they go through `api/images/` into the Wagtail
library rather than living as dataURLs in `doc`, and come back as renditions
(`width-1200`). Renditions are files on disk, so their urls survive in the html snapshot —
but deleting an image from the library will break bulletins that reference it, and nothing
warns about it (the reference lives inside an opaque JSON field). Wagtail's image form
requires a collection as soon as the user may add to more than one (the forecast maps
make a second): `images` fills it in, the root by default.

The link preview (og:image, what WhatsApp or Facebook show under a shared link) is
ClimWeb's own `search_image` (`MetadataPageMixin`, on `ProductItemPage`), else the
product's image. The studio sets it on every save (`shareImage`, an image id, in the
revision like the html, so it changes when the page is published): a bulletin's first
image or forecast map in reading order, a flash's capture.

A published issue is one of its product's items: ClimWeb's product page lists its live
children (`BaseProductPage.all_products`, newest `date` first, year/month filters) and
the Services and Products sections lead only to that page, never to an item. Each item
shows an image and a line of text, read from ClimWeb's `products` StreamField, which a
bulletin leaves empty: `BulletinPage` gives `products_listing_image` (its `search_image`)
and `listing_summary` (`public.summary`: the first paragraphs and list items after the
header, else its subtitle, cut at 160 characters as ClimWeb cuts the others' — also its
og:description). A bulletin with maps only has no image: the product page's "Default
Listing Thumbnail", else ClimWeb's placeholder. A template never goes online
(`before_publish_page`, `before_bulk_action`): it would be listed, and lead to a 404.

Social media flashes (`kind = "flash"`, set when the template is made, copied to its
issues; "Social media flash", "Social media multimedia" in the UI, after the WMO review):
one square image for social networks and the text of its post — a bulletin of another
kind, made from a template and published the same way, so Python knows nothing more of
them than the field. The studio shows the document as a 540 px square (`FlashCanvas.vue`:
the organisation's logo and flag, small, at the top — its name only when there is no
logo, which carries it already — the site and the basemap's credit at the foot,
so an image forwarded from group to group says where it comes from) and captures that DOM
at 1080 px with modern-screenshot (`src/share.ts`) — no second layout engine. The first
filled map, forecast map or image is the backdrop: it takes the whole square under the
identity bar, which stays white (a logo does not read on every map), and the rest lies on
it — the foot on a transparent background (dark text, white halo: it reads on a light map
and on a dark satellite image), the blocks written before it at the top, those after it
at the bottom, on cards. No map legend and no text on the image: the banner (title and
date) is all it says, what happens and what to do are in the post, the image's caption
on WhatsApp — the flash palette has no text, date or button block (`Sidebar.vue`). A
table, yes: figures by place read better on the image than as lines of the post.
FlashCanvas finds the backdrop in the DOM
(`ui.backdropId`), not in the doc: a template's forecast map is only a preview its block
loads. Its settings (layer, date, image…) are teleported under the square, where they
hide nothing. Without a backdrop the blocks stack on white. On publish
the capture goes to the library (`purpose=flash` → collection "Media flashes", out of the
picker) and its html is that image plus the post text; the doc keeps `caption` and
`share` (`imageId`, `src`, `alt`) beside `blocks`. `caption` is WhatsApp markup
(`*bold*`, `_italic_`, `~strike~`, ```` ```code``` ````, a line per paragraph), what
gets copied and shared as is: the studio edits it formatted (`CaptionEditor.vue`,
Lexical, with WhatsApp's typing shortcuts), and `src/whatsapp.ts` reads, writes and
renders it for the public page (`span.bs-*`, the sanitizer has no `code` tag). Its emoji
picker is every Unicode emoji (emoji-picker-element, `src/emoji.ts`), searched in the
admin's language: the CLDR data of en, fr, es and pt is in the bundle (`assets/data-*.json`,
~450 KB each, one fetched on first opening, then kept in IndexedDB), never a CDN — a site
may be offline. Arabic has no data: its picker is translated, its search is English. The
favourites row starts on weather emoji. Sharing is the author's: the system
share sheet, copy the image (for WhatsApp Web), download, copy the text — no network
account is connected. A flash map's framing follows the author (no "Frame here"); the
capture hides the editing chrome and redraws the maps at their new size first (a resized
WebGL canvas is blank until then). The logo, name and flag are Settings > Organisation,
not the template.

What the template keeps is how they show (`doc.identity`, the Settings tab beside the
block palette, `FlashSettings.vue`; issues copy it with the doc): the logo or not, its
dark version (the site's `logo`) or its light one (`footer_logo`, ClimWeb's footer being
its primary colour, else `cms_logo`, "a white transparent logo preferably";
`data-letterhead-logo-light`), the flag or not, and where — on a bar above the image
(white, dark under a light logo) or laid over the image, which then fills the whole
square, the logo haloed against it. A document without settings shows them all, on a
white bar (`identity.ts`).

A flash's starters are one per medium (`templates.ts`): satellite image, satellite
animation, map, table, custom image, and the forecast map where forecastmanager is
installed. The satellite ones are a map or animation block marked `suggest: 'satellite'`:
its picker (`LayerPicker.vue`, shared by both blocks) opens on the catalogue's
satellite category (the Data Helper's EUMETSAT MSG/MTG imagery, all WMS), recognised by
its icon `satellite-dish`, else its name — category ids differ per site. `api/map-config/`
lists the categories (geomanager's public ones, the site's order; not in the public
page's context, which never picks a layer). The review also asked for a custom video:
not done — a video would need an encoder in the browser (WebCodecs), a place to store it
(ClimWeb has no video library) and a `<video>` on the public page.

The satellite animation it asked for is an **animated GIF** of the whole square: the
`animation` block (flash palette only — paper does not move), a layer and its last dates
one after the other (`src/animation/`). The block keeps the recipe, never an image:
`frames` (2–24), `delay` per image (the last one held ×3), `times` (frozen at the last
read of the service) and `latest` — true, a draft re-reads the service's newest dates on
opening (an issue made from a template animates its own day, not the template's), never
a live flash; picking a last image pins it. The map mounts one raster layer per date,
opacity 0 but the shown one (`map.ts` `frames`/`showFrame`: a transparent layer still
loads its tiles, so the loop starts once everything is there and a frame never waits). At
export the player (`player.ts`, registered by element like `mountedMaps`) steps the dates
and `record.ts` captures the card at each one — the same modern-screenshot capture as the
PNG, one context for all frames — into gifenc (`gif.ts`, a 9 KB chunk loaded on demand),
at 720 px: a GIF has no compression across frames, and 24 at 1080 would pass Wagtail's
10 MB upload ceiling (12 MSG frames make ~0.7 MB). The date of each frame is written on
it (`.bs-anim-time`): an animation without its dates does not read. The capture is a GIF
wherever the PNG was (publish, download, share sheet), except the clipboard, which takes
PNG only: "Copy the image" hides. Wagtail would serve the GIF's rendition as a PNG of its
first frame (Willow's Pillow plugin knows no animation, ClimWeb has no Wand), so
`views._image` gives an animated GIF's original file instead.

That choice is deliberate: a Python renderer of the block tree would be a second layout
engine to keep in step with the JS one, which is what sank the plugin. The price is that a
published bulletin is a snapshot.

Maps: the block stores the geomanager layer's tile **path** (relative — a document must
survive a domain change), the frozen timestamp and the legend; the site supplies the
boundary tiles and default bounds through `api/map-config/`. maplibre refuses relative
urls in its sources, so `src/map.ts` makes them absolute at mount time.

The basemap is the author's, per map: those of ClimWeb's home map switcher, same ids and
sources (`src/basemaps.ts`) — Esri light grey, OpenFreeMap light, bright and dark
(vector), OpenTopoMap — copied, as ClimWeb keeps that list inside its home map's bundle.
Its "OSM Standard" is left out: openstreetmap.org's tiles did not show. The block stores
the id only (`basemap`, `data-basemap` on the public page), an unknown one falls back on
the default, OpenFreeMap light, as ClimWeb's: a bulletin gets printed. A map or animation
added takes the studio's default basemap (Settings), that one until an office picks
another. The layer and the
boundaries go above the basemap but under its place names (a vector style has them), and
a basemap that fails to load gives way to a plain ground: the layer is the content. The
switcher's other mode, geomanager's own basemaps (ClimWeb's "Use Geomanager Basemaps",
an MBTiles source on the site), is not followed yet.

WMS layers (all 487 of the dev stack, everything the Data Helper provisions) have no
TileJSON: geomanager serves a GetMap template (`{bbox-epsg-3857}`, which maplibre fills,
and `{time}`), the `layerName` and the capabilities url. The block stores that template
as is (absolute: the service is not on the site), and the studio reads dates and legend
from the capabilities in the browser (`src/wms.ts`), as geomanager's own viewer does —
the five services of the dev stack send CORS headers. A service that does not would need
a proxy. The legend is the service's LegendURL image, laid over the map (not in a
flash). An author picks the layer's style, in a list showing each one's legend (its
LegendURL, else a GetLegendGraphic; `src/wmsStyles.ts`, `StylePicker.vue`, map and
animation blocks alike), shown only for a layer with several — ECMWF often has 2 to 13,
eStation one. Styles are inherited from parent layers and listed once per name (EFAS
repeats "default"); the first is taken as the service's default. The chosen one is the
template's `STYLES` parameter, so the map, the animation, the blank check and the public
page follow it with nothing more; empty is the default style, that of every document made
before. The legend follows the style: geomanager's own legend in colours stands for the
default style only. Dates: the dimension's default, else the latest not in the future; intervals are
expanded from
their start, 60 at most. eStation declares `19810101/20261021/PT5M` for dekads, which
says nothing of the real dates: the end only. Its capabilities take ~20 s to come back,
once per session.

Many catalogue layers are empty over a given country — rain in the dry season, the
Europe-only ones (CAMS Europe, all of EFAS) — and a transparent layer looks like a map
that failed. The editor says which it is, on the map: loading (after 0.8 s), refused (a
tile error; maplibre stays silent on a 404), or empty, from one GetMap of the whole view
whose pixels are all transparent (`wms.isBlank`).

Forecast map (`bulletin_studio/forecast/`): the second exception to "thin". A country
map of forecastmanager's city forecasts, drawn on the server (SVG by hand, PNG through
cairosvg) because the draft task composes it without a browser. It is not a second layout
engine: it draws one image, which the editor consumes like any other. The values are the
national met office's, displayed as stored — never aggregated or recomputed; only its
forecaster corrects them, by hand (below). `forecast/render.py` is pure (no Django, no
file paths); fixtures and the design-loop script live in `dev/forecast/`, outside the
package, so they never ship. forecastmanager is optional in ClimWeb (`IS_METEOROLOGICAL`):
import it lazily, never at the top of a module the app loads.

The forecast is the document's (`doc.forecast`, `forecast.ts`), not each block's: the
template picks **an hour** among forecastmanager's periods (`period`, "HH:MM" — a
provider may give 24 a day) and **names it** (`label`, "Après-midi": 14:00 is only where
the data comes from; empty, forecastmanager's label), in the editor's Settings tab
(`ForecastSettings.vue`, shown when the document has a forecast or city forecast block —
a "forecast" flag would only repeat that). An issue freezes, per day its blocks show
(`days["0"]`, `days["1"]`…), the published forecast of the hour **nearest** to the
template's (`cities.nearest_hour`: yr is hourly for today only, then every 3 hours, then
6 — 14:00 reads 15:00 the day after tomorrow, and the panel says so): the rows of every
city, as `cities.table` gives them. The map and the city grid of a day both show those
rows, so the forecaster corrects a city's condition once, in that panel, among the
site's `WeatherCondition`s, each beside its icon (`ConditionPicker.vue`, a listbox
behaving as a select: a native one lists text only): the grid follows at once (JS), the
original stays in the row (`office`, "back to the office's"), and "Update" after the
office republishes keeps the corrections (`refreshed`). Corrections stay in the bulletin,
never written back to forecastmanager: the site's forecast pages are the office's.

The map is drawn from those rows, not from the database: `POST api/forecast/` takes them
as the studio shows them ({date, label, rows}), keeps what it can check (a city of the
site for its name and position, a condition of the site, numbers) and draws. A template's
preview comes back as a data url, kept nowhere; an issue's map (`promote`) goes into the
library (collection "Forecast maps"), once per version — the PNG's sha1, which Wagtail
stores as `file_hash`, so no model of our own. A forecast block records what its map was
drawn from (`drawn`: the forecast's version, the name, the corrections — `signature`,
the same string in `issues.py` and `forecast.ts`): a map that no longer shows its rows
offers "Update the map", and publishing redraws it first. The boundaries are simplified
once per process (`snapshots.base`, keyed on the AdminBoundary rows): a map is ~1 s
instead of ~4.5. Nothing is drawn on each pull any more: with free hours it would be 24
× 7 maps per pull, and the template's hour replaced the old "Settings > Forecast map".
`data-forecast-url` reaches the JS only when forecastmanager is installed.

City forecasts (the `cities` block): the same forecast as a grid of cities — icon,
max/min, wind arrow, compass point and speed — laid out by the JS as HTML, not drawn by
the server. `forecast/cities.py` reads the slot as stored (`forecast_collection`, the
map's query) and `api/forecast/cities/?date=&period=` serves it at the nearest hour; the
rows are the document's (`version`: sha1 of the values, for "Update"), and the
choice and order of cities (`cities`, slugs, null = all) apply when the studio renders,
so Python never filters. Icons are referenced by their unhashed static path
(`/static/forecastmanager/weathericons/<symbol>.svg`): a hashed name would change with
the icon under a published bulletin. Values are rounded for display, never converted:
the wind stays in the office's unit. The arrow is a CSS shape turned by an inline
`style` — the only way to orient something in sanitized html (no svg, no script); the
colours of max and min are the studio's Settings, inline custom properties likewise.

Gotchas worth knowing (mostly learned from the plugin, all still true):
- `apps.ready()` must extend `ProductPage.subpage_types` — ClimWeb hardcodes it
- `is_creatable = False`: a bulletin is made in the studio only, never from Wagtail's
  "Add child page" (the plain product item form, an empty bulletin). It also makes
  Wagtail refuse to "Copy" a bulletin; moving one still works
- `base_form_class = WagtailAdminPageForm`: the native `ProductItemPage` form reads
  `parent.product.product_item_types` and crashes without the `products` StreamField
- set `live=False` *before* `add_child`, or Wagtail publishes the page
- an issue made on the server has no html until the studio publishes it: the `publish`
  endpoint, `before_publish_page` and `before_bulk_action` refuse to put it online (its
  public page would be blank)
- the slug follows the title only until the first publication, then freezes
- Django's `{# #}` comment is single-line: a multi-line one leaks into the rendered page
- ClimWeb caches public pages (wagtail-cache, 4 h in production, off in dev) and clears
  the cache only from Wagtail editor hooks (`after_edit_page`…). Anything that publishes
  or deletes outside the page editor must call `views._clear_site_cache()`, or the site
  serves stale pages. Invisible on the dev stack.
- geomanager returns absolute urls built from the Wagtail Site (wrong host/port in dev)
  and `new URL()` escapes the `{z}/{x}/{y}` placeholders — `api.samePath()` handles both

## Development

Full walkthrough in README "Development". Short version, from a fresh clone:

```shell
mkdir -p bulletin_studio/static/bulletin_studio          # the bundle symlink is gitignored
ln -s ../../../../bulletin-studio-js/dist bulletin_studio/static/bulletin_studio/app
(cd ../bulletin-studio-js && npm ci && npm run build)    # no host Node: node:22-alpine in docker
cp .env.sample .env                                      # DB_PASSWORD
docker compose -f docker-compose.dev.yml up -d --build   # http://localhost:8010/admin
docker compose -f docker-compose.dev.yml exec -T climweb \
  /climweb/web/src/climweb/manage.py shell < dev-bootstrap.py   # admin/admin + page tree
docker compose -f docker-compose.dev.yml exec -T climweb \
  /climweb/web/src/climweb/manage.py shell < dev/forecast/bootstrap.py  # cities, BF boundaries, yr pull on
docker compose -f docker-compose.dev.yml exec climweb \
  /climweb/web/src/climweb/manage.py test bulletin_studio
```

The stack runs ClimWeb's Celery too: `beat` sends the hourly forecast pull
(`download-forecast-every-hour`), `worker` runs it. Neither reloads code: restart `worker`
after editing a task or a hook, and `beat` after adding a periodic one. To pull now,
through the worker as beat would:
`manage.py shell -c "from climweb.base.tasks import download_forecast; download_forecast.delay()"`.
The drafts likewise: `from bulletin_studio.tasks import create_daily_drafts; create_daily_drafts.delay()`.

Needs `climweb_dev:latest` built from `../climweb` (the image only; ClimWeb's own compose
stack on :8000 is independent). The database starts **empty** — `dev-bootstrap.py`
(idempotent) creates the superuser, HomePage, ProductIndexPage and a ProductPage the
studio needs before it has anywhere to put a template. The first `up` runs all ClimWeb
migrations, give it a minute. `bulletin_studio/` is bind-mounted (Python hot-reloads);
packaging changes need `--build`. A new `templatetags` module needs a restart of
`climweb`: Django lists tag libraries at startup, and the page fails with a KeyError.

The compose file also mounts `../bulletin-studio-js/dist` at `/bulletin-studio-js/dist`,
which is where the `static/bulletin_studio/app` symlink resolves inside the container.

Dev-stack traps:
- The worker has two processes, and ClimWeb's WDQMS statistics (`run_wdqms_stats`, at
  00:00 and 12:00) backfill for hours on a fresh database: the forecast pull, the map
  renders and the drafts queue behind them. `dev-bootstrap.py` disables those
  periodic tasks; if a queue builds up anyway (`redis-cli LLEN celery` on
  `bulletin-redis`), look at `celery inspect active` in the worker.
- ClimWeb forces 2FA on the admin, superusers included: every admin url (the JSON API
  too) 302s to `/admin/2fa/devices/new`. The compose file sets `WAGTAIL_2FA_REQUIRED` and
  `CLIMWEB_2FA_SUPERUSER_REQUIRED` to false.
- ClimWeb dropped `HomePage.hero_type`/`show_banner_video`/… without a migration: the
  NOT NULL columns remain and any `HomePage` insert raises `IntegrityError`.
  `dev-bootstrap.py` sets column defaults; both `BulletinStoreTests` tests (their setUp
  creates a HomePage) fail on it until ClimWeb ships the migration — not a bulletin_studio
  regression.

Frontend iteration: `npm run dev` in `../bulletin-studio-js` (port 5180, strictPort) plus
`BULLETIN_STUDIO_DEV_SERVER=http://localhost:5180` in `.env`. Otherwise `npm run build`
then `manage.py collectstatic --noinput`. `npm test` there runs vitest on the pure modules
(periods, router, listings, labels, dates) — vitest 4, as 5 needs Node 22.

Forecast map iteration, on the host, no stack (icons are read from `../forecastmanager`):

```shell
uv run dev/forecast/render.py --list                     # periods in the fixture
uv run dev/forecast/render.py --all --period Journalière # -> dev/forecast/out/*.png + .svg
uv run --no-project --with shapely python -m unittest bulletin_studio.forecast.tests
```

The host renders with Inter when it is installed; ClimWeb's image only has DejaVu, so a
design also needs checking in the container. From the database (published forecasts only),
into `media/forecast_snapshots/<date>/<HHhMM>-<preset>.png` + `.svg`:

```shell
docker compose -f docker-compose.dev.yml exec climweb \
  /climweb/web/src/climweb/manage.py render_forecast_snapshot --list   # today's periods
docker compose -f docker-compose.dev.yml exec climweb \
  /climweb/web/src/climweb/manage.py render_forecast_snapshot --date 2026-10-05 --period 06:00
```

That command is for design work only: the studio draws an issue's map from its own rows.
A pull only returns hours to come: on a fresh database, today's early periods do not
exist (an issue reads the nearest later hour); once written by earlier pulls, a past
period stays as it was last pulled. To get the templates' own hours for today anyway,
`manage.py shell < dev/forecast/fill_today.py` copies the nearest later forecast of each
onto today (test data).

CSS trap: Tailwind 4 puts its utilities in `@layer utilities`, and any **unlayered** rule
(wagtail's `core.css`) beats a layered one whatever the specificity. The app's
`src/style.css` therefore imports `tailwindcss/utilities.css` outside the layer. The
preflight stays layered, so wagtail's own element rules survive it: its `h1` keeps a
bottom margin (the flash header resets it). Its `select` (19 px, 42 px high at least, an
arrow drawn 18 px from the top), and ClimWeb's `admin.css` capping it at 50vw: style.css
resets them under `:where(#bulletin-studio-app) select`, still the specificity of
`select`, so the reset wins by order (the app's sheet comes after) and a component's
utilities still win over it. Wagtail's `select:hover` and `select[disabled]` (0-1-1)
beat utilities: the app restates both at that specificity.

Naming: repo and distribution `climweb-bulletin-studio` (`wmo-raf/`), as
`climweb-dataset-helper`; module and app label `bulletin_studio`, admin url
`/admin/bulletin-studio/`, url namespace `bulletin_studio`, display name "Bulletin Studio".

## Packaging and release

Full procedure in README "Releasing". A release reaches sites only when ClimWeb bumps
its `climweb-bulletin-studio==` pin (`base.in`, then `base.txt`). Things that are easy to
break:
- The bundle is not in git. `frontend.ref` pins the bulletin-studio-js commit a release
  ships, and `publish.yml` builds it. A local build follows the dev symlink instead, so
  it ships whatever `../bulletin-studio-js/dist` holds at that moment.
- `MANIFEST.in` decides what ships from that dist: Vite's `index.html` and its `public/`
  files are excluded. A new top-level file in `public/` would ship unless excluded too.
- `makemigrations` on the dev stack runs against ClimWeb main: a new migration that
  references a ClimWeb model depends on main's latest migration of that app, which no
  release has yet. Re-point it at a released one (`products/0033` for 1.2.2).
- ClimWeb 1.3.0 shipped without the app (#887, reverted on main after it). A site
  upgraded from 1.2.3 keeps bulletin pages whose model is gone, and Wagtail's explorer
  fails on their product page. `scripts/remove_orphan_bulletins.py` (ClimWeb's shell, no
  package needed, dry run by default) deletes them and what Django's delete cannot reach
  without the model: the app's rows, and every generic foreign key on its content type.
  `scripts/restore_product_items.py` turns those 0.1.0a1's "Add child page" made (empty
  `doc`: product items in all but type) back into product items, and maps their blocks'
  `product_type`: ClimWeb's `ProductItemPageForm` sets its choices by mutating the
  shared block definition, so the Bulletin form offered another product's item types.
- `install_requires` floors stay loose (`django>=4.2`, `wagtail>=6.3`): ClimWeb pins
  both, and a floor above its pin makes pip upgrade them inside ClimWeb's venv.
- Check a release against the released image (`ghcr.io/wmo-raf/climweb:vX`, production
  settings, admin at `/cms-admin/`), not only `climweb_dev`. The HomePage trap above is
  in 1.2.3 too, so the whole suite passes on 1.2.2 only. 1.2.3 ships `bulletin_studio` in
  its `INSTALLED_APPS`: test it without `CLIMWEB_ADDITIONAL_APPS`, the package mounted
  ahead of the installed one on `PYTHONPATH`.
- ClimWeb's static storage is `ManifestStaticFilesStorage`: `{% static %}` entries get
  hashed names, but Django does not rewrite the chunks the bundle imports relatively.
  Vite hashes those itself (`bulletin-studio-map-<hash>.js`): with a stable name, a
  browser keeps the old chunk in cache, the new entry finds none of the exports it
  expects, and the studio stays on "The Bulletin Studio frontend bundle is not
  installed".
- The entries keep stable names, and outside the manifest storage (the dev stack) Django
  serves them with no Cache-Control: a browser keeps one for 10 % of its age without
  asking — hours — and ran a new script under a pre-flash stylesheet (a flash's map 0 px
  high, logo and flag at full size). The templates load the entries through
  `{% studio_static %}` (`templatetags/bulletin_studio_tags.py`), which adds the file's
  mtime as `?v=`, and leaves an already hashed name alone.
- So an entry is loaded under another url than its file name (`?v=`, or Django's hash),
  and a chunk must never import it: its relative `./bulletin-studio.js` would be a
  second copy of the app, mounted in the same container, which wipes the first — a
  blank editor and no error (0.1.0a2 and a3, on any document with columns: the lazy
  `ColumnsBlock` shared code with the entry). The JS build fails on it
  (`noChunkImportsAnEntry` in `vite.config.ts`); fix it with a static import.

## i18n

The UI is the JS app's, so the catalogs live there (`../bulletin-studio-js/src/locales/`):
English is the source, plus fr, es, pt, ar. This page passes the admin user's active
language down as `data-locale`, so the studio follows whatever the Wagtail menu is in;
`dir="rtl"` comes from the Wagtail shell for Arabic. ClimWeb also serves am and sw — no
catalog for those yet, they fall back to English.

Python-side strings (the menu entry, the page title) stay Django `gettext`. If they grow
past a handful, add `bulletin_studio/locale/` for the same four languages, English being
the msgid.
