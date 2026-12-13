'use strict';

const $ = id => document.getElementById(id);
const video = $('video');
const library = $('library');
if (location.hash) {
  sessionStorage.token = location.hash.slice(1);
  history.replaceState(null, '', '/');
}
const base = '/' + sessionStorage.token + '/';
let takes = [], current, capture, busy = false;

async function api(path, body) {
  const res = await fetch(base + path, body === undefined ? {} : {method: 'POST', body});
  if (!res.ok) throw new Error('Local request failed');
  return res.json();
}

function error(text = '') {
  $('error').textContent = text;
  $('error').hidden = !text;
}

function lock(value) {
  busy = value;
  for (const id of ['record', 'library', 'recover', 'export', 'folder']) $(id).disabled = busy;
}

function time(ms) {
  const seconds = Math.floor(ms / 1000);
  return [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':')
    + '.' + String(Math.floor(ms / 100) % 10);
}

function jump(ms) {
  if (capture) return;
  video.pause();
  video.currentTime = ms / 1000;
}

function row(parent, ms, label) {
  const button = document.createElement('button');
  const stamp = document.createElement('span');
  stamp.className = 'time';
  stamp.textContent = time(ms);
  button.append(stamp, label);
  button.disabled = !current.ready;
  button.onclick = () => jump(ms);
  parent.append(button);
}

function listMarks() {
  $('marks').replaceChildren();
  $('heading').textContent = 'Marks' + (current ? ' · ' + current.marks.length : '');
  if (!current?.marks.length) {
    $('marks').textContent = current?.ready ? 'No marks in this recording.' :
      'Click the live picture to select a screenshot for export.';
    return;
  }
  current.marks.forEach((m, i) => row($('marks'), m.ms, 'Mark ' + (i + 1)));
}

// Object-fit contains the picture inside the video element, possibly with bars.
function picture() {
  const scale = Math.min(video.clientWidth / video.videoWidth, video.clientHeight / video.videoHeight);
  const w = video.videoWidth * scale, h = video.videoHeight * scale;
  return {w, h, left: (video.clientWidth - w) / 2, top: (video.clientHeight - h) / 2};
}

let lastPins;
function paint(ms) {
  $('clock').textContent = time(ms);
  const active = [];
  current.marks.forEach((m, i) => {
    if (ms + 1 >= m.ms && ms < m.ms + 1800) active.push(i);
  });
  const {w, h, left, top} = picture();
  const key = [w, h, left, top, ...active].join('/');
  if (lastPins === key) return;
  lastPins = key;
  $('overlay').replaceChildren();
  Array.from($('marks').children).forEach((el, i) => el.classList.toggle('active', active.includes(i)));
  for (const i of active) {
    const m = current.marks[i];
    const pin = document.createElement('div');
    pin.className = 'pin';
    pin.style.left = (left + m.x * w) + 'px';
    pin.style.top = (top + m.y * h) + 'px';
    const label = document.createElement('b');
    label.textContent = i + 1;
    pin.append(label);
    $('overlay').append(pin);
  }
}

function tick() {
  if (capture?.recorder?.state === 'recording') {
    paint(performance.now() - capture.start);
    capture.analyser.getFloatTimeDomainData(capture.samples);
    $('meter').value = Math.max(...capture.samples) * 3;
  } else if (current?.ready && !video.hidden) {
    paint(video.currentTime * 1000);
  }
  if (capture?.recorder?.state === 'recording' || (!capture && !video.paused)) {
    requestAnimationFrame(tick);
  }
}

function refresh() {
  if (!capture && current?.ready && !video.hidden) paint(video.currentTime * 1000);
}
video.onplay = () => { if (!capture) tick(); };
video.onseeked = video.ontimeupdate = video.onresize = refresh;
new ResizeObserver(refresh).observe(video);

function reset(take) {
  current = take;
  video.pause();
  video.srcObject = null;
  video.removeAttribute('src');
  video.load();
  video.hidden = true;
  $('welcome').hidden = Boolean(take);
  $('overlay').replaceChildren();
  lastPins = undefined;
  $('clock').textContent = $('size').textContent = '';
  $('export').hidden = $('folder').hidden = $('recover').hidden = $('transcript').hidden = true;
  listMarks();
}

async function libraryView(id) {
  lock(true);
  try {
    takes = await api('takes');
    library.replaceChildren(new Option('Saved recordings · ' + takes.length, ''));
    library.firstChild.disabled = true;
    for (const t of takes) {
      const title = new Date(t.created).toLocaleString() + (t.ready ? '' : ' · Interrupted');
      library.add(new Option(title, t.id));
    }
    const take = id ? takes.find(t => t.id === id) : takes[0];
    reset(take);
    if (!take) {
      $('status').textContent = 'Ready';
      return;
    }
    library.value = take.id;
    if (!take.ready) {
      $('status').textContent = 'Interrupted';
      $('recover').hidden = false;
      $('hint').textContent = 'Recover saved chunks only if the recording has stopped.';
      return;
    }
    $('status').textContent = 'Replay';
    video.muted = false;
    video.controls = true;
    video.src = base + take.id + '/take.webm';
    video.hidden = $('folder').hidden = false;
    $('size').textContent = (take.size / 1e6).toFixed(2) + ' MB';
    $('hint').textContent = 'Select a timestamp to jump to it.';
    $('export').hidden = take.exported;
    if (take.exported) {
      const {segments} = await api(take.id + '/export/timeline.json');
      $('speech').replaceChildren();
      for (const s of segments) row($('speech'), s.start_ms, s.text);
      if (!segments.length) $('speech').textContent = 'No speech detected.';
      $('transcript').hidden = false;
      $('hint').textContent = 'Export saved locally. Open the folder for linked screenshots and text.';
    }
  } catch {
    error('Cannot load the local library. Relaunch Pointtake.');
  } finally { lock(false); }
}

function enqueue(c, action, data) {
  c.pending = c.pending.then(async () => {
    if (!c.failed) await api(c.take.id + '/' + action, data);
  }).catch(() => {
    c.failed = true;
    stop(c);
  });
}

video.onclick = event => {
  const c = capture;
  if (!c || c.recorder?.state !== 'recording') return;
  const {w, h, left, top} = picture();
  const x = (event.offsetX - left) / w, y = (event.offsetY - top) / h;
  if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return;
  const mark = {ms: Math.round(performance.now() - c.start), x, y};
  c.take.marks.push(mark);
  enqueue(c, 'mark', JSON.stringify(mark));
  listMarks();
};

function release(c) {
  for (const stream of [c.screen, c.mic]) stream?.getTracks().forEach(t => t.stop());
  c.context?.close();
  $('stage').classList.remove('live');
  $('meter').hidden = $('stop').hidden = true;
  $('record').hidden = false;
}

function stop(c) {
  if (c !== capture || c.stopping) return;
  c.stopping = true;
  $('status').textContent = 'Saving…';
  if (c.recorder?.state === 'recording') c.recorder.stop();
  release(c);
}

async function finish(c) {
  stop(c);
  await c.pending;
  try {
    if (c.failed) throw new Error();
    await api(c.take.id + '/finish', '');
  } catch {
    error('Save interrupted. Check free space and try recovering the saved chunks.');
  }
  capture = null;
  await libraryView(c.take.id);
}

async function record() {
  lock(true);
  error();
  video.pause();
  const c = capture = {pending: Promise.resolve()};
  const previous = current?.id;
  try {
    $('status').textContent = 'Choose a window or tab…';
    c.screen = await navigator.mediaDevices.getDisplayMedia({
      video: {frameRate: {ideal: 15, max: 15}, width: {max: 1920}, height: {max: 1080}},
      audio: false, selfBrowserSurface: 'exclude', surfaceSwitching: 'exclude'
    });
    const [screen] = c.screen.getVideoTracks();
    screen.onended = () => stop(c);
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
    reset(null);
    $('welcome').hidden = true;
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
    c.take = await api('new', '');
    if (c.stopping) throw new Error();
    current = c.take;
    listMarks();
    recorder.ondataavailable = e => { if (e.data.size) enqueue(c, 'chunk', e.data); };
    recorder.onstop = () => finish(c);
    recorder.onerror = () => { error('Capture ended unexpectedly. Check the saved recording.'); stop(c); };
    c.start = performance.now();
    recorder.start(1000);
    tick();
    $('stage').classList.add('live');
    $('record').hidden = true;
    $('stop').hidden = $('meter').hidden = false;
    $('status').textContent = 'Recording · Mic';
    $('hint').textContent = 'Click the picture to mark what you mean.';
  } catch {
    release(c);
    capture = null;
    await libraryView(previous);
    error('Recording did not start. Use Chrome, choose a source and allow microphone access.');
  }
}

$('record').onclick = record;
$('stop').onclick = () => stop(capture);
library.onchange = () => { error(); libraryView(library.value); };
$('folder').onclick = () => api(current.id + '/open', '').catch(() => error('Cannot open folder.'));
for (const [id, action] of [['export', 'export'], ['recover', 'finish']]) {
  $(id).onclick = async () => {
    error();
    lock(true);
    $('status').textContent = id === 'export' ? 'Transcribing locally…' : 'Recovering…';
    try {
      await api(current.id + '/' + action, '');
    } catch {
      error(id === 'export' ? 'Export failed. Check FFmpeg, Whisper and available space.' :
        'Cannot recover this recording. It may be too short or missing media.');
    }
    await libraryView(current.id);
  };
}
window.onbeforeunload = e => { if (capture) e.preventDefault(); };
window.addEventListener('pagehide', () => { if (capture) stop(capture); });
libraryView();
