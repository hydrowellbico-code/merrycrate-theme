# MerryCrate — Shopify Liquid theme (Online Store 2.0)

Shopify theme **hand-written in Liquid**, with no base theme (no Dawn): a French-language Christmas gift store.
The repository contains the complete theme, ready to import (`merrycrate-theme-1.0.0.zip`), and the Python tools used for the local preview and for verification.

> Project built for my portfolio. Brands, photos and product content belong to their respective owners.

![Home](docs/home.jpeg)

| Product page | Bundle choice, buy button, reassurance |
|---|---|
| ![Product page](docs/product.jpeg) | ![Bundles](docs/product-bundles.jpeg) |

*Screenshots of the local preview (`tools/serve.py`), at 1440 px wide.*

## By the numbers

- 30 sections, 8 snippets, 11 JSON templates, 1 layout
- About 2,100 lines of Liquid, 1,100 lines of CSS, 600 lines of JavaScript (vanilla, no dependencies)
- Every section has a `{% schema %}`: texts, images, collections, menus, colors, spacing and icons are all set from the theme editor
- Poppins fonts hosted in the theme (`assets/*.woff2`, preloaded)

## Structure

```
theme/
├── layout/theme.liquid          CSS variables from theme settings, SEO / Open Graph, global cart drawer
├── config/settings_schema.json  colors, logo, corner radius, page width, social links, cart upsell, forced country
├── locales/fr.default.json
├── templates/*.json             index, product, collection, list-collections, cart, search, page, page.contact, blog, article, 404
├── sections/                    30 sections (details below)
├── snippets/                    product-card, cart-drawer, cart-upsell, icon, logo, pagination, category-row, category-tile
└── assets/                      merrycrate.css, merrycrate.js, woff2 fonts
```

### Sections

**Global**: `announcement-bar` (scrolling banner with a countdown to Christmas), `header` (menu with a category mega menu, on mouse hover and on tap on touch screens, keyboard accessible), `footer` (image / text / link list / email signup blocks, legal menu, back-to-top button).

**Home** (`templates/index.json`): `hero` (title with a highlighted word, 2 buttons, badges, product cards pulled from a collection), `marquee`, `category-tiles`, `featured-collection`, `countdown` (computed in the browser), `category-rows` (one row of products per menu collection), `image-with-text`, `perks`, `newsletter` (Shopify's native `customer` form).

**Product page** (`templates/product.json`, 11 sections in order):
`main-product` → `product-steps` → `product-split` ×2 → `product-before-after` → `product-videos` ×2 → `product-compare` → `product-marquee` → `product-reviews` → `product-faq`.

**System pages**: `main-collection` (sorting, pagination, empty state), `main-list-collections`, `main-cart`, `main-search`, `main-page`, `contact-form` (`{% form 'contact' %}`), `main-blog`, `main-article`, `main-404`.

## The product page

- **Gallery**: arrows, `n / N` counter, thumbnails, and a video that can be inserted between two photos (`custom.media` metafield).
- **Price**: price, compare-at price and rounded savings percentage, computed in Liquid and updated in JS when the variant changes.
- **Bundle cards**: each variant is a `role="radio"` card with a badge ("Le plus populaire", "Meilleure offre") and the savings as a % or an amount. These extras come from a **JSON metafield** `custom.page`, with no third-party app.
- **Extra options** (`addon` blocks, 3 maximum): checkboxes that add a 2nd product to the cart along with the main one.
- **Trust tiles** (`trust` blocks), payment methods row, **sticky buy bar** that appears on scroll.
- **Accordions generated from the description**: the HTML description is split on `<h3>`. The text before the first `<h3>` serves as the intro, each `<h3>` becomes a `<details>`, and the "Questions fréquentes" part goes to the FAQ section.
- **Rich sections driven by metafields**: steps, alternating image/text blocks (image on the left or right depending on the rank), "us / the others" comparison, videos, before / after.
- **Reviews**: an app block (`@app`: Judge.me, Loox…) replaces the section if added. Otherwise, reviews are read from the `custom.avis` metafield.
- **`Product` JSON-LD** (price, currency, availability) for SEO.
- Theme rule: **no invented default text**. An empty setting or missing data hides the element.

## The cart

- **Cart drawer** (`snippets/cart-drawer.liquid`) filled client-side from the Ajax API (`/cart.js`, `/cart/add.js`, `/cart/change.js`): quantities, removal, subtotal formatted with the store's `money_format`, focus trap, closing with Esc.
- **Cart upsell** (`snippets/cart-upsell.liquid`): collection chosen in the settings, one-click add, products already in the cart are hidden, adjustable number of suggestions.
- Full `/cart` page as a fallback.

## Code excerpts

Splitting the description into an intro + accordions, in pure Liquid (simplified version of `sections/main-product.liquid`):

```liquid
{%- assign parts = product.description | split: '<h3>' -%}
{%- assign intro = parts.first -%}
{%- for part in parts offset: 1 -%}
  {%- assign seg = part | split: '</h3>' -%}
  {%- assign h = seg.first | strip -%}
  {%- if h != '' and h != 'Questions fréquentes' -%}
    <details{% if forloop.first and section.settings.open_first %} open{% endif %}>
      <summary>{{ h }}</summary><div class="b rte">{{ seg.last }}</div>
    </details>
  {%- endif -%}
{%- endfor -%}
```

Savings percentage rounded to the nearest integer, using whole cents only:

```liquid
{%- liquid
  if v.compare_at_price and v.compare_at_price > v.price
    assign v_off = v.compare_at_price | minus: v.price
    assign half_cmp = v.compare_at_price | divided_by: 2
    assign v_pct = v_off | times: 100 | plus: half_cmp | divided_by: v.compare_at_price
  endif
-%}
```

CSS variables fed by the theme settings (`layout/theme.liquid`):

```liquid
<style>
  :root{
    --pine:{{ settings.color_pine | default: '#123b2c' }};
    --berry:{{ settings.color_berry | default: '#b4162f' }};
    --r-btn:{{ settings.radius_button | default: 6 }}px;
    --page:{{ settings.page_width | default: 1400 }}px;
  }
</style>
```

## Tools (`tools/`)

- `serve.py`: **local theme preview** that renders the Liquid files with `python-liquid`, without Shopify. It simulates the `product`, `collection`, `cart`, `routes`, `settings` and `section` objects, the `money` and `image_url` filters, and a cart stored in a cookie.
- `check_theme.py`: static and rendering checks. It verifies that the JSON is valid, that the schemas exist, that the sections, blocks and settings referenced by the templates exist, that the `render` and `asset_url` files are present, and that forbidden filters are absent. It then renders every route and every alternate template. Latest result: `OK (64 pages rendues sans erreur)`.
- `build_zip.py`: generates the importable zip for *Online Store → Themes → Add theme*.
- `shopify_graphql/`: Admin API mutations that create the metafield definitions (`custom.page`, `custom.icon`) and the collections.

The product catalog (photos and product sheets) is not included. To run the preview, you need a `catalog/` folder in the format described in `tools/mc_catalog.py`. The test product `tests/fixture` (`/products/exemple-produit`) works without a catalog.

```bash
pip install python-liquid pillow
python -I tools/check_theme.py
python -I tools/serve.py --port 3320
```

## Stack

Shopify Liquid · Online Store 2.0 (JSON templates, sections and blocks, `@app` blocks) · JSON metafields · Ajax Cart API · CSS (variables, no framework) · vanilla JavaScript · Python (preview and quality checks)
