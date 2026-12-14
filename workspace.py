"""One explicit recorder move on niri. Never use a focus-relative action."""
import json
import os
import re
import socket
import time
from contextlib import contextmanager


@contextmanager
def connection():
    with socket.socket(socket.AF_UNIX) as ipc:
        ipc.settimeout(.5)
        ipc.connect(os.environ["NIRI_SOCKET"])
        with ipc.makefile("rb") as replies:
            def request(query):
                ipc.sendall(json.dumps(query).encode() + b"\n")
                result = json.loads(replies.readline())["Ok"]
                return result[query] if isinstance(query, str) else result
            yield request


def compatible(request):
    # Older compositors can ignore unknown action fields, including focus.
    version = request("Version").split(".")
    return tuple(map(int, version[:2])) >= (26, 4)


def supported():
    if not os.environ.get("NIRI_SOCKET"):
        return False
    try:
        with connection() as request:
            return compatible(request)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return False


def move(request, marker):
    # Chrome publishes the new title asynchronously. Keep identity checks and
    # the action on one connection so IDs cannot cross compositor restarts.
    for attempt in range(8):
        if attempt:
            time.sleep(.04)
        windows = request("Windows")
        matches = [w for w in windows if w["title"] == "Pointtake " + marker]
        if matches:
            break
    if len(matches) != 1:
        return "Could not identify Pointtake. Focus its app window and try again."
    recorder = matches[0]
    if (type(recorder["id"]) is not int or not recorder["is_focused"] or
            not (recorder["app_id"] or "").startswith("chrome-127.0.0.1__-")):
        return "Focus the Pointtake Chrome app window and try again."
    spaces = request("Workspaces")
    source = next(s for s in spaces if s["id"] == recorder["workspace_id"] and s["is_focused"])
    others = [w for w in windows if w["workspace_id"] == source["id"] and w != recorder]
    if not others:
        return "The recorder already has its own workspace."
    column = recorder["layout"]["pos_in_scrolling_layout"]
    if column and any((w["layout"]["pos_in_scrolling_layout"] or [None])[0] == column[0]
                      for w in others):
        return "Moving would resize a stacked window. Keep the recorder here."
    occupied = {w["workspace_id"] for w in windows}
    target = next((s for s in spaces if source["output"] and s["output"] == source["output"] and
                   not s["is_active"] and s["name"] is None and
                   s["active_window_id"] is None and s["id"] not in occupied), None)
    if not target or type(target["id"]) is not int:
        return "No spare workspace on this display. Keep recording here."
    if request("FocusedWindow") != recorder:
        return "Focus Pointtake and try again."
    request({"Action": {"MoveWindowToWorkspace": {
        "window_id": recorder["id"], "reference": {"Id": target["id"]}, "focus": False
    }}})
    if not any(w["id"] == recorder["id"] and w["workspace_id"] == target["id"]
               for w in request("Windows")):
        return "Move unconfirmed. Check the niri overview."
    return ""


def move_aside(marker):
    if not re.fullmatch(r"[0-9a-f]{32}", marker):
        return "Move unavailable. Keep recording here."
    try:
        with connection() as request:
            if compatible(request):
                return move(request, marker)
            return "Move requires niri 26.04 or later."
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, StopIteration):
        return "Could not verify the move. Check the niri overview."
