// Shared helpers for the exemption pages (index.html, manage.html), the SLA results pages
// (sla-globalcache.html, sla-globalbroker.html) and the outage pages (outage.html, outages.html).
window.SLA = (() => {
  const DATA_DIR = 'data';
  const fileForYear = (year) => `${DATA_DIR}/${year}-sla-exemptions.jsonl`;

  async function loadConfig() {
    const r = await fetch('config/global-services.json', { cache: 'no-cache' });
    if (!r.ok) throw new Error('config/global-services.json: HTTP ' + r.status);
    return r.json();
  }

  // owner/repo: config value wins, else derive from <owner>.github.io/<repo>/
  function detectRepo(cfg) {
    if (cfg.repository) return cfg.repository;
    const m = location.hostname.match(/^([^.]+)\.github\.io$/i);
    if (m) {
      const first = location.pathname.split('/').filter(Boolean)[0];
      return m[1] + '/' + (first || (m[1] + '.github.io'));
    }
    return '';
  }

  // Read a repository file. The GitHub API gives the latest commit straight away;
  // the Pages copy can lag a minute behind, so it is only the fallback.
  async function readRepoFile(repo, path) {
    if (repo) {
      try {
        const r = await fetch(`https://api.github.com/repos/${repo}/contents/${path}`,
          { headers: { Accept: 'application/vnd.github.raw' }, cache: 'no-store' });
        if (r.ok) return await r.text();
        if (r.status === 404) return null;
      } catch (e) { /* fall through to the Pages copy */ }
    }
    const r = await fetch(path + '?t=' + Date.now(), { cache: 'no-store' });
    if (r.status === 404) return null;
    if (!r.ok) throw new Error(path + ': HTTP ' + r.status);
    return r.text();
  }

  function parseJsonl(text) {
    return (text || '').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => JSON.parse(l));
  }

  async function listYears(repo) {
    const text = await readRepoFile(repo, `${DATA_DIR}/index.json`);
    if (!text) return [];
    return JSON.parse(text).files.map((f) => f.year).sort((a, b) => b - a);
  }

  async function loadYear(repo, year) {
    return parseJsonl(await readRepoFile(repo, fileForYear(year)));
  }

  function issueUrl(repo, title, payload, intro, marker = 'wis2-sla-exemption') {
    const body = [
      intro,
      'Do not edit the JSON block below; an automated check will validate it and update the data file.',
      '',
      `<!-- ${marker} -->`,
      '```json',
      JSON.stringify(payload, null, 2),
      '```'
    ].join('\n');
    return `https://github.com/${repo}/issues/new?title=${encodeURIComponent(title)}&body=${encodeURIComponent(body)}`;
  }

  const fmt = (iso) => iso ? iso.slice(0, 16).replace('T', ' ') + 'Z' : '';

  async function readJson(repo, path) {
    const text = await readRepoFile(repo, path);
    return text ? JSON.parse(text) : null;
  }

  // An exemption for every service of a type is stored as global_service "all".
  const ALL = 'all';
  const plural = (type) => type + (type.endsWith('s') ? '' : 's');
  const serviceLabel = (rec) => rec.global_service === ALL ? `All ${plural(rec.service_type)}` : rec.global_service;

  // Planned outages: outages/<year>-outages.jsonl, listed in outages/index.json.
  const OUTAGES_DIR = 'outages';
  const OUTAGE_MARKER = 'wis2-outage';
  const outageFileForYear = (year) => `${OUTAGES_DIR}/${year}-outages.jsonl`;

  async function loadOutageSubmitters() {
    const r = await fetch('config/outage-submitters.json', { cache: 'no-cache' });
    if (!r.ok) throw new Error('config/outage-submitters.json: HTTP ' + r.status);
    return r.json();
  }

  async function listOutageYears(repo) {
    const text = await readRepoFile(repo, `${OUTAGES_DIR}/index.json`);
    if (!text) return [];
    return JSON.parse(text).files.map((f) => f.year).sort((a, b) => b - a);
  }

  async function loadOutageYear(repo, year) {
    return parseJsonl(await readRepoFile(repo, outageFileForYear(year)));
  }

  return { ALL, plural, serviceLabel, fileForYear, loadConfig, detectRepo, listYears, loadYear, issueUrl, fmt, readJson,
           OUTAGE_MARKER, outageFileForYear, loadOutageSubmitters, listOutageYears, loadOutageYear };
})();
