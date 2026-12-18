'use strict';

const alreadyRecording = 'Another window or command is recording. Stop and save there first.';
let desktopPlatform;

function enqueue(c, action, data) {
  c.pending = c.pending.then(async () => {
    if (!c.failed) await api(c.take.id + '/' + action, data);
  }).catch(() => {
    c.failed = true;
    stop(c);
  });
}

function addMark(c, ms, x, y, token, strokes, viewport) {
  const mark = x === undefined ? {ms: Math.round(ms), kind: 'frame'} : {ms: Math.round(ms), x, y, strokes};
  c.take.marks.push(mark);
  enqueue(c, 'mark', JSON.stringify({...mark, token, viewport}));
  listMarks();
}

function saveTime(c) {
  if (c?.native) return desktopAction(c, 'frame');
  if (c?.recorder?.state === 'recording') addMark(c, performance.now() - c.start);
}

async function showBinding(c) {
  const keys = await api('binding').catch(() => '');
  if (c !== capture || c.stopping) return;
  $('shortcut').hidden = !keys || !(c.native ? c.guide !== 'hidden' : c.tabActive);
  $('shortcut').textContent = keys;
}

function markHint(c) {
  $('float').hidden = c.panel !== false || !window.documentPictureInPicture;
  $('drawLive').hidden = !c.tabActive;
  $('shortcut').hidden = !c.tabActive || !$('shortcut').textContent;
  $('shieldHint').textContent = c.tabActive ? 'Hover and use the mark shortcut, or choose Mark or draw.' :
    c.linked ? 'Return to the shared tab to mark or draw. Recording continues.' :
    c.tab ? 'Click the Pointtake extension in the shared tab to mark or draw there.' :
    'Chrome is recording the full video. In-place drawing on windows and screens needs system capture.';
  $('hint').textContent = 'Save frame keeps the current picture with the narration.';
}

function desktopHint(c, guide) {
  c.guide = guide;
  $('drawLive').hidden = guide !== 'ready';
  $('shortcut').hidden = guide === 'hidden' || !$('shortcut').textContent;
  $('shieldHint').textContent = {
    ready: 'Hover and use the shortcut to mark a point. Choose Mark to click or draw directly on your share.',
    hidden: 'Bring the shared window back into view to mark or draw.',
    unmatched: 'Drawing needs a fixed window or display. Hover shortcuts and Save frame are still available.',
    offline: 'Floating controls unavailable. Use the hover shortcut, Save frame or Stop & save here.'
  }[guide];
}

async function* messages(response) {
  if (!response.ok) throw new Error('Controls unavailable');
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  while (true) {
    const {value, done} = await reader.read();
    if (done) return;
    const lines = (buffer + value).split('\n');
    buffer = lines.pop();
    for (const line of lines) yield JSON.parse(line);
  }
}

async function listen(c) {
  const track = c.screen.getVideoTracks()[0];
  const controller = c.pointer = new AbortController();
  try {
    const response = await fetch(base + c.take.id + '/points', {
      method: 'POST', signal: controller.signal,
      body: JSON.stringify({frame: [video.videoWidth, video.videoHeight], started: c.epoch, tab: c.tab})
    });
    for await (const event of messages(response)) {
      if (event.stop) return stop(c);
      if (event.panel !== undefined) {
        c.panel = event.panel;
        if (c.panel) {
          syncPanelTheme();
          if (c.park) moveAside(c);
        }
        markHint(c);
      }
      if (event.arm) c.arm?.();
      if (!event.at || track.readyState !== 'live' || c.stopping) continue;
      const ms = event.at - c.epoch;
      if (track.muted || ms < 0 || Math.abs(ms - (performance.now() - c.start)) > 1500) {
        error('The shared picture is paused or the command arrived too late.');
      } else if (event.hover) c.hover?.(event.at, event.token);
      else addMark(c, ms, undefined, undefined, event.token);
    }
  } catch {
    // Losing optional controls must never interrupt the recording.
  } finally {
    controller.abort();
    if (capture === c && !c.stopping) {
      c.panel = false;
      markHint(c);
      $('hint').textContent = 'Desktop controls disconnected. Keep recording here or stop sharing in Chrome.';
    }
  }
}

async function moveAside(c) {
  const button = $('aside'), help = $('asideHelp');
  if (button.disabled || button.hidden || c.stopping) return;
  button.disabled = true;
  const title = document.title;
  const marker = crypto.randomUUID().replaceAll('-', '');
  document.title = 'Pointtake ' + marker;
  try {
    const message = await api(c.take.id + '/aside', c.take.owner + '/' + marker);
    if (!c.stopping) {
      help.hidden = !message;
      help.textContent = message;
      button.hidden = !message;
    }
  } catch {
    if (!c.stopping) {
      help.hidden = false;
      help.textContent = 'Move unavailable. Keep recording here.';
    }
  } finally {
    document.title = title;
    button.disabled = false;
  }
}

// Only controls leave the recorder. No second view of a live share.
async function floatControls(c) {
  if (!c || c.stopping || c.mini) return;
  $('float').disabled = true;
  try {
    const mini = await documentPictureInPicture.requestWindow({
      width: 390, height: 68, preferInitialWindowPlacement: true
    });
    if (c.stopping) return mini.close();
    c.mini = mini;
    const doc = mini.document;
    doc.title = 'Pointtake';
    doc.body.className = 'mini';
    doc.head.append(document.querySelector('link[rel=stylesheet]').cloneNode());
    const bar = doc.createElement('div'), label = doc.createElement('span');
    bar.className = 'bar';
    const stamp = $('saveTime').cloneNode(true), stopButton = $('stop').cloneNode(true);
    stamp.onclick = () => { saveTime(c); update(); };
    stopButton.onclick = () => stop(c);
    bar.append(label, stamp, stopButton);
    doc.body.append(bar);
    const update = () => {
      const ms = performance.now() - c.start;
      doc.documentElement.style.colorScheme = document.documentElement.style.colorScheme;
      label.textContent = time(ms).slice(0, -2) + ' · ' + countMarks(c.take);
    };
    update();
    const interval = mini.setInterval(update, 250);
    mini.addEventListener('pagehide', () => {
      mini.clearInterval(interval);
      c.mini = null;
      if (!c.stopping) $('float').disabled = false;
    }, {once: true});
  } catch {
    if (!c.stopping) {
      $('float').disabled = false;
      error('Chrome could not float the controls. Keep recording here.');
    }
  }
}

function release(c) {
  if (!c.drain) c.detach?.();
  c.pointer?.abort();
  for (const stream of [c.screen, c.mic]) stream?.getTracks().forEach(t => t.stop());
  c.context?.close();
  c.mini?.close();
  $('stage').classList.remove('live', 'covered');
  $('drawLive').hidden = $('shield').hidden = $('liveTools').hidden = $('meter').hidden = true;
  $('quiet').hidden = $('abortSetup').hidden = true;
  $('aside').hidden = $('asideHelp').hidden = true;
}

function stop(c) {
  if (!c || c !== capture || c.stopping) return;
  c.stopping = true;
  $('status').textContent = 'Saving…';
  if (c.native) return desktopAction(c, 'stop');
  // End the streams immediately. A last drawing can still be in transit
  // between the source tab and the recorder during the grouping delay.
  c.drain = c.flushTab?.();
  if (c.recorder?.state === 'recording') c.recorder.stop();
  release(c);
}

async function finish(c) {
  stop(c);
  await c.drain;
  c.detach?.();
  await c.pending;
  try {
    await api(c.take.id + (c.failed ? '/release' : '/finish'), c.take.owner);
    if (c.failed) throw new Error();
  } catch {
    error('Save interrupted. Check free space and try recovering the saved chunks.');
  }
  capture = null;
  await libraryView(c.take.id);
}

async function desktopAction(c, action) {
  try {
    await api(c.take.id + '/desktop/' + action, '');
  } catch {
    if (capture === c) {
      if (action === 'stop') c.pointer.abort();
      else error('Desktop control unavailable. Check the recording indicator.');
    }
  }
}

async function desktopRecord(c, surface) {
  c.native = true;
  c.pointer = new AbortController();
  $('prepare').textContent = 'Choose the ' + (surface === 'window' ? 'window' : 'screen') + ' in the system picker…';
  if (desktopPlatform === 'niri') $('prepare').textContent += ' If hidden, open the overview and focus Share Screen.';
  $('abortSetup').hidden = false;
  $('abortSetup').onclick = () => {
    if (capture !== c || c.take) return;
    c.cancelled = true;
    c.pointer.abort();
  };
  let result;
  try {
    const response = await fetch(base + 'desktop/' + surface, {method: 'POST', signal: c.pointer.signal});
    if (response.status === 409) {
      result = {error: alreadyRecording};
      return;
    }
    if (response.status === 503) {
      result = await response.json();
      await checkCapture();
      return;
    }
    for await (const event of messages(response)) {
      if ('finished' in event) {
        result = event;
        break;
      }
      if (event.started) {
        $('abortSetup').hidden = true;
        c.take = {id: event.id, owner: event.owner, surface: event.surface, marks: [], native: true};
        c.epoch = event.started;
        c.start = performance.now() - (Date.now() - c.epoch);
        showTake(c.take, true);
        $('float').hidden = true;
        $('stage').classList.add('covered');
        $('shield').hidden = false;
        $('shieldHint').textContent = 'Starting floating controls…';
        $('status').textContent = 'Recording · Mic';
        $('hint').textContent = 'Save frame keeps the current picture with the narration.';
        showBinding(c);
      }
      if (event.guide && event.guide !== c.guide) desktopHint(c, event.guide);
      if ('panel' in event && c.panel !== event.panel) {
        c.panel = event.panel;
        if (c.panel) {
          syncPanelTheme();
          if (c.park) moveAside(c);
        }
      }
      if (event.mark) {
        c.take.marks.push(event.mark);
        listMarks();
      }
      if ('elapsed' in event) {
        $('clock').textContent = time(event.elapsed);
        $('meter').value = event.level;
        $('quiet').hidden = !event.quiet;
      }
    }
  } catch {
    result = null;
  } finally {
    release(c);
    capture = null;
    await libraryView(result?.finished);
    if (c.cancelled || result?.cancelled) $('prepare').textContent = 'Nothing shared. Choose a source when you’re ready.';
    else if (!result || result.error) {
      error(result?.error || 'System recorder unavailable. Check for another recording or try Chrome capture.');
    }
  }
}

async function record(preferred, chromePicker = false) {
  if (busy || capture || pendingInk || document.querySelector('dialog[open]')) return;
  lock(true);
  error();
  $('notice').hidden = true;
  // The trusted macOS shortcut can start from replay. Clear the previous
  // take, its decoder and any file paths before opening the share picker.
  if (current) reset(null);
  const c = capture = {pending: Promise.resolve(), park: !$('parkOption').hidden && $('park').checked};
  if (!chromePicker && preferred !== 'browser' && !$('desktopOption').hidden && $('desktop').checked) {
    return desktopRecord(c, preferred);
  }
  try {
    // Avoid another consent dialog when a different window owns the
    // shortcuts. The server also enforces exclusivity if two pickers race.
    if (await api('recording')) throw Object.assign(new Error(), {status: 409});
    $('prepare').textContent = 'Choose what to share in Chrome…';
    const options = {
      video: {displaySurface: preferred, frameRate: {ideal: 15, max: 15}, width: {max: 1920}, height: {max: 1080}},
      audio: false, selfBrowserSurface: 'exclude', surfaceSwitching: 'exclude', monitorTypeSurfaces: 'include'
    };
    if (c.park && window.CaptureController?.prototype.setFocusBehavior) {
      // Keep focus with Pointtake while niri verifies the recorder window.
      options.controller = new CaptureController();
      options.controller.setFocusBehavior('focus-capturing-application');
    }
    c.screen = await navigator.mediaDevices.getDisplayMedia(options);
    const [screen] = c.screen.getVideoTracks();
    // Chrome treats displaySurface as a preference. Always use its actual answer.
    c.surface = screen.getSettings().displaySurface;
    c.tab = c.surface === 'browser';
    screen.onended = () => stop(c);
    $('prepare').textContent = 'Allow the microphone to start recording…';
    c.mic = await navigator.mediaDevices.getUserMedia({audio: {
      channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true
    }});
    const [mic] = c.mic.getAudioTracks();
    mic.onended = () => stop(c);
    if (c.stopping) throw new Error();
    c.context = new AudioContext();
    c.analyser = c.context.createAnalyser();
    c.samples = new Float32Array(c.analyser.fftSize);
    c.context.createMediaStreamSource(c.mic).connect(c.analyser);
    $('prepare').textContent = 'Starting the recording…';
    video.muted = true;
    video.controls = false;
    video.hidden = true;
    video.srcObject = c.screen;
    await video.play();
    const mimeType = ['vp9', 'vp8'].map(v => 'video/webm;codecs=' + v + ',opus')
      .find(type => MediaRecorder.isTypeSupported(type));
    if (!mimeType || c.stopping) throw new Error();
    const recorder = c.recorder = new MediaRecorder(new MediaStream([screen, mic]), {
      mimeType, videoBitsPerSecond: 1100000, audioBitsPerSecond: 48000
    });
    c.take = await api('new', surfaceNames[c.surface] ? c.surface : 'record');
    if (c.stopping) throw new Error();
    showTake(c.take, true);
    $('float').disabled = false;
    $('stage').classList.add('covered');
    $('shield').hidden = false;
    recorder.ondataavailable = e => { if (e.data.size) enqueue(c, 'chunk', e.data); };
    recorder.onstop = () => finish(c);
    recorder.onerror = () => { error('Capture ended unexpectedly. Check the saved recording.'); stop(c); };
    c.epoch = Date.now();
    c.start = performance.now();
    recorder.start(1000);
    tick();
    $('stage').classList.add('live');
    $('status').textContent = 'Recording · Mic';
    markHint(c);
    showBinding(c);
    listen(c);
    linkTab(c, screen);
  } catch (e) {
    release(c);
    if (c.take) await api(c.take.id + '/release', c.take.owner).catch(() => {});
    capture = null;
    await libraryView();
    if (e.status === 409) {
      error(alreadyRecording);
    } else if (!c.screen && ['NotAllowedError', 'AbortError'].includes(e.name)) {
      $('prepare').textContent = 'Nothing shared. Choose a source when you’re ready.';
    } else {
      error(c.screen && !c.mic && !c.stopping ? 'Microphone unavailable. Allow microphone access in Chrome and try again.' :
        'Recording did not start. Check Chrome, screen sharing permissions and free space.');
    }
  }
}

// A desktop shortcut can focus this window and send a trusted key event. Chrome
// still asks the user to select a source before capture starts.
window.addEventListener('keydown', event => {
  if (standalone && event.isTrusted && !event.repeat && event.code === 'F20' &&
      event.ctrlKey && event.altKey && event.shiftKey && !event.metaKey && !busy && !capture) {
    event.preventDefault();
    record('monitor', true);
  }
});

for (const button of sourceButtons) button.onclick = () => record(button.dataset.surface);
$('stop').onclick = () => stop(capture);
$('drawLive').onclick = () => capture.native ? desktopAction(capture, 'arm') : capture.arm?.();
$('saveTime').onclick = () => saveTime(capture);
$('float').onclick = () => floatControls(capture);
$('aside').onclick = () => moveAside(capture);
window.addEventListener('focus', () => { if (capture?.take) showBinding(capture); });
window.onbeforeunload = e => { if (capture) e.preventDefault(); };
window.addEventListener('pagehide', () => {
  const c = capture;
  if (!c) return;
  if (c.native) return c.pointer.abort();
  stop(c);
  // Chrome may tear down the page before MediaRecorder can deliver onstop.
  // Make any surviving chunks recoverable without restarting the server.
  if (c.take) navigator.sendBeacon(base + c.take.id + '/release', c.take.owner);
});
function configureCapture({status, helper, help, shortcuts}) {
  desktopPlatform = shortcuts;
  if (helper) $('helperPath').textContent = helper;
  const ready = status === 'ready';
  $('desktopOption').hidden = !ready;
  $('desktopKeys').hidden = !shortcuts;
  $('direct').hidden = !ready;
  if (shortcuts) {
    const mac = shortcuts === 'macos';
    $('bindingHelp').textContent = mac ?
      'In Shortcuts, add Run Shell Script with this command and assign a key. Use --mark-mode for click or draw.' :
      'Example for the binds block in your niri config. Check for conflicts and run niri validate after editing.';
    $('bindingCommand').textContent = mac ? '~/.local/bin/pointtake --mark' :
      'Mod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }';
  }
  $('repair').hidden = status !== 'stale';
  $('repairHelp').textContent = help || '';
  $('desktopHelp').hidden = status === 'stale' || (!ready && !help);
  $('desktopHelp').textContent = ready ?
    'For a browser window with in-place drawing, choose App window. No extension needed.' : help || '';
  $('desktop').onchange = () => {
    const system = ready && $('desktop').checked;
    $('windowHint').textContent = system ? 'Point and draw on any app, including a browser window.' :
      'One window, including its title bar and controls.';
    $('captureNote').hidden = system;
    $('captureNote').textContent = status === 'stale' ?
      'The system picker reports no sources. You can still record a Chrome tab.' :
      'Chrome capture saves whole frames for windows and screens. You can draw during replay.';
  };
  $('desktop').onchange();
}

async function checkCapture() {
  const info = await api('desktop').catch(() => ({}));
  configureCapture(info);
  return info.status === 'ready';
}

$('recheck').onclick = async () => {
  $('recheck').disabled = true;
  $('recheckResult').textContent = 'Checking…';
  const ready = await checkCapture();
  $('recheckResult').textContent = ready ? '' : 'The picker is still unavailable.';
  if (ready && !capture) {
    $('prepare').textContent = 'System capture is ready. Choose what to share.';
    sourceButtons[1].focus();
  }
  $('recheck').disabled = false;
};

setupWindow().catch(() => {});
checkCapture().finally(() => libraryView());
syncTheme();
