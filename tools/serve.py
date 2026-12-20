"""MerryCrate local preview: renders theme/ with python-liquid and the catalog/ data, on every request.

    python -I tools/serve.py [--port 3320] [--theme <dir>]

Nothing is sent anywhere: the catalog, the theme and the cart (cookie mc_cart) all stay on this machine.
Routes, objects and filters follow CONTRACT.md. Extra context variables for the theme:
  contact_posted / customer_posted  true after a /contact POST redirect (?contact_posted=true / ?customer_posted=true)
  form.posted_successfully?         inside {% form 'contact' %} / {% form 'customer' %}, same flags
  mc_preview                        always true in this preview (never set on Shopify)
"""
import argparse
import base64
import email.parser
import email.policy
import hashlib
import html as htmllib
import io
import json
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
import unicodedata
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mc_catalog as cat  # noqa: E402

from liquid import Environment  # noqa: E402
from liquid.loader import BaseLoader, TemplateSource  # noqa: E402
from liquid.exceptions import TemplateNotFoundError  # noqa: E402
from liquid.filter import with_context  # noqa: E402


def _patch_loop_keywords():
    """Shopify lets `limit`, `offset`, `cols` and `reversed` be ordinary variable / argument names
    ({% render 'x', limit: 4 %}, {{ limit | default: 4 }}). python-liquid 2.3.4 always lexes them as for-loop
    keywords. Keep them as keywords only inside a loop expression (after `in`), like Shopify."""
    import liquid.stream
    import liquid.builtin.output
    import liquid.builtin.expressions as exprs
    from liquid.token import Token, TOKEN_WORD, TOKEN_IN, TOKEN_COLON, TOKEN_ASSIGN, TOKEN_DOT, TOKEN_PIPE
    original = exprs.tokenize
    loop_words = {"limit", "offset", "cols", "reversed"}

    def tokenize(source, parent_token):
        toks = list(original(source, parent_token))
        seen_in = False
        for i, t in enumerate(toks):
            if t.kind == TOKEN_IN:
                seen_in = True
            elif t.kind in loop_words:
                nxt = toks[i + 1].kind if i + 1 < len(toks) else None
                is_keyword = seen_in and (nxt in (TOKEN_COLON, TOKEN_ASSIGN) if t.kind != "reversed" else
                                          nxt not in (TOKEN_DOT, TOKEN_PIPE, TOKEN_COLON) and toks[i - 1].kind not in (TOKEN_COLON,))
                if not is_keyword:
                    t = Token(TOKEN_WORD, t.value, t.start_index, t.source)
            yield t

    liquid.stream.tokenize = tokenize
    liquid.builtin.output.tokenize = tokenize


_patch_loop_keywords()

ROOT = cat.ROOT
THEME =os.path.join(ROOT, "theme")
FILES = os.path.join(ROOT, "theme-files")
CACHE = os.path.join(ROOT, ".cache")
PORT = 3320
ORIGIN = f"http://localhost:{PORT}"
NNBSP = " "

for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/woff", ".woff")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("image/webp", ".webp")


# =====================================================================================================
# Drops: dict subclasses (python-liquid resolves paths with obj[key]); to_json() gives Shopify JSON shapes
# =====================================================================================================

class Drop(dict):
    def to_json(self, seen):
        return {k: to_jsonable(v, seen) for k, v in self.items() if not str(k).startswith("_")}


class Img(Drop):
    def __str__(self):
        return self.get("src") or ""

    def to_json(self, seen):
        return self.get("src")


class Template(Drop):
    def __str__(self):
        return self["name"] + (f".{self['suffix']}" if self.get("suffix") else "")


class Product(Drop):
    def to_json(self, seen):
        return product_json(self)


class Variant(Drop):
    def to_json(self, seen):
        return variant_json(self)


class Collection(Drop):
    def to_json(self, seen):
        return {"id": self["id"], "handle": self["handle"], "title": self["title"], "description": self["description"],
                "url": self["url"], "products_count": self["products_count"], "image": None}


class Collections(list):
    """Iterates the category collections; collections['handle'] / collections.all look up by handle (None if unknown)."""

    def __init__(self, items, by_handle):
        super().__init__(items)
        self.by_handle = by_handle

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return list.__getitem__(self, key)
        if key == "size":
            return len(self)
        if key == "first":
            return list.__getitem__(self, 0) if len(self) else None
        if key == "last":
            return list.__getitem__(self, -1) if len(self) else None
        if isinstance(key, Collection):
            return key
        return self.by_handle.get(key) if isinstance(key, str) else None


class Lookup(dict):
    """all_products / pages style map: unknown keys give nil."""

    def __missing__(self, key):
        return None


def to_jsonable(v, seen=None):
    seen = seen if seen is not None else set()
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if id(v) in seen:
        return None
    seen = seen | {id(v)}
    if isinstance(v, Drop):
        return v.to_json(seen)
    if isinstance(v, dict):
        return {str(k): to_jsonable(x, seen) for k, x in v.items() if not str(k).startswith("_")}
    if isinstance(v, (list, tuple)):
        return [to_jsonable(x, seen) for x in v]
    if v.__class__.__name__.endswith("Undefined"):
        return None
    return str(v)


def json_filter(v):
    s = json.dumps(to_jsonable(v), ensure_ascii=False)
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


# =====================================================================================================
# Images
# =====================================================================================================

_dims = {}
_dims_lock = threading.Lock()


def image_dims(path):
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return None, None
    key = (path, mt)
    with _dims_lock:
        if key in _dims:
            return _dims[key]
    try:
        from PIL import Image
        with Image.open(path) as im:
            wh = im.size
    except Exception:
        wh = (None, None)
    with _dims_lock:
        _dims[key] = wh
    return wh


def make_img(src, path, alt, **extra):
    w, h = image_dims(path) if path else (None, None)
    return Img(src=src, url=src, alt=alt, width=w, height=h, aspect_ratio=round(w / h, 4) if w and h else 1.0,
               media_type="image", **extra)


def settings_image(value):
    if not isinstance(value, str) or not value:
        return None
    name = value.split("/")[-1] if value.startswith("shopify://") else value
    path = os.path.join(FILES, name)
    img = make_img(f"/files/{quote(name)}", path if os.path.exists(path) else None, "")
    img["id"] = cat.stable_id("file", name)
    return img


def image_url(img, width=None, height=None, crop=None, format=None, pad_color=None):  # noqa: A002
    if isinstance(img, (Product,)):
        img = img.get("featured_image")
    elif isinstance(img, Variant):
        img = img.get("featured_image") or (img.get("_product") or {}).get("featured_image")
    if img is None or img.__class__.__name__.endswith("Undefined"):
        return ""
    src = img.get("src") if isinstance(img, dict) else str(img)
    if not src:
        return ""
    src = src.split("?")[0]
    q = {}
    if width:
        q["width"] = int(float(width))
    if height:
        q["height"] = int(float(height))
    if crop:
        q["crop"] = crop
    if format:
        q["format"] = format
    return src + ("?" + urlencode(q) if q else "")


def resized(path, cache_key, width, height, crop, fmt):
    """Resize with PIL (never upscale), cached in .cache/images. Returns (bytes, content_type)."""
    from PIL import Image
    ext = os.path.splitext(path)[1].lower()
    out_fmt = {"jpg": "JPEG", "pjpg": "JPEG", "webp": "WEBP", "png": "PNG"}.get((fmt or "").lower()) or \
        {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP", ".gif": "PNG"}.get(ext, "PNG")
    out_ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[out_fmt]
    mt = int(os.path.getmtime(path))
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{cache_key}__w{width}_h{height}_c{crop}_{mt}") + out_ext
    folder = os.path.join(CACHE, "images")
    dest = os.path.join(folder, name)
    ctype = mimetypes.guess_type("x" + out_ext)[0]
    if os.path.exists(dest):
        with open(dest, "rb") as f:
            return f.read(), ctype
    with Image.open(path) as im:
        im.load()
        W, H = im.size
        if width and height and crop:
            target = width / height
            if W / H > target:  # too wide: cut the sides
                nw = int(H * target)
                left = {"left": 0, "right": W - nw}.get(crop, (W - nw) // 2)
                im = im.crop((left, 0, left + nw, H))
            else:
                nh = int(W / target)
                top = {"top": 0, "bottom": H - nh}.get(crop, (H - nh) // 2)
                im = im.crop((0, top, W, top + nh))
            W, H = im.size
            scale = min(1.0, width / W)
        else:
            scale = min(1.0, (width / W) if width else 1.0, (height / H) if height else 1.0)
        if scale < 1.0:
            im = im.resize((max(1, round(W * scale)), max(1, round(H * scale))), Image.LANCZOS)
        if out_fmt == "JPEG" and im.mode not in ("RGB", "L"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.convert("RGBA").split()[-1])
            im = bg
        buf = io.BytesIO()
        im.save(buf, out_fmt, **({"quality": 85} if out_fmt in ("JPEG", "WEBP") else {}))
    data = buf.getvalue()
    os.makedirs(folder, exist_ok=True)
    tmp = dest + f".{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return data, ctype


# =====================================================================================================
# Money and other filters
# =====================================================================================================

def _cents(v):
    if v is None or v.__class__.__name__.endswith("Undefined") or v == "":
        return 0
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return 0


def _is_nil(v):
    return v is None or v == "" or v.__class__.__name__.endswith("Undefined")


def money(v):
    if _is_nil(v):
        return ""  # Shopify: nil | money -> empty
    c = _cents(v)
    sign = "-" if c < 0 else ""
    c = abs(c)
    return f"{sign}${c // 100:,}.{c % 100:02d}"


def money_without_trailing_zeros(v):
    if _is_nil(v):
        return ""
    c = _cents(v)
    if c % 100 == 0:
        sign = "-" if c < 0 else ""
        return f"{sign}${abs(c) // 100:,}"
    return money(c)


def handle_filter(s):
    return cat.handleize(s)


def stylesheet_tag(url, media="all"):
    return f'<link href="{url}" rel="stylesheet" type="text/css" media="{media}" />'


def script_tag(url):
    return f'<script src="{url}" type="text/javascript"></script>'


# =====================================================================================================
# Store model: products, collections, menus (rebuilt on every request)
# =====================================================================================================

def sort_key_text(s):
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()


def product_metafields(sheet):
    """product.metafields.custom.page = {value: <page JSON>, type: 'json'} (truthy), or nil when the sheet has no page."""
    value = cat.page_metafield(sheet)
    page = Drop(value=value, type="json", namespace="custom", key="page") if value is not None else None
    return Drop(custom=Drop(page=page))


class Store:
    def __init__(self, fixture=False):
        self.categories = cat.load_categories()
        self.cat_by_handle = {c["handle"]: c for c in self.categories}
        sheets = cat.load_sheets()
        self.sheets = [s for s in sheets if "_error" not in s]
        self.broken = [s["_error"] for s in sheets if "_error" in s]
        self.products = [self.build_product(s) for s in self.sheets]
        self.product_by_handle = {p["handle"]: p for p in self.products}
        # preview-only test product(s) (tests/fixture): served at /products/<handle> only, never listed anywhere
        self.fixtures = {}
        if fixture:
            for s in cat.load_sheets(cat.FIXTURE):
                if "_error" not in s and s["handle"] not in self.product_by_handle:
                    fp = self.build_product(s, base=cat.FIXTURE)
                    fp["collections"] = []
                    self.fixtures[fp["handle"]] = fp
        self.variant_by_id = {v["id"]: v for p in self.products + list(self.fixtures.values()) for v in p["variants"]}
        self.collections_list = []
        by_handle = {}
        for c in self.categories:
            prods = [p for p in self.products if p["_category"] == c["handle"]]
            col = self.build_collection(cat.collection_handle(c["handle"]), c["title"], c.get("tagline", ""), prods, c.get("icon", ""))
            self.collections_list.append(col)
            by_handle[col["handle"]] = col
        for p in self.products:
            col = by_handle.get(cat.collection_handle(p["_category"]))
            p["collections"] = [col] if col else []
        self.all = self.build_collection("all", "Produits", "", list(self.products), "")
        by_handle["all"] = self.all
        # same as the store: smart collection "tag merrycrate" (theme default for "all products" sections)
        by_handle[cat.ALL_COLLECTION] = self.build_collection(cat.ALL_COLLECTION, cat.ALL_COLLECTION_TITLE, "", list(self.products), "gift")
        self.collection_by_handle = by_handle
        self.menus, self.menus_path = cat.load_menus()

    # ---------- products ----------
    def build_product(self, s, base=cat.CATALOG):
        h = s["handle"]
        c = self.cat_by_handle.get(s.get("category"))
        option_name, vs = cat.variants(s)
        pid = cat.product_id(h)
        title = s.get("title") or s.get("source", {}).get("title") or h
        images = []
        for i, im in enumerate(s.get("images") or [], 1):
            path = os.path.join(base, "images", h, im["file"])
            img = make_img(f"/images/{quote(h)}/{quote(im['file'])}", path, im.get("alt") or title,
                           id=cat.stable_id("image", h, im["file"]), position=i, product_id=pid, variant_ids=[])
            img["preview_image"] = Img(img)
            images.append(img)
        description = cat.body_html(s) if s.get("status") == "pret" else cat.draft_body_html(s)
        p = Product(
            id=pid, handle=h, title=title, url=f"/products/{h}", type=c["type"] if c else "", vendor=cat.VENDOR,
            tags=cat.tags(s), description=description, content=description, images=images, media=images,
            featured_image=images[0] if images else None, featured_media=images[0] if images else None,
            available=True, metafields=product_metafields(s), template_suffix=None, options=[option_name],
            created_at=time.strftime("%Y-%m-%dT%H:%M:%S+01:00", time.localtime(s.get("_created", 0))),
            published_at=time.strftime("%Y-%m-%dT%H:%M:%S+01:00", time.localtime(s.get("_created", 0))),
            _category=s.get("category"), _sheet=s, _created=s.get("_created", 0), _status=s.get("status"),
            _seo_title=s.get("seo_title") or "", _seo_description=s.get("seo_description") or "",
        )
        variants = []
        for i, v in enumerate(vs):
            price = cat.cents(v.get("price")) or 0
            compare = cat.cents(v.get("compare_at_price")) or None
            vid = cat.variant_id(h, i)
            variants.append(Variant(
                id=vid, title=v["title"], option1=v["title"], option2=None, option3=None, options=[v["title"]],
                price=price, compare_at_price=compare, available=True, sku="", barcode=None, weight=0,
                requires_shipping=True, taxable=True, inventory_policy="continue", inventory_management=None,
                inventory_quantity=0, image=None, featured_image=None, featured_media=None,
                url=f"/products/{h}?variant={vid}", name=title if v["title"] == "Default Title" else f"{title} - {v['title']}",
                public_title=None if v["title"] == "Default Title" else v["title"], product=p, _product=p, metafields=Drop(),
            ))
        p["variants"] = variants
        p["has_only_default_variant"] = len(variants) == 1 and variants[0]["title"] == "Default Title"
        prices = [v["price"] for v in variants]
        compares = [v["compare_at_price"] for v in variants if v["compare_at_price"]]
        cheapest = min(variants, key=lambda v: v["price"])
        p.update(price=min(prices), price_min=min(prices), price_max=max(prices), price_varies=min(prices) != max(prices),
                 compare_at_price=cheapest["compare_at_price"] or (min(compares) if compares else None),
                 compare_at_price_min=min(compares) if compares else 0, compare_at_price_max=max(compares) if compares else 0,
                 compare_at_price_varies=len(set(compares)) > 1,
                 first_available_variant=variants[0])
        self.select_variant(p, variants[0], explicit=False)
        return p

    @staticmethod
    def select_variant(p, v, explicit):
        p["selected_variant"] = v if explicit else None
        p["selected_or_first_available_variant"] = v
        values = []
        for x in p["variants"]:
            if x["option1"] not in values:
                values.append(x["option1"])
        p["options_with_values"] = [Drop(name=p["options"][0], position=1, values=values, selected_value=v["option1"])]
        p["options_by_name"] = {p["options"][0]: p["options_with_values"][0]}

    def product_copy(self, p, variant_param=None):
        q = Product(p)
        v = None
        if variant_param:
            try:
                v = next((x for x in q["variants"] if str(x["id"]) == str(int(variant_param))), None)
            except ValueError:
                v = None
        self.select_variant(q, v or q["variants"][0], explicit=bool(v))
        return q

    # ---------- collections ----------
    def build_collection(self, handle, title, description, products, icon):
        col = Collection(
            id=cat.collection_id(handle), handle=handle, title=title, url=f"/collections/{handle}", description=description,
            products=products, products_count=len(products), all_products_count=len(products), image=None,
            featured_image=products[0]["featured_image"] if products else None,
            metafields=Drop(custom=Drop(icon=icon or None)), sort_by="manual", default_sort_by="manual",
            sort_options=SORT_OPTIONS, template_suffix=None, filters=[], current_type=None, current_vendor=None,
            all_types=sorted({p["type"] for p in products if p["type"]}), all_vendors=[cat.VENDOR] if products else [],
            all_tags=sorted({t for p in products for t in p["tags"]}), tags=sorted({t for p in products for t in p["tags"]}),
        )
        return col

    def collections_drop(self):
        return Collections(self.collections_list, self.collection_by_handle)

    # ---------- menus ----------
    def linklists(self, path):
        out = Lookup()
        for handle, menu in self.menus.items():
            if not isinstance(menu, dict):
                continue
            links = [self.build_link(l, path) for l in cat.expand_links(menu.get("links") or [], self.categories)]
            out[handle] = Drop(handle=handle, title=menu.get("title", handle), links=links,
                               levels=max([l["levels"] + 1 for l in links] or [0]))
        return out

    def build_link(self, link, path):
        url = link.get("url") or "#"
        children = [self.build_link(c, path) for c in link.get("links") or []]
        obj, typ = None, "http_link"
        u = urlsplit(url).path
        m = re.match(r"^/collections/([^/?#]+)/?$", u)
        if u == "/":
            typ = "frontpage_link"
        elif u in ("/collections/all",):
            typ, obj = "catalog_link", self.all
        elif m:
            typ, obj = "collection_link", self.collection_by_handle.get(unquote(m.group(1)))
        elif u == "/collections":
            typ = "collections_link"
        elif u.startswith("/products/"):
            typ, obj = "product_link", self.product_by_handle.get(unquote(u.split("/")[2]))
        elif u.startswith("/pages/"):
            typ = "page_link"
        elif u.startswith("/blogs/"):
            typ = "blog_link"
        elif u.startswith("/search"):
            typ = "search_link"
        elif u.startswith("/policies/"):
            typ = "policy_link"
        current = (u.rstrip("/") or "/") == (path.rstrip("/") or "/")
        active = current or (u not in ("/", "#", "") and path.startswith(u.rstrip("/") + "/"))
        if u == "/collections" and path.startswith("/collections"):
            active = True
        return Drop(title=link.get("title", ""), url=url, links=children, object=obj, type=typ, handle=cat.handleize(link.get("title", "")),
                    active=active, current=current, child_active=any(c["active"] or c["child_active"] for c in children),
                    child_current=any(c["current"] or c["child_current"] for c in children),
                    levels=max([c["levels"] + 1 for c in children] or [0]))


SORT_OPTIONS = [Drop(name=n, value=v) for v, n in [
    ("manual", "En vedette"), ("best-selling", "Meilleures ventes"), ("title-ascending", "Ordre alphabétique, de A à Z"),
    ("title-descending", "Ordre alphabétique, de Z à A"), ("price-ascending", "Prix : faible à élevé"),
    ("price-descending", "Prix : élevé à faible"), ("created-ascending", "Date : anciens à récents"),
    ("created-descending", "Date : récents à anciens")]]


def sort_products(products, sort_by):
    ps = list(products)
    if sort_by == "title-ascending":
        ps.sort(key=lambda p: sort_key_text(p["title"]))
    elif sort_by == "title-descending":
        ps.sort(key=lambda p: sort_key_text(p["title"]), reverse=True)
    elif sort_by == "price-ascending":
        ps.sort(key=lambda p: p["price"])
    elif sort_by == "price-descending":
        ps.sort(key=lambda p: -p["price"])
    elif sort_by == "created-descending":
        ps.sort(key=lambda p: -p["_created"])
    elif sort_by == "created-ascending":
        ps.sort(key=lambda p: p["_created"])
    return ps  # manual / best-selling = handle order


def search_products(store, q):
    words = [w for w in re.split(r"\s+", sort_key_text(q).strip()) if w]
    if not words:
        return []
    out = []
    for p in store.products:
        hay = sort_key_text(" ".join([p["title"], cat.plain_text(p["description"]), p["type"], " ".join(p["tags"])]))
        if all(w in hay for w in words):
            out.append(Product(p, object_type="product"))
    return out


# =====================================================================================================
# JSON shapes (Shopify AJAX API)
# =====================================================================================================

def variant_json(v):
    p = v["_product"]
    return {"id": v["id"], "title": v["title"], "option1": v["option1"], "option2": None, "option3": None, "sku": "",
            "requires_shipping": True, "taxable": True, "featured_image": None, "available": True, "name": v["name"],
            "public_title": v["public_title"], "options": [v["option1"]], "price": v["price"], "weight": 0,
            "compare_at_price": v["compare_at_price"], "inventory_management": None, "barcode": None,
            "product_id": p["id"]}


def product_json(p):
    imgs = p["images"]
    return {"id": p["id"], "title": p["title"], "handle": p["handle"], "description": p["description"],
            "published_at": p["published_at"], "created_at": p["created_at"], "vendor": p["vendor"], "type": p["type"],
            "tags": p["tags"], "price": p["price"], "price_min": p["price_min"], "price_max": p["price_max"],
            "available": True, "price_varies": p["price_varies"], "compare_at_price": p["compare_at_price"],
            "compare_at_price_min": p["compare_at_price_min"], "compare_at_price_max": p["compare_at_price_max"],
            "compare_at_price_varies": p["compare_at_price_varies"], "variants": [variant_json(v) for v in p["variants"]],
            "images": [i["src"] for i in imgs], "featured_image": imgs[0]["src"] if imgs else None,
            "options": [{"name": o["name"], "position": 1, "values": o["values"]} for o in p["options_with_values"]],
            "url": p["url"], "has_only_default_variant": p["has_only_default_variant"],
            "media": [{"id": i["id"], "alt": i["alt"], "position": i["position"], "media_type": "image", "aspect_ratio": i["aspect_ratio"],
                       "height": i["height"], "width": i["width"], "src": i["src"],
                       "preview_image": {"aspect_ratio": i["aspect_ratio"], "height": i["height"], "width": i["width"], "src": i["src"]}}
                      for i in imgs]}


# =====================================================================================================
# Cart (cookie mc_cart = base64url JSON [[variant_id, quantity], ...])
# =====================================================================================================

def line_key(vid):
    return f"{vid}:{hashlib.md5(str(vid).encode()).hexdigest()}"


def read_cart_cookie(cookie_header):
    c = SimpleCookie()
    try:
        c.load(cookie_header or "")
    except Exception:
        return []
    if "mc_cart" not in c:
        return []
    try:
        raw = c["mc_cart"].value
        lines = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode())
        return [[int(v), int(q)] for v, q in lines if int(q) > 0]
    except Exception:
        return []


def cart_cookie(lines):
    raw = base64.urlsafe_b64encode(json.dumps(lines, separators=(",", ":")).encode()).decode().rstrip("=")
    return f"mc_cart={raw}; Path=/; SameSite=Lax; Max-Age=2592000"


def build_cart(store, lines):
    items = []
    for vid, qty in lines:
        v = store.variant_by_id.get(vid)
        if not v or qty <= 0:
            continue
        p = v["_product"]
        img = p["featured_image"]
        idx = len(items) + 1
        default = v["title"] == "Default Title"
        items.append(Drop(
            key=line_key(vid), id=vid, variant_id=vid, product_id=p["id"], quantity=qty, product=p, variant=v,
            title=p["title"] if default else f"{p['title']} - {v['title']}", product_title=p["title"],
            variant_title=None if default else v["title"], url=f"/products/{p['handle']}?variant={vid}", handle=p["handle"],
            image=img, featured_image=img, price=v["price"], original_price=v["price"], final_price=v["price"],
            discounted_price=v["price"], line_price=v["price"] * qty, original_line_price=v["price"] * qty,
            final_line_price=v["price"] * qty, total_discount=0, discounts=[], line_level_discount_allocations=[],
            line_level_total_discount=0, properties=Drop(), sku="", vendor=p["vendor"], product_type=p["type"],
            requires_shipping=True, taxable=True, gift_card=False, compare_at_price=v["compare_at_price"],
            options_with_values=[Drop(name=p["options"][0], value=v["option1"])] if not default else [],
            product_has_only_default_variant=p["has_only_default_variant"],
            url_to_remove=f"/cart/change?line={idx}&quantity=0", line=idx,
        ))
    total = sum(i["final_line_price"] for i in items)
    return Drop(items=items, item_count=sum(i["quantity"] for i in items), total_price=total, original_total_price=total,
                items_subtotal_price=total, total_discount=0, total_weight=0, currency=Drop(iso_code="USD", symbol="$"),
                note=None, attributes=Drop(), requires_shipping=bool(items), cart_level_discount_applications=[],
                discount_applications=[], token="mc-preview", empty=not items, **{"empty?": not items})


def item_json(i):
    p, v, img = i["product"], i["variant"], i["image"]
    return {"id": i["id"], "properties": {}, "quantity": i["quantity"], "variant_id": i["variant_id"], "key": i["key"],
            "title": i["title"], "price": i["price"], "original_price": i["original_price"], "discounted_price": i["price"],
            "line_price": i["line_price"], "original_line_price": i["original_line_price"], "total_discount": 0, "discounts": [],
            "sku": "", "grams": 0, "vendor": i["vendor"], "taxable": True, "product_id": p["id"],
            "product_has_only_default_variant": p["has_only_default_variant"], "gift_card": False,
            "final_price": i["final_price"], "final_line_price": i["final_line_price"], "url": i["url"],
            "featured_image": {"aspect_ratio": img["aspect_ratio"], "alt": img["alt"], "height": img["height"], "url": img["src"],
                               "width": img["width"]} if img else None,
            "image": img["src"] if img else None, "handle": i["handle"], "requires_shipping": True, "product_type": i["product_type"],
            "product_title": i["product_title"], "product_description": cat.plain_text(p["description"])[:300],
            "variant_title": i["variant_title"], "variant_options": [v["option1"]],
            "options_with_values": [{"name": o["name"], "value": o["value"]} for o in i["options_with_values"]],
            "compare_at_price": v["compare_at_price"], "line_level_discount_allocations": [], "line_level_total_discount": 0}


def cart_json(cart):
    return {"token": cart["token"], "note": None, "attributes": {}, "original_total_price": cart["original_total_price"],
            "total_price": cart["total_price"], "total_discount": 0, "total_weight": 0, "item_count": cart["item_count"],
            "items": [item_json(i) for i in cart["items"]], "requires_shipping": cart["requires_shipping"], "currency": "USD",
            "items_subtotal_price": cart["items_subtotal_price"], "cart_level_discount_applications": []}


# =====================================================================================================
# Theme files and Shopify-only tag pre-processing
# =====================================================================================================

SCHEMA_RX = re.compile(r"{%-?\s*schema\s*-?%}([\s\S]*?){%-?\s*endschema\s*-?%}")


def strip_json_comments(text):
    return re.sub(r"^\s*/\*[\s\S]*?\*/", "", text)


def read_theme_json(theme, rel):
    with open(os.path.join(theme, *rel.split("/")), encoding="utf-8") as f:
        return json.loads(strip_json_comments(f.read()))


def split_args(s):
    """Split 'a, b: "x, y", c: d' on top-level commas."""
    out, cur, q = [], "", None
    for ch in s:
        if q:
            cur += ch
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
            cur += ch
        elif ch == ",":
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def attr_value(expr):
    expr = expr.strip()
    m = re.fullmatch(r"'([^']*)'|\"([^\"]*)\"", expr)
    if m:
        return htmllib.escape(m.group(1) if m.group(1) is not None else m.group(2), quote=True)
    return "{{ " + expr + " | escape }}"


def form_tag(m):
    dash_l, args, dash_r = m.group(1), m.group(2), m.group(3)
    parts = split_args(args)
    ftype = parts[0].strip("'\"") if parts else ""
    attrs, obj, return_to = {}, None, None
    for p in parts[1:]:
        km = re.match(r"^([\w-]+)\s*:\s*([\s\S]+)$", p)
        if km:
            if km.group(1) == "return_to":
                return_to = km.group(2)
            else:
                attrs[km.group(1)] = km.group(2)
        else:
            obj = p
    if ftype == "product":
        action, default_id, default_class = "/cart/add", "product_form_{{ " + (obj or "product") + ".id }}", "shopify-product-form"
        extra = ' enctype="multipart/form-data"'
    elif ftype in ("contact", "customer"):
        action, default_id, default_class, extra = "/contact", ftype + "_form", "contact-form", ""
    else:
        action, default_id, default_class, extra = f"/{ftype}", ftype + "_form", ftype, ""
    fid = attr_value(attrs.pop("id")) if "id" in attrs else default_id
    fclass = attr_value(attrs.pop("class")) if "class" in attrs else default_class
    if ftype in ("contact", "customer"):
        action = "/contact#" + fid
    rest = "".join(f' {k}="{attr_value(v)}"' for k, v in attrs.items())
    html = (f'<form method="post" action="{action}" id="{fid}" accept-charset="UTF-8" class="{fclass}"{extra}{rest}>'
            f'<input type="hidden" name="form_type" value="{ftype}" /><input type="hidden" name="utf8" value="✓" />')
    if return_to:
        html += f'<input type="hidden" name="return_to" value="{attr_value(return_to)}" />'
    return "{%" + dash_l + " assign form = __mc_forms['" + ftype + "'] " + dash_r + "%}" + html


def paginate_tag(m):
    dash_l, expr, per, dash_r = m.group(1), m.group(2).strip(), m.group(3).strip(), m.group(4)
    pm = re.fullmatch(r"([\s\S]+)\.(\w+)", expr)
    if pm:
        return "{%" + dash_l + f" assign paginate = {pm.group(1)} | mc_paginate: '{pm.group(2)}', {per} " + dash_r + "%}"
    return ("{%" + dash_l + f" assign paginate = {expr} | mc_paginate: '', {per} %}}" +
            "{% assign " + expr + " = paginate.__items " + dash_r + "%}")


def prep(src, is_section=False):
    """Shopify-only tags -> plain Liquid/HTML that python-liquid understands (see CONTRACT.md)."""
    src = SCHEMA_RX.sub("", src)
    src = re.sub(r"{%-?\s*stylesheet\s*-?%}([\s\S]*?){%-?\s*endstylesheet\s*-?%}", r"<style>{% raw %}\1{% endraw %}</style>", src)
    src = re.sub(r"{%-?\s*javascript\s*-?%}([\s\S]*?){%-?\s*endjavascript\s*-?%}", r"<script>{% raw %}\1{% endraw %}</script>", src)
    src = re.sub(r"{%(-?)\s*form\s+([\s\S]*?)\s*(-?)%}", form_tag, src)
    src = re.sub(r"{%-?\s*endform\s*-?%}", "</form>", src)
    src = re.sub(r"{%(-?)\s*paginate\s+([\s\S]+?)\s+by\s+([^,%]+?)(?:\s*,\s*window_size:\s*[^%]+?)?\s*(-?)%}", paginate_tag, src)
    src = re.sub(r"{%-?\s*endpaginate\s*-?%}", "", src)
    src = re.sub(r"{%-?\s*section\s+['\"]([^'\"]+)['\"]\s*-?%}", r"{{ __mc_static_sections['\1'] }}", src)
    if is_section:
        src = "{%- assign section = __mc_section -%}" + src
    return src


class ThemeLoader(BaseLoader):
    """sections/x.liquid, layout/x.liquid, templates/x.liquid by path; any other name = snippets/<name>.liquid."""

    def __init__(self, theme):
        self.theme = theme
        self.sources = {}  # prepared source text -> theme-relative file name (to name the file in error pages)

    def get_source(self, env, template_name, *, context=None, **kwargs):
        name = str(template_name)
        rel = name if re.match(r"^(sections|layout|templates|snippets|assets)/", name) else f"snippets/{name}.liquid"
        path = os.path.join(self.theme, *rel.split("/"))
        if not os.path.exists(path):
            raise TemplateNotFoundError(f"{rel} (introuvable dans {self.theme})")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        text = prep(src, is_section=rel.startswith("sections/"))
        self.sources[text] = rel
        return TemplateSource(text, path, None)


def schema_of(theme, stype):
    path = os.path.join(theme, "sections", f"{stype}.liquid")
    with open(path, encoding="utf-8") as f:
        m = SCHEMA_RX.search(f.read())
    return json.loads(m.group(1)) if m else {}


# =====================================================================================================
# Rendering
# =====================================================================================================

class Renderer:
    def __init__(self, theme, store, page_num, query_path, query):
        self.theme = theme
        self.store = store
        self.page_num = page_num
        self.query_path = query_path
        self.query = query
        self.loader = ThemeLoader(theme)
        self.env = Environment(loader=self.loader, strict_filters=True)
        f = self.env.filters
        f["image_url"] = image_url
        f["money"] = money
        f["money_without_trailing_zeros"] = money_without_trailing_zeros
        f["money_with_currency"] = lambda v: money(v) + " USD"
        f["money_without_currency"] = lambda v: money(v).replace("$", "")
        f["asset_url"] = lambda name: f"/assets/{name}"
        f["file_url"] = lambda name: f"/files/{name}"
        f["stylesheet_tag"] = stylesheet_tag
        f["script_tag"] = script_tag
        f["json"] = json_filter
        f["handle"] = handle_filter
        f["handleize"] = handle_filter
        f["mc_paginate"] = self.paginate_filter

    # ---------- paginate ----------
    def page_url(self, n):
        q = {k: v for k, v in self.query.items() if k != "page"}
        if n > 1:
            q["page"] = n
        qs = urlencode(q, doseq=True)
        return self.query_path + ("?" + qs if qs else "")

    def paginate_filter(self, obj, key, per_page):
        try:
            per = max(1, int(float(per_page)))
        except (TypeError, ValueError):
            per = 12
        if key:
            if not isinstance(obj, dict):
                full = []
            else:
                full_key = f"__mc_full_{key}"
                if full_key not in obj:
                    obj[full_key] = list(obj.get(key) or [])
                full = obj[full_key]
        else:
            full = list(obj or [])
        pages = max(1, -(-len(full) // per))
        cur = max(1, self.page_num)
        offset = (cur - 1) * per
        items = full[offset:offset + per]
        if key and isinstance(obj, dict):
            obj[key] = items
        elif isinstance(obj, Collections):
            items = Collections(items, obj.by_handle)
        parts = []
        last = 0
        for n in range(1, pages + 1):
            if n in (1, pages) or abs(n - cur) <= 2:
                if last and n - last > 1:
                    parts.append(Drop(title="…", url=None, is_link=False))
                parts.append(Drop(title=str(n), url=self.page_url(n), is_link=n != cur))
                last = n
        return Drop(current_page=cur, current_offset=offset, items=len(full), page_size=per, pages=pages, parts=parts,
                    previous=Drop(title="« Précédent", url=self.page_url(cur - 1), is_link=True) if cur > 1 else None,
                    next=Drop(title="Suivant »", url=self.page_url(cur + 1), is_link=True) if cur < pages else None,
                    **{"__items": items})

    # ---------- settings ----------
    def resolve_setting(self, stype, value):
        s = self.store
        if stype == "image_picker":
            return settings_image(value)
        if stype == "collection":
            return s.collection_by_handle.get(value) if value else None
        if stype == "product":
            return s.product_by_handle.get(value) if value else None
        if stype == "collection_list":
            return [s.collection_by_handle[h] for h in value or [] if h in s.collection_by_handle]
        if stype == "product_list":
            return [s.product_by_handle[h] for h in value or [] if h in s.product_by_handle]
        if stype == "link_list":
            return self.ctx["linklists"].get(value) if value else None
        if stype == "url" and value == "":
            return None
        return value

    def resolve_settings(self, schema_settings, values):
        out = Drop()
        types = {}
        for st in schema_settings or []:
            if "id" in st:
                types[st["id"]] = st.get("type")
                out[st["id"]] = st.get("default")
        out.update(values or {})
        for k, v in list(out.items()):
            out[k] = self.resolve_setting(types.get(k), v)
        return out

    def theme_settings(self):
        try:
            schema = read_theme_json(self.theme, "config/settings_schema.json")
        except FileNotFoundError:
            schema = []
        defs = [st for group in schema for st in group.get("settings", [])]
        try:
            data = read_theme_json(self.theme, "config/settings_data.json")
        except FileNotFoundError:
            data = {}
        current = data.get("current", {})
        if isinstance(current, str):
            current = (data.get("presets") or {}).get(current, {})
        values = {k: v for k, v in current.items() if k not in ("sections", "content_for_index", "blocks")}
        return self.resolve_settings(defs, values), current.get("sections", {}) or {}

    # ---------- sections ----------
    def render_section(self, stype, data, sid):
        schema = schema_of(self.theme, stype)
        settings = self.resolve_settings(schema.get("settings"), data.get("settings"))
        block_schemas = {b.get("type"): b for b in schema.get("blocks", [])}
        blocks = []
        bdata = data.get("blocks") or {}
        for key in data.get("block_order") or list(bdata):
            b = bdata.get(key)
            if not b or b.get("disabled") or str(b.get("type", "")).startswith("@app"):
                continue
            bs = block_schemas.get(b.get("type"), {})
            blocks.append(Drop(id=key, type=b.get("type"), settings=self.resolve_settings(bs.get("settings"), b.get("settings")),
                               shopify_attributes=""))
        section = Drop(id=sid, type=stype, settings=settings, blocks=blocks, location="template", index=None)
        tpl = self.env.get_template(f"sections/{stype}.liquid")
        inner = tpl.render(**self.ctx, **{"__mc_section": section})
        tag = schema.get("tag") or "div"
        cls = "shopify-section" + (f" {schema['class']}" if schema.get("class") else "")
        return f'<{tag} id="shopify-section-{sid}" class="{cls}">{inner}</{tag}>'

    def find_template(self, name, suffix):
        cands = ([f"{name}.{suffix}"] if suffix else []) + [name]
        for c in cands:
            for ext in (".json", ".liquid"):
                if os.path.exists(os.path.join(self.theme, "templates", c + ext)):
                    return c, ext
        raise FileNotFoundError(f"templates/{cands[0]}.json (ni .liquid) introuvable dans {self.theme}")

    def render_page(self, name, ctx, suffix=None, builtin=None):
        """builtin = ready HTML for content_for_layout (Shopify policy pages have no theme template)."""
        self.ctx = ctx
        if builtin is not None:
            tname, ext = name, None
        else:
            tname, ext = self.find_template(name, suffix)
        real_suffix = tname.split(".", 1)[1] if "." in tname else None
        ctx["template"] = Template(name=name, suffix=real_suffix, directory=None)
        settings, static = self.theme_settings()
        ctx["settings"] = settings
        layout = "theme"
        if builtin is not None:
            content = builtin
        elif ext == ".json":
            t = read_theme_json(self.theme, f"templates/{tname}.json")
            if "layout" in t:
                layout = t["layout"]
            parts = []
            for key in t.get("order") or list(t.get("sections", {})):
                sd = t["sections"].get(key)
                if not sd or sd.get("disabled"):
                    continue
                parts.append(self.render_section(sd["type"], sd, f"template--mc__{key}"))
            content = "".join(parts)
        else:
            content = self.env.get_template(f"templates/{tname}.liquid").render(**ctx)
        if layout is False:
            return content
        lpath = f"layout/{layout}.liquid"
        if not os.path.exists(os.path.join(self.theme, lpath)):
            raise FileNotFoundError(f"{lpath} introuvable dans {self.theme}")
        with open(os.path.join(self.theme, lpath), encoding="utf-8") as f:
            lsrc = f.read()
        statics = {}
        for sname in re.findall(r"{%-?\s*section\s+['\"]([^'\"]+)['\"]\s*-?%}", lsrc):
            sd = static.get(sname) or {}
            statics[sname] = self.render_section(sd.get("type", sname), sd, sname)
        ctx["__mc_static_sections"] = statics
        return self.env.get_template(lpath).render(**ctx, content_for_layout=content)


# =====================================================================================================
# Request handling
# =====================================================================================================

POLICIES = [("privacy-policy", "Politique de confidentialité"), ("refund-policy", "Politique de remboursement"),
            ("terms-of-service", "Conditions d'utilisation"), ("shipping-policy", "Politique d'expédition"),
            ("legal-notice", "Mentions légales")]
POLICY_BODY = "<p>Le texte de cette politique se rédige dans Shopify (Paramètres › Politiques).</p>"


class Response:
    def __init__(self, status=200, body=b"", ctype="text/html; charset=utf-8", headers=None):
        self.status, self.body, self.ctype, self.headers = status, body, ctype, headers or []


def redirect(url, cookies=None):
    h = [("Location", url)] + [("Set-Cookie", c) for c in cookies or []]
    return Response(302, b"", "text/plain", h)


def json_response(obj, status=200, cookies=None):
    return Response(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8",
                    [("Set-Cookie", c) for c in cookies or []])


def error_page(title, detail, status=500):
    body = (f"<!doctype html><meta charset=utf-8><title>{htmllib.escape(title)}</title>"
            "<body style='font:14px/1.5 system-ui;margin:2rem;color:#222'>"
            f"<h1 style='color:#b00020;font-size:20px'>{htmllib.escape(title)}</h1>"
            f"<pre style='white-space:pre-wrap;background:#f6f6f6;padding:1rem;border-radius:6px'>{htmllib.escape(detail)}</pre>"
            "<p style='color:#666'>Aperçu local MerryCrate (tools/serve.py). Corrigez le fichier puis rechargez la page.</p></body>")
    return Response(status, body.encode("utf-8"))


def parse_body(headers, raw):
    """JSON, urlencoded or multipart -> flat dict {name: value or [values]} (Shopify-style names kept as-is)."""
    ctype = headers.get("Content-Type", "") or ""
    if not raw:
        return {}
    if "application/json" in ctype:
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    pairs = []
    if "multipart/form-data" in ctype:
        msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
            b"Content-Type: " + ctype.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw)
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name is None:
                continue
            payload = part.get_payload(decode=True) or b""
            pairs.append((name, payload.decode("utf-8", "replace")))
    else:
        for k, vs in parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True).items():
            for v in vs:
                pairs.append((k, v))
    out = {}
    for k, v in pairs:
        if k in out:
            out[k] = (out[k] if isinstance(out[k], list) else [out[k]]) + [v]
        else:
            out[k] = v
    # items[0][id]=..&items[0][quantity]=.. -> items: [{id, quantity}]
    items = {}
    for k in list(out):
        m = re.fullmatch(r"items\[(\d+)\]\[(\w+)\]", k)
        if m:
            items.setdefault(int(m.group(1)), {})[m.group(2)] = out.pop(k)
    if items:
        out["items"] = [items[i] for i in sorted(items)]
    updates = {}
    for k in list(out):
        m = re.fullmatch(r"updates\[([^\]]*)\]", k)
        if m:
            v = out.pop(k)
            if m.group(1) == "":
                updates.setdefault("__list", []).extend(v if isinstance(v, list) else [v])
            else:
                updates[m.group(1)] = v
    if updates:
        out["updates"] = updates.pop("__list") if "__list" in updates else updates
    return out


def to_int(v, default=0):
    if isinstance(v, list):
        v = v[-1] if v else default
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


class App:
    def __init__(self, theme, fixture=True):
        self.theme = theme
        self.fixture = fixture

    # ---------- cart mutations ----------
    @staticmethod
    def find_line(lines, ident):
        """ident = line key 'vid:hash', variant id, or 1-based line number (as ('line', n))."""
        if isinstance(ident, tuple):
            n = ident[1]
            return n - 1 if 1 <= n <= len(lines) else None
        s = str(ident)
        for i, (vid, _) in enumerate(lines):
            if s == line_key(vid) or s == str(vid) or s.split(":")[0] == str(vid):
                return i
        return None

    def add(self, store, lines, vid, qty):
        if vid not in store.variant_by_id:
            return False
        qty = max(1, qty)
        for line in lines:
            if line[0] == vid:
                line[1] += qty
                return True
        lines.append([vid, qty])
        return True

    def handle(self, method, raw_path, headers, body):
        u = urlsplit(raw_path)
        path = unquote(u.path)
        query = {k: v[-1] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        # static files first: no catalog work needed
        if path.startswith("/assets/"):
            return self.asset(path[len("/assets/"):])
        if path.startswith("/images/"):
            return self.catalog_image(path[len("/images/"):], query)
        if path.startswith("/files/"):
            return self.file(path[len("/files/"):], query)

        store = Store(fixture=self.fixture)
        lines = read_cart_cookie(headers.get("Cookie"))
        cart_paths = ("/cart/add", "/cart/add.js", "/cart/change", "/cart/change.js", "/cart/update", "/cart/update.js",
                      "/cart/clear", "/cart/clear.js")
        if path in cart_paths or (path == "/cart" and method == "POST"):
            return self.cart_endpoint(method, path, query, headers, body, store, lines)
        if path in ("/cart.js", "/cart.json"):
            return json_response(cart_json(build_cart(store, lines)))
        if path == "/checkout" or path.startswith("/checkouts"):
            return redirect("/cart")
        if path == "/contact" and method == "POST":
            return self.contact_post(headers, body)
        m = re.fullmatch(r"/products/([^/]+)\.(js|json)", path)
        if m:
            p = store.product_by_handle.get(m.group(1))
            if not p:
                return json_response({"status": 404, "message": "Not Found"}, 404)
            return json_response(product_json(p) if m.group(2) == "js" else {"product": product_json(p)})
        return self.page(path, query, store, lines)

    def cart_endpoint(self, method, path, query, headers, body, store, lines):
        data = parse_body(headers, body) if method == "POST" else dict(query)
        is_js = path.endswith(".js")
        cart = None
        if path.startswith("/cart/add"):
            items = data.get("items")
            if not items:
                items = [{"id": data.get("id"), "quantity": data.get("quantity", 1)}]
            added = []
            for it in items:
                vid = to_int(it.get("id"))
                if not self.add(store, lines, vid, to_int(it.get("quantity"), 1)):
                    if is_js:
                        return json_response({"status": 404, "message": "Cart Error", "description": "Cannot find variant"}, 404)
                    return redirect("/cart")
                added.append(vid)
            cookie = cart_cookie(lines)
            cart = build_cart(store, lines)
            if not is_js:
                return redirect(data.get("return_to") or "/cart", [cookie])
            out = [item_json(i) for i in cart["items"] if i["variant_id"] in added]
            if "items" in data:
                return json_response({"items": out}, cookies=[cookie])
            return json_response(out[0] if out else {}, cookies=[cookie])
        if path.startswith("/cart/change"):
            if "line" in data:
                idx = self.find_line(lines, ("line", to_int(data["line"])))
            else:
                idx = self.find_line(lines, data.get("id", ""))
            if idx is None:
                if is_js:
                    return json_response({"status": 400, "message": "Cart Error", "description": "No valid id or line parameter."}, 400)
                return redirect("/cart")
            qty = to_int(data.get("quantity"), 1)
            if qty <= 0:
                lines.pop(idx)
            else:
                lines[idx][1] = qty
        elif path.startswith("/cart/update") or path == "/cart":
            upd = data.get("updates")
            if isinstance(upd, list):
                for i, q in enumerate(upd):
                    if i < len(lines):
                        lines[i][1] = to_int(q)
            elif isinstance(upd, dict):
                for k, q in upd.items():
                    idx = self.find_line(lines, k)
                    if idx is not None:
                        lines[idx][1] = to_int(q)
                    elif to_int(k) in store.variant_by_id and to_int(q) > 0:
                        lines.append([to_int(k), to_int(q)])
            lines[:] = [l for l in lines if l[1] > 0]
        elif path.startswith("/cart/clear"):
            lines[:] = []
        cookie = cart_cookie(lines)
        if is_js:
            return json_response(cart_json(build_cart(store, lines)), cookies=[cookie])
        return redirect("/cart", [cookie])

    def contact_post(self, headers, body):
        data = parse_body(headers, body)
        ftype = data.get("form_type", "contact")
        ref = urlsplit(headers.get("Referer") or "")
        back = ref.path if ref.path and ref.netloc in ("", f"localhost:{PORT}", f"127.0.0.1:{PORT}") else None
        q = {k: v for k, v in parse_qs(ref.query).items() if k not in ("contact_posted", "customer_posted")} if back else {}
        flag = "customer_posted" if ftype == "customer" else "contact_posted"
        q[flag] = "true"
        target = (back or ("/" if ftype == "customer" else "/pages/contact")) + "?" + urlencode(q, doseq=True)
        fields = {k: v for k, v in data.items() if k not in ("utf8",)}
        print(f"  [contact] formulaire {ftype} reçu (non envoyé, aperçu local) : {json.dumps(fields, ensure_ascii=False)[:300]}", flush=True)
        # No fragment here: browsers keep the #form-id of the form action (/contact#id) across the redirect.
        return redirect(target)

    # ---------- static ----------
    def asset(self, name):
        name = name.split("?")[0]
        base = os.path.join(self.theme, "assets")
        path = os.path.normpath(os.path.join(base, name))
        if not path.startswith(os.path.normpath(base) + os.sep):
            return Response(404, b"Not found", "text/plain")
        if not os.path.exists(path) and os.path.exists(path + ".liquid"):
            try:
                r = Renderer(self.theme, Store(), 1, "/", {})
                r.ctx = {}
                settings, _ = r.theme_settings()
                with open(path + ".liquid", encoding="utf-8") as f:
                    out = r.env.from_string(f.read()).render(settings=settings)
                return Response(200, out.encode("utf-8"), (mimetypes.guess_type(name)[0] or "text/plain") + "; charset=utf-8",
                                [("Cache-Control", "no-cache")])
            except Exception:
                return error_page(f"Erreur dans assets/{name}.liquid", traceback.format_exc())
        if not os.path.isfile(path):
            return Response(404, b"Not found", "text/plain")
        with open(path, "rb") as f:
            data = f.read()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        return Response(200, data, ctype, [("Cache-Control", "no-cache")])

    def serve_image(self, path, cache_key, query):
        if not os.path.isfile(path):
            return Response(404, b"Not found", "text/plain")
        w, h = to_int(query.get("width")) or None, to_int(query.get("height")) or None
        if not w and not h and not query.get("format"):
            with open(path, "rb") as f:
                return Response(200, f.read(), mimetypes.guess_type(path)[0] or "application/octet-stream", [("Cache-Control", "no-cache")])
        try:
            data, ctype = resized(path, cache_key, w, h, query.get("crop"), query.get("format"))
        except Exception:
            return error_page("Image illisible", traceback.format_exc())
        return Response(200, data, ctype, [("Cache-Control", "no-cache")])

    def catalog_image(self, rest, query):
        # tolerate JS that appends "&width=…" to a URL without "?"
        if "&" in rest:
            rest, extra = rest.split("&", 1)
            query = {**{k: v[-1] for k, v in parse_qs(extra).items()}, **query}
        parts = rest.split("/")
        if len(parts) != 2 or ".." in parts:
            return Response(404, b"Not found", "text/plain")
        path = os.path.join(cat.CATALOG, "images", parts[0], parts[1])
        if not os.path.isfile(path) and self.fixture:
            path = os.path.join(cat.FIXTURE, "images", parts[0], parts[1])
        return self.serve_image(path, f"{parts[0]}__{parts[1]}", query)

    def file(self, name, query):
        if "/" in name or "\\" in name or ".." in name:
            return Response(404, b"Not found", "text/plain")
        return self.serve_image(os.path.join(FILES, name), f"files__{name}", query)

    # ---------- pages ----------
    def base_context(self, store, lines, path, query):
        posted_contact = query.get("contact_posted") == "true"
        posted_customer = query.get("customer_posted") == "true"

        def form(posted):
            return Drop(**{"posted_successfully?": posted, "posted_successfully": posted, "errors": None,
                           "email": "", "body": "", "name": "", "phone": ""})

        policies = [Drop(title=t, handle=h, url=f"/policies/{h}", body=POLICY_BODY) for h, t in POLICIES]
        shop = Drop(name="MerryCrate", url=ORIGIN, secure_url=ORIGIN, domain=f"localhost:{PORT}",
                    permanent_domain="merrycrate.myshopify.com", currency="USD", money_format="${{amount}}",
                    money_with_currency_format="${{amount}} USD", email="", description="", locale="fr",
                    policies=policies, enabled_payment_types=[], products_count=len(store.products),
                    collections_count=len(store.collections_list), types=sorted({p["type"] for p in store.products if p["type"]}),
                    vendors=[cat.VENDOR], metafields=Drop(),
                    **{h.replace("-", "_"): p for (h, _), p in zip(POLICIES, policies)})
        routes = Drop(root_url="/", account_url="/account", account_login_url="/account/login", account_logout_url="/account/logout",
                      account_register_url="/account/register", account_addresses_url="/account/addresses",
                      collections_url="/collections", all_products_collection_url="/collections/all", search_url="/search",
                      predictive_search_url="/search/suggest", cart_url="/cart", cart_add_url="/cart/add",
                      cart_change_url="/cart/change", cart_update_url="/cart/update", cart_clear_url="/cart/clear",
                      product_recommendations_url="/recommendations/products")
        return {
            "shop": shop, "routes": routes, "cart": build_cart(store, lines), "collections": store.collections_drop(),
            "all_products": Lookup({p["handle"]: p for p in store.products}), "linklists": store.linklists(path),
            "request": Drop(path=path, host=f"localhost:{PORT}", origin=ORIGIN, locale=Drop(iso_code="fr", name="Français", primary=True),
                            design_mode=False, visual_preview_mode=False, page_type=None),
            "localization": Drop(language=Drop(iso_code="fr", name="Français"), country=Drop(iso_code="FR", name="France",
                                 currency=Drop(iso_code="USD", symbol="$"))),
            "content_for_header": "", "canonical_url": ORIGIN + path, "page_description": "", "current_tags": [],
            "current_page": 1, "handle": None, "powered_by_link": "", "blogs": Lookup(news=self.blog()),
            "pages": Lookup(), "contact_posted": posted_contact, "customer_posted": posted_customer, "mc_preview": True,
            "__mc_forms": Drop(contact=form(posted_contact), customer=form(posted_customer), product=Drop(id=None, errors=None)),
            "__mc_static_sections": {},
        }

    @staticmethod
    def blog():
        return Drop(id=cat.stable_id("blog", "news"), handle="news", title="Actualités", url="/blogs/news", articles=[],
                    articles_count=0, all_tags=[], tags=[], comments_enabled=False)

    def page(self, path, query, store, lines):
        page_num = max(1, to_int(query.get("page"), 1))
        r = Renderer(self.theme, store, page_num, path, query)
        ctx = self.base_context(store, lines, path, query)
        ctx["current_page"] = page_num
        shop_name = "MerryCrate"
        name, status, suffix, title, builtin = None, 200, query.get("view") or None, shop_name, None
        parts = [p for p in path.split("/") if p]

        if path == "/":
            name = "index"
        elif parts == ["collections"]:
            name, title = "list-collections", "Collections"
        elif len(parts) == 2 and parts[0] == "collections" and parts[1] in store.collection_by_handle:
            base = store.collection_by_handle[parts[1]]
            col = Collection(base)
            sort_by = query.get("sort_by") or "manual"
            if sort_by not in [o["value"] for o in SORT_OPTIONS]:
                sort_by = "manual"
            col["products"] = sort_products(base["products"], sort_by)
            col["sort_by"] = sort_by
            ctx["collection"], name, title = col, "collection", col["title"]
            ctx["page_description"] = col["description"]
        elif len(parts) == 2 and parts[0] == "products" and (parts[1] in store.product_by_handle or parts[1] in store.fixtures) or \
                (len(parts) == 4 and parts[0] == "collections" and parts[2] == "products" and parts[3] in store.product_by_handle
                 and parts[1] in store.collection_by_handle):
            p = store.product_copy(store.product_by_handle.get(parts[-1]) or store.fixtures[parts[-1]], query.get("variant"))
            if len(parts) == 4:
                ctx["collection"] = store.collection_by_handle[parts[1]]
            ctx["product"], name = p, "product"
            title = p["_seo_title"] or p["title"]
            ctx["page_description"] = p["_seo_description"] or cat.plain_text(p["description"])[:160]
            ctx["canonical_url"] = ORIGIN + p["url"]
        elif parts == ["cart"]:
            name, title = "cart", "Votre panier"
        elif parts == ["search"]:
            q = query.get("q", "")
            results = search_products(store, q) if q.strip() else []
            ctx["search"] = Drop(performed=bool(q.strip()), terms=q, results=results, results_count=len(results),
                                 types=["product"], filters=[], sort_by="relevance", default_sort_by="relevance", sort_options=[])
            name, title = "search", f"Recherche : {q}" if q else "Recherche"
        elif len(parts) == 2 and parts[0] == "pages":
            h = parts[1]
            ctx["page"] = Drop(id=cat.stable_id("page", h), handle=h, title="Contact" if h == "contact" else h.replace("-", " ").capitalize(),
                               content="", url=f"/pages/{h}", template_suffix="contact" if h == "contact" else None,
                               author="", published_at="", metafields=Drop())
            name, title = "page", ctx["page"]["title"]
            if h == "contact":
                suffix = suffix or "contact"
        elif parts in (["blogs", "news"], ["blogs"]):
            ctx["blog"], name, title = self.blog(), "blog", "Actualités"
        elif len(parts) == 2 and parts[0] == "policies":
            pol = next((p for p in ctx["shop"]["policies"] if p["handle"] == parts[1]), None)
            if pol:
                ctx["policy"] = pol
                name, title = "policy", pol["title"]
                builtin = (f'<div class="shopify-policy__container"><div class="shopify-policy__title"><h1>{htmllib.escape(pol["title"])}</h1>'
                           f'</div><div class="shopify-policy__body"><div class="rte">{pol["body"]}</div></div></div>')
        if name is None:
            name, status, title = "404", 404, "Page introuvable"

        ctx["page_title"] = title
        ctx["request"]["page_type"] = name
        try:
            html = r.render_page(name, ctx, suffix=suffix, builtin=builtin)
        except Exception as e:
            tok = getattr(e, "token", None)
            where = r.loader.sources.get(getattr(tok, "source", None)) if tok else None
            head = f"Fichier : theme/{where}\n\n" if where else ""
            return error_page(f"Erreur de rendu ({name}{'.' + suffix if suffix else ''}) : {type(e).__name__}",
                              f"{head}{e}\n\n{traceback.format_exc()}")
        return Response(status, html.encode("utf-8"))


# =====================================================================================================
# HTTP server
# =====================================================================================================

APP = None


class Handler(BaseHTTPRequestHandler):
    server_version = "MerryCratePreview/1.0"

    def _go(self, method):
        t0 = time.time()
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        try:
            res = APP.handle(method, self.path, self.headers, body)
        except Exception as e:
            res = error_page(f"Erreur interne : {type(e).__name__}", f"{e}\n\n{traceback.format_exc()}")
        self.send_response(res.status)
        self.send_header("Content-Type", res.ctype)
        self.send_header("Content-Length", str(len(res.body)))
        for k, v in res.headers:
            self.send_header(k, v)
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(res.body)
        self._status, self._ms = res.status, (time.time() - t0) * 1000
        print(f"{time.strftime('%H:%M:%S')} {method} {self.path} -> {res.status} ({self._ms:.0f} ms, {len(res.body)} o)", flush=True)

    def do_GET(self):
        self._go("GET")

    def do_HEAD(self):
        self._go("HEAD")

    def do_POST(self):
        self._go("POST")

    def log_message(self, fmt, *args):  # one line per request is printed by _go
        pass


def main():
    global APP, PORT, ORIGIN
    ap = argparse.ArgumentParser(description="Aperçu local MerryCrate")
    ap.add_argument("--port", type=int, default=3320)
    ap.add_argument("--theme", default=THEME)
    ap.add_argument("--fixture", action=argparse.BooleanOptionalAction, default=True,
                    help="servir le produit de test tests/fixture à /products/<handle> (défaut : oui ; --no-fixture pour couper)")
    a = ap.parse_args()
    PORT = a.port
    ORIGIN = f"http://localhost:{PORT}"
    APP = App(os.path.abspath(a.theme), fixture=a.fixture)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    print(f"MerryCrate preview: {ORIGIN}  (theme: {APP.theme})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
