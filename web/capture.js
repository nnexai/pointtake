'use strict';

function enqueue(c, action, data) {
  c.pending = c.pending.then(async () => {
    if (!c.failed) await api(c.take.id + '/' + action, data);
  }).catch(() => {
    c.failed = true;
    stop(c);
  });
}

function addMark(c, ms, x, y, token) {
  const mark = {ms: Math.round(ms), x, y};
  c.take.marks.push(mark);
  enqueue(c, 'mark', JSON.stringify({...mark, token}));
  listMarks();
}

function saveTime(c) {
  if (c?.recorder?.state === 'recording') addMark(c, performance.now() - c.start);
}

async function showBinding(c) {
  const keys = await api('binding').catch(() => '');
  if (c !== capture || c.stopping) return;
  $('shortcut').hidden = !keys;
  $('shortcut').textContent = 'Optional shortcut · ' + keys;
}

function preview(c, visible) {
  $('stage').classList.toggle('covered', !visible);
  $('shield').hidden = visible;
  $('togglePreview').textContent = visible ? 'Hide preview' : 'Show preview';
  $('shieldHint').textContent = !c.previewByDefault ?
    'Recording continues. Show the preview on an unshared display to avoid a repeating image.' :
    'Your source is still being recorded. Show the preview to mark a target here.';
}

function markHint(c) {
  $('float').hidden = c.panel !== false || !window.documentPictureInPicture;
  if (c.panel) {
    $('hint').textContent = 'Choose Mark on the floating bar, then click a target inside the yellow border.';
  } else if (!$('float').hidden && !c.previewByDefault) {
    $('hint').textContent = 'Choose Float controls and drag the window to another display. Show the preview to mark targets.';
  } else {
    $('hint').textContent = 'Click the shared picture to mark a target.' +
      ($('float').hidden ? '' : ' Use Float controls to keep the preview on top.');
  }
}

// Answer one request at a time from the temporary native guide. This is the
// already shared stream, even if Pointtake itself is on another workspace.
async function guidePicture(c, track, serial) {
  let jpeg;
  try {
    if (!track.muted && video.readyState >= 2 && video.srcObject === c.screen) {
      const canvas = c.canvas ??= document.createElement('canvas');
      if (canvas.width !== video.videoWidth) canvas.width = video.videoWidth;
      if (canvas.height !== video.videoHeight) canvas.height = video.videoHeight;
      canvas.getContext('2d').drawImage(video, 0, 0);
      jpeg = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.9));
    }
  } catch {
    // An empty reply dismisses the guide without interrupting capture.
  }
  if (c.stopping || !c.panel || track.readyState !== 'live') return;
  await api(c.take.id + '/preview/' + serial, jpeg || '').catch(() => {});
}

async function listen(c, idle) {
  const track = c.screen.getVideoTracks()[0];
  const locate = ['window', 'monitor'].includes(c.surface) && await idle;
  if (c.stopping) return;
  const controller = c.pointer = new AbortController();
  let size = [video.videoWidth, video.videoHeight];
  let bounds = Promise.resolve();
  const updateBounds = () => {
    bounds = bounds.then(() => {
      if (!c.stopping) return api(c.take.id + '/bounds', JSON.stringify(size));
    }).catch(() => {});
  };
  const resized = () => {
    if (video.videoWidth && video.videoHeight &&
        (video.videoWidth !== size[0] || video.videoHeight !== size[1])) {
      size = [video.videoWidth, video.videoHeight];
      if (c.panel) updateBounds();
      c.resized = true;
    }
  };
  video.addEventListener('resize', resized);
  try {
    const response = await fetch(base + c.take.id + '/points', {
      method: 'POST', signal: controller.signal,
      body: JSON.stringify({frame: size, started: c.epoch, locate, tab: c.tab,
        window: c.surface === 'window', monitor: c.monitor})
    });
    if (!response.ok) return;
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = '';
    while (true) {
      const {value, done} = await reader.read();
      if (done || controller.signal.aborted) break;
      const lines = (buffer + value).split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        const {ready, at, x, y, token, panel, aligned, preview, stop: stopRequested} = JSON.parse(line);
        if (stopRequested) return stop(c);
        if (preview) {
          resized();
          guidePicture(c, track, preview);
          continue;
        }
        if (panel !== undefined) {
          c.panel = panel;
          if (panel && c.resized) updateBounds();
          if (panel) {
            syncPanelTheme();
            if (c.park) moveAside(c);
          }
          markHint(c);
          continue;
        }
        if (ready) continue;
        const ms = at - c.epoch;
        if (track.readyState !== 'live' || c.stopping) continue;
        if (track.muted || ms < 0 || Math.abs(ms - (performance.now() - c.start)) > 1500) {
          error(track.muted ? 'Mark not saved. The shared picture is paused.' :
            'Mark not saved. The click arrived too late. Try again.');
          continue;
        }
        resized();
        const stale = aligned ? aligned[0] !== size[0] || aligned[1] !== size[1] : c.resized;
        if (stale || x === undefined) addMark(c, ms, undefined, undefined, token);
        else if (x >= 0 && x < 1 && y >= 0 && y < 1) addMark(c, ms, x, y, token);
      }
    }
  } catch {
    // The desktop control is optional. Losing it must never interrupt the recording.
  } finally {
    controller.abort();
    video.removeEventListener('resize', resized);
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

const miniBarHeight = 110;

// A screen may include this window. Require an explicit click on every open,
// even if Chrome remembers where the user last put the controls.
function screenPreview(c, mini, frame, live) {
  const doc = mini.document;
  const help = doc.createElement('div'), hint = doc.createElement('span');
  const toggle = $('togglePreview').cloneNode();
  help.className = 'previewHelp';
  help.append(hint, toggle);
  frame.before(help);
  const show = visible => {
    frame.hidden = !visible;
    live.srcObject = visible ? c.screen : null;
    hint.textContent = visible ? 'Click the shared picture to mark a target.' :
      'Move to an unshared display first to avoid a repeating image.';
    toggle.textContent = visible ? 'Hide preview' : 'Show preview';
    toggle.setAttribute('aria-expanded', String(visible));
  };
  show(false);
  toggle.onclick = () => {
    show(frame.hidden);
    // Chrome permits PiP resizing during a click. Keep controls above the
    // picture in case the window manager limits the requested height.
    const extra = frame.hidden ? 0 : Math.round(mini.innerWidth * 9 / 16);
    mini.resizeBy(0, miniBarHeight + extra - mini.innerHeight);
  };
}

// On desktops without a native bar, Chrome can float a second view of the
// existing stream. It never requests another capture or takes input globally.
async function floatControls(c) {
  if (!c || c.stopping || c.mini) return;
  $('float').disabled = true;
  try {
    const mini = await documentPictureInPicture.requestWindow({
      width: 390, height: c.previewByDefault ? 285 : miniBarHeight, preferInitialWindowPlacement: true
    });
    if (c.stopping) return mini.close();
    c.mini = mini;
    const doc = mini.document;
    doc.title = 'Pointtake';
    doc.body.className = 'mini';
    doc.head.append(document.querySelector('link[rel=stylesheet]').cloneNode());
    const frame = doc.createElement('div'), overlay = doc.createElement('div');
    frame.className = 'picture';
    overlay.id = 'overlay';
    const live = doc.createElement('video');
    live.muted = live.autoplay = live.playsInline = true;
    live.title = 'Click to mark a target';
    frame.append(live, overlay);
    const bar = doc.createElement('div'), label = doc.createElement('span');
    bar.className = 'bar';
    const stamp = $('saveTime').cloneNode(true), stopButton = $('stop').cloneNode(true);
    stamp.onclick = () => { saveTime(c); update(); };
    stopButton.onclick = () => stop(c);
    bar.append(label, stamp, stopButton);
    if (c.previewByDefault) {
      live.srcObject = c.screen;
      doc.body.append(frame, bar);
    } else {
      doc.body.append(bar, frame);
      screenPreview(c, mini, frame, live);
    }
    let pins;
    const update = () => {
      const ms = performance.now() - c.start;
      doc.documentElement.style.colorScheme = document.documentElement.style.colorScheme;
      label.textContent = time(ms).slice(0, -2) + ' · ' + countMarks(c.take);
      if (!frame.hidden && live.videoWidth) pins = paintPins(live, overlay, ms, pins);
    };
    live.onloadeddata = mini.onresize = update;
    live.onclick = event => { video.onclick(event); update(); };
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
  c.pointer?.abort();
  for (const stream of [c.screen, c.mic]) stream?.getTracks().forEach(t => t.stop());
  c.context?.close();
  c.mini?.close();
  $('stage').classList.remove('live', 'covered');
  $('shield').hidden = $('liveTools').hidden = $('meter').hidden = true;
  $('aside').hidden = $('togglePreview').hidden = $('asideHelp').hidden = true;
}

function stop(c) {
  if (!c || c !== capture || c.stopping) return;
  c.stopping = true;
  $('status').textContent = 'Saving…';
  if (c.recorder?.state === 'recording') c.recorder.stop();
  release(c);
}

async function finish(c) {
  stop(c);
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

async function record(preferred) {
  if (busy || capture) return;
  lock(true);
  error();
  $('notice').hidden = true;
  cancelPlace();
  video.pause();
  const c = capture = {pending: Promise.resolve(), park: !$('parkOption').hidden && $('park').checked};
  try {
    $('prepare').textContent = 'Choose what to share in Chrome…';
    const idle = api('shortcut').catch(() => false);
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
    c.monitor = c.surface === 'monitor';
    c.previewByDefault = c.tab || c.surface === 'window';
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
    video.hidden = false;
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
    preview(c, c.previewByDefault);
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
    listen(c, idle);
  } catch (e) {
    release(c);
    if (c.take) await api(c.take.id + '/release', c.take.owner).catch(() => {});
    capture = null;
    await libraryView();
    if (!c.screen && ['NotAllowedError', 'AbortError'].includes(e.name)) {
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
    record('monitor');
  }
});

for (const button of sourceButtons) button.onclick = () => record(button.dataset.surface);
$('stop').onclick = () => stop(capture);
$('saveTime').onclick = () => saveTime(capture);
$('float').onclick = () => floatControls(capture);
$('aside').onclick = () => moveAside(capture);
$('togglePreview').onclick = () => preview(capture, !$('shield').hidden);
window.addEventListener('focus', () => { if (capture?.take) showBinding(capture); });
window.onbeforeunload = e => { if (capture) e.preventDefault(); };
window.addEventListener('pagehide', () => { if (capture) stop(capture); });
setupWindow().catch(() => {});
libraryView();
syncTheme();
