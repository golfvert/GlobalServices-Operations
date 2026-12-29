// SLA results pages (sla-globalcache.html, sla-globalbroker.html). The page gives, on the <script> tag:
//   data-type  service type, as in config/global-services.json
//   data-key   name of the services object in the results files
//   data-dir   folder under results/, also the ending of the service ids
(async () => {
  const { type: TYPE, key: KEY, dir: DIR } = document.currentScript.dataset;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const monthName = (m) => `${MONTHS[Number(m.slice(5, 7)) - 1]} ${m.slice(0, 4)}`;
  const shortMonth = (m) => `${MONTHS[Number(m.slice(5, 7)) - 1].slice(0, 3)} ${m.slice(2, 4)}`;
  const fmtTime = (iso) => iso ? iso.slice(0, 16).replace('T', ' ') + ' UTC' : '';
  const label = (c) => `<span class="long">${esc(c)}</span><span class="short" title="${esc(c)}">${esc(c.endsWith('-' + DIR) ? c.slice(0, -DIR.length - 1) : c)}</span>`;
  const n = (v) => (v === null || v === undefined) ? '–' : v;
  // Thresholds
  const RED_ABOVE = 14;        // a month is faulty (red) when SLA breaches > 14
  const TERMINATE_ABOVE = 6;   // more than 6 faulty months in the last 12 -> To be terminated
  const SUSPEND_ABOVE = 3;     // more than 3 faulty months in the last 12 -> To be suspended
  const stepClass = (v) => v === null || v === undefined ? 'na' : v <= 0 ? 'z' : v > RED_ABOVE ? 'hi' : 'lo';
  const addMonth = (m, k) => { const i = Number(m.slice(0, 4)) * 12 + Number(m.slice(5, 7)) - 1 + k; return `${Math.floor(i / 12)}-${String(i % 12 + 1).padStart(2, '0')}`; };
  let window12 = [];

  let months = [], selected = null;

  function notice(msg) { $('notice').hidden = !msg; $('notice').className = 'notice err'; $('notice').textContent = msg || ''; }

  function select(m) {
    selected = m;
    try { history.replaceState(null, '', '#' + m); } catch (e) {}
    renderChips(); renderDetail(); renderHeat(); renderRolling();
  }

  function renderChips() {
    $('months').innerHTML = months.map((m) =>
      `<button type="button" data-m="${m.month}" aria-pressed="${m.month === selected}" title="${m.complete ? 'Complete month' : 'Month in progress'}">${shortMonth(m.month)}${m.complete ? '' : '<span class="dot" aria-hidden="true"></span>'}</button>`
    ).join('');
  }
  $('months').addEventListener('click', (e) => { const b = e.target.closest('button[data-m]'); if (b) select(b.dataset.m); });

  function renderDetail() {
    const m = months.find((x) => x.month === selected);
    if (!m) { $('detail').innerHTML = '<div class="empty">No results yet.</div>'; return; }
    const rows = Object.entries(m[KEY]).map(([service, v]) => ({ service, ...v }))
      .sort((a, b) => (b.sla_breaches ?? -1) - (a.sla_breaches ?? -1) || a.service.localeCompare(b.service));
    const disputed = rows.some((r) => 'disputed_hours' in r);  // only some service types have it
    const max = Math.max(1, ...rows.map((r) => r.sla_breaches || 0));
    const head = `
      <div class="month-head">
        <h2>${monthName(m.month)}</h2>
        <span class="badge ${m.complete ? '' : 'live'}">${m.complete ? 'Complete' : 'In progress'}</span>
      </div>
      <div class="meta">Prometheus queried at <strong>${esc(fmtTime(m.query_time))}</strong>
        · period ${esc(fmtTime(m.period_start))} to ${esc(fmtTime(m.period_end))}</div>`;
    if (!rows.length) {
      $('detail').innerHTML = head + '<div class="empty">Prometheus returned no data for this month.</div>';
      return;
    }
    $('detail').innerHTML = head + `
      <div class="table-wrap"><table>
        <thead><tr><th>${TYPE}</th><th class="num"><span class="long">Breached hours</span><span class="short">Breached h</span></th>${disputed ? '<th class="num"><span class="long">of which disputed</span><span class="short">Disputed h</span></th>' : ''}<th class="num"><span class="long">Exempted hours</span><span class="short">Exempt h</span></th><th><span class="long">SLA breaches</span><span class="short">Breaches</span></th></tr></thead>
        <tbody>${rows.map((r) => `
          <tr>
            <td class="cache">${label(r.service)}</td>
            <td class="num ${r.prometheus_breach_hours ? '' : 'muted'}">${n(r.prometheus_breach_hours)}</td>${disputed ? `
            <td class="num ${r.disputed_hours ? '' : 'muted'}">${n(r.disputed_hours)}</td>` : ''}
            <td class="num ${r.exempted_hours ? '' : 'muted'}">${n(r.exempted_hours)}</td>
            <td class="bar-cell"><div class="bar">
              <b class="${r.sla_breaches ? '' : 'muted'}">${n(r.sla_breaches)}</b>
              <span class="track"><span class="fill ${r.sla_breaches > RED_ABOVE ? 'hi' : ''}" style="width:${Math.round(100 * (r.sla_breaches || 0) / max)}%"></span></span>
            </div></td>
          </tr>`).join('')}
        </tbody>
      </table></div>${disputed ? '<div class="sub note">Disputed: no majority of the connected services agrees with the highest message count, so the counts alone cannot show which one is right. These hours count as breaches unless an exemption is recorded.</div>' : ''}`;
  }

  function renderHeat() {
    const services = [...new Set(months.flatMap((m) => Object.keys(m[KEY])))].sort();
    if (!services.length) { $('heat').innerHTML = '<div class="empty">No data yet.</div>'; $('legend').innerHTML = ''; return; }
    const byMonth = Object.fromEntries(months.map((m) => [m.month, m]));
    const cols = window12.map((k) => {
      const m = byMonth[k];
      return m ? `<th class="col ${k === selected ? 'sel' : ''}" data-m="${k}" scope="col">${shortMonth(k)}${m.complete ? '' : '*'}</th>`
               : `<th class="col nodata" scope="col">${shortMonth(k)}</th>`;
    }).join('');
    const body = services.map((c) => `<tr><th class="row" scope="row">${label(c)}</th>${window12.map((k) => {
      const m = byMonth[k];
      const v = m && m[KEY][c];
      const val = v ? v.sla_breaches : null;
      return `<td class="${stepClass(val)} ${k === selected ? 'selcol' : ''}" ${m ? `data-m="${k}"` : ''} data-k="${k}" data-c="${esc(c)}">${val === null ? '·' : val}</td>`;
    }).join('')}</tr>`).join('');
    $('heat').innerHTML = `<table class="heat"><thead><tr><th></th>${cols}</tr></thead><tbody>${body}</tbody></table>`;
    $('legend').innerHTML = '<span>SLA breaches:</span>' +
      '<span><i style="background:var(--zero)"></i>0</span>' +
      `<span><i style="background:var(--blue-light)"></i>1–${RED_ABOVE}</span>` +
      `<span><i style="background:var(--red)"></i>above ${RED_ABOVE}</span>` +
      '<span>· no data</span><span>* month in progress</span>';
  }

  function renderRolling() {
    const services = [...new Set(months.flatMap((m) => Object.keys(m[KEY])))].sort();
    $('rolling-sub').textContent = window12.length
      ? `Rolling 12 months, ${monthName(window12[0])} to ${monthName(window12[window12.length - 1])}, including the current month. Faulty month: more than ${RED_ABOVE} SLA breaches. ` +
        `To be terminated: more than ${TERMINATE_ABOVE} faulty months. To be suspended: more than ${SUSPEND_ABOVE}. Otherwise satisfactory.`
      : '';
    if (!services.length) { $('rolling').innerHTML = '<div class="empty">No data yet.</div>'; return; }
    const byMonth = Object.fromEntries(months.map((m) => [m.month, m]));
    const rows = services.map((c) => {
      const flags = window12.map((k) => { const v = byMonth[k] && byMonth[k][KEY][c]; return !!(v && v.sla_breaches > RED_ABOVE); });
      const reds = flags.filter(Boolean).length;
      const st = reds > TERMINATE_ABOVE ? ['bad', 'To be terminated'] : reds > SUSPEND_ABOVE ? ['warn', 'To be suspended'] : ['ok', 'Satisfactory'];
      return { c, reds, flags, st };
    }).sort((a, b) => b.reds - a.reds || a.c.localeCompare(b.c));
    $('rolling').innerHTML = `<table><thead><tr><th>${TYPE}</th><th>Faulty months</th><th>Status</th></tr></thead><tbody>${rows.map((r) => `
      <tr><td class="cache">${label(r.c)}</td>
        <td class="when"><b>${r.reds}</b> / 12<span class="redcount" aria-hidden="true">${r.flags.map((f) => `<i class="${f ? 'on' : ''}"></i>`).join('')}</span></td>
        <td><span class="status ${r.st[0]}">${r.st[1]}</span></td></tr>`).join('')}</tbody></table>`;
  }

  $('heat').addEventListener('click', (e) => { const t = e.target.closest('[data-m]'); if (t) select(t.dataset.m); });
  $('heat').addEventListener('mousemove', (e) => {
    const td = e.target.closest('td[data-c]');
    const tip = $('tip');
    if (!td) { tip.style.display = 'none'; return; }
    const m = months.find((x) => x.month === td.dataset.k);
    const v = m && m[KEY][td.dataset.c];
    tip.innerHTML = `<strong>${esc(td.dataset.c)}</strong><br>${monthName(td.dataset.k)}${!m || m.complete ? '' : ' (in progress)'}<br>` +
      (v ? `SLA breaches: <strong>${n(v.sla_breaches)}</strong><br>Breached: ${n(v.prometheus_breach_hours)} h${v.disputed_hours ? ` (${v.disputed_hours} disputed)` : ''} · exempted: ${n(v.exempted_hours)} h` : 'No data');
    tip.style.display = 'block';
    const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    tip.style.left = x + 'px'; tip.style.top = (e.clientY + 14) + 'px';
  });
  $('heat').addEventListener('mouseleave', () => { $('tip').style.display = 'none'; });

  let repo = '';
  const latestQuery = () => months.reduce((a, m) => (m.query_time && m.query_time > a ? m.query_time : a), '');

  async function loadMonths() {
    const idx = await SLA.readJson(repo, `results/${DIR}/index.json`);
    months = ((idx && idx.months) || []).sort((a, b) => a.month.localeCompare(b.month));
    const now = new Date();
    const thisMonth = `${now.getUTCFullYear()}-${String(now.getUTCMonth() + 1).padStart(2, '0')}`;
    const last = months.length && months[months.length - 1].month > thisMonth ? months[months.length - 1].month : thisMonth;
    window12 = Array.from({ length: 12 }, (_, i) => addMonth(last, i - 11));
    const lq = latestQuery();
    $('last-refresh').innerHTML = lq ? `Last refresh: <strong>${esc(fmtTime(lq))}</strong>` : 'Last refresh: never';
  }

  // Refresh: the page cannot query Prometheus itself (the password must stay secret), so it opens
  // the workflow on GitHub, where a collaborator presses "Run workflow". The page then watches the
  // results file and redraws as soon as a newer query time appears.
  let polling = null;
  function status(msg, cls) { $('refresh-status').className = cls || ''; $('refresh-status').innerHTML = msg; }
  $('refresh-btn').addEventListener('click', () => {
    if (!repo) return status('Repository unknown: set "repository" in config/global-services.json.', 'err');
    const before = latestQuery();
    const url = `https://github.com/${repo}/actions/workflows/service-sla.yml`;
    window.open(url, '_blank', 'noopener');
    status(`On the GitHub tab, press <strong>Run workflow</strong>, then the green <strong>Run workflow</strong> button. This page updates by itself, usually within a minute. <a href="${url}" target="_blank" rel="noopener">Open GitHub again</a>`);
    $('refresh-btn').disabled = true;
    clearInterval(polling);
    const started = Date.now();
    polling = setInterval(async () => {
      try {
        const keep = selected;
        await loadMonths();
        if (latestQuery() > before) {
          clearInterval(polling); $('refresh-btn').disabled = false;
          select(months.some((m) => m.month === keep) ? keep : months[months.length - 1].month);
          status('Updated.', 'ok');
        } else if (Date.now() - started > 10 * 60 * 1000) {
          clearInterval(polling); $('refresh-btn').disabled = false;
          status(`No new results after 10 minutes. Check the run on <a href="https://github.com/${repo}/actions" target="_blank" rel="noopener">GitHub Actions</a>.`, 'err');
        }
      } catch (e) { /* try again on the next tick */ }
    }, 15000);
  });

  try {
    const cfg = await SLA.loadConfig();
    repo = SLA.detectRepo(cfg);
    await loadMonths();
  } catch (err) {
    notice('Could not load the results (' + err.message + ').');
  }
  const wanted = location.hash.slice(1);
  const fallback = [...months].reverse().find((m) => Object.keys(m[KEY]).length) || months[months.length - 1];
  select(months.some((m) => m.month === wanted) ? wanted : fallback ? fallback.month : null);
})();
