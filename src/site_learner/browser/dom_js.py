"""JavaScript run inside the page. Shared helpers + entry points.

Kept free of layout-only APIs where possible so it also works in Lightpanda
(checkVisibility / innerText are used when present, with fallbacks).
"""

HELPERS = r"""
const SL_REF = 'data-sl-ref';
const txt = (s) => (s || '').replace(/\s+/g, ' ').trim();
const esc = (s) => (window.CSS && CSS.escape) ? CSS.escape(s) : String(s).replace(/["\\]/g, '\\$&');

const implicitRole = (el) => {
  const explicit = el.getAttribute('role');
  if (explicit) return explicit.split(/\s+/)[0];
  const t = el.tagName.toLowerCase();
  if (t === 'a') return el.hasAttribute('href') ? 'link' : 'generic';
  if (t === 'button' || t === 'summary') return 'button';
  if (t === 'select') return (el.multiple || el.size > 1) ? 'listbox' : 'combobox';
  if (t === 'textarea') return 'textbox';
  if (t === 'input') {
    const ty = (el.getAttribute('type') || 'text').toLowerCase();
    const map = {search: 'searchbox', checkbox: 'checkbox', radio: 'radio', submit: 'button',
                 button: 'button', reset: 'button', image: 'button', number: 'spinbutton',
                 range: 'slider', email: 'textbox', tel: 'textbox', url: 'textbox', text: 'textbox'};
    if (ty === 'password') return 'generic';  // no ARIA role for password inputs
    return map[ty] || 'textbox';
  }
  return 'generic';
};

const labelText = (label, el) => {
  let s = label.textContent || '';
  if (el && label.contains(el)) s = s.replace(el.textContent || '', ' ');
  return txt(s);
};

const nameOf = (el) => {
  const al = el.getAttribute('aria-label');
  if (al && txt(al)) return txt(al);
  const lb = el.getAttribute('aria-labelledby');
  if (lb) {
    const s = lb.split(/\s+/).map((id) => document.getElementById(id)).filter(Boolean)
      .map((e) => e.textContent).join(' ');
    if (txt(s)) return txt(s);
  }
  const t = el.tagName.toLowerCase();
  if (t === 'input' || t === 'select' || t === 'textarea') {
    const ty = (el.getAttribute('type') || '').toLowerCase();
    if (['submit', 'button', 'reset'].includes(ty)) return txt(el.value || (ty === 'submit' ? 'Submit' : ''));
    if (ty === 'image') return txt(el.getAttribute('alt') || 'Submit');
    if (el.id) {
      const l = document.querySelector('label[for="' + esc(el.id) + '"]');
      if (l) return labelText(l, el);
    }
    const wrap = el.closest('label');
    if (wrap) return labelText(wrap, el);
    return txt(el.getAttribute('placeholder') || el.getAttribute('title') || '');
  }
  let s = txt(el.innerText !== undefined && el.innerText !== '' ? el.innerText : el.textContent);
  if (!s) {
    const img = el.querySelector('img[alt]');
    if (img) s = txt(img.getAttribute('alt'));
  }
  return s || txt(el.getAttribute('title') || '');
};

const isVisible = (el) => {
  if (typeof el.checkVisibility === 'function') {
    try { return el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}); } catch (e) {}
  }
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
    const cs = window.getComputedStyle ? getComputedStyle(n) : null;
    if (cs && (cs.display === 'none' || cs.visibility === 'hidden')) return false;
    if (n.hidden) return false;
  }
  return true;
};

const cssPath = (el) => {
  if (el.id && !/\d{4,}/.test(el.id)) return '#' + esc(el.id);
  const tid = el.getAttribute('data-testid');
  if (tid) return '[data-testid="' + tid + '"]';
  const t = el.tagName.toLowerCase();
  const nm = el.getAttribute('name');
  if (nm) {
    const s = t + '[name="' + nm + '"]';
    if (document.querySelectorAll(s).length === 1) return s;
  }
  const parts = [];
  let n = el;
  while (n && n.nodeType === 1 && n !== document.body && parts.length < 5) {
    let p = n.tagName.toLowerCase();
    if (n.id && !/\d{4,}/.test(n.id)) { parts.unshift('#' + esc(n.id)); break; }
    const parent = n.parentElement;
    if (parent) {
      const sib = Array.from(parent.children).filter((c) => c.tagName === n.tagName);
      if (sib.length > 1) p += ':nth-of-type(' + (sib.indexOf(n) + 1) + ')';
    }
    parts.unshift(p);
    n = parent;
  }
  return parts.join(' > ');
};

const PAYMENT_RE = /(card|cc-?num|cvc|cvv|iban|expiry|exp-?date|security.?code)/i;
const isPaymentField = (el) => {
  const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
  if (ac.startsWith('cc-')) return true;
  return PAYMENT_RE.test((el.getAttribute('name') || '') + ' ' + (el.id || ''));
};
const isSensitive = (el) => {
  const ty = (el.getAttribute('type') || '').toLowerCase();
  return ty === 'password' || isPaymentField(el);
};
const formFlags = (form) => {
  if (!form) return {in_form: false, form_has_password: false, form_has_payment: false};
  const inputs = Array.from(form.querySelectorAll('input, select, textarea'));
  return {
    in_form: true,
    form_has_password: inputs.some((i) => (i.getAttribute('type') || '').toLowerCase() === 'password'),
    form_has_payment: inputs.some(isPaymentField),
  };
};

const isSubmit = (el) => {
  const t = el.tagName.toLowerCase();
  const ty = (el.getAttribute('type') || '').toLowerCase();
  if (t === 'button') return (ty === '' || ty === 'submit') && !!el.form;
  if (t === 'input') return ty === 'submit' || ty === 'image';
  return false;
};

const describe = (el) => {
  const f = formFlags(el.form || el.closest('form'));
  return Object.assign({
    tag: el.tagName.toLowerCase(),
    role: implicitRole(el),
    name: nameOf(el),
    testid: el.getAttribute('data-testid') || '',
    type: (el.getAttribute('type') || '').toLowerCase(),
    id: el.id || '',
    href: el.getAttribute('href') || '',
    is_submit: isSubmit(el),
  }, f);
};

// The element whose activation an Enter key press in `el` would trigger.
const submitterFor = (el) => {
  const form = el && (el.form || (el.closest && el.closest('form')));
  if (!form) return null;
  return form.querySelector('button:not([type=button]):not([type=reset]), input[type=submit], input[type=image]') || form;
};
"""

SNAPSHOT_JS = (
    "(opts) => {"
    + HELPERS
    + r"""
  const SEL = 'a[href], button, input:not([type=hidden]), select, textarea, summary, '
    + '[role=button], [role=link], [role=checkbox], [role=radio], [role=tab], [role=menuitem], '
    + '[role=option], [role=switch], [role=combobox], [role=searchbox], [role=textbox], '
    + '[contenteditable=""], [contenteditable=true], [onclick]';
  if (!window.__slRefSeq) window.__slRefSeq = 0;
  const elements = [];
  let skipped = 0;
  for (const el of document.querySelectorAll(SEL)) {
    const visible = isVisible(el);
    if (!visible && !opts.includeHidden) continue;
    if (elements.length >= opts.maxElements) { skipped++; continue; }
    let ref = el.getAttribute(SL_REF);
    if (!ref) { ref = 'e' + (++window.__slRefSeq); el.setAttribute(SL_REF, ref); }
    const d = describe(el);
    const item = {
      ref, role: d.role, name: d.name.slice(0, 120), tag: d.tag, type: d.type,
      testid: d.testid, href: d.href, css: cssPath(el), visible,
      disabled: !!el.disabled, sensitive: isSensitive(el),
      value: null, checked: null, options: null,
      name_attr: el.getAttribute('name') || '',
    };
    if (d.tag === 'select') {
      item.options = Array.from(el.options).slice(0, 30).map((o) => ({value: o.value, label: txt(o.textContent)}));
      const sel = el.options[el.selectedIndex];
      item.value = sel ? sel.value : null;
    } else if (d.type === 'checkbox' || d.type === 'radio') {
      item.checked = !!el.checked;
    } else if ((d.tag === 'input' || d.tag === 'textarea') && !item.sensitive) {
      item.value = (el.value || '').slice(0, 200);
    }
    elements.push(item);
  }
  const body = document.body;
  let text = body ? (typeof body.innerText === 'string' && body.innerText.trim() ? body.innerText : body.textContent) : '';
  text = (text || '').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
  const truncated = text.length > opts.maxText;
  if (truncated) text = text.slice(0, opts.maxText);
  const allInputs = Array.from(document.querySelectorAll('input, select, textarea'));
  return {
    url: location.href, title: document.title, elements, text, truncated,
    skipped_elements: skipped,
    has_password_field: allInputs.some((i) => (i.getAttribute('type') || '').toLowerCase() === 'password'),
    has_payment_field: allInputs.some(isPaymentField),
  };
}"""
)

DESCRIBE_JS = "(el) => {" + HELPERS + "\n  return describe(el);\n}"

# Returns the element an Enter press on `el` would activate (submit button or
# the form itself), or null if `el` is not inside a form.
SUBMITTER_JS = "(el) => {" + HELPERS + "\n  return submitterFor(el);\n}"

PAGE_TEXT_JS = r"""() => {
  const b = document.body;
  if (!b) return '';
  const clone = b.cloneNode(true);
  for (const n of clone.querySelectorAll('script, style, noscript, template')) n.remove();
  return (clone.textContent || '').replace(/\s+/g, ' ').trim();
}"""

BLOCK_PROBE_JS = r"""() => ({
  title: document.title || '',
  text: ((document.body && document.body.textContent) || '').replace(/\s+/g, ' ').trim().slice(0, 3000),
  captcha_widget: !!document.querySelector(
    '.g-recaptcha, .h-captcha, iframe[src*="recaptcha"], iframe[src*="hcaptcha"], '
    + 'iframe[src*="challenges.cloudflare"], #challenge-form, #cf-challenge-running, [data-sitekey]'),
})"""

HOVER_FEATURES_JS = r"""() => {
  const found = [];
  const visit = (rules) => {
    for (const r of rules) {
      try {
        if (r.cssRules && !r.selectorText) { visit(r.cssRules); continue; }
        const sel = r.selectorText || '';
        if (!sel.includes(':hover')) continue;
        const st = r.style;
        const reveals = (st.display && st.display !== 'none')
          || (st.visibility && st.visibility !== 'hidden')
          || (st.opacity && st.opacity !== '0');
        if (!reveals) continue;
        // only count rules that reveal something containing links or buttons
        const targetSel = sel.split(',').map((s) => s.replace(/:hover/g, '')).join(',');
        let hasControls = false;
        try {
          hasControls = Array.from(document.querySelectorAll(targetSel))
            .some((el) => el.matches('a[href], button') || el.querySelector('a[href], button'));
        } catch (e) {}
        if (hasControls) found.push('hover menu: ' + sel);
      } catch (e) {}
    }
  };
  for (const sheet of Array.from(document.styleSheets)) {
    try { visit(sheet.cssRules); } catch (e) {}
  }
  return found;
}"""
