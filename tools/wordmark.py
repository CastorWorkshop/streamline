"""Draw the wordmark as outlines from Commissioner ExtraBold (SIL Open Font License).

The A is the font's own Greek capital lambda, so it has no crossbar and matches the other
letters. The result is plain paths: the SVG needs no font to display.

  python tools/wordmark.py /path/to/Commissioner.ttf     writes brand/wordmark.svg (+ white version)
"""
import sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

BLUE = "#17309f"
TEXT = "STREΛMLINE"
TRACKING = 0.09   # of the em, between letters


def main(font_path: str) -> None:
    font = TTFont(font_path)
    axes = {a.axisTag: a.defaultValue for a in font["fvar"].axes}
    axes["wght"] = 800
    font = instantiateVariableFont(font, axes)
    glyphs, cmap, upm = font.getGlyphSet(), font.getBestCmap(), font["head"].unitsPerEm
    cap = font["OS/2"].sCapHeight
    x, parts = 0, []
    for ch in TEXT:
        name = cmap[ord(ch)]
        pen = SVGPathPen(glyphs)
        glyphs[name].draw(TransformPen(pen, (1, 0, 0, -1, x, cap)))   # flip to SVG's y-down
        parts.append(pen.getCommands())
        x += glyphs[name].width + TRACKING * upm
    width = x - TRACKING * upm
    out = Path(__file__).resolve().parent.parent / "brand"
    out.mkdir(exist_ok=True)
    for suffix, color in (("", BLUE), ("-white", "#ffffff")):
        (out / f"wordmark{suffix}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-20 -40 {width + 40:.0f} {cap + 80}" role="img" aria-label="Streamline">'
            f'<path fill="{color}" d="{" ".join(parts)}"/></svg>\n')
    # The app icon: the first letter, white on the blue, with macOS-style rounded corners.
    name = cmap[ord("S")]
    pen = SVGPathPen(glyphs)
    scale = 560 / cap
    left = (1024 - glyphs[name].width * scale) / 2
    glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, left, 232 + 560)))
    (out / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024"><rect x="100" y="100" width="824" height="824" '
        f'rx="186" fill="{BLUE}"/><path fill="#fff" d="{pen.getCommands()}"/></svg>\n')
    print(f"wrote wordmark.svg  {width:.0f} x {cap}")


if __name__ == "__main__":
    main(sys.argv[1])
