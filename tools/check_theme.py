"""Static check + render smoke test of the MerryCrate theme (local only).

    python -I tools/check_theme.py [--theme <dir>]

1. Static: JSON files parse, section schemas parse, sections referenced by templates / settings_data / the layout exist,
   block types and setting ids exist in the schemas, render targets and asset_url files exist, the layout has
   content_for_header / content_for_layout, and the filters/tags forbidden by CONTRACT.md are absent.
2. Render: every route (and every alternate template, via ?view=) through serve.py's renderer, including the
   preview-only test product tests/fixture (/products/exemple-produit).
Prints OK, or the list of problems (exit code 1). "Avertissements" do not fail the check."""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mc_catalog as cat  # noqa: E402
import serve  # noqa: E402

for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ALLOWED_FILTERS = set("""image_url money money_without_trailing_zeros money_without_currency asset_url stylesheet_tag json escape default date split
append prepend replace remove strip strip_html truncate truncatewords upcase downcase handle url_encode where map first last
size join sort reverse plus minus times divided_by round at_least at_most""".split())
FORBIDDEN_FILTERS = {"t", "translate", "image_tag", "placeholder_svg_tag", "img_url", "img_tag"}
ALLOWED_TAGS = set("""if elsif else endif unless endunless for endfor break continue case when endcase assign capture endcapture
render liquid comment endcomment raw endraw echo form endform paginate endpaginate schema endschema section cycle""".split())
FORBIDDEN_TAGS = {"sections", "layout", "include", "content_for", "style", "javascript", "stylesheet"}


def rel(theme, path):
    return os.path.relpath(path, theme).replace("\\", "/")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_json(path):
    return json.loads(serve.strip_json_comments(read(path)))


def strip_raw_and_comments(src):
    src = re.sub(r"{%-?\s*raw\s*-?%}[\s\S]*?{%-?\s*endraw\s*-?%}", "", src)
    src = re.sub(r"{%-?\s*comment\s*-?%}[\s\S]*?{%-?\s*endcomment\s*-?%}", "", src)
    src = re.sub(r"{%-?\s*#[\s\S]*?%}", "", src)
    return serve.SCHEMA_RX.sub("", src)


def liquid_chunks(src):
    """Yield the code of every {{ }} / {% %} (and each line of {% liquid %} blocks)."""
    for m in re.finditer(r"{{-?([\s\S]*?)-?}}|{%-?([\s\S]*?)-?%}", src):
        if m.group(1) is not None:
            yield "output", m.group(1).strip()
            continue
        code = m.group(2).strip()
        if code.startswith("liquid"):
            for line in code[len("liquid"):].splitlines():
                if line.strip():
                    yield "tag", line.strip()
        else:
            yield "tag", code


def filters_in(code):
    # drop quoted strings, then every "| name"
    code = re.sub(r"'[^']*'|\"[^\"]*\"", "''", code)
    return re.findall(r"\|\s*([a-z_][\w]*)", code)


def static_check(theme):
    problems, warnings = [], []
    for d in ("layout", "templates", "sections", "snippets", "config", "locales", "assets"):
        if not os.path.isdir(os.path.join(theme, d)):
            problems.append(f"dossier manquant : {d}/")
    # ---- JSON files
    jsons = {}
    for path in glob.glob(os.path.join(theme, "config", "*.json")) + glob.glob(os.path.join(theme, "templates", "**", "*.json"), recursive=True) \
            + glob.glob(os.path.join(theme, "locales", "*.json")):
        try:
            jsons[rel(theme, path)] = load_json(path)
        except Exception as e:
            problems.append(f"{rel(theme, path)} : JSON invalide ({e})")
    if not glob.glob(os.path.join(theme, "locales", "*.default.json")):
        problems.append("locales/ : aucun fichier *.default.json (Shopify en exige un)")
    for need in ("config/settings_schema.json", "config/settings_data.json"):
        if not os.path.exists(os.path.join(theme, need)):
            problems.append(f"{need} manquant")

    # ---- sections and schemas
    schemas = {}
    for path in glob.glob(os.path.join(theme, "sections", "*.liquid")):
        name = os.path.basename(path)[:-7]
        m = serve.SCHEMA_RX.search(read(path))
        if not m:
            warnings.append(f"sections/{name}.liquid : pas de {{% schema %}}")
            schemas[name] = {}
            continue
        try:
            schemas[name] = json.loads(m.group(1))
        except Exception as e:
            problems.append(f"sections/{name}.liquid : schema JSON invalide ({e})")
            schemas[name] = {}
            continue
        ids = [s.get("id") for s in schemas[name].get("settings", []) if s.get("id")]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            problems.append(f"sections/{name}.liquid : id de réglage en double {sorted(dup)}")
        for b in schemas[name].get("blocks", []):
            bids = [s.get("id") for s in b.get("settings", []) if s.get("id")]
            if len(bids) != len(set(bids)):
                problems.append(f"sections/{name}.liquid : id en double dans le bloc {b.get('type')}")

    def check_section_data(where, sdata):
        st = sdata.get("type")
        if st not in schemas:
            problems.append(f"{where} : la section « {st} » n'existe pas (sections/{st}.liquid)")
            return
        sch = schemas[st]
        known = {s.get("id") for s in sch.get("settings", [])}
        for k in (sdata.get("settings") or {}):
            if k not in known:
                problems.append(f"{where} : réglage « {k} » absent du schema de sections/{st}.liquid")
        btypes = {b.get("type"): b for b in sch.get("blocks", [])}
        for bk, b in (sdata.get("blocks") or {}).items():
            bt = b.get("type")
            if bt not in btypes and "@app" not in btypes and "@theme" not in btypes:
                problems.append(f"{where} : bloc « {bk} » de type « {bt} » inconnu de sections/{st}.liquid")
                continue
            bknown = {s.get("id") for s in btypes.get(bt, {}).get("settings", [])}
            for k in (b.get("settings") or {}):
                if bt in btypes and k not in bknown:
                    problems.append(f"{where} : réglage « {k} » absent du bloc « {bt} » de sections/{st}.liquid")
        for bk in sdata.get("block_order") or []:
            if bk not in (sdata.get("blocks") or {}):
                problems.append(f"{where} : block_order cite « {bk} » qui n'est pas dans blocks")

    for name, data in jsons.items():
        if not name.startswith("templates/"):
            continue
        for key, sdata in (data.get("sections") or {}).items():
            check_section_data(f"{name} › {key}", sdata)
        for key in data.get("order") or []:
            if key not in (data.get("sections") or {}):
                problems.append(f"{name} : order cite « {key} » qui n'est pas dans sections")
    sd = jsons.get("config/settings_data.json") or {}
    current = sd.get("current", {})
    if isinstance(current, str):
        current = (sd.get("presets") or {}).get(current, {})
    for key, sdata in (current.get("sections") or {}).items():
        check_section_data(f"config/settings_data.json › sections › {key}", sdata)
    schema_ids = {s.get("id") for g in (jsons.get("config/settings_schema.json") or []) for s in g.get("settings", [])}
    for k in current:
        if k not in ("sections", "content_for_index", "blocks") and k not in schema_ids:
            warnings.append(f"config/settings_data.json : réglage « {k} » absent de settings_schema.json")

    # ---- layout
    layout = os.path.join(theme, "layout", "theme.liquid")
    if not os.path.exists(layout):
        problems.append("layout/theme.liquid manquant")
    else:
        src = read(layout)
        for need in ("content_for_header", "content_for_layout"):
            if need not in src:
                problems.append(f"layout/theme.liquid : {{{{ {need} }}}} absent (Shopify le refuse)")
        for s in re.findall(r"{%-?\s*section\s+['\"]([^'\"]+)['\"]", src):
            if s not in schemas:
                problems.append(f"layout/theme.liquid : {{% section '{s}' %}} mais sections/{s}.liquid n'existe pas")

    # ---- every liquid file: render targets, assets, filters, tags
    assets = set(os.listdir(os.path.join(theme, "assets"))) if os.path.isdir(os.path.join(theme, "assets")) else set()
    files = [p for d in ("layout", "sections", "snippets", "templates") for p in glob.glob(os.path.join(theme, d, "**", "*.liquid"), recursive=True)]
    for path in files:
        r = rel(theme, path)
        raw = read(path)
        if r.startswith("snippets/") and serve.SCHEMA_RX.search(raw):
            warnings.append(f"{r} : un snippet ne doit pas avoir de {{% schema %}}")
        src = strip_raw_and_comments(raw)
        for target in re.findall(r"\b(?:render|include)\s+['\"]([^'\"]+)['\"]", src):
            if not os.path.exists(os.path.join(theme, "snippets", target + ".liquid")):
                problems.append(f"{r} : render '{target}' mais snippets/{target}.liquid n'existe pas")
        for a in re.findall(r"['\"]([^'\"{}]+)['\"]\s*\|\s*asset_url", src):
            if a not in assets and a + ".liquid" not in assets:
                problems.append(f"{r} : asset_url '{a}' mais assets/{a} n'existe pas")
        if "content_for_index" in src:
            problems.append(f"{r} : content_for_index est interdit (CONTRACT.md)")
        for kind, code in liquid_chunks(src):
            for f in filters_in(code):
                if f in FORBIDDEN_FILTERS or f.startswith("font_"):
                    problems.append(f"{r} : filtre interdit « {f} » (CONTRACT.md)")
                elif f not in ALLOWED_FILTERS and f not in serve.Renderer.__dict__ and f != "mc_paginate":
                    warnings.append(f"{r} : filtre « {f} » hors de la liste du contrat")
            if kind == "tag":
                tag = (re.match(r"[a-z_]+", code) or [""])[0]
                if tag in FORBIDDEN_TAGS:
                    problems.append(f"{r} : balise interdite « {{% {tag} %}} » (CONTRACT.md)")
                elif tag and tag not in ALLOWED_TAGS:
                    warnings.append(f"{r} : balise « {tag} » hors de la liste du contrat")
        for line_no, line in enumerate(src.splitlines(), 1):
            for m in re.finditer(r"([\w.\[\]'\"-]+)\s*!=\s*blank", line):
                var = m.group(1)
                if not re.search(re.escape(var) + r"\s+and\s+" + re.escape(var) + r"\s*!=\s*blank", line):
                    warnings.append(f"{r}:{line_no} : « {var} != blank » seul (nil ≠ blank dans l'aperçu ; écrire « {var} and {var} != blank »)")
    return problems, warnings


def smoke_routes(theme):
    store = serve.Store(fixture=True)
    routes = ["/", "/collections", "/collections/all", "/collections/all?page=2", "/cart", "/search", "/search?q=noel",
              "/search?q=zzzzzz", "/pages/contact", "/pages/contact?contact_posted=true", "/?customer_posted=true",
              "/pages/a-propos", "/blogs/news", "/policies/privacy-policy", "/policies/refund-policy"]
    for c in store.collections_list:
        routes.append(c["url"])
    if store.collections_list:
        routes.append(store.collections_list[0]["url"] + "?sort_by=price-descending&page=2")
    for p in store.products + list(store.fixtures.values()):
        routes.append(p["url"])
        if len(p["variants"]) > 1:
            routes.append(f"{p['url']}?variant={p['variants'][-1]['id']}")
        if p["collections"]:
            routes.append(f"{p['collections'][0]['url']}/products/{p['handle']}")
    # alternate templates (?view=suffix)
    any_product = (store.products + list(store.fixtures.values()) or [None])[0]
    base = {"index": "/", "product": any_product["url"] if any_product else None, "collection": "/collections/all",
            "list-collections": "/collections", "cart": "/cart", "search": "/search?q=a", "page": "/pages/a-propos", "blog": "/blogs/news"}
    for path in glob.glob(os.path.join(theme, "templates", "*.*")):
        name = os.path.basename(path).rsplit(".", 1)[0]
        if "." in name:
            t, suffix = name.split(".", 1)
            if base.get(t) and not (t == "page" and suffix == "contact"):
                routes.append(base[t] + ("&" if "?" in base[t] else "?") + f"view={suffix}")
    return store, routes


def render_check(theme):
    problems = []
    app = serve.App(theme)
    store, routes = smoke_routes(theme)
    cart_cookie = ""
    if store.products or store.fixtures:
        v = (store.products + list(store.fixtures.values()))[0]["variants"][0]["id"]
        cart_cookie = serve.cart_cookie([[v, 2]]).split(";")[0]
        routes.append(("/cart", cart_cookie))
    results = []
    for r in routes:
        path, cookie = (r, "") if isinstance(r, str) else r
        res = app.handle("GET", path, {"Cookie": cookie}, b"")
        body = res.body.decode("utf-8", "replace")
        expected = 404 if path in ("/nope",) else 200
        label = path + (" (panier rempli)" if cookie else "")
        if res.status != expected or "Erreur de rendu" in body[:600] or "Erreur interne" in body[:600]:
            m = re.search(r"<pre[^>]*>([\s\S]*?)</pre>", body)
            detail = serve.htmllib.unescape(m.group(1)).split("Traceback")[0].strip() if m else f"HTTP {res.status}"
            problems.append(f"rendu {label} : HTTP {res.status}\n      " + detail.replace("\n", "\n      "))
        results.append((label, res.status, len(body)))
    res = app.handle("GET", "/nope-mc-check", {}, b"")
    if res.status != 404 or b"Erreur de rendu" in res.body[:600]:
        problems.append(f"rendu 404 : HTTP {res.status}")
    results.append(("/nope-mc-check", res.status, len(res.body)))
    return problems, results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", default=os.path.join(cat.ROOT, "theme"))
    ap.add_argument("-v", "--verbose", action="store_true", help="liste aussi chaque page rendue")
    a = ap.parse_args()
    theme = os.path.abspath(a.theme)
    problems, warnings = static_check(theme)
    rproblems, results = render_check(theme)
    problems += rproblems
    if a.verbose:
        for label, status, size in results:
            print(f"  {status}  {label}  ({size} o)")
    for w in sorted(set(warnings)):
        print(f"  avertissement : {w}")
    if problems:
        print(f"{len(problems)} problème(s) dans {theme} :")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"OK ({len(results)} pages rendues sans erreur, {theme})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
