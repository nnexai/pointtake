'use strict';

// The recorder proves which tab it is capturing by reading the one-time
// handle *from the video track*. Never infer a match from a title or a URL.
let recorder, link;

function badge(id, text, title) {
  chrome.action.setBadgeText({tabId: id, text}).catch(() => {});
  chrome.action.setTitle({tabId: id, title: 'Pointtake · ' + title}).catch(() => {});
}

function unlink() {
  if (!link) return;
  const {tabId, port, paired, timer} = link;
  link = null;
  clearTimeout(timer);
  port?.disconnect();
  if (paired) recorder?.postMessage({linked: false});
  badge(tabId, '', 'Annotate the shared tab');
}

chrome.runtime.onConnectExternal.addListener(port => {
  if (port.name !== 'pointtake' || !/^http:\/\/127\.0\.0\.1:\d+$/.test(port.sender.origin)
      || port.sender.frameId !== 0 || recorder) return port.disconnect();
  recorder = port;
  port.postMessage({ready: true});
  port.onDisconnect.addListener(() => {
    recorder = null;
    unlink();
  });
  port.onMessage.addListener(msg => {
    if (!link?.port || port !== recorder) return;
    if ('handle' in msg) {
      if (msg.handle === link.handle && !link.paired) {
        clearTimeout(link.timer);
        link.paired = true;
        badge(link.tabId, 'ON', 'Click to mark or draw');
        port.postMessage({linked: true});
        link.port.postMessage({action: 'start'});
      } else if (msg.handle !== link.handle && link.paired) unlink();
    } else if (link.paired && ['arm', 'point', 'saved', 'failed', 'flush'].includes(msg.action)) {
      link.port.postMessage({action: msg.action, at: msg.at});
    }
  });
});

chrome.runtime.onConnect.addListener(port => {
  if (!link || link.port || !recorder || port.sender.tab?.id !== link.tabId ||
      port.sender.frameId !== 0 || port.name !== 'tab') return port.disconnect();
  link.port = port;
  port.onDisconnect.addListener(() => { if (link?.port === port) unlink(); });
  port.onMessage.addListener(msg => {
    if (link?.port === port && link.paired) recorder.postMessage(msg);
  });
  port.postMessage({handle: link.handle, origin: recorder.sender.origin});
});

async function activate(tab) {
  const tabId = tab.id;
  if (!recorder) return badge(tabId, 'Start', 'Start a Web page recording first');
  if (link?.paired) {
    if (link.tabId === tabId) link.port.postMessage({action: 'arm'});
    else badge(tabId, '!', 'Use the shared tab');
    return;
  }
  unlink();
  const attempt = link = {tabId, handle: crypto.randomUUID()};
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

chrome.action.onClicked.addListener(activate);
chrome.commands.onCommand.addListener((command, tab) => {
  if (link?.paired && link.tabId === tab?.id) {
    link.port.postMessage({action: command === 'draw' ? 'arm' : 'point', at: Date.now()});
  } else if (command === 'draw' && tab?.id && !link?.paired) {
    activate(tab);
  }
});
