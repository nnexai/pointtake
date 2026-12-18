'use strict';

// The extension has no access to the recorder's private HTTP capability.
// A freshly injected helper must prove it lives in the captured top frame.
const helperId = 'kcafkajckboofmpfikkchimlchkfkbde';

function linkTab(c, track) {
  if (!c.tab || !window.chrome?.runtime?.connect || !track.getCaptureHandle) return;
  const port = chrome.runtime.connect(helperId, {name: 'pointtake'});
  const unsaved = [];
  let connected = false, draft, heartbeat, flushTimer, drained, last, shortcut;
  const handle = () => {
    if (connected && !c.stopping) port.postMessage({handle: track.getCaptureHandle()?.handle || ''});
  };
  const flush = () => {
    if (unsaved.length) enqueue(c, 'cursor', JSON.stringify(unsaved.splice(0)));
  };
  const append = (at, pos) => {
    const ms = Math.max(0, Math.round(at - c.epoch));
    if (pos && !pos.every(n => n >= 0 && n <= 1)) return;
    if (pos) pos = pos.map(n => +n.toFixed(6));
    if (last && (ms < last[0] || (!pos && last.length === 1) ||
        (pos && last[1] === pos[0] && last[2] === pos[1]))) return;
    last = pos ? [ms, ...pos] : [ms];
    unsaved.push(last);
    if (unsaved.length >= 100) flush();
  };
  const save = ({at, x, y, strokes, viewport}, token) => {
    if (!token) draft = null;
    const ms = at - c.epoch;
    if (ms < 0 || ![x, y].every(n => n >= 0 && n <= 1)) return;
    addMark(c, ms, x, y, token, strokes, viewport);
    c.pending.then(() => {
      if (connected && c.linked && !c.stopping) port.postMessage({action: c.failed ? 'failed' : 'saved'});
    });
  };
  let linkUpdates = Promise.resolve();
  function linked(value, active = value) {
    if (c.linked === value && c.tabActive === active) return;
    if (!value) {
      if (draft) save(draft);
      shortcut = null;
      append(Date.now(), null);
      flush();
    }
    c.linked = value;
    c.tabActive = active;
    if (!active) shortcut = null;
    if (!c.stopping) {
      linkUpdates = linkUpdates.then(() => api(c.take.id + '/link', JSON.stringify(active))).catch(() => {});
      markHint(c);
    }
  }
  c.hover = (at, token) => {
    if (!c.tabActive || !connected) return;
    shortcut = {at, token};
    port.postMessage({action: 'point', at});
  };
  c.arm = () => { if (c.tabActive && connected) port.postMessage({action: 'arm'}); };
  c.flushTab = () => {
    if (!connected || !c.linked) return;
    return new Promise(resolve => {
      const timeout = setTimeout(resolve, 450);
      drained = () => { clearTimeout(timeout); resolve(); };
      try { port.postMessage({action: 'flush'}); } catch { drained(); }
    });
  };
  c.detach = () => {
    connected = false;
    drained?.();
    clearInterval(heartbeat);
    clearInterval(flushTimer);
    track.removeEventListener('capturehandlechange', handle);
    if (c.linked) linked(false);
    port.disconnect();
    c.detach = null;
  };
  port.onDisconnect.addListener(() => {
    // Chrome reports lastError when the optional extension is absent.
    void chrome.runtime.lastError;
    c.detach?.();
  });
  port.onMessage.addListener(msg => {
    if (c !== capture || (c.stopping && !drained)) return;
    if (msg.flushed) return drained?.();
    if (msg.ready) {
      connected = true;
      handle();
      track.addEventListener('capturehandlechange', handle);
      heartbeat = setInterval(handle, 20000);
      flushTimer = setInterval(flush, 500);
    } else if ('linked' in msg) linked(msg.linked, msg.active);
    else if (c.linked && 'active' in msg) linked(true, msg.active);
    else if (c.linked) {
      if ('draft' in msg) draft = msg.draft;
      if ('pointer' in msg) append(msg.at, msg.pointer);
      if (msg.hover) {
        const token = msg.hover.at === shortcut?.at ? shortcut.token : undefined;
        if (token) shortcut = null;
        save(msg.hover, token);
      }
      if (msg.mark) save(msg.mark);
    }
  });
}
