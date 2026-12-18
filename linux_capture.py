"""One portal-approved Wayland stream. Run with the system Python for PyGObject."""
import ctypes as C
import glob
import json
import os
import secrets
import sys
import time

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
gi.require_version("GstAllocators", "1.0")
from gi.repository import Gio, GLib, Gst, GstVideo, GstAllocators

PORTAL = "org.freedesktop.portal.Desktop"
OBJECT = "/org/freedesktop/portal/desktop"
CAST = "org.freedesktop.portal.ScreenCast"
V = GLib.Variant


def send(**packet):
    print(json.dumps(packet), flush=True)


class Portal:
    """Listen before requesting. A cancellation can arrive before the method returns."""

    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.session = None
        self.closed = False
        self.loop = GLib.MainLoop()

    def request(self, method, signature, *args, **options):
        token = "pt" + secrets.token_hex(16)
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        path = f"{OBJECT}/request/{sender}/{token}"
        replies = []

        def response(bus, name, obj, interface, signal, params):
            replies.append(params.unpack())
            self.loop.quit()

        sub = self.bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Request", "Response",
                                        path, None, Gio.DBusSignalFlags.NONE, response)
        try:
            options["handle_token"] = V("s", token)
            self.bus.call_sync(PORTAL, OBJECT, CAST, method, V(signature, (*args, options)),
                               None, Gio.DBusCallFlags.NONE, 10000)
            self.loop.run()
        finally:
            self.bus.signal_unsubscribe(sub)
        if self.closed or not replies or replies[0][0] == 1:
            raise InterruptedError
        if replies[0][0]:
            raise RuntimeError("The desktop refused screen sharing.")
        return replies[0][1]

    def capabilities(self):
        props, = self.bus.call_sync(PORTAL, OBJECT, "org.freedesktop.DBus.Properties", "GetAll",
                                    V("(s)", (CAST,)), None, Gio.DBusCallFlags.NONE, 4000).unpack()
        return props.get("AvailableCursorModes", 0), props.get("AvailableSourceTypes", 0)

    def select(self, surface):
        modes, types = self.capabilities()
        if not modes & 4:
            raise RuntimeError("The screen sharing portal has no pointer metadata. Try Chrome capture.")
        if not types & (2 if surface == "window" else 1):
            raise RuntimeError("The screen sharing portal does not support this source.")
        self.session = self.request("CreateSession", "(a{sv})",
                                    session_handle_token=V("s", "pt" + secrets.token_hex(16)))["session_handle"]
        self.bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Session", "Closed", self.session,
                                  None, Gio.DBusSignalFlags.NONE, lambda *_: self.stop())
        self.request("SelectSources", "(oa{sv})", self.session, types=V("u", 2 if surface == "window" else 1),
                     multiple=V("b", False), cursor_mode=V("u", 4))
        (node, props), = self.request("Start", "(osa{sv})", self.session, "")["streams"]
        result, fds = self.bus.call_with_unix_fd_list_sync(
            PORTAL, OBJECT, CAST, "OpenPipeWireRemote", V("(oa{sv})", (self.session, {})),
            None, Gio.DBusCallFlags.NONE, 4000, None)
        return fds.get(result.unpack()[0]), node, props.get("pipewire-serial")

    def stop(self):
        self.closed = True
        self.loop.quit()
        return False

    def close(self):
        if self.session:
            try:
                self.bus.call_sync(PORTAL, self.session, "org.freedesktop.portal.Session", "Close",
                                   None, None, Gio.DBusCallFlags.NONE, 1000)
            except GLib.Error:
                pass  # The compositor can end the session first.


class Pixels:
    """Map a 32-bit DMA buffer through its driver, respecting the real row pitch.

    niri can report a one-byte chunk for an entire GPU texture. Reading that
    size or mmap'ing tiled memory directly doesn't yield the displayed pixels.
    """
    def __init__(self):
        gbm = C.CDLL("libgbm.so.1")
        uint, ptr = C.c_uint, C.c_void_p

        def method(name, result, *args):
            fn = getattr(gbm, "gbm_" + name)
            fn.restype, fn.argtypes = result, args
            return fn

        self.create = method("create_device", ptr, C.c_int)
        self.release = method("device_destroy", None, ptr)
        self.load = method("bo_import", ptr, ptr, uint, ptr, uint)
        self.map = method("bo_map", ptr, ptr, uint, uint, uint, uint, uint, C.POINTER(uint), C.POINTER(ptr))
        self.unmap = method("bo_unmap", None, ptr, ptr)
        self.free = method("bo_destroy", None, ptr)
        self.devices = []

    def open(self):
        for path in sorted(glob.glob("/dev/dri/renderD*")):
            try:
                fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
            except OSError:
                continue
            device = self.create(fd)
            if device:
                self.devices.append((device, fd))
            else:
                os.close(fd)

    def close(self):
        for device, fd in self.devices:
            self.release(device)
            os.close(fd)
        self.devices.clear()

    def read(self, buf, w, h):
        meta = GstVideo.buffer_get_video_meta(buf)
        if not (meta and meta.n_planes == 1 and buf.n_memory() == 1
                and 0 < w <= 16384 and 0 < h <= 16384 and meta.stride[0] >= w * 4):
            raise ValueError("Invalid picture layout")
        mem = buf.peek_memory(0)
        if not GstAllocators.is_dmabuf_memory(mem):
            if buf.get_size() < h * meta.stride[0]:
                raise ValueError("Incomplete frame")
            if meta.stride[0] == w * 4:
                return buf.extract_dup(0, w * h * 4)
            return b"".join(buf.extract_dup(y * meta.stride[0], w * 4) for y in range(h))

        if not self.devices:
            self.open()
        fd = GstAllocators.dmabuf_memory_get_fd(mem)
        # GBM_BO_IMPORT_FD, GBM_BO_USE_RENDERING, GBM_BO_TRANSFER_READ.
        data = (C.c_uint * 5)(fd, w, h, meta.stride[0], int.from_bytes(b"XR24", "little"))
        for device, _ in self.devices:
            bo = self.load(device, 0x5503, C.byref(data), 4)
            if not bo:
                continue
            try:
                pitch, opaque = C.c_uint(), C.c_void_p()
                addr = self.map(bo, 0, 0, w, h, 1, C.byref(pitch), C.byref(opaque))
                if not addr or addr == C.c_void_p(-1).value:
                    continue
                try:
                    if pitch.value == w * 4:
                        return C.string_at(addr, w * h * 4)
                    if pitch.value >= w * 4:
                        return b"".join(C.string_at(addr + y * pitch.value, w * 4) for y in range(h))
                finally:
                    self.unmap(bo, opaque)
            finally:
                self.free(bo)
        raise RuntimeError("The GPU could not read this stream. Try Chrome capture.")


def capture(fd, node, serial, portal):
    # Keep one sample. Both the pointer and the frame come from this same
    # buffer, including on a static screen with no recent pixel damage.
    target = f"target-object={int(serial)}" if serial else f"path={int(node)}"
    source = Gst.parse_launch(
        f"pipewiresrc fd={fd} {target} ! "
        "video/x-raw(memory:DMABuf),format=(string){BGRx,BGRA};video/x-raw,format=(string){BGRx,BGRA} ! "
        "appsink name=sink sync=false max-buffers=1 drop=true enable-last-sample=false")
    sink = source.get_by_name("sink")
    pixels = Pixels()
    writer = pending = None
    last = None
    next_frame = 0
    last_cursor = None
    last_write = 0
    peak = 0
    failure = None
    start = time.monotonic()

    def bus_handler(bus, msg):
        nonlocal failure, peak
        if msg.type == Gst.MessageType.ERROR:
            print(msg.parse_error(), file=sys.stderr)
            failure = "Could not capture video and microphone. Check the source and default microphone."
            portal.stop()
        elif msg.type == Gst.MessageType.EOS:
            portal.stop()
        elif msg.type == Gst.MessageType.ELEMENT:
            detail = msg.get_structure()
            if detail and detail.has_name("level"):
                peak = min(1, 10 ** (detail.get_value("peak")[0] / 20) * 2)

    def play(pipe):
        pipe.get_bus().add_signal_watch()
        pipe.get_bus().connect("message", bus_handler)
        if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("Cannot start the microphone or screen recording.")

    def observe(ms, w, h, point):
        nonlocal last_cursor, last_write
        cursor = [w, h, point]
        if cursor != last_cursor or ms - last_write >= 250:
            send(ms=ms, size=[w, h], cursor=point, level=round(peak, 3))
            last_cursor, last_write = cursor, ms

    def encode():
        nonlocal writer, pending, last, next_frame, start
        sample = sink.emit("try-pull-sample", 0)
        if sample:
            caps = sample.get_caps().get_structure(0)
            w, h = caps.get_value("width"), caps.get_value("height")
            buf = sample.get_buffer()
            roi = GstVideo.buffer_get_video_region_of_interest_meta_id(buf, 0)
            point = None
            # niri uses an invisible, transparent cursor at 0,0 when outside.
            if (roi and GLib.quark_to_string(roi.roi_type) == "cursor"
                    and (roi.x or roi.y) and roi.x < w and roi.y < h):
                point = [roi.x, roi.y]
            pending = (w, h, point, buf)
        now = time.monotonic()
        if now < next_frame:
            # Cursor metadata may change every compositor refresh. Forward it
            # promptly, without mapping or encoding the texture at that rate.
            # Commit a new geometry only when its picture is actually encoded.
            if sample and last[:2] == (w, h):
                observe(round((now - start) * 1000), w, h, point)
            return
        if pending:
            w, h, point, buf = pending
            last = (w, h, point, pixels.read(buf, w, h))
            pending = None
        if last is None:
            if now - start > 10:
                raise RuntimeError("The selected source isn't sending pictures.")
            return
        w, h, point, data = last
        if not writer:
            scale = min(1, 1920 / w, 1080 / h)
            width, height = (max(2, round(v * scale / 2) * 2) for v in (w, h))
            writer = Gst.parse_launch(
                "appsrc name=frames is-live=true format=time max-buffers=2 max-bytes=0 "
                "leaky-type=downstream block=false ! "
                "videoconvertscale add-borders=true ! "
                f"video/x-raw,format=I420,width={width},height={height},pixel-aspect-ratio=1/1 ! "
                "vp8enc deadline=1 cpu-used=6 threads=4 target-bitrate=1200000 "
                "keyframe-max-dist=45 static-threshold=100 ! queue ! mux. "
                "pulsesrc provide-clock=false ! audioconvert ! audioresample ! "
                "audio/x-raw,channels=1,rate=48000 ! level interval=200000000 ! "
                "opusenc bitrate=48000 ! queue ! mux. "
                "webmmux name=mux streamable=true writing-app=Pointtake ! filesink location=stream.part")
            writer.use_clock(Gst.SystemClock.obtain())
            play(writer)
            start = time.monotonic()
            send(frame=[width, height], node=node, started=round(time.time() * 1000))
        now = time.monotonic()
        next_frame = max(next_frame + 1 / 15, now + 1 / 30) if next_frame else now + 1 / 15
        ms = round((now - start) * 1000)
        observe(ms, w, h, point)
        raw = Gst.Buffer.new_wrapped(data)
        raw.pts = ms * Gst.MSECOND
        raw.duration = Gst.SECOND // 15
        frames = writer.get_by_name("frames")
        video_caps = Gst.Caps.from_string(
            f"video/x-raw,format=BGRx,width={w},height={h},framerate=15/1,pixel-aspect-ratio=1/1")
        if frames.emit("push-sample", Gst.Sample.new(raw, video_caps, None, None)) != Gst.FlowReturn.OK:
            raise RuntimeError("Could not encode the frame.")

    def step():
        nonlocal failure
        try:
            encode()
        except Exception as exc:
            failure = str(exc)
            return portal.stop()
        return True

    try:
        play(source)
        timer = GLib.timeout_add(8, step)
        portal.loop.run()
        if not failure:
            GLib.source_remove(timer)
    finally:
        pending = None
        source.set_state(Gst.State.NULL)
        pixels.close()
        if writer:
            # Close the live inputs before flushing the muxer. No camera or
            # microphone survives a disconnect from the parent.
            bus = writer.get_bus()
            bus.remove_signal_watch()
            writer.send_event(Gst.Event.new_eos())
            msg = bus.timed_pop_filtered(5 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            writer.set_state(Gst.State.NULL)
            if not msg or msg.type != Gst.MessageType.EOS:
                failure = failure or "The recorder stopped before saving finished."
    if failure:
        raise RuntimeError(failure)


def main():
    Gst.init(None)
    if sys.argv[1:] == ["--check"]:
        Pixels()
        required = ("pipewiresrc", "appsink", "appsrc", "pulsesrc", "videoconvertscale",
                    "audioconvert", "audioresample", "vp8enc", "opusenc", "level", "webmmux")
        if Gst.version()[:2] < (1, 20) or not all(Gst.ElementFactory.find(f) for f in required):
            return 1
        try:
            modes, types = Portal().capabilities()
        except GLib.Error:
            return 3
        if modes == types == 0:
            return 2
        return 0 if modes & 4 and types & 3 else 3
    portal = Portal()
    GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP, lambda *_: portal.stop())
    try:
        capture(*portal.select(sys.argv[1]), portal)
        return 0
    except InterruptedError:
        send(cancelled=True)
        return 0
    except (GLib.Error, OSError, ValueError, RuntimeError) as exc:
        send(error=str(exc) if isinstance(exc, RuntimeError) else "Cannot start the desktop recorder.")
        return 1
    finally:
        portal.close()


if __name__ == "__main__":
    sys.exit(main())
