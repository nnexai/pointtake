# Floating controls and recovery

[Back to Pointtake](../README.md)

## Mark without switching apps

Keep the Pointtake window open. The timer on the floating bar starts with the recording. **Mark** arms the guide, **Save time** saves a cue immediately and **Stop & save** ends the recording. Use **Save time** for a moving target, a hover effect, a whole-screen comment or anything you want to position in replay.

1. Press **Mark**. Look for the yellow border around the shared window, screen or preview. There’s no area to draw.
2. Click your target inside the border as you speak. Pointtake saves the time of the press and confirms when it has written the mark. If confirmation is missing, check **Marks** before repeating.
3. To cancel, right-click anywhere. The guide also closes after 15 seconds of inactivity. If the picture changes size or you reconnect a display, press **Mark** again.

The guide intercepts the click, so your target won’t activate. It can interrupt hover effects. If Pointtake can’t determine the source’s desktop position, the guide shows the picture already coming from Chrome. This works even with the recorder’s preview hidden. The temporary preview stays in memory on this device and needs no extra recording permission or global input listener. A screen with unknown bounds gets a single snapshot to avoid repeating the picture.

## macOS

The bar floats across Spaces. Drag its background to park it wherever you like. Press **Mark** there and use the guides on your displays. The bar returns after you mark or cancel.

- **Window or tab** — Chrome gives Pointtake the picture without its desktop coordinates. Click a target in the live preview on the bar’s display. Drag the bar to another display if you’d prefer to mark there.
- **Entire screen** — Look for a yellow border on displays with the same proportions as the recording. Chrome doesn’t tell the bar which of several matching screens you chose. Click only on the one you shared. If none match, click the snapshot on the bar’s display.

When marking directly on a display, click the instructions to move them to the opposite edge. In a preview the instructions are above the picture. Click them to cancel.

### Global keyboard shortcuts

In macOS Shortcuts, create a shortcut with **Run Shell Script** for each action you want. Paste one command below and use **Add Keyboard Shortcut** in the shortcut details. You can also use a window manager that runs shell commands. Pointtake leaves key assignments to you.

| Command | Action |
| --- | --- |
| `~/.local/bin/pointtake --mark-mode` | Open the guide from another app. Click to mark or right-click to cancel without saving a cue. |
| `~/.local/bin/pointtake --mark-time` | Save the current time without opening the guide. |
| `~/.local/bin/pointtake --stop-recording` | Stop and save from another app. Wait for **Replay** before closing Pointtake. |
| `~/.local/bin/pointtake --start-recording` | Open Chrome’s picker with Entire Screen preferred. Choose any source or cancel. |

For **Start** only, open one Pointtake Chrome app window and focus it first, manually or with your shortcut tool. Allow the recorder under **System Settings → Privacy & Security → Accessibility**. The helper sends Control–Option–Shift–F20 to Chrome after checking the focused window title. If your shortcut tool takes focus, switch back to Pointtake before running the command. Chrome still requires you to approve sharing.

## niri

Install the [GTK dependencies](../README.md#linux) for the system Python. Start Pointtake from your niri session. Each display gets a bar. Press **Mark** on any of them, even if another display has keyboard focus.

- **Screen or window with known bounds** — Point directly on the outlined display or window. Keep the shared window in front and fully on one display for direct marking.
- **Scrolling tile** — niri can report the window size without its position in the scrolling workspace. Pointtake shows the live picture on the shared window’s display when that window is active.
- **Tab or other unlocated share** — Click the preview on the display where you pressed **Mark**. This also works for a window on a hidden workspace. Close the niri overview before marking.

The bars use GTK 4 Layer Shell, take no keyboard focus and reserve no desktop space. Use **↕** to switch corners and **Move guide** to shift the instructions away from a target. **Cancel** on any display dismisses all guides.

On niri 26.04 or later, the launcher can move Pointtake to an empty, unnamed workspace on the same display. Clear **Move Pointtake aside when the floating bar is ready** before starting to keep the recorder in place. **Move recorder aside** also works manually during capture. Use the niri overview (usually **Mod+O**) to return to replay.

Only the dedicated Chrome app window can move. Pointtake checks its temporary random title, Chrome app ID and window ID. Either the recorder or Chrome’s own sharing indicator must have focus. If the recorder shares a column with another tile, has its own workspace or no spare workspace exists, it stays put. Avoid rearranging windows during the move. Pointtake makes no changes to niri settings.

### Optional niri shortcut

The installer leaves bindings alone. In the niri `binds` block, one example is

```kdl
Mod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }
```

Run `niri validate` after editing. With the default Mod, press **Super+Shift** and the key that types **M** in the active layout. This is physical M on US and physical H on Colemak-DH ISO. The Marks panel recognizes this example in the standard config. Remaps, includes and per-window layouts can differ. The Fedora package `libnotify` provides `notify-send` for feedback.

Hold the pointer still over the focused share. The shortcut timestamps helper launch and uses the pointer only with verified bounds. Tabs, ordinary scrolling tiles and uncertain geometry save a time. Use `--mark-time` to always save just the time. The shortcut and recorder must use the same `POINTTAKE_HOME`.

## Without a native bar

Choose **Float controls** if offered. Chrome opens a small always-on-top window with elapsed time, mark count, **Save time** and **Stop & save**. Both previews show the same source you chose in Chrome. Moving the controls leaves that choice unchanged.

- **Tab or window** — Click a target in the mini preview. A numbered ring confirms the location.
- **Entire screen** — Move the mini window to an unshared display, choose **Show preview** and click a target in the picture. Enlarge the window for finer placement. Choose **Hide preview** before moving it back to avoid recording a repeating picture. With one display, use **Save time** and place the mark in replay.

Closing the mini window leaves recording running. Reopen it with **Float controls**. The screen preview starts hidden each time, including when Chrome doesn’t report the source type. You can show or hide the main preview independently and mark there too.

If the native bar is missing, check the permissions, GTK setup or macOS installation and stick to one active recording per library for desktop controls.

## Updates and interrupted recordings

- Stop and save in the original window. Wait for any export or transcription to finish. Closing the window during capture can lose the last chunks.
- The local server can remain idle after the window closes. Before upgrading, exit the running server, rerun `./install.sh` and relaunch Pointtake. For terminal control, run `~/.local/bin/pointtake --no-browser`, open the printed private URL in Chrome and press **Ctrl+C** in the original server terminal when finished.
- A take marked **In use** is protected. If its window crashed, restart the server after all recordings and processing stop. Open the take under **Saved recordings** and try **Recover recording**. It rebuilds the seek index from saved chunks without re-encoding. An extremely short take, missing chunks or a full disk can prevent recovery.
- If opening a file or folder fails, expand **Recording files** and check its displayed path and your default apps. Linux uses `xdg-open` and macOS uses `open`. If a move to Trash or a restore fails, check the destination and permissions. Pointtake requires an exclusive atomic rename and won’t replace an existing folder.
