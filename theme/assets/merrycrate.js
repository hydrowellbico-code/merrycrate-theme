/* MerryCrate : interactions du thème (sans dépendance).
   Points d'accès AJAX Shopify standard uniquement : /cart.js, /cart/add.js, /cart/change.js. */
(function () {
  'use strict';

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var CART_URL = (window.MerryCrate && window.MerryCrate.cartUrl) || '/cart';

  /* Format de devise de la boutique (shop.money_format, ex. ${{amount}} : $1,234.56) */
  var MONEY_FORMAT = (window.MerryCrate && window.MerryCrate.moneyFormat) || '${{amount}}';
  function money(cents) {
    var c = Number(cents) || 0;
    var group = function (n, dec, thou, sep) {
      var parts = (n / 100).toFixed(dec).split('.');
      parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, thou);
      return parts[1] ? parts[0] + sep + parts[1] : parts[0];
    };
    return MONEY_FORMAT.replace(/\{\{\s*(\w+)\s*\}\}/, function (_, key) {
      switch (key) {
        case 'amount_no_decimals': return group(c, 0, ',', '.');
        case 'amount_with_comma_separator': return group(c, 2, '.', ',');
        case 'amount_no_decimals_with_comma_separator': return group(c, 0, '.', ',');
        case 'amount_with_apostrophe_separator': return group(c, 2, "'", '.');
        default: return group(c, 2, ',', '.');
      }
    }).replace(/<[^>]*>/g, '');
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function sized(url, w) {
    if (!url) return '';
    if (typeof url === 'object') url = url.url || url.src || '';
    if (url.indexOf('cdn.shopify') === -1 && url.indexOf('/cdn/shop/') === -1) return url;
    return url + (url.indexOf('?') === -1 ? '?' : '&') + 'width=' + w;
  }
  function json(url, opts) {
    opts = opts || {};
    opts.headers = Object.assign({ 'Accept': 'application/json' }, opts.headers || {});
    if (opts.body && typeof opts.body !== 'string') {
      opts.body = JSON.stringify(opts.body);
      opts.headers['Content-Type'] = 'application/json';
    }
    return fetch(url, opts).then(function (r) {
      return r.text().then(function (t) {
        var data = null;
        try { data = t ? JSON.parse(t) : null; } catch (e) { data = null; }
        if (!r.ok) {
          var msg = (data && (data.description || data.message)) || 'Une erreur est survenue. Réessayez.';
          throw new Error(msg);
        }
        return data;
      });
    });
  }

  /* ---------- Noël : J-xx et compte à rebours ---------- */
  function xmasTarget(now) {
    var y = now.getFullYear();
    var t = new Date(y, 11, 25, 0, 0, 0);
    var end = new Date(y, 11, 26, 0, 0, 0);
    if (now >= end) t = new Date(y + 1, 11, 25, 0, 0, 0);
    return t;
  }
  function initXmasDays() {
    var now = new Date();
    var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var t = xmasTarget(now);
    var days = Math.round((t - today) / 86400000);
    $$('[data-xmas-days]').forEach(function (el) { el.textContent = Math.max(days, 0); });
    if (days <= 0) {
      $$('[data-xmas-days-wrap]').forEach(function (el) { el.innerHTML = '<b>Joyeux Noël !</b>'; });
    }
  }
  function initCountdowns() {
    $$('[data-countdown]').forEach(function (box) {
      var out = {};
      $$('[data-cd]', box).forEach(function (el) { out[el.getAttribute('data-cd')] = el; });
      var pad = function (n) { return (n < 10 ? '0' : '') + n; };
      var tick = function () {
        var now = new Date();
        var t = xmasTarget(now);
        var diff = t - now;
        if (diff <= 0) {
          box.innerHTML = '<span class="clock__done">' + esc(box.getAttribute('data-done') || 'Joyeux Noël !') + '</span>';
          clearInterval(timer);
          return;
        }
        var s = Math.floor(diff / 1000);
        if (out.d) out.d.textContent = Math.floor(s / 86400);
        if (out.h) out.h.textContent = pad(Math.floor(s % 86400 / 3600));
        if (out.m) out.m.textContent = pad(Math.floor(s % 3600 / 60));
        if (out.s) out.s.textContent = pad(s % 60);
      };
      var timer = setInterval(tick, 1000);
      tick();
    });
  }

  /* ---------- Barre d'annonce : compte à rebours de Noël en direct ---------- */
  function initAnnouncement() {
    var items = $$('[data-xmas-live]');
    if (!items.length) return;
    var pad = function (n) { return (n < 10 ? '0' : '') + n; };
    var tick = function () {
      var diff = xmasTarget(new Date()) - new Date();
      items.forEach(function (it) {
        if (diff <= 0) {
          // Jour J : on garde l'icône SVG déjà rendue (sapin) et on remplace le reste par le texte de fin
          var ic = $('[data-ann-ic]', it);
          it.innerHTML = '<b>' + esc(it.getAttribute('data-done') || 'Joyeux Noël !') + '</b>';
          if (ic) it.insertBefore(ic, it.firstChild);
          return;
        }
        var s = Math.floor(diff / 1000), v = { d: Math.floor(s / 86400), h: pad(Math.floor(s % 86400 / 3600)), m: pad(Math.floor(s % 3600 / 60)), s: pad(s % 60) };
        $$('[data-x]', it).forEach(function (el) { el.textContent = v[el.getAttribute('data-x')]; });
      });
      if (diff <= 0) clearInterval(timer);
    };
    var timer = setInterval(tick, 1000);
    tick();
  }

  /* ---------- Tiroirs (menu mobile, panier) ---------- */
  var openDrawerEl = null;
  var lastFocus = null;
  function openDrawer(drawer, trigger) {
    if (!drawer) return;
    if (openDrawerEl && openDrawerEl !== drawer) closeDrawer(openDrawerEl);
    lastFocus = trigger || document.activeElement;
    drawer.classList.add('is-open');
    drawer.setAttribute('aria-hidden', 'false');
    document.body.classList.add('no-scroll');
    $$('[aria-controls="' + drawer.id + '"]').forEach(function (b) { b.setAttribute('aria-expanded', 'true'); });
    openDrawerEl = drawer;
    var panel = $('.drawer__panel', drawer);
    setTimeout(function () { (($('[data-close].iconbtn', drawer)) || panel).focus(); }, 60);
  }
  function closeDrawer(drawer) {
    drawer = drawer || openDrawerEl;
    if (!drawer) return;
    drawer.classList.remove('is-open');
    drawer.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('no-scroll');
    $$('[aria-controls="' + drawer.id + '"]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
    openDrawerEl = null;
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  function initDrawers() {
    document.addEventListener('click', function (e) {
      var opener = e.target.closest('[data-drawer-open]');
      if (opener) {
        e.preventDefault();
        openDrawer(document.getElementById(opener.getAttribute('data-drawer-open')), opener);
        return;
      }
      var cartOpener = e.target.closest('[data-cart-open]');
      if (cartOpener && document.getElementById('CartDrawer') && !document.body.classList.contains('template-cart')) {
        e.preventDefault();
        refreshCart().then(function () { openDrawer(document.getElementById('CartDrawer'), cartOpener); });
        return;
      }
      if (e.target.closest('[data-close]') && openDrawerEl && openDrawerEl.contains(e.target)) {
        e.preventDefault();
        closeDrawer();
      }
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && openDrawerEl) closeDrawer();
      if (e.key === 'Tab' && openDrawerEl) {
        var f = $$('a[href],button:not([disabled]),input:not([disabled]),select,textarea,summary,[tabindex]:not([tabindex="-1"])', $('.drawer__panel', openDrawerEl))
          .filter(function (el) { return el.offsetParent !== null; });
        if (!f.length) return;
        var first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
  }

  /* ---------- En-tête : ombre au défilement + méga-menu ---------- */
  function initHeader() {
    var head = $('[data-header]');
    if (!head) return;
    var onScroll = function () { head.classList.toggle('is-scrolled', window.scrollY > 8); };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();

    var mega = $('[data-mega]', head);
    var toggle = $('[data-mega-toggle]', head);
    var item = $('[data-mega-item]', head);
    if (!mega || !toggle || !item) return;
    var closeTimer = null;
    var isOpen = function () { return mega.classList.contains('is-open'); };
    var open = function () {
      clearTimeout(closeTimer);
      mega.classList.add('is-open');
      toggle.setAttribute('aria-expanded', 'true');
    };
    var close = function (returnFocus) {
      clearTimeout(closeTimer);
      mega.classList.remove('is-open');
      toggle.setAttribute('aria-expanded', 'false');
      if (returnFocus) toggle.focus();
    };
    var later = function () { clearTimeout(closeTimer); closeTimer = setTimeout(function () { close(false); }, 180); };
    var canHover = window.matchMedia('(hover: hover) and (pointer: fine)');

    [item, mega].forEach(function (el) {
      el.addEventListener('mouseenter', function () { if (canHover.matches) open(); });
      el.addEventListener('mouseleave', function () { if (canHover.matches) later(); });
    });
    toggle.addEventListener('click', function (e) {
      // 1er clic (tactile / clavier) : ouvre le panneau ; 2e clic : suit le lien /collections.
      if (!isOpen()) { e.preventDefault(); open(); }
    });
    toggle.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') {
        e.preventDefault(); open();
        var first = $('a', mega); if (first) first.focus();
      }
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && isOpen()) close(mega.contains(document.activeElement) || document.activeElement === toggle);
    });
    head.addEventListener('focusout', function () {
      setTimeout(function () {
        if (!item.contains(document.activeElement) && !mega.contains(document.activeElement)) close(false);
      }, 0);
    });
    document.addEventListener('click', function (e) {
      if (isOpen() && !mega.contains(e.target) && !item.contains(e.target)) close(false);
    });
    window.addEventListener('resize', function () { if (window.innerWidth < 990 && isOpen()) close(false); });
  }

  /* ---------- Panier : rendu du tiroir depuis /cart.js ---------- */
  function setCount(count) {
    $$('[data-cart-count]').forEach(function (el) {
      el.textContent = count;
      el.hidden = !count;
    });
    $$('[data-cart-count-label]').forEach(function (el) { el.textContent = '(' + count + ')'; });
  }
  function renderCart(cart) {
    var list = $('[data-cart-items]');
    setCount(cart.item_count || 0);
    if (!list) return cart;
    var empty = $('[data-cart-empty]');
    var foot = $('[data-cart-foot]');
    var items = cart.items || [];
    list.innerHTML = items.map(function (it) {
      var title = it.product_title || it.title || '';
      var vt = it.variant_title && it.variant_title !== 'Default Title' ? it.variant_title : '';
      var img = sized(it.image || (it.featured_image && it.featured_image.url), 200);
      var orig = it.original_line_price || 0, fin = it.final_line_price != null ? it.final_line_price : it.line_price;
      return '<li class="cd__it" data-key="' + esc(it.key) + '">' +
        (img ? '<a href="' + esc(it.url) + '" tabindex="-1" aria-hidden="true"><img class="cd__img" src="' + esc(img) + '" alt="" width="80" height="80" loading="lazy"></a>' : '<span class="cd__img"></span>') +
        '<div><a class="cd__t" href="' + esc(it.url) + '">' + esc(title) + '</a>' +
        (vt ? '<span class="cd__v">' + esc(vt) + '</span>' : '') +
        '<div class="cd__q"><button type="button" data-line-change="-1" aria-label="Diminuer la quantité de ' + esc(title) + '">−</button>' +
        '<span aria-live="polite">' + it.quantity + '</span>' +
        '<button type="button" data-line-change="1" aria-label="Augmenter la quantité de ' + esc(title) + '">+</button></div></div>' +
        '<div class="cd__pr">' + money(fin) + (orig > fin ? '<s>' + money(orig) + '</s>' : '') +
        '<br><button type="button" class="cd__rm" data-line-remove-key aria-label="Retirer ' + esc(title) + ' du panier">Retirer</button></div>' +
        '</li>';
    }).join('');
    if (empty) empty.hidden = items.length > 0;
    if (foot) foot.hidden = items.length === 0;
    $$('[data-cart-total]').forEach(function (el) { el.textContent = money(cart.total_price); });
    renderUpsell(cart);
    return cart;
  }
  /* Suggestions : masque les produits déjà au panier, en montre au plus data-upsell-max */
  function renderUpsell(cart) {
    var inCart = {};
    ((cart && cart.items) || []).forEach(function (it) { inCart[String(it.product_id)] = true; });
    $$('[data-upsell]').forEach(function (box) {
      var max = parseInt(box.getAttribute('data-upsell-max'), 10) || 3, shown = 0;
      $$('[data-upsell-pid]', box).forEach(function (li) {
        var show = !inCart[li.getAttribute('data-upsell-pid')] && shown < max;
        li.hidden = !show;
        if (show) shown++;
      });
      box.hidden = shown === 0 || !(cart && cart.item_count > 0);
    });
  }
  function initUpsell() {
    document.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-upsell-add]');
      if (!btn) return;
      btn.disabled = true;
      btn.classList.add('is-busy');
      json('/cart/add.js', { method: 'POST', credentials: 'same-origin', body: { items: [{ id: parseInt(btn.getAttribute('data-upsell-add'), 10), quantity: 1 }] } })
        .then(function () {
          if (document.body.classList.contains('template-cart')) { window.location.reload(); return; }
          return refreshCart();
        })
        .catch(function () { return refreshCart(); })
        .then(function () { btn.disabled = false; btn.classList.remove('is-busy'); });
    });
    if ($('[data-upsell]')) {
      if (document.body.classList.contains('template-cart') || (window.MerryCrate && window.MerryCrate.cartCount) > 0) refreshCart();
    }
  }
  function refreshCart() {
    return json('/cart.js', { credentials: 'same-origin' }).then(renderCart).catch(function () { return null; });
  }
  function changeLine(key, qty) {
    var drawer = document.getElementById('CartDrawer');
    if (drawer) drawer.classList.add('is-busy');
    return json('/cart/change.js', { method: 'POST', credentials: 'same-origin', body: { id: key, quantity: qty } })
      .then(renderCart)
      .catch(function () { return refreshCart(); })
      .then(function () { if (drawer) drawer.classList.remove('is-busy'); });
  }
  function initCartDrawer() {
    document.addEventListener('click', function (e) {
      var row = e.target.closest('.cd__it');
      if (!row) return;
      var key = row.getAttribute('data-key');
      var qtyEl = $('.cd__q span', row);
      var qty = parseInt(qtyEl ? qtyEl.textContent : '1', 10) || 1;
      var ch = e.target.closest('[data-line-change]');
      if (ch) { changeLine(key, Math.max(0, qty + parseInt(ch.getAttribute('data-line-change'), 10))); return; }
      if (e.target.closest('[data-line-remove-key]')) changeLine(key, 0);
    });
    if ((window.MerryCrate && window.MerryCrate.cartCount) > 0) refreshCart();
  }
  function initCartPage() {
    var form = $('[data-cart-form]');
    if (!form) return;
    $$('[data-line-remove]', form).forEach(function (btn) {
      btn.addEventListener('click', function () {
        var input = $('[data-line-qty]', btn.parentNode);
        if (input) input.value = 0;
        var upd = document.createElement('input');
        upd.type = 'hidden'; upd.name = 'update'; upd.value = '1';
        form.appendChild(upd);
        form.submit();
      });
    });
  }

  /* ---------- Fiche produit (structure DoodlePuff) : galerie, cartes variantes + options en plus, ajout AJAX, barre collante ---------- */
  function initProduct() {
    var root = $('[data-pp]');
    if (!root) return;
    // Galerie : défilement à aimantation, flèches, compteur n / N, vignettes
    var slides = $('[data-pp-slides]', root);
    var idx = $('[data-pp-idx]', root);
    var thumbs = $$('[data-pp-thumbs] button', root);
    var goTo = function (i) { if (slides) slides.scrollTo({ left: i * slides.clientWidth, behavior: 'smooth' }); };
    if (slides) {
      slides.addEventListener('scroll', function () {
        var i = Math.round(slides.scrollLeft / slides.clientWidth);
        if (idx) idx.textContent = i + 1;
        thumbs.forEach(function (b, k) { b.classList.toggle('on', k === i); });
        var th = thumbs[i];
        if (th && th.parentNode) {
          var box = th.parentNode;
          var l = th.offsetLeft - box.offsetLeft;
          if (l < box.scrollLeft || l + th.offsetWidth > box.scrollLeft + box.clientWidth) box.scrollTo({ left: l - 14, behavior: 'smooth' });
        }
      }, { passive: true });
      thumbs.forEach(function (b) { b.addEventListener('click', function () { goTo(+b.getAttribute('data-i')); }); });
      $$('.pp-arr', root).forEach(function (b) {
        b.addEventListener('click', function () {
          var n = slides.children.length;
          var i = Math.round(slides.scrollLeft / slides.clientWidth) + (+b.getAttribute('data-dir'));
          if (i < 0) i = n - 1;
          if (i >= n) i = 0;
          goTo(i);
        });
      });
    }

    var form = $('#product-form');
    var idInput = $('[data-pp-id]', root);
    var btn = $('[data-pp-btn]', root);
    var label = $('[data-pp-label]', root);
    var msg = $('[data-pp-msg]', root);
    var sticky = $('[data-pp-sticky]');
    var sbtn = sticky ? $('[data-pp-sbtn]', sticky) : null;
    var adds = $('[data-pp-adds]', root);
    var cards = $$('.pp-b', root);

    // Cartes variantes (radios) : prix, prix barré, -xx %, id, ?variant=, options en plus sous la carte choisie
    var pick = function (c, updateUrl) {
      if (!c || c.getAttribute('aria-disabled') === 'true') return;
      cards.forEach(function (x) { var on = x === c; x.classList.toggle('on', on); x.setAttribute('aria-checked', on ? 'true' : 'false'); });
      if (idInput) idInput.value = c.getAttribute('data-id');
      if (adds) $('.pp-bslot', c).appendChild(adds);
      var price = c.getAttribute('data-price'), cmp = c.getAttribute('data-cmp'), pct = c.getAttribute('data-pct');
      $$('[data-pp-price]').forEach(function (el) { el.textContent = price; });
      $$('[data-pp-cmp]').forEach(function (el) { el.textContent = cmp; el.hidden = !cmp; });
      $$('[data-pp-save]').forEach(function (el) { el.textContent = '-' + pct + ' %'; el.hidden = !cmp; });
      var ok = c.getAttribute('data-available') === '1';
      [btn, sbtn].forEach(function (b) { if (b) b.disabled = !ok; });
      if (label) label.textContent = ok ? label.getAttribute('data-label') : 'Épuisé';
      var img = c.getAttribute('data-img');
      if (img !== '' && img != null) goTo(+img);
      if (updateUrl && window.history && history.replaceState) {
        var url = new URL(window.location.href);
        url.searchParams.set('variant', c.getAttribute('data-id'));
        history.replaceState(null, '', url.toString());
      }
    };
    cards.forEach(function (c) {
      c.addEventListener('click', function (e) { if (e.target.closest('.pp-adds')) return; pick(c, true); });
      c.addEventListener('keydown', function (e) {
        var i = cards.indexOf(c), n = null;
        if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); pick(c, true); return; }
        if (e.key === 'ArrowDown' || e.key === 'ArrowRight') n = cards[(i + 1) % cards.length];
        if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') n = cards[(i - 1 + cards.length) % cards.length];
        if (n) { e.preventDefault(); n.focus(); pick(n, true); }
      });
    });
    if (cards.length) pick(cards.filter(function (c) { return c.classList.contains('on'); })[0] || cards[0], false);
    else if (adds && form) form.parentNode.insertBefore(adds, form);

    // Ajout au panier AJAX (variante + options cochées), puis ouverture du tiroir
    if (form) form.addEventListener('submit', function (e) {
      e.preventDefault();
      var submitter = e.submitter || btn;
      var items = [{ id: Number(idInput ? idInput.value : form.querySelector('[name="id"]').value), quantity: 1 }];
      $$('.pp-addon:checked', root).forEach(function (a) { items.push({ id: Number(a.value), quantity: 1 }); });
      if (msg) msg.textContent = '';
      [btn, sbtn].forEach(function (b) { if (b) { b.classList.add('is-loading'); b.setAttribute('aria-busy', 'true'); } });
      json('/cart/add.js', { method: 'POST', credentials: 'same-origin', body: { items: items } })
        .then(function () { return refreshCart(); })
        .then(function () {
          var d = document.getElementById('CartDrawer');
          if (d) openDrawer(d, submitter); else window.location.href = CART_URL;
        })
        .catch(function (err) { if (msg) msg.textContent = err.message; })
        .then(function () { [btn, sbtn].forEach(function (b) { if (b) { b.classList.remove('is-loading'); b.removeAttribute('aria-busy'); } }); });
    });

    // Barre collante : visible quand le bouton principal est sorti de l'écran vers le haut
    if (sticky && btn && 'IntersectionObserver' in window) {
      new IntersectionObserver(function (entries) {
        var en = entries[0];
        var show = !en.isIntersecting && en.boundingClientRect.top < 0;
        sticky.classList.toggle('show', show);
        sticky.setAttribute('aria-hidden', show ? 'false' : 'true');
        if (sbtn) sbtn.tabIndex = show ? 0 : -1;
      }).observe(btn);
    }
  }

  /* ---------- Collection : tri ---------- */
  function initSort() {
    $$('[data-sort-select]').forEach(function (sel) {
      sel.addEventListener('change', function () {
        var url = new URL(window.location.href);
        url.searchParams.set('sort_by', sel.value);
        url.searchParams.delete('page');
        window.location.href = url.toString();
      });
    });
  }

  /* ---------- Formulaires : messages de confirmation (newsletter, contact) ---------- */
  function initForms() {
    var q = window.location.search;
    var hash = window.location.hash.replace('#', '');
    if (/customer_posted=true/.test(q)) {
      var forms = $$('form').filter(function (f) { return $('[data-news-ok]', f); });
      var target = forms.filter(function (f) { return hash && f.id === hash; });
      (target.length ? target : forms.slice(0, 1)).forEach(function (f) {
        var ok = $('[data-news-ok]', f);
        ok.hidden = false;
        var field = $('input[type="email"]', f);
        if (field) field.value = '';
        if (target.length) f.scrollIntoView({ block: 'center' });
      });
    }
    if (/contact_posted=true/.test(q)) {
      $$('[data-contact-ok]').forEach(function (ok) { ok.hidden = false; ok.scrollIntoView({ block: 'center' }); });
    }
    // Newsletter : bouton en chargement pendant l'envoi
    $$('form').forEach(function (f) {
      if (!$('[data-news-ok]', f)) return;
      f.addEventListener('submit', function () {
        var b = $('button[type="submit"]', f);
        if (b && b.classList.contains('btn')) b.classList.add('is-loading');
      });
    });
  }

  /* ---------- Révélation au défilement + retour en haut ---------- */
  function initReveal() {
    var els = $$('.reveal');
    if (!('IntersectionObserver' in window)) { els.forEach(function (el) { el.classList.add('is-visible'); }); return; }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) { en.target.classList.add('is-visible'); io.unobserve(en.target); }
      });
    }, { rootMargin: '0px 0px -40px 0px' });
    els.forEach(function (el) { io.observe(el); });
  }
  function initScrollTop() {
    var st = $('[data-scroll-top]');
    if (!st) return;
    var btn = $('button', st);
    var on = function () {
      var show = window.scrollY > 600;
      st.classList.toggle('is-visible', show);
      btn.tabIndex = show ? 0 : -1;
    };
    window.addEventListener('scroll', on, { passive: true });
    on();
    btn.addEventListener('click', function () {
      window.scrollTo({ top: 0, behavior: 'smooth' });
      var main = document.getElementById('MainContent');
      if (main) main.focus({ preventScroll: true });
    });
  }

  /* Vidéos muettes : lecture quand visibles, pause sinon */
  function initAutoplay() {
    var vids = $$('video[data-autoplay]');
    if (!vids.length) return;
    if (!('IntersectionObserver' in window)) { vids.forEach(function (v) { v.preload = 'auto'; v.play && v.play().catch(function () {}); }); return; }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        var v = e.target;
        if (e.isIntersecting) { v.preload = 'auto'; var p = v.play(); if (p && p.catch) p.catch(function () {}); }
        else v.pause();
      });
    }, { threshold: 0.35 });
    vids.forEach(function (v) { v.muted = true; io.observe(v); });
  }
  /* Carrousel des slides vidéo */
  function initVids() {
    $$('[data-vids]').forEach(function (box) {
      var track = $('[data-vids-track]', box);
      if (!track) return;
      function step(dir) {
        var it = track.querySelector('.vids__it');
        var w = it ? it.getBoundingClientRect().width + 16 : track.clientWidth * 0.8;
        track.scrollBy({ left: dir * w, behavior: 'smooth' });
      }
      var prev = $('[data-vids-prev]', box), next = $('[data-vids-next]', box);
      if (prev) prev.addEventListener('click', function () { step(-1); });
      if (next) next.addEventListener('click', function () { step(1); });
      function sync() {
        var max = track.scrollWidth - track.clientWidth - 2;
        box.classList.toggle('is-static', max <= 0);
        if (prev) prev.disabled = track.scrollLeft <= 2;
        if (next) next.disabled = track.scrollLeft >= max;
      }
      track.addEventListener('scroll', sync, { passive: true });
      window.addEventListener('resize', sync);
      sync();
    });
  }
  /* Avant / après à curseur */
  function initBA() {
    $$('[data-ba]').forEach(function (box) {
      var r = $('[data-ba-range]', box);
      if (!r) return;
      function set() { box.style.setProperty('--pos', r.value + '%'); }
      r.addEventListener('input', set);
      set();
    });
  }
  function init() {
    initXmasDays();
    initCountdowns();
    initAnnouncement();
    initDrawers();
    initHeader();
    initCartDrawer();
    initCartPage();
    initUpsell();
    initVids();
    initBA();
    initAutoplay();
    initProduct();
    initSort();
    initForms();
    initReveal();
    initScrollTop();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
