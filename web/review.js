'use strict';

let cursorTrack = [], frameTimes = [], sampler, pendingInk;
const scrub = $('scrub');

function resetReview() {
  video.onloadedmetadata = null;
  $('review').hidden = $('playhead').hidden = $('trackOption').hidden = true;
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
      event.ctrlKey || event.altKey || event.metaKey || event.target.matches('input, select, textarea')) return;
  if (event.key === ',' || event.key === '.') {
    event.preventDefault();
    stepFrame(event.key === ',' ? -1 : 1);
  }
});

async function openReview(take) {
  const id = take.id;
  const setup = () => {
    if (id !== current?.id || !Number.isFinite(video.duration)) return;
    video.onloadedmetadata = null;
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
    $('trackOption').hidden = !samples.some(p => p.length === 3);
    refresh();
  }).catch(() => error('The pointer track is unavailable. Video and marks are intact.'));
  try {
    const times = await api(id + '/frames');
    if (id !== current?.id) return;
    frameTimes = times;
    $('steps').hidden = times.length < 2;
  } catch {
    // Playback and time-based seeking still work without an index.
  }
}

function updateReview(ms) {
  scrub.value = Math.round(ms);
  scrub.setAttribute('aria-valuetext', time(ms));
  $('moment').textContent = time(ms) + ' / ' + time(+scrub.max);
  const dot = $('playhead');
  dot.hidden = true;
  if (!$('showTrack').checked || pendingInk || !cursorTrack.length) return;
  const pos = cursorTrack[indexAt(cursorTrack, ms, p => p[0])];
  if (pos?.length !== 3) return;
  const {w, h, left, top} = picture(video);
  dot.style.left = (left + pos[1] * w) + 'px';
  dot.style.top = (top + pos[2] * h) + 'px';
  dot.hidden = false;
}

scrub.oninput = () => { jump(+scrub.value); };
$('showTrack').onchange = refresh;

function endInk() {
  if (!pendingInk) return;
  pendingInk.close();
  pendingInk = null;
  $('ink').hidden = true;
  video.controls = true;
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
  video.controls = false;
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
