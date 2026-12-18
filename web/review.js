'use strict';

let cursorTrack = [], frameTimes = [], sampler, pendingInk;
const scrub = $('scrub');
const still = $('still');
const layers = $('layers');
let lastLayer = 'all';
let observer, decoded, verifyTimer;

function updateLayers() {
  const marks = current.marks.some(m => m.x !== undefined);
  const pointer = cursorTrack.some(p => p.length === 3);
  layers.hidden = !marks && !pointer;
  layers.options[0].text = marks && pointer ? 'All overlays' : marks ? 'With marks' : 'With pointer';
  layers.options[1].hidden = !marks || !pointer;
}

function showAnnotations() {
  if (layers.value === 'original') {
    layers.value = lastLayer;
    layers.onchange();
  }
}

layers.onchange = () => {
  if (layers.value !== 'original') lastLayer = layers.value;
  $('overlay').hidden = layers.value === 'original';
  refresh();
};

const player = $('player');
const expand = $('expand');
expand.hidden = !document.fullscreenEnabled;
expand.onclick = async () => {
  if (capture || pendingInk || !current?.ready) return;
  try {
    if (document.fullscreenElement === player) await document.exitFullscreen();
    else await player.requestFullscreen();
  } catch {
    error('This window cannot open full screen.');
  }
};
document.addEventListener('fullscreenchange', () => {
  const full = document.fullscreenElement === player;
  const label = full ? 'Exit full screen' : 'Full screen';
  expand.setAttribute('aria-label', label);
  expand.title = label + ' (F)';
  expand.querySelector('path').setAttribute('d', full ? 'M10 4v6H4m16 0h-6V4m0 16v-6h6M4 14h6v6' :
    'M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6');
  refresh();
});

function clearStill() {
  clearTimeout(verifyTimer);
  still.onload = null;
  still.hidden = true;
  still.removeAttribute('src');
}

function verifyPausedFrame() {
  // With variable frame rates Chrome sometimes holds an older picture on
  // seek. Decode the exact presentation timestamp locally if that happens.
  // Only for paused replay. Never fetch, show or store a live screen image.
  if (!video.paused || video.seeking || capture || !current?.ready || !frameTimes.length) return;
  const pts = frameTimes[Math.max(0, indexAt(frameTimes, Math.round(video.currentTime * 1000)))];
  clearTimeout(verifyTimer);
  verifyTimer = setTimeout(() => {
    if (decoded === pts || video.seeking || !video.paused || pendingInk || !current?.ready) return;
    still.onload = () => {
      if (!video.paused || video.seeking || pendingInk) return;
      still.hidden = false;
      refresh();
    };
    still.src = base + current.id + '/still/' + pts;
  }, 75);
}

function playPause() {
  if (pendingInk || !current?.ready || capture) return;
  if (video.paused) video.play().catch(() => error('Could not play the recording. Try the original file.'));
  else video.pause();
}

function transport() {
  const playing = !video.paused;
  $('play').setAttribute('aria-label', playing ? 'Pause' : 'Play');
  $('play').querySelector('path').setAttribute('d', playing ? 'M6 4h4v16H6zM15 4h4v16h-4z' : 'M7 4v16l13-8z');
  $('sound').setAttribute('aria-label', video.muted ? 'Unmute' : 'Mute');
  $('sound').querySelector('path').setAttribute('d', 'M4 9h4l5-5v16l-5-5H4z' +
    (video.muted ? 'M17 9l5 6M22 9l-5 6' : 'M17 8q4 4 0 8M20 5q6 7 0 14'));
}

$('play').onclick = video.onclick = still.onclick = playPause;
$('sound').onclick = () => { video.muted = !video.muted; };
$('speed').onchange = () => { video.playbackRate = +$('speed').value; };
video.addEventListener('play', () => { selectedMark = null; clearStill(); transport(); });
video.addEventListener('pause', () => { transport(); refresh(); verifyPausedFrame(); });
video.addEventListener('volumechange', transport);
video.addEventListener('seeking', clearStill);
video.addEventListener('seeked', verifyPausedFrame);

function resetReview() {
  if (document.fullscreenElement === player) document.exitFullscreen().catch(() => {});
  lastLayer = layers.value = 'all';
  $('overlay').hidden = false;
  clearStill();
  hideChanges();
  $('findChanges').hidden = true;
  decoded = undefined;
  if (observer !== undefined) video.cancelVideoFrameCallback(observer);
  observer = undefined;
  video.onloadedmetadata = null;
  $('review').hidden = $('playhead').hidden = layers.hidden = true;
  $('ticks').replaceChildren();
  $('thumbnails').replaceChildren();
  cursorTrack = [];
  frameTimes = [];
  $('steps').hidden = true;
  if (sampler) {
    sampler.onloadedmetadata = sampler.onseeked = null;
    sampler.removeAttribute('src');
    sampler.load();
    sampler = null;
  }
}

function markTicks() {
  updateLayers();
  $('ticks').replaceChildren();
  for (const mark of current.marks) {
    const tick = document.createElement('i');
    tick.style.left = Math.min(100, 100 * mark.ms / scrub.max) + '%';
    $('ticks').append(tick);
  }
}

function indexAt(times, ms, read = t => t) {
  let lo = 0, hi = times.length;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (read(times[mid]) <= ms) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}

function seekTime(ms) {
  // A decoder may keep the preceding frame through its nominal duration.
  // Seek just inside the same presentation interval FFmpeg uses for export,
  // never across the next frame. Leave the actual gesture time untouched.
  const i = indexAt(frameTimes, ms);
  if (i <= 0) return ms;
  const start = frameTimes[i], end = frameTimes[i + 1] ?? video.duration * 1000;
  return Math.max(ms, Math.min(start + 5, (start + end) / 2));
}

function stepFrame(direction) {
  if (capture || !current?.ready || !frameTimes.length) return;
  const i = indexAt(frameTimes, Math.round(video.currentTime * 1000));
  jump(frameTimes[Math.max(0, Math.min(frameTimes.length - 1, i + direction))]);
}

$('backFrame').onclick = () => stepFrame(-1);
$('nextFrame').onclick = () => stepFrame(1);
window.addEventListener('keydown', event => {
  if (capture || pendingInk || !current?.ready || document.querySelector('dialog[open]') ||
      event.ctrlKey || event.altKey || event.metaKey || event.target.matches('input:not(#scrub), select, textarea')) return;
  if (event.repeat && ['f', 'o'].includes(event.key)) return;
  if (event.key === 'f' && !expand.hidden) {
    event.preventDefault();
    expand.click();
  } else if (event.key === 'o' && !layers.hidden) {
    event.preventDefault();
    layers.value = layers.value === 'original' ? lastLayer : 'original';
    layers.onchange();
  } else if (event.key === ',' || event.key === '.') {
    event.preventDefault();
    stepFrame(event.key === ',' ? -1 : 1);
  } else if (event.key === ' ' && !event.target.closest('button, summary')) {
    event.preventDefault();
    playPause();
  }
});

async function openReview(take) {
  const id = take.id;
  transport();
  if (video.requestVideoFrameCallback) {
    const presented = (_, frame) => {
      if (current?.id !== id) return;
      decoded = Math.round(frame.mediaTime * 1000);
      observer = video.requestVideoFrameCallback(presented);
    };
    observer = video.requestVideoFrameCallback(presented);
  }
  const setup = () => {
    if (id !== current?.id || !Number.isFinite(video.duration)) return;
    video.onloadedmetadata = null;
    video.playbackRate = +$('speed').value;
    scrub.max = Math.max(1, Math.floor(video.duration * 1000));
    $('review').hidden = false;
    markTicks();
    updateReview(video.currentTime * 1000);
    // Seek a separate muted decoder. Sampling never changes the user's place.
    const film = sampler = document.createElement('video');
    film.muted = true;
    film.preload = 'metadata';
    const count = Math.min(12, Math.max(3, Math.ceil(video.duration / 3)));
    let index = 0;
    const next = () => { film.currentTime = (index + .5) * video.duration / count; };
    film.onloadedmetadata = next;
    film.onseeked = () => {
      if (sampler !== film) return;
      const image = document.createElement('canvas');
      image.width = Math.max(1, Math.round(100 * film.videoWidth / film.videoHeight));
      image.height = 100;
      image.getContext('2d').drawImage(film, 0, 0, image.width, image.height);
      $('thumbnails').append(image);
      if (++index < count) next();
      else {
        film.removeAttribute('src');
        film.load();
        sampler = null;
      }
    };
    film.src = video.src;
  };
  video.onloadedmetadata = setup;
  if (video.readyState >= 1) setup();
  if (take.pointer) api(id + '/pointer').then(samples => {
    if (id !== current?.id) return;
    cursorTrack = samples;
    updateLayers();
    refresh();
  }).catch(() => error('The pointer track is unavailable. Video and marks are intact.'));
  try {
    const times = await api(id + '/frames');
    if (id !== current?.id) return;
    frameTimes = times;
    $('steps').hidden = times.length < 2;
    $('findChanges').hidden = times.length < 2;
    verifyPausedFrame();
  } catch {
    // Playback and time-based seeking still work without an index.
  }
}

// A spoken reaction often follows a fleeting dialog. Search only on
// request and don't create new files or marks as a side effect of looking.
const changes = $('changes'), findChanges = $('findChanges');
let scan;

function hideChanges() {
  scan = null;
  changes.hidden = true;
  $('changeList').replaceChildren();
  $('marks').hidden = false;
  marksHeading();
  findChanges.textContent = 'Find changes';
  findChanges.setAttribute('aria-expanded', 'false');
}

function changeButton(take, {ms, frame_ms, change}) {
  const button = document.createElement('button');
  const canvas = document.createElement('canvas');
  button.append(canvas, time(ms));
  button.title = (change ? 'Changed area' : 'Other view') + ' at ' + time(ms);
  button.onclick = () => jump(ms);
  $('changeList').append(button);
  const image = new Image();
  image.onerror = () => canvas.remove();
  image.onload = () => {
    if (!button.isConnected) return;
    const w = image.naturalWidth, h = image.naturalHeight;
    let x = 0, y = 0, width = w, height = h;
    if (change) {
      // Show a detail when a small part changed. Clicking always opens
      // the original frame with its full surroundings.
      const [[x0, y0], [x1, y1]] = change;
      width = Math.min(w, Math.max(Math.min(w / 2, 480), w * (x1 - x0) + 80));
      height = Math.min(h, Math.max(Math.min(h / 2, 270), h * (y1 - y0) + 80));
      x = Math.max(0, Math.min(w - width, (w * (x0 + x1) - width) / 2));
      y = Math.max(0, Math.min(h - height, (h * (y0 + y1) - height) / 2));
    }
    const scale = Math.min(360 / width, 204 / height);
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    canvas.getContext('2d').drawImage(image, x, y, width, height, 0, 0, canvas.width, canvas.height);
  };
  image.src = base + take.id + '/still/' + frame_ms;
}

findChanges.onclick = async () => {
  if (!changes.hidden) return hideChanges();
  if (capture || !current?.ready || pendingInk) return;
  video.pause();
  const at = Math.round(video.currentTime * 1000);
  const request = scan = {at};
  const status = $('changeStatus');
  changes.hidden = false;
  $('marks').hidden = true;
  $('heading').textContent = 'Near ' + time(at);
  status.textContent = 'Looking for changes…';
  findChanges.textContent = 'Show marks';
  findChanges.setAttribute('aria-expanded', 'true');
  try {
    const frames = await api(current.id + '/changes/' + at);
    if (request !== scan) return;
    status.textContent = frames.length ? 'Other views within 4 seconds. Select one to jump there.' :
      'No distinct views found within 4 seconds. Try stepping through the video.';
    for (const frame of frames) changeButton(current, frame);
    changes.scrollTop = 0;
  } catch {
    if (request === scan) status.textContent = 'Could not compare frames. You can still step through the video.';
  }
};

function updateReview(ms) {
  if (scan && Math.abs(ms - scan.at) > 4005) hideChanges();
  highlightSpeech(ms);
  scrub.value = Math.round(ms);
  scrub.setAttribute('aria-valuetext', time(ms));
  $('moment').textContent = time(selectedMark?.ms ?? Math.round(ms), 3) + ' / ' + time(+scrub.max, 3);
  const dot = $('playhead');
  dot.hidden = true;
  if (layers.value !== 'all' || pendingInk || !cursorTrack.length) return;
  const pos = cursorTrack[indexAt(cursorTrack, ms, p => p[0])];
  if (pos?.length !== 3) return;
  const {w, h, left, top} = picture(video);
  dot.style.left = (left + pos[1] * w) + 'px';
  dot.style.top = (top + pos[2] * h) + 'px';
  dot.hidden = false;
}

let copyTimer;
async function copyCommand(moment) {
  const take = current;
  if (!take?.ready) return;
  const seconds = ((selectedMark?.ms ?? Math.round(video.currentTime * 1000)) / 1000).toFixed(3);
  // Two gestures can share a frame. Send the exact selection the user
  // sees, while an ordinary seek continues to mean everything at that time.
  const number = selectedMark ? take.marks.indexOf(selectedMark) + 1 : 0;
  const selection = number ? ' --mark ' + number : ' --at ' + seconds;
  const clean = layers.value === 'original' ? ' --clean' : '';
  const command = 'pointtake context ' + take.id + (moment ? selection + clean : '');
  const status = $('handoff');
  clearTimeout(copyTimer);
  try {
    await navigator.clipboard.writeText(command);
    if (current !== take) return;
    const target = number ? 'mark ' + number : 'the moment at ' + time(+seconds * 1000);
    status.textContent = 'Local command copied. Paste it into your agent to inspect ' +
      (moment ? target : 'this walkthrough') + '.';
    copyTimer = setTimeout(() => { status.hidden = true; }, 5000);
  } catch {
    if (current !== take) return;
    status.textContent = 'Copy this local command manually. ';
    const code = document.createElement('code');
    code.textContent = command;
    status.append(code);
  }
  status.hidden = false;
}
$('agent').onclick = () => copyCommand(false);
$('copyMoment').onclick = () => copyCommand(true);

scrub.oninput = () => { jump(+scrub.value); };

function endInk() {
  if (!pendingInk) return;
  pendingInk.close();
  pendingInk = null;
  $('ink').hidden = true;
  $('play').disabled = layers.disabled = expand.disabled = false;
  findChanges.disabled = false;
  $('addMark').setAttribute('aria-pressed', 'false');
  $('addMark').textContent = 'Mark or draw';
  if (saved) reviewHint();
  refresh();
}

$('addMark').onclick = () => {
  if (pendingInk) return endInk();
  if (busy || capture || !current.ready || video.readyState < 2 || video.seeking) return;
  error();
  video.pause();
  showAnnotations();
  hideChanges();
  findChanges.disabled = true;
  $('play').disabled = layers.disabled = expand.disabled = true;
  const ms = Math.min(+scrub.max, Math.round(video.currentTime * 1000)), take = current;
  const canvas = $('ink');
  canvas.hidden = false;
  canvas.width = canvas.clientWidth * devicePixelRatio;
  canvas.height = canvas.clientHeight * devicePixelRatio;
  $('addMark').setAttribute('aria-pressed', 'true');
  $('addMark').textContent = 'Cancel';
  $('hint').textContent = 'Click or draw on this frame. Nearby strokes save as one drawing. Esc cancels.';
  pendingInk = collectInk(canvas, () => picture(video), async ({at, ...mark}) => {
    endInk();
    lock(true);
    try {
      current = await api(take.id + '/annotate', JSON.stringify({edit: take.edit || 0, mark: {ms, ...mark}}));
      selectedMark = null;
      listMarks();
      markTicks();
      lastPins = undefined;
      refresh();
      await loadSpeech();
    } catch {
      error('Mark could not be saved. Check whether another window edited this recording.');
    } finally { lock(false); }
  }, endInk);
  refresh();
};
window.addEventListener('keydown', event => { if (event.key === 'Escape') endInk(); });
window.addEventListener('resize', endInk);
