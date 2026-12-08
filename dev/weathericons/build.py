# /// script
# requires-python = ">=3.10"
# dependencies = ["cairosvg"]
# ///
"""Another set of weather icons, in place of forecastmanager's (yr.no's), to try them.

    uv run dev/weathericons/build.py            # -> dev/weathericons/meteocons/
    docker compose -f docker-compose.dev.yml -f dev/weathericons/compose.yml up -d climweb worker

forecastmanager names its icons after yr.no's 83 symbols (`clearsky_day`,
`heavyrainshowersandthunder_night`...) and serves each twice from its static files,
`forecastmanager/weathericons/<symbol>.svg` (HTML: the cities block, the admin) and
`.png` (MapLibre and the forecast map, raster only). A set replacing it must give
the same 166 files.

This one is Meteocons (Bas Milius, MIT): `@meteocons/svg` from npm, pinned and
checked, its "fill" style. The yr.no symbol says the precipitation, its intensity
(light, normal, heavy), showers or not and thunder or not; Meteocons draws the
intensity by its sky (partly cloudy, overcast, extreme), light rain as drizzle.
Polar twilight takes the day's icon. The PNGs are drawn by cairosvg at 130 px, the
size of yr.no's: MapLibre shows an icon at its pixel size, and cairosvg ignores the
SMIL animation, so a PNG is the icon at rest.

Nothing here ships: the compose override mounts the directory over forecastmanager's
own in the dev stack only, and dropping `-f dev/weathericons/compose.yml` brings yr.no's
back.
"""
import argparse
import base64
import hashlib
import io
import re
import tarfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import cairosvg

PACKAGE = "@meteocons/svg"
VERSION = "0.1.0"
TARBALL = f"https://registry.npmjs.org/{PACKAGE}/-/svg-{VERSION}.tgz"
INTEGRITY = "sha512-Z/40RR6YzIjdN8qLUzRcZDaEYHfekU5rnHTH45EDVZQF1NyldIRpiFprcUKduIv4VK0kd6Uy+OOya4NWwuc2Bg=="
STYLE = "fill"
PNG_SIZE = 130

HERE = Path(__file__).parent
OUT = HERE / "meteocons"

INTENSITIES = ("light", "", "heavy")
PRECIPITATIONS = ("rain", "sleet", "snow")
TIMES = ("day", "night", "polartwilight")


def yr_symbols():
    """yr.no's 83 symbols, as forecastmanager names its icons."""
    timed = ["clearsky", "fair", "partlycloudy"]
    untimed = ["cloudy", "fog"]
    for i in INTENSITIES:
        for p in PRECIPITATIONS:
            timed += [f"{i}{p}showers", f"{i}{p}showersandthunder"]
            untimed += [f"{i}{p}", f"{i}{p}andthunder"]
    return [f"{s}_{t}" for s in timed for t in TIMES] + untimed


def meteocon(symbol):
    """The Meteocons icon standing for a yr.no symbol."""
    stem, _, time = symbol.partition("_")
    time = "day" if time == "polartwilight" else time
    sky = {"clearsky": "clear", "fair": "mostly-clear", "partlycloudy": "partly-cloudy"}.get(stem)
    if sky:
        return f"{sky}-{time}"
    if stem in ("cloudy", "fog"):
        return stem
    m = re.fullmatch(r"(light|heavy|)(rain|sleet|snow)(showers)?(andthunder)?", stem)
    intensity, precipitation, showers, thunder = m.groups()
    if precipitation == "rain" and intensity == "light":
        precipitation = "drizzle"
    # the sky says the intensity: a few clouds (light), overcast (normal), extreme (heavy)
    tier = {"light": "", "": "overcast", "heavy": "extreme"}[intensity]
    if showers:  # the sun or the moon between the clouds
        if not thunder and not tier:
            tier = "partly-cloudy"
        parts = [tier, time, precipitation]
    else:
        parts = [tier, precipitation]
    if thunder:
        parts.insert(0, "thunderstorms")
    return "-".join(p for p in parts if p)


SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ANIMATIONS = {f"{{{SVG_NS}}}animate", f"{{{SVG_NS}}}animateTransform"}


def at_rest(svg):
    """The icon without its animation, for a PNG: what the animation fades in (the
    second and third raindrop, the snowflakes...) sits at `opacity="0"` and would be
    missing. Shown where it starts, without the animations."""
    root = ET.fromstring(svg)
    for parent in root.iter():
        for child in [c for c in parent if c.tag in ANIMATIONS]:
            if child.get("attributeName") == "opacity" and parent.get("opacity") == "0":
                del parent.attrib["opacity"]
            parent.remove(child)
    return ET.tostring(root)


def download():
    with urllib.request.urlopen(TARBALL) as r:
        data = r.read()
    algo, _, digest = INTEGRITY.partition("-")
    if base64.b64encode(hashlib.new(algo, data).digest()).decode() != digest:
        raise SystemExit(f"{TARBALL}: integrity mismatch")
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")


# served from the site's own origin: an SVG opened on its own runs its scripts
UNSAFE = re.compile(r"<script|<foreignObject|\son[a-z]+\s*=|(?:xlink:)?href\s*=\s*\"(?!#)", re.I)


def main():
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    symbols = yr_symbols()
    assert len(symbols) == 83, len(symbols)
    with download() as tar:
        icons = {Path(m.name).stem: m for m in tar.getmembers()
                 if m.isfile() and m.name.startswith(f"package/{STYLE}/") and m.name.endswith(".svg")}
        missing = sorted({meteocon(s) for s in symbols} - icons.keys())
        if missing:
            raise SystemExit(f"not in {PACKAGE}@{VERSION}/{STYLE}: {', '.join(missing)}")
        OUT.mkdir(exist_ok=True)
        for old in OUT.glob("*.*"):
            old.unlink()
        for symbol in symbols:
            svg = tar.extractfile(icons[meteocon(symbol)]).read()
            if UNSAFE.search(svg.decode()):
                raise SystemExit(f"{meteocon(symbol)}.svg: script, handler or external reference")
            (OUT / f"{symbol}.svg").write_bytes(svg)
            cairosvg.svg2png(bytestring=at_rest(svg), write_to=str(OUT / f"{symbol}.png"),
                             output_width=PNG_SIZE, output_height=PNG_SIZE)
    (OUT / "LICENSE").write_text(
        f"{PACKAGE}@{VERSION} ({STYLE}), https://github.com/basmilius/meteocons\n\n"
        + MIT.format(holder="Bas Milius"))
    print(f"{len(symbols)} symbols, {len({meteocon(s) for s in symbols})} icons -> {OUT}")


MIT = """MIT License

Copyright (c) {holder}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

if __name__ == "__main__":
    main()
