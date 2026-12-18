"""Coordinates always refer to the encoded picture, including any padding."""
import bisect
import json
import math
from collections import deque


def coordinate(value):
    return type(value) in (float, int) and 0 <= value <= 1


def valid(mark):
    if (not isinstance(mark, dict) or type(mark.get("ms")) is not int
            or not 0 <= mark["ms"] < 2**53):
        return False
    if set(mark) == {"ms"} or mark == {"ms": mark["ms"], "kind": "frame"}:
        return True
    if set(mark) not in ({"ms", "x", "y"}, {"ms", "x", "y", "strokes"}):
        return False
    if not coordinate(mark["x"]) or not coordinate(mark["y"]):
        return False
    if "strokes" not in mark:
        return True
    strokes = mark["strokes"]
    if not isinstance(strokes, list) or not 1 <= len(strokes) <= 64:
        return False
    count = elapsed = 0
    for line in strokes:
        if not isinstance(line, list) or not 1 <= len(line) <= 4096 - count:
            return False
        for p in line:
            if (not isinstance(p, list) or len(p) != 3 or not coordinate(p[0]) or not coordinate(p[1])
                    or type(p[2]) is not int or not elapsed <= p[2] <= 120000):
                return False
            elapsed = p[2]
            count += 1
    return count >= 2 and strokes[0][0] == [mark["x"], mark["y"], 0]


def fit(source, frame):
    """The same centered, aspect-preserving placement as videoconvertscale."""
    w, h = source
    width, height = frame
    scale = min(width / w, height / h)
    w, h = round(w * scale), round(h * scale)
    return ((width - w) // 2, (height - h) // 2, w, h)


def project(x, y, source, frame):
    left, top, w, h = fit(source, frame)
    return (round((left + w * x) / frame[0], 6), round((top + h * y) / frame[1], 6))


def transform(mark, source, frame):
    """Move a complete gesture from source coordinates to recording coordinates."""
    if "x" not in mark:
        return dict(mark, kind="frame")
    x, y = project(mark["x"], mark["y"], source, frame)
    result = dict(mark, x=x, y=y)
    if "strokes" in mark:
        result["strokes"] = [[[*project(u, v, source, frame), ms] for u, v, ms in path]
                             for path in mark["strokes"]]
    return result


class Track:
    """Keep recent source geometry for gestures. Persist only changes of position."""

    def __init__(self, path, frame):
        self.path, self.frame = path, frame
        self.recent = deque()
        self.previous = False
        self.visible = None

    def append(self, ms, size, point):
        if self.recent and ms < self.recent[-1][0]:
            return
        if point and not (0 <= point[0] < size[0] and 0 <= point[1] < size[1]):
            point = None
        self.recent.append((ms, size, point))
        while len(self.recent) > 1 and self.recent[1][0] < ms - 125000:
            self.recent.popleft()
        if point:
            self.visible = self.recent[-1]
        pos = project(point[0] / size[0], point[1] / size[1], size, self.frame) if point else None
        if self.previous != pos:
            with self.path.open("a") as out:
                out.write(json.dumps([ms, *pos] if pos else [ms], separators=(",", ":")) + "\n")
            self.previous = pos

    def at(self, ms):
        return next((s for s in reversed(self.recent) if s[0] <= ms), None)

    def hover(self, ms):
        sample = self.at(ms)
        if not sample or not sample[2] or ms - sample[0] > 750:
            return None
        _, size, p = sample
        x, y = project(p[0] / size[0], p[1] / size[1], size, self.frame)
        return {"ms": ms, "x": x, "y": y}


def valid_sample(entry):
    return (isinstance(entry, list) and len(entry) in (1, 3) and type(entry[0]) is int
            and 0 <= entry[0] < 2**53 and all(map(coordinate, entry[1:])))


def append_track(folder, samples):
    path = folder / "pointer.jsonl"
    if (path.is_symlink() or not isinstance(samples, list) or not 1 <= len(samples) <= 1024
            or not all(map(valid_sample, samples))):
        raise ValueError
    with path.open("a") as out:
        for entry in samples:
            out.write(json.dumps(entry, separators=(",", ":")) + "\n")


def read_track(folder):
    path = folder / "pointer.jsonl"
    if not path.is_file() or path.is_symlink():
        return []
    samples = []
    with path.open() as stream:
        for line in stream:
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # An interrupted recording can end with an incomplete line.
            if valid_sample(entry) and (not samples or entry[0] >= samples[-1][0]):
                samples.append(entry)
    return samples


def pointer_at(track, ms):
    i = bisect.bisect_right(track, ms, key=lambda p: p[0])
    if i and len(track[i - 1]) == 3:
        return track[i - 1][1:]


def draw(pixels, width, height, marks):
    """Stroke clipped, round-capped lines on RGB24 pixels. No font or GUI needed."""
    def stamp(x, y, r, color):
        x, y = round(x), round(y)
        for dy in range(-r, r + 1):
            if 0 <= y + dy < height:
                dx = math.isqrt(r*r - dy*dy)
                left, right = max(0, x - dx), min(width, x + dx + 1)
                if left >= right:
                    continue
                pos = ((y + dy) * width + left) * 3
                pixels[pos:pos + (right - left) * 3] = color * (right - left)

    def stroke(points, radius, color):
        px, py = points[0]
        stamp(px, py, radius, color)
        for x, y in points[1:]:
            n = max(1, math.ceil(max(abs(x - px), abs(y - py)) / max(1, radius / 2)))
            for i in range(1, n + 1):
                stamp(px + (x - px) * i / n, py + (y - py) * i / n, radius, color)
            px, py = x, y

    for mark in marks:
        if "x" not in mark:
            continue
        if "strokes" in mark:
            lines = [[(x * width, y * height) for x, y, _ in line] for line in mark["strokes"]]
        else:
            x, y = mark["x"] * width, mark["y"] * height
            radius = max(10, min(22, min(width, height) * .045))
            lines = [[(x + radius * math.cos(i * math.pi / 32), y + radius * math.sin(i * math.pi / 32))
                      for i in range(65)]]
        pen = max(2, round(min(width, height) / 370))
        for radius, color in [(pen + 2, b"\x10\x19\x1c"), (pen, b"\xff\xca\x28")]:
            for line in lines:
                stroke(line, radius, color)
