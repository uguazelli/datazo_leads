const state = {
  health: null,
  clients: [],
  editingClientId: null,
  sidebarClientFilter: 'all',
  batches: [],
  activeBatch: null,
  activeStep: 1,
  domFilter: 'all',
  domQuery: '',
  compFilter: 'all',
  compQuery: '',
  leadFilter: 'delivered',
  leadQuery: '',
  leadsById: {},
  pickingSignalLeadId: null,
  sse: null,
  replacePreviewText: '',
};

const COST_PER_ICP = 0.0004;
const COST_PER_REOON = 0.001;
const COST_PER_BOUNCEBAN = 0.008;

const ICONS = {
  check: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>',
  extLink: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>',
  copy: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>',
  briefcase: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="20" height="14" x="2" y="7" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/></svg>',
  megaphone: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m3 11 18-5v12L3 14v-3z"/><path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/></svg>',
  trend: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="22 7 13.5 15.5 8.5 10.5 2 17"/><polyline points="16 7 22 7 22 13"/></svg>',
  globe: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/></svg>',
  layers: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>',
  userCheck: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><polyline points="16 11 18 13 22 9"/></svg>',
  shield: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
};

const SIGNAL_CAT_META = {
  'hiring-specific': { label: 'Hiring', cls: 'tag-blue', icon: ICONS.briefcase },
  'active-ads': { label: 'Active ads', cls: 'tag-purple', icon: ICONS.megaphone },
  'job-change': { label: 'Role change', cls: 'tag-teal', icon: ICONS.userCheck },
  'funding': { label: 'Funding', cls: 'tag-green', icon: ICONS.trend },
  'website-hook': { label: 'Website', cls: 'tag-amber', icon: ICONS.globe },
  'paid-pixels': { label: 'Ad pixels', cls: 'tag-purple', icon: ICONS.megaphone },
  'hiring': { label: 'Hiring', cls: 'tag-blue', icon: ICONS.briefcase },
  'tech-ads': { label: 'Tech', cls: '', icon: ICONS.layers },
  'context': { label: 'Context', cls: '', icon: '' },
};

const TIP_ICON = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/></svg>';

const REQ_LABELS = {
  required: 'Required',
  recommended: 'Recommended',
  optional: 'Optional',
};

const COST_LABELS = {
  free: 'Free',
  freemium: 'Freemium',
  paid: 'Paid',
};

function tipMarkup(tipId, label, helpText) {
  return (
    `<button type="button" class="tip-btn" data-tip-for="${esc(tipId)}" popovertarget="${esc(tipId)}" popovertargetaction="show" aria-label="About ${esc(label)}" aria-expanded="false">${TIP_ICON}</button>` +
    `<div id="${esc(tipId)}" popover="hint" role="tooltip" class="tip-pop">${esc(helpText)}</div>`
  );
}

const DEDUP_MODE_LABELS = {
  exclude_company: 'Block delivered companies',
  cumulative_cap: 'Cumulative cap across weeks',
  person_only: 'Block delivered people only',
};

function formatUsd(amount) {
  if (!amount || amount <= 0) return '$0.00';
  if (amount < 0.01) return '<$0.01';
  return `$${amount.toFixed(2)}`;
}

function safeHttpUrl(url) {
  const raw = String(url || '').trim();
  return /^https?:\/\//i.test(raw) ? raw : '';
}

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

let toastTimer = null;
function toast(message, isError = false) {
  const el = $('toast');
  el.textContent = message;
  el.classList.toggle('is-error', isError);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 4000);
}

/* Native <dialog> confirmation replacing browser confirm() */
function confirmAction({ title, message, confirmLabel = 'Delete' }) {
  return new Promise((resolve) => {
    const dlg = $('confirmDialog');
    $('confirmTitle').textContent = title;
    $('confirmMessage').textContent = message;
    $('confirmOkBtn').textContent = confirmLabel;

    let resolved = false;
    const finish = (val) => {
      if (resolved) return;
      resolved = true;
      $('confirmOkBtn').removeEventListener('click', onOk);
      $('confirmCancelBtn').removeEventListener('click', onCancel);
      dlg.removeEventListener('close', onClose);
      if (dlg.open) dlg.close();
      resolve(val);
    };
    const onOk = () => finish(true);
    const onCancel = () => finish(false);
    const onClose = () => finish(false);

    $('confirmOkBtn').addEventListener('click', onOk);
    $('confirmCancelBtn').addEventListener('click', onCancel);
    dlg.addEventListener('close', onClose);
    dlg.showModal();
  });
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: opts.body instanceof FormData ? {} : { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data.detail) detail = data.detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

/* ---------------------------------------------------------------------------
 * Modern overlays: native <dialog> light-dismiss & [popover="hint"] positioning
 * --------------------------------------------------------------------------- */
function hydrateFieldGuidance() {
  document.querySelectorAll('.field[data-field-req], .field[data-field-help]').forEach((field) => {
    if (field.dataset.hydrated === '1') return;
    const req = field.dataset.fieldReq || '';
    const help = field.dataset.fieldHelp || '';

    let head = field.querySelector(':scope > .field-head');
    if (!head) {
      head = document.createElement('div');
      head.className = 'field-head';
      const label = field.querySelector(':scope > label');
      if (label) {
        head.appendChild(label);
      }
      field.insertBefore(head, field.firstChild);
    }

    const label = head.querySelector('label');
    if (label && !label.classList.contains('checkbox-row')) {
      label.classList.add('field-label');
    }

    const controlId = label?.htmlFor || label?.querySelector('input, select, textarea')?.id || '';
    const labelText = (label?.textContent || '').replace(/\s+/g, ' ').trim();
    const tipId = controlId ? `tip-${controlId}` : `tip-field-${Math.random().toString(36).slice(2, 8)}`;

    const meta = document.createElement('span');
    meta.className = 'field-meta';
    const badgeHtml = req && REQ_LABELS[req] ? `<span class="req-badge req-${esc(req)}">${esc(REQ_LABELS[req])}</span>` : '';
    const tipHtml = help ? tipMarkup(tipId, labelText || 'this field', help) : '';
    meta.innerHTML = badgeHtml + tipHtml;

    const actionBtn = head.querySelector('.link-btn');
    if (actionBtn) {
      const rightGroup = document.createElement('span');
      rightGroup.className = 'field-head-right';
      rightGroup.appendChild(actionBtn);
      rightGroup.appendChild(meta);
      head.appendChild(rightGroup);
    } else {
      head.appendChild(meta);
    }

    field.dataset.hydrated = '1';
  });
}

function setupModernOverlays() {
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener('pointerdown', (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener('pointerup', (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    }
  }

  const probe = document.createElement('div');
  probe.setAttribute('popover', 'hint');
  if (probe.popover !== 'hint') {
    document.addEventListener(
      'beforetoggle',
      ({ target, newState }) => {
        if (
          newState === 'open' &&
          target.getAttribute('popover') === 'hint' &&
          document.querySelector(`[popovertarget="${CSS.escape(target.id)}"]`)
        ) {
          target.setAttribute('popover', 'auto');
        }
      },
      true
    );
  }

  const positionTip = (trigger, tip) => {
    const rect = trigger.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    const margin = 10;
    let top = rect.top - tipRect.height - 8;
    if (top < margin) top = rect.bottom + 8;
    let left = rect.left + rect.width / 2 - tipRect.width / 2;
    left = Math.max(margin, Math.min(left, window.innerWidth - tipRect.width - margin));
    tip.style.top = `${Math.round(top)}px`;
    tip.style.left = `${Math.round(left)}px`;
  };

  const closeTimers = new WeakMap();
  const pinnedTips = new WeakSet();
  const hoveredElements = new WeakSet();

  const findTrigger = (tip) => document.querySelector(`[data-tip-for="${CSS.escape(tip.id)}"]`);
  const findTip = (btn) => document.getElementById(btn.dataset.tipFor || '');

  const cancelClose = (tip) => {
    const t = closeTimers.get(tip);
    if (t) {
      clearTimeout(t);
      closeTimers.delete(tip);
    }
  };

  const showTip = (btn, tip) => {
    cancelClose(tip);
    if (typeof tip.showPopover === 'function' && !tip.matches(':popover-open')) {
      try {
        tip.showPopover();
      } catch (_) {}
    }
    positionTip(btn, tip);
  };

  const hideTip = (tip) => {
    cancelClose(tip);
    if (typeof tip.hidePopover === 'function' && tip.matches(':popover-open')) {
      try {
        tip.hidePopover();
      } catch (_) {}
    }
  };

  const scheduleClose = (tip) => {
    cancelClose(tip);
    const btn = findTrigger(tip);
    if (pinnedTips.has(tip) || (btn && document.activeElement === btn)) return;
    const t = setTimeout(() => {
      closeTimers.delete(tip);
      const currentBtn = findTrigger(tip);
      if (pinnedTips.has(tip) || (currentBtn && document.activeElement === currentBtn)) return;
      if (hoveredElements.has(tip) || (currentBtn && hoveredElements.has(currentBtn))) return;
      hideTip(tip);
    }, 120);
    closeTimers.set(tip, t);
  };

  document.addEventListener(
    'toggle',
    (e) => {
      const tip = e.target;
      if (!(tip instanceof HTMLElement) || !tip.classList.contains('tip-pop')) return;
      const trigger = findTrigger(tip);
      if (e.newState === 'open') {
        if (trigger) {
          trigger.setAttribute('aria-expanded', 'true');
          positionTip(trigger, tip);
        }
      } else {
        if (trigger) trigger.setAttribute('aria-expanded', 'false');
        pinnedTips.delete(tip);
        cancelClose(tip);
      }
    },
    true
  );

  document.addEventListener(
    'pointerenter',
    (e) => {
      if (!(e.target instanceof Element)) return;
      const btn = e.target.closest('.tip-btn');
      if (btn) {
        hoveredElements.add(btn);
        const tip = findTip(btn);
        if (tip) showTip(btn, tip);
        return;
      }
      const tip = e.target.closest('.tip-pop');
      if (tip) {
        hoveredElements.add(tip);
        cancelClose(tip);
      }
    },
    true
  );

  document.addEventListener(
    'pointerleave',
    (e) => {
      if (!(e.target instanceof Element)) return;
      const btn = e.target.closest('.tip-btn');
      if (btn) {
        hoveredElements.delete(btn);
        const tip = findTip(btn);
        if (tip) scheduleClose(tip);
        return;
      }
      const tip = e.target.closest('.tip-pop');
      if (tip) {
        hoveredElements.delete(tip);
        scheduleClose(tip);
      }
    },
    true
  );

  document.addEventListener(
    'click',
    (e) => {
      const btn = e.target instanceof Element ? e.target.closest('.tip-btn') : null;
      if (!btn) return;
      const tip = findTip(btn);
      if (!tip) return;
      pinnedTips.add(tip);
      showTip(btn, tip);
    },
    true
  );

  document.addEventListener(
    'focusin',
    (e) => {
      const btn = e.target instanceof Element ? e.target.closest('.tip-btn') : null;
      if (!btn) return;
      const tip = findTip(btn);
      if (!tip) return;
      pinnedTips.add(tip);
      showTip(btn, tip);
    },
    true
  );

  document.addEventListener(
    'focusout',
    (e) => {
      const btn = e.target instanceof Element ? e.target.closest('.tip-btn') : null;
      if (!btn) return;
      const tip = findTip(btn);
      if (!tip) return;
      pinnedTips.delete(tip);
      if (hoveredElements.has(btn) || hoveredElements.has(tip)) return;
      hideTip(tip);
    },
    true
  );
}

/* ---------------------------------------------------------------------------
 * Required-field feedback (WCAG + :user-invalid ARIA bridge)
 * --------------------------------------------------------------------------- */
const supportsUserInvalid = typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('selector(:user-invalid)');
const dirtyFields = new WeakSet();
let announceTimer = null;

function isControlEl(el) {
  return el instanceof HTMLInputElement || el instanceof HTMLSelectElement || el instanceof HTMLTextAreaElement;
}

function syncFieldAria(el) {
  if (!isControlEl(el) || !el.dataset.error) return;
  const errId = el.dataset.error;
  const invalid = supportsUserInvalid
    ? el.matches(':user-invalid') || el.classList.contains('user-invalid-fallback')
    : el.classList.contains('user-invalid-fallback');
  el.setAttribute('aria-invalid', invalid ? 'true' : 'false');

  const ids = new Set((el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean));
  if (invalid) {
    ids.add(errId);
  } else {
    ids.delete(errId);
  }
  if (ids.size > 0) {
    el.setAttribute('aria-describedby', [...ids].join(' '));
  } else {
    el.removeAttribute('aria-describedby');
  }
}

function markFieldInvalid(el) {
  if (!isControlEl(el)) return;
  el.classList.add('user-invalid-fallback');
  syncFieldAria(el);
  announceFieldError(el);
}

function clearFieldValidation(root) {
  if (!root) return;
  root.querySelectorAll('[data-error]').forEach((el) => {
    el.classList.remove('user-invalid-fallback');
    dirtyFields.delete(el);
    syncFieldAria(el);
  });
}

function announceFieldError(el) {
  const announcer = $('fieldErrorAnnouncer');
  const errEl = el.dataset.error ? $(el.dataset.error) : null;
  if (!announcer || !errEl) return;
  const msg = errEl.textContent.trim();
  if (!msg) return;
  if (announceTimer) clearTimeout(announceTimer);
  announcer.textContent = '';
  announceTimer = setTimeout(() => {
    announcer.textContent = msg;
  }, 500);
}

function setupFieldValidation() {
  document.querySelectorAll('[data-error]').forEach((el) => {
    if (isControlEl(el)) el.setAttribute('aria-invalid', 'false');
  });

  document.addEventListener(
    'input',
    (e) => {
      const el = e.target;
      if (!isControlEl(el) || !el.dataset.error) return;
      dirtyFields.add(el);
      if (el.validity.valid) el.classList.remove('user-invalid-fallback');
      syncFieldAria(el);
    },
    true
  );

  document.addEventListener(
    'change',
    (e) => {
      const el = e.target;
      if (!isControlEl(el) || !el.dataset.error) return;
      dirtyFields.add(el);
      if (el.validity.valid) el.classList.remove('user-invalid-fallback');
      syncFieldAria(el);
    },
    true
  );

  document.addEventListener(
    'blur',
    (e) => {
      const el = e.target;
      if (!isControlEl(el) || !el.dataset.error) return;
      if (!supportsUserInvalid && dirtyFields.has(el) && !el.validity.valid) {
        el.classList.add('user-invalid-fallback');
      }
      syncFieldAria(el);
      if (el.getAttribute('aria-invalid') === 'true') {
        announceFieldError(el);
      }
    },
    true
  );

  let focusingInvalid = false;
  document.addEventListener(
    'invalid',
    (e) => {
      const el = e.target;
      if (!isControlEl(el)) return;
      if (el.dataset.error) {
        el.classList.add('user-invalid-fallback');
        syncFieldAria(el);
      }
      if (!focusingInvalid) {
        focusingInvalid = true;
        queueMicrotask(() => {
          el.focus();
          focusingInvalid = false;
        });
      }
    },
    true
  );

  document.addEventListener(
    'reset',
    (e) => {
      const form = e.target;
      if (form instanceof HTMLFormElement) {
        queueMicrotask(() => clearFieldValidation(form));
      }
    },
    true
  );
}

/* ---------------------------------------------------------------------------
 * Step navigation & roving-tabindex keyboard support
 * --------------------------------------------------------------------------- */
function computeStepCompletion(stats) {
  if (!stats) return {};
  return {
    1: stats.raw_rows > 0,
    2: stats.unique_domains > 0 && stats.domains_pending === 0,
    3: stats.domains_alive > 0 && stats.icp_pending === 0,
    4:
      stats.icp_approved > 0 &&
      (stats.estimated_credits?.mv_calls ?? 0) === 0 &&
      stats.emails_verified + stats.emails_catch_all_safe + stats.emails_invalid + stats.emails_risky + stats.emails_catch_all_unverified > 0,
    5: stats.delivered > 0,
    6: stats.bounced > 0,
  };
}

function computeRecommendedStep(stats) {
  if (!stats || stats.raw_rows === 0) return 1;
  if (stats.domains_pending > 0) return 2;
  if (stats.domains_alive > 0 && stats.icp_pending > 0) return 3;
  if (stats.emails_verified + stats.emails_catch_all_safe === 0 && stats.icp_approved > 0) return 4;
  return 5;
}

function setActiveStep(stepNum, focusTab = false) {
  state.activeStep = Number(stepNum);
  for (let i = 1; i <= 6; i += 1) {
    const tab = $(`tab-step-${i}`);
    const panel = $(`panel-step-${i}`);
    const selected = i === state.activeStep;
    tab.setAttribute('aria-selected', selected ? 'true' : 'false');
    tab.setAttribute('tabindex', selected ? '0' : '-1');
    panel.hidden = !selected;
    if (selected && focusTab) tab.focus();
  }
  if (state.activeBatch) {
    if (state.activeStep === 2) loadDomains();
    if (state.activeStep === 3) loadCompanies();
    if (state.activeStep === 5) loadLeads();
  }
}

/* ---------------------------------------------------------------------------
 * Health, mode toggle & Settings dialog
 * --------------------------------------------------------------------------- */
function updateDryRunUI(enabled) {
  const btn = $('dryRunToggle');
  btn.classList.toggle('mode-dry', enabled);
  btn.classList.toggle('mode-live', !enabled);
  $('dryRunLabel').textContent = enabled ? 'Test mode (free)' : 'Live mode';
}

async function loadHealth() {
  state.health = await api('/api/health');
  updateDryRunUI(Boolean(state.health.dry_run));
  renderSettingsDialog();
}

function renderSettingsDialog() {
  if (!state.health) return;
  const i = state.health.integrations;
  const items = [
    {
      name: `Database (${i.database?.engine || 'postgresql'})`,
      ok: Boolean(i.database?.configured),
      hint: 'DATABASE_URL',
      req: 'required',
      cost: 'free',
      help: 'Stores clients, batches, leads, delivery memory, and shared 30-day/7-day caches. Required for the app to run.',
    },
    {
      name: 'Basic Auth (VPS protection)',
      ok: Boolean(i.basic_auth?.enabled),
      hint: i.basic_auth?.enabled ? 'Enabled via BASIC_AUTH_USER' : 'Optional: set BASIC_AUTH_USER/PASSWORD',
      req: 'recommended',
      cost: 'free',
      help: 'Password-protects the web UI and API when hosted online. Health checks remain public. Set BASIC_AUTH_USER and BASIC_AUTH_PASSWORD in .env.',
    },
    {
      name: `OpenRouter (${i.openrouter.model}${i.openrouter.disable_reasoning ? ', fast mode' : ''})`,
      ok: i.openrouter.configured,
      hint: 'OPENROUTER_API_KEY',
      req: 'required',
      cost: 'paid',
      help: 'Needed in Live mode for Step 3 ICP qualification and homepage hooks (~$0.0004/company with DeepSeek Flash fast mode). Test mode simulates it for free.',
    },
    {
      name: `Firecrawl (${i.firecrawl?.self_hosted ? 'self-hosted' : 'Cloud'}, ${i.firecrawl?.mode || 'fallback'})`,
      ok: Boolean(i.firecrawl?.enabled),
      hint: i.firecrawl?.self_hosted
        ? i.firecrawl.base_url
        : 'Optional fail-only fallback: FIRECRAWL_API_KEY',
      req: 'optional',
      cost: 'freemium',
      help: 'Only runs when free website checks hit Cloudflare/WAF blocks or empty JS-only pages (~1,000 free credits/mo on Cloud, or self-host). Without it, Step 2 uses free HTTP only.',
    },
    {
      name: `Reoon Email Verifier (${i.reoon.mode})`,
      ok: i.reoon.configured,
      hint: 'REOON_API_KEY',
      req: 'required',
      cost: 'paid',
      help: 'Primary bulk email verifier used in Step 4 Live mode (~$0.001/email). Test mode simulates it for free.',
    },
    {
      name: 'BounceBan (catch-all check)',
      ok: i.bounceban.configured,
      hint: 'BOUNCEBAN_API_KEY',
      req: 'optional',
      cost: 'paid',
      help: 'Second-pass check only for catch-all addresses Reoon cannot confirm (~$0.008/email). Leave blank to skip catch-alls and save money.',
    },
    {
      name: 'SearchApi (Google Ads Transparency)',
      ok: Boolean(i.searchapi?.configured),
      hint: 'SEARCHAPI_API_KEY',
      req: 'optional',
      cost: 'paid',
      help: 'Looks up exact active Google Ads counts and links in Step 5. Paid monthly subscription (from $40/mo after 100 free trial calls). Without it, free ad-pixel detection still runs.',
    },
    {
      name: 'Meta Ad Library (FB/IG ads)',
      ok: Boolean(i.meta_ad_library?.configured),
      hint: 'META_AD_LIBRARY_TOKEN',
      req: 'optional',
      cost: 'free',
      help: 'Free Meta Graph token, but Meta\'s API only returns commercial ads delivered in the EU/UK (not US/BR-only commercial ads). Leave blank unless you target EU/UK advertisers.',
    },
    {
      name: 'Google Sheets export',
      ok: i.google_sheets.configured,
      hint: i.google_sheets.client_email || i.google_sheets.service_account_file,
      req: 'optional',
      cost: 'free',
      help: 'Lets Step 5 and Step 6 push tabs directly to Google Sheets via a Service Account JSON file. Local 3-file CSV export works with zero setup.',
    },
  ];
  $('integrationsList').innerHTML = items
    .map(
      (it, idx) => `
      <div class="integ-row">
        <div class="integ-main">
          <div class="integ-title-row">
            <strong>${esc(it.name)}</strong>
            <span class="integ-badges">
              <span class="req-badge req-${esc(it.req)}">${esc(REQ_LABELS[it.req])}</span>
              <span class="cost-badge cost-${esc(it.cost)}">${esc(COST_LABELS[it.cost])}</span>
              ${tipMarkup(`tip-integ-${idx}`, it.name, it.help)}
            </span>
          </div>
          <div class="cell-sub mono">${esc(it.hint)}</div>
        </div>
        <span class="tag ${it.ok ? 'tag-green' : 'tag-amber'}">${it.ok ? 'Ready' : 'Not set'}</span>
      </div>`
    )
    .join('');

  const c = state.health.cache;
  $('cacheStatsGrid').innerHTML = `
    <div class="cache-box"><strong>${c.domains_cached}</strong><span>Websites (30d)</span></div>
    <div class="cache-box"><strong>${c.company_signals_cached || 0}</strong><span>Signals (7d)</span></div>
    <div class="cache-box"><strong>${c.emails_cached}</strong><span>Emails (30d)</span></div>
    <div class="cache-box"><strong>${c.emails_hard_bounced}</strong><span>Blocked bounces</span></div>
  `;

  const saHint = $('saEmailHint');
  if (i.google_sheets.client_email) {
    saHint.hidden = false;
    saHint.innerHTML = `Share the spreadsheet as Editor with <code>${esc(i.google_sheets.client_email)}</code>`;
  } else {
    saHint.hidden = true;
  }
}

/* ---------------------------------------------------------------------------
 * Clients & Retainer Memory
 * --------------------------------------------------------------------------- */
async function loadClients() {
  state.clients = await api('/api/clients');
  $('sidebarClientCount').textContent = String(state.clients.length);
  populateClientSelects();
  renderClientsList();
}

function populateClientSelects() {
  const optionsHtml =
    '<option value="">Standalone (no cross-week memory)</option>' +
    state.clients
      .map(
        (c) =>
          `<option value="${c.id}">${esc(c.name)} (${c.delivered_people_count} leads · ${c.delivered_companies_count} cos)</option>`
      )
      .join('');
  if ($('nbClientSelect')) {
    const prev = $('nbClientSelect').value;
    $('nbClientSelect').innerHTML = optionsHtml;
    if (prev) $('nbClientSelect').value = prev;
  }
  if ($('cfgClientSelect')) {
    const prev = $('cfgClientSelect').value;
    $('cfgClientSelect').innerHTML = optionsHtml;
    if (state.activeBatch?.client_id) $('cfgClientSelect').value = String(state.activeBatch.client_id);
    else if (prev) $('cfgClientSelect').value = prev;
  }

  const filterWrap = $('sidebarClientFilterWrap');
  const filterSel = $('sidebarClientFilter');
  if (filterWrap && filterSel) {
    filterWrap.hidden = state.clients.length === 0;
    const prev = state.sidebarClientFilter;
    filterSel.innerHTML =
      '<option value="all">All clients</option>' +
      '<option value="standalone">Standalone batches</option>' +
      state.clients.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
    filterSel.value = [...filterSel.options].some((o) => o.value === prev) ? prev : 'all';
    state.sidebarClientFilter = filterSel.value;
  }
}

function renderClientsList() {
  const el = $('clientsList');
  if (!el) return;
  if (!state.clients.length) {
    el.innerHTML = '<div class="empty-note">No clients yet. Create one to prevent repeating leads across weeks.</div>';
    return;
  }
  el.innerHTML = state.clients
    .map((c) => {
      const active = state.editingClientId === c.id ? 'active' : '';
      return `
        <button type="button" class="client-item ${active}" data-cid="${c.id}">
          <div class="client-item-name">${esc(c.name)}</div>
          <div class="client-item-sub mono">${c.delivered_people_count} leads · ${c.delivered_companies_count} cos · ${esc((c.signal_language || 'en').toUpperCase())}</div>
        </button>`;
    })
    .join('');

  el.querySelectorAll('.client-item').forEach((btn) => {
    btn.addEventListener('click', () => selectClientForEdit(Number(btn.dataset.cid)));
  });
}

function updateClientDefaultsSummary() {
  const el = $('clDefaultsState');
  if (!el) return;
  const hasDefaults =
    Boolean($('clIcp')?.value.trim()) ||
    Boolean($('clNegIcp')?.value.trim()) ||
    Boolean($('clTitles')?.value.trim()) ||
    Boolean($('clSheetUrl')?.value.trim()) ||
    String($('clMaxDomain')?.value || '2') !== '2' ||
    Boolean($('clBounceBan')?.checked);
  el.textContent = hasDefaults ? '(configured)' : '(optional)';
  el.classList.toggle('is-configured', hasDefaults);
}

function resetClientForm() {
  state.editingClientId = null;
  $('clId').value = '';
  $('clName').value = '';
  $('clSignalLang').value = 'en';
  $('clDedupMode').value = 'exclude_company';
  $('clCooldown').value = '0';
  $('clSignalKeywords').value = '';
  $('clIcp').value = '';
  $('clNegIcp').value = '';
  $('clMaxDomain').value = '2';
  $('clTitles').value = '';
  $('clSheetUrl').value = '';
  $('clBounceBan').checked = false;
  $('deleteClientBtn').hidden = true;
  $('clientMemorySection').hidden = true;
  updateClientDefaultsSummary();
  if ($('clDefaultsDetails')) $('clDefaultsDetails').open = false;
  clearFieldValidation($('clientForm'));
  renderClientsList();
}

async function selectClientForEdit(clientId) {
  const c = state.clients.find((x) => x.id === clientId);
  if (!c) return;
  state.editingClientId = c.id;
  $('clId').value = String(c.id);
  $('clName').value = c.name || '';
  $('clSignalLang').value = c.signal_language || 'en';
  $('clDedupMode').value = c.dedup_company_mode || 'exclude_company';
  $('clCooldown').value = String(c.company_cooldown_days ?? 0);
  $('clSignalKeywords').value = c.signal_keywords || '';
  $('clIcp').value = c.default_icp_prompt || '';
  $('clNegIcp').value = c.default_negative_icp || '';
  $('clMaxDomain').value = String(c.default_max_per_domain ?? 2);
  $('clTitles').value = c.default_target_titles || '';
  $('clSheetUrl').value = c.default_sheet_url || '';
  $('clBounceBan').checked = Boolean(c.default_use_bounceban);
  $('deleteClientBtn').hidden = false;
  $('clientMemorySection').hidden = false;
  $('clMemCounts').textContent = `${c.delivered_people_count} people · ${c.delivered_companies_count} companies · ${c.batches_count} batches`;
  updateClientDefaultsSummary();
  if ($('clDefaultsDetails')) $('clDefaultsDetails').open = false;
  clearFieldValidation($('clientForm'));
  renderClientsList();
  await loadClientHistory(c.id);
}

async function loadClientHistory(clientId) {
  const q = $('clHistorySearch')?.value.trim() || '';
  const params = new URLSearchParams();
  if (q) params.set('q', q);
  const rows = await api(`/api/clients/${clientId}/history?${params}`);
  const tbody = $('clHistoryTbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">No delivered leads or suppressions recorded yet</td></tr>';
    return;
  }
  tbody.innerHTML = rows
    .map(
      (r) => `
      <tr>
        <td>
          <div class="mono cell-mono-sm">${esc(r.email || r.linkedin_url || '—')}</div>
          ${r.clean_company ? `<div class="cell-sub">${esc(r.clean_company)}</div>` : ''}
        </td>
        <td class="mono cell-mono-sm">${esc(r.domain || '—')}</td>
        <td>
          <span class="tag ${r.entry_type === 'manual_suppression' ? 'tag-amber' : 'tag-green'}">${r.entry_type === 'manual_suppression' ? 'Manual' : 'Delivered'}</span>
          <div class="cell-sub">${esc(r.source_batch_name || '')} ${r.delivered_at ? `(${esc(r.delivered_at.slice(0, 10))})` : ''}</div>
        </td>
        <td class="col-tight">
          <button type="button" class="btn btn-sm btn-danger-quiet cl-hist-del" data-eid="${r.id}">Remove</button>
        </td>
      </tr>`
    )
    .join('');

  tbody.querySelectorAll('.cl-hist-del').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await api(`/api/clients/${clientId}/history/${btn.dataset.eid}`, { method: 'DELETE' });
        await loadClients();
        await selectClientForEdit(clientId);
        toast('Removed from client memory');
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
}

function applyClientDefaultsToNewBatch(clientId) {
  const c = state.clients.find((x) => x.id === Number(clientId));
  if (!c) return;
  if (c.default_icp_prompt) $('nbIcp').value = c.default_icp_prompt;
  if (c.default_negative_icp) $('nbNegIcp').value = c.default_negative_icp;
  if (c.default_target_titles) $('nbTitles').value = c.default_target_titles;
  if (c.default_max_per_domain) $('nbMaxDomain').value = String(c.default_max_per_domain);
  if (c.default_sheet_url) $('nbSheetUrl').value = c.default_sheet_url;
  $('nbBounceBan').checked = Boolean(c.default_use_bounceban);
  $('nbSignalLang').value = c.signal_language || 'en';
}

/* ---------------------------------------------------------------------------
 * Batches
 * --------------------------------------------------------------------------- */
async function loadBatches(selectId = null, autoFocusStep = false) {
  state.batches = await api('/api/batches');
  renderBatchList();
  const targetId = selectId ?? state.activeBatch?.id ?? state.batches[0]?.id;
  if (targetId && state.batches.some((b) => b.id === targetId)) {
    await selectBatch(targetId, autoFocusStep);
  } else if (state.batches.length === 0) {
    state.activeBatch = null;
    $('emptyState').hidden = false;
    $('workspace').hidden = true;
  }
}

function renderBatchList() {
  const el = $('batchList');
  const filtered = state.batches.filter((b) => {
    if (state.sidebarClientFilter === 'all') return true;
    if (state.sidebarClientFilter === 'standalone') return !b.client_id;
    return String(b.client_id) === String(state.sidebarClientFilter);
  });

  $('batchCountLabel').textContent = String(filtered.length);

  if (!filtered.length) {
    el.innerHTML = `<div class="empty-note">${
      state.batches.length ? 'No batches for this filter' : 'No batches yet'
    }</div>`;
    return;
  }

  el.innerHTML = filtered
    .map((b) => {
      const isActive = state.activeBatch?.id === b.id;
      const del = b.stats?.delivered ?? 0;
      const doneStep = computeRecommendedStep(b.stats);
      const statusText = b.is_running ? 'Running' : del > 0 ? `${del} ready` : `Step ${doneStep} of 6`;
      const clientSub = b.client_name ? `<div class="batch-item-client">${esc(b.client_name)}</div>` : '';
      return `
        <button class="batch-item ${isActive ? 'active' : ''}" data-id="${b.id}" type="button" ${isActive ? 'aria-current="page"' : ''}>
          <div class="batch-item-name">${esc(b.name)}</div>
          ${clientSub}
          <div class="batch-item-meta">
            <span>${esc(statusText)}</span>
            <span class="mono">Goal ${b.target_count}</span>
          </div>
        </button>`;
    })
    .join('');

  el.querySelectorAll('.batch-item').forEach((btn) => {
    btn.addEventListener('click', () => selectBatch(Number(btn.dataset.id), true));
  });
}

async function selectBatch(batchId, autoFocusStep = false) {
  state.activeBatch = await api(`/api/batches/${batchId}`);
  $('emptyState').hidden = true;
  $('workspace').hidden = false;
  renderBatchList();
  renderWorkspace();
  if (autoFocusStep) {
    setActiveStep(computeRecommendedStep(state.activeBatch.stats));
  } else {
    setActiveStep(state.activeStep);
  }
  connectSSE(batchId);
  await Promise.all([loadDomains(), loadCompanies(), loadLeads()]);
}

function renderStats(stats) {
  if (!stats) return;
  const done = computeStepCompletion(stats);

  $('railCount1').textContent = stats.raw_rows > 0 ? `${stats.active_leads} kept` : 'No file yet';
  $('railCount2').textContent = stats.unique_domains > 0 ? `${stats.domains_alive}/${stats.unique_domains} live` : 'Waiting';
  $('railCount3').textContent = stats.domains_alive > 0 ? `${stats.icp_approved} approved` : 'Waiting';
  const totalSafe = stats.emails_verified + stats.emails_catch_all_safe;
  $('railCount4').textContent = totalSafe > 0 ? `${totalSafe} valid` : stats.icp_approved > 0 ? `${stats.estimated_credits?.mv_calls ?? 0} pending` : 'Waiting';
  $('railCount5').textContent = stats.delivered > 0 ? `${stats.delivered} ready` : totalSafe > 0 ? 'Ready to build' : 'Waiting';
  $('railCount6').textContent = stats.bounced > 0 ? `${stats.bounced} replaced` : '0 reported';

  for (let i = 1; i <= 6; i += 1) {
    const stepBtn = $(`tab-step-${i}`);
    const isDone = Boolean(done[i]);
    stepBtn.classList.toggle('is-done', isDone);
    const circle = stepBtn.querySelector('.step-circle');
    circle.innerHTML = isDone ? ICONS.check : String(i);
  }

  const est = stats.estimated_credits || {};
  const icpCalls = est.icp_calls ?? 0;
  const reoonCalls = est.mv_calls ?? 0;
  const bbCalls = state.activeBatch?.use_bounceban ? (est.bb_calls ?? 0) : 0;
  const icpCost = icpCalls * COST_PER_ICP;
  const emailCost = reoonCalls * COST_PER_REOON + bbCalls * COST_PER_BOUNCEBAN;
  const totalEst = icpCost + emailCost;

  $('railCost3').textContent = icpCalls > 0 ? `~${formatUsd(icpCost)}` : 'Paid';
  $('railCost4').textContent = reoonCalls + bbCalls > 0 ? `~${formatUsd(emailCost)}` : 'Paid';
  $('batchCostEstimate').textContent = state.health?.dry_run
    ? `Est. in Live mode: ~${formatUsd(totalEst)} (Test mode: $0)`
    : `Est. remaining: ${totalEst > 0 ? '~' : ''}${formatUsd(totalEst)}`;

  // Step 1
  $('importStatsRow').hidden = stats.raw_rows === 0;
  $('statRaw').textContent = stats.raw_rows;
  $('statActive').textContent = stats.active_leads;
  $('statDups').textContent = stats.duplicates_same_batch ?? stats.duplicates;
  $('statClientSkipped').textContent = stats.client_history_skipped ?? 0;
  $('statCompaniesInit').textContent = stats.unique_domains;
  $('step1NextWrap').hidden = stats.raw_rows === 0;

  // Step 2
  $('statDomTotal').textContent = stats.unique_domains;
  $('statDomAlive').textContent = stats.domains_alive;
  $('statDomDead').textContent = stats.domains_dead;
  $('statDomPending').textContent = stats.domains_pending;
  $('runDomainsBtn').textContent = stats.domains_pending > 0 ? `Check ${stats.domains_pending} websites` : 'Check websites';
  $('step2NextWrap').hidden = stats.domains_alive === 0;

  // Step 3
  $('statIcpOk').textContent = stats.icp_approved;
  $('statIcpRej').textContent = stats.icp_rejected;
  $('statIcpPend').textContent = stats.icp_pending;
  $('statSampleCount').textContent = stats.sample_count;
  $('runAllIcpBtn').textContent = stats.icp_pending > 0 ? `Qualify remaining (${stats.icp_pending})` : 'Qualify remaining';
  $('step3NextWrap').hidden = stats.icp_approved === 0;

  // Step 4
  $('estReoon').textContent = stats.estimated_credits?.mv_calls ?? 0;
  $('statEmailSafe').textContent = stats.emails_verified;
  $('statEmailCaSafe').textContent = stats.emails_catch_all_safe;
  $('statCatchAll').textContent = stats.emails_catch_all_unverified;
  const badTotal = stats.emails_invalid + stats.emails_risky + stats.emails_hard_bounced;
  $('statEmailBad').textContent = badTotal;
  const barTotal = stats.emails_verified + stats.emails_catch_all_safe + stats.emails_catch_all_unverified + badTotal;
  const bar = $('emailBreakdownBar');
  if (barTotal > 0) {
    bar.innerHTML = [
      { cls: 'vb-safe', n: stats.emails_verified },
      { cls: 'vb-ca-safe', n: stats.emails_catch_all_safe },
      { cls: 'vb-ca-skip', n: stats.emails_catch_all_unverified },
      { cls: 'vb-bad', n: badTotal },
    ]
      .filter((s) => s.n > 0)
      .map((s) => `<span class="vb-seg ${s.cls}" style="width:${(s.n / barTotal) * 100}%"></span>`)
      .join('');
  } else {
    bar.innerHTML = '';
  }
  $('step4NextWrap').hidden = totalSafe === 0;

  // Step 5
  $('statDelivered').textContent = stats.delivered;
  $('statReserve').textContent = stats.reserve;
  const hasDelivered = stats.delivered > 0;
  const runAllocBtn = $('runAllocateBtn');
  if (runAllocBtn) {
    runAllocBtn.classList.toggle('btn-primary', !hasDelivered);
    runAllocBtn.classList.toggle('btn-secondary', hasDelivered);
    runAllocBtn.textContent = hasDelivered ? 'Rebuild final list' : 'Build final list';
  }
  const savePackBtn = $('savePackBtn');
  if (savePackBtn) {
    savePackBtn.classList.toggle('btn-primary', hasDelivered);
    savePackBtn.classList.toggle('btn-secondary', !hasDelivered);
    savePackBtn.disabled = !hasDelivered;
  }
  if ($('copyQaTextBtn')) $('copyQaTextBtn').disabled = !hasDelivered;
  ['dlDeliveredBtn', 'dlQaBtn', 'dlRejectedBtn', 'dlReserveBtn'].forEach((id) => {
    const link = $(id);
    if (!link) return;
    if (hasDelivered) {
      link.removeAttribute('aria-disabled');
      link.removeAttribute('tabindex');
      link.classList.remove('is-disabled');
    } else {
      link.setAttribute('aria-disabled', 'true');
      link.setAttribute('tabindex', '-1');
      link.classList.add('is-disabled');
    }
  });
  if ($('exportLockedNote')) $('exportLockedNote').hidden = hasDelivered;
}

function renderWorkspace() {
  const b = state.activeBatch;
  if (!b) return;
  $('wsTitle').textContent = b.name;

  const badge = $('wsClientBadge');
  const memBanner = $('step1ClientMemoryBanner');
  if (b.client_name) {
    badge.hidden = false;
    badge.innerHTML = `${ICONS.shield}<span>${esc(b.client_name)} · ${b.client_delivered_people || 0} leads / ${b.client_delivered_companies || 0} cos in memory</span>`;

    memBanner.hidden = false;
    const ruleLabel = DEDUP_MODE_LABELS[b.client_dedup_company_mode] || 'Block delivered companies';
    const coolLabel = b.client_cooldown_days > 0 ? `${b.client_cooldown_days}d cooldown` : 'permanent';
    $('step1ClientMemoryText').textContent = `Client memory active for ${b.client_name}: ${b.client_delivered_people || 0} leads and ${b.client_delivered_companies || 0} companies protected (${ruleLabel}, ${coolLabel})`;
  } else {
    badge.hidden = true;
    memBanner.hidden = true;
  }

  const langLabel = (b.signal_language || 'en').toUpperCase();
  $('wsSummaryLine').textContent = `Goal ${b.target_count} leads, max ${b.max_per_domain} per company, signals ${langLabel}, BounceBan ${b.use_bounceban ? 'on' : 'off'}`;

  $('step1IcpPreview').textContent = b.icp_prompt
    ? b.icp_prompt
    : 'Not set yet. Add a short description in Batch settings before Step 3.';

  $('inlineIcpPrompt').value = b.icp_prompt || '';
  $('inlineNegIcp').value = b.negative_icp || '';

  $('inlineBounceBan').checked = Boolean(b.use_bounceban);
  $('bounceBanHintText').textContent = b.use_bounceban
    ? 'Enabled. Catch-all emails from Reoon will be re-checked with BounceBan.'
    : 'Currently off. Catch-all emails will be skipped to keep costs low.';

  $('cfgName').value = b.name;
  if ($('cfgClientSelect')) $('cfgClientSelect').value = b.client_id ? String(b.client_id) : '';
  $('cfgTarget').value = b.target_count;
  $('cfgMaxDomain').value = b.max_per_domain;
  $('cfgBuffer').value = b.verify_buffer;
  if ($('cfgSignalLang')) $('cfgSignalLang').value = b.signal_language || 'en';
  $('cfgIcp').value = b.icp_prompt || '';
  $('cfgNegIcp').value = b.negative_icp || '';
  $('cfgTitles').value = (b.target_titles || []).join(', ');
  $('cfgSheetUrl').value = b.sheet_url || '';
  $('cfgBounceBan').checked = Boolean(b.use_bounceban);

  $('dlDeliveredBtn').href = `/api/batches/${b.id}/export/csv?scope=delivered`;
  $('dlQaBtn').href = `/api/batches/${b.id}/export/csv?scope=qa_summary`;
  $('dlRejectedBtn').href = `/api/batches/${b.id}/export/csv?scope=rejected_audit`;
  $('dlReserveBtn').href = `/api/batches/${b.id}/export/csv?scope=reserve`;
  $('dlReplBtn').href = `/api/batches/${b.id}/export/csv?scope=replacements`;
  $('expSheetUrl').value = b.sheet_url || '';
  $('expWebhookUrl').value = b.webhook_url || '';
  const mapping = Object.keys(b.field_mapping || {}).length
    ? b.field_mapping
    : state.health?.default_webhook_mapping || {};
  $('expWebhookMapping').value = JSON.stringify(mapping, null, 2);

  renderStats(b.stats);
  setRunButtonsDisabled(Boolean(b.is_running));

  if (b.is_running && b.latest_job) {
    renderJobBanner(b.latest_job, true);
  } else if (b.latest_job && b.latest_job.status === 'failed') {
    renderJobBanner(b.latest_job, false);
  } else {
    $('jobBanner').hidden = true;
  }
}

function setRunButtonsDisabled(disabled) {
  document.querySelectorAll('.run-step-btn').forEach((btn) => {
    btn.disabled = disabled;
  });
}

function renderJobBanner(job, isRunning) {
  if (!job) return;
  const banner = $('jobBanner');
  banner.hidden = false;
  const labels = {
    domains: 'Checking websites',
    icp_sample: 'Qualifying 25-company sample',
    icp_all: 'Qualifying remaining companies',
    verify_emails: 'Verifying emails',
    allocate_signals: 'Enriching live signals and building final list',
  };
  const label = labels[job.step] || job.step;
  const suffix =
    job.status === 'running'
      ? ''
      : job.status === 'completed'
      ? ' — complete'
      : job.status === 'cancelled'
      ? ' — cancelled'
      : job.status === 'failed'
      ? ' — failed'
      : '';
  $('jobStepLabel').textContent = `${label}${suffix}`;
  $('jobLiveDot').classList.toggle('is-active', isRunning || job.status === 'running');

  const total = Math.max(job.total || 0, 1);
  const ratio = job.total ? Math.min(1, Math.max(0, job.processed / total)) : isRunning ? 0.15 : 1;
  const pct = Math.round(ratio * 100);
  $('jobCounter').textContent = `${job.processed || 0} / ${job.total || 0}`;
  $('jobProgressBar').style.transform = `scaleX(${ratio})`;
  $('jobProgressTrack').setAttribute('aria-valuenow', String(pct));
  const logs = job.logs || job.log_lines || [];
  $('jobLogBox').textContent = logs.join('\n');
  $('cancelJobBtn').hidden = !isRunning && job.status !== 'running';
  if (job.status === 'failed') $('jobLogDetails').open = true;
}

function connectSSE(batchId) {
  if (state.sse) {
    state.sse.close();
    state.sse = null;
  }
  const es = new EventSource(`/api/batches/${batchId}/events`);
  es.onmessage = async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.stats) {
        if (state.activeBatch && state.activeBatch.id === batchId) {
          state.activeBatch.stats = msg.stats;
        }
        renderStats(msg.stats);
      }
      if (msg.type === 'snapshot') {
        setRunButtonsDisabled(Boolean(msg.is_running));
        if (msg.is_running && msg.latest_job) renderJobBanner(msg.latest_job, true);
        return;
      }
      if (msg.type === 'started' || msg.type === 'progress' || msg.type === 'log') {
        setRunButtonsDisabled(true);
        renderJobBanner(msg, true);
      } else if (msg.type === 'finished') {
        setRunButtonsDisabled(false);
        if (msg.status === 'completed') {
          $('jobBanner').hidden = true;
          toast('Step completed');
        } else if (msg.status === 'failed') {
          renderJobBanner(msg, false);
          toast(msg.error_message || 'Step failed. Check the activity log.', true);
        } else {
          renderJobBanner(msg, false);
        }
        await Promise.all([loadDomains(), loadCompanies(), loadLeads(), refreshBatchListOnly(), loadClients()]);
        if (state.activeBatch?.id === batchId) {
          state.activeBatch = await api(`/api/batches/${batchId}`);
          renderWorkspace();
        }
      }
    } catch (_) {}
  };
  state.sse = es;
}

async function refreshBatchListOnly() {
  state.batches = await api('/api/batches');
  renderBatchList();
}

/* ---------------------------------------------------------------------------
 * Step 2: Domains table
 * --------------------------------------------------------------------------- */
async function loadDomains() {
  if (!state.activeBatch) return;
  const params = new URLSearchParams();
  if (state.domFilter !== 'all') params.set('domain_status', state.domFilter);
  if (state.domQuery) params.set('q', state.domQuery);
  const rows = await api(`/api/batches/${state.activeBatch.id}/companies?${params}`);
  const tbody = $('domainsTbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">No websites match this filter</td></tr>';
    return;
  }
  tbody.innerHTML = rows
    .map((c) => {
      const statusBadge =
        c.domain_status === 'alive'
          ? '<span class="tag tag-green">Live</span>'
          : c.domain_status === 'skipped_client'
          ? '<span class="tag tag-amber">Skipped (memory)</span>'
          : c.domain_status === 'pending'
          ? '<span class="tag">Waiting</span>'
          : `<span class="tag tag-red">${esc(c.domain_status === 'parked' ? 'Parked' : 'Offline')}</span>`;
      const jsBadge = c.scrape_source === 'firecrawl' ? ' <span class="tag tag-teal">JS rendered</span>' : '';
      const techs = (c.tech_stack || []).slice(0, 4).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
      const jobsTag = c.has_open_jobs ? `<span class="tag tag-blue">${ICONS.briefcase}<span>${esc(c.jobs_snippet || 'Hiring')}</span></span>` : '';
      const reasonCls = c.domain_status === 'skipped_client' ? 'text-amber' : 'text-danger';
      return `
        <tr>
          <td>
            <div class="cell-title">${esc(c.clean_company_name || c.domain)}</div>
            <div class="cell-sub mono">${esc(c.domain)}</div>
          </td>
          <td>
            ${statusBadge}${jsBadge}
            ${c.fail_reason ? `<div class="cell-sub ${reasonCls}">${esc(c.fail_reason)}</div>` : ''}
          </td>
          <td>
            <div class="tag-row">${jobsTag}${techs || '<span class="cell-sub">None detected yet</span>'}</div>
          </td>
          <td class="mono col-num">${c.lead_count || 0}</td>
        </tr>`;
    })
    .join('');
}

/* ---------------------------------------------------------------------------
 * Step 3: Companies & ICP review
 * --------------------------------------------------------------------------- */
async function loadCompanies() {
  if (!state.activeBatch) return;
  const params = new URLSearchParams();
  params.set('domain_status', 'alive');
  if (state.compFilter === 'sample') params.set('sample_only', 'true');
  else if (state.compFilter === 'pending') params.set('icp_status', 'pending');
  else if (state.compFilter === 'approved') params.set('icp_status', 'approved_any');
  else if (state.compFilter === 'rejected') params.set('icp_status', 'rejected_any');
  if (state.compQuery) params.set('q', state.compQuery);

  const rows = await api(`/api/batches/${state.activeBatch.id}/companies?${params}`);
  const tbody = $('companiesTbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">No live companies match this filter</td></tr>';
    return;
  }

  tbody.innerHTML = rows
    .map((c) => {
      const statusBadge =
        c.icp_status === 'approved' || c.icp_status === 'manual_approved'
          ? `<span class="tag tag-green">${c.icp_status === 'manual_approved' ? 'Approved (you)' : 'Approved'}</span>`
          : c.icp_status === 'rejected' || c.icp_status === 'manual_rejected'
          ? `<span class="tag tag-red">${c.icp_status === 'manual_rejected' ? 'Rejected (you)' : 'Rejected'}</span>`
          : '<span class="tag tag-amber">Waiting</span>';

      return `
        <tr>
          <td>
            <div class="cell-title">${esc(c.clean_company_name || c.domain)}</div>
            <div class="cell-sub mono">${esc(c.domain)}</div>
            ${c.industry ? `<div class="cell-sub">${esc(c.industry)}</div>` : ''}
          </td>
          <td class="cell-reason">
            ${c.icp_reason ? `<div>${esc(c.icp_reason)}</div>` : ''}
            ${c.business_summary ? `<div class="cell-sub">${esc(c.business_summary)}</div>` : `<div class="cell-sub">${esc((c.homepage_excerpt || '').slice(0, 140))}</div>`}
            ${c.website_hook ? `<div class="cell-hook-quote">${esc(c.website_hook)}</div>` : ''}
          </td>
          <td class="mono col-num">${c.icp_score != null ? `${c.icp_score}%` : '—'}</td>
          <td>${statusBadge}</td>
          <td>
            <div class="btn-row">
              <button class="btn btn-sm btn-quiet comp-act" data-id="${c.id}" data-status="manual_approved" type="button">Approve</button>
              <button class="btn btn-sm btn-danger-quiet comp-act" data-id="${c.id}" data-status="manual_rejected" type="button">Reject</button>
            </div>
          </td>
        </tr>`;
    })
    .join('');

  tbody.querySelectorAll('.comp-act').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        const res = await api(`/api/companies/${btn.dataset.id}`, {
          method: 'PATCH',
          body: JSON.stringify({ icp_status: btn.dataset.status }),
        });
        if (res.stats) renderStats(res.stats);
        await loadCompanies();
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
}

/* ---------------------------------------------------------------------------
 * Step 5: Leads table, Signal Mix Strip & Signal Picker
 * --------------------------------------------------------------------------- */
function renderSignalMix(rows) {
  const bar = $('signalMixBar');
  if (!bar) return;
  const withSignals = rows.filter((r) => r.buying_signal);
  if (!withSignals.length) {
    bar.hidden = true;
    return;
  }
  const counts = {};
  withSignals.forEach((r) => {
    const k = r.signal_category || 'context';
    counts[k] = (counts[k] || 0) + 1;
  });
  const order = ['hiring-specific', 'active-ads', 'job-change', 'funding', 'website-hook', 'paid-pixels', 'hiring', 'tech-ads', 'context'];
  const pills = order
    .filter((k) => counts[k])
    .map((k) => {
      const m = SIGNAL_CAT_META[k] || { label: k, cls: '', icon: '' };
      return `<span class="tag ${m.cls}">${m.icon}<span>${esc(m.label)}</span><strong class="mono">${counts[k]}</strong></span>`;
    })
    .join('');

  bar.hidden = false;
  bar.innerHTML = `<span class="signal-mix-title">Signal mix in view:</span>${pills}`;
}

async function loadLeads() {
  if (!state.activeBatch) return;
  const params = new URLSearchParams();
  if (state.leadFilter !== 'all') params.set('delivery_status', state.leadFilter);
  if (state.leadQuery) params.set('q', state.leadQuery);
  const rows = await api(`/api/batches/${state.activeBatch.id}/leads?${params}`);
  const tbody = $('leadsTbody');

  renderSignalMix(rows);

  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">No leads in this view yet. Click "Build final list" above after verifying emails.</td></tr>';
    return;
  }

  const emailBadge = (st) => {
    if (st === 'verified') return '<span class="tag tag-green">Valid</span>';
    if (st === 'catch_all_safe') return '<span class="tag tag-blue">Catch-all safe</span>';
    if (st === 'catch_all_unverified') return '<span class="tag tag-amber">Catch-all skipped</span>';
    if (st === 'pending') return '<span class="tag">Waiting</span>';
    if (st === 'hard_bounced') return '<span class="tag tag-red">Bounced</span>';
    return `<span class="tag tag-red">${esc(st)}</span>`;
  };

  const groupBadge = (st) => {
    if (st === 'delivered') return '<span class="tag tag-green">Delivered</span>';
    if (st === 'reserve') return '<span class="tag tag-blue">Reserve</span>';
    if (st === 'bounced') return '<span class="tag tag-red">Bounced</span>';
    if (st === 'excluded_client_history') return '<span class="tag tag-amber">Prior week</span>';
    if (st === 'excluded_dup') return '<span class="tag">Duplicate</span>';
    if (st === 'excluded_domain') return '<span class="tag">Dead site</span>';
    if (st === 'excluded_icp') return '<span class="tag">Off-ICP</span>';
    if (st === 'excluded_email') return '<span class="tag">Bad email</span>';
    return '<span class="tag">Candidate</span>';
  };

  state.leadsById = {};
  rows.forEach((l) => {
    state.leadsById[l.id] = l;
  });

  tbody.innerHTML = rows
    .map((l) => {
      const catMeta = SIGNAL_CAT_META[l.signal_category] || { label: '', cls: '', icon: '' };
      const catTag = catMeta.label
        ? `<span class="tag ${catMeta.cls}">${catMeta.icon}<span>${esc(catMeta.label)}</span></span>`
        : '';
      const validUrl = safeHttpUrl(l.signal_url);
      const srcLink = validUrl
        ? `<a class="signal-ext-link" href="${esc(validUrl)}" target="_blank" rel="noopener noreferrer"><span>${esc(l.signal_source || 'Evidence')}</span>${ICONS.extLink}</a>`
        : l.signal_source
        ? `<span class="cell-sub">${esc(l.signal_source)}</span>`
        : '';
      const altCount = (l.available_signals || []).length;
      const altNote = altCount > 1 ? `<span class="cell-sub">${altCount} options</span>` : '';
      const memReason =
        l.delivery_status === 'excluded_client_history' && l.extra?.client_memory_reason
          ? `<div class="cell-sub text-amber">${esc(l.extra.client_memory_reason)}</div>`
          : '';
      const copyBtn = l.buying_signal
        ? `<button type="button" class="icon-copy-btn sig-copy-btn" data-copy="${esc(l.buying_signal)}" aria-label="Copy buying signal" title="Copy hook">${ICONS.copy}</button>`
        : '';

      return `
      <tr>
        <td>
          <div class="cell-title">${esc(l.clean_full_name || '—')}</div>
          <div class="cell-sub">${esc(l.clean_title)}</div>
        </td>
        <td>
          <div class="mono cell-mono-sm">${esc(l.email || '—')}</div>
          <div class="tag-row">${emailBadge(l.email_status)}</div>
        </td>
        <td>
          <div class="cell-title">${esc(l.clean_company)}</div>
          <div class="cell-sub mono">${esc(l.domain)}</div>
        </td>
        <td>
          <div class="signal-cell-wrap">
            <div class="signal-row-top">
              <button type="button" class="signal-btn" data-id="${l.id}">
                ${esc(l.buying_signal || 'Pick or write buying signal')}
              </button>
              ${copyBtn}
            </div>
            <div class="signal-meta-row">${catTag}${srcLink}${altNote}</div>
            ${memReason}
          </div>
        </td>
        <td>${groupBadge(l.delivery_status)}</td>
      </tr>`;
    })
    .join('');

  tbody.querySelectorAll('.signal-btn').forEach((btn) => {
    btn.addEventListener('click', () => openSignalPicker(Number(btn.dataset.id)));
  });

  tbody.querySelectorAll('.sig-copy-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(btn.dataset.copy || '');
        toast('Hook copied to clipboard');
      } catch (_) {
        toast('Could not copy to clipboard', true);
      }
    });
  });
}

function openSignalPicker(leadId) {
  const lead = state.leadsById[leadId];
  if (!lead) return;
  state.pickingSignalLeadId = leadId;
  $('signalPickerMeta').textContent = `${lead.clean_full_name} — ${lead.clean_title} at ${lead.clean_company}`;
  $('sigCustomText').value = lead.buying_signal || '';
  $('sigCustomUrl').value = lead.signal_url || '';

  const listEl = $('signalCandidatesList');
  const candidates = lead.available_signals || [];
  if (!candidates.length) {
    listEl.innerHTML = '<div class="small-note">No automatic alternatives detected for this lead. Enter a custom hook below.</div>';
  } else {
    listEl.innerHTML = candidates
      .map((cand, idx) => {
        const meta = SIGNAL_CAT_META[cand.category] || { label: cand.category || 'Signal', cls: '', icon: '' };
        const isCurrent = cand.text === lead.buying_signal;
        const url = safeHttpUrl(cand.url);
        return `
          <button type="button" class="signal-cand-btn ${isCurrent ? 'is-current' : ''}" data-idx="${idx}">
            <div class="signal-meta-row">
              <span class="tag ${meta.cls}">${meta.icon}<span>${esc(meta.label)}</span></span>
              <span class="cell-sub">${esc(cand.source || '')}</span>
              ${url ? '<span class="cell-sub">verified link</span>' : ''}
              ${isCurrent ? '<span class="tag tag-green">Active</span>' : ''}
            </div>
            <div class="signal-cand-text">${esc(cand.text)}</div>
          </button>`;
      })
      .join('');

    listEl.querySelectorAll('.signal-cand-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const picked = candidates[Number(btn.dataset.idx)];
        if (!picked) return;
        try {
          await api(`/api/leads/${leadId}`, {
            method: 'PATCH',
            body: JSON.stringify({
              buying_signal: picked.text,
              signal_source: picked.source || '',
              signal_category: picked.category || '',
              signal_url: picked.url || '',
            }),
          });
          $('signalPickerDialog').close();
          toast('Buying signal updated');
          await loadLeads();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  clearFieldValidation($('signalPickerDialog'));
  $('signalPickerDialog').showModal();
}

/* ---------------------------------------------------------------------------
 * Step 6: Replace bounces
 * --------------------------------------------------------------------------- */
function renderReplacePreview(data) {
  const sum = $('replaceSummary');
  sum.hidden = false;
  sum.innerHTML =
    `Emails read: <strong>${data.input_count}</strong>, matched in Delivered: <strong>${data.matched_count}</strong>, ` +
    `backups available: <strong>${data.replacements_available}</strong>` +
    (data.shortfall ? ` (<span class="text-danger">${data.shortfall} short in Reserve</span>)` : '') +
    (data.unmatched_emails?.length ? `, ${data.unmatched_emails.length} not found in Delivered` : '');

  const tbody = $('replaceTbody');
  if (!data.pairs?.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">None of those emails matched a Delivered lead in this batch</td></tr>';
    $('commitReplaceBtn').disabled = true;
    return;
  }

  tbody.innerHTML = data.pairs
    .map(
      (p) => `
      <tr>
        <td>
          <div class="mono cell-mono-sm text-danger">${esc(p.bounced_email)}</div>
          <div class="cell-sub">${esc(p.bounced_name)}</div>
        </td>
        <td>
          <div class="cell-title">${esc(p.bounced_company)}</div>
          <div class="cell-sub mono">${esc(p.bounced_domain)}</div>
        </td>
        <td>
          ${
            p.replacement_email
              ? `<div class="mono cell-mono-sm text-green">${esc(p.replacement_email)}</div><div class="cell-sub">${esc(p.replacement_name)}, ${esc(p.replacement_company)}</div>`
              : '<span class="tag tag-red">No backup available</span>'
          }
        </td>
        <td>
          <div class="cell-sub">${esc(p.replacement_title || '—')}</div>
          <div class="cell-sub">${esc(p.replacement_signal || '')}</div>
        </td>
      </tr>`
    )
    .join('');

  $('commitReplaceBtn').disabled = false;
}

/* ---------------------------------------------------------------------------
 * File upload helper
 * --------------------------------------------------------------------------- */
async function uploadCsvFile(file) {
  if (!file || !state.activeBatch) return;
  const fd = new FormData();
  fd.append('file', file);
  try {
    const res = await api(`/api/batches/${state.activeBatch.id}/upload`, { method: 'POST', body: fd });
    renderStats(res.stats);
    const skipMsg = res.ingest.skipped_client_leads ? ` (${res.ingest.skipped_client_leads} skipped by client memory)` : '';
    toast(`Imported ${res.ingest.inserted_active} unique leads across ${res.ingest.companies_created} new companies${skipMsg}`);
    await Promise.all([loadDomains(), loadCompanies(), loadLeads(), refreshBatchListOnly()]);
  } catch (err) {
    toast(err.message, true);
  }
}

/* ---------------------------------------------------------------------------
 * Boot & Event Wiring
 * --------------------------------------------------------------------------- */
document.addEventListener('DOMContentLoaded', async () => {
  hydrateFieldGuidance();
  setupModernOverlays();
  setupFieldValidation();

  const clDefaults = $('clDefaultsDetails');
  if (clDefaults) {
    clDefaults.addEventListener('input', updateClientDefaultsSummary);
    clDefaults.addEventListener('change', updateClientDefaultsSummary);
  }

  const openDialog = (id) => {
    const dlg = $(id);
    if (dlg && typeof dlg.showModal === 'function') {
      clearFieldValidation(dlg);
      dlg.showModal();
    }
  };

  $('newBatchBtn').addEventListener('click', async () => {
    await loadClients();
    openDialog('newBatchDialog');
  });
  $('emptyNewBatchBtn').addEventListener('click', async () => {
    await loadClients();
    openDialog('newBatchDialog');
  });
  $('emptyClientsBtn').addEventListener('click', async () => {
    await loadClients();
    resetClientForm();
    openDialog('clientsDialog');
  });
  $('editRulesBtn').addEventListener('click', async () => {
    await loadClients();
    if (state.activeBatch?.client_id) $('cfgClientSelect').value = String(state.activeBatch.client_id);
    openDialog('editRulesDialog');
  });
  $('step1EditIcpBtn').addEventListener('click', async () => {
    await loadClients();
    openDialog('editRulesDialog');
  });

  const openClientsForActive = async () => {
    await loadClients();
    if (state.activeBatch?.client_id) {
      await selectClientForEdit(state.activeBatch.client_id);
    } else if (!state.editingClientId) {
      resetClientForm();
    }
    openDialog('clientsDialog');
  };

  $('clientsBtn').addEventListener('click', openClientsForActive);
  $('wsClientBadge').addEventListener('click', openClientsForActive);
  $('step1ManageClientBtn').addEventListener('click', openClientsForActive);

  $('quickNewClientBtn').addEventListener('click', async () => {
    $('newBatchDialog').close();
    await loadClients();
    resetClientForm();
    openDialog('clientsDialog');
  });
  $('newClientResetBtn').addEventListener('click', () => resetClientForm());
  $('nbClientSelect').addEventListener('change', (ev) => applyClientDefaultsToNewBatch(ev.target.value));
  $('sidebarClientFilter').addEventListener('change', (ev) => {
    state.sidebarClientFilter = ev.target.value;
    renderBatchList();
  });

  $('settingsBtn').addEventListener('click', async () => {
    await loadHealth();
    openDialog('settingsDialog');
  });
  document.querySelectorAll('[data-close-dialog]').forEach((btn) => {
    btn.addEventListener('click', () => $(btn.dataset.closeDialog)?.close());
  });

  // Journey rail click + roving-tabindex keyboard navigation
  for (let i = 1; i <= 6; i += 1) {
    const tab = $(`tab-step-${i}`);
    tab.addEventListener('click', () => setActiveStep(i));
    tab.addEventListener('keydown', (ev) => {
      if (ev.key === 'ArrowRight') {
        ev.preventDefault();
        setActiveStep(i === 6 ? 1 : i + 1, true);
      } else if (ev.key === 'ArrowLeft') {
        ev.preventDefault();
        setActiveStep(i === 1 ? 6 : i - 1, true);
      } else if (ev.key === 'Home') {
        ev.preventDefault();
        setActiveStep(1, true);
      } else if (ev.key === 'End') {
        ev.preventDefault();
        setActiveStep(6, true);
      }
    });
  }
  document.querySelectorAll('.next-step-btn').forEach((btn) => {
    btn.addEventListener('click', () => setActiveStep(Number(btn.dataset.next)));
  });

  // Subtle '/' shortcut to focus search in the active table step
  document.addEventListener('keydown', (ev) => {
    if (ev.key !== '/' || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    const tag = (document.activeElement?.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
    if (document.querySelector('dialog[open]')) return;
    const map = { 2: 'domSearch', 3: 'compSearch', 5: 'leadSearch' };
    const input = $(map[state.activeStep]);
    if (input) {
      ev.preventDefault();
      input.focus();
    }
  });

  // Mode toggle
  $('dryRunToggle').addEventListener('click', async () => {
    try {
      const next = !state.health?.dry_run;
      const res = await api('/api/settings/dry-run', {
        method: 'POST',
        body: JSON.stringify({ enabled: next }),
      });
      state.health.dry_run = res.dry_run;
      updateDryRunUI(res.dry_run);
      if (state.activeBatch?.stats) renderStats(state.activeBatch.stats);
      toast(res.dry_run ? 'Test mode enabled (no API credits spent)' : 'Live mode enabled — real APIs will be called');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Client save / delete / suppressions
  $('clientForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const cid = $('clId').value ? Number($('clId').value) : null;
    const payload = {
      name: $('clName').value.trim(),
      signal_language: $('clSignalLang').value,
      dedup_company_mode: $('clDedupMode').value,
      company_cooldown_days: Number($('clCooldown').value || 0),
      signal_keywords: $('clSignalKeywords').value.trim(),
      default_icp_prompt: $('clIcp').value.trim(),
      default_negative_icp: $('clNegIcp').value.trim(),
      default_max_per_domain: Number($('clMaxDomain').value || 2),
      default_target_titles: $('clTitles').value.trim(),
      default_sheet_url: $('clSheetUrl').value.trim(),
      default_use_bounceban: $('clBounceBan').checked,
    };
    try {
      const saved = cid
        ? await api(`/api/clients/${cid}`, { method: 'PATCH', body: JSON.stringify(payload) })
        : await api('/api/clients', { method: 'POST', body: JSON.stringify(payload) });
      await loadClients();
      await selectClientForEdit(saved.id);
      if (state.activeBatch?.client_id === saved.id) {
        state.activeBatch = await api(`/api/batches/${state.activeBatch.id}`);
        renderWorkspace();
      }
      toast(cid ? 'Client saved' : 'Client created');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('deleteClientBtn').addEventListener('click', async () => {
    const cid = $('clId').value ? Number($('clId').value) : null;
    if (!cid) return;
    const ok = await confirmAction({
      title: 'Delete client',
      message: 'This removes the client profile and its delivered memory log. Existing batches remain as standalone.',
      confirmLabel: 'Delete client',
    });
    if (!ok) return;
    try {
      await api(`/api/clients/${cid}`, { method: 'DELETE' });
      resetClientForm();
      await loadClients();
      await loadBatches(state.activeBatch?.id ?? null, false);
      toast('Client deleted');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('clImportSuppressBtn').addEventListener('click', async () => {
    const cid = $('clId').value ? Number($('clId').value) : null;
    const raw = $('clSuppressInput').value.trim();
    if (!cid || !raw) {
      toast('Select a client and paste emails, domains, or CSV rows', true);
      return;
    }
    try {
      const res = await api(`/api/clients/${cid}/suppressions`, {
        method: 'POST',
        body: JSON.stringify({ raw_text: raw, source_label: 'Manual suppression' }),
      });
      $('clSuppressInput').value = '';
      await loadClients();
      await selectClientForEdit(cid);
      toast(`Added ${res.import.emails_added} email(s) and ${res.import.domains_added} domain(s) to memory`);
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('clSuppressFile').addEventListener('change', async (ev) => {
    const cid = $('clId').value ? Number($('clId').value) : null;
    const file = ev.target.files?.[0];
    if (!cid || !file) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await api(`/api/clients/${cid}/suppressions/upload`, { method: 'POST', body: fd });
      await loadClients();
      await selectClientForEdit(cid);
      toast(`Imported ${res.import.emails_added} email(s) and ${res.import.domains_added} domain(s)`);
    } catch (err) {
      toast(err.message, true);
    }
    ev.target.value = '';
  });

  let clSearchTimer = null;
  $('clHistorySearch').addEventListener('input', () => {
    clearTimeout(clSearchTimer);
    clSearchTimer = setTimeout(() => {
      if (state.editingClientId) loadClientHistory(state.editingClientId);
    }, 180);
  });

  $('signalCustomForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const lid = state.pickingSignalLeadId;
    if (!lid) return;
    try {
      await api(`/api/leads/${lid}`, {
        method: 'PATCH',
        body: JSON.stringify({
          buying_signal: $('sigCustomText').value.trim(),
          signal_url: $('sigCustomUrl').value.trim(),
          signal_source: 'Manual edit',
        }),
      });
      $('signalPickerDialog').close();
      toast('Custom signal saved');
      await loadLeads();
    } catch (err) {
      toast(err.message, true);
    }
  });

  // New batch submit
  $('newBatchForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    const titles = String(fd.get('target_titles') || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const clientIdVal = fd.get('client_id');
    try {
      const created = await api('/api/batches', {
        method: 'POST',
        body: JSON.stringify({
          name: String(fd.get('name') || '').trim(),
          client_id: clientIdVal ? Number(clientIdVal) : null,
          target_count: Number(fd.get('target_count') || 500),
          max_per_domain: Number(fd.get('max_per_domain') || 2),
          signal_language: String(fd.get('signal_language') || 'en'),
          icp_prompt: String(fd.get('icp_prompt') || '').trim(),
          negative_icp: String(fd.get('negative_icp') || '').trim(),
          target_titles: titles,
          sheet_url: String(fd.get('sheet_url') || '').trim(),
          use_bounceban: fd.get('use_bounceban') === 'on',
        }),
      });
      $('newBatchDialog').close();
      ev.target.reset();
      await loadBatches(created.id, true);
      toast('Batch created');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Edit rules submit
  $('editRulesForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (!state.activeBatch) return;
    try {
      const titles = $('cfgTitles').value
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const selClient = $('cfgClientSelect').value;
      const updated = await api(`/api/batches/${state.activeBatch.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          name: $('cfgName').value.trim(),
          client_id: selClient ? Number(selClient) : null,
          clear_client: !selClient,
          target_count: Number($('cfgTarget').value || 500),
          max_per_domain: Number($('cfgMaxDomain').value || 2),
          verify_buffer: Number($('cfgBuffer').value || 2),
          signal_language: $('cfgSignalLang').value,
          icp_prompt: $('cfgIcp').value.trim(),
          negative_icp: $('cfgNegIcp').value.trim(),
          target_titles: titles,
          sheet_url: $('cfgSheetUrl').value.trim(),
          use_bounceban: $('cfgBounceBan').checked,
        }),
      });
      state.activeBatch = updated;
      $('editRulesDialog').close();
      renderWorkspace();
      await Promise.all([refreshBatchListOnly(), loadDomains(), loadCompanies(), loadLeads()]);
      toast('Settings saved');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('saveInlineIcpBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    try {
      const updated = await api(`/api/batches/${state.activeBatch.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          icp_prompt: $('inlineIcpPrompt').value.trim(),
          negative_icp: $('inlineNegIcp').value.trim(),
        }),
      });
      state.activeBatch = updated;
      renderWorkspace();
      toast('Criteria saved');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('inlineBounceBan').addEventListener('change', async (ev) => {
    if (!state.activeBatch) return;
    try {
      const updated = await api(`/api/batches/${state.activeBatch.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ use_bounceban: ev.target.checked }),
      });
      state.activeBatch = updated;
      renderWorkspace();
      toast(ev.target.checked ? 'BounceBan enabled for catch-all emails' : 'BounceBan turned off');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('deleteBatchBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const ok = await confirmAction({
      title: 'Delete batch',
      message: `Delete "${state.activeBatch.name}"? Delivered contacts remain saved in client memory if linked to a client.`,
      confirmLabel: 'Delete batch',
    });
    if (!ok) return;
    try {
      await api(`/api/batches/${state.activeBatch.id}`, { method: 'DELETE' });
      state.activeBatch = null;
      await loadBatches();
      toast('Batch deleted');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // CSV Upload & Drag/Drop
  $('csvUploadInput').addEventListener('change', async (ev) => {
    const file = ev.target.files?.[0];
    await uploadCsvFile(file);
    ev.target.value = '';
  });

  const dz = $('csvDropzone');
  ['dragenter', 'dragover'].forEach((evt) => {
    dz.addEventListener(evt, (e) => {
      e.preventDefault();
      dz.classList.add('is-dragover');
    });
  });
  ['dragleave', 'drop'].forEach((evt) => {
    dz.addEventListener(evt, (e) => {
      e.preventDefault();
      dz.classList.remove('is-dragover');
    });
  });
  dz.addEventListener('drop', async (e) => {
    const file = e.dataTransfer?.files?.[0];
    if (file) await uploadCsvFile(file);
  });

  $('loadSampleBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/load-sample`, { method: 'POST' });
      renderStats(res.stats);
      const skipMsg = res.ingest.skipped_client_leads ? `, ${res.ingest.skipped_client_leads} skipped by client memory` : '';
      toast(`Loaded 60 sample rows (${res.ingest.inserted_active} kept${skipMsg})`);
      await Promise.all([loadDomains(), loadCompanies(), loadLeads(), refreshBatchListOnly()]);
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Run pipeline steps
  document.querySelectorAll('.run-step-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (!state.activeBatch) return;
      const step = btn.dataset.step;
      if ((step === 'icp_sample' || step === 'icp_all') && !(state.activeBatch.icp_prompt || '').trim()) {
        const det = $('inlineIcpDetails');
        if (det) det.open = true;
        $('inlineIcpPrompt')?.focus();
        toast('Add a short ICP description first, then click Save criteria', true);
        return;
      }
      try {
        await api(`/api/batches/${state.activeBatch.id}/run/${step}`, { method: 'POST' });
        setRunButtonsDisabled(true);
      } catch (err) {
        toast(err.message, true);
      }
    });
  });

  $('cancelJobBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    await api(`/api/batches/${state.activeBatch.id}/cancel`, { method: 'POST' });
  });

  // Filters & search (with aria-pressed sync)
  const wireFilterGroup = (containerId, key, loader) => {
    $(containerId).querySelectorAll('.pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        $(containerId).querySelectorAll('.pill').forEach((p) => {
          p.classList.remove('active');
          p.setAttribute('aria-pressed', 'false');
        });
        btn.classList.add('active');
        btn.setAttribute('aria-pressed', 'true');
        state[key] = btn.dataset.filter;
        loader();
      });
    });
  };
  const wireSearch = (inputId, key, loader) => {
    let t = null;
    $(inputId).addEventListener('input', (ev) => {
      clearTimeout(t);
      t = setTimeout(() => {
        state[key] = ev.target.value.trim();
        loader();
      }, 180);
    });
  };

  wireFilterGroup('domFilters', 'domFilter', loadDomains);
  wireSearch('domSearch', 'domQuery', loadDomains);
  wireFilterGroup('compFilters', 'compFilter', loadCompanies);
  wireSearch('compSearch', 'compQuery', loadCompanies);
  wireFilterGroup('leadFilters', 'leadFilter', loadLeads);
  wireSearch('leadSearch', 'leadQuery', loadLeads);

  // Save 3-file delivery pack
  $('savePackBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const out = $('savePackResult');
    out.hidden = false;
    out.innerHTML = '<div class="pack-folder">Saving 3 files...</div>';
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/save-pack`, { method: 'POST' });
      const rowsHtml = res.files
        .map((f) => {
          const isInternal = f.scope === 'rejected_audit';
          return `
            <div class="pack-file-row">
              <span class="mono">${esc(f.filename)}</span>
              <div class="btn-row">
                <span class="cell-sub mono">${f.rows} rows</span>
                <span class="tag ${isInternal ? 'tag-amber' : 'tag-green'}">${esc(f.label)}</span>
              </div>
            </div>`;
        })
        .join('');
      out.innerHTML = `<div class="pack-folder">Saved to <code>${esc(res.folder)}/</code></div>${rowsHtml}`;
      toast(res.message);
    } catch (err) {
      out.innerHTML = `<div class="pack-folder text-danger">${esc(err.message)}</div>`;
      toast(err.message, true);
    }
  });

  $('copyQaTextBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/qa-text`);
      await navigator.clipboard.writeText(res.summary_text);
      toast('QA summary copied to clipboard');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('saveReplCsvBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/save-csv?scope=replacements`, {
        method: 'POST',
      });
      toast(res.message);
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('sendSheetsBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const out = $('sheetsResult');
    out.hidden = false;
    out.textContent = 'Sending...';
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/sheets`, {
        method: 'POST',
        body: JSON.stringify({ sheet_url: $('expSheetUrl').value.trim() }),
      });
      out.textContent = res.message;
      toast(res.message);
    } catch (err) {
      out.textContent = err.message;
      toast(err.message, true);
    }
  });

  $('sendWebhookBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    let mapping = null;
    try {
      mapping = JSON.parse($('expWebhookMapping').value || '{}');
    } catch (_) {
      toast('Field mapping must be valid JSON', true);
      return;
    }
    const out = $('webhookResult');
    out.hidden = false;
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/webhook`, {
        method: 'POST',
        body: JSON.stringify({
          webhook_url: $('expWebhookUrl').value.trim(),
          field_mapping: mapping,
        }),
      });
      out.textContent = JSON.stringify(res, null, 2);
      toast(res.message);
    } catch (err) {
      out.textContent = err.message;
      toast(err.message, true);
    }
  });

  $('bounceCsvInput').addEventListener('change', async (ev) => {
    const file = ev.target.files?.[0];
    if (!file) return;
    $('bounceInput').value = await file.text();
    $('bounceInput').classList.remove('user-invalid-fallback');
    syncFieldAria($('bounceInput'));
    ev.target.value = '';
  });

  $('previewReplaceBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const raw = $('bounceInput').value.trim();
    if (!raw) {
      markFieldInvalid($('bounceInput'));
      $('bounceInput').focus();
      toast('Paste at least one bounced email address', true);
      return;
    }
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/replace/preview`, {
        method: 'POST',
        body: JSON.stringify({ raw_text: raw }),
      });
      state.replacePreviewText = raw;
      renderReplacePreview(res);
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('commitReplaceBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    if (!state.replacePreviewText) {
      markFieldInvalid($('bounceInput'));
      $('bounceInput').focus();
      toast('Paste at least one bounced email address', true);
      return;
    }
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/replace/commit`, {
        method: 'POST',
        body: JSON.stringify({
          raw_text: state.replacePreviewText,
          sync_sheets: $('replaceSyncSheets').checked,
        }),
      });
      renderStats(res.stats);
      $('commitReplaceBtn').disabled = true;
      toast(`Replaced ${res.replacements_available} bounced lead(s)`);
      await Promise.all([loadLeads(), refreshBatchListOnly(), loadClients()]);
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Boot
  await loadHealth();
  await loadClients();
  await loadBatches(null, true);
});
