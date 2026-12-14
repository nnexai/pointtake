# Floating controls and recovery

[Back to Pointtake](../README.md)

## Mark without switching apps

Keep the Pointtake window open. The timer on the floating bar starts with the recording. **Mark** arms the guide, **Save time** saves a cue immediately and **Stop & save** ends the recording. Use **Save time** for a moving target, a hover effect, a whole-screen comment or anything you want to position in replay.

1. Bring the shared app to the front. Keep the full shared picture visible on one monitor.
2. Press **Mark**. If the guide asks, drag between opposite corners of the shared picture. For a Chrome tab, include only the page. For a window, include the title bar and any other controls that appear in the preview.
3. Check the yellow border. **Redraw area** corrects a bad alignment. Click the target as you speak. Pointtake saves the time of the press and shows confirmation when the mark has been written.
4. Right-click to cancel before marking. Each step times out after 15 seconds. If confirmation is missing, check **Marks** before repeating.

The guide catches clicks only while armed and can interrupt hover effects. It needs no global input listener. Chrome does not identify a shared tab to desktop apps. Check the border again after moving, resizing or changing the visible window. A change in the video dimensions clears the alignment.

## macOS

The bar floats across Spaces. Drag its background to park it wherever you like. Press **Mark** there and use the guides on your displays. The bar returns after you mark or cancel.

- **Window or tab** — Drag around the shared picture on the display where you see it, then click a target. If you move it to another display, press **Mark** and drag there to replace the old border.
- **Entire screen** — Look for a yellow border on displays with the same proportions as the recording. Chrome doesn’t tell the bar which of several matching screens you chose. Click only on the one you shared. If none match, drag around the shared picture first.

If the marking instructions cover a target, click the instructions to move them to the opposite edge.

For a keyboard shortcut, create a **Run Shell Script** action in Shortcuts with `~/.local/bin/pointtake --mark-time` and assign a key combination. It saves the time only.

## niri

Install the [GTK dependencies](../README.md#linux) for the system Python. Start Pointtake from your niri session. Each display gets a bar. Press **Mark** on any of them, even if another display has keyboard focus.

- For a fixed PipeWire share, the guide points you to the shared display. For windows, keep the shared app in front on its visible workspace. A screen and some full-screen or floating windows get a border automatically.
- For tabs and scrolling tiles, drag around the picture on the display showing it. Look for **Ready on** and the connector name. Drag on another eligible display to move the alignment. Use **Redraw area** to correct it on the same display.
- If marking is unavailable, close the overview and bring the shared window to the front. Check the border after scrolling the desktop. After reconnecting a monitor or changing display scale, press **Mark** again.

The bars use GTK 4 Layer Shell, take no keyboard focus and reserve no desktop space. Use **↕** to switch corners and **Move guide** to shift the instructions away from a target. **Cancel** on any display dismisses all guides.

On niri 26.04 or later, the launcher can move Pointtake to an empty, unnamed workspace on the same display. Clear **Move Pointtake aside when the floating bar is ready** before starting to keep the recorder in place. **Move recorder aside** also works manually during capture. Use the niri overview (usually **Mod+O**) to return to replay.

Only the dedicated Chrome app window can move. A temporary random title, the Chrome app ID and the focused window ID identify it. If the recorder shares a column with another tile, has its own workspace, lacks focus or no spare workspace exists, it stays put. Avoid rearranging windows during the move. Pointtake makes no changes to niri settings.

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
