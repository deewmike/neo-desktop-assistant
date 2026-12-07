'use strict';

(() => {
  const get = id => document.getElementById(id);
  const home = get('neoHome');
  const status = get('neoCoreState');
  const connection = get('neoHealth');
  const effects = get('neoEffects');
  const rainToggle = get('rainToggle');
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const core = window.NeoCore(get('neoCore'));
  const modes = new Set(['full', 'reduced', 'off']);
  const labels = {
    starting: 'Starting',
    standby: 'Standby',
    listening: 'Listening',
    processing: 'Processing',
    executing: 'Executing a function',
    speaking: 'Speaking',
    error: 'Error',
    offline: 'Offline',
  };
  const timeFormat = new Intl.DateTimeFormat('en-GB', {hour: '2-digit', minute: '2-digit'});
  const dateFormat = new Intl.DateTimeFormat('en-GB', {weekday: 'long', month: 'long', day: 'numeric'});
  const prefix = get('neoWakeText');
  const name = get('neoWakeName');
  const wakeText = prefix.textContent;
  const wakeName = name.textContent;
  const rain = get('matrixRain');
  const ink = rain.getContext('2d');
  const glyphs = Array.from('0123456789ABCDEFアカサタナハマヤラワ');
  const columnWidth = 24;
  const glyphHeight = 17;

  function stored(key) {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function store(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch {
      // The control still works if browser storage is disabled.
    }
  }

  let preferredMode = stored('neo.matrix.effects');
  let rainPreferred = stored('neo.matrix.rain') !== 'off';
  let active = false;
  let generation = 0;
  let stream = null;
  let clockTimer = 0;
  let statsTimer = 0;
  let rainTimer = 0;
  let rainWidth = 0;
  let rainHeight = 0;
  let drops = [];
  let bootTimer = 0;
  let bootPlayed = false;

  function setStatus(state, label = labels[state]) {
    home.dataset.coreState = state;
    if (status.textContent !== label) status.textContent = label;
    core.setState(state);
  }

  function connect() {
    connection.textContent = 'Connecting';
    setStatus('offline', 'Connecting…');
    const source = new EventSource('/api/home/events');
    stream = source;
    source.onopen = () => {
      if (stream === source) connection.textContent = 'Online';
    };
    source.onmessage = event => {
      if (stream !== source) return;
      try {
        const {state} = JSON.parse(event.data);
        if (typeof state === 'string' && Object.hasOwn(labels, state)) setStatus(state);
      } catch {
        // Leave the last valid state visible until the next event.
      }
    };
    source.onerror = () => {
      if (stream !== source) return;
      connection.textContent = 'Offline';
      setStatus('offline');
    };
  }

  async function refreshOverview() {
    const current = generation;
    const [timers, routines] = await Promise.allSettled([api('timers'), api('routines')]);
    if (!active || current !== generation) return;
    get('neoTimers').textContent = timers.status === 'fulfilled' && Array.isArray(timers.value)
      ? timers.value.filter(timer => timer.status === 'running' || timer.status === 'paused').length : '—';
    get('neoRoutines').textContent = routines.status === 'fulfilled' && Array.isArray(routines.value)
      ? routines.value.filter(routine => routine.enabled).length : '—';
  }

  function clock() {
    const now = new Date();
    get('neoClock').textContent = timeFormat.format(now);
    get('neoDate').textContent = dateFormat.format(now);
    clockTimer = setTimeout(clock, 60_000 - (now.getTime() % 60_000));
  }

  function resizeRain() {
    if (!ink || !rainTimer) return;
    const {width, height} = rain.getBoundingClientRect();
    if (!width || !height) return;
    rainWidth = width;
    rainHeight = height;
    const scale = Math.min(devicePixelRatio || 1, 1.25, 1440 / width, 1080 / height);
    rain.width = Math.max(1, Math.round(width * scale));
    rain.height = Math.max(1, Math.round(height * scale));
    ink.setTransform(rain.width / width, 0, 0, rain.height / height, 0, 0);
    ink.font = '13px ui-monospace, monospace';
    drops = Array.from({length: Math.ceil(width / columnWidth)}, () =>
      rainHeight * (Math.random() * 1.75 - .75));
  }

  function drawRain() {
    ink.fillStyle = '#05080532';
    ink.fillRect(0, 0, rainWidth, rainHeight);
    for (let i = 0; i < drops.length; i++) {
      const y = drops[i];
      if (y >= 0 && y <= rainHeight) {
        ink.fillStyle = Math.random() > .92 ? '#a4f5b2' : '#258b40';
        ink.fillText(glyphs[Math.floor(Math.random() * glyphs.length)], i * columnWidth + 4, y);
      }
      drops[i] = y > rainHeight ? -Math.random() * rainHeight * .42 : y + glyphHeight;
    }
  }

  function syncRain() {
    const allowed = effects.value === 'full';
    rainToggle.disabled = !allowed;
    rainToggle.setAttribute('aria-pressed', String(allowed && rainPreferred));
    const shouldRun = active && allowed && rainPreferred && ink;
    if (shouldRun && !rainTimer) {
      rainTimer = setInterval(drawRain, 95);
      resizeRain();
      drawRain();
    } else if (!shouldRun && rainTimer) {
      clearInterval(rainTimer);
      rainTimer = 0;
      // Free the backing buffer when the effect is off or out of view.
      rain.width = rain.height = 1;
    }
  }

  function endBoot() {
    clearTimeout(bootTimer);
    bootTimer = 0;
    prefix.textContent = wakeText;
    name.textContent = wakeName;
    delete home.dataset.boot;
    core.setActive(active);
  }

  function startBoot() {
    if (bootPlayed || effects.value !== 'full' || reduceMotion.matches) {
      bootPlayed = true;
      endBoot();
      return;
    }
    bootPlayed = true;
    const text = wakeText + wakeName;
    let length = 0;
    function write() {
      prefix.textContent = wakeText.slice(0, length);
      name.textContent = wakeName.slice(0, Math.max(0, length - wakeText.length));
      home.dataset.boot = length < wakeText.length ? 'prefix' : 'name';
      if (length++ < text.length) bootTimer = setTimeout(write, 46);
      else bootTimer = setTimeout(endBoot, 130);
    }
    write();
  }

  function applyMode() {
    const mode = modes.has(preferredMode) ? preferredMode : (reduceMotion.matches ? 'reduced' : 'full');
    effects.value = mode;
    home.dataset.effects = mode;
    core.setEffects(mode);
    if (bootTimer && (mode !== 'full' || reduceMotion.matches)) endBoot();
    syncRain();
  }

  function syncVisibility() {
    const shouldShow = !home.hidden && !document.hidden;
    if (active === shouldShow) return;
    active = shouldShow;
    generation++;
    if (active) {
      connect();
      clock();
      void refreshOverview();
      statsTimer = setInterval(refreshOverview, 30_000);
      startBoot();
    } else {
      stream?.close();
      stream = null;
      clearTimeout(clockTimer);
      clearInterval(statsTimer);
      endBoot();
    }
    syncRain();
  }

  window.refreshHome = syncVisibility;
  window.hideHome = syncVisibility;
  home.querySelectorAll('[data-nav]').forEach(button => {
    button.addEventListener('click', () => { location.hash = button.dataset.nav; });
  });
  effects.addEventListener('change', () => {
    preferredMode = effects.value;
    store('neo.matrix.effects', preferredMode);
    applyMode();
  });
  rainToggle.addEventListener('click', () => {
    rainPreferred = !rainPreferred;
    store('neo.matrix.rain', rainPreferred ? 'on' : 'off');
    syncRain();
  });
  reduceMotion.addEventListener('change', applyMode);
  document.addEventListener('visibilitychange', syncVisibility);
  new ResizeObserver(resizeRain).observe(home);
  applyMode();
  syncVisibility();
})();
