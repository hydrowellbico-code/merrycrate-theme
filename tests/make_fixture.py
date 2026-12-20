"""(Re)generate the preview-only test product: tests/fixture/products/exemple-produit.json + 6 placeholder photos.

    python -I tests/make_fixture.py

Every text is an obvious French placeholder. This product is never exported, listed, searched or put in a menu:
serve.py only serves it at /products/exemple-produit (flag --fixture, on by default)."""
import json
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
HANDLE = "exemple-produit"
COLORS = [(214, 226, 236), (232, 220, 206), (214, 232, 218), (236, 214, 220), (226, 220, 238), (238, 234, 210)]


def font(size):
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def make_images():
    folder = os.path.join(HERE, "fixture", "images", HANDLE)
    os.makedirs(folder, exist_ok=True)
    f = font(150)
    for i, color in enumerate(COLORS, 1):
        im = Image.new("RGB", (1200, 1200), color)
        d = ImageDraw.Draw(im)
        text = f"Photo {i}"
        box = d.textbbox((0, 0), text, font=f)
        d.text(((1200 - (box[2] - box[0])) / 2 - box[0], (1200 - (box[3] - box[1])) / 2 - box[1]), text, font=f, fill=(90, 90, 90))
        im.save(os.path.join(folder, f"{i:02d}.png"))


SHEET = {
    "handle": HANDLE,
    "status": "pret",
    "category": "idees-malines",
    "_note": "Produit de TEST pour l'aperçu local uniquement. Jamais exporté, jamais listé. Tous les textes sont des exemples.",
    "scrub": [],
    "title": "Titre du produit (exemple)",
    "seo_title": "",
    "seo_description": "",
    "badge": "",
    "pitch": "<p>Texte d'introduction du produit (exemple).</p>",
    "bullets": ["Point fort 1", "Point fort 2", "Point fort 3"],
    "sections": [
        {"title": "Titre de l'accordéon 1", "html": "<p>Texte de l'accordéon 1.</p>"},
        {"title": "Titre de l'accordéon 2", "html": "<p>Texte de l'accordéon 2.</p>"},
    ],
    "faq": [{"q": f"Question {i} ?", "a": f"<p>Réponse {i}.</p>"} for i in (1, 2, 3)],
    "option_name": "Formule",
    "variants": [
        {"title": "Formule 1", "price": 10.0, "compare_at_price": 20.0},
        {"title": "Formule 2", "price": 20.0, "compare_at_price": 40.0, "tag": "Étiquette (exemple)", "show_save": True},
        {"title": "Formule 3", "price": 30.0, "compare_at_price": 60.0},
    ],
    "images": [{"file": f"{i:02d}.png", "source": "", "alt": f"Photo {i} (exemple)"} for i in range(1, 7)],
    "page": {
        "rating_text": "Texte de la note (exemple)",
        "steps": {"heading": "Titre de la section étapes (exemple)", "lead": "Texte d'introduction des étapes (exemple).",
                  "items": [{"title": f"Titre de l'étape {i}", "text": f"Texte de l'étape {i}"} for i in (1, 2, 3)]},
        "splits": [{"image": i + 1, "heading": f"Titre du bloc image/texte {i}", "html": f"<p>Texte du bloc image/texte {i}.</p>"}
                   for i in (1, 2)],
        "compare": {"heading": "Titre de la comparaison (exemple)", "lead": "Texte d'introduction de la comparaison (exemple).",
                    "us_label": "Nous (exemple)", "them_label": "Les autres (exemple)",
                    "rows": [{"label": f"Ligne de comparaison {i}", "us": True, "them": i == 4} for i in (1, 2, 3, 4)]},
        "marquee": "Texte de la bande défilante",
    },
}


def main():
    make_images()
    folder = os.path.join(HERE, "fixture", "products")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{HANDLE}.json"), "w", encoding="utf-8") as f:
        json.dump(SHEET, f, ensure_ascii=False, indent=2)
    print("fixture écrite :", folder)


if __name__ == "__main__":
    main()
