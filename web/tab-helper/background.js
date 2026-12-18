'use strict';

// The recorder proves which tab it is capturing by reading the one-time
// handle *from the video track*. Never infer a match from a title or a URL.
let recorder, link, grant;

// Chrome's toolbar requires a raster icon. Draw the same target as the
// recorder at both toolbar scales without bundling generated images.
function toolbarIcon(size) {
  const c = new OffscreenCanvas(size, size).getContext('2d');
  c.scale(size / 64, size / 64);
  c.fillStyle = '#115c55';
  c.roundRect(0, 0, 64, 64, 16);
  c.fill();
  c.strokeStyle = '#fafff8';
  c.lineWidth = 5;
  c.stroke(new Path2D('M32 6v11m0 30v11M6 32h11m30 0h11'));
  c.beginPath();
  c.arc(32, 32, 18, 0, 2 * Math.PI);
  c.stroke();
  c.fillStyle = '#ffca28';
  c.beginPath();
  c.arc(32, 32, 8, 0, 2 * Math.PI);
  c.fill();
  return c.getImageData(0, 0, size, size);
}
chrome.action.setIcon({imageData: {16: toolbarIcon(16), 32: toolbarIcon(32)}});

function badge(id, text, title) {
  chrome.action.setBadgeText({tabId: id, text}).catch(() => {});
  chrome.action.setTitle({tabId: id, title: 'Pointtake · ' + title}).catch(() => {});
}

function unlink() {
  if (!link) return;
  const {tabId, port, paired, timer, feedback} = link;
  link = null;
  clearTimeout(timer);
  clearTimeout(feedback);
  port?.disconnect();
  if (paired) recorder?.postMessage({linked: false});
  badge(tabId, '', 'Annotate the shared tab');
}

// Chrome can keep document.visibilityState === 'visible' while a captured
// tab is behind another tab. A tab may also be visible in a second window
// without having keyboard focus. Only its own window's selection matters.
function availability() {
  const active = link.selected && !link.hidden;
  if (!link.paired || link.active === active) return;
  link.active = active;
  if (!active) link.port.postMessage({action: 'suspend'});
  recorder.postMessage({active});
}

async function selection() {
  const target = link;
  if (!target) return;
  const change = target.change = {};
  const tab = await chrome.tabs.get(target.tabId).catch(() => null);
  if (link !== target || target.change !== change) return;
  target.selected = !!tab?.active;
  availability();
}

chrome.tabs.onActivated.addListener(selection);
chrome.tabs.onAttached.addListener(selection);

chrome.runtime.onConnectExternal.addListener(port => {
  if (port.name !== 'pointtake' || !/^http:\/\/127\.0\.0\.1:\d+$/.test(port.sender.origin)
      || port.sender.frameId !== 0 || recorder) return port.disconnect();
  recorder = port;
  port.postMessage({ready: true});
  port.onDisconnect.addListener(() => {
    recorder = null;
    grant = null;
    unlink();
  });
  port.onMessage.addListener(msg => {
    if (!link?.port || port !== recorder) return;
    if ('handle' in msg) {
      if (msg.handle === link.handle && !link.paired) {
        clearTimeout(link.timer);
        link.paired = true;
        grant = {id: link.tabId, origin: link.port.sender.origin};
        badge(link.tabId, 'ON', 'Click to mark or draw');
        link.active = link.selected && !link.hidden;
        port.postMessage({linked: true, active: link.active});
        link.port.postMessage({action: 'start', arm: link.active && !link.resume});
      } else if (msg.handle !== link.handle && link.paired) unlink();
    } else if (link.paired && msg.action === 'saved') {
      // The captured frame can already include the first paint after a
      // click. Confirm in Chrome's toolbar, clear of the shared content.
      const current = link;
      badge(current.tabId, '✓', 'Mark saved');
      clearTimeout(current.feedback);
      current.feedback = setTimeout(() => {
        if (link === current) badge(current.tabId, 'ON', 'Click to mark or draw');
      }, 1000);
    } else if (link.paired && ['arm', 'point', 'failed', 'flush'].includes(msg.action)) {
      if (!link.active && msg.action !== 'flush') return;
      link.port.postMessage({action: msg.action, at: msg.at});
    }
  });
});

chrome.runtime.onConnect.addListener(port => {
  if (!link || link.port || !recorder || port.sender.tab?.id !== link.tabId ||
      port.sender.frameId !== 0 || port.name !== 'tab' ||
      (link.resume && port.sender.origin !== link.resume.origin)) return port.disconnect();
  link.port = port;
  port.onDisconnect.addListener(() => { if (link?.port === port) unlink(); });
  port.onMessage.addListener(msg => {
    if (link?.port !== port || !link.paired) return;
    if ('hidden' in msg) {
      link.hidden = msg.hidden;
      availability();
    } else recorder.postMessage(msg);
  });
  port.postMessage({handle: link.handle, origin: recorder.sender.origin});
});

async function activate(tab, resume) {
  const tabId = tab.id;
  if (!recorder) return badge(tabId, 'Start', 'Start a Web page recording first');
  if (link?.paired) {
    if (link.tabId === tabId) link.port.postMessage({action: 'arm'});
    else badge(tabId, '!', 'Use the shared tab');
    return;
  }
  unlink();
  const attempt = link = {tabId, selected: tab.active, handle: crypto.randomUUID(), resume};
  const failed = () => {
    if (link !== attempt) return;
    unlink();
    badge(tabId, '!', 'Check that you’re sharing this HTTPS tab');
  };
  attempt.timer = setTimeout(failed, 3500);
  try {
    await chrome.scripting.executeScript({target: {tabId}, files: ['ink.js', 'annotate.js']});
  } catch {
    failed();
  }
}

// activeTab stays valid across same-origin navigation. Verify a fresh
// Capture Handle for the new document, then resume without arming a click.
// Forget the grant on a site change, even if the user later navigates back.
chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (!recorder || grant?.id !== id) return;
  if ((change.url || change.status === 'complete') && (!tab.url || new URL(tab.url).origin !== grant.origin)) {
    grant = null;
    return;
  }
  if (change.status !== 'complete' || link) return;
  const resume = grant;
  grant = null;
  activate(tab, resume);
});
chrome.tabs.onRemoved.addListener(id => { if (grant?.id === id) grant = null; });

chrome.action.onClicked.addListener(tab => activate(tab));
chrome.commands.onCommand.addListener((command, tab) => {
  if (link?.paired && link.tabId === tab?.id) {
    link.port.postMessage({action: command === 'draw' ? 'arm' : 'point', at: Date.now()});
  } else if (command === 'draw' && tab?.id && !link?.paired) {
    activate(tab);
  }
});
