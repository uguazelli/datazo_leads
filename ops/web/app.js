const state = {
  health: null,
  batches: [],
  activeBatch: null,
  activeStep: 1,
  domFilter: 'all',
  domQuery: '',
  compFilter: 'all',
  compQuery: '',
  leadFilter: 'delivered',
  leadQuery: '',
  sse: null,
  replacePreviewText: '',
};

const COST_PER_ICP = 0.0005;
const COST_PER_REOON = 0.001;
const COST_PER_BOUNCEBAN = 0.008;

function formatUsd(amount) {
  if (!amount || amount <= 0) return '$0.00';
  if (amount < 0.01) return '<$0.01';
  return `$${amount.toFixed(2)}`;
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
 * Progressive enhancement: native <dialog> light-dismiss & [popover="hint"]
 * --------------------------------------------------------------------------- */
function setupModernOverlays() {
  // Light-dismiss fallback for browsers without closedby="any" (e.g., Safari)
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

  // Fallback for popover="hint" (switch toggletips to "auto" on open when unsupported)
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

  // Viewport-aware positioning for top-layer toggletips so they never clip inside tables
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

  document.addEventListener(
    'toggle',
    (e) => {
      const tip = e.target;
      if (!(tip instanceof HTMLElement) || !tip.classList.contains('tip-pop')) return;
      if (e.newState === 'open') {
        const trigger = document.querySelector(`[data-tip-for="${CSS.escape(tip.id)}"]`);
        if (trigger) positionTip(trigger, tip);
      }
    },
    true
  );

  // Hover convenience for pointer users alongside click/tap
  document.addEventListener('pointerenter', (e) => {
    const btn = e.target instanceof Element ? e.target.closest('.tip-btn') : null;
    if (!btn) return;
    const tip = document.getElementById(btn.dataset.tipFor || '');
    if (tip && typeof tip.showPopover === 'function' && !tip.matches(':popover-open')) {
      try {
        tip.showPopover();
        positionTip(btn, tip);
      } catch (_) {}
    }
  }, true);

  document.addEventListener('pointerleave', (e) => {
    const btn = e.target instanceof Element ? e.target.closest('.tip-btn') : null;
    if (!btn) return;
    const tip = document.getElementById(btn.dataset.tipFor || '');
    if (tip && typeof tip.hidePopover === 'function' && tip.matches(':popover-open')) {
      try {
        tip.hidePopover();
      } catch (_) {}
    }
  }, true);
}

/* ---------------------------------------------------------------------------
 * Step navigation & completion calculation
 * --------------------------------------------------------------------------- */
function computeStepCompletion(stats) {
  if (!stats) return {};
  return {
    1: stats.raw_rows > 0,
    2: stats.unique_domains > 0 && stats.domains_pending === 0,
    3: stats.domains_alive > 0 && stats.icp_pending === 0,
    4: stats.icp_approved > 0 && (stats.estimated_credits?.mv_calls ?? 0) === 0 && (stats.emails_verified + stats.emails_catch_all_safe + stats.emails_invalid + stats.emails_risky + stats.emails_catch_all_unverified) > 0,
    5: stats.delivered > 0,
    6: stats.bounced > 0,
  };
}

function computeRecommendedStep(stats) {
  if (!stats || stats.raw_rows === 0) return 1;
  if (stats.domains_pending > 0) return 2;
  if (stats.domains_alive > 0 && stats.icp_approved === 0 && stats.icp_pending > 0) return 3;
  if (stats.icp_pending > 0) return 3;
  if ((stats.emails_verified + stats.emails_catch_all_safe) === 0 && stats.icp_approved > 0) return 4;
  if (stats.delivered === 0 && (stats.emails_verified + stats.emails_catch_all_safe) > 0) return 5;
  return 5;
}

function setActiveStep(stepNum) {
  state.activeStep = Number(stepNum);
  for (let i = 1; i <= 6; i += 1) {
    const tab = $(`tab-step-${i}`);
    const panel = $(`panel-step-${i}`);
    const selected = i === state.activeStep;
    tab.setAttribute('aria-selected', selected ? 'true' : 'false');
    panel.hidden = !selected;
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
    { name: `OpenRouter (${i.openrouter.model})`, ok: i.openrouter.configured, hint: 'OPENROUTER_API_KEY' },
    { name: `Reoon Email Verifier (${i.reoon.mode})`, ok: i.reoon.configured, hint: 'REOON_API_KEY' },
    { name: 'BounceBan (optional catch-all check)', ok: i.bounceban.configured, hint: 'BOUNCEBAN_API_KEY' },
    {
      name: 'Google Sheets (optional)',
      ok: i.google_sheets.configured,
      hint: i.google_sheets.client_email || i.google_sheets.service_account_file,
    },
  ];
  $('integrationsList').innerHTML = items
    .map(
      (it) => `
      <div class="integ-row">
        <div>
          <strong>${esc(it.name)}</strong>
          <div class="cell-sub mono">${esc(it.hint)}</div>
        </div>
        <span class="tag ${it.ok ? 'tag-green' : 'tag-amber'}">${it.ok ? 'Ready' : 'Not set'}</span>
      </div>`
    )
    .join('');

  const c = state.health.cache;
  $('cacheStatsGrid').innerHTML = `
    <div class="cache-box"><strong>${c.domains_cached}</strong><span>Websites cached</span></div>
    <div class="cache-box"><strong>${c.emails_cached}</strong><span>Emails cached</span></div>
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
  if (!state.batches.length) {
    el.innerHTML = '<div class="small-note" style="padding: 8px 4px;">No batches yet.</div>';
    return;
  }
  el.innerHTML = state.batches
    .map((b) => {
      const active = state.activeBatch?.id === b.id ? 'active' : '';
      const del = b.stats?.delivered ?? 0;
      const doneStep = computeRecommendedStep(b.stats);
      const statusText = b.is_running ? 'Running' : del > 0 ? `${del} ready` : `Step ${doneStep} of 6`;
      return `
        <button class="batch-item ${active}" data-id="${b.id}" type="button">
          <div class="batch-item-name">${esc(b.name)}</div>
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

  // Journey rail counts & checkmarks
  $('railCount1').textContent = stats.raw_rows > 0 ? `${stats.active_leads} unique leads` : 'No file yet';
  $('railCount2').textContent = stats.unique_domains > 0 ? `${stats.domains_alive}/${stats.unique_domains} live` : 'Waiting';
  $('railCount3').textContent = stats.domains_alive > 0 ? `${stats.icp_approved} approved` : 'Waiting';
  const totalSafe = stats.emails_verified + stats.emails_catch_all_safe;
  $('railCount4').textContent = totalSafe > 0 ? `${totalSafe} valid` : stats.icp_approved > 0 ? `${stats.estimated_credits?.mv_calls ?? 0} to check` : 'Waiting';
  $('railCount5').textContent = stats.delivered > 0 ? `${stats.delivered} ready` : totalSafe > 0 ? 'Ready to build' : 'Waiting';
  $('railCount6').textContent = stats.bounced > 0 ? `${stats.bounced} replaced` : '0 reported';

  for (let i = 1; i <= 6; i += 1) {
    const stepBtn = $(`tab-step-${i}`);
    const isDone = Boolean(done[i]);
    stepBtn.classList.toggle('is-done', isDone);
    stepBtn.querySelector('.step-circle').textContent = isDone ? '✓' : String(i);
  }

  // Cost badges & live remaining estimate
  const est = stats.estimated_credits || {};
  const icpCalls = est.icp_calls ?? 0;
  const reoonCalls = est.mv_calls ?? 0;
  const bbCalls = state.activeBatch?.use_bounceban ? (est.bb_calls ?? 0) : 0;
  const icpCost = icpCalls * COST_PER_ICP;
  const emailCost = reoonCalls * COST_PER_REOON + bbCalls * COST_PER_BOUNCEBAN;
  const totalEst = icpCost + emailCost;

  $('railCost3').textContent = icpCalls > 0 ? `Paid ~${formatUsd(icpCost)}` : 'Paid';
  $('railCost4').textContent = (reoonCalls + bbCalls) > 0 ? `Paid ~${formatUsd(emailCost)}` : 'Paid';
  $('batchCostEstimate').textContent = state.health?.dry_run
    ? `Est. in Live mode: ~${formatUsd(totalEst)} (Test mode: $0)`
    : `Est. remaining: ${totalEst > 0 ? '~' : ''}${formatUsd(totalEst)}`;

  // Step 1
  $('importStatsRow').hidden = stats.raw_rows === 0;
  $('statRaw').textContent = stats.raw_rows;
  $('statActive').textContent = stats.active_leads;
  $('statDups').textContent = stats.duplicates;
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
}

function renderWorkspace() {
  const b = state.activeBatch;
  if (!b) return;
  $('wsTitle').textContent = b.name;
  $('wsSummaryLine').textContent = `Goal ${b.target_count} leads, max ${b.max_per_domain} per company, BounceBan ${b.use_bounceban ? 'on' : 'off'}`;

  // Step 1 ICP preview
  $('step1IcpPreview').textContent = b.icp_prompt
    ? b.icp_prompt
    : 'Not set yet. Add a short description in Batch settings before Step 3.';

  // Step 3 inline ICP editor
  $('inlineIcpPrompt').value = b.icp_prompt || '';
  $('inlineNegIcp').value = b.negative_icp || '';

  // Step 4 inline BounceBan switch
  $('inlineBounceBan').checked = Boolean(b.use_bounceban);
  $('bounceBanHintText').textContent = b.use_bounceban
    ? 'Enabled. Catch-all emails from Reoon will be re-checked with BounceBan.'
    : 'Currently off. Catch-all emails will be skipped to keep costs low.';

  // Batch settings dialog inputs
  $('cfgName').value = b.name;
  $('cfgTarget').value = b.target_count;
  $('cfgMaxDomain').value = b.max_per_domain;
  $('cfgBuffer').value = b.verify_buffer;
  $('cfgIcp').value = b.icp_prompt || '';
  $('cfgNegIcp').value = b.negative_icp || '';
  $('cfgTitles').value = (b.target_titles || []).join(', ');
  $('cfgSheetUrl').value = b.sheet_url || '';
  $('cfgBounceBan').checked = Boolean(b.use_bounceban);

  // Export links & fields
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
    allocate_signals: 'Building final list',
  };
  const label = labels[job.step] || job.step;
  const suffix =
    job.status === 'running'
      ? ''
      : job.status === 'completed'
      ? ' complete'
      : job.status === 'cancelled'
      ? ' cancelled'
      : job.status === 'failed'
      ? ' failed'
      : '';
  $('jobStepLabel').textContent = `${label}${suffix}`;
  const total = Math.max(job.total || 0, 1);
  const pct = job.total ? Math.min(100, Math.round((job.processed / total) * 100)) : isRunning ? 15 : 100;
  $('jobCounter').textContent = `${job.processed || 0} / ${job.total || 0}`;
  $('jobProgressBar').style.width = `${pct}%`;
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
          toast('Done.');
        } else if (msg.status === 'failed') {
          renderJobBanner(msg, false);
          toast(msg.error_message || 'Step failed. Check the activity log.', true);
        } else {
          renderJobBanner(msg, false);
        }
        await Promise.all([loadDomains(), loadCompanies(), loadLeads(), refreshBatchListOnly()]);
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
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">No websites found. Import a CSV in Step 1 first.</td></tr>';
    return;
  }
  tbody.innerHTML = rows
    .map((c) => {
      const statusBadge =
        c.domain_status === 'alive'
          ? '<span class="tag tag-green">Live</span>'
          : c.domain_status === 'pending'
          ? '<span class="tag">Waiting</span>'
          : `<span class="tag tag-red">${esc(c.domain_status === 'parked' ? 'Parked' : 'Offline')}</span>`;
      const techs = (c.tech_stack || []).slice(0, 4).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
      const jobsTag = c.has_open_jobs ? `<span class="tag tag-blue">${esc(c.jobs_snippet || 'Hiring')}</span>` : '';
      return `
        <tr>
          <td>
            <div class="cell-title">${esc(c.clean_company_name || c.domain)}</div>
            <div class="cell-sub mono">${esc(c.domain)}</div>
          </td>
          <td>
            ${statusBadge}
            ${c.fail_reason ? `<div class="cell-sub" style="color:#B91C1C">${esc(c.fail_reason)}</div>` : ''}
          </td>
          <td>
            <div class="tag-row">${jobsTag}${techs || '<span class="cell-sub">None detected yet</span>'}</div>
          </td>
          <td class="mono">${c.lead_count || 0}</td>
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
    tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">No live companies match this filter.</td></tr>';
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
          </td>
          <td class="mono">${c.icp_score != null ? `${c.icp_score}%` : '—'}</td>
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
 * Step 5: Leads table
 * --------------------------------------------------------------------------- */
async function loadLeads() {
  if (!state.activeBatch) return;
  const params = new URLSearchParams();
  if (state.leadFilter !== 'all') params.set('delivery_status', state.leadFilter);
  if (state.leadQuery) params.set('q', state.leadQuery);
  const rows = await api(`/api/batches/${state.activeBatch.id}/leads?${params}`);
  const tbody = $('leadsTbody');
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
    if (st === 'excluded_dup') return '<span class="tag">Duplicate</span>';
    if (st === 'excluded_domain') return '<span class="tag">Dead site</span>';
    if (st === 'excluded_icp') return '<span class="tag">Off-ICP</span>';
    if (st === 'excluded_email') return '<span class="tag">Bad email</span>';
    return '<span class="tag">Candidate</span>';
  };

  tbody.innerHTML = rows
    .map(
      (l) => `
      <tr>
        <td>
          <div class="cell-title">${esc(l.clean_full_name || '—')}</div>
          <div class="cell-sub">${esc(l.clean_title)}</div>
        </td>
        <td>
          <div class="mono" style="font-size:12px;">${esc(l.email || '—')}</div>
          <div class="tag-row">${emailBadge(l.email_status)}</div>
        </td>
        <td>
          <div class="cell-title">${esc(l.clean_company)}</div>
          <div class="cell-sub mono">${esc(l.domain)}</div>
        </td>
        <td>
          <button type="button" class="signal-btn" data-id="${l.id}" data-signal="${esc(l.buying_signal || '')}">
            ${esc(l.buying_signal || 'Add buying signal')}
          </button>
          ${l.signal_source ? `<div class="cell-sub">${esc(l.signal_source)}</div>` : ''}
        </td>
        <td>${groupBadge(l.delivery_status)}</td>
      </tr>`
    )
    .join('');

  tbody.querySelectorAll('.signal-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const next = prompt('Edit buying signal:', btn.dataset.signal || '');
      if (next === null) return;
      try {
        await api(`/api/leads/${btn.dataset.id}`, {
          method: 'PATCH',
          body: JSON.stringify({ buying_signal: next }),
        });
        toast('Signal saved.');
        await loadLeads();
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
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
    (data.shortfall ? ` (<span style="color:#B91C1C">${data.shortfall} short in Reserve</span>)` : '') +
    (data.unmatched_emails?.length ? `, ${data.unmatched_emails.length} not found in Delivered.` : '.');

  const tbody = $('replaceTbody');
  if (!data.pairs?.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">None of those emails matched a Delivered lead in this batch.</td></tr>';
    $('commitReplaceBtn').disabled = true;
    return;
  }

  tbody.innerHTML = data.pairs
    .map(
      (p) => `
      <tr>
        <td>
          <div class="mono" style="color:#B91C1C;font-size:12px;">${esc(p.bounced_email)}</div>
          <div class="cell-sub">${esc(p.bounced_name)}</div>
        </td>
        <td>
          <div class="cell-title">${esc(p.bounced_company)}</div>
          <div class="cell-sub mono">${esc(p.bounced_domain)}</div>
        </td>
        <td>
          ${
            p.replacement_email
              ? `<div class="mono" style="color:#15803D;font-size:12px;">${esc(p.replacement_email)}</div><div class="cell-sub">${esc(p.replacement_name)}, ${esc(p.replacement_company)}</div>`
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
 * File upload helper (click or drag-and-drop)
 * --------------------------------------------------------------------------- */
async function uploadCsvFile(file) {
  if (!file || !state.activeBatch) return;
  const fd = new FormData();
  fd.append('file', file);
  try {
    const res = await api(`/api/batches/${state.activeBatch.id}/upload`, { method: 'POST', body: fd });
    renderStats(res.stats);
    toast(`Imported ${res.ingest.inserted_active} unique leads across ${res.ingest.companies_created} new companies.`);
    await Promise.all([loadDomains(), loadCompanies(), loadLeads(), refreshBatchListOnly()]);
  } catch (err) {
    toast(err.message, true);
  }
}

/* ---------------------------------------------------------------------------
 * Boot & Event Wiring
 * --------------------------------------------------------------------------- */
document.addEventListener('DOMContentLoaded', async () => {
  setupModernOverlays();

  // Open/close native dialogs
  const openDialog = (id) => {
    const dlg = $(id);
    if (dlg && typeof dlg.showModal === 'function') dlg.showModal();
  };
  $('newBatchBtn').addEventListener('click', () => openDialog('newBatchDialog'));
  $('emptyNewBatchBtn').addEventListener('click', () => openDialog('newBatchDialog'));
  $('editRulesBtn').addEventListener('click', () => openDialog('editRulesDialog'));
  $('step1EditIcpBtn').addEventListener('click', () => openDialog('editRulesDialog'));
  $('settingsBtn').addEventListener('click', async () => {
    await loadHealth();
    openDialog('settingsDialog');
  });
  document.querySelectorAll('[data-close-dialog]').forEach((btn) => {
    btn.addEventListener('click', () => $(btn.dataset.closeDialog)?.close());
  });

  // Journey rail navigation
  for (let i = 1; i <= 6; i += 1) {
    $(`tab-step-${i}`).addEventListener('click', () => setActiveStep(i));
  }
  document.querySelectorAll('.next-step-btn').forEach((btn) => {
    btn.addEventListener('click', () => setActiveStep(Number(btn.dataset.next)));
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
      toast(res.dry_run ? 'Test mode on (no API credits used).' : 'Live mode on. Real APIs will be called.');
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
    try {
      const created = await api('/api/batches', {
        method: 'POST',
        body: JSON.stringify({
          name: String(fd.get('name') || '').trim(),
          target_count: Number(fd.get('target_count') || 500),
          max_per_domain: Number(fd.get('max_per_domain') || 2),
          icp_prompt: String(fd.get('icp_prompt') || '').trim(),
          target_titles: titles,
          use_bounceban: fd.get('use_bounceban') === 'on',
        }),
      });
      $('newBatchDialog').close();
      ev.target.reset();
      await loadBatches(created.id, true);
      toast('Batch created.');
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
      const updated = await api(`/api/batches/${state.activeBatch.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          name: $('cfgName').value.trim(),
          target_count: Number($('cfgTarget').value || 500),
          max_per_domain: Number($('cfgMaxDomain').value || 2),
          verify_buffer: Number($('cfgBuffer').value || 2),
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
      await refreshBatchListOnly();
      toast('Settings saved.');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Inline ICP save in Step 3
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
      toast('Criteria saved.');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Inline BounceBan toggle in Step 4
  $('inlineBounceBan').addEventListener('change', async (ev) => {
    if (!state.activeBatch) return;
    try {
      const updated = await api(`/api/batches/${state.activeBatch.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ use_bounceban: ev.target.checked }),
      });
      state.activeBatch = updated;
      renderWorkspace();
      toast(ev.target.checked ? 'BounceBan enabled for catch-all emails.' : 'BounceBan turned off.');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Delete batch
  $('deleteBatchBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    if (!confirm(`Delete "${state.activeBatch.name}"? This cannot be undone.`)) return;
    try {
      await api(`/api/batches/${state.activeBatch.id}`, { method: 'DELETE' });
      state.activeBatch = null;
      await loadBatches();
      toast('Batch deleted.');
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
      toast(`Loaded 60 sample rows (${res.ingest.inserted_active} unique leads).`);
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
        toast('Add a short ideal customer description first, then click Save criteria.', true);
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

  // Filters & search
  const wireFilterGroup = (containerId, key, loader) => {
    $(containerId).querySelectorAll('.pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        $(containerId).querySelectorAll('.pill').forEach((p) => p.classList.remove('active'));
        btn.classList.add('active');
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

  // Save 3-file delivery pack to ops/output/<batch>_<timestamp>/
  $('savePackBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const out = $('savePackResult');
    out.hidden = false;
    out.innerHTML = '<div class="pack-folder">Saving 3 files...</div>';
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/save-pack`, {
        method: 'POST',
      });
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
      out.innerHTML = `<div class="pack-folder" style="color:#B91C1C">${esc(err.message)}</div>`;
      toast(err.message, true);
    }
  });

  // Copy plain-text QA summary for client email / WhatsApp
  $('copyQaTextBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/qa-text`);
      await navigator.clipboard.writeText(res.summary_text);
      toast('QA summary copied to clipboard.');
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

  // Export Google Sheets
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

  // Export Webhook
  $('sendWebhookBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    let mapping = null;
    try {
      mapping = JSON.parse($('expWebhookMapping').value || '{}');
    } catch (_) {
      toast('Field mapping must be valid JSON.', true);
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

  // Bounce CSV load
  $('bounceCsvInput').addEventListener('change', async (ev) => {
    const file = ev.target.files?.[0];
    if (!file) return;
    $('bounceInput').value = await file.text();
    ev.target.value = '';
  });

  // Preview replacements
  $('previewReplaceBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const raw = $('bounceInput').value.trim();
    if (!raw) {
      toast('Paste at least one bounced email address.', true);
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

  // Confirm replacement
  $('commitReplaceBtn').addEventListener('click', async () => {
    if (!state.activeBatch || !state.replacePreviewText) return;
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
      toast(`Replaced ${res.replacements_available} bounced lead(s).`);
      await Promise.all([loadLeads(), refreshBatchListOnly()]);
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Boot
  await loadHealth();
  await loadBatches(null, true);
});
