# Changelog

## 0.1.0a6 — 2026-12-15

Sixth alpha: a home to start a publication from, the site's main colour, and bulletins
listed among their product's items. Needs ClimWeb 1.1.7 or later; two migrations (`0009`,
`0010`). Frontend: bulletin-studio-js `a3b0561`.

- Home: the covers of the templates, bulletins then flashes, a drawing of a page in
  miniature each. A click on one makes its issue of the current period, as "New issue"
  does. A template picks its cover in its editor's Settings tab, or an image of its own in
  place of the drawing, uploaded there or picked in the library.
- Settings: the main colour, the background of a header in a bulletin's starting layouts
  and of a header added, picked from the palette proposed after the survey of the ClimWeb
  sites (thirteen colours, no background, or a custom one). Each colour comes with its
  text, in the editor, on the public page and in the PDF footer. The default is the old
  green: nothing changes until a site picks one.
- Products: a published bulletin shows among its product's items like the others, with
  an image (that of its shared link) and its first lines. A template can no longer be
  published: it would be listed there, and lead nowhere.
- Header: its first line can be hidden, and brought back as it was.
- Forecast: the forecaster picks a city's condition beside its icon.
- `scripts/`: for a site upgraded from ClimWeb 1.2.3 to 1.3.0, which shipped without the
  app, `restore_product_items.py` and `remove_orphan_bulletins.py` repair the pages left
  behind (README, "Uninstalling"). Run in ClimWeb's shell, dry runs by default.

## 0.1.0a5 — 2026-12-08

Fifth alpha: forecasts the forecaster corrects, a studio-wide Settings section, animated
flashes and a public page with its own PDF. Needs ClimWeb 1.1.7 or later; two migrations
(`0007`, `0008`). Frontend: bulletin-studio-js `555a8da`.

Upgrading: Settings > Forecast map is gone (`0008` drops it). A template picks its
forecast hour itself, in the editor's Settings tab. A template keeps the hour its
forecast blocks had; one whose blocks followed the office's default period says "No
forecast hour chosen yet" on them, and its issues have no forecast until it is chosen.

- Forecast: the document's, no longer each block's. A template picks one of
  forecastmanager's hours and names it for its readers ("Afternoon" rather than 14:00);
  each issue freezes the forecast of the published hour nearest to it, for each day its
  blocks show. The forecaster corrects a city's condition among the site's, once for the
  map and the city table; the office's stays noted, to put it back, and is never
  overwritten in forecastmanager. The map is drawn from the issue's rows, corrections
  included ("Update the map", and always before publishing), in about a second, its
  date in the admin's language. Nothing is drawn after each forecast pull any more.
- Settings, a section of the studio for the whole site: the basemap new maps take, the
  colours of the city forecasts' temperatures. Changing them takes "Can change Bulletin
  Studio settings" (superusers, and the groups given it); the others read them.
- Public page: at the width of ClimWeb's own pages, its header across the window, the
  share buttons and a PDF button right under it. The PDF prints the bulletin on A4 under
  the organisation's letterhead.
- The studio's PDF: the organisation's letterhead above the bulletin, and a footer band
  at the bottom of its last page with its name, the site and its social accounts.
- Templates: a tree by service by default, or a list sorted by creation, change, name,
  type or service; each row shows its sector's icon and its product's image. A
  template's "New issue" makes the current period's at once.
- Bulletin header: a photo of its service or product under its colour, or no colour.
- Maps: the author picks the basemap among ClimWeb's home map's, and a WMS layer's
  style, each shown with its legend.
- Social media flashes: one starter per medium (satellite image, satellite animation,
  map, table, custom image, forecast map); a Settings tab for the organisation's logo
  and flag on the image; an animation block, a layer's latest dates exported as an
  animated GIF, which the public page serves as is.
- The palette's forecast blocks are "City forecast (Map)" and "City forecast (Table)".
- API: each page's product image, sector and creation date, a header's possible photos,
  the map picker's categories, the studio's settings (`api/settings/`); `api/forecast/`
  draws a map from the rows it is sent.

## 0.1.0a4 — 2026-11-25

Fixes 0.1.0a3. Needs ClimWeb 1.1.7 or later, no migration. Frontend:
bulletin-studio-js `b936d59`.

- A document with columns — the dekadal template and its issues — opened on a blank
  editor, without an error, and the studio stopped answering until reloaded: the
  columns block, loaded on demand, made the browser run a second copy of the studio.
  0.1.0a2 had it too wherever ClimWeb hashes static files (its production settings).

## 0.1.0a3 — 2026-11-19

Third alpha: a studio to find one's way around, media flashes and the Data Helper's WMS
layers. Needs ClimWeb 1.1.7 or later; two migrations (`0005`, `0006`). Frontend:
bulletin-studio-js `d290e95`.

- Navigation: Home, Templates and Bulletins tabs, and "New publication" from anywhere.
  The home lists the drafts the task prepared until someone publishes them (the bell
  counts them), what is left to publish and the latest publications. A template's page
  shows its cadence, its next automatic draft and its issues by year. Bulletins: search,
  filters by kind, status and template, kept when coming back from the editor.
- "New publication": an issue of a template for the current period, the next one or the
  one of another day — the studio warns when that issue exists already — or a one-off
  bulletin or flash without template, whose day the author sets.
- Editor: breadcrumbs, and a bar saying what is being edited (issue, flash, template,
  one-off) with its period, number and status. The main button follows the state:
  "Publish", "Publish the changes", "Published".
- Media flashes: a second kind of template, one square image for social networks (logo
  and flag, a map or an image, a title with the date) and the text of its post, written
  as WhatsApp formats it, with an emoji picker. Shared from the studio (share sheet, copy
  the image, copy the text, download); publishing keeps the image in the "Media flashes"
  collection and puts it on the flash's page.
- Link previews: a shared link shows the bulletin's first image or forecast map, or the
  flash's image (ClimWeb's `search_image`, set on each save).
- Map block: the Data Helper's WMS layers, their dates and legend read from the service.
  The map says whether a layer is loading, refused, or empty where the map looks.
- API: the bulletin list gives each page its template, publication and preparation
  times, and a template's issue count and next draft, in a constant number of queries;
  `date` on POST and PUT for one-offs.
- Upgrades load the new frontend: the studio and the public page add the bundle's
  modification time to its url, and the chunks it loads have hashed names.
- Image uploads no longer fail when the user may add to more than one collection.

## 0.1.0a2 — 2026-10-12

Second alpha: issues prepared from their template, forecast maps and city forecasts.
Needs ClimWeb 1.1.7 or later; the forecast features need forecastmanager
(`IS_METEOROLOGICAL`). Frontend: bulletin-studio-js `2583ba7`.

- A template has a cadence (daily, dekadal, monthly). "New bulletin" makes the issue of
  a period on the server: the template's document, the period's dates ("Effective
  from", "Effective until") and a title in the admin's language.
- Drafts: at the time set on a template, the issue of the current period is prepared
  on its first day, once per period (Celery beat task `bulletin-studio-daily-drafts`,
  every 15 minutes). A human always publishes, and Wagtail refuses to publish an issue
  the studio has not rendered yet.
- Dates inserted in the banner and in image captions, filled for each issue: `{start}`,
  `{end}`, `{period}`, `{previous}` (the period before), `{published}`, `{number}`
  (the period's rank in its year).
- Forecast map: a country map of the city forecasts, drawn on the server after each
  forecast pull, for the periods set in Settings > Forecast map. The forecast block
  freezes the map of its day in the issue, through the image library.
- City forecasts block: icon, maximum and minimum, wind for each city, frozen in the
  issue.
- Starting points: daily weather, and a dekadal agrometeorological bulletin following
  the review of 17 countries' bulletins.
- PDF: the organisation's letterhead (Settings > Organisation) above the bulletin.
- Public page: ClimWeb's share buttons under the bulletin.
- Bulletins are made in the studio only: Wagtail's "Add child page" no longer offers
  "Bulletin", which opened the plain product item form.
- The admin menu names the pre-release a site runs: "Bulletin Studio (alpha 2)".

## 0.1.0a1 — 2026-10-02

First alpha, to try the studio on a real ClimWeb instance. Needs ClimWeb 1.1.7 or later.

- Bulletin Studio entry in the Wagtail admin, hosting the JS editor
  (frontend: bulletin-studio-js `8918d55`).
- `BulletinPage`, a ClimWeb `ProductItemPage`: templates as drafts under a product page,
  issues published into the native product listing.
- Publishing and deleting clear ClimWeb's page cache, as Wagtail's own editor does.
- Images uploaded into, and picked from, the ClimWeb image library.
- Map blocks built from geomanager layers, with the date frozen at authoring time,
  hydrated on the public page with ClimWeb's own maplibre.
- UI in English, French, Spanish, Portuguese and Arabic, following the admin language.
