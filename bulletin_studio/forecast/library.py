"""The forecast map of an issue: drawn from the rows the issue froze, its forecaster's
corrections included, and promoted into the Wagtail library - the image a bulletin
references.

The map follows the issue, not the database: a forecaster who corrects a city's
condition sees the city grid change at once, and the map redrawn with it. The studio
sends the rows it shows (`draw`); the server keeps of them what it can check - a city
of the site, a condition of the site, numbers - and draws them with its own city names
and positions.

Promoting copies the PNG into an Image, once per version. The version is the PNG's
sha1, which Wagtail itself stores as `file_hash` to spot duplicates: the same rows
drawn twice give the same image, other rows a new image, and the old one stays with
the bulletins using it.

Import this module lazily, like `snapshots`: it needs forecastmanager.
"""
import base64
import hashlib
import io
import math

from django.core.files.images import ImageFile
from django.utils import timezone
from forecastmanager.forecast_settings import WeatherCondition
from forecastmanager.models import City
from wagtail.images import get_image_model
from wagtail.models import Collection

from . import MAPS_COLLECTION
from .cities import conditions
from .models import period_labels
from .snapshots import render_collection

# The presets the studio draws; the others only through the command.
PRESETS = ("bulletin",)
# a row's values that the map draws, by forecastmanager's name
VALUES = {"tmax": "air_temperature_max", "tmin": "air_temperature_min", "temp": "air_temperature"}
# more cities than any country has: a bound on what a request makes the server draw
MAX_ROWS = 1000


def options():
    """What the studio offers around a forecast: the site's day, forecastmanager's
    hours (the template picks one) and its conditions (a forecaster corrects with
    them). "Today" is the site's, not that of the admin user's own zone
    (require_admin_access sets it)."""
    today = timezone.localdate(timezone=timezone.get_default_timezone())
    return {"today": today.isoformat(),
            "periods": [{"time": time, "label": label} for time, label in period_labels().items()],
            "conditions": conditions()}


def _number(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return value if ok else None


def collection_of(day, label, rows):
    """The FeatureCollection `render` draws, from rows as the studio sends them: a
    city unknown to the site is left out, a condition unknown to it drawn without
    icon. ValueError when `rows` is not a list."""
    if not isinstance(rows, list):
        raise ValueError("rows must be a list")
    rows = [row for row in rows[:MAX_ROWS] if isinstance(row, dict) and isinstance(row.get("slug"), str)]
    cities = City.objects.in_bulk([row["slug"] for row in rows], field_name="slug")
    symbols = set(WeatherCondition.objects.values_list("symbol", flat=True))
    features = []
    for row in rows:
        city = cities.get(row["slug"])
        if city is None:
            continue
        symbol = row.get("symbol")
        props = {"effective_period_label": label, "city": city.name, "city_slug": city.slug,
                 "condition": symbol if isinstance(symbol, str) and symbol in symbols else None}
        for key, parameter in VALUES.items():
            value = _number(row.get(key))
            if value is not None:
                props[parameter] = value
        features.append({"type": "Feature", "properties": props,
                         "geometry": {"type": "Point", "coordinates": city.coordinates}})
    return {"type": "FeatureCollection", "date": day.isoformat(), "features": features}


def draw(day, label, rows, preset=PRESETS[0]):
    """The PNG of the map of these rows. ValueError for rows that are not a list, a
    preset the studio does not draw, or a site without country boundary."""
    if preset not in PRESETS:  # also keeps it out of anything named after it
        raise ValueError(f"preset must be one of {', '.join(PRESETS)}")
    return render_collection(collection_of(day, label, rows), preset)[1]


def data_url(png):
    """A map shown without being kept: a template's preview."""
    return "data:image/png;base64," + base64.b64encode(png).decode()


def collection():
    """The library collection of the promoted maps, created on first use."""
    root = Collection.get_first_root_node()
    return root.get_children().filter(name=MAPS_COLLECTION).first() or root.add_child(name=MAPS_COLLECTION)


def promote(png, day, label, user=None):
    """The library image of this PNG, created on its first promotion only."""
    version = hashlib.sha1(png).hexdigest()  # what Wagtail's upload form computes
    Image = get_image_model()
    maps = collection()
    image = Image.objects.filter(collection=maps, file_hash=version).first()
    if image is None:
        image = Image(title=f"Forecast map — {day:%Y-%m-%d} — {label}", collection=maps,
                      file=ImageFile(io.BytesIO(png), name=f"forecast-{day:%Y-%m-%d}.png"),
                      file_size=len(png), file_hash=version, uploaded_by_user=user)
        image.save()
    return image
