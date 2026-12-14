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

Drag the bar by its background onto the display showing the shared window or tab. For an entire screen, the guide uses matching display bounds automatically. If several displays fit, use **Next display** to put the bar on the right one before pressing **Mark**. If no display matches, align the picture manually.

If the marking instructions cover a target, click the instructions to move them to the opposite edge.

For a keyboard shortcut, create a **Run Shell Script** action in Shortcuts with `~/.local/bin/pointtake --mark-time` and assign a key combination. It saves the time only.

## niri

Install the [GTK dependencies](../README.md#linux) for the system Python. Start Pointtake from your niri session. The bar uses GTK 4 Layer Shell, takes no keyboard focus and reserves no desktop space. Use **↕** to switch corners and **Move guide** to shift the instructions away from a target. **Cancel** dismisses the guide.

On niri 26.04 or later, the launcher can move Pointtake to an empty, unnamed workspace on the same display. Clear **Move Pointtake aside when the floating bar is ready** before starting to keep the recorder in place. **Move recorder aside** also works manually during capture. Use the niri overview (usually **Mod+O**) to return to replay.

Only the dedicated Chrome app window can move. A temporary random title, the Chrome app ID and the focused window ID identify it. If the recorder shares a column with another tile, has its own workspace, lacks focus or no spare workspace exists, it stays put. Avoid rearranging windows during the move. Pointtake makes no changes to niri settings.

A fixed, active PipeWire share can supply bounds automatically for a display and some full-screen or floating windows. For scrolling tiles and tabs, expect a drag. Close the overview and focus the shared app if the guide refuses to open. After scrolling the desktop, check the border again.

### Optional niri shortcut

The installer leaves bindings alone. In the niri `binds` block, one example is

```kdl
Mod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }
```

Run `niri validate` after editing. With the default Mod, press **Super+Shift** and the key that types **M** in the active layout. This is physical M on US and physical H on Colemak-DH ISO. The Marks panel recognizes this example in the standard config. Remaps, includes and per-window layouts can differ. The Fedora package `libnotify` provides `notify-send` for feedback.

Hold the pointer still over the focused share. The shortcut timestamps helper launch and uses the pointer only with verified bounds. Tabs, ordinary scrolling tiles and uncertain geometry save a time. Use `--mark-time` to always save just the time. The shortcut and recorder must use the same `POINTTAKE_HOME`.

## Without a native bar

Click **Float controls** if offered. Chrome opens a small always-on-top window with elapsed time, mark count, **Save time** and **Stop & save**. For a tab or window, click its mini preview to mark a target. A screen share omits the mini preview to avoid recording a repeating picture. Closing the floating window leaves the recording running. Reopen it from Pointtake or stop sharing in Chrome.

The main preview also accepts clicks. Use **Show preview** when it’s hidden, preferably on another display for screen capture. If the native bar is missing, check the permissions, GTK setup or macOS installation and stick to one active recording per library for desktop controls.

## Updates and interrupted recordings

- Stop and save in the original window. Wait for any export or transcription to finish. Closing the window during capture can lose the last chunks.
- The local server can remain idle after the window closes. Before upgrading, exit the running server, rerun `./install.sh` and relaunch Pointtake. For terminal control, run `~/.local/bin/pointtake --no-browser`, open the printed private URL in Chrome and press **Ctrl+C** in the original server terminal when finished.
- A take marked **In use** is protected. If its window crashed, restart the server after all recordings and processing stop. Open the take under **Saved recordings** and try **Recover recording**. It rebuilds the seek index from saved chunks without re-encoding. An extremely short take, missing chunks or a full disk can prevent recovery.
- If opening a file or folder fails, expand **Recording files** and check its displayed path and your default apps. Linux uses `xdg-open` and macOS uses `open`. If a move to Trash or a restore fails, check the destination and permissions. Pointtake requires an exclusive atomic rename and won’t replace an existing folder.
