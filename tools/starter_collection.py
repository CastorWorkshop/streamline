"""Build the starter art collection that ships with the app.

Only works that are in the public domain everywhere are included: the artist died more than
100 years ago, and the image file comes from Wikimedia Commons marked public domain or from
the Met's Open Access (CC0) programme. Anything with a regional or disputed status is left out.

  python tools/starter_collection.py /path/to/collections     copies the chosen files into collections/classics
"""
import json
import shutil
import sys
from pathlib import Path

PICKS = [
    ("fall-winter", "12-pieter-bruegel-the-elder-hunters-in-the-snow.jpg"),
    ("fall-winter", "04-hendrick-avercamp-winter-landscape-with-ice-skaters.jpg"),
    ("fall-winter", "05-claude-monet-the-magpie.jpg"),
    ("fall-winter", "19-caspar-david-friedrich-the-sea-of-ice.jpg"),
    ("fall-winter", "06-tom-thomson-the-red-forest.jpg"),
    ("spring-summer", "15-tom-thomson-sunset-canoe-lake.jpg"),
    ("spring-summer", "04-winslow-homer-the-gulf-stream.jpg"),
    ("spring-summer", "19-winslow-homer-breezing-up-a-fair-wind.jpg"),
    ("urban", "03-georges-seurat-a-sunday-on-la-grande-jatte.jpg"),
    ("urban", "13-georges-seurat-bathers-at-asnieres.jpg"),
    ("ligne-claire", "16-utagawa-hiroshige-sudden-shower-at-shono.jpg"),
    ("ligne-claire", "17-katsushika-hokusai-ejiri-in-suruga.jpg"),
    ("urban", "21-utagawa-hiroshige-night-snow-at-kambara.jpg"),
    ("mind-games", "09-henri-rousseau-the-sleeping-gypsy.jpg"),
    ("mind-games", "17-arnold-bocklin-isle-of-the-dead-third-version.jpg"),
    ("al-andalus", "21-vasily-vereshchagin-taj-mahal.jpg"),
]


def main(source: str) -> None:
    src = Path(source)
    out = Path(__file__).resolve().parent.parent / "collections" / "classics"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    items, kind = [], "collection"
    for n, (folder, name) in enumerate(PICKS, 1):
        manifest = json.loads((src / folder / "manifest.json").read_text())
        kind = manifest.get("type", kind)
        item = next(i for i in manifest["items"] if i["file"] == name)
        licence = item["license"].lower()
        assert licence.startswith("public domain") and "canada" not in licence and "japan" not in licence, item
        assert not item.get("ai_extended"), item
        assert "commons.wikimedia.org" in item["source"] or "metmuseum.org" in item["source"], item
        new_name = f"{n:02d}-{name.split('-', 1)[1]}"
        shutil.copy2(src / folder / name, out / new_name)
        items.append(dict(item, file=new_name))
    (out / "manifest.json").write_text(json.dumps({"name": "Classics", "type": kind, "items": items}, indent=2, ensure_ascii=False) + "\n")
    lines = ["Starter collection: sources", "",
             "Every work here is in the public domain. Image files are from Wikimedia Commons or the Met's Open Access programme.", ""]
    lines += [f"{i['title']}, {i['artist']} ({i['year']}). {i['license']}. {i['source']}" for i in items]
    (out / "CREDITS.txt").write_text("\n".join(lines) + "\n")
    print(len(items), "works,", sum(f.stat().st_size for f in out.glob("*.jpg")) // 2**20, "MB")


if __name__ == "__main__":
    main(sys.argv[1])
