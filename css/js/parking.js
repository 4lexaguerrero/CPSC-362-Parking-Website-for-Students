/* CSUF parking availability integration. No external dependencies. */
(function (root) {
  'use strict';
  const INTERVAL = 60000;
  function count(value) {
    if (typeof value !== 'number' && (typeof value !== 'string' || !/^\d+$/.test(value.trim()))) return null;
    const n = Number(value); return Number.isSafeInteger(n) && n >= 0 ? n : null;
  }
  function normalize(payload) {
    const rows = Array.isArray(payload) ? payload : payload && (payload.data || payload.Data);
    if (!Array.isArray(rows)) throw new Error('Unexpected API response format');
    const lots = new Map();
    for (const row of rows) {
      if (!row || count(row.LevelID) !== 0 || row.LotID == null || !String(row.LotID).trim()) continue;
      const id = String(row.LotID).trim(), available = count(row.Available), total = count(row.TotalSpots);
      const reportedStatus = typeof row.Available === 'string' ? ({open:'Open',closed:'Closed'})[row.Available.trim().toLowerCase()] : null;
      if (total === null || total === 0 || (available === null && !reportedStatus) || available > total) continue;
      if (lots.has(id)) throw new Error('Duplicate structure ID: ' + id);
      lots.set(id, { id, name: String(row.Name || id), available, total, reportedStatus, updated: row.Last_Updated || null });
    }
    if (!lots.size) throw new Error('No valid structure totals in response');
    return lots;
  }
  function status(lot) { return lot.reportedStatus || (lot.available === 0 ? 'Full' : lot.available / lot.total <= 0.1 ? 'Almost Full' : 'Available'); }
  function start({ endpoint, container = document, demoData = null, fetcher = root.fetch.bind(root) } = {}) {
    let stopped = false, timer, controller;
    const cards = [...container.querySelectorAll('[data-parking-lot]')];
    const message = container.querySelector('[data-parking-message]');
    const write = (card, field, value) => { const el = card.querySelector('[data-parking-' + field + ']'); if (el) el.textContent = value; };
    const announce = value => { if (message) message.textContent = value; };
    function render(lots) {
      for (const card of cards) {
        const lot = lots && lots.get(card.dataset.parkingLot);
        write(card, 'available', lot && lot.available !== null ? lot.available : '—');
        write(card, 'total', lot ? lot.total : '—');
        write(card, 'updated', lot && lot.updated ? lot.updated : '—');
        write(card, 'status', lot ? status(lot) : 'Data unavailable');
        card.dataset.parkingState = lot ? status(lot).toLowerCase().replace(/ /g, '-') : 'unavailable';
      }
    }
    async function refresh() {
      if (stopped) return;
      const started = Date.now();
      try {
        let payload = demoData;
        if (demoData === null) {
          controller = new AbortController();
          const timeout = setTimeout(() => controller.abort(), 15000);
          try {
            const response = await fetcher(endpoint, { signal: controller.signal, cache: 'no-store', credentials: 'omit' });
            if (!response.ok) throw new Error('HTTP ' + response.status);
            payload = await response.json();
          } finally { clearTimeout(timeout); }
        }
        const lots = normalize(payload);
        if (stopped) return;
        render(lots);
        announce((demoData !== null ? 'DEMO — simulated data. ' : 'Live API response. ') + 'Last checked: ' + new Date().toLocaleTimeString());
      } catch (error) {
        if (!stopped) { render(null); announce('Data unavailable. Retrying automatically.'); console.warn('Parking refresh:', error.message); }
      } finally {
        if (!stopped) timer = setTimeout(refresh, Math.max(0, INTERVAL - (Date.now() - started)));
      }
    }
    render(null);
    if (demoData === null && !endpoint) announce('Live API not configured.');
    else { announce('Loading parking data…'); refresh(); }
    return { stop() { stopped = true; clearTimeout(timer); if (controller) controller.abort(); } };
  }
  const api = { normalize, status, start, INTERVAL };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CampusParking = api;
})(typeof globalThis !== 'undefined' ? globalThis : window);
