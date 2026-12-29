(() => {
  let latestSnap = null;
  let hostUptimeSec = 0;

  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtUptime(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    const p = (n) => String(n).padStart(2, '0');
    return `${p(d)}:${p(h)}:${p(m)}:${p(r)}`;
  }

  function showToast(title, body) {
    $('#toast-title').textContent = title;
    $('#toast-body').textContent = body;
    $('#toast').classList.remove('hidden');
    clearTimeout(window._magiToast);
    window._magiToast = setTimeout(() => $('#toast').classList.add('hidden'), 3500);
  }

  // --- Navigation ------------------------------------------------------------
  function setTab(tab) {
    $$('.tab-pane').forEach((el) => el.classList.toggle('hidden', el.id !== `pane-${tab}`));
    $$('.top-tab').forEach((btn) => btn.classList.toggle('active', btn.dataset.tab === tab));
  }
  $$('.top-tab').forEach((btn) => btn.addEventListener('click', () => setTab(btn.dataset.tab)));
  $$('.triad-node').forEach((el) => el.addEventListener('click', () => setTab(el.dataset.jump)));

  // CRT toggle
  $('#crt-toggle').addEventListener('click', () => {
    const on = $('#root').classList.toggle('eva-crt');
    $('#crt-toggle').textContent = on ? 'FX: CRT ON' : 'FX: CRT OFF';
  });

  // Logs modal
  function closeLogsModal() { $('#logs-modal').classList.add('hidden'); }
  $('#logs-modal-close').addEventListener('click', closeLogsModal);
  $('#logs-modal').addEventListener('click', (e) => { if (e.target.id === 'logs-modal') closeLogsModal(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeLogsModal(); });

  async function openContainerLogs(name) {
    $('#logs-modal-title').textContent = `LIVE LOGS // ${name.toUpperCase()}`;
    $('#logs-modal-body').textContent = 'Fetching recent logs from Docker Engine...';
    $('#logs-modal').classList.remove('hidden');
    try {
      const resp = await fetch(`/api/containers/${encodeURIComponent(name)}/logs?tail=100`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || 'Log fetch failed');
      $('#logs-modal-body').textContent = (data.lines && data.lines.length) ? data.lines.join('\n') : '(No log output)';
    } catch (err) {
      $('#logs-modal-body').textContent = `ERROR: ${err.message}`;
    }
  }

  // --- Render Live Snapshot --------------------------------------------------
  function renderSnapshot(snap) {
    latestSnap = snap;
    const { host, docker, triad, pihole, media, watchdog, config } = snap;
    const isEmergency = triad.overall === 'alert';
    const isStandby = triad.overall === 'standby';

    $('#root').classList.toggle('emergency', isEmergency);
    hostUptimeSec = host.uptime_seconds || 0;
    $('#uptime-readout').textContent = fmtUptime(hostUptimeSec);
    $('#uptime-readout').className = isEmergency
      ? 'uptime-big tabular c-red glow-red'
      : 'uptime-big tabular c-amber glow-amber';

    $('#host-cores-lbl').textContent = `${host.cpu_cores} CORES • LOAD ${host.load_1m}`;
    $('#power-hatch').className = isEmergency ? 'hatch-red' : 'hatch-amber';

    // Mode pills & status chips
    $('#mode-pill').textContent = isEmergency ? 'CRITICAL' : isStandby ? 'STANDBY' : 'NOMINAL';
    $('#mode-pill').className = isEmergency ? 'chip chip-red' : isStandby ? 'chip chip-amber' : 'chip chip-mint';
    $('#chip-standby').className = isStandby ? 'chip chip-amber' : 'chip';
    $('#chip-nominal').className = (!isEmergency && !isStandby) ? 'chip chip-mint' : 'chip';
    $('#chip-critical').className = isEmergency ? 'chip chip-red' : 'chip';

    // Docker connectivity & stack counts
    $('#docker-conn-lbl').textContent = docker.available ? 'CONNECTED' : 'OFFLINE';
    $('#docker-conn-lbl').className = docker.available ? 'c-mint bold' : 'c-red bold';
    ['core', 'apps', 'ops'].forEach((st) => {
      const info = triad.stacks[st];
      $(`#cnt-${st}`).textContent = `${info.healthy}/${info.total}`;
      $(`#cnt-${st}`).className = info.status === 'alert' ? 'c-red bold' : info.status === 'standby' ? 'c-yellow bold' : 'c-mint bold';
    });

    // Update native links from server config
    const urls = (config && config.urls) || {};
    if (urls.pihole) $('#link-pihole').href = urls.pihole;
    if (urls.music) $('#link-music').href = urls.music;
    if (urls.crate) $('#link-crate').href = urls.crate;
    if (urls.slskd) $('#link-slskd').href = urls.slskd;
    if (urls.sync) $('#link-sync').href = urls.sync;
    if (urls.dockge) $('#link-dockge').href = urls.dockge;
    if (urls.monitor) $('#link-monitor').href = urls.monitor;
    if (urls.kuma) $('#link-kuma').href = urls.kuma;
    if (urls.homepage) {
      $('#link-homepage').href = urls.homepage;
      $('#link-homepage-top').href = urls.homepage;
    }
    if (urls.vaultwarden) $('#link-vault').href = urls.vaultwarden;
    if (urls.actual) $('#link-actual').href = urls.actual;
    if (config && config.tailscale_domain) {
      $('#ts-chip').textContent = `TS: ${config.tailscale_domain}`;
    }

    // Top KPIs
    $('#kpi-sync').textContent = `${triad.sync_ratio.toFixed(1)}%`;
    $('#kpi-sync').className = isEmergency ? 'kpi-val c-red glow-red tabular' : 'kpi-val c-mint glow-mint tabular';
    $('#kpi-sync-sub').textContent = `${triad.total_healthy}/${triad.total_containers} CONTAINERS HEALTHY`;

    if (pihole.available) {
      $('#kpi-dns').textContent = `${pihole.percent_blocked}%`;
      $('#kpi-dns-sub').textContent = pihole.blocking
        ? `${pihole.queries_blocked.toLocaleString()} / ${pihole.queries_total.toLocaleString()} BLOCKED`
        : 'AD-BLOCKING PAUSED';
    } else {
      $('#kpi-dns').textContent = 'N/A';
      $('#kpi-dns-sub').textContent = pihole.error || 'PI-HOLE API UNREACHABLE';
    }

    const cd = media.cratedrop || {};
    const nav = media.navidrome || {};
    if (cd.available) {
      $('#kpi-media').textContent = `${cd.inbox_count} INBOX`;
      $('#kpi-media-sub').textContent = `CRATEDROP OK • ${cd.review_pending} REVIEW • NAV ${nav.available ? 'ONLINE' : 'OFF'}`;
    } else {
      $('#kpi-media').textContent = nav.available ? 'NAV OK' : 'OFFLINE';
      $('#kpi-media-sub').textContent = 'CRATEDROP UNREACHABLE';
    }

    $('#kpi-ram').textContent = `${host.ram_used_gb} / ${host.ram_total_gb}G`;
    $('#kpi-ram-sub').textContent = `RAM ${host.ram_pct}% • CPU ${host.cpu_pct}%`;

    // Stacked Pillar Meters
    const tempTxt = host.cpu_temp_c !== null ? `CPU TEMP ${host.cpu_temp_c}°C • ` : '';
    $('#meter-meta-lbl').textContent = `${tempTxt}80% LIMIT LINE`;
    renderPillars(host, pihole, isEmergency);

    // Summary strips
    const hPct = triad.total_containers ? Math.round((triad.total_healthy / triad.total_containers) * 100) : 0;
    $('#strip-healthy-lbl').textContent = `${hPct}% (${triad.total_healthy}/${triad.total_containers})`;
    $('#strip-healthy-lbl').className = isEmergency ? 'c-red bold tabular' : 'c-mint bold tabular';
    $('#strip-healthy-bar').style.width = `${hPct}%`;
    $('#strip-healthy-bar').style.background = isEmergency ? '#e82626' : '#4ee89a';

    const dsk = host.data_disk || {};
    $('#strip-nas-lbl').textContent = `${dsk.percent || 0}% (${dsk.used_gb || 0} / ${dsk.total_gb || 0} GB)`;
    $('#strip-nas-bar').style.width = `${Math.min(100, dsk.percent || 0)}%`;

    // Solid-Fill MAGI Triad Consensus
    $('#svg-wd-txt').textContent = watchdog.disabled_count > 0
      ? `WATCHDOG : ${watchdog.disabled_count} PAUSED`
      : 'WATCHDOG : ACTIVE';

    ['core', 'apps', 'ops'].forEach((st) => {
      const info = triad.stacks[st];
      const poly = $(`#triad-poly-${st}`);
      const sub = $(`#triad-sub-${st}`);
      const s1 = $(`#stamp-1-${st}`);
      const s2 = $(`#stamp-2-${st}`);

      if (info.status === 'alert') {
        poly.setAttribute('fill', '#e82626');
        sub.textContent = `${st.toUpperCase()} // ALERT`;
        s1.textContent = '否'; s2.textContent = '決';
        s1.setAttribute('fill', '#ff5c5c'); s2.setAttribute('fill', '#ff5c5c');
      } else if (info.status === 'standby') {
        poly.setAttribute('fill', '#ffb31a');
        sub.textContent = `${st.toUpperCase()} // ${info.healthy}/${info.total} STBY`;
        s1.textContent = '待'; s2.textContent = '機';
        s1.setAttribute('fill', '#ffb31a'); s2.setAttribute('fill', '#ffb31a');
      } else {
        poly.setAttribute('fill', '#4ee89a');
        sub.textContent = `${st.toUpperCase()} // ${info.healthy}/${info.total} OK`;
        s1.textContent = '可'; s2.textContent = '決';
        s1.setAttribute('fill', '#4ee89a'); s2.setAttribute('fill', '#4ee89a');
      }
    });

    const vRect = $('#verdict-rect');
    const vTxt = $('#verdict-txt');
    if (isEmergency) {
      vRect.setAttribute('stroke', '#e82626');
      vTxt.setAttribute('fill', '#ff5c5c');
      vTxt.textContent = `否決 ${triad.nominal_stacks}/3`;
    } else if (isStandby) {
      vRect.setAttribute('stroke', '#ffb31a');
      vTxt.setAttribute('fill', '#ffb31a');
      vTxt.textContent = `待機 ${triad.nominal_stacks}/3`;
    } else {
      vRect.setAttribute('stroke', '#4ee89a');
      vTxt.setAttribute('fill', '#4ee89a');
      vTxt.textContent = `可決 ${triad.nominal_stacks}/3`;
    }

    // System check dots
    $('#chk-docker').style.background = docker.available ? '#4ee89a' : '#e82626';
    $('#chk-pihole').style.background = pihole.available ? (pihole.blocking ? '#4ee89a' : '#ffb31a') : '#e82626';
    $('#chk-media').style.background = (cd.available || nav.available) ? '#4ee89a' : '#ffb31a';
    $('#chk-wd').style.background = isEmergency ? '#e82626' : (watchdog.disabled_count > 0 ? '#ffb31a' : '#4ee89a');

    // Watchdog log feed
    const wLogs = watchdog.recent_logs || [];
    $('#watchdog-log-box').innerHTML = wLogs.length
      ? wLogs.slice().reverse().map((l) => `<div class="${l.includes('CRITICAL') || l.includes('ERROR') ? 'c-red' : l.includes('WARN') ? 'c-yellow' : 'c-muted'}">${esc(l)}</div>`).join('')
      : `<div class="c-mint">[OK] Watchdog clean • ${watchdog.disabled_count} disabled app(s) • Polling live every 3s.</div>`;

    // Render tables & detail tabs
    renderSectorTable(triad, pihole, media, urls);
    renderCoreTab(pihole);
    renderMediaTab(media);
    renderVaultTab(docker.containers || []);
    renderMatrix(docker.containers || []);
  }

  function renderPillars(host, pihole, isEmergency) {
    const dnsPct = pihole.available ? Math.round(pihole.percent_blocked) : 0;
    const cols = [
      { label: 'CPU', pct: Math.round(host.cpu_pct || 0), alert: isEmergency || (host.cpu_pct >= 80) },
      { label: 'RAM', pct: Math.round(host.ram_pct || 0), alert: (host.ram_pct >= 80) },
      { label: 'SSD', pct: Math.round((host.appdata_disk && host.appdata_disk.percent) || 0), alert: ((host.appdata_disk && host.appdata_disk.percent) || 0) >= 80 },
      { label: 'NAS', pct: Math.round((host.data_disk && host.data_disk.percent) || 0), alert: ((host.data_disk && host.data_disk.percent) || 0) >= 80 },
      { label: 'DNS', pct: dnsPct, alert: pihole.available && pihole.blocking === false },
    ];
    const totalBars = 8;
    $('#pillar-meters').innerHTML = cols.map((col) => {
      const lit = col.pct > 0 ? Math.max(1, Math.round((col.pct / 100) * totalBars)) : 0;
      const color = col.alert ? '#e82626' : '#4ee89a';
      const bars = Array.from({ length: totalBars }, (_, i) => {
        const on = (totalBars - i) <= lit;
        return `<div class="pillar-cell" style="background:${on ? color : 'rgba(255,255,255,0.06)'}"></div>`;
      }).join('');
      return `
        <div class="pillar-col">
          <div class="pillar-stack">${bars}</div>
          <div class="c-amber bold" style="padding-top:4px;">${col.label}</div>
          <div class="c-muted tabular">${col.pct}%</div>
        </div>
      `;
    }).join('');
  }

  function renderSectorTable(triad, pihole, media, urls) {
    const badge = (status) => {
      if (status === 'alert') return '<span class="chip chip-red">CRITICAL</span>';
      if (status === 'standby') return '<span class="chip chip-amber">STANDBY</span>';
      return '<span class="chip chip-mint">NOMINAL</span>';
    };

    const cd = media.cratedrop || {};
    const rows = [
      {
        code: 'S-01',
        name: 'CORE // PI-HOLE & CADDY',
        metric: pihole.available ? `${pihole.percent_blocked}% BLOCKED (${pihole.blocking ? 'ON' : 'PAUSED'})` : `${triad.stacks.core.healthy}/${triad.stacks.core.total} ONLINE`,
        status: badge(triad.stacks.core.status),
        jump: 'core',
        native: urls.pihole || '#',
      },
      {
        code: 'S-02',
        name: 'AUDIO // CRATEDROP & NAVIDROME',
        metric: cd.available ? `${cd.inbox_count} INBOX • ${cd.review_pending} REVIEW` : `${triad.stacks.apps.healthy}/${triad.stacks.apps.total} APPS`,
        status: badge(triad.stacks.apps.status),
        jump: 'media',
        native: urls.crate || '#',
      },
      {
        code: 'S-03',
        name: 'VAULT // VAULTWARDEN & ACTUAL',
        metric: 'TAILSCALE HTTPS (:443 / :5006)',
        status: badge(triad.stacks.apps.status),
        jump: 'vault',
        native: urls.actual || '#',
      },
      {
        code: 'S-04',
        name: 'OPS // DOCKGE, BESZEL & WATCHDOG',
        metric: `${triad.total_healthy}/${triad.total_containers} CONTAINERS HEALTHY`,
        status: badge(triad.stacks.ops.status),
        jump: 'ops',
        native: urls.dockge || '#',
      },
    ];

    $('#sector-table').innerHTML = rows.map((r) => `
      <tr class="clickable sector-row" data-jump="${r.jump}">
        <td class="c-amber bold">${r.code}</td>
        <td class="c-white bold">${r.name}</td>
        <td class="c-muted tabular">${esc(r.metric)}</td>
        <td>${r.status}</td>
        <td style="text-align:right;">
          <a href="${esc(r.native)}" target="_blank" rel="noopener" class="btn btn-sm native-stop">↗</a>
        </td>
      </tr>
    `).join('');

    $$('.sector-row').forEach((tr) => {
      tr.addEventListener('click', (e) => {
        if (e.target.closest('.native-stop')) return;
        setTab(tr.dataset.jump);
      });
    });
  }

  function renderCoreTab(pihole) {
    $('#ph-total').textContent = pihole.available ? pihole.queries_total.toLocaleString() : 'N/A';
    $('#ph-blocked').textContent = pihole.available ? `${pihole.queries_blocked.toLocaleString()} (${pihole.percent_blocked}%)` : 'N/A';
    $('#ph-clients').textContent = pihole.available ? String(pihole.active_clients ?? '--') : 'N/A';

    const btn = $('#dns-pause-btn');
    if (!pihole.available) {
      $('#ph-status').textContent = 'UNREACHABLE';
      $('#ph-status').className = 'bold c-red';
      btn.disabled = true;
    } else if (pihole.blocking) {
      $('#ph-status').textContent = 'ENABLED';
      $('#ph-status').className = 'bold c-mint';
      btn.textContent = 'PAUSE AD-BLOCKING (5M)';
      btn.dataset.nextEnabled = 'false';
      btn.disabled = false;
    } else {
      $('#ph-status').textContent = pihole.timer_sec ? `PAUSED (${pihole.timer_sec}s)` : 'PAUSED';
      $('#ph-status').className = 'bold c-yellow';
      btn.textContent = 'RESUME AD-BLOCKING';
      btn.dataset.nextEnabled = 'true';
      btn.disabled = false;
    }
  }

  function renderMediaTab(media) {
    const cd = media.cratedrop || {};
    const nav = media.navidrome || {};
    const sl = media.slskd || {};

    if (cd.available) {
      const jobsHtml = (cd.recent_jobs || []).length
        ? cd.recent_jobs.map((j) => `<div><span class="c-amber">#${esc(j.id)}</span> [${esc(j.status)}] ${esc(j.title)}</div>`).join('')
        : '<div class="c-muted">No recent CrateDrop jobs yet.</div>';
      $('#crate-status-box').innerHTML = `
        <div class="c-mint">[ONLINE] Inbox: ${cd.inbox_count} folder(s) • Active: ${cd.active_jobs} • Review pending: ${cd.review_pending}</div>
        ${jobsHtml}
      `;
    } else {
      $('#crate-status-box').innerHTML = `<div class="c-yellow">[WARN] CrateDrop unreachable (${esc(cd.error || 'offline')}).</div>`;
    }

    const recentNav = (nav.recent_albums || []).slice(0, 3)
      .map((a) => `<div class="check-row"><span>${esc(a.artist)} — ${esc(a.name)}</span><span class="c-muted">${esc(a.year || '')}</span></div>`)
      .join('');

    $('#media-readout').innerHTML = `
      <div class="check-row"><span>Navidrome</span><span class="${nav.available ? 'c-mint' : 'c-red'} bold">${nav.available ? (nav.configured ? 'API CONNECTED' : 'REACHABLE (SET CREDS)') : 'OFFLINE'}</span></div>
      <div class="check-row"><span>Slskd Soulseek</span><span class="${sl.available ? 'c-mint' : 'c-yellow'} bold">${sl.available ? (sl.logged_in ? `ONLINE (${sl.active_downloads} DL)` : 'UP (NOT LOGGED IN)') : 'OFFLINE'}</span></div>
      ${recentNav || '<div class="c-muted" style="padding:4px 0;">Configure NAVIDROME_USER &amp; NAVIDROME_PASSWORD in .env for recent album telemetry.</div>'}
    `;
  }

  function renderVaultTab(containers) {
    const vw = containers.find((c) => c.name === 'vaultwarden');
    const ab = containers.find((c) => c.name === 'actual-server');
    $('#vw-status-txt').textContent = vw ? `${vw.status_text} (${vw.mem_mb} MB)` : 'Container not found';
    $('#vw-status-txt').className = vw && vw.magi_state === 'healthy' ? 'c-mint' : 'c-yellow';
    $('#ab-status-txt').textContent = ab ? `${ab.status_text} (${ab.mem_mb} MB)` : 'Container not found';
    $('#ab-status-txt').className = ab && ab.magi_state === 'healthy' ? 'c-mint' : 'c-yellow';
  }

  function renderMatrix(containers) {
    if (!containers.length) {
      $('#matrix-rows').innerHTML = '<tr><td colspan="6" class="c-muted">No homelab.stack containers visible via Docker socket.</td></tr>';
      return;
    }
    $('#matrix-rows').innerHTML = containers.map((c) => {
      const stChip = c.magi_state === 'crashed'
        ? '<span class="chip chip-red">CRASHED</span>'
        : c.magi_state === 'disabled'
          ? '<span class="chip chip-amber">DISABLED</span>'
          : c.magi_state === 'degraded'
            ? '<span class="chip chip-amber">STARTING</span>'
            : '<span class="chip chip-mint">NOMINAL</span>';

      const wdLbl = c.disabled
        ? '<span class="c-yellow">PAUSED (.disabled)</span>'
        : c.critical
          ? '<span class="c-cyan">CRITICAL</span>'
          : '<span class="c-muted">ACTIVE</span>';

      const isSelf = c.name === 'magi-ui';
      const toggleBtn = isSelf
        ? '<span class="chip">SELF</span>'
        : `<button data-act="${c.disabled ? 'enable' : 'disable'}" data-name="${esc(c.name)}" class="ctl-btn btn btn-sm ${c.disabled ? 'btn-mint' : ''}">${c.disabled ? 'ENABLE' : 'DISABLE'}</button>`;

      return `
        <tr>
          <td class="c-white bold">${esc(c.name)}</td>
          <td class="c-amber">${esc(c.triad_core)}</td>
          <td>${stChip}</td>
          <td class="c-muted tabular">${c.state === 'running' ? `${c.cpu_pct}% • ${c.mem_mb} MB` : '0% • 0 MB'}</td>
          <td>${wdLbl}</td>
          <td style="text-align:right; white-space:nowrap;">
            ${toggleBtn}
            <button data-act="restart" data-name="${esc(c.name)}" class="ctl-btn btn btn-sm">RESTART</button>
            <button data-logs="${esc(c.name)}" class="logs-btn btn btn-sm">LOGS</button>
            ${c.native_url ? `<a href="${esc(c.native_url)}" target="_blank" rel="noopener" class="btn btn-sm">↗</a>` : ''}
          </td>
        </tr>
      `;
    }).join('');

    $$('.ctl-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const name = btn.dataset.name;
        const action = btn.dataset.act;
        btn.disabled = true;
        try {
          const resp = await fetch(`/api/containers/${encodeURIComponent(name)}/${action}`, { method: 'POST' });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.detail || 'Action failed');
          showToast('CONTAINER CONTROL', `${action.toUpperCase()} executed for '${name}'.`);
          await fetchSnapshot();
        } catch (err) {
          showToast('ERROR', err.message);
        } finally {
          btn.disabled = false;
        }
      });
    });

    $$('.logs-btn').forEach((btn) => {
      btn.addEventListener('click', () => openContainerLogs(btn.dataset.logs));
    });
  }

  // --- Interactive Actions ---------------------------------------------------
  $('#dns-pause-btn').addEventListener('click', async () => {
    const btn = $('#dns-pause-btn');
    const enable = btn.dataset.nextEnabled === 'true';
    btn.disabled = true;
    try {
      const resp = await fetch('/api/pihole/blocking', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: enable, timer_sec: enable ? null : 300 }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || 'Pi-hole error');
      showToast('PI-HOLE V6', enable ? 'DNS ad-blocking resumed.' : 'DNS ad-blocking paused for 5 minutes.');
      await fetchSnapshot();
    } catch (err) {
      showToast('PI-HOLE ERROR', err.message);
    } finally {
      btn.disabled = false;
    }
  });

  $('#crate-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = $('#crate-url');
    const url = input.value.trim();
    if (!url) return;
    try {
      const resp = await fetch('/api/cratedrop/dispatch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || 'CrateDrop dispatch failed');
      input.value = '';
      showToast('CRATEDROP DISPATCHED', `Queued job #${data.id}. Open CrateDrop UI to review.`);
      await fetchSnapshot();
    } catch (err) {
      showToast('CRATEDROP ERROR', err.message);
    }
  });

  $('#refresh-btn').addEventListener('click', fetchSnapshot);

  // --- Live Snapshot + SSE Stream --------------------------------------------
  async function fetchSnapshot() {
    try {
      const resp = await fetch('/api/snapshot');
      if (!resp.ok) return;
      renderSnapshot(await resp.json());
    } catch {
      $('#sse-badge').textContent = 'STREAM: RETRYING';
      $('#sse-badge').className = 'chip chip-amber';
    }
  }

  function startStream() {
    const es = new EventSource('/api/stream');
    es.addEventListener('telemetry', (ev) => {
      $('#sse-badge').textContent = 'STREAM: LIVE';
      $('#sse-badge').className = 'chip chip-mint';
      renderSnapshot(JSON.parse(ev.data));
    });
    es.onerror = () => {
      $('#sse-badge').textContent = 'STREAM: RECONNECT';
      $('#sse-badge').className = 'chip chip-amber';
    };
  }

  // --- Multi-Ribbon Phase Harmonics Canvas (Driven by Real Triad Health!) ----
  const canvas = $('#harmonics-canvas');
  const ctx = canvas.getContext('2d');
  let t = 0;
  let desyncMix = 0;
  const ribbonCount = 14;
  const ribbonProfiles = Array.from({ length: ribbonCount }, (_, r) => {
    const rogue = (r % 3 === 1) || r === 11 || r === 13;
    return {
      rogue,
      freqSkew: rogue ? (r % 2 === 0 ? 1.48 : 0.62) : (1.0 + (r - 6) * 0.025),
      phaseDrift: rogue ? ((r % 2 === 0 ? 1 : -1) * (1.35 + (r * 0.27))) : ((r - 6) * 0.14),
      ampScale: rogue ? (0.72 + (r % 3) * 0.18) : 1.0,
      harmonic2: rogue ? (0.24 * (r % 2 === 0 ? 1 : -1)) : 0.0,
      vertOffset: rogue ? ((r % 2 === 0 ? 1 : -1) * 14) : 0,
    };
  });

  function drawHarmonics() {
    const w = canvas.width;
    const h = canvas.height;
    const overall = latestSnap?.triad?.overall || 'nominal';
    const isAlert = overall === 'alert';
    const isStandby = overall === 'standby';

    const targetDesync = isAlert ? 1.0 : (isStandby ? 0.22 : 0.0);
    desyncMix += (targetDesync - desyncMix) * 0.045;

    const badge = $('#phase-status');
    if (isAlert) {
      const deg = (42.5 + Math.sin(t * 1.4) * 7.8).toFixed(1);
      badge.textContent = `OUT OF PHASE +${deg}° // 位相逸脱`;
      badge.className = 'chip chip-red tabular';
    } else if (isStandby) {
      const deg = (12.4 + Math.sin(t * 0.9) * 2.1).toFixed(1);
      badge.textContent = `DRIFT ±${deg}° // 偏差`;
      badge.className = 'chip chip-amber tabular';
    } else {
      const deg = (1.4 + Math.abs(Math.sin(t * 0.7)) * 0.8).toFixed(1);
      badge.textContent = `LOCK ±${deg}° // 同期`;
      badge.className = 'chip chip-mint tabular';
    }

    ctx.fillStyle = '#000000';
    ctx.fillRect(0, 0, w, h);

    ctx.strokeStyle = isAlert ? 'rgba(232, 38, 38, 0.3)' : 'rgba(255, 255, 255, 0.24)';
    ctx.lineWidth = 1;
    for (let gx = 1; gx <= 4; gx++) {
      for (let gy = 1; gy <= 3; gy++) {
        const cx = (w / 5) * gx;
        const cy = (h / 4) * gy;
        ctx.beginPath();
        ctx.moveTo(cx - 4, cy); ctx.lineTo(cx + 4, cy);
        ctx.moveTo(cx, cy - 4); ctx.lineTo(cx, cy + 4);
        ctx.stroke();
      }
    }

    if (desyncMix > 0.1) {
      ctx.strokeStyle = `rgba(255, 149, 0, ${0.18 * desyncMix})`;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(0, h / 2);
      ctx.lineTo(w, h / 2);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    for (let r = 0; r < ribbonCount; r++) {
      const frac = r / (ribbonCount - 1);
      const prof = ribbonProfiles[r];
      const basePhase = r * 0.21;
      const freq = 1.0 + (prof.freqSkew - 1.0) * desyncMix;
      const drift = prof.phaseDrift * desyncMix * (1.0 + 0.25 * Math.sin(t * 0.8 + r));
      const amp = (h * 0.34) * (1.0 + (prof.ampScale - 1.0) * desyncMix);
      const vShift = prof.vertOffset * desyncMix * Math.sin(t * 0.6 + r);

      let stroke;
      if (isAlert && prof.rogue) {
        stroke = `rgba(255, 42, 42, ${0.65 + frac * 0.3})`;
      } else if (isAlert) {
        stroke = `rgba(255, 149, 0, ${0.22 + frac * 0.28})`;
      } else if (isStandby && prof.rogue) {
        stroke = `rgba(255, 179, 26, ${0.48 + frac * 0.35})`;
      } else {
        const red = Math.round(55 + frac * 200);
        const grn = Math.round(95 + Math.sin(frac * Math.PI) * 55 + frac * 45);
        const blu = Math.round(255 - frac * 220);
        stroke = `rgba(${red}, ${grn}, ${blu}, ${0.32 + frac * 0.45})`;
      }

      ctx.strokeStyle = stroke;
      ctx.lineWidth = (isAlert && prof.rogue) ? 1.8 : 1.25;
      ctx.beginPath();
      for (let x = 0; x <= w; x += 4) {
        const norm = (x / w) * Math.PI * 2.2;
        const primary = Math.sin(norm * freq + t + basePhase + drift);
        const distortion = prof.harmonic2 * desyncMix * Math.sin(norm * 2.9 - t * 1.3 + r);
        const y = h / 2 + vShift - (primary + distortion) * amp;
        if (x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    t += 0.018;
    requestAnimationFrame(drawHarmonics);
  }

  // Smooth 1s local uptime clock tick between SSE snapshots
  setInterval(() => {
    if (hostUptimeSec > 0) {
      hostUptimeSec += 1;
      $('#uptime-readout').textContent = fmtUptime(hostUptimeSec);
    }
  }, 1000);

  fetchSnapshot();
  startStream();
  requestAnimationFrame(drawHarmonics);
})();
