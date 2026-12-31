const state = {
  health: null,
  batches: [],
  activeBatch: null,
  compFilter: 'all',
  compQuery: '',
  leadFilter: 'delivered',
  leadQuery: '',
  sse: null,
  replacePreviewText: '',
};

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
function toast(msg, isError = false) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.toggle('error', isError);
  el.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), 3800);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: opts.body instanceof FormData ? {} : { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let detail = `HTTP error ${res.status}`;
    try {
      const data = await res.json();
      if (data.detail) detail = data.detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

function updateDryRunUI(enabled) {
  const btn = $('dryRunToggle');
  const label = $('dryRunLabel');
  btn.classList.toggle('mode-dry', enabled);
  btn.classList.toggle('mode-live', !enabled);
  label.textContent = enabled ? 'DRY-RUN (Simulated)' : 'LIVE (Real APIs)';
}

async function loadHealth() {
  state.health = await api('/api/health');
  updateDryRunUI(Boolean(state.health.dry_run));
  renderSettingsModal();
}

function renderSettingsModal() {
  if (!state.health) return;
  const i = state.health.integrations;
  const items = [
    { name: `OpenRouter (${i.openrouter.model})`, ok: i.openrouter.configured, hint: 'OPENROUTER_API_KEY' },
    { name: `Reoon Email Verifier (${i.reoon.mode})`, ok: i.reoon.configured, hint: 'REOON_API_KEY' },
    { name: 'BounceBan (catch-all only)', ok: i.bounceban.configured, hint: 'BOUNCEBAN_API_KEY' },
    {
      name: 'Google Sheets (Service Account)',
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
        <span class="tag ${it.ok ? 'tag-green' : 'tag-amber'}">${it.ok ? 'Configured' : 'Pending'}</span>
      </div>`
    )
    .join('');

  const c = state.health.cache;
  $('cacheStatsGrid').innerHTML = `
    <div class="cache-box"><strong>${c.domains_cached}</strong><span>Cached domains</span></div>
    <div class="cache-box"><strong>${c.emails_cached}</strong><span>Cached emails</span></div>
    <div class="cache-box"><strong>${c.emails_hard_bounced}</strong><span>Bounce blacklist</span></div>
  `;

  const saHint = $('saEmailHint');
  if (i.google_sheets.client_email) {
    saHint.classList.remove('hidden');
    saHint.innerHTML = `Share the spreadsheet as <strong>Editor</strong> with: <code>${esc(i.google_sheets.client_email)}</code>`;
  } else {
    saHint.classList.add('hidden');
  }
}

async function loadBatches(selectId = null) {
  state.batches = await api('/api/batches');
  renderBatchList();
  const targetId = selectId ?? state.activeBatch?.id ?? state.batches[0]?.id;
  if (targetId && state.batches.some((b) => b.id === targetId)) {
    await selectBatch(targetId);
  } else if (state.batches.length === 0) {
    state.activeBatch = null;
    $('emptyState').classList.remove('hidden');
    $('workspace').classList.add('hidden');
  }
}

function renderBatchList() {
  const el = $('batchList');
  if (!state.batches.length) {
    el.innerHTML = '<div class="small-muted" style="padding:8px;">No batches yet.</div>';
    return;
  }
  el.innerHTML = state.batches
    .map((b) => {
      const active = state.activeBatch?.id === b.id ? 'active' : '';
      const del = b.stats?.delivered ?? 0;
      return `
        <button class="batch-item ${active}" data-id="${b.id}" type="button">
          <div class="batch-item-name">${esc(b.name)}</div>
          <div class="batch-item-meta">
            <span>${del}/${b.target_count}</span>
            <span>${b.is_running ? 'running...' : esc(b.status)}</span>
          </div>
        </button>`;
    })
    .join('');

  el.querySelectorAll('.batch-item').forEach((btn) => {
    btn.addEventListener('click', () => selectBatch(Number(btn.dataset.id)));
  });
}

async function selectBatch(batchId) {
  state.activeBatch = await api(`/api/batches/${batchId}`);
  $('emptyState').classList.add('hidden');
  $('workspace').classList.remove('hidden');
  renderBatchList();
  renderWorkspace();
  connectSSE(batchId);
  await Promise.all([loadCompanies(), loadLeads()]);
}

function renderStats(stats) {
  if (!stats) return;
  $('statRaw').textContent = stats.raw_rows;
  $('statActive').textContent = stats.active_leads;
  $('statDups').textContent = stats.duplicates;
  $('statDomAlive').textContent = stats.domains_alive;
  $('statDomTotal').textContent = stats.unique_domains;
  $('statDomDead').textContent = stats.domains_dead;
  $('statIcpOk').textContent = stats.icp_approved;
  $('statIcpRej').textContent = stats.icp_rejected;
  $('statIcpPend').textContent = stats.icp_pending;
  $('statEmailOk').textContent = stats.emails_verified + stats.emails_catch_all_safe;
  $('statCatchAll').textContent = stats.emails_catch_all_unverified;
  $('statEmailBad').textContent = stats.emails_invalid + stats.emails_risky + stats.emails_hard_bounced;
  $('estMv').textContent = stats.estimated_credits?.mv_calls ?? 0;
  $('statDelivered').textContent = stats.delivered;
  $('statReserve').textContent = stats.reserve;
  $('statBounced').textContent = stats.bounced;
}

function renderWorkspace() {
  const b = state.activeBatch;
  if (!b) return;
  $('wsTitle').textContent = b.name;
  $('wsClientLabel').textContent = b.client_name ? `Client: ${b.client_name}` : `Goal: ${b.target_count} leads · max ${b.max_per_domain}/domain`;
  $('bbBadge').textContent = b.use_bounceban ? 'Reoon + BB' : 'Reoon';
  $('bbBadge').title = b.use_bounceban
    ? 'Reoon checks all emails, then BounceBan verifies catch-all emails'
    : 'Reoon only (catch-all emails are discarded)';

  // Config inputs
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

  if (b.latest_job) {
    renderJobBanner(b.latest_job, Boolean(b.is_running));
  } else {
    $('jobBanner').classList.add('hidden');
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
  banner.classList.remove('hidden');
  const labels = {
    domains: 'Step 2: Checking domains',
    icp_sample: 'Step 3: Classifying ICP sample',
    icp_all: 'Step 3: Classifying full ICP',
    verify_emails: 'Steps 6+7: Verifying emails',
    allocate_signals: 'Steps 5b+8: Signals & Allocation',
  };
  const stepText = labels[job.step] || job.step;
  const statusSuffix =
    job.status === 'running'
      ? ' (running...)'
      : job.status === 'completed'
      ? ' — done'
      : job.status === 'cancelled'
      ? ' — cancelled'
      : job.status === 'failed'
      ? ' — failed'
      : '';
  $('jobStepLabel').textContent = `${stepText}${statusSuffix}`;
  const total = Math.max(job.total || 0, 1);
  const pct = job.total ? Math.min(100, Math.round((job.processed / total) * 100)) : isRunning ? 10 : 100;
  $('jobCounter').textContent = `${job.processed || 0} / ${job.total || 0}`;
  $('jobProgressBar').style.width = `${pct}%`;
  const logs = job.logs || job.log_lines || [];
  $('jobLogBox').textContent = logs.join('\n');
  $('cancelJobBtn').classList.toggle('hidden', !isRunning && job.status !== 'running');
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
        if (msg.latest_job) renderJobBanner(msg.latest_job, Boolean(msg.is_running));
        return;
      }
      if (msg.type === 'started' || msg.type === 'progress' || msg.type === 'log') {
        setRunButtonsDisabled(true);
        renderJobBanner(msg, true);
      } else if (msg.type === 'finished') {
        setRunButtonsDisabled(false);
        renderJobBanner(msg, false);
        if (msg.status === 'completed') {
          toast('Step completed successfully!');
        } else if (msg.status === 'failed') {
          toast(`Step failed: ${msg.error_message || 'check the log'}`, true);
        }
        await Promise.all([loadCompanies(), loadLeads(), refreshBatchListOnly()]);
      }
    } catch (_) {}
  };
  state.sse = es;
}

async function refreshBatchListOnly() {
  state.batches = await api('/api/batches');
  renderBatchList();
}

async function loadCompanies() {
  if (!state.activeBatch) return;
  const params = new URLSearchParams();
  if (state.compFilter === 'sample') params.set('sample_only', 'true');
  else if (state.compFilter === 'pending') params.set('icp_status', 'pending');
  else if (state.compFilter === 'approved') params.set('icp_status', 'approved_any');
  else if (state.compFilter === 'rejected') params.set('icp_status', 'rejected_any');
  else if (state.compFilter === 'dead') params.set('domain_status', 'dead_or_parked');
  if (state.compQuery) params.set('q', state.compQuery);

  const rows = await api(`/api/batches/${state.activeBatch.id}/companies?${params}`);
  const tbody = $('companiesTbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="cell-sub" style="padding:18px;text-align:center;">No companies match this filter.</td></tr>';
    return;
  }

  tbody.innerHTML = rows
    .map((c) => {
      const domTag =
        c.domain_status === 'alive'
          ? '<span class="tag tag-green">Live</span>'
          : c.domain_status === 'pending'
          ? '<span class="tag">Pending</span>'
          : `<span class="tag tag-red">${esc(c.domain_status)}</span>`;
      const techs = (c.tech_stack || []).slice(0, 4).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
      const jobsTag = c.has_open_jobs ? `<span class="tag tag-blue">${esc(c.jobs_snippet || 'Jobs')}</span>` : '';

      const icpTag =
        c.icp_status === 'approved' || c.icp_status === 'manual_approved'
          ? `<span class="tag tag-green">${c.icp_status === 'manual_approved' ? 'Approved (manual)' : 'Approved'}</span>`
          : c.icp_status === 'rejected' || c.icp_status === 'manual_rejected'
          ? `<span class="tag tag-red">${c.icp_status === 'manual_rejected' ? 'Rejected (manual)' : 'Rejected'}</span>`
          : '<span class="tag tag-amber">Pending</span>';

      return `
        <tr>
          <td>
            <div class="cell-title">${esc(c.clean_company_name || c.domain)}</div>
            <div class="cell-sub mono">${esc(c.domain)}</div>
            <div class="cell-sub">${esc(c.industry || '')} · ${c.lead_count || 0} leads</div>
          </td>
          <td>
            <div class="tag-row">${domTag}${jobsTag}${techs}</div>
            ${c.fail_reason ? `<div class="cell-sub" style="color:#B91C1C;margin-top:4px;">${esc(c.fail_reason)}</div>` : ''}
          </td>
          <td class="cell-excerpt">
            ${c.icp_reason ? `<div><strong>AI:</strong> ${esc(c.icp_reason)}</div>` : ''}
            ${c.business_summary ? `<div class="cell-sub" style="margin-top:3px;">${esc(c.business_summary)}</div>` : `<div class="cell-sub">${esc((c.homepage_excerpt || '').slice(0, 140))}</div>`}
          </td>
          <td class="mono">${c.icp_score != null ? `${c.icp_score}%` : '—'}</td>
          <td>${icpTag}</td>
          <td>
            <div class="btn-row">
              <button class="btn btn-sm btn-ghost comp-act" data-id="${c.id}" data-status="manual_approved" type="button" title="Manually approve this company">Approve</button>
              <button class="btn btn-sm btn-ghost-danger comp-act" data-id="${c.id}" data-status="manual_rejected" type="button" title="Manually reject this company">Rej.</button>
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

async function loadLeads() {
  if (!state.activeBatch) return;
  const params = new URLSearchParams();
  if (state.leadFilter !== 'all') params.set('delivery_status', state.leadFilter);
  if (state.leadQuery) params.set('q', state.leadQuery);
  const rows = await api(`/api/batches/${state.activeBatch.id}/leads?${params}`);
  const tbody = $('leadsTbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="cell-sub" style="padding:18px;text-align:center;">No leads match this filter.</td></tr>';
    return;
  }

  const emailBadge = (st) => {
    if (st === 'verified') return '<span class="tag tag-green" title="Confirmed deliverable (safe) by Reoon">Valid</span>';
    if (st === 'catch_all_safe') return '<span class="tag tag-blue" title="Catch-all domain verified as deliverable by BounceBan">Catch-all safe</span>';
    if (st === 'catch_all_unverified') return '<span class="tag tag-amber" title="Domain accepts any email — enable BounceBan in ICP Rules to verify">Catch-all</span>';
    if (st === 'pending') return '<span class="tag">Pending</span>';
    return `<span class="tag tag-red">${esc(st)}</span>`;
  };
  const delBadge = (st) => {
    if (st === 'delivered') return '<span class="tag tag-green" title="Included in the final export to the client">Delivered</span>';
    if (st === 'reserve') return '<span class="tag tag-blue" title="Backup pool used to replace hard bounces">Reserve</span>';
    if (st === 'bounced') return '<span class="tag tag-red" title="Reported hard bounce (globally blacklisted)">Hard Bounce</span>';
    if (st.startsWith('excluded_')) return `<span class="tag">${esc(st)}</span>`;
    return `<span class="tag tag-amber">${esc(st)}</span>`;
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
          <span class="signal-editable" data-id="${l.id}" data-signal="${esc(l.buying_signal || '')}" title="Click to edit this buying signal">
            ${esc(l.buying_signal || 'Add signal...')}
          </span>
          <div class="cell-sub">${esc(l.signal_source || '')}</div>
        </td>
        <td>${delBadge(l.delivery_status)}</td>
      </tr>`
    )
    .join('');

  tbody.querySelectorAll('.signal-editable').forEach((el) => {
    el.addEventListener('click', async () => {
      const next = prompt('Edit buying signal / context:', el.dataset.signal || '');
      if (next === null) return;
      try {
        await api(`/api/leads/${el.dataset.id}`, {
          method: 'PATCH',
          body: JSON.stringify({ buying_signal: next }),
        });
        toast('Signal updated.');
        await loadLeads();
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
}

function renderReplacePreview(data) {
  const sum = $('replaceSummary');
  sum.classList.remove('hidden');
  sum.innerHTML =
    `Emails read: <strong>${data.input_count}</strong> · Matched in Delivered: <strong>${data.matched_count}</strong> · ` +
    `Replacements available in Reserve: <strong>${data.replacements_available}</strong>` +
    (data.shortfall ? ` · <span style="color:#B91C1C;">Short by ${data.shortfall} backup lead(s)</span>` : '') +
    (data.unmatched_emails?.length ? ` · ${data.unmatched_emails.length} not found in Delivered` : '');

  const tbody = $('replaceTbody');
  if (!data.pairs?.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="cell-sub" style="padding:14px;">No matching hard bounces found in this batch\'s Delivered leads.</td></tr>';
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
        <td>${esc(p.bounced_company)} <span class="cell-sub mono">(${esc(p.bounced_domain)})</span></td>
        <td>
          ${
            p.replacement_email
              ? `<div class="mono" style="color:#166534;font-size:12px;">${esc(p.replacement_email)}</div><div class="cell-sub">${esc(p.replacement_name)} · ${esc(p.replacement_company)}</div>`
              : '<span class="tag tag-red">No reserve lead available</span>'
          }
        </td>
        <td class="cell-sub">${esc(p.replacement_title || '—')}<br/>${esc(p.replacement_signal || '')}</td>
      </tr>`
    )
    .join('');

  $('commitReplaceBtn').disabled = false;
}

// ---------------------------------------------------------------------------
// Wire events
// ---------------------------------------------------------------------------

document.addEventListener('DOMContentLoaded', async () => {
  // Modals
  $('newBatchBtn').addEventListener('click', () => $('newBatchModal').classList.remove('hidden'));
  $('emptyNewBatchBtn').addEventListener('click', () => $('newBatchModal').classList.remove('hidden'));
  $('settingsBtn').addEventListener('click', async () => {
    await loadHealth();
    $('settingsModal').classList.remove('hidden');
  });
  document.querySelectorAll('[data-close]').forEach((btn) => {
    btn.addEventListener('click', () => $(btn.dataset.close).classList.add('hidden'));
  });

  // Dry-run toggle
  $('dryRunToggle').addEventListener('click', async () => {
    try {
      const next = !state.health?.dry_run;
      const res = await api('/api/settings/dry-run', {
        method: 'POST',
        body: JSON.stringify({ enabled: next }),
      });
      state.health.dry_run = res.dry_run;
      updateDryRunUI(res.dry_run);
      toast(res.dry_run ? 'DRY-RUN mode enabled (no API credits spent).' : 'LIVE mode enabled (real APIs will be called!).');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // New Batch submit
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
      $('newBatchModal').classList.add('hidden');
      ev.target.reset();
      await loadBatches(created.id);
      toast('Batch created!');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Config panel toggle & save
  $('toggleConfigBtn').addEventListener('click', () => $('configPanel').classList.toggle('hidden'));
  $('saveConfigBtn').addEventListener('click', async () => {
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
      renderWorkspace();
      await refreshBatchListOnly();
      toast('Settings saved.');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('deleteBatchBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    if (!confirm(`Delete batch "${state.activeBatch.name}"?`)) return;
    try {
      await api(`/api/batches/${state.activeBatch.id}`, { method: 'DELETE' });
      state.activeBatch = null;
      await loadBatches();
      toast('Batch deleted.');
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Upload CSV / Sample
  $('csvUploadInput').addEventListener('change', async (ev) => {
    const file = ev.target.files?.[0];
    if (!file || !state.activeBatch) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/upload`, { method: 'POST', body: fd });
      renderStats(res.stats);
      toast(`Imported: ${res.ingest.inserted_active} unique leads, ${res.ingest.companies_created} new domains.`);
      await Promise.all([loadCompanies(), loadLeads(), refreshBatchListOnly()]);
    } catch (err) {
      toast(err.message, true);
    } finally {
      ev.target.value = '';
    }
  });

  $('loadSampleBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/load-sample`, { method: 'POST' });
      renderStats(res.stats);
      toast(`Sample CSV loaded: ${res.ingest.inserted_active} unique leads, ${res.ingest.companies_created} companies.`);
      await Promise.all([loadCompanies(), loadLeads(), refreshBatchListOnly()]);
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Run pipeline steps
  document.querySelectorAll('.run-step-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (!state.activeBatch) return;
      try {
        await api(`/api/batches/${state.activeBatch.id}/run/${btn.dataset.step}`, { method: 'POST' });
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

  $('toggleLogBtn').addEventListener('click', () => {
    const box = $('jobLogBox');
    box.classList.toggle('hidden');
    $('toggleLogBtn').textContent = box.classList.contains('hidden') ? 'Show log' : 'Hide log';
  });

  // Tabs
  document.querySelectorAll('.tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach((t) => t.classList.remove('active'));
      document.querySelectorAll('.tab-panel').forEach((p) => p.classList.remove('active'));
      btn.classList.add('active');
      $(`tab-${btn.dataset.tab}`).classList.add('active');
    });
  });

  // Company filters
  $('compFilters').querySelectorAll('.pill').forEach((btn) => {
    btn.addEventListener('click', () => {
      $('compFilters').querySelectorAll('.pill').forEach((p) => p.classList.remove('active'));
      btn.classList.add('active');
      state.compFilter = btn.dataset.filter;
      loadCompanies();
    });
  });
  let compSearchTimer = null;
  $('compSearch').addEventListener('input', (ev) => {
    clearTimeout(compSearchTimer);
    compSearchTimer = setTimeout(() => {
      state.compQuery = ev.target.value.trim();
      loadCompanies();
    }, 200);
  });

  // Lead filters
  $('leadFilters').querySelectorAll('.pill').forEach((btn) => {
    btn.addEventListener('click', () => {
      $('leadFilters').querySelectorAll('.pill').forEach((p) => p.classList.remove('active'));
      btn.classList.add('active');
      state.leadFilter = btn.dataset.filter;
      loadLeads();
    });
  });
  let leadSearchTimer = null;
  $('leadSearch').addEventListener('input', (ev) => {
    clearTimeout(leadSearchTimer);
    leadSearchTimer = setTimeout(() => {
      state.leadQuery = ev.target.value.trim();
      loadLeads();
    }, 200);
  });

  // Save CSV directly to ops/output/
  $('saveOutputCsvBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const out = $('saveCsvResult');
    out.classList.remove('hidden');
    out.textContent = 'Saving...';
    try {
      const res = await api(`/api/batches/${state.activeBatch.id}/export/save-csv?scope=delivered`, {
        method: 'POST',
      });
      out.textContent = res.message;
      toast(res.message);
    } catch (err) {
      out.textContent = err.message;
      toast(err.message, true);
    }
  });

  // Export Google Sheets
  $('sendSheetsBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const out = $('sheetsResult');
    out.classList.remove('hidden');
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
      toast('Invalid field mapping JSON.', true);
      return;
    }
    const out = $('webhookResult');
    out.classList.remove('hidden');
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

  // Preview replacement
  $('previewReplaceBtn').addEventListener('click', async () => {
    if (!state.activeBatch) return;
    const raw = $('bounceInput').value.trim();
    if (!raw) {
      toast('Paste at least one hard-bounced email.', true);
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

  // Commit replacement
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
      toast(`Replacement confirmed! ${res.replacements_available} backup lead(s) promoted.`);
      await Promise.all([loadLeads(), refreshBatchListOnly()]);
    } catch (err) {
      toast(err.message, true);
    }
  });

  // Boot
  await loadHealth();
  await loadBatches();
});
