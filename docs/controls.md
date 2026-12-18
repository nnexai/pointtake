# Recording controls

[Back to Pointtake](../README.md)

## Point where you are

For a window or screen, keep **Use system capture for windows and screens** on under **Drawing setup and recording options**. On a supported desktop you can also skip the library and run one of these commands.

```sh
pointtake record window --copy
pointtake record screen --copy
```

Choose the source in the system picker. Recording starts when the timer appears. Check the microphone meter while speaking. Only the microphone is recorded as audio. If the bar says **Mic quiet** while you're speaking, check your default input.

| Intent | Action |
| --- | --- |
| Point at a button, tooltip or menu | Hover and use the shortcut for `--mark`. You can keep interacting with the app. |
| Point without a shortcut | Choose **Mark** on the floating bar. Wait for the guide, then click once on your target. |
| Circle, cross out or draw an arrow | Choose **Mark** and drag. Lift and continue within 650 ms to group several strokes. Pause to save. |
| Keep a whole view | Choose **Save frame**. This saves a timestamp with no target. |
| Cancel an armed guide | Right-click. In a linked tab you can also press **Esc**. |
| Finish | Choose **Stop & save**. In the terminal you can also use **Ctrl+C**. |

The guide receives the gesture. It can change a hover state, so use the hover shortcut for a transient menu. The first press sets the time, including for a drawing that takes a few seconds. Pointtake saves the picture coordinates and stroke timing with the recording. The mark appears in replay and export automatically. Older time-only cues open as whole frames.

Keep the shared source visible while pointing. A screen recording includes whatever is visible on that display, which can include controls and live drawings. Prefer **App window** when only one window matters. Prefer **Entire screen** for separate pop-ups, dialogs and steps across apps.

## Shortcuts

Bind any of these commands with a shortcut tool. The installer leaves your keys alone. Use the same `POINTTAKE_HOME` setting in the launcher and the shortcuts. Only one recording can use a library at a time.

| Command | Action |
| --- | --- |
| `~/.local/bin/pointtake --mark` | Mark the current pointer in the shared source. |
| `~/.local/bin/pointtake --mark-mode` | Open the guide. Click or drag to make a mark. Arming alone saves nothing. |
| `~/.local/bin/pointtake --mark-time` | Save the whole frame. |
| `~/.local/bin/pointtake --stop-recording` | Stop and save the active recording. |
| `~/.local/bin/pointtake record window --copy --notify` | Choose a window, record and copy the local agent command after saving. |
| `~/.local/bin/pointtake record screen --copy --notify` | Do the same for one display. |
| `~/.local/bin/pointtake --start-recording` | On macOS, open Chrome's chooser from the focused Pointtake app window. |

The two `record` commands use native capture. They run in the foreground for the duration of the recording. Use `--notify` for a launcher or key binding. It requests a desktop notification on completion or error. If the floating controls fail to open, disappear or stop responding, Pointtake stops recording and tries to save the take. `--copy` uses `wl-copy` on niri or `pbcopy` on macOS and copies only a command containing the recording ID.

### niri bindings

Add the bindings you want to the `binds` block in your niri config. Check for conflicts first, then run `niri validate`.

```kdl
Mod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }
Mod+Shift+D repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark-mode"; }
```

With the default Mod, the first shortcut is **Super+Shift** plus the key that types **M**. That is physical M on US and physical H on Colemak-DH ISO. Pointtake recognizes the simple `--mark` binding above in the standard config. Remaps, includes and per-window layouts can differ.

## Screen sharing on niri

Pick the actual app or display in the portal. A dynamic cast can change its source during recording. Use a fixed source to draw. The bar is available on each display. Use **↕** to switch corners and **Move guide** to shift the instructions. The guide accepts marks only on the captured source. Right-click on any display to cancel.

If you launch a recording while another app is full screen, niri can open the system picker behind it. Open the overview and focus **Share Screen**, or leave full screen briefly to approve the share. Recording begins only after approval.

Pointtake matches the portal's PipeWire stream to niri's cast. For a scrolling tile, niri can report the window size without the origin. Pointtake then measures the same pointer in the window stream and on the display. If you move outside too quickly and see **Move back over the shared window**, move back without clicking. The original gesture and time are kept while Pointtake checks the position. The guide times out if the window stays unavailable. Close the overview and keep the shared window on a visible workspace.

In the app, **Move Pointtake aside when the floating bar is ready** can park the recorder on an empty workspace on the same display. Clear the option before starting to keep it in place. Use **Move recorder aside** during recording or the niri overview to find the recorder again. The move requires a dedicated Pointtake app window, an available workspace and a layout that lets Pointtake move without taking other windows with it.

### If the picker has no sources

Run `pointtake doctor`. It checks the portal and local dependencies without opening a capture or using the microphone. A `stale` result means the desktop portal reports no sources or cursor modes. This can happen after a desktop restart. Chrome may still be able to record a single tab.

Finish any other screen shares, file pickers and work that depends on the portal. Sign out and back in, or restart the portal for your user when it is safe to interrupt its other clients.

```sh
systemctl --user restart xdg-desktop-portal.service
pointtake doctor
```

In Pointtake, expand **Restore window and screen sharing** and choose **Check again**. If the result is still unavailable, check the [niri packages](../README.md#linux), PipeWire and the configured screen sharing backend.

## macOS

Use macOS 15.2+ and the [required SDK](../README.md#macos) for native recording. Select a single window or display in Apple's sharing picker. Allow microphone access and, if requested, screen recording under **System Settings → Privacy & Security**. Check the entry for the app used to launch Pointtake. Drag the floating bar by its background. It can live on another display. The guide uses the selected window or display, even if two screens have the same size. Click its help text to move it to the other edge.

In **Shortcuts**, create a shortcut with **Run Shell Script** for each action. Paste the corresponding command from [Shortcuts](#shortcuts) and use **Add Keyboard Shortcut** in the details. A window manager that launches shell commands also works.

For the Chrome-specific `--start-recording` shortcut, first focus a single Pointtake Chrome app window. Allow Accessibility access for the requesting app. After checking focus and the window title, the helper sends Control–Option–Shift–F20. Chrome opens its picker with Entire Screen preferred. Choose another source or cancel there. For native window or display capture, bind `record window` or `record screen` directly. Those commands do not send a key to Chrome.

The native build and simulated AppKit gestures have automated checks. Real Mac permission prompts, system picker behavior, microphone capture, multiple physical displays and synchronization still need hardware verification.

## Chrome tabs

To show just the page, choose **Web page**. Without the extension you can narrate, save whole frames and revisit anything later. To point and draw directly on the tab, install the optional extension once in the same Chrome profile as Pointtake.

1. Open `chrome://extensions` and enable **Developer mode**.
2. Choose **Load unpacked** and select `~/.local/opt/pointtake/web/tab-helper`. Use **Copy path** under **Drawing setup and recording options** for the full path.
3. Pin Pointtake. Start recording and choose a tab in Chrome's picker. Click the extension in the shared tab. **ON** means the recorder verified this exact tab. The first click also arms the guide.
4. Click or draw on the page. Click the icon again to arm the next gesture. You can also set shortcuts for pointing and drawing at `chrome://extensions/shortcuts`.
5. A reload or another page on the same origin can reconnect automatically. Move over the new page before using the hover shortcut. After a change of site, or whenever **ON** is absent, click the icon in the shared tab again.

Switching to another tab in the same window puts marking on hold. Completed strokes save and the recording continues. Return to the shared tab to resume. The guide stays disarmed until you ask for it.

The extension uses temporary access to the tab you invoke it on. It sets a one-time Capture Handle for the recorder's local origin. A matching handle from the active video track verifies the tab. Only then does the helper send pointer positions and gestures. It checks the origin locally before reconnecting, verifies a fresh handle and sends no page URLs, text or keystrokes to Pointtake.

Use a normal HTTPS page or localhost. Chrome internal pages and other protected pages can block injection. If a site uses its own Capture Handle or needs to track every input, use **App window** instead. Inside an embedded frame use click or draw, as the top page cannot see its internal hover positions.

## Chrome capture and floating controls

With system capture off or unavailable, Chrome can record a window or display through its picker. These shares have no reliable target coordinates. **Save frame** always works and **Mark or draw** is available during replay. For live drawing, use a supported native window or screen, or link a tab.

If the desktop bar is unavailable, choose **Float controls** when offered. Chrome opens a small window with elapsed time, the mark count, **Save frame** and **Stop & save**. Closing it leaves the recording running. No control opens a second live image of the share.

## Revisit a missed detail

Select a recording and scrub to the moment or search a transcript for a phrase. **Find changes** pauses the video and compares nearby views, up to four seconds before and after the playhead. It shows a close-up when only a small region changed. Select a thumbnail to jump to the full frame. **Show marks** returns to the list. Looking for changes creates no files or marks.

Some quick transitions can be missed. Slow playback to **0.5×** or step through the original frames. The timestamp next to the controls shows milliseconds.

| Replay key | Action |
| --- | --- |
| **,** and **.** | Step back or forward by one recorded picture, including across long pauses. |
| **F** | Expand the video, timeline and controls to full screen or return to the library view. |
| **O** | Switch between the overlay view and **Original** to read text under a mark. |

Use **Marks only** to hide just the pointer when both overlays are available. **Original** hides the replay layers. Controls or ink visible in the source video stay visible. Selecting a point or drawing restores the mark layer.

**Mark or draw** in replay lets you add an observation to the paused frame. **Copy moment** copies a [local inspection command](local-agent.md#follow-one-observation) with the recording ID and the selected mark number or playhead time. In **Original** it also requests clean frames.

## Updates and interrupted recordings

- Stop and save. Wait for any export or transcription to finish. Closing the recorder early can lose the last chunks.
- The app's local server can stay idle after you close its window. Exit it before updating. For terminal control, run `~/.local/bin/pointtake --no-browser`, open the printed private URL in Chrome and press **Ctrl+C** in the server terminal when finished.
- Rerun `./install.sh`. Reload the unpacked extension in `chrome://extensions` if installed. Relaunch Pointtake.
- A take marked **In use** is protected. If its window crashed, restart the server after all recording and processing stop. Select it in **Saved recordings** and try **Recover recording**. Pointtake rebuilds the seek index from surviving media without re-encoding. An unfinished MP4, missing chunks, a very short take or a full disk can prevent recovery.
- If opening a file fails, expand **Recording files** and check its displayed path and your default apps. Linux uses `xdg-open` and macOS uses `open`. A move to Trash or a restore needs an exclusive atomic rename and a free destination name.
