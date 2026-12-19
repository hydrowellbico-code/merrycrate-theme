# MerryCrate — thème Shopify Liquid (Online Store 2.0)

Thème Shopify **écrit à la main en Liquid**, sans thème de base (pas de Dawn) : boutique de cadeaux de Noël en français.
Le dépôt contient le thème complet, prêt à importer (`merrycrate-theme-1.0.0.zip`), et les outils Python qui servent à l'aperçu local et à la vérification.

> Projet réalisé pour mon portfolio. Les marques, photos et contenus produits appartiennent à leurs propriétaires.

![Accueil](docs/home.jpeg)

| Fiche produit | Choix du lot, bouton d'achat, réassurance |
|---|---|
| ![Fiche produit](docs/product.jpeg) | ![Lots](docs/product-bundles.jpeg) |

*Captures de l'aperçu local (`tools/serve.py`), à 1440 px de large.*

## En chiffres

- 30 sections, 8 snippets, 11 templates JSON, 1 layout
- Environ 2 100 lignes de Liquid, 1 100 lignes de CSS, 600 lignes de JavaScript (vanilla, sans dépendance)
- Toutes les sections ont un `{% schema %}` : textes, images, collections, menus, couleurs, marges et icônes se règlent depuis l'éditeur de thème
- Polices Poppins hébergées dans le thème (`assets/*.woff2`, préchargées)

## Structure

```
theme/
├── layout/theme.liquid          variables CSS tirées des réglages, SEO / Open Graph, tiroir panier global
├── config/settings_schema.json  couleurs, logo, arrondis, largeur de page, réseaux sociaux, upsell panier, pays forcé
├── locales/fr.default.json
├── templates/*.json             index, product, collection, list-collections, cart, search, page, page.contact, blog, article, 404
├── sections/                    30 sections (détail ci-dessous)
├── snippets/                    product-card, cart-drawer, cart-upsell, icon, logo, pagination, category-row, category-tile
└── assets/                      merrycrate.css, merrycrate.js, polices woff2
```

### Sections

**Globales** : `announcement-bar` (bandeau défilant avec compte à rebours jusqu'à Noël), `header` (menu avec méga-menu des catégories, au survol à la souris et au clic sur écran tactile, accessible au clavier), `footer` (blocs image / texte / liste de liens / inscription e-mail, menu légal, bouton retour en haut).

**Accueil** (`templates/index.json`) : `hero` (titre avec mot mis en avant, 2 boutons, badges, cartes produits tirées d'une collection), `marquee`, `category-tiles`, `featured-collection`, `countdown` (calculé dans le navigateur), `category-rows` (une rangée de produits par collection du menu), `image-with-text`, `perks`, `newsletter` (formulaire `customer` natif de Shopify).

**Fiche produit** (`templates/product.json`, 11 sections dans l'ordre) :
`main-product` → `product-steps` → `product-split` ×2 → `product-before-after` → `product-videos` ×2 → `product-compare` → `product-marquee` → `product-reviews` → `product-faq`.

**Pages système** : `main-collection` (tri, pagination, état vide), `main-list-collections`, `main-cart`, `main-search`, `main-page`, `contact-form` (`{% form 'contact' %}`), `main-blog`, `main-article`, `main-404`.

## La fiche produit

- **Galerie** : flèches, compteur `n / N`, vignettes, et une vidéo insérable entre deux photos (métachamp `custom.media`).
- **Prix** : prix, prix barré et pourcentage d'économie arrondi, calculés en Liquid et mis à jour en JS quand on change de variante.
- **Cartes de lots** : chaque variante est une carte `role="radio"` avec un badge (« Le plus populaire », « Meilleure offre ») et l'économie en % ou en montant. Ces extras viennent d'un **métachamp JSON** `custom.page`, sans application tierce.
- **Options en plus** (blocs `addon`, 3 au maximum) : cases à cocher qui ajoutent un 2ᵉ produit au panier avec le principal.
- **Tuiles de confiance** (blocs `trust`), ligne des moyens de paiement, **barre d'achat collante** qui apparaît au défilement.
- **Accordéons générés depuis la description** : la description HTML est découpée sur `<h3>`. Le texte avant le premier `<h3>` sert d'intro, chaque `<h3>` devient un `<details>`, et la partie « Questions fréquentes » part dans la section FAQ.
- **Sections riches pilotées par métachamps** : étapes, blocs image/texte alternés (image à gauche ou à droite selon le rang), comparatif « nous / les autres », vidéos, avant / après.
- **Avis** : un bloc d'application (`@app` : Judge.me, Loox…) remplace la section s'il est ajouté. Sinon, avis lus dans le métachamp `custom.avis`.
- **JSON-LD `Product`** (prix, devise, disponibilité) pour le SEO.
- Règle du thème : **aucun texte par défaut inventé**. Un réglage vide ou une donnée absente masque l'élément.

## Le panier

- **Tiroir panier** (`snippets/cart-drawer.liquid`) rempli côté client depuis l'Ajax API (`/cart.js`, `/cart/add.js`, `/cart/change.js`) : quantités, suppression, sous-total formaté avec le `money_format` de la boutique, piège du focus, fermeture avec Échap.
- **Upsell dans le panier** (`snippets/cart-upsell.liquid`) : collection choisie dans les réglages, ajout en un clic, les produits déjà au panier sont masqués, nombre de suggestions réglable.
- Page `/cart` complète en repli.

## Extraits de code

Découpage de la description en intro + accordéons, en Liquid pur (version simplifiée de `sections/main-product.liquid`) :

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

Pourcentage d'économie arrondi à l'entier le plus proche, avec des centimes entiers uniquement :

```liquid
{%- liquid
  if v.compare_at_price and v.compare_at_price > v.price
    assign v_off = v.compare_at_price | minus: v.price
    assign half_cmp = v.compare_at_price | divided_by: 2
    assign v_pct = v_off | times: 100 | plus: half_cmp | divided_by: v.compare_at_price
  endif
-%}
```

Variables CSS alimentées par les réglages du thème (`layout/theme.liquid`) :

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

## Outils (`tools/`)

- `serve.py` : **aperçu local du thème** qui rend les fichiers Liquid avec `python-liquid`, sans Shopify. Il simule les objets `product`, `collection`, `cart`, `routes`, `settings` et `section`, les filtres `money` et `image_url`, et un panier dans un cookie.
- `check_theme.py` : vérification statique et rendu. Elle contrôle que le JSON est valide, que les schémas existent, que les sections, blocs et réglages cités par les templates existent, que les fichiers de `render` et `asset_url` sont présents, et que les filtres interdits sont absents. Elle rend ensuite chaque route et chaque template alternatif. Dernier résultat : `OK (64 pages rendues sans erreur)`.
- `build_zip.py` : génère le zip importable dans *Boutique en ligne → Thèmes → Ajouter un thème*.
- `shopify_graphql/` : mutations de l'Admin API qui créent les définitions de métachamps (`custom.page`, `custom.icon`) et les collections.

Le catalogue produits (photos et fiches) n'est pas inclus. Pour lancer l'aperçu, il faut un dossier `catalog/` au format décrit dans `tools/mc_catalog.py`. Le produit de test `tests/fixture` (`/products/exemple-produit`) fonctionne sans catalogue.

```bash
pip install python-liquid pillow
python -I tools/check_theme.py
python -I tools/serve.py --port 3320
```

## Stack

Shopify Liquid · Online Store 2.0 (templates JSON, sections et blocs, blocs `@app`) · métachamps JSON · Ajax Cart API · CSS (variables, sans framework) · JavaScript vanilla · Python (aperçu et contrôle qualité)
