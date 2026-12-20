"""Shared catalog logic for MerryCrate (serve.py and export_shopify.py use exactly this mapping, see CONTRACT.md).

Everything is re-read from disk on each call: nothing is cached between requests."""
import hashlib
import json
import os
import re
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(ROOT, "catalog")
FIXTURE = os.path.join(ROOT, "tests", "fixture")  # preview-only test product(s): never exported or listed
PAGE_COLUMN = "Page produit (product.metafields.custom.page)"
VENDOR = "MerryCrate"
FAQ_TITLE = "Questions fréquentes"
# Store namespace (MerryCrate is pushed as a DEMO inside a live store that has its own catalogue): every product is
# tagged STORE_TAG + "mc-<category>", collections/menus use the "mc-" prefix, so nothing collides with the host store.
STORE_TAG = "merrycrate"
PREFIX = "mc-"
ALL_COLLECTION = "mc-tous-nos-cadeaux"
ALL_COLLECTION_TITLE = "Tous nos cadeaux"
MAIN_MENU = "mc-main-menu"
FOOTER_MENU = "mc-footer"


def collection_handle(category_handle):
    """Shopify collection handle of a category (catalog/categories.json keeps the bare handle)."""
    return PREFIX + category_handle

DEFAULT_MENUS = {
    MAIN_MENU: {"title": "Menu principal", "links": [
        {"title": "Accueil", "url": "/"},
        {"title": "Nos idées cadeaux", "url": "/collections", "links": "__categories__"},
        {"title": "Contact", "url": "/pages/contact"},
    ]},
}


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_categories():
    data = read_json(os.path.join(CATALOG, "categories.json"))
    return data["categories"] if isinstance(data, dict) else data


def load_sheets(base=CATALOG):
    """All product sheets of base/products, sorted by handle. Unreadable sheets are returned as {'_error': ...}."""
    folder = os.path.join(base, "products")
    out = []
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        try:
            sheet = read_json(path)
        except Exception as e:  # a sheet being written right now, or broken JSON
            out.append({"_error": f"{name}: {e}", "_path": path, "handle": name[:-5]})
            continue
        sheet.setdefault("handle", name[:-5])
        sheet["_path"] = path
        try:
            sheet["_created"] = os.path.getctime(path)
        except OSError:
            sheet["_created"] = 0
        out.append(sheet)
    out.sort(key=lambda s: s["handle"])
    return out


def load_menus():
    """catalog/menus.json, or the built-in default when the theme agent has not written it yet."""
    path = os.path.join(CATALOG, "menus.json")
    if os.path.exists(path):
        try:
            data = read_json(path)
            return {k: v for k, v in data.items() if not k.startswith("_")}, path
        except Exception:
            pass
    return json.loads(json.dumps(DEFAULT_MENUS)), None


def expand_links(links, categories):
    """Expand "__categories__" into one child link per category (categories.json order)."""
    if links == "__categories__":
        return [{"title": c["title"], "url": f"/collections/{collection_handle(c['handle'])}", "links": []} for c in categories]
    out = []
    for link in links or []:
        if link == "__categories__":
            out.extend(expand_links("__categories__", categories))
            continue
        out.append({**link, "links": expand_links(link.get("links") or [], categories)})
    return out


def stable_id(*parts):
    """Stable numeric id (fits in a JS safe integer) derived from text."""
    h = hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:12], 16) + 10 ** 12


def product_id(handle):
    return stable_id("product", handle)


def variant_id(handle, index):
    return stable_id("variant", handle, index)


def collection_id(handle):
    return stable_id("collection", handle)


def handleize(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def body_html(sheet):
    """product.description exactly as the contract says: pitch, bullets, sections, FAQ."""
    parts = [sheet.get("pitch") or ""]
    bullets = [b for b in sheet.get("bullets") or [] if str(b).strip()]
    if bullets:
        parts.append('<ul class="mc-bullets">' + "".join(f"<li>{b}</li>" for b in bullets) + "</ul>")
    for s in sheet.get("sections") or []:
        parts.append(f"<h3>{s.get('title', '')}</h3>" + (s.get("html") or ""))
    faq = sheet.get("faq") or []
    if faq:
        parts.append(f"<h3>{FAQ_TITLE}</h3>" + "".join(f"<h4>{e.get('q', '')}</h4>" + (e.get("a") or "") for e in faq))
    return "".join(parts)


def draft_body_html(sheet):
    """Preview only: a sheet still 'a_rediger' with nothing written shows its source text instead."""
    if sheet.get("pitch") or sheet.get("bullets") or sheet.get("sections") or sheet.get("faq"):
        return body_html(sheet)
    src = sheet.get("source") or {}
    html = src.get("intro_html") or ""
    for s in src.get("sections") or []:
        html += f"<h3>{s.get('title', '')}</h3>" + (s.get("html") or "")
    return html


def tags(sheet):
    out = [f"cat:{sheet.get('category', '')}", STORE_TAG, f"{PREFIX}{sheet.get('category', '')}"]
    if (sheet.get("badge") or "").strip():
        out.append(f"badge:{sheet['badge'].strip()}")
    return out


def variants(sheet):
    """[(option1 name, [ {title, price, compare_at_price} ])] with the single-variant rule of the contract."""
    vs = sheet.get("variants") or [{"title": "Default Title", "price": 0}]
    name = (sheet.get("option_name") or "").strip()
    if len(vs) == 1 and not name:
        return "Title", [{**vs[0], "title": "Default Title"}]
    return name or "Title", vs


def cents(x):
    if x in (None, "", 0):
        return None if x in (None, "") else 0
    return int(round(float(x) * 100))


def plain_text(html):
    import html as htmllib
    return htmllib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or ""))).strip()


def page_metafield(sheet):
    """Value of the product metafield custom.page (json): the sheet's "page" object plus the per-variant extras
    {"title", "tag", "subtitle", "show_save"}. None when the sheet has no "page" (the theme then sees nil)."""
    page = sheet.get("page")
    if not isinstance(page, dict) or not page:
        return None
    _, vs = variants(sheet)
    return {**page, "variants": [{"title": v["title"], "tag": v.get("tag") or "", "subtitle": v.get("subtitle") or "", "show_save": bool(v.get("show_save"))} for v in vs]}
