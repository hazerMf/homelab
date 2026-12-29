(() => {
  let activeJobId = null;
  let activeJobData = null;
  let activeEventSource = null;

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  // --- Utilities -------------------------------------------------------------
  function fmtTime(sec) {
    const total = Math.max(0, Math.round(Number(sec) || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = (n) => String(n).padStart(2, '0');
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function parseTime(str) {
    const parts = String(str || '0:00').trim().split(':').map((p) => parseInt(p, 10) || 0);
    if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
    if (parts.length === 2) return parts[0] * 60 + parts[1];
    return parts[0] || 0;
  }

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // --- Tabs ------------------------------------------------------------------
  $$('.tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.tab;
      $$('.tab-btn').forEach((b) => {
        b.className = b.dataset.tab === target
          ? 'tab-btn px-3.5 py-2 rounded-lg text-sm font-medium bg-sky-500 text-slate-950'
          : 'tab-btn px-3.5 py-2 rounded-lg text-sm font-medium bg-slate-800 text-slate-300 hover:bg-slate-700';
      });
      $$('.tab-panel').forEach((p) => {
        p.classList.toggle('hidden', p.dataset.panel !== target);
      });
      if (target === 'inbox') refreshInbox();
    });
  });

  // --- URL Mode --------------------------------------------------------------
  $('#url-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const url = $('#url-input').value.trim();
    if (!url) return;
    const resp = await fetch('/api/jobs/url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    if (!resp.ok) return alert((await resp.json()).detail || 'Failed to start job');
    const job = await resp.json();
    $('#url-input').value = '';
    openJob(job.id);
    refreshJobs();
  });

  // --- Search Mode (Albums & Songs) ------------------------------------------
  let searchKind = 'all';

  $$('.kind-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      searchKind = btn.dataset.kind;
      $$('.kind-btn').forEach((b) => {
        b.className = b.dataset.kind === searchKind
          ? 'kind-btn px-3 py-1.5 rounded-md font-medium bg-sky-500 text-slate-950'
          : 'kind-btn px-3 py-1.5 rounded-md font-medium text-slate-300 hover:text-white';
      });
      if ($('#search-input').value.trim()) {
        $('#search-form').dispatchEvent(new Event('submit'));
      }
    });
  });

  $('#search-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const query = $('#search-input').value.trim();
    if (!query) return;
    const sources = $$('.src-chk:checked').map((c) => c.value);
    const box = $('#search-results');
    box.innerHTML = '<div class="text-xs text-slate-400">Searching sources...</div>';

    const resp = await fetch('/api/search', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, kind: searchKind, sources }),
    });
    const data = await resp.json();
    if (!data.results || data.results.length === 0) {
      box.innerHTML = '<div class="text-xs text-slate-400">No matches found. Try fewer words or switch between All / Albums / Songs.</div>';
      return;
    }

    box.innerHTML = data.results.map((r, idx) => {
      const isSong = r.kind === 'song';
      const kindBadge = isSong
        ? '<span class="px-2 py-0.5 text-[10px] font-semibold uppercase rounded bg-violet-500/20 text-violet-300">SONG</span>'
        : '<span class="px-2 py-0.5 text-[10px] font-semibold uppercase rounded bg-sky-500/20 text-sky-300">ALBUM</span>';
      const subtitle = isSong
        ? `${esc(r.artist)}${r.album ? ` • ${esc(r.album)}` : ''}${r.year ? ` (${esc(r.year)})` : ''}`
        : `${esc(r.artist)}${r.year ? ` (${esc(r.year)})` : ''}`;
      const canFetchFullAlbum = isSong && r.source === 'ytmusic' && r.album_browse_id;
      const primaryLabel = r.source === 'slskd'
        ? 'Queue in slskd'
        : (isSong ? 'Fetch Song' : 'Fetch Album');

      return `
        <div class="flex flex-wrap items-center justify-between gap-3 bg-slate-950 border border-slate-800 rounded-lg p-3">
          <div class="flex items-center gap-3 min-w-0 flex-1">
            ${r.thumbnail_url ? `<img src="${esc(r.thumbnail_url)}" alt="" class="w-12 h-12 rounded object-cover border border-slate-800 shrink-0 bg-slate-900" loading="lazy" />` : ''}
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-1.5">
                ${kindBadge}
                <span class="px-2 py-0.5 text-[10px] font-semibold uppercase rounded ${r.is_lossless ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-300'}">${esc(r.source)}</span>
                <span class="text-xs text-slate-400">${esc(r.quality_hint)}</span>
              </div>
              <div class="text-sm font-medium text-white truncate mt-1">${esc(r.title)}</div>
              <div class="text-xs text-slate-400 truncate">${subtitle}</div>
            </div>
          </div>
          <div class="flex items-center gap-2 shrink-0">
            ${canFetchFullAlbum ? `<button data-album-idx="${idx}" class="fetch-full-album-btn px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 font-medium text-xs">Full Album</button>` : ''}
            <button data-result-idx="${idx}" class="fetch-result-btn px-3.5 py-2 rounded-lg bg-sky-500 hover:bg-sky-400 text-slate-950 font-semibold text-xs">
              ${primaryLabel}
            </button>
          </div>
        </div>
      `;
    }).join('');

    $$('.fetch-result-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const item = data.results[Number(btn.dataset.resultIdx)];
        if (item.source === 'slskd') {
          const r = await fetch('/api/slskd/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: item.slskd_username, files: item.slskd_files }),
          });
          const res = await r.json();
          alert(res.message || res.detail || 'Queued in slskd');
        } else {
          const r = await fetch('/api/jobs/url', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              url: item.url,
              source_hint: item.source,
              album_artist: item.artist,
              album: item.album,
              year: item.year,
              cover_url: item.thumbnail_url || '',
            }),
          });
          const job = await r.json();
          openJob(job.id);
          refreshJobs();
        }
      });
    });

    $$('.fetch-full-album-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const item = data.results[Number(btn.dataset.albumIdx)];
        const r = await fetch('/api/jobs/ytmusic-album', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            browse_id: item.album_browse_id,
            album_artist: item.artist,
            album: item.album,
            year: item.year,
            cover_url: item.thumbnail_url || '',
          }),
        });
        if (!r.ok) return alert((await r.json()).detail || 'Failed to resolve full album');
        const job = await r.json();
        openJob(job.id);
        refreshJobs();
      });
    });
  });

  // --- Inbox & ZIP Mode ------------------------------------------------------
  async function refreshInbox() {
    const box = $('#inbox-list');
    box.innerHTML = '<div class="text-xs text-slate-400">Scanning /inbox...</div>';
    const resp = await fetch('/api/inbox');
    const data = await resp.json();
    if (!data.folders || data.folders.length === 0) {
      box.innerHTML = '<div class="text-xs text-slate-500">Inbox is empty. Downloads from slskd appear here.</div>';
      return;
    }
    box.innerHTML = data.folders.map((f) => `
      <div class="flex items-center justify-between gap-2 bg-slate-900 border border-slate-800 rounded-lg px-3 py-2">
        <div class="min-w-0">
          <div class="text-xs font-medium text-white truncate">${esc(f.folder_name)}</div>
          <div class="text-[11px] text-slate-400">${f.track_count} tracks • <span class="${f.is_lossless ? 'text-emerald-300' : 'text-slate-300'}">${esc(f.quality_hint)}</span></div>
        </div>
        <button data-folder="${esc(f.folder_name)}" class="import-inbox-btn px-3 py-1.5 rounded bg-sky-500 hover:bg-sky-400 text-slate-950 font-semibold text-xs">Stage</button>
      </div>
    `).join('');

    $$('.import-inbox-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const resp2 = await fetch('/api/jobs/inbox', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ folder_name: btn.dataset.folder }),
        });
        const job = await resp2.json();
        openJob(job.id);
        refreshJobs();
      });
    });
  }

  $('#refresh-inbox-btn').addEventListener('click', refreshInbox);

  $('#zip-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = $('#zip-file');
    if (!input.files.length) return;
    const fd = new FormData();
    fd.append('file', input.files[0]);
    const resp = await fetch('/api/jobs/upload-zip', { method: 'POST', body: fd });
    if (!resp.ok) return alert((await resp.json()).detail || 'ZIP upload failed');
    const job = await resp.json();
    input.value = '';
    openJob(job.id);
    refreshJobs();
  });

  // --- Job Workspace & SSE ---------------------------------------------------
  async function openJob(jobId) {
    activeJobId = jobId;
    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }

    $('#workspace').classList.remove('hidden');
    $('#live-logs').textContent = '';

    await loadJobState(jobId);

    const es = new EventSource(`/api/jobs/${jobId}/events`);
    activeEventSource = es;

    es.addEventListener('log', (ev) => {
      const entry = JSON.parse(ev.data);
      const pre = $('#live-logs');
      pre.textContent += `[${entry.level}] ${entry.message}\n`;
      pre.scrollTop = pre.scrollHeight;
    });

    es.addEventListener('status', async () => {
      await loadJobState(jobId);
      refreshJobs();
    });

    es.onerror = () => {
      es.close();
    };
  }

  async function loadJobState(jobId) {
    const resp = await fetch(`/api/jobs/${jobId}`);
    if (!resp.ok) return;
    const job = await resp.json();
    activeJobData = job;

    $('#active-job-id').textContent = `#${job.id}`;
    $('#active-job-source').textContent = job.source_input;
    $('#active-job-status').textContent = job.status.replace(/_/g, ' ');

    const logsEl = $('#live-logs');
    if (job.logs && job.logs.length) {
      logsEl.textContent = job.logs.map((l) => `[${l.level}] ${l.message}`).join('\n') + '\n';
      logsEl.scrollTop = logsEl.scrollHeight;
    }

    $('#splitter-card').classList.toggle('hidden', job.status !== 'needs_split');
    $('#review-card').classList.toggle('hidden', job.status !== 'ready_for_review');

    if (job.status === 'needs_split') renderSplitTable(job.splits || []);
    if (job.status === 'ready_for_review') renderReviewCard(job);
  }

  // --- Splitter Table --------------------------------------------------------
  function renderSplitTable(splits) {
    const tbody = $('#split-rows');
    tbody.innerHTML = splits.map((s) => splitRowHtml(s)).join('');
    bindRemoveRowButtons();
  }

  function splitRowHtml(s) {
    return `
      <tr class="split-row">
        <td class="py-1.5 pr-2"><input type="number" min="1" value="${s.track_number}" class="sp-num w-12 bg-slate-950 border border-slate-700 rounded px-2 py-1" /></td>
        <td class="py-1.5 pr-2"><input type="text" value="${fmtTime(s.start_sec)}" class="sp-start w-24 bg-slate-950 border border-slate-700 rounded px-2 py-1 font-mono" /></td>
        <td class="py-1.5 pr-2"><input type="text" value="${esc(s.title)}" class="sp-title w-full bg-slate-950 border border-slate-700 rounded px-2 py-1" /></td>
        <td class="py-1.5 pr-2"><input type="text" value="${esc(s.artist || '')}" class="sp-artist w-full bg-slate-950 border border-slate-700 rounded px-2 py-1" /></td>
        <td class="py-1.5 text-right"><button type="button" class="rm-row text-rose-400 hover:text-rose-300 px-1">✕</button></td>
      </tr>
    `;
  }

  function bindRemoveRowButtons() {
    $$('.rm-row').forEach((b) => b.onclick = () => b.closest('tr').remove());
  }

  $('#add-split-row').addEventListener('click', () => {
    const rows = $$('.split-row');
    $('#split-rows').insertAdjacentHTML('beforeend', splitRowHtml({
      track_number: rows.length + 1,
      start_sec: 0,
      title: `Track ${rows.length + 1}`,
      artist: '',
    }));
    bindRemoveRowButtons();
  });

  $('#run-split-btn').addEventListener('click', async () => {
    const tracks = $$('.split-row').map((row, idx) => ({
      track_number: parseInt(row.querySelector('.sp-num').value, 10) || (idx + 1),
      start_sec: parseTime(row.querySelector('.sp-start').value),
      title: row.querySelector('.sp-title').value.trim() || `Track ${idx + 1}`,
      artist: row.querySelector('.sp-artist').value.trim(),
    }));

    const resp = await fetch(`/api/jobs/${activeJobId}/split`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tracks }),
    });
    if (!resp.ok) return alert((await resp.json()).detail || 'Split failed');
    await loadJobState(activeJobId);
    refreshJobs();
  });

  // --- Subsonic Review Card --------------------------------------------------
  function renderReviewCard(job) {
    const m = job.metadata || {};
    $('#meta-album-artist').value = m.album_artist || '';
    $('#meta-album').value = m.album || '';
    $('#meta-year').value = m.year || '';
    $('#meta-genre').value = m.genre || '';
    $('#cover-url-override').value = '';
    $('#cover-preview').src = `/api/jobs/${job.id}/cover?t=${Date.now()}`;

    const tracks = m.tracks || [];
    const anyLossless = tracks.some((t) => t.quality && t.quality.is_lossless);
    const anyLow = tracks.some((t) => t.quality && t.quality.low_bitrate_warning);
    $('#quality-summary').innerHTML = `
      <span class="px-2.5 py-1 rounded-full ${anyLossless ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-300'}">
        ${anyLossless ? 'Lossless Detected' : 'Lossy Audio'}
      </span>
      ${anyLow ? '<span class="px-2.5 py-1 rounded-full bg-amber-500/20 text-amber-300">Low Bitrate (&lt;192 kbps)</span>' : ''}
    `;

    $('#review-tracks').innerHTML = tracks.map((t) => `
      <tr class="rv-row" data-filename="${esc(t.filename)}">
        <td class="py-1.5 pr-2"><input type="number" min="1" value="${t.disc_number || 1}" class="rv-disc w-12 bg-slate-950 border border-slate-700 rounded px-2 py-1" /></td>
        <td class="py-1.5 pr-2"><input type="number" min="1" value="${t.track_number}" class="rv-num w-12 bg-slate-950 border border-slate-700 rounded px-2 py-1" /></td>
        <td class="py-1.5 pr-2"><input type="text" value="${esc(t.title)}" class="rv-title w-full bg-slate-950 border border-slate-700 rounded px-2 py-1" /></td>
        <td class="py-1.5 pr-2"><input type="text" value="${esc(t.artist || '')}" class="rv-artist w-full bg-slate-950 border border-slate-700 rounded px-2 py-1" /></td>
        <td class="py-1.5 pr-2">
          <span class="px-2 py-0.5 rounded text-[11px] ${(t.quality && t.quality.is_lossless) ? 'bg-emerald-500/15 text-emerald-300' : (t.quality && t.quality.low_bitrate_warning) ? 'bg-amber-500/15 text-amber-300' : 'bg-slate-800 text-slate-300'}">
            ${esc((t.quality && t.quality.badge) || 'Audio')}
          </span>
        </td>
      </tr>
    `).join('');
  }

  $('#cover-upload').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    if (!file || !activeJobId) return;
    const fd = new FormData();
    fd.append('file', file);
    const resp = await fetch(`/api/jobs/${activeJobId}/cover`, { method: 'POST', body: fd });
    if (resp.ok) $('#cover-preview').src = `/api/jobs/${activeJobId}/cover?t=${Date.now()}`;
  });

  $('#commit-btn').addEventListener('click', async () => {
    const tracks = $$('.rv-row').map((row, idx) => ({
      filename: row.dataset.filename,
      disc_number: parseInt(row.querySelector('.rv-disc').value, 10) || 1,
      track_number: parseInt(row.querySelector('.rv-num').value, 10) || (idx + 1),
      title: row.querySelector('.rv-title').value.trim() || `Track ${idx + 1}`,
      artist: row.querySelector('.rv-artist').value.trim(),
    }));
    const totalDiscs = Math.max(1, ...tracks.map((t) => t.disc_number));

    const payload = {
      metadata: {
        album_artist: $('#meta-album-artist').value.trim() || 'Unknown Artist',
        album: $('#meta-album').value.trim() || 'Unknown Album',
        year: $('#meta-year').value.trim(),
        genre: $('#meta-genre').value.trim(),
        total_discs: totalDiscs,
        cover_url: (activeJobData?.metadata?.cover_url) || '',
        has_cover_file: true,
        tracks,
      },
      cover_url_override: $('#cover-url-override').value.trim(),
      trigger_navidrome_scan: $('#trigger-scan').checked,
    };

    const btn = $('#commit-btn');
    btn.disabled = true;
    btn.textContent = 'Importing...';
    try {
      const resp = await fetch(`/api/jobs/${activeJobId}/commit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const res = await resp.json();
      if (!resp.ok) throw new Error(res.detail || 'Import failed');
      await loadJobState(activeJobId);
      refreshJobs();
    } catch (err) {
      alert(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = 'Approve & Import to Navidrome';
    }
  });

  // --- Job History -----------------------------------------------------------
  async function refreshJobs() {
    const resp = await fetch('/api/jobs');
    const data = await resp.json();
    const list = $('#jobs-list');
    if (!data.jobs || !data.jobs.length) {
      list.innerHTML = '<div class="py-3 text-xs text-slate-500">No jobs yet. Paste a URL, search an album, or load from Inbox above.</div>';
      return;
    }

    list.innerHTML = data.jobs.map((j) => `
      <div class="py-2.5 flex flex-wrap items-center justify-between gap-2">
        <button data-open="${j.id}" class="open-job-btn text-left min-w-0 flex-1 hover:text-sky-300">
          <span class="font-mono text-xs text-sky-400">#${j.id}</span>
          <span class="mx-2 text-xs uppercase px-2 py-0.5 rounded bg-slate-800 text-slate-300">${esc(j.status.replace(/_/g, ' '))}</span>
          <span class="text-slate-200 truncate">${esc(j.metadata?.album || j.source_input)}</span>
        </button>
        <button data-del="${j.id}" class="del-job-btn text-xs text-slate-500 hover:text-rose-400 px-2">Delete</button>
      </div>
    `).join('');

    $$('.open-job-btn').forEach((b) => b.onclick = () => openJob(b.dataset.open));
    $$('.del-job-btn').forEach((b) => b.onclick = async () => {
      await fetch(`/api/jobs/${b.dataset.del}`, { method: 'DELETE' });
      if (activeJobId === b.dataset.del) $('#workspace').classList.add('hidden');
      refreshJobs();
    });
  }

  $('#refresh-jobs-btn').addEventListener('click', refreshJobs);
  refreshJobs();
})();
