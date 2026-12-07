(() => {
  const panel = document.getElementById('financePanel');
  const get = id => document.getElementById('finance' + id);
  const local = get('Local');
  const cloud = get('Cloud');
  const range = get('Range');
  const details = get('Details');
  const chart = get('Chart');
  const status = get('Status');
  const keyName = 'neo-finance-token';
  const ranges = ['1d', '5d', '1m', '1y', 'max'];
  const states = {
    connected: 'Trade Republic session detected', disconnected: 'Local access paused',
    expired: 'Session expired. Run the sidecar login command again.',
    offline: 'Local sidecar offline', timeout: 'Trade Republic timed out',
    unauthorized: 'Local API key rejected', key_missing: 'Private API key unavailable. Complete sidecar login.',
    incompatible: 'NEO read-only sidecar required', invalid: 'Data unavailable or format unsupported',
    rate_limited: 'Trade Republic rate limit reached', 'Finance access denied': 'Open Finance from NEO with /finance.',
  };
  let key = '';
  let options = {};
  let sequence = 0;
  let controller;
  const privacyChannel = typeof BroadcastChannel === 'function'
    ? new BroadcastChannel('neo-finance-privacy') : null;

  function retainLink() {
    const link = /^#finance\/([A-Za-z0-9_-]{43})(?:\?(.*))?$/.exec(location.hash);
    if (!link) return;
    key = link[1];
    sessionStorage.setItem(keyName, key);
    const query = new URLSearchParams(link[2]);
    options = {chart: query.get('chart'), isin: query.get('isin')};
    if (ranges.includes(query.get('range'))) range.value = query.get('range');
    history.replaceState(null, '', '#finance');
  }

  async function request(path, signal, data) {
    const response = await fetch('/api/finance/' + path, {
      method: data ? 'POST' : 'GET', cache: 'no-store', signal,
      headers: {'X-NEO-Finance-Token': key, ...(data ? {'Content-Type': 'application/json'} : {})},
      body: data ? JSON.stringify(data) : undefined,
    });
    const body = await response.json();
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'invalid');
    return body;
  }

  function node(tag, value) {
    const element = document.createElement(tag);
    if (value !== undefined) element.textContent = value;
    return element;
  }

  function money(value, currency) {
    if (value === undefined || value === null || !currency) return 'Unavailable';
    return new Intl.NumberFormat('en-GB', {style: 'currency', currency, currencyDisplay: 'code'}).format(value);
  }

  function pct(value) {
    return value == null ? 'Unavailable' : Number(value).toFixed(2) + '%';
  }

  function table(title, cols, rows, message = '') {
    const section = node('section');
    section.append(node('h3', title));
    if (message) section.append(node('p', message));
    if (!rows.length) {
      section.append(node('p', 'No records available.'));
      return section;
    }
    const wrapper = node('div');
    wrapper.className = 'finance-table';
    const element = node('table');
    const head = node('tr');
    for (const column of cols) head.append(node('th', column));
    const thead = node('thead');
    thead.append(head);
    const tbody = node('tbody');
    for (const row of rows) {
      const tr = node('tr');
      for (const cell of row) tr.append(node('td', cell ?? 'Unavailable'));
      tbody.append(tr);
    }
    element.append(thead, tbody);
    wrapper.append(element);
    section.append(wrapper);
    return section;
  }

  function seriesGraph(title, lines) {
    const block = node('section');
    block.append(node('h3', title));
    if (!lines?.some(line => line.points.length)) {
      block.append(node('p', 'No historical values available.'));
      return block;
    }
    // Draw independently to avoid cross-currency or shared-scale comparisons.
    for (const line of lines) {
      if (!line.points.length) continue;
      const values = line.points.map(p => Number(p[1]));
      const moments = line.points.map(p => Date.parse(p[0]));
      const start = moments[0], duration = Math.max(1, moments.at(-1) - start);
      const min = Math.min(...values), max = Math.max(...values);
      const canvas = node('canvas');
      canvas.width = 800;
      canvas.height = 144;
      const last = line.points.at(-1);
      const change = line.value_change == null ? '' : ' · Value change ' + money(line.value_change, line.currency);
      const label = line.label + ' · ' + line.points[0][0].slice(0, 10) + ' — ' + last[0].slice(0, 10) +
        ' · Last: ' + (line.currency ? money(values.at(-1), line.currency) : last[1] + ' (currency unavailable)') + change;
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', label);
      block.append(node('p', label), canvas);
      const ctx = canvas.getContext('2d');
      if (!ctx) continue;
      ctx.strokeStyle = getComputedStyle(panel).getPropertyValue('--finance-green').trim();
      ctx.lineWidth = 2;
      ctx.beginPath();
      values.forEach((value, i) => {
        const x = 10 + (moments[i] - start) / duration * 780;
        const y = max === min ? 72 : 134 - (value - min) / (max - min) * 124;
        if (!i) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        if (values.length === 1) ctx.lineTo(x + 2, y);
      });
      ctx.stroke();
    }
    return block;
  }

  function display(data, extra) {
    const book = data.portfolio?.data;
    const tx = data.transactions?.data;
    const issues = Object.entries(data).filter(([, value]) => value.error);
    const times = Object.values(data).map(value => value.as_of).filter(Boolean).sort();
    const update = times.length ? new Date(times.at(-1)).toLocaleString('en-GB') : 'Unavailable';
    get('Updated').textContent = 'Latest data: ' + update +
      (issues.length ? ' · ' + issues.map(([label, value]) => label + ': ' + (states[value.error] || 'Unavailable')).join(' · ') : '');

    const balances = Object.entries(book?.totals || {}).map(([currency, x]) => [
      currency, money(x.total_assets, currency), money(x.cash, currency), money(x.available, currency),
      money(x.market_value, currency), money(x.invested_cost, currency), money(x.unrealized, currency), pct(x.unrealized_pct),
    ]);
    const allocation = node('section');
    allocation.id = 'financeAllocation';
    allocation.append(node('h3', 'Allocation by currency'));
    for (const item of book?.allocation || []) {
      const progress = node('progress');
      progress.max = 100;
      progress.value = item.percentage;
      const label = node('label', item.name + ' · ' + item.currency + ' · ' + pct(item.percentage));
      label.append(progress);
      allocation.append(label);
    }
    if (!book?.allocation?.length) allocation.append(node('p', 'Allocation unavailable.'));
    chart.replaceChildren(
      seriesGraph(extra ? 'Instrument prices' : 'Portfolio value history', extra?.data || data.history?.data),
      allocation,
    );
    const txRows = tx?.rows || [];
    const movementNames = {
      unknown: 'Unclassified', buy: 'Buy', sell: 'Sell', trade: 'Trade execution',
      trade_invoice: 'Trade invoice', bank_transfer_in: 'Incoming bank transfer',
      bank_transfer_out: 'Outgoing bank transfer', payment_in: 'Incoming payment',
      payment_out: 'Outgoing payment', corporate_action: 'Corporate action',
      dividend: 'Dividend', interest: 'Interest', deposit: 'Deposit', withdrawal: 'Withdrawal',
      card_payment: 'Card payment', card_refund: 'Card refund', fee: 'Fee', tax: 'Tax',
      inflows: 'Inflows', outflows: 'Outflows',
    };
    const amountRows = kind => Object.entries(tx?.observed?.[kind] || {}).map(([unit, value]) => [unit, money(value, unit)]);
    const watch = kind => (data[kind]?.data || []).map(x => [x.isin, x.side, x.quantity, money(x.price, x.currency), x.state]);
    details.replaceChildren(
      table('Portfolio', ['Currency', 'Assets', 'Cash', 'Available', 'Market value', 'Cost basis', 'Unrealized P/L', 'Unrealized %'], balances,
        (book?.last_quote_count ? 'Market value includes estimates based on the last available TIB prices. ' : '') +
        'Cost basis refers to current positions. Effective return and realized profit are unavailable.'),
      table('Positions', ['Instrument', 'ISIN', 'Quantity', 'Price', 'Quote time', 'Market value', 'Unrealized P/L'], (book?.positions || []).map(x => [
        x.name, x.isin, x.quantity, money(x.price, x.currency),
        x.price_as_of ? x.price_source + ' · ' + new Date(x.price_as_of).toLocaleString('en-GB') : 'Unavailable',
        money(x.value, x.currency), money(x.unrealized, x.currency),
      ]), book?.position_count > 100 ? 'First 100 positions.' : ''),
      table('Latest transactions', ['Date', 'Type', 'Amount', 'Status'], txRows.map(x => [
        x.date.slice(0, 10), movementNames[x.category] || 'Unclassified', money(x.amount, x.currency), x.settled ? 'Settled' : 'Unconfirmed',
      ]), tx ? 'Partial history · ' + tx.coverage.received + ' items received (maximum 500) · ' +
        tx.coverage.discarded + ' unreadable · ' + tx.coverage.unclassified_or_unsettled + ' unclassified or unconfirmed.' : ''),
      table('Observed cash flows', ['Direction', 'Currency', 'Amount'],
        ['inflows', 'outflows', 'deposit', 'withdrawal', 'bank_transfer_in', 'bank_transfer_out',
          'card_payment', 'card_refund', 'fee', 'tax'].flatMap(kind => amountRows(kind).map(row => [movementNames[kind], ...row])), 'Settled, classified flows in the available history.'),
      table('Dividends credited', ['Currency', 'Observed amount'], amountRows('dividend')),
      table('Interest credited', ['Currency', 'Observed amount'], amountRows('interest'),
        'Annual rate on cash: ' + pct(data.rate?.data)),
      table('Open orders', ['ISIN', 'Side', 'Quantity', 'Price', 'Status'], watch('orders')),
      table('Price alerts', ['ISIN', 'Side', 'Quantity', 'Target', 'Status'], watch('alerts')),
    );
    if (options.chart === 'history' || options.chart === 'instrument') chart.scrollIntoView({block: 'nearest'});
    if (options.chart === 'allocation') allocation.scrollIntoView({block: 'nearest'});
    details.hidden = chart.hidden = false;
  }

  function reset() {
    controller?.abort();
    get('Refresh').disabled = true;
    range.disabled = true;
    details.replaceChildren();
    chart.replaceChildren();
    details.hidden = chart.hidden = true;
    get('Updated').textContent = '';
    return ++sequence;
  }

  async function refresh(force = false, change) {
    const current = reset();
    controller = new AbortController();
    const signal = controller.signal;
    if (!key) {
      status.textContent = states['Finance access denied'];
      return;
    }
    status.textContent = 'Loading…';
    try {
      if (change) {
        await request('privacy', signal, change);
        privacyChannel?.postMessage({local: change.local, cloud: change.cloud});
      }
      const config = await request('status', signal);
      if (current !== sequence) return;
      local.checked = config.local;
      local.disabled = false;
      cloud.checked = config.cloud;
      cloud.disabled = !config.local || !config.cloud_available;
      status.textContent = states[config.state] || 'Connection state unavailable';
      if (config.state !== 'connected') return;
      const query = new URLSearchParams({range: range.value, refresh: String(force)});
      const data = await request('snapshot?' + query, signal);
      const extra = options.chart === 'instrument' && /^[A-Z0-9]{12}$/.test(options.isin)
        ? await request('instrument-history?' + new URLSearchParams({range: range.value, isin: options.isin}), signal) : null;
      if (current === sequence) display(data, extra);
    } catch (error) {
      if (current === sequence && error.name !== 'AbortError') status.textContent = states[error.message] || 'Finance data unavailable';
    } finally {
      if (current === sequence) {
        get('Refresh').disabled = !local.checked;
        range.disabled = !local.checked;
      }
    }
  }

  window.refreshFinance = () => {
    retainLink();
    key ||= sessionStorage.getItem(keyName) || '';
    void refresh();
  };
  privacyChannel?.addEventListener('message', ({data}) => {
    if (!data || typeof data.local !== 'boolean') return;
    if (!data.local) {
      reset();
      local.checked = false;
      cloud.checked = false;
      cloud.disabled = true;
      status.textContent = states.disconnected;
    } else if (!panel.hidden && key) {
      void refresh();
    }
  });
  window.hideFinance = () => { if (!panel.hidden || !details.hidden || !chart.hidden) reset(); else controller?.abort(); };
  local.addEventListener('change', () => refresh(false, {local: local.checked, cloud: local.checked && cloud.checked}));
  cloud.addEventListener('change', () => refresh(false, {local: local.checked, cloud: cloud.checked}));
  range.addEventListener('change', () => refresh());
  get('Refresh').addEventListener('click', () => refresh(true));
})();
